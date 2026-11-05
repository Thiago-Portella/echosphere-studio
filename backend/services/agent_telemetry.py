from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


def mask_api_key_str(val: str) -> str:
    """
    Mascara chaves de API sensíveis (ex: sk_1234567890abcd -> sk_1...abcd, xi-12345... -> xi-1...abcd)
    conforme Regra 4 de AGENTS.md (case-insensitive para sk_, sk-, xi-, xi_).
    """
    def _sub(m: re.Match) -> str:
        text = m.group(0)
        if len(text) > 8:
            return text[:4] + "..." + text[-4:]
        return "sk_...****"
    return re.sub(r"(?:sk[-_]|xi[-_])[a-zA-Z0-9_\-]{3,}", _sub, val, flags=re.IGNORECASE)


def sanitize_secrets_in_data(data: Any) -> Any:
    """
    Varre recursivamente dicionários, listas e strings mascarando credenciais.
    """
    if isinstance(data, dict):
        clean = {}
        for k, v in data.items():
            k_lower = str(k).lower()
            if any(s in k_lower for s in ("api_key", "xi-api-key", "token", "secret", "authorization")):
                if isinstance(v, str):
                    v_lower = v.lower()
                    if any(p in v_lower for p in ("sk-", "sk_", "xi-", "xi_")):
                        clean[k] = mask_api_key_str(v)
                    elif len(v) > 8:
                        clean[k] = v[:4] + "..." + v[-4:]
                    else:
                        clean[k] = "********"
                else:
                    clean[k] = sanitize_secrets_in_data(v)
            else:
                clean[k] = sanitize_secrets_in_data(v)
        return clean
    elif isinstance(data, list):
        return [sanitize_secrets_in_data(item) for item in data]
    elif isinstance(data, str):
        return mask_api_key_str(data)
    return data


class DiagnosticEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: str(uuid.uuid4())[:8])
    timestamp_ms: int = Field(default_factory=lambda: int(time.time() * 1000))
    category: str  # KEY_PRESS, FOCUS_CHANGE, SCREEN_READER_OUTPUT, AUDIO_STATE, STATE_MUTATION, USER_BUG_MARKER, ANOMALY, SIMULATION_STEP, VOICE_DESIGN_PROMPT_SENT, VOICE_DESIGN_PREVIEWS_GENERATED, VOICE_DESIGN_SAVED, SHARED_VOICE_SEARCHED, SHARED_VOICE_ADDED, ELEVENLABS_VOICE_DESIGN_PREVIEW_PLAYED, ELEVENLABS_COMMUNITY_PREVIEW_PLAYED
    source: str = "FRONTEND"  # FRONTEND ou BACKEND
    active_panel: str = "SCRIPT"
    active_element_id: Optional[str] = None
    key_combo: Optional[str] = None
    nvda_spoken_text: Optional[str] = None
    aria_politeness: Optional[str] = None
    cursor_ms: int = 0
    is_playing: bool = False
    summary: str
    details: Dict[str, Any] = Field(default_factory=dict)


class AgentTelemetryService:
    """
    Caixa-Preta (Flight Recorder) e Porta de Observabilidade para Agentes de IA.
    Permite ao agente de IA inspecionar exatamente o que o usuário fez durante os testes:
    Tecla pressionada -> Mudança de Foco -> Texto exato falado pelo NVDA -> Estado do Áudio.
    Pode ser habilitado ou desabilitado a qualquer momento pelo usuário nas Configurações.
    """

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = base_dir
        self.logs_dir = base_dir / "logs"
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        self.session_id = time.strftime("%Y%m%d_%H%M%S")
        self.session_log_path = self.logs_dir / f"session_{self.session_id}.jsonl"
        self.latest_log_path = self.logs_dir / "latest_session.jsonl"
        self.enabled: bool = False
        self.events: List[DiagnosticEvent] = []
        self.user_bug_markers: List[DiagnosticEvent] = []
        self.detected_anomalies: List[DiagnosticEvent] = []
        self._last_keypress_ts: Optional[int] = None
        self._last_keypress_combo: Optional[str] = None
        self._last_Snapshot: Dict[str, Any] = {}
        self._write_lock = threading.Lock()

    def set_enabled(self, enabled: bool, reason: str = "Alterado pelo usuário nas configurações") -> Dict[str, Any]:
        from backend.version import APP_VERSION, get_runtime_mode, is_frozen_exe

        self.enabled = enabled
        status_event = DiagnosticEvent(
            category="TELEMETRY_STATUS",
            source="BACKEND",
            summary=f"Modo Debug {'ATIVADO' if enabled else 'DESATIVADO'} (v{APP_VERSION} / {get_runtime_mode()}): {reason}",
            details={
                "enabled": enabled,
                "session_id": self.session_id,
                "log_file": str(self.latest_log_path),
                "app_version": APP_VERSION,
                "runtime_mode": get_runtime_mode(),
                "is_frozen_exe": is_frozen_exe(),
            },
        )
        # Sempre registra o evento de mudança de chave quando ativado
        if enabled:
            self._append_event(status_event)
        return {
            "enabled": self.enabled,
            "session_id": self.session_id,
            "latest_log_path": str(self.latest_log_path),
            "events_count": len(self.events),
            "app_version": APP_VERSION,
            "runtime_mode": get_runtime_mode(),
            "is_frozen_exe": is_frozen_exe(),
        }

    def record_event(self, event_data: Dict[str, Any], force: bool = False) -> Optional[DiagnosticEvent]:
        if not self.enabled and not force:
            return None

        evt = DiagnosticEvent(**event_data)
        self._detect_accessibility_anomalies(evt)
        self._append_event(evt)

        if evt.category == "USER_BUG_MARKER":
            self.user_bug_markers.append(evt)

        return evt

    def flag_user_bug(
        self,
        note: str,
        active_panel: str,
        cursor_ms: int,
        project_snapshot: Dict[str, Any],
    ) -> DiagnosticEvent:
        """
        Acionado quando o usuário pressiona F12 ou usa '/marcar bug <descrição>'.
        Mesmo se o log contínuo estiver desligado, salva o marcador e o snapshot para o agente!
        """
        evt = DiagnosticEvent(
            category="USER_BUG_MARKER",
            source="USER_EXPLICIT",
            active_panel=active_panel,
            cursor_ms=cursor_ms,
            summary=f"MARCADOR DE BUG DO USUÁRIO (F12): {note}",
            details={
                "user_note": note,
                "recent_events_tail": [e.model_dump() for e in self.events[-15:]],
                "project_snapshot": project_snapshot,
            },
        )
        self.user_bug_markers.append(evt)
        self._append_event(evt)
        return evt

    def update_snapshot(self, snapshot: Dict[str, Any]) -> None:
        self._last_Snapshot = snapshot

    def get_agent_summary(self) -> Dict[str, Any]:
        """
        Retorna um relatório estruturado pronto para leitura rápida por qualquer Agente de IA.
        """
        spoken_history = [
            {
                "timestamp_ms": e.timestamp_ms,
                "key_before": e.key_combo,
                "nvda_text": e.nvda_spoken_text,
                "panel": e.active_panel,
            }
            for e in self.events
            if e.category == "SCREEN_READER_OUTPUT" and e.nvda_spoken_text
        ]
        elevenlabs_events = [
            e.model_dump()
            for e in self.events
            if e.category.startswith("ELEVENLABS_")
        ]
        project_events = [
            e.model_dump()
            for e in self.events
            if e.category.startswith("PROJECT_")
        ]
        return {
            "telemetry_enabled": self.enabled,
            "session_id": self.session_id,
            "log_file_path": str(self.latest_log_path),
            "total_events_recorded": len(self.events),
            "user_bug_markers_count": len(self.user_bug_markers),
            "user_bug_markers": [m.model_dump() for m in self.user_bug_markers],
            "detected_anomalies_count": len(self.detected_anomalies),
            "detected_anomalies": [a.model_dump() for a in self.detected_anomalies[-20:]],
            "elevenlabs_events_count": len(elevenlabs_events),
            "recent_elevenlabs_events": elevenlabs_events[-15:],
            "project_events_count": len(project_events),
            "recent_project_events": project_events[-15:],
            "last_20_nvda_announcements": spoken_history[-20:],
            "last_15_events": [e.model_dump() for e in self.events[-15:]],
        }

    def get_timeline(self, last_n: int = 100, category: Optional[str] = None) -> List[Dict[str, Any]]:
        filtered = self.events
        if category:
            filtered = [e for e in filtered if e.category == category]
        return [e.model_dump() for e in filtered[-last_n:]]

    def clear_logs(self) -> Dict[str, Any]:
        self.events.clear()
        self.user_bug_markers.clear()
        self.detected_anomalies.clear()
        if self.latest_log_path.exists():
            self.latest_log_path.unlink()
        return {"cleared": True, "events_count": 0}

    def _detect_accessibility_anomalies(self, evt: DiagnosticEvent) -> None:
        # 1. Detecta se o foco escapou para BODY ou NULL (quebra do Modo de Foco!)
        if evt.category == "FOCUS_CHANGE":
            el = (evt.active_element_id or "").lower().strip()
            if el in ("", "body", "document.body", "null"):
                anomaly = DiagnosticEvent(
                    category="ANOMALY",
                    source="DIAGNOSTIC_GUARD",
                    active_panel=evt.active_panel,
                    cursor_ms=evt.cursor_ms,
                    summary="ALERTA DE FOCO ÓRFÃO: O foco caiu em document.body (risco de sair do Modo de Foco do NVDA).",
                    details={"trigger_event": evt.model_dump()},
                )
                self.detected_anomalies.append(anomaly)
                self._append_event(anomaly)

        # 2. Registra última tecla e valida se tecla foi disparada com foco órfão ou sem resposta
        if evt.category == "KEY_PRESS":
            el = (evt.active_element_id or "").lower().strip()
            if el in ("", "body", "document.body", "null"):
                anomaly = DiagnosticEvent(
                    category="ANOMALY",
                    source="DIAGNOSTIC_GUARD",
                    active_panel=evt.active_panel,
                    cursor_ms=evt.cursor_ms,
                    summary=f"ALERTA DE FOCO ÓRFÃO: Tecla '{evt.key_combo}' pressionada com foco em document.body.",
                    details={"trigger_event": evt.model_dump()},
                )
                self.detected_anomalies.append(anomaly)
                self._append_event(anomaly)

            # 3. Detecta anomalia de latência ou tecla sem resposta (<100ms)
            if evt.details.get("unhandled", False) or evt.details.get("latency_ms", 0) > 100:
                anomaly = DiagnosticEvent(
                    category="ANOMALY",
                    source="DIAGNOSTIC_GUARD",
                    active_panel=evt.active_panel,
                    cursor_ms=evt.cursor_ms,
                    summary=f"ALERTA DE LATÊNCIA / TECLA NÃO TRATADA: Tecla '{evt.key_combo}' sem resposta em <100ms.",
                    details={"trigger_event": evt.model_dump()},
                )
                self.detected_anomalies.append(anomaly)
                self._append_event(anomaly)

            self._last_keypress_ts = evt.timestamp_ms
            self._last_keypress_combo = evt.key_combo

    def _append_event(self, evt: DiagnosticEvent) -> None:
        # Mascaramento estrito de chaves de API e segredos antes de persistir em disco
        clean_dump = sanitize_secrets_in_data(evt.model_dump())
        line = json.dumps(clean_dump, ensure_ascii=False) + "\n"
        with self._write_lock:
            self.events.append(evt)
            if len(self.events) > 5000:
                self.events = self.events[-4000:]

            try:
                with open(self.session_log_path, "a", encoding="utf-8") as f:
                    f.write(line)
                    f.flush()
                with open(self.latest_log_path, "a", encoding="utf-8") as f:
                    f.write(line)
                    f.flush()
            except OSError:
                pass

    def simulate_steps(
        self,
        project: Any,
        audio_engine: Any,
        command_parser: Any,
        steps: List[Dict[str, Any]],
        scenario_name: str = "Simulação de Diagnóstico",
        app_state: Any = None,
    ) -> Dict[str, Any]:
        """
        Executa programaticamente uma sequência de passos (KEY, CMD, FOCUS)
        contra o projeto ativo e retorna o que o NVDA falaria (spoken), foco e anomalias.
        """
        if app_state is None and command_parser and hasattr(command_parser, "app_state"):
            app_state = command_parser.app_state

        results: List[Dict[str, Any]] = []
        all_anomalies: List[str] = []
        spoken_transcript: List[str] = []
        current_focus = "script-timeline-focus-zone"
        # Estado de seleção estendida (Shift+Setas) mantido entre passos da simulação
        sel_word_anchor: Optional[int] = None
        sel_word_focus: Optional[int] = None
        sel_word_line_id: Optional[str] = None
        sel_line_anchor: Optional[int] = None
        sel_line_focus: Optional[int] = None
        sim_sfx_idx: int = -1

        for idx, step in enumerate(steps, start=1):
            action = str(step.get("action") or step.get("step_type") or "KEY").upper()
            key = step.get("key") or step.get("key_combo")
            cmd = step.get("command") or step.get("command_text")
            target_id = step.get("target_id") if step.get("target_id") is not None else step.get("active_element_id")
            panel = step.get("active_panel") or "SCRIPT"
            anomalies: List[str] = []
            spoken = ""

            # Verificação de foco órfão no passo
            if target_id is not None:
                el_lower = str(target_id).strip().lower()
                if el_lower in ("", "body", "document.body", "null"):
                    msg = f"ALERTA DE FOCO ÓRFÃO no passo {idx}: elemento '{target_id}'"
                    anomalies.append(msg)
                    all_anomalies.append(msg)
                    self.record_event(
                        {
                            "category": "ANOMALY",
                            "source": "SIMULATOR",
                            "active_panel": panel,
                            "cursor_ms": getattr(project, "cursor_ms", 0) if project else 0,
                            "summary": msg,
                            "details": {"step": step, "step_index": idx},
                        },
                        force=True,
                    )
                else:
                    current_focus = target_id

            if action in ("KEY", "KEY_PRESS"):
                k = str(key or "").strip()
                k_lower = k.lower()

                if k_lower in ("space", " "):
                    raw_mods = step.get("modifiers") or []
                    ctrl = bool(step.get("ctrl")) or ("ctrl" in [str(m).lower() for m in raw_mods])
                    if audio_engine and project:
                        res = audio_engine.play_story_from_cursor(
                            project, mode="CONTINUOUS" if ctrl else "LINE_ONLY"
                        )
                        spoken = res.get("spoken", "")
                    else:
                        spoken = "Reproduzindo áudio."
                elif k_lower in ("p",):
                    # Regra 2: Escuta crítica do micro-loop tem ZERO fala no leitor de telas!
                    if audio_engine and project:
                        audio_engine.preview_cut_boundary_microloop(project)
                    spoken = ""
                elif k_lower in ("arrowdown", "down"):
                    if project and hasattr(project, "acts"):
                        found = False
                        for act in project.acts:
                            for s_idx, sc in enumerate(act.scenes):
                                for l_idx, ln in enumerate(sc.lines):
                                    if ln.id == project.selected_line_id:
                                        if l_idx + 1 < len(sc.lines):
                                            nxt = sc.lines[l_idx + 1]
                                            project.selected_line_id = nxt.id
                                            project.cursor_ms = nxt.start_ms
                                            if nxt.words:
                                                project.selected_word_id = nxt.words[0].id
                                            spoken = f"Fala de {nxt.speaker}: {nxt.text}"
                                        elif s_idx + 1 < len(act.scenes):
                                            nxt_sc = act.scenes[s_idx + 1]
                                            project.selected_scene_id = nxt_sc.id
                                            if nxt_sc.lines:
                                                nxt = nxt_sc.lines[0]
                                                project.selected_line_id = nxt.id
                                                project.cursor_ms = nxt.start_ms
                                                if nxt.words:
                                                    project.selected_word_id = nxt.words[0].id
                                                spoken = f"Entrando na {nxt_sc.title}. Fala de {nxt.speaker}: {nxt.text}"
                                        found = True
                                        break
                                if found:
                                    break
                            if found:
                                break
                        if not found and project.acts and project.acts[0].scenes and project.acts[0].scenes[0].lines:
                            ln0 = project.acts[0].scenes[0].lines[0]
                            project.selected_line_id = ln0.id
                            project.cursor_ms = ln0.start_ms
                            spoken = f"Fala de {ln0.speaker}: {ln0.text}"
                elif k_lower in ("arrowup", "up"):
                    if project and hasattr(project, "acts"):
                        found = False
                        for act in project.acts:
                            for s_idx, sc in enumerate(act.scenes):
                                for l_idx, ln in enumerate(sc.lines):
                                    if ln.id == project.selected_line_id:
                                        if l_idx > 0:
                                            prev_ln = sc.lines[l_idx - 1]
                                            project.selected_line_id = prev_ln.id
                                            project.cursor_ms = prev_ln.start_ms
                                            if prev_ln.words:
                                                project.selected_word_id = prev_ln.words[0].id
                                            spoken = f"Fala de {prev_ln.speaker}: {prev_ln.text}"
                                        elif s_idx > 0:
                                            prev_sc = act.scenes[s_idx - 1]
                                            project.selected_scene_id = prev_sc.id
                                            if prev_sc.lines:
                                                prev_ln = prev_sc.lines[-1]
                                                project.selected_line_id = prev_ln.id
                                                project.cursor_ms = prev_ln.start_ms
                                                if prev_ln.words:
                                                    project.selected_word_id = prev_ln.words[0].id
                                                spoken = f"Retornando à {prev_sc.title}. Fala de {prev_ln.speaker}: {prev_ln.text}"
                                        found = True
                                        break
                                if found:
                                    break
                            if found:
                                break
                elif k_lower in ("arrowright", "right"):
                    if audio_engine and project:
                        sc, line, word = audio_engine.find_word_by_id(project, project.selected_word_id)
                        if line and line.words:
                            w_idx = next(
                                (i for i, w in enumerate(line.words) if w.id == project.selected_word_id),
                                -1,
                            )
                            nxt_w = line.words[min(len(line.words) - 1, w_idx + 1)]
                            project.selected_word_id = nxt_w.id
                            project.cursor_ms = nxt_w.start_ms
                            anchored = [e.name for e in (sc.scene_events if sc else []) if e.anchor_word_id == nxt_w.id]
                            sfx_note = f". Âncora ativa: {', '.join(anchored)}" if anchored else ""
                            spoken = f"{nxt_w.text}{sfx_note}"
                elif k_lower in ("arrowleft", "left"):
                    if audio_engine and project:
                        sc, line, word = audio_engine.find_word_by_id(project, project.selected_word_id)
                        if line and line.words:
                            w_idx = next(
                                (i for i, w in enumerate(line.words) if w.id == project.selected_word_id),
                                0,
                            )
                            prev_w = line.words[max(0, w_idx - 1)]
                            project.selected_word_id = prev_w.id
                            project.cursor_ms = prev_w.start_ms
                            anchored = [e.name for e in (sc.scene_events if sc else []) if e.anchor_word_id == prev_w.id]
                            sfx_note = f". Âncora ativa: {', '.join(anchored)}" if anchored else ""
                            spoken = f"{prev_w.text}{sfx_note}"
                elif k_lower in ("ctrl+backspace", "control+backspace"):
                    if project and hasattr(project, "acts"):
                        from backend.main import delete_lines_from_project
                        flat_lines = [ln for a in project.acts for sc in a.scenes for ln in sc.lines]
                        if sel_line_anchor is not None and sel_line_focus is not None and flat_lines:
                            lo = max(0, min(sel_line_anchor, sel_line_focus))
                            hi = min(len(flat_lines) - 1, max(sel_line_anchor, sel_line_focus))
                            target_ids = [ln.id for ln in flat_lines[lo : hi + 1]]
                        else:
                            target_ids = [project.selected_line_id] if getattr(project, "selected_line_id", None) else []
                        if app_state and hasattr(app_state, "push_undo") and target_ids:
                            label = "Exclusão de fala" if len(target_ids) == 1 else f"Exclusão de {len(target_ids)} falas"
                            app_state.push_undo(label)
                        res = delete_lines_from_project(project, target_ids, audio_engine)
                        sel_line_anchor = None
                        sel_line_focus = None
                        sel_word_anchor = None
                        sel_word_focus = None
                        spoken = res.get("spoken", "Fala apagada.")
                elif k_lower in ("tab", "shift+tab"):
                    if current_focus == "voice-profile-search-input":
                        spoken = "Navegando entre campos do Construtor de Perfil de Voz."
                    elif project and hasattr(project, "acts"):
                        all_scenes = [sc for a in project.acts for sc in a.scenes]
                        cur_sc = next((sc for sc in all_scenes if sc.id == project.selected_scene_id), None)
                        if cur_sc is None and all_scenes:
                            cur_sc = all_scenes[0]
                        events = (getattr(cur_sc, "scene_events", None) or []) if cur_sc else []
                        if not events:
                            spoken = "Nenhum efeito sonoro ancorado nesta cena. Use a tecla E numa palavra para ancorar um efeito."
                        else:
                            is_shift = k_lower.startswith("shift+")
                            sim_sfx_idx = (
                                (len(events) - 1 if sim_sfx_idx <= 0 else sim_sfx_idx - 1)
                                if is_shift
                                else (0 if sim_sfx_idx < 0 else (sim_sfx_idx + 1) % len(events))
                            )
                            ev = events[sim_sfx_idx]
                            gain_db = float(getattr(ev, "gain_db", 0.0) or 0.0)
                            found_ln = None
                            found_w = None
                            if cur_sc and getattr(ev, "anchor_word_id", None):
                                for ln in cur_sc.lines:
                                    for w in ln.words:
                                        if w.id == ev.anchor_word_id:
                                            found_ln = ln
                                            found_w = w
                                            break
                                    if found_w:
                                        break
                            if found_ln is not None and found_w is not None:
                                project.selected_scene_id = cur_sc.id
                                project.selected_line_id = found_ln.id
                                project.selected_word_id = found_w.id
                                project.cursor_ms = found_w.start_ms
                                spoken = (
                                    f'Efeito Ancorado {sim_sfx_idx + 1} de {len(events)}: {ev.name} '
                                    f'na palavra "{found_w.text}" ({found_ln.speaker}, volume {gain_db:+.1f} dB).'
                                )
                            else:
                                spoken = (
                                    f"Efeito Ancorado {sim_sfx_idx + 1} de {len(events)}: {ev.name} "
                                    f"na cena (volume {gain_db:+.1f} dB)."
                                )
                elif k_lower in ("ctrl+tab", "control+tab"):
                    if project and hasattr(project, "acts"):
                        all_scenes = [sc for a in project.acts for sc in a.scenes]
                        cur_sc = next((sc for sc in all_scenes if sc.id == project.selected_scene_id), None)
                        if cur_sc is None and all_scenes:
                            cur_sc = all_scenes[0]
                        events = (getattr(cur_sc, "scene_events", None) or []) if cur_sc else []
                        if not events:
                            spoken = "Nenhum efeito sonoro ancorado nesta cena. Use a tecla E numa palavra para ancorar um efeito."
                        else:
                            current_focus = "cycle-dropdown-search-input"
                            spoken = (
                                f"Efeitos Sonoros Ancorados na Cena ({len(events)} opções). "
                                "Digite para pesquisar ou use setas e Enter."
                            )
                elif k_lower in ("shift+delete", "shift+del"):
                    from backend.main import SfxRemoveRequest, remove_anchored_sfx
                    res = remove_anchored_sfx(
                        SfxRemoveRequest(
                            word_id=getattr(project, "selected_word_id", None) if project else None,
                            scene_id=getattr(project, "selected_scene_id", None) if project else None,
                            active_panel=panel,
                        )
                    )
                    if res.get("ok"):
                        sim_sfx_idx = -1
                    spoken = res.get("spoken", "")
                elif k_lower in ("delete", "backspace"):
                    if sel_line_anchor is not None and sel_line_focus is not None and project and hasattr(project, "acts"):
                        from backend.main import delete_lines_from_project
                        flat_lines = [ln for a in project.acts for sc in a.scenes for ln in sc.lines]
                        lo = max(0, min(sel_line_anchor, sel_line_focus))
                        hi = min(len(flat_lines) - 1, max(sel_line_anchor, sel_line_focus))
                        target_ids = [ln.id for ln in flat_lines[lo : hi + 1]]
                        if app_state and hasattr(app_state, "push_undo") and target_ids:
                            label = "Exclusão de fala" if len(target_ids) == 1 else f"Exclusão de {len(target_ids)} falas"
                            app_state.push_undo(label)
                        res = delete_lines_from_project(project, target_ids, audio_engine)
                        sel_line_anchor = None
                        sel_line_focus = None
                        spoken = res.get("spoken", "Fala apagada.")
                    elif audio_engine and project:
                        res = audio_engine.delete_word_or_selection_with_ripple(project)
                        spoken = res.get("spoken", "")
                elif k_lower in ("f12",):
                    evt = self.flag_user_bug(
                        note=step.get("note", "Marcador de simulação"),
                        active_panel=panel,
                        cursor_ms=getattr(project, "cursor_ms", 0) if project else 0,
                        project_snapshot=project.model_dump() if project else {},
                    )
                    spoken = f"Marcador de Bug F12 gravado para o Agente de IA: {evt.summary}"
                elif k_lower in ("home", "end", "ctrl+home", "control+home", "ctrl+end", "control+end", "shift+home", "shift+end", "ctrl+shift+home", "control+shift+home", "ctrl+shift+end", "control+shift+end"):
                    raw_mods = [str(m).lower() for m in (step.get("modifiers") or [])]
                    is_ctrl = bool(step.get("ctrl")) or ("ctrl" in k_lower) or ("control" in k_lower) or ("ctrl" in raw_mods) or ("control" in raw_mods)
                    is_shift = bool(step.get("shift")) or ("shift" in k_lower) or ("shift" in raw_mods)
                    is_end = k_lower.endswith("end")
                    if project and hasattr(project, "acts"):
                        all_scenes = [sc for a in project.acts for sc in a.scenes]
                        cur_sc = next((sc for sc in all_scenes if sc.id == project.selected_scene_id), None)
                        if cur_sc is None:
                            cur_sc = next(
                                (sc for sc in all_scenes if any(ln.id == project.selected_line_id for ln in sc.lines)),
                                all_scenes[0] if all_scenes else None,
                            )
                        cur_ln = (
                            next((ln for ln in cur_sc.lines if ln.id == project.selected_line_id), cur_sc.lines[0] if (cur_sc and cur_sc.lines) else None)
                            if cur_sc
                            else None
                        )
                        if is_ctrl and is_shift and cur_sc and cur_sc.lines and cur_ln:
                            flat_lines = [ln for sc in all_scenes for ln in sc.lines]
                            cur_global = next((i for i, ln in enumerate(flat_lines) if ln.id == cur_ln.id), 0)
                            if sel_line_anchor is None:
                                sel_line_anchor = cur_global
                            target_ln = cur_sc.lines[-1] if is_end else cur_sc.lines[0]
                            target_global = next((i for i, ln in enumerate(flat_lines) if ln.id == target_ln.id), cur_global)
                            sel_line_focus = target_global
                            lo = min(sel_line_anchor, sel_line_focus)
                            hi = max(sel_line_anchor, sel_line_focus)
                            project.selected_scene_id = cur_sc.id
                            project.selected_line_id = target_ln.id
                            if target_ln.words:
                                w_target = target_ln.words[-1] if is_end else target_ln.words[0]
                                project.selected_word_id = w_target.id
                                project.cursor_ms = w_target.start_ms
                            else:
                                project.cursor_ms = target_ln.start_ms
                            project.selection_start_ms = flat_lines[lo].start_ms
                            project.selection_end_ms = flat_lines[hi].end_ms
                            n_sel = hi - lo + 1
                            edge = f"Fim da {cur_sc.title}" if is_end else f"Início da {cur_sc.title}"
                            sel_txt = "1 fala selecionada" if n_sel == 1 else f"{n_sel} falas selecionadas"
                            spoken = f"{edge}. {target_ln.speaker}: {target_ln.text} — {sel_txt}."
                        elif is_ctrl and cur_sc and cur_sc.lines:
                            target_ln = cur_sc.lines[-1] if is_end else cur_sc.lines[0]
                            target_l_idx = (len(cur_sc.lines) - 1) if is_end else 0
                            project.selected_scene_id = cur_sc.id
                            project.selected_line_id = target_ln.id
                            if target_ln.words:
                                w_target = target_ln.words[-1] if is_end else target_ln.words[0]
                                project.selected_word_id = w_target.id
                                project.cursor_ms = w_target.start_ms
                            else:
                                project.cursor_ms = target_ln.start_ms
                            edge = f"Fim da {cur_sc.title}" if is_end else f"Início da {cur_sc.title}"
                            spoken = f"{edge}. {target_ln.speaker}: {target_ln.text} ({target_l_idx + 1} de {len(cur_sc.lines)})."
                        elif is_shift and cur_ln and cur_ln.words:
                            cur_w_idx = next(
                                (i for i, w in enumerate(cur_ln.words) if w.id == project.selected_word_id), 0
                            )
                            if sel_word_anchor is None or sel_word_line_id != cur_ln.id:
                                sel_word_anchor = cur_w_idx
                                sel_word_line_id = cur_ln.id
                            sel_word_focus = (len(cur_ln.words) - 1) if is_end else 0
                            lo = min(sel_word_anchor, sel_word_focus)
                            hi = max(sel_word_anchor, sel_word_focus)
                            span = cur_ln.words[lo : hi + 1]
                            w_target = cur_ln.words[sel_word_focus]
                            project.selected_word_id = w_target.id
                            project.cursor_ms = w_target.start_ms
                            project.selection_start_ms = span[0].start_ms
                            project.selection_end_ms = span[-1].end_ms
                            n_sel = len(span)
                            label = "palavra" if n_sel == 1 else "palavras"
                            spoken = f'{w_target.text} — seleção: "{" ".join(w.text for w in span)}" ({n_sel} {label})'
                        elif cur_ln and cur_ln.words:
                            w_target = cur_ln.words[-1] if is_end else cur_ln.words[0]
                            project.selected_word_id = w_target.id
                            project.cursor_ms = w_target.start_ms
                            anchored = [e.name for e in (cur_sc.scene_events if cur_sc else []) if e.anchor_word_id == w_target.id]
                            sfx_note = f". Âncora ativa: {', '.join(anchored)}" if anchored else ""
                            spoken = f"{w_target.text}{sfx_note}"
                elif k_lower.startswith("alt+"):
                    panel_num = k_lower.replace("alt+", "")
                    panel_map = {
                        "1": "SCRIPT",
                        "2": "SFX_LIBRARIAN",
                        "3": "MIXER",
                        "4": "VST_RACK",
                        "5": "SETTINGS",
                    }
                    if panel_num in panel_map:
                        panel = panel_map[panel_num]
                        spoken = f"Painel {panel} ativado."
                        current_focus = f"panel-{panel.lower()}-focus"
                    elif panel_num in ("arrowup", "up", "arrowdown", "down", "shift+arrowup", "shift+up", "shift+arrowdown", "shift+down"):
                        is_up = "up" in panel_num
                        step_db = 3.0 if "shift" in panel_num else 1.0
                        delta_db = step_db if is_up else -step_db
                        from backend.main import ScriptAdjustVolumeRequest, adjust_script_volume
                        sel_kind = "none"
                        s_wid = None
                        e_wid = None
                        l_ids = None
                        if sel_line_anchor is not None and sel_line_focus is not None and project and hasattr(project, "acts"):
                            flat_lines = [ln for a in project.acts for sc in a.scenes for ln in sc.lines]
                            if flat_lines:
                                lo = max(0, min(sel_line_anchor, sel_line_focus))
                                hi = min(len(flat_lines) - 1, max(sel_line_anchor, sel_line_focus))
                                sel_kind = "lines"
                                l_ids = [ln.id for ln in flat_lines[lo : hi + 1]]
                        elif sel_word_anchor is not None and sel_word_focus is not None and sel_word_line_id and audio_engine and project:
                            _, w_ln = audio_engine.find_line_by_id(project, sel_word_line_id)
                            if w_ln and w_ln.words:
                                lo = max(0, min(sel_word_anchor, sel_word_focus))
                                hi = min(len(w_ln.words) - 1, max(sel_word_anchor, sel_word_focus))
                                sel_kind = "words"
                                s_wid = w_ln.words[lo].id
                                e_wid = w_ln.words[hi].id
                        res = adjust_script_volume(
                            ScriptAdjustVolumeRequest(
                                line_id=getattr(project, "selected_line_id", None) if project else None,
                                word_id=getattr(project, "selected_word_id", None) if project else None,
                                delta_db=delta_db,
                                selection_kind=sel_kind,
                                start_word_id=s_wid,
                                end_word_id=e_wid,
                                line_ids=l_ids,
                                active_panel=panel,
                                auto_preview=False,
                            )
                        )
                        spoken = res.get("limit_spoken") if res.get("hit_limit") else ""
                    elif panel_num in ("arrowleft", "left", "arrowright", "right", "shift+arrowleft", "shift+left", "shift+arrowright", "shift+right"):
                        is_right = "right" in panel_num
                        step_ms = 500 if "shift" in panel_num else 100
                        delta_ms = step_ms if is_right else -step_ms
                        from backend.main import ScriptAdjustTimingRequest, adjust_script_timing
                        res = adjust_script_timing(
                            ScriptAdjustTimingRequest(
                                line_id=getattr(project, "selected_line_id", None) if project else None,
                                delta_ms=delta_ms,
                                auto_preview=False,
                                active_panel=panel,
                            )
                        )
                        spoken = res.get("limit_spoken") if res.get("hit_limit") else ""
                    elif panel_num in ("c",):
                        current_focus = "scene-manager-list"
                        spoken = "Gerenciador de Cenas aberto. Use Setas para navegar, Insert para nova cena, D para dividir, M para fundir, Alt+Cima/Baixo para reordenar e Enter para ir à cena."
                    else:
                        msg = f"Tecla '{key}' não tratada (<100ms sem resposta)"
                        anomalies.append(msg)
                        all_anomalies.append(msg)
                        self.record_event(
                            {
                                "category": "ANOMALY",
                                "source": "SIMULATOR",
                                "active_panel": panel,
                                "key_combo": key,
                                "cursor_ms": getattr(project, "cursor_ms", 0) if project else 0,
                                "summary": f"ALERTA DE LATÊNCIA: Tecla '{key}' não tratada (<100ms sem resposta).",
                                "details": {"step": step, "step_index": idx},
                            },
                            force=True,
                        )
                elif k_lower in ("ctrl+z", "control+z"):
                    if app_state and hasattr(app_state, "undo_stack") and app_state.undo_stack:
                        entry = app_state.undo_stack.pop()
                        if not hasattr(app_state, "redo_stack"):
                            app_state.redo_stack = []
                        import copy
                        app_state.redo_stack.append({
                            "label": entry["label"],
                            "snapshot": copy.deepcopy(app_state.project.model_dump()),
                        })
                        from backend.models.project import ProjectModel
                        app_state.project = ProjectModel.model_validate(entry["snapshot"])
                        project = app_state.project
                        if hasattr(app_state, "audio_engine") and app_state.audio_engine:
                            app_state.audio_engine.invalidate_mix_cache()
                        if hasattr(app_state, "auto_save"):
                            app_state.auto_save()
                        spoken = f"Desfeito: {entry['label']}."
                    else:
                        spoken = "Nada para desfazer."
                elif k_lower in ("ctrl+y", "control+y", "ctrl+shift+z", "control+shift+z"):
                    if app_state and hasattr(app_state, "redo_stack") and app_state.redo_stack:
                        entry = app_state.redo_stack.pop()
                        if not hasattr(app_state, "undo_stack"):
                            app_state.undo_stack = []
                        import copy
                        app_state.undo_stack.append({
                            "label": entry["label"],
                            "snapshot": copy.deepcopy(app_state.project.model_dump()),
                        })
                        from backend.models.project import ProjectModel
                        app_state.project = ProjectModel.model_validate(entry["snapshot"])
                        project = app_state.project
                        if hasattr(app_state, "audio_engine") and app_state.audio_engine:
                            app_state.audio_engine.invalidate_mix_cache()
                        if hasattr(app_state, "auto_save"):
                            app_state.auto_save()
                        spoken = f"Refeito: {entry['label']}."
                    else:
                        spoken = "Nada para refazer."
                elif k_lower in ("escape", "esc"):
                    if current_focus == "voice-profile-search-input":
                        current_focus = "voice-design-prompt-input"
                        spoken = "Construtor de Perfil de Voz fechado. De volta ao campo de Prompt do Voice Design."
                        results.append(
                            {
                                "step": idx,
                                "action": action,
                                "key": key,
                                "command": cmd,
                                "spoken": spoken,
                                "active_element_id": current_focus,
                                "focus_after": current_focus,
                                "anomalies": anomalies,
                            }
                        )
                        spoken_transcript.append(spoken)
                        continue
                    if current_focus in ("insert-lines-textarea", "cycle-dropdown-search-input", "cmd-palette-input"):
                        current_focus = "script-timeline-focus-zone"
                    sel_word_anchor = None
                    sel_word_focus = None
                    sel_line_anchor = None
                    sel_line_focus = None
                    had_sel = bool(
                        project
                        and getattr(project, "selection_start_ms", None) is not None
                        and getattr(project, "selection_end_ms", None) is not None
                    )
                    if project is not None:
                        project.selection_start_ms = None
                        project.selection_end_ms = None
                    spoken = "Seleção removida." if had_sel else "Nenhuma seleção ativa."
                elif k_lower in ("shift+arrowright", "shift+right", "shift+arrowleft", "shift+left"):
                    step_dir = 1 if "right" in k_lower else -1
                    if audio_engine and project:
                        _, line, _w = audio_engine.find_word_by_id(project, project.selected_word_id)
                        if line is None:
                            _, line = audio_engine.find_line_by_id(project, project.selected_line_id)
                        if line and line.words:
                            cur_idx = next(
                                (i for i, w in enumerate(line.words) if w.id == project.selected_word_id), 0
                            )
                            if sel_word_anchor is None or sel_word_line_id != line.id:
                                sel_word_anchor = cur_idx
                                sel_word_focus = cur_idx
                                sel_word_line_id = line.id
                            sel_word_focus = max(0, min(len(line.words) - 1, (sel_word_focus or 0) + step_dir))
                            lo = min(sel_word_anchor, sel_word_focus)
                            hi = max(sel_word_anchor, sel_word_focus)
                            span = line.words[lo : hi + 1]
                            project.selected_word_id = line.words[sel_word_focus].id
                            project.selected_line_id = line.id
                            project.cursor_ms = line.words[sel_word_focus].start_ms
                            project.selection_start_ms = span[0].start_ms
                            project.selection_end_ms = span[-1].end_ms
                            n_sel = len(span)
                            label = "palavra" if n_sel == 1 else "palavras"
                            spoken = f'Selecionado: "{" ".join(w.text for w in span)}" ({n_sel} {label})'
                        else:
                            spoken = "Nenhuma palavra para selecionar."
                    else:
                        spoken = "Seleção de palavras estendida."
                elif k_lower in ("shift+arrowdown", "shift+down", "shift+arrowup", "shift+up"):
                    step_dir = 1 if "down" in k_lower else -1
                    if project and hasattr(project, "acts"):
                        flat_lines = [ln for a in project.acts for sc in a.scenes for ln in sc.lines]
                        if flat_lines:
                            cur_idx = next(
                                (i for i, ln in enumerate(flat_lines) if ln.id == project.selected_line_id), 0
                            )
                            if sel_line_anchor is None:
                                sel_line_anchor = cur_idx
                                sel_line_focus = cur_idx
                            sel_line_focus = max(0, min(len(flat_lines) - 1, (sel_line_focus or 0) + step_dir))
                            lo = min(sel_line_anchor, sel_line_focus)
                            hi = max(sel_line_anchor, sel_line_focus)
                            focus_ln = flat_lines[sel_line_focus]
                            project.selected_line_id = focus_ln.id
                            project.cursor_ms = focus_ln.start_ms
                            if focus_ln.words:
                                project.selected_word_id = focus_ln.words[0].id
                            n_sel = hi - lo + 1
                            spoken = "1 fala selecionada" if n_sel == 1 else f"{n_sel} falas selecionadas"
                        else:
                            spoken = "Nenhuma fala para selecionar."
                    else:
                        spoken = "Seleção de falas estendida."
                elif k_lower in ("a", "shift+a"):
                    if panel == "COMMUNITY_VOICES":
                        spoken = "Filtro de sotaque alternado."
                    elif k_lower == "shift+a":
                        if audio_engine and project and getattr(project, "selected_line_id", None):
                            if app_state and hasattr(app_state, "push_undo"):
                                app_state.push_undo(f"Alinhar coro ({project.selected_line_id})")
                            res = audio_engine.align_multi_track_chorus(
                                project,
                                line_id=project.selected_line_id,
                                direction=1,
                                auto_play=False,
                            )
                            if not res.get("ok") and app_state and getattr(app_state, "undo_stack", None):
                                app_state.undo_stack.pop()
                            spoken = res.get("spoken", "Alinhamento de coro alternado.")
                        else:
                            spoken = "Alinhamento de coro alternado."
                    else:
                        msg = f"Tecla '{key}' não tratada (<100ms sem resposta)"
                        anomalies.append(msg)
                        all_anomalies.append(msg)
                        self.record_event(
                            {
                                "category": "ANOMALY",
                                "source": "SIMULATOR",
                                "active_panel": panel,
                                "key_combo": key,
                                "cursor_ms": getattr(project, "cursor_ms", 0) if project else 0,
                                "summary": f"ALERTA DE LATÊNCIA: Tecla '{key}' não tratada (<100ms sem resposta).",
                                "details": {"step": step, "step_index": idx},
                            },
                            force=True,
                        )
                elif k_lower in ("ctrl+a", "control+a"):
                    current_focus = "cycle-dropdown-search-input"
                    if panel == "COMMUNITY_VOICES":
                        spoken = "Menu de Sotaque aberto. Digite para filtrar opções ou use setas e Enter."
                    else:
                        spoken = "Menu de Alinhamento de Coro aberto. Digite para filtrar 3 opções (Técnica 1 Frases, Técnica 3 Sub-blocos, Original) ou use setas e Enter."
                elif k_lower in ("u",):
                    spoken = "Fila de geração vazia."
                elif k_lower in ("h",):
                    current_focus = "script-timeline-focus-zone"
                    line = None
                    if audio_engine and project and getattr(project, "selected_line_id", None):
                        _, line = audio_engine.find_line_by_id(project, project.selected_line_id)
                    if line is not None:
                        import re as _re
                        spk_key = (line.speakers[0] if line.speakers else line.speaker or "").strip().upper()
                        cast = None
                        if project is not None and spk_key:
                            cast = project.voice_cast.get(spk_key) or next(
                                (v for k2, v in project.voice_cast.items() if k2.upper() == spk_key), None
                            )
                        voice_name = cast.voice_name if cast else "voz padrão"
                        tag_m = _re.match(r"^\s*((?:\[[^\]]*\]\s*)+)", line.text or "")
                        tags = _re.findall(r"\[([^\]]*)\]", tag_m.group(1)) if tag_m else []
                        tags_txt = ", ".join(tags) if tags else "nenhuma"
                        gain_val = float(getattr(line, "gain_db", 0.0) or 0.0)
                        spoken = f"Fala de {line.speaker}. Voz: {voice_name}. Volume: {gain_val:+.1f} dB. Tags de instrução: {tags_txt}."
                    else:
                        spoken = "Nenhuma fala selecionada."
                elif k_lower in ("insert", "shift+insert"):
                    before = k_lower.startswith("shift+")
                    line = None
                    if audio_engine and project and getattr(project, "selected_line_id", None):
                        _, line = audio_engine.find_line_by_id(project, project.selected_line_id)
                    spk = line.speaker if line is not None else "NARRADOR"
                    current_focus = "insert-lines-textarea"
                    spoken = (
                        f"Inserir falas {'antes' if before else 'depois'} da fala de {spk}. "
                        f"Digite o roteiro e pressione Ctrl+Enter para confirmar ou Escape para cancelar."
                    )
                elif k_lower == "v":
                    current_focus = "voice-catalog-search-input"
                    spoken = "Hub de Vozes ElevenLabs aberto (0 créditos). Aba 1: Minhas Vozes Salvas."
                elif k_lower in ("ctrl+1", "control+1") and panel in ("VOICE_EXPLORER", "VOICE_DESIGN", "SCRIPT"):
                    current_focus = "voice-catalog-search-input"
                    spoken = "Aba 1: Minhas Vozes Salvas ativada."
                elif k_lower in ("ctrl+2", "control+2") and panel in ("VOICE_EXPLORER", "VOICE_DESIGN", "SCRIPT"):
                    current_focus = "community-voice-search-input"
                    spoken = "Aba 2: Biblioteca da Comunidade ativada."
                elif k_lower in ("ctrl+3", "control+3") and panel in ("VOICE_EXPLORER", "VOICE_DESIGN", "SCRIPT"):
                    current_focus = "voice-design-prompt-input"
                    spoken = "Aba 3: Criar Voz por Prompt (Voice Design) ativada."
                elif k_lower in ("f6", "ctrl+p", "control+p") and (
                    panel in ("VOICE_EXPLORER", "VOICE_DESIGN")
                    or current_focus in ("voice-design-prompt-input", "voice-design-sample-text-input")
                ):
                    current_focus = "voice-profile-search-input"
                    spoken = (
                        "Construtor de Perfil de Voz aberto (5 seções, 14 atributos). "
                        "Use Tab para navegar entre os campos, Setas e Espaço nas listas de seleção e Ctrl+Enter para aplicar ao Prompt."
                    )
                else:
                    # Tecla sem handler configurado
                    msg = f"Tecla '{key}' não tratada (<100ms sem resposta)"
                    anomalies.append(msg)
                    all_anomalies.append(msg)
                    self.record_event(
                        {
                            "category": "ANOMALY",
                            "source": "SIMULATOR",
                            "active_panel": panel,
                            "key_combo": key,
                            "cursor_ms": getattr(project, "cursor_ms", 0) if project else 0,
                            "summary": f"ALERTA DE LATÊNCIA: Tecla '{key}' não tratada (<100ms sem resposta).",
                            "details": {"step": step, "step_index": idx},
                        },
                        force=True,
                    )

            elif action in ("CMD", "COMMAND"):
                if cmd is not None and command_parser and project:
                    res = command_parser.execute(str(cmd), project)
                    spoken = res.get("spoken", "")
                elif cmd is not None:
                    spoken = f"Comando '{cmd}' executado."

            elif action in ("FOCUS", "FOCUS_CHANGE"):
                if target_id and target_id.lower() not in ("", "body", "document.body", "null"):
                    spoken = f"Foco direcionado para #{target_id}."
                    current_focus = target_id
            else:
                msg = f"Ação '{action}' não suportada pelo simulador"
                anomalies.append(msg)
                all_anomalies.append(msg)
                self.record_event(
                    {
                        "category": "ANOMALY",
                        "source": "SIMULATOR",
                        "active_panel": panel,
                        "cursor_ms": getattr(project, "cursor_ms", 0) if project else 0,
                        "summary": f"ALERTA DE ANOMALIA: {msg}",
                        "details": {"step": step, "step_index": idx},
                    },
                    force=True,
                )

            if spoken:
                spoken_transcript.append(spoken)

            step_res = {
                "step": idx,
                "action": action,
                "key": key,
                "command": cmd,
                "spoken": spoken,
                "active_element_id": current_focus,
                "focus_after": current_focus,
                "cursor_ms_after": getattr(project, "cursor_ms", 0) if project else 0,
                "anomalies": anomalies,
            }
            results.append(step_res)

            # Grava na Caixa-Preta se solicitado
            if step.get("record_in_flight_recorder", True):
                self.record_event(
                    {
                        "category": "SIMULATION_STEP",
                        "source": "SIMULATOR",
                        "active_panel": panel,
                        "active_element_id": current_focus,
                        "key_combo": key,
                        "nvda_spoken_text": spoken,
                        "cursor_ms": getattr(project, "cursor_ms", 0) if project else 0,
                        "summary": f"Simulação [{action}]: {key or cmd or target_id} -> {spoken}",
                        "details": {"step": step, "result": step_res},
                    },
                    force=True,
                )

        return {
            "status": "ok",
            "ok": True,
            "scenario_name": scenario_name,
            "total_steps": len(steps),
            "results": results,
            "spoken_transcript": spoken_transcript,
            "anomalies_detected": len(all_anomalies),
            "anomalies": all_anomalies,
            "final_cursor_ms": getattr(project, "cursor_ms", 0) if project else 0,
            "final_focused_element_id": current_focus,
        }


class DiagnosticInspectionDaemon:
    """
    Servidor HTTP secundário leve rodando em porta dedicada (127.0.0.1:8766)
    para inspeção de telemetria e simulação sem interferir no tráfego principal.
    """

    def __init__(
        self,
        telemetry_service: AgentTelemetryService,
        host: str = "127.0.0.1",
        port: int = 8766,
    ) -> None:
        self.telemetry = telemetry_service
        self.host = host
        self.port = port
        self.server: Optional[Any] = None
        self.thread: Optional[threading.Thread] = None
        self._sock: Optional[Any] = None
        self._lock = threading.Lock()

    def start(
        self,
        get_project_cb: Optional[Any] = None,
        audio_engine: Optional[Any] = None,
        command_parser: Optional[Any] = None,
    ) -> bool:
        with self._lock:
            if self.server is not None and getattr(self.server, "started", False):
                return True
            try:
                from fastapi import FastAPI
                import uvicorn

                diag_app = FastAPI(title="Echosphere Agent Diagnostic Bridge", version="1.0.0")

                @diag_app.get("/health")
                def health():
                    return {
                        "status": "ok",
                        "service": "echosphere-agent-diagnostic",
                        "port": self.port,
                    }

                @diag_app.get("/agent/diagnostic/summary")
                def summary():
                    return self.telemetry.get_agent_summary()

                @diag_app.get("/agent/diagnostic/timeline")
                def timeline(last_n: int = 100, category: Optional[str] = None):
                    return {
                        "enabled": self.telemetry.enabled,
                        "events": self.telemetry.get_timeline(last_n=last_n, category=category),
                    }

                @diag_app.get("/agent/diagnostic/snapshot")
                def snapshot():
                    proj = get_project_cb() if get_project_cb else None
                    return {
                        "telemetry_enabled": self.telemetry.enabled,
                        "project": proj.model_dump() if proj else {},
                        "recent_anomalies": [a.model_dump() for a in self.telemetry.detected_anomalies[-10:]],
                        "user_bug_markers": [m.model_dump() for m in self.telemetry.user_bug_markers],
                    }

                @diag_app.post("/agent/diagnostic/simulate")
                def simulate(req: Dict[str, Any]):
                    proj = get_project_cb() if get_project_cb else None
                    steps = req.get("steps", [])
                    scenario_name = req.get("scenario_name", "Simulação de Diagnóstico")
                    return self.telemetry.simulate_steps(
                        project=proj,
                        audio_engine=audio_engine,
                        command_parser=command_parser,
                        steps=steps,
                        scenario_name=scenario_name,
                    )

                @diag_app.post("/agent/diagnostic/clear")
                def clear():
                    return self.telemetry.clear_logs()

                import socket

                # Testa se a porta já está aberta e respondendo
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.settimeout(0.2)
                    if s.connect_ex((self.host, self.port)) == 0:
                        return True

                config = uvicorn.Config(
                    app=diag_app,
                    host=self.host,
                    port=self.port,
                    log_level="error",
                )
                try:
                    sock = config.bind_socket()
                    self._sock = sock
                except Exception:
                    return False

                self.server = uvicorn.Server(config)

                def _run_daemon_server() -> None:
                    try:
                        self.server.run(sockets=[sock])
                    except (SystemExit, Exception):
                        pass

                self.thread = threading.Thread(target=_run_daemon_server, daemon=True)
                self.thread.start()

                # Aguarda até 1s para o servidor subir
                for _ in range(20):
                    if getattr(self.server, "started", False):
                        break
                    time.sleep(0.05)
                return True
            except Exception:
                if self._sock is not None:
                    try:
                        self._sock.close()
                    except Exception:
                        pass
                    self._sock = None
                self.server = None
                self.thread = None
                return False

    def stop(self) -> None:
        with self._lock:
            if self.server is not None:
                self.server.should_exit = True
                if self.thread is not None and self.thread.is_alive():
                    self.thread.join(timeout=1.0)
                if getattr(self, "_sock", None) is not None:
                    try:
                        self._sock.close()
                    except Exception:
                        pass
                    self._sock = None
                self.server = None
                self.thread = None
