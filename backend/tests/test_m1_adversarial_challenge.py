from __future__ import annotations

import concurrent.futures
import json
import time
from pathlib import Path
from typing import Any, Dict, List
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.services.agent_telemetry import mask_api_key_str, sanitize_secrets_in_data

client = TestClient(app)


def test_simulate_empty_sequence_and_missing_payload() -> None:
    """PASSING: Verify empty steps, omitted fields, and null structures return valid schemas."""
    # 1. Empty steps list
    res = client.post("/agent/diagnostic/simulate", json={"steps": []})
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert data["total_steps"] == 0
    assert data["results"] == []
    assert data["anomalies_detected"] == 0
    assert data["spoken_transcript"] == []

    # 2. Completely empty body (defaults applied by Pydantic)
    res_empty = client.post("/agent/diagnostic/simulate", json={})
    assert res_empty.status_code == 200
    data_empty = res_empty.json()
    assert data_empty["ok"] is True
    assert data_empty["total_steps"] == 0

    # 3. Steps with null or minimal fields
    res_minimal = client.post(
        "/agent/diagnostic/simulate",
        json={
            "steps": [
                {"action": "KEY"},  # No key specified
                {"action": "CMD"},  # No command specified
                {"action": "FOCUS"},  # No target specified
            ]
        },
    )
    assert res_minimal.status_code == 200
    min_data = res_minimal.json()
    assert min_data["total_steps"] == 3
    # Step 1: empty key triggers unhandled key anomaly
    assert any("não tratada" in a for a in min_data["results"][0]["anomalies"])
    # Step 2: empty command returns no spoken and doesn't crash
    assert min_data["results"][1]["spoken"] == ""
    # Step 3: empty target_id does not crash
    assert min_data["results"][2]["step"] == 3


def test_simulate_rapid_sequential_stress_and_concurrency() -> None:
    """PASSING: High volume throughput and multi-threaded simulation requests."""
    # Reset cursor and selection to beginning
    if state.project.acts and state.project.acts[0].scenes and state.project.acts[0].scenes[0].lines:
        first_ln = state.project.acts[0].scenes[0].lines[0]
        state.project.selected_line_id = first_ln.id
        state.project.cursor_ms = 0
        if first_ln.words:
            state.project.selected_word_id = first_ln.words[0].id

    # 1. Large batch of 120 rapid mixed events (navigation, P micro-listening)
    keys = ["ArrowDown", "ArrowRight", "ArrowLeft", "ArrowUp", "P", "Home"]
    rapid_steps = [
        {"action": "KEY", "key": keys[i % len(keys)], "active_panel": "SCRIPT"}
        for i in range(120)
    ]
    t0 = time.perf_counter()
    res = client.post(
        "/agent/diagnostic/simulate",
        json={
            "scenario_name": "Rapid Sequential Stress 120",
            "steps": rapid_steps,
            "record_in_flight_recorder": True,
        },
    )
    elapsed = time.perf_counter() - t0
    assert res.status_code == 200
    data = res.json()
    assert data["total_steps"] == 120
    assert len(data["results"]) == 120
    assert elapsed < 3.0

    # 2. Multi-threaded concurrent simulation requests (race condition stress)
    def _run_worker(worker_id: int) -> int:
        local_steps = [
            {"action": "KEY", "key": "ArrowDown", "active_panel": "SCRIPT"},
            {"action": "KEY", "key": "P", "active_panel": "SCRIPT"},
            {"action": "CMD", "command": "/telemetria ligar", "active_panel": "COMMAND_PALETTE"},
        ]
        r = client.post(
            "/agent/diagnostic/simulate",
            json={
                "scenario_name": f"Concurrent Worker {worker_id}",
                "steps": local_steps,
                "record_in_flight_recorder": True,
            },
        )
        return r.status_code

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_run_worker, i) for i in range(16)]
        statuses = [f.result() for f in concurrent.futures.as_completed(futures)]

    assert all(status == 200 for status in statuses)


def test_simulate_nested_and_adversarial_commands() -> None:
    """PASSING: Strings with injection characters, quotes, XSS/SQL payloads in commands."""
    cmd_steps = [
        {"action": "CMD", "command": "malformed_unknown_command_xyz_123"},
        {"action": "CMD", "command": ""},
        {"action": "CMD", "command": "/sfx '; DROP TABLE sfx_items; --"},
        {"action": "CMD", "command": "<script>alert('xss')</script>"},
        {"action": "CMD", "command": "{{7*7}}"},
        {"action": "CMD", "command": "/telemetria ligar"},
        {"action": "CMD", "command": "/telemetria desligar"},
    ]

    res = client.post(
        "/agent/diagnostic/simulate",
        json={"scenario_name": "Adversarial Commands", "steps": cmd_steps},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["total_steps"] == len(cmd_steps)
    assert data["ok"] is True
    assert "não reconhecido" in data["results"][0]["spoken"]
    assert "Modo Debug ativado" in data["results"][5]["spoken"]
    assert "Modo Debug desativado" in data["results"][6]["spoken"]


def test_secret_sanitization_deep_nested_lowercase() -> None:
    """PASSING: Deeply nested lowercase keys sk_... and xi-... masked before disk write."""
    client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Teste de segurança profundo"})

    raw_keys = [
        "sk_" + "live_1234567890abcdef12345678",
        "xi-key-abcdef9876543210zyxwvu",
        "sk_" + "test_deeply_nested_9999888877",
        "sk_embedded_in_error_message_334455",
    ]

    event_payload = {
        "category": "ELEVENLABS_AUTH",
        "source": "FRONTEND",
        "active_panel": "SETTINGS",
        "summary": f"Autenticação com erro usando token {raw_keys[0]} na sessão",
        "nvda_spoken_text": f"Chave de API configurada: {raw_keys[1]}",
        "details": {
            "api_key": raw_keys[0],
            "xi-api-key": raw_keys[1],
            "nested_level_1": {
                "nested_level_2": {
                    "nested_level_3": {
                        "secret_token": raw_keys[2],
                        "error_string": f"Fatal failure with {raw_keys[3]} at endpoint",
                    }
                }
            },
            "list_of_secrets": [
                {"token": raw_keys[0]},
                {"generic_secret": "my_generic_super_secret_12345"},
            ],
        },
    }

    res = client.post("/agent/diagnostic/event", json=event_payload)
    assert res.status_code == 200

    summary_res = client.get("/agent/diagnostic/summary").json()
    log_path = Path(summary_res["log_file_path"])
    assert log_path.exists()

    with open(log_path, "r", encoding="utf-8") as f:
        log_content = f.read()

    for key in raw_keys:
        assert key not in log_content, f"Raw secret leaked to log: {key}"
    assert "my_generic_super_secret_12345" not in log_content


# ==============================================================================
# EMPIRICAL DEFECT DEMONSTRATIONS (Discovered via Adversarial Stress Testing)
# ==============================================================================

def test_defect_space_key_crashes_on_default_modifiers() -> None:
    """
    DEFECT 1 (CRITICAL):
    When simulating a 'Space' keypress without an explicit modifiers list,
    agent_telemetry.py:328 raises:
    TypeError: 'NoneType' object is not iterable
    because step.get('modifiers', []) evaluates to None when modifiers is None.
    """
    res = client.post(
        "/agent/diagnostic/simulate",
        json={
            "steps": [
                {"action": "KEY", "key": "Space", "active_panel": "SCRIPT"}
            ]
        },
    )
    # The server currently raises 500 TypeError: 'NoneType' object is not iterable.
    # Expected behavior: should return 200 OK and simulate audio playback.
    assert res.status_code == 200, f"Expected 200 OK on Space simulation but got {res.status_code}: {res.text}"


def test_defect_invalid_alt_combinations_silently_accepted() -> None:
    """
    DEFECT 2:
    agent_telemetry.py:465 uses panel_map.get(panel_num, panel), which falls back to
    the current panel when panel_num is not in 1..5.
    As a result, 'Alt+9' or 'Alt+0' announces 'Painel SCRIPT ativado' with 0 anomalies.
    Expected behavior: unmapped Alt shortcuts must trigger an unhandled key anomaly.
    """
    res = client.post(
        "/agent/diagnostic/simulate",
        json={
            "steps": [
                {"action": "KEY", "key": "Alt+9"},
                {"action": "KEY", "key": "Alt+0"},
            ]
        },
    )
    assert res.status_code == 200
    data = res.json()
    for result in data["results"]:
        assert len(result["anomalies"]) >= 1, f"Expected anomaly for unmapped key {result['key']}, got none!"


def test_defect_empty_string_target_id_bypasses_orphan_focus() -> None:
    """
    DEFECT 3:
    In agent_telemetry.py:297:
    target_id = step.get('target_id') or step.get('active_element_id')
    When target_id is '' (empty string), '' or None evaluates to None.
    Then 'if target_id is not None:' evaluates to False, completely bypassing
    the orphan focus check for empty strings!
    Expected behavior: target_id == '' must trigger an orphan focus anomaly.
    """
    res = client.post(
        "/agent/diagnostic/simulate",
        json={
            "steps": [
                {"action": "FOCUS", "target_id": "", "active_panel": "SCRIPT"}
            ]
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert len(data["results"][0]["anomalies"]) >= 1, "Expected orphan focus anomaly for empty target_id, but got 0!"


def test_defect_uppercase_api_keys_leak_unmasked() -> None:
    r"""
    DEFECT 4 (SECURITY):
    mask_api_key_str regex r'(?:sk[-_]|xi-)[a-zA-Z0-9_\-]{6,}' lacks re.IGNORECASE.
    Uppercase API keys (e.g. SK_LIVE_1234567890ABCDEF) in freeform text fields
    (such as summary or nvda_spoken_text) remain completely unmasked and leak to disk.
    """
    raw_upper = "SK_LIVE_SECRET_1234567890ABCDEF"
    masked = mask_api_key_str(raw_upper)
    assert raw_upper not in masked, f"Uppercase key leaked through mask_api_key_str unmasked: {masked}"


def test_defect_non_string_command_causes_attribute_error() -> None:
    """
    DEFECT 5:
    In simulate_steps:
    cmd = step.get('command') or step.get('command_text')
    res = command_parser.execute(cmd, project)
    If cmd is not a string (e.g., int 12345 or dict), command_parser.execute calls
    raw_command.strip() which crashes with AttributeError: 'int' object has no attribute 'strip'.
    """
    try:
        res = state.telemetry.simulate_steps(
            project=state.project,
            audio_engine=state.audio_engine,
            command_parser=state.cmd_parser,
            steps=[{"action": "CMD", "command": 12345}],
        )
        assert res.get("ok") is True
    except AttributeError as e:
        pytest.fail(f"Non-string command caused unhandled AttributeError: {e}")
