# Role: adapter
from __future__ import annotations

import json
import socket
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional
from backend.services.telemetry_models import sanitize_secrets_in_data
from backend.services.agent_telemetry import AgentTelemetryService


class StudioEngineBridge:
    """Ponte de controle ativo bidirecional e observabilidade com fallback em memória."""

    def __init__(
        self,
        base_dir: Path,
        host: str = "127.0.0.1",
        ipc_port: int = 8766,
        api_port: int = 8765,
    ) -> None:
        self.base_dir = Path(base_dir)
        self.host = host
        self.ipc_port = ipc_port
        self.api_port = api_port
        self._fallback_service: Optional[AgentTelemetryService] = None
        self._offline_engine: Optional[Any] = None
        self._offline_parser: Optional[Any] = None

    def _get_fallback_service(self) -> AgentTelemetryService:
        if self._fallback_service is None:
            self._fallback_service = AgentTelemetryService(self.base_dir)
            self._fallback_service.set_enabled(True)
        return self._fallback_service

    def _get_offline_components(self) -> tuple[Any, Any]:
        if self._offline_engine is None or self._offline_parser is None:
            try:
                from backend.engine.audio_engine import AudioEngine
                from backend.services.sfx_librarian import SfxLibrarianService
                from backend.services.command_parser import NaturalCommandParser
                svc = self._get_fallback_service()
                self._offline_engine = AudioEngine(self.base_dir)
                sfx = SfxLibrarianService(base_dir=self.base_dir)
                self._offline_parser = NaturalCommandParser(self._offline_engine, sfx, svc)
            except Exception:
                pass
        return self._offline_engine, self._offline_parser

    def _load_offline_project(self) -> Optional[Any]:
        db_path = self.base_dir / "data" / "echosphere.db"
        if db_path.exists():
            try:
                from backend.storage.sqlite_connection import SqliteConnectionManager
                from backend.storage.project_repository import SqliteProjectRepository
                from backend.storage.app_kv_repository import SqliteAppKvRepository
                conn_mgr = SqliteConnectionManager(db_path)
                kv_repo = SqliteAppKvRepository(conn_mgr)
                proj_repo = SqliteProjectRepository(conn_mgr)

                last_cfg = kv_repo.get_config("last_project")
                if isinstance(last_cfg, dict):
                    pid = last_cfg.get("id") or last_cfg.get("project_id")
                    if pid:
                        loaded = proj_repo.load_project(str(pid))
                        if loaded:
                            return loaded[0]

                recent = proj_repo.get_most_recent_project()
                if recent:
                    return recent[0]
            except Exception:
                pass
            try:
                from backend.models.project import ProjectModel
                return ProjectModel(id="offline-default", title="Projeto Offline")
            except Exception:
                return None

        last_p = self.base_dir / "data" / "last_project.json"
        proj_path: Optional[Path] = None
        if last_p.exists():
            try:
                data = json.loads(last_p.read_text(encoding="utf-8"))
                p_str = data.get("path") or data.get("last_open_project")
                if p_str and Path(p_str).exists():
                    proj_path = Path(p_str)
            except Exception:
                pass
        if not proj_path:
            p_dir = self.base_dir / "projects"
            if p_dir.exists():
                echo_files = sorted(p_dir.glob("*.echo.json"), key=lambda f: f.stat().st_mtime, reverse=True)
                if echo_files:
                    proj_path = echo_files[0]
        if proj_path and proj_path.exists():
            try:
                from backend.models.project import ProjectModel
                raw = json.loads(proj_path.read_text(encoding="utf-8"))
                return ProjectModel.model_validate(raw)
            except Exception:
                pass
        try:
            from backend.models.project import ProjectModel
            return ProjectModel(id="offline-default", title="Projeto Offline")
        except Exception:
            return None

    def _send_ipc_request(self, payload: Dict[str, Any], timeout: float = 1.0) -> Optional[Dict[str, Any]]:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.settimeout(timeout)
                s.connect((self.host, self.ipc_port))
                msg = json.dumps(payload, ensure_ascii=False) + "\n"
                s.sendall(msg.encode("utf-8"))
                buf = ""
                while "\n" not in buf:
                    chunk = s.recv(4096)
                    if not chunk:
                        break
                    buf += chunk.decode("utf-8", errors="replace")
                if buf:
                    return json.loads(buf.strip())
        except Exception:
            return None
        return None

    def ping_ipc(self) -> Dict[str, Any]:
        resp = self._send_ipc_request({"action": "ping"})
        if resp and resp.get("ok"):
            return {"online": True, "ipc_mode": "LIVE_APP", "session_id": resp.get("session_id"), "response": resp}
        return {"online": False, "ipc_mode": "OFFLINE_FALLBACK", "session_id": "OFFLINE", "message": "Aplicativo fechado ou IPC inativo"}

    def inspect_cartridge_state(self) -> Dict[str, Any]:
        live = self._send_ipc_request({"action": "get_state"})
        if live and live.get("ok"):
            return sanitize_secrets_in_data({"live": True, "state": live.get("project_state", {}), "session_id": live.get("session_id")})
        proj = self._load_offline_project()
        if proj:
            sc_count = sum(len(a.scenes) for a in getattr(proj, "acts", []))
            ln_count = sum(len(sc.lines) for a in getattr(proj, "acts", []) for sc in a.scenes)
            state = {
                "selected_scene_id": getattr(proj, "selected_scene_id", None),
                "selected_line_id": getattr(proj, "selected_line_id", None),
                "selected_word_id": getattr(proj, "selected_word_id", None),
                "cursor_ms": getattr(proj, "cursor_ms", 0),
                "scenes_count": sc_count,
                "lines_count": ln_count,
            }
            return sanitize_secrets_in_data({"live": False, "state": state, "offline_loaded": True})
        return {"live": False, "state": {}, "error": "Nenhum projeto encontrado offline"}

    def inject_input_and_await_trace(self, key: str, panel: str = "SCRIPT", trace_id: Optional[str] = None) -> Dict[str, Any]:
        t_id = trace_id or str(uuid.uuid4())[:8]
        req = {"action": "inject_input", "key": key, "active_panel": panel, "trace_id": t_id}
        live = self._send_ipc_request(req, timeout=3.0)
        if live and live.get("ok"):
            return sanitize_secrets_in_data(live)
        service = self._get_fallback_service()
        proj = self._load_offline_project()
        eng, parser = self._get_offline_components()
        try:
            steps = [{"action": "KEY", "key": key, "active_panel": panel, "trace_id": t_id}]
            sim = service.simulate_steps(proj, eng, parser, steps, scenario_name=f"Injeção Offline {t_id}", trace_id=t_id)
        finally:
            if self._offline_engine is not None:
                try:
                    self._offline_engine.close()
                except Exception:
                    pass
                self._offline_engine = None
                self._offline_parser = None
        return sanitize_secrets_in_data({
            "ok": True, "trace_id": t_id, "session_id": service.session_id,
            "offline_fallback": True, "simulation": sim, "spoken": sim.get("spoken_transcript", []),
        })

    def execute_olc_command(self, command_text: str, trace_id: Optional[str] = None) -> Dict[str, Any]:
        t_id = trace_id or str(uuid.uuid4())[:8]
        req = {"action": "execute_command", "command_text": command_text, "trace_id": t_id}
        live = self._send_ipc_request(req, timeout=3.0)
        if live and live.get("ok"):
            return sanitize_secrets_in_data(live)
        service = self._get_fallback_service()
        proj = self._load_offline_project()
        eng, parser = self._get_offline_components()
        try:
            steps = [{"action": "CMD", "command": command_text, "trace_id": t_id}]
            sim = service.simulate_steps(proj, eng, parser, steps, scenario_name=f"Comando Offline {t_id}", trace_id=t_id)
        finally:
            if self._offline_engine is not None:
                try:
                    self._offline_engine.close()
                except Exception:
                    pass
                self._offline_engine = None
                self._offline_parser = None
        spk = sim.get("spoken_transcript", [""])[0] if sim.get("spoken_transcript") else f"Comando '{command_text}' simulado."
        return sanitize_secrets_in_data({
            "ok": True, "trace_id": t_id, "session_id": service.session_id,
            "offline_fallback": True, "command": command_text, "results": sim.get("results", []), "spoken": spk,
        })

    def manage_engine_process(self, op: str = "status") -> Dict[str, Any]:
        ping = self.ping_ipc()
        from backend.version import APP_VERSION, get_runtime_mode, is_frozen_exe
        return {
            "operation": op,
            "is_alive": ping.get("online", False),
            "ipc_mode": ping.get("ipc_mode"),
            "app_version": APP_VERSION,
            "runtime_mode": get_runtime_mode(),
            "is_frozen_exe": is_frozen_exe(),
        }
