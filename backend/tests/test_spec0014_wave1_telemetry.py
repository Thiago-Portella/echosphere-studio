# Role: adapter
from __future__ import annotations

import gc
import json
import shutil
import socket
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.services.agent_telemetry import AgentTelemetryService
from backend.services.telemetry_ipc_bridge import TelemetryIpcBridge
from backend.services.telemetry_models import mask_api_key_str, sanitize_secrets_in_data
from mcp.telemetry_server.diagnostics_policy import evaluate_accessibility_tts
from mcp.telemetry_server.sqlite_repository import TelemetrySqliteRepository


def _raw_http_exchange(host: str, port: int, request_bytes: bytes) -> tuple[str, dict[str, str], bytes]:
    with socket.create_connection((host, port), timeout=3.0) as sock:
        sock.sendall(request_bytes)
        chunks: List[bytes] = []
        while True:
            data = sock.recv(4096)
            if not data:
                break
            chunks.append(data)
    raw = b"".join(chunks)
    head_raw, _, body_raw = raw.partition(b"\r\n\r\n")
    head_lines = head_raw.decode("latin-1").splitlines()
    status_line = head_lines[0] if head_lines else ""
    headers: Dict[str, str] = {}
    for line in head_lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return status_line, headers, body_raw


def test_mask_api_key_str_preserves_common_words_and_masks_secrets() -> None:
    sample = "task_manager disk_space taxi_driver mask_api_key_str flask-app"
    assert mask_api_key_str(sample) == sample

    mixed = "task_manager usando sk_1234567890abcdef e xi-9876543210zyxw no disk_space"
    masked = mask_api_key_str(mixed)
    assert "task_manager" in masked
    assert "disk_space" in masked
    assert "sk_1234567890abcdef" not in masked
    assert "xi-9876543210zyxw" not in masked
    assert "sk_1...cdef" in masked
    assert "xi-9...zyxw" in masked

    clean = sanitize_secrets_in_data({
        "process": "task_manager",
        "storage": "disk_space",
        "driver": "taxi_driver",
        "password": "my_task_manager_secret",
        "api_key": "sk_live_secret9999",
    })
    assert clean["process"] == "task_manager"
    assert clean["storage"] == "disk_space"
    assert clean["driver"] == "taxi_driver"
    assert clean["password"] != "my_task_manager_secret"
    assert "sk_l...9999" in clean["api_key"]


def test_agent_telemetry_nvda_spoken_text_population_and_fallbacks() -> None:
    tmp_dir = tempfile.mkdtemp()
    try:
        svc = AgentTelemetryService(Path(tmp_dir))
        svc.set_enabled(True)

        evt = svc.record_event({
            "category": "SCREEN_READER_OUTPUT",
            "source": "FRONTEND",
            "active_panel": "SCRIPT",
            "summary": "NVDA (assertive): Cena 1",
            "details": {"spoken_text": "Cena 1", "priority": "assertive"},
        })
        assert evt is not None
        assert evt.nvda_spoken_text == "Cena 1"

        evt_explicit = svc.record_event({
            "category": "SCREEN_READER_OUTPUT",
            "source": "FRONTEND",
            "active_panel": "SCRIPT",
            "nvda_spoken_text": "Texto explícito",
            "summary": "NVDA",
            "details": {"spoken_text": "Outro texto"},
        })
        assert evt_explicit is not None
        assert evt_explicit.nvda_spoken_text == "Texto explícito"

        svc.events[-1].nvda_spoken_text = None
        svc.events[-1].details = {"spoken_text": "Fala via fallback details"}

        summary = svc.get_agent_summary()
        texts = [item["nvda_text"] for item in summary["last_20_nvda_announcements"]]
        assert "Cena 1" in texts
        assert "Fala via fallback details" in texts

        svc.flag_user_bug("Bug de teste", "SCRIPT", 120, {"id": "p1", "title": "Teste"})
        repo = TelemetrySqliteRepository(Path(tmp_dir))
        snaps = repo.list_bug_snapshots(session_id=svc.session_id)
        assert len(snaps) == 1
        assert snaps[0]["last_tts"] == "Fala via fallback details"
        svc.close()
    finally:
        gc.collect()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_handle_ipc_command_push_undo_without_typeerror() -> None:
    class DummyProj:
        def __init__(self) -> None:
            self.value = "inicial"

        def model_dump(self) -> Dict[str, Any]:
            return {"value": self.value}

    class DummyParser:
        def execute(self, cmd_text: str, proj: DummyProj) -> Dict[str, Any]:
            if cmd_text == "/falhar":
                return {"ok": False, "spoken": "Comando inválido"}
            proj.value = f"editado:{cmd_text}"
            return {"ok": True, "spoken": f"Executado {cmd_text}"}

    class LegacyAppState:
        def __init__(self, proj: DummyProj) -> None:
            self.project = proj
            self.undo_stack: List[str] = []
            self.auto_saved = 0

        def push_undo(self, action_label: str) -> None:
            self.undo_stack.append(action_label)

        def auto_save(self) -> None:
            self.auto_saved += 1

    class ModernAppState:
        def __init__(self, proj: DummyProj) -> None:
            self.project = proj
            self.undo_stack: List[Dict[str, Any]] = []
            self.auto_saved = 0

        def push_undo(self, action_label: str, snapshot_override: Optional[Dict[str, Any]] = None) -> None:
            self.undo_stack.append({"label": action_label, "snapshot": snapshot_override})

        def auto_save(self) -> None:
            self.auto_saved += 1

    tmp_dir = tempfile.mkdtemp()
    try:
        proj_legacy = DummyProj()
        legacy_state = LegacyAppState(proj_legacy)
        svc_legacy = AgentTelemetryService(Path(tmp_dir) / "legacy")
        svc_legacy.register_context(project_cb=lambda: proj_legacy, command_parser=DummyParser(), app_state=legacy_state)
        res_ok = svc_legacy._handle_ipc_command({"action": "execute_command", "command_text": "/acao"})
        assert res_ok["ok"] is True
        assert len(legacy_state.undo_stack) == 1
        assert legacy_state.auto_saved == 1
        res_fail = svc_legacy._handle_ipc_command({"action": "execute_command", "command_text": "/falhar"})
        assert res_fail["ok"] is True
        assert len(legacy_state.undo_stack) == 1

        proj_modern = DummyProj()
        modern_state = ModernAppState(proj_modern)
        svc_modern = AgentTelemetryService(Path(tmp_dir) / "modern")
        svc_modern.register_context(project_cb=lambda: proj_modern, command_parser=DummyParser(), app_state=modern_state)
        res_mod = svc_modern._handle_ipc_command({"action": "execute_command", "command_text": "/ação"})
        assert res_mod["ok"] is True
        assert len(modern_state.undo_stack) == 1
        assert modern_state.undo_stack[0]["snapshot"] == {"value": "inicial"}
        assert modern_state.auto_saved == 1
        svc_legacy.close()
        svc_modern.close()
    finally:
        gc.collect()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_telemetry_ipc_bridge_utf8_404_and_occupied_port() -> None:
    received: List[Dict[str, Any]] = []

    def _handler(req: Dict[str, Any]) -> Dict[str, Any]:
        received.append(req)
        return {"ok": True, "mensagem": "Ação acústica concluída com êxito — coração", "echo": req}

    bridge1 = TelemetryIpcBridge(host="127.0.0.1", port=0, command_handler=_handler)
    bridge2: Optional[TelemetryIpcBridge] = None
    try:
        assert bridge1.start() is True
        assert bridge1.port > 0
        time.sleep(0.05)

        bridge2 = TelemetryIpcBridge(host="127.0.0.1", port=bridge1.port, command_handler=_handler)
        assert bridge2.start() is False
        assert bridge2._running is False
        assert bridge2._server_socket is None

        body_bytes = json.dumps({"scenario_name": "Ação UTF-8 — coração", "steps": []}, ensure_ascii=False).encode("utf-8")
        req_http = (
            f"POST /agent/diagnostic/simulate HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{bridge1.port}\r\n"
            f"Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(body_bytes)}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii") + body_bytes
        status_ok, hdrs_ok, resp_ok = _raw_http_exchange("127.0.0.1", bridge1.port, req_http)
        assert status_ok.startswith("HTTP/1.1 200 OK")
        assert int(hdrs_ok["content-length"]) == len(resp_ok)
        parsed_ok = json.loads(resp_ok.decode("utf-8"))
        assert parsed_ok["ok"] is True
        assert received[-1]["scenario_name"] == "Ação UTF-8 — coração"

        req_404 = (
            f"GET /rota/nao-existe-aqui HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{bridge1.port}\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        status_404, hdrs_404, resp_404 = _raw_http_exchange("127.0.0.1", bridge1.port, req_404)
        assert status_404 == "HTTP/1.1 404 Not Found"
        assert "404 OK" not in status_404
        assert int(hdrs_404["content-length"]) == len(resp_404)
        assert json.loads(resp_404.decode("utf-8"))["status"] == "error"
    finally:
        if bridge2 is not None:
            bridge2.stop()
        bridge1.stop()


def test_diagnostics_policy_temporal_correlation_and_script_panel() -> None:
    events_desc = [
        {"seq": 2, "timestamp_ms": 1035, "category": "SCREEN_READER_OUTPUT", "active_panel": "SCRIPT", "details": {"spoken_text": "Tocando micro-loop"}},
        {"seq": 1, "timestamp_ms": 1000, "category": "KEY_PRESS", "active_panel": "SCRIPT", "active_element_id": "script-timeline-focus-zone", "key_combo": "P"},
    ]
    res_trample = evaluate_accessibility_tts(events_desc)
    assert res_trample["clean"] is False
    assert any(v["rule"] == "TTS_TRAMPLE" for v in res_trample["violations"])

    events_vst_p = [
        {"seq": 1, "timestamp_ms": 2000, "category": "KEY_PRESS", "active_panel": "VST_RACK", "active_element_id": "vst-rack-list", "key_combo": "P"},
        {"seq": 2, "timestamp_ms": 2020, "category": "SCREEN_READER_OUTPUT", "active_panel": "VST_RACK", "details": {"spoken_text": "Presets de Cadeia FX"}},
    ]
    assert evaluate_accessibility_tts(events_vst_p)["clean"] is True

    events_next_key = [
        {"seq": 1, "timestamp_ms": 3000, "category": "KEY_PRESS", "active_panel": "SCRIPT", "active_element_id": "script-timeline-focus-zone", "key_combo": "P"},
        {"seq": 2, "timestamp_ms": 3120, "category": "KEY_PRESS", "active_panel": "SCRIPT", "active_element_id": "script-timeline-focus-zone", "key_combo": "ArrowDown"},
        {"seq": 3, "timestamp_ms": 3130, "category": "SCREEN_READER_OUTPUT", "active_panel": "SCRIPT", "details": {"spoken_text": "NARRADOR: Olá"}},
    ]
    assert evaluate_accessibility_tts(events_next_key)["clean"] is True

    events_vol_limit = [
        {"seq": 1, "timestamp_ms": 4000, "category": "KEY_PRESS", "active_panel": "SCRIPT", "active_element_id": "script-timeline-focus-zone", "key_combo": "Alt+ArrowUp"},
        {"seq": 2, "timestamp_ms": 4015, "category": "SCREEN_READER_OUTPUT", "active_panel": "SCRIPT", "details": {"spoken_text": "Volume máximo (+24.0 dB)"}},
    ]
    assert evaluate_accessibility_tts(events_vol_limit)["clean"] is True


def test_mcp_sqlite_repository_readonly_never_creates_db_and_flags_cross_session() -> None:
    tmp_dir = tempfile.mkdtemp()
    try:
        base_dir = Path(tmp_dir)
        repo = TelemetrySqliteRepository(base_dir)
        assert not repo.db_path.exists()

        assert repo.list_sessions() == []
        assert repo.get_latest_session_id() == ""
        assert repo.list_bug_snapshots() == []
        assert repo.get_trace_timeline() == []
        assert repo.query_events() == []
        assert repo.get_perf_samples() == []
        recon_missing = repo.reconstruct_bug_marker()
        assert recon_missing["found"] is False
        insp = repo.inspect_project_and_saves_readonly()
        assert insp["storage_engine"] == "SQLITE_WAL"
        assert not repo.db_path.exists()
        assert not (base_dir / "logs").exists()

        svc = AgentTelemetryService(base_dir)
        svc.session_id = "sess_A"
        svc.set_enabled(True)
        svc.flag_user_bug("Bug na sessao A", "SCRIPT", 100, {"id": "proj1"})
        svc.sqlite_store.ensure_session("sess_B", started_at_ms=int(time.time() * 1000) + 5000)

        snaps_b = repo.list_bug_snapshots(session_id="sess_B")
        assert len(snaps_b) == 1
        assert snaps_b[0]["from_other_session"] is True
        assert snaps_b[0]["requested_session_id"] == "sess_B"
        assert snaps_b[0]["session_id"] == "sess_A"
        assert "cross_session_warning" in snaps_b[0]

        snaps_a = repo.list_bug_snapshots(session_id="sess_A")
        assert len(snaps_a) == 1
        assert snaps_a[0]["from_other_session"] is False

        marker_id = snaps_a[0]["marker_id"]
        recon_cross = repo.reconstruct_bug_marker(session_id="sess_B", marker_id=marker_id)
        assert recon_cross["found"] is True
        assert recon_cross["from_other_session"] is True
        assert recon_cross["marker_session_id"] == "sess_A"
        assert recon_cross["requested_session_id"] == "sess_B"
        assert "cross_session_warning" in recon_cross

        recon_none = repo.reconstruct_bug_marker(session_id="sess_B")
        assert recon_none["found"] is False
        assert recon_none["other_sessions_markers_count"] == 1
        svc.close()
    finally:
        gc.collect()
        shutil.rmtree(tmp_dir, ignore_errors=True)
