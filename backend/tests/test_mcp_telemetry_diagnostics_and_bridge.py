# Role: adapter
from __future__ import annotations

import gc
import json
import shutil
import tempfile
import time
from pathlib import Path
import pytest

from mcp.telemetry_server.diagnostics_policy import (
    evaluate_accessibility_tts,
    evaluate_acoustic_and_vault,
    evaluate_perf_profile,
    get_diagnostics_catalog,
)
from mcp.telemetry_server.engine_bridge import StudioEngineBridge
from backend.services.agent_telemetry import AgentTelemetryService


def test_diagnostics_policy_five_rules() -> None:
    # 1. Catálogo
    cat = get_diagnostics_catalog()
    assert len(cat) == 5
    codes = [item["code"] for item in cat]
    assert "DEAD_KEY" in codes
    assert "TTS_TRAMPLE" in codes
    assert "CURSOR_MS_DRIFT" in codes
    assert "ELEVENLABS_WHISPER_LATENCY" in codes
    assert "DPAPI_VAULT_GUARD" in codes

    # 2. DEAD_KEY e TTS_TRAMPLE
    events_tts = [
        {"category": "KEY_PRESS", "key_combo": "x", "active_element_id": "document.body", "details": {"latency_ms": 150}},
        {"category": "KEY_PRESS", "key_combo": "p", "active_element_id": "timeline-scrub", "nvda_spoken_text": "Tocando áudio indevido"},
        {"category": "KEY_PRESS", "key_combo": "alt+arrowup", "active_element_id": "timeline-scrub", "nvda_spoken_text": "Aumentou 1 dB"},
    ]
    res_tts = evaluate_accessibility_tts(events_tts)
    assert res_tts["clean"] is False
    assert res_tts["total_violations"] == 3
    viol_rules = [v["rule"] for v in res_tts["violations"]]
    assert "DEAD_KEY" in viol_rules
    assert "TTS_TRAMPLE" in viol_rules

    # 3. CURSOR_MS_DRIFT e DPAPI_VAULT_GUARD
    events_acoustics = [
        {"cursor_ms": -120, "details": {"ripple_drift_detected": True}},
    ]
    vault_leaked = {"configured": True, "uses_dpapi": False, "has_plaintext_leak": True}
    res_acoustics = evaluate_acoustic_and_vault(events_acoustics, vault_leaked, {"cursor_ms": -50})
    assert res_acoustics["clean"] is False
    viol_acoustics = [v["rule"] for v in res_acoustics["violations"]]
    assert "DPAPI_VAULT_GUARD" in viol_acoustics
    assert "CURSOR_MS_DRIFT" in viol_acoustics

    # 4. ELEVENLABS_WHISPER_LATENCY
    events_perf = [
        {"category": "ELEVENLABS_VOICE_DESIGN", "details": {"latency_ms": 32.5}},
    ]
    samples_perf = [
        {"sample_id": 1, "tick_ms": 65.0, "max_tick_ms": 120.0},
    ]
    res_perf = evaluate_perf_profile(events_perf, samples_perf)
    assert res_perf["clean"] is False
    assert len(res_perf["violations"]) == 2
    assert all(v["rule"] == "ELEVENLABS_WHISPER_LATENCY" for v in res_perf["violations"])


def test_studio_engine_bridge_offline_and_live() -> None:
    tmp_dir = tempfile.mkdtemp()
    try:
        base_dir = Path(tmp_dir)
        bridge = StudioEngineBridge(base_dir, ipc_port=8792)

        # 1. Modo offline (sem aplicativo no ar)
        ping_off = bridge.ping_ipc()
        assert ping_off["online"] is False
        assert ping_off["ipc_mode"] == "OFFLINE_FALLBACK"

        state_off = bridge.inspect_cartridge_state()
        assert state_off["live"] is False

        proc_stat = bridge.manage_engine_process("status")
        assert proc_stat["is_alive"] is False

        inj_off = bridge.inject_input_and_await_trace("space")
        assert inj_off["ok"] is True
        assert inj_off["offline_fallback"] is True
        assert "trace_id" in inj_off

        cmd_off = bridge.execute_olc_command("/ajuda")
        assert cmd_off["ok"] is True
        assert cmd_off["offline_fallback"] is True

        # 2. Modo conectado via IPC Bridge ativo na porta 8792
        service = AgentTelemetryService(base_dir)
        service.set_enabled(True)
        service.ipc_bridge.port = 8792
        assert service.ipc_bridge.start() is True
        time.sleep(0.1)

        try:
            ping_live = bridge.ping_ipc()
            assert ping_live["online"] is True
            assert ping_live["ipc_mode"] == "LIVE_APP"

            inj_live = bridge.inject_input_and_await_trace("space")
            assert inj_live["ok"] is True
            assert "trace_id" in inj_live

            cmd_live = bridge.execute_olc_command("/info")
            assert cmd_live["ok"] is True
            assert "trace_id" in cmd_live
        finally:
            service.ipc_bridge.stop()

    finally:
        gc.collect()
        shutil.rmtree(tmp_dir, ignore_errors=True)
