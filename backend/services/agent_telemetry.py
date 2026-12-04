# Role: service
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import inspect, json, logging, sqlite3, threading, time, uuid
from pathlib import Path
from typing import Any, Dict, List, Optional
from backend.services.telemetry_models import (
    DiagnosticEvent, build_mcp_envelope, extract_event_spoken_text, mask_api_key_str, sanitize_secrets_in_data,
)
from backend.services.telemetry_sqlite_store import TelemetrySqliteStore, _is_test_env, resolve_telemetry_db_path
from backend.services.telemetry_ipc_bridge import TelemetryIpcBridge
from backend.services.telemetry_simulator import TelemetrySimulator

_LOGGER = logging.getLogger(__name__)


def _supports_snapshot_override(fn: Any) -> bool:
    try:
        params = inspect.signature(fn).parameters
        return "snapshot_override" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError) as exc:
        _LOGGER.debug("Assinatura de push_undo indisponível para inspeção: %s", exc)
        return False


class AgentTelemetryService:
    """Caixa-Preta e Porta de Observabilidade com gravação relacional 100% SQLite WAL."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.logs_dir = self.base_dir / "logs"
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.session_id, self.db_path = time.strftime("%Y%m%d_%H%M%S"), resolve_telemetry_db_path(self.base_dir)
        self.sqlite_store, self.enabled = TelemetrySqliteStore(self.db_path), False
        if not _is_test_env():
            self.sqlite_store.enforce_retention(max_sessions=100)
        self.events, self.user_bug_markers, self.detected_anomalies = [], [], []
        self._last_keypress_ts, self._last_keypress_combo, self._last_Snapshot, self._tts_counter = None, None, {}, 0
        self._write_lock = threading.Lock()
        self._simulator = TelemetrySimulator(self.record_event, flag_bug_callback=self.flag_user_bug)
        self.ipc_bridge = TelemetryIpcBridge(command_handler=self._handle_ipc_command)
        self._project_cb, self._audio_engine, self._command_parser, self._app_state = None, None, None, None

    @property
    def session_log_path(self) -> Path: return self.db_path

    @property
    def latest_log_path(self) -> Path: return self.db_path

    def register_context(self, project_cb: Optional[Any] = None, audio_engine: Optional[Any] = None, command_parser: Optional[Any] = None, app_state: Optional[Any] = None) -> None:
        self._project_cb = project_cb or self._project_cb
        self._audio_engine = audio_engine or self._audio_engine
        self._command_parser = command_parser or self._command_parser
        self._app_state = app_state or self._app_state

    def _handle_ipc_command(self, req: Dict[str, Any]) -> Dict[str, Any]:
        action = str(req.get("action") or req.get("command") or "").lower()
        t_id = req.get("trace_id") or str(uuid.uuid4())[:8]
        proj = self._project_cb() if self._project_cb else None
        if proj is None and self._app_state and hasattr(self._app_state, "project"):
            proj = self._app_state.project
        if action == "ping":
            return {"ok": True, "action": "ping", "pong": True, "session_id": self.session_id, "timestamp_ms": int(time.time() * 1000)}
        if action == "http_summary": return self.get_agent_summary()
        if action == "http_clear": return self.clear_logs()
        if action == "http_timeline":
            return {"enabled": self.enabled, "events": self.get_timeline(last_n=int(req.get("last_n", 100)), category=req.get("category"))}
        if action == "http_snapshot":
            return {"telemetry_enabled": self.enabled, "project": proj.model_dump() if proj else {}, "recent_anomalies": [a.model_dump() for a in self.detected_anomalies[-10:]], "user_bug_markers": [m.model_dump() for m in self.user_bug_markers]}
        if action == "http_simulate":
            return self.simulate_steps(proj, self._audio_engine, self._command_parser, req.get("steps", []), scenario_name=req.get("scenario_name", "Simulação de Diagnóstico"), app_state=self._app_state)
        if action == "get_state":
            all_sc = [sc for a in getattr(proj, "acts", []) or [] for sc in a.scenes] if proj else []
            summary = {"selected_scene_id": getattr(proj, "selected_scene_id", None) if proj else None, "selected_line_id": getattr(proj, "selected_line_id", None) if proj else None, "selected_word_id": getattr(proj, "selected_word_id", None) if proj else None, "cursor_ms": getattr(proj, "cursor_ms", 0) if proj else 0, "scenes_count": len(all_sc), "lines_count": sum(len(sc.lines) for sc in all_sc)}
            return {"ok": True, "session_id": self.session_id, "telemetry_enabled": self.enabled, "events_count": len(self.events), "project_state": summary}
        if action in ("inject_input", "inject_key"):
            steps = req.get("steps") or [{"action": "KEY", "key": req.get("key"), "target_id": req.get("target_id"), "active_panel": req.get("active_panel", "SCRIPT")}]
            sim_res = self.simulate_steps(proj, self._audio_engine, self._command_parser, steps, scenario_name=req.get("scenario_name", "Injeção IPC"), app_state=self._app_state, trace_id=t_id)
            return {"ok": True, "trace_id": t_id, "session_id": self.session_id, "simulation": sim_res, "spoken": sim_res.get("spoken_transcript", [])}
        if action in ("execute_command", "execute_palette"):
            cmd_text = str(req.get("command_text") or req.get("text") or req.get("command") or "")
            if self._command_parser and proj:
                spoken = self._run_ipc_parser_cmd(cmd_text, proj, t_id)
            else:
                sim_res = self.simulate_steps(proj, self._audio_engine, self._command_parser, [{"action": "CMD", "command": cmd_text}], scenario_name="Comando IPC", app_state=self._app_state, trace_id=t_id)
                spoken = sim_res.get("spoken_transcript", [""])[0] if sim_res.get("spoken_transcript") else ""
            return {"ok": True, "trace_id": t_id, "session_id": self.session_id, "command": cmd_text, "spoken": spoken}
        return {"ok": False, "error": f"Ação desconhecida: {action}"}

    def _run_ipc_parser_cmd(self, cmd_text: str, proj: Any, trace_id: str) -> str:
        has_undo = bool(self._app_state and hasattr(self._app_state, "push_undo"))
        use_override = has_undo and _supports_snapshot_override(self._app_state.push_undo)
        before_snap = proj.model_dump() if use_override else None
        prev_len = len(getattr(self._app_state, "undo_stack", []) or [])
        if has_undo and not use_override:
            self._app_state.push_undo(f"Comando IPC: {cmd_text[:40]}")
        cmd_res = self._command_parser.execute(cmd_text, proj)
        if has_undo and cmd_res.get("ok"):
            if use_override:
                self._app_state.push_undo(f"Comando IPC: {cmd_text[:40]}", snapshot_override=before_snap)
            if hasattr(self._app_state, "auto_save"):
                self._app_state.auto_save()
        elif has_undo and not use_override:
            u_stack = getattr(self._app_state, "undo_stack", None)
            if isinstance(u_stack, list) and len(u_stack) > prev_len:
                u_stack.pop()
        spoken = cmd_res.get("spoken", "")
        self.record_event({"category": "COMMAND_PALETTE", "source": "IPC", "trace_id": trace_id, "active_panel": "COMMAND_PALETTE", "nvda_spoken_text": spoken, "summary": f"Comando IPC: {cmd_text} -> {spoken}", "details": cmd_res}, force=True)
        return spoken

    def set_enabled(self, enabled: bool, reason: str = "Alterado nas configurações") -> Dict[str, Any]:
        from backend.version import APP_VERSION, get_runtime_mode, is_frozen_exe
        self.enabled = enabled
        status_event = DiagnosticEvent(
            category="TELEMETRY_STATUS", source="BACKEND",
            summary=f"Modo Debug {'ATIVADO' if enabled else 'DESATIVADO'} (v{APP_VERSION} / {get_runtime_mode()}): {reason}",
            details={"enabled": enabled, "session_id": self.session_id, "log_file": str(self.latest_log_path), "app_version": APP_VERSION, "runtime_mode": get_runtime_mode(), "is_frozen_exe": is_frozen_exe()},
        )
        if enabled:
            self._append_event(status_event)
        return {"enabled": self.enabled, "session_id": self.session_id, "latest_log_path": str(self.latest_log_path), "events_count": len(self.events), "app_version": APP_VERSION, "runtime_mode": get_runtime_mode(), "is_frozen_exe": is_frozen_exe()}

    def record_event(self, event_data: Dict[str, Any], force: bool = False) -> Optional[DiagnosticEvent]:
        if not self.enabled and not force:
            return None
        evt = DiagnosticEvent(**event_data)
        if not (evt.nvda_spoken_text or "").strip():
            sp_val = extract_event_spoken_text(evt)
            if sp_val:
                evt.nvda_spoken_text = sp_val
        if evt.category == "SCREEN_READER_OUTPUT" and not evt.tts_seq_index:
            self._tts_counter += 1
            evt.tts_seq_index = self._tts_counter
        if not evt.wall_clock_iso:
            evt.wall_clock_iso = datetime.now(timezone.utc).isoformat()
        if not evt.trace_id:
            evt.trace_id = evt.event_id
        evt = DiagnosticEvent.model_validate(sanitize_secrets_in_data(evt.model_dump()))
        self._append_event(evt)
        self._detect_accessibility_anomalies(evt)
        if evt.category == "USER_BUG_MARKER":
            self.user_bug_markers.append(evt)
        return evt

    def flag_user_bug(self, note: str, active_panel: str, cursor_ms: int, project_snapshot: Dict[str, Any]) -> DiagnosticEvent:
        lite_snap = {k: project_snapshot.get(k) for k in ("id", "slug", "title", "selected_act_id", "selected_scene_id", "selected_line_id", "selected_word_id", "cursor_ms") if k in project_snapshot}
        evt = DiagnosticEvent(
            category="USER_BUG_MARKER", source="USER_EXPLICIT", active_panel=active_panel, cursor_ms=cursor_ms,
            summary=f"MARCADOR DE BUG DO USUÁRIO (F12): {note}",
            details={"user_note": note, "recent_events_tail": [e.model_dump() for e in self.events[-15:]], "project_snapshot": lite_snap},
        )
        self.user_bug_markers.append(evt)
        last_tts_val = next((txt for txt in (extract_event_spoken_text(e) for e in reversed(self.events)) if txt), "")
        last_audio_val = next((e.summary for e in reversed(self.events) if "AUDIO" in e.category or "PLAY" in e.category or "SFX" in e.category), "") or ""
        p_pos = {"active_panel": active_panel, "cursor_ms": cursor_ms, "selected_line_id": project_snapshot.get("selected_line_id"), "selected_word_id": project_snapshot.get("selected_word_id")}
        seq_ref = self._append_event(evt)
        self.sqlite_store.insert_bug_snapshot(session_id=self.session_id, seq_ref=seq_ref, note=note, last_tts=last_tts_val, last_audio=last_audio_val, cartridge_state=project_snapshot, player_pos=p_pos)
        return evt

    def close(self) -> None: self.sqlite_store.close(self.session_id)
    def update_snapshot(self, snapshot: Dict[str, Any]) -> None: self._last_Snapshot = snapshot

    def record_perf_sample(self, operation: str, tick_ms: float, max_tick_ms: float = 0.0, active_voices: int = 0) -> None:
        if not self.enabled: return
        try: self.sqlite_store.insert_perf_sample(self.session_id, {"sim_tick": int(time.time() * 1000) & 0x7FFFFFFF, "tick_ms": float(tick_ms), "max_tick_ms": float(max_tick_ms or tick_ms), "active_voices": int(active_voices), "active_reverb": str(operation or "OP")})
        except Exception as exc: _LOGGER.debug("Falha ao gravar perf sample (%s): %s", operation, exc)

    def get_agent_summary(self) -> Dict[str, Any]:
        spoken = [{"timestamp_ms": e.timestamp_ms, "key_before": e.key_combo, "nvda_text": txt, "panel": e.active_panel} for e in self.events if e.category == "SCREEN_READER_OUTPUT" for txt in (extract_event_spoken_text(e),) if txt]
        eleven_evts = [e.model_dump() for e in self.events if e.category.startswith("ELEVENLABS_")]
        proj_evts = [e.model_dump() for e in self.events if e.category.startswith("PROJECT_")]
        return {
            "telemetry_enabled": self.enabled, "session_id": self.session_id, "log_file_path": str(self.latest_log_path),
            "storage_engine": "SQLITE_WAL", "db_path": str(self.sqlite_store.db_path),
            "total_events_recorded": len(self.events), "user_bug_markers_count": len(self.user_bug_markers),
            "user_bug_markers": [m.model_dump() for m in self.user_bug_markers], "detected_anomalies_count": len(self.detected_anomalies),
            "detected_anomalies": [a.model_dump() for a in self.detected_anomalies[-20:]],
            "elevenlabs_events_count": len(eleven_evts), "recent_elevenlabs_events": eleven_evts[-15:],
            "project_events_count": len(proj_evts), "recent_project_events": proj_evts[-15:],
            "last_20_nvda_announcements": spoken[-20:], "last_15_events": [e.model_dump() for e in self.events[-15:]],
        }

    def get_session_log_text(self, session_id: Optional[str] = None) -> str:
        s_id = session_id or self.session_id
        self.sqlite_store.flush()
        if not self.sqlite_store.db_path.exists(): return ""
        with closing(sqlite3.connect(str(self.sqlite_store.db_path), timeout=5.0)) as conn:
            rows = conn.execute("SELECT payload FROM telemetry_events WHERE session_id = ? ORDER BY seq ASC", (s_id,)).fetchall()
        lines = [r[0] for r in rows if r and r[0]]
        return "\n".join(lines) + ("\n" if lines else "")

    def get_timeline(self, last_n: int = 100, category: Optional[str] = None) -> List[Dict[str, Any]]:
        filtered = self.events if not category else [e for e in self.events if e.category == category]
        return [e.model_dump() for e in filtered[-last_n:]]

    def clear_logs(self) -> Dict[str, Any]:
        self.events.clear(); self.user_bug_markers.clear(); self.detected_anomalies.clear()
        return {"cleared": True, "events_count": 0}

    def simulate_steps(self, project: Any, audio_engine: Any, command_parser: Any, steps: List[Dict[str, Any]], scenario_name: str = "Simulação de Diagnóstico", app_state: Any = None, trace_id: Optional[str] = None) -> Dict[str, Any]:
        return self._simulator.run(project, audio_engine, command_parser, steps, scenario_name, app_state, trace_id=trace_id)

    def _detect_accessibility_anomalies(self, evt: DiagnosticEvent) -> None:
        el = (evt.active_element_id or "").lower().strip()
        if evt.category in ("FOCUS_CHANGE", "KEY_PRESS") and el in ("", "body", "document.body", "null"):
            msg = "ALERTA DE FOCO ÓRFÃO: O foco caiu em document.body (risco de sair do Modo de Foco do NVDA)." if evt.category == "FOCUS_CHANGE" else f"ALERTA DE FOCO ÓRFÃO: Tecla '{evt.key_combo}' pressionada com foco em document.body."
            anomaly = DiagnosticEvent(category="ANOMALY", source="DIAGNOSTIC_GUARD", active_panel=evt.active_panel, cursor_ms=evt.cursor_ms, summary=msg, details={"trigger_event": evt.model_dump()})
            self.detected_anomalies.append(anomaly); self._append_event(anomaly)
        if evt.category == "KEY_PRESS":
            if evt.details.get("unhandled", False) or evt.details.get("latency_ms", 0) > 100:
                anomaly = DiagnosticEvent(category="ANOMALY", source="DIAGNOSTIC_GUARD", active_panel=evt.active_panel, cursor_ms=evt.cursor_ms, summary=f"ALERTA DE LATÊNCIA / TECLA NÃO TRATADA: Tecla '{evt.key_combo}' sem resposta em <100ms.", details={"trigger_event": evt.model_dump()})
                self.detected_anomalies.append(anomaly); self._append_event(anomaly)
            self._last_keypress_ts, self._last_keypress_combo = evt.timestamp_ms, evt.key_combo

    def _append_event(self, evt: DiagnosticEvent) -> Optional[int]:
        clean_dump = sanitize_secrets_in_data(evt.model_dump())
        seq_id: Optional[int] = None
        with self._write_lock:
            self.events.append(evt)
            if len(self.events) > 5000:
                self.events = self.events[-4000:]
            try:
                seq_id = self.sqlite_store.insert_event(
                    session_id=self.session_id, timestamp_ms=evt.timestamp_ms, category=evt.category,
                    source=evt.source, payload_data=clean_dump, sim_tick=evt.cursor_ms,
                    trace_id=evt.trace_id or evt.event_id, context=evt.active_panel,
                    tts_seq_index=evt.tts_seq_index, wall_clock_iso=evt.wall_clock_iso,
                )
            except Exception as exc:
                _LOGGER.warning("Falha ao gravar evento na Caixa-Preta SQLite: %s", exc)
        return seq_id


class DiagnosticInspectionDaemon:
    """Daemon híbrido (HTTP + TCP JSON-Line) na porta 8766 para inspeção e controle."""

    def __init__(self, telemetry_service: AgentTelemetryService, host: str = "127.0.0.1", port: int = 8766) -> None:
        self.telemetry, self.bridge = telemetry_service, telemetry_service.ipc_bridge
        self.bridge.host, self.bridge.port = host, port

    def start(self, get_project_cb: Optional[Any] = None, audio_engine: Optional[Any] = None, command_parser: Optional[Any] = None) -> bool:
        self.telemetry.register_context(project_cb=get_project_cb, audio_engine=audio_engine, command_parser=command_parser)
        return self.bridge.start()

    @property
    def server(self) -> Any: return self.bridge._server_socket

    def stop(self) -> None: self.bridge.stop()
