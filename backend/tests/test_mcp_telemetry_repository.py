# Role: adapter
from __future__ import annotations

import gc
import json
import shutil
import tempfile
import time
from pathlib import Path
import pytest

from backend.services.telemetry_models import mask_api_key_str, sanitize_secrets_in_data
from backend.services.telemetry_sqlite_store import TelemetrySqliteStore
from backend.services.agent_telemetry import AgentTelemetryService
from mcp.telemetry_server.sqlite_repository import TelemetrySqliteRepository


def test_repository_and_ipc_and_f12_flow() -> None:
    tmp_dir = tempfile.mkdtemp()
    try:
        base_dir = Path(tmp_dir)
        service = AgentTelemetryService(base_dir)
        service.set_enabled(True)

        class DummyProject:
            def __init__(self):
                self.selected_scene_id = "sc_1"
                self.selected_line_id = "ln_1"
                self.selected_word_id = "wd_1"
                self.cursor_ms = 450
                self.acts = []
            def model_dump(self):
                return {"scene": "cena_teste", "cursor": self.cursor_ms}

        proj = DummyProject()
        service.register_context(project_cb=lambda: proj)

        # 1. Testa F12 via simulador gravando no store e marcando bug
        sim_res = service.simulate_steps(
            project=proj,
            audio_engine=None,
            command_parser=None,
            steps=[
                {"action": "KEY", "key": "f12", "note": "Bug acustico no microloop"},
                {"action": "KEY", "key": "space"},
            ],
            scenario_name="Cenário de Teste F12",
        )
        assert sim_res["ok"] is True
        assert len(service.user_bug_markers) == 1
        assert "Bug acustico no microloop" in service.user_bug_markers[0].summary

        # 2. Testa IPC Bridge em porta dedicada para evitar colisão com processo de fundo
        test_port = 8789
        service.ipc_bridge.port = test_port
        assert service.ipc_bridge.start() is True
        time.sleep(0.1)

        # Ping
        ping_res = service.ipc_bridge.send_client_request({"action": "ping"})
        assert ping_res.get("ok") is True
        assert ping_res.get("pong") is True

        # Get State
        state_res = service.ipc_bridge.send_client_request({"action": "get_state"})
        assert state_res.get("ok") is True
        assert state_res["project_state"]["selected_scene_id"] == "sc_1"

        # Inject Input
        inject_res = service.ipc_bridge.send_client_request({
            "action": "inject_input",
            "key": "space",
        })
        assert inject_res.get("ok") is True
        assert "trace_id" in inject_res

        # Execute Command
        cmd_res = service.ipc_bridge.send_client_request({
            "action": "execute_command",
            "command_text": "/ajuda",
        })
        assert cmd_res.get("ok") is True
        assert "trace_id" in cmd_res

        service.ipc_bridge.stop()

        # 3. Testa Repository
        repo = TelemetrySqliteRepository(base_dir)
        sessions = repo.list_sessions(limit=10)
        assert len(sessions) >= 1
        assert sessions[0]["has_bug_marker"] == 1

        latest_sid = repo.get_latest_session_id()
        assert latest_sid == service.session_id

        # Timeline
        timeline = repo.get_trace_timeline(session_id=latest_sid)
        assert len(timeline) >= 2

        # Query Events
        events_q = repo.query_events(session_id=latest_sid, category="USER_BUG_MARKER")
        assert len(events_q) >= 1

        # Reconstruct Bug Marker
        bug_recon = repo.reconstruct_bug_marker(session_id=latest_sid)
        assert bug_recon["ok"] is True
        assert bug_recon["found"] is True
        assert "Bug acustico no microloop" in bug_recon["marker"]["note"]
        assert len(bug_recon["recent_events_tail"]) >= 1

        # Inserção e leitura de Amostra de Desempenho
        service.sqlite_store.insert_perf_sample(
            session_id=latest_sid,
            sample={"sim_tick": 10, "tick_ms": 1.2, "max_tick_ms": 4.5},
        )
        perf_samples = repo.get_perf_samples(session_id=latest_sid)
        assert len(perf_samples) >= 1
        assert perf_samples[0]["tick_ms"] == 1.2

        # Auditoria de comando MCP
        repo.record_mcp_audit(
            session_id=latest_sid,
            trace_id="trc_audit_01",
            tool_name="test_tool",
            request_data={"q": "status"},
            response_data={"ok": True},
            latency_ms=3.4,
            status="OK",
        )

        # Inspeção de projetos e cofre
        insp = repo.inspect_project_and_saves_readonly()
        assert "last_project" in insp
        assert "projects" in insp
        assert "vault_status" in insp

    finally:
        gc.collect()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_aiza_key_masking() -> None:
    raw = "Google API Key: AIzaSyD1234567890abcdefghijklmnopqrstuv"
    masked = mask_api_key_str(raw)
    assert "AIza...stuv" in masked
