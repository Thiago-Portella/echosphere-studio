from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state


client = TestClient(app)


def test_audio_devices_query_and_split_monitoring_endpoint() -> None:
    # 1. Test GET /api/audio/devices
    res = client.get("/api/audio/devices")
    assert res.status_code == 200
    data = res.json()
    assert "devices" in data
    assert isinstance(data["devices"], list)
    assert len(data["devices"]) >= 1
    assert "default_output" in data
    assert "default_input" in data

    first_dev = data["devices"][0]
    assert "id" in first_dev
    assert "name" in first_dev
    assert "max_output_channels" in first_dev

    # 2. Test POST /api/audio/split-monitoring
    split_res = client.post(
        "/api/audio/split-monitoring",
        json={
            "enabled": True,
            "main_device_id": 0,
            "monitor_device_id": 1 if len(data["devices"]) > 1 else 0,
        },
    )
    assert split_res.status_code == 200
    split_data = split_res.json()
    assert split_data["status"] == "ok"
    assert split_data["split_monitoring_enabled"] is True
    assert state.audio_engine.split_monitoring_enabled is True
    assert state.project.settings.split_monitoring_enabled is True

    # 3. Disable split monitoring
    split_off = client.post(
        "/api/audio/split-monitoring",
        json={"enabled": False},
    )
    assert split_off.status_code == 200
    assert split_off.json()["split_monitoring_enabled"] is False
    assert state.audio_engine.split_monitoring_enabled is False


def test_earcon_synthesis_and_silent_p_key() -> None:
    # 1. Earcon synthesis checks
    marker_buf = state.audio_engine.synthesize_earcon("marker")
    boundary_buf = state.audio_engine.synthesize_earcon("boundary")
    clipping_buf = state.audio_engine.synthesize_earcon("clipping")

    assert marker_buf.ndim == 2
    assert marker_buf.shape[1] == 2
    assert marker_buf.shape[0] == int(state.audio_engine.sr * 0.03)
    assert np.max(np.abs(marker_buf)) > 0.05

    assert boundary_buf.shape == marker_buf.shape
    assert clipping_buf.shape == marker_buf.shape

    # 2. Play earcon
    played = state.audio_engine.play_earcon("marker")
    assert played.shape == marker_buf.shape

    # 3. Test silent P key micro-listening has zero screen reader speech
    sim_p_res = client.post(
        "/agent/diagnostic/simulate",
        json={
            "steps": [
                {"action": "KEY", "key": "P", "active_panel": "SCRIPT"},
            ],
            "record_in_flight_recorder": False,
        },
    )
    assert sim_p_res.status_code == 200
    sim_p_data = sim_p_res.json()
    assert sim_p_data["ok"] is True
    assert sim_p_data["total_steps"] == 1
    # Regra 2: zero screen reader announcement on critical micro-listening!
    assert sim_p_data["results"][0]["spoken"] == ""
    assert len(sim_p_data["spoken_transcript"]) == 0


def test_diagnostic_simulation_endpoint() -> None:
    # Comprehensive simulation of keyboard navigation, natural command, and anomaly checks
    steps = [
        {"action": "KEY", "key": "ArrowDown", "active_panel": "SCRIPT"},
        {"action": "KEY", "key": "ArrowRight", "active_panel": "SCRIPT"},
        {"action": "KEY", "key": "P", "active_panel": "SCRIPT"},
        {"action": "CMD", "command": "/telemetria ligar", "active_panel": "COMMAND_PALETTE"},
        {"action": "FOCUS", "target_id": "document.body", "active_panel": "SCRIPT"},
        {"action": "KEY", "key": "UnknownNonExistentKey999", "active_panel": "SCRIPT"},
    ]

    res = client.post(
        "/agent/diagnostic/simulate",
        json={
            "scenario_name": "Validação de Regressão Adversarial M1",
            "steps": steps,
            "record_in_flight_recorder": True,
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ok"
    assert data["ok"] is True
    assert data["total_steps"] == len(steps)
    assert len(data["results"]) == len(steps)

    # Step 3 (P key) must be silent
    assert data["results"][2]["spoken"] == ""

    # Step 5 (document.body focus) must trigger orphan focus anomaly
    step5 = data["results"][4]
    assert any("FOCO ÓRFÃO" in a for a in step5["anomalies"])

    # Step 6 (Unknown key) must trigger unhandled key anomaly
    step6 = data["results"][5]
    assert any("não tratada" in a for a in step6["anomalies"])

    assert data["anomalies_detected"] >= 2
    assert len(data["spoken_transcript"]) >= 2


def test_api_key_masking_in_session_logs() -> None:
    # Ensure debug mode is enabled
    client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Teste de mascaramento"})

    # Record event containing secret API keys in summary, details, and spoken text
    raw_key = "sk_secret_production_key_12345678"
    client.post(
        "/agent/diagnostic/event",
        json={
            "category": "ELEVENLABS_AUTH",
            "source": "FRONTEND",
            "active_panel": "SETTINGS",
            "summary": f"Autenticação com chave {raw_key}",
            "nvda_spoken_text": f"Chave configurada: {raw_key}",
            "details": {
                "api_key": raw_key,
                "xi-api-key": "xi-longsecretkey123456",
            },
        },
    )

    summary_res = client.get("/agent/diagnostic/summary").json()
    log_path = Path(summary_res["log_file_path"])
    assert log_path.exists()

    with open(log_path, "r", encoding="utf-8") as f:
        content = f.read()

    # Raw key MUST NOT appear anywhere in the JSONL log file!
    assert raw_key not in content
    assert "xi-longsecretkey123456" not in content

    # Masked versions MUST appear
    assert "sk_s...5678" in content
    assert "xi-l...3456" in content


def test_port_8766_inspection_daemon_lifecycle() -> None:
    # 1. Enable diagnostic mode -> starts port 8766 daemon
    toggle_on = client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Teste de porta 8766"})
    assert toggle_on.status_code == 200

    time.sleep(0.15)

    # 2. Query port 8766 endpoints
    req = urllib.request.Request("http://127.0.0.1:8766/health")
    with urllib.request.urlopen(req, timeout=3.0) as resp:
        assert resp.status == 200
        health_data = json.loads(resp.read().decode("utf-8"))
        assert health_data["status"] == "ok"
        assert health_data["port"] == 8766

    summary_req = urllib.request.Request("http://127.0.0.1:8766/agent/diagnostic/summary")
    with urllib.request.urlopen(summary_req, timeout=3.0) as resp:
        assert resp.status == 200
        sum_data = json.loads(resp.read().decode("utf-8"))
        assert sum_data["telemetry_enabled"] is True

    # 3. Disable diagnostic mode -> shuts down daemon
    toggle_off = client.post("/agent/diagnostic/toggle", json={"enabled": False, "reason": "Fim do teste"})
    assert toggle_off.status_code == 200

    time.sleep(0.15)
    assert state.diag_daemon.server is None
