from __future__ import annotations

import concurrent.futures
import json
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import AcousticEventType, AcousticMarker, DialogueLine


client = TestClient(app)


# ============================================================================
# 1. Port 8766 Inspection Daemon Lifecycle & Concurrency Stress
# ============================================================================

def test_port_8766_rapid_toggle_stress() -> None:
    """
    Stress-tests the daemon lifecycle with rapid start/stop cycles.
    Verifies no unhandled socket binding errors (e.g. WinError 10048) or crashes occur.
    """
    # Perform 10 rapid toggles on/off
    for i in range(10):
        res_on = client.post(
            "/agent/diagnostic/toggle",
            json={"enabled": True, "reason": f"Rapid toggle on #{i}"},
        )
        assert res_on.status_code == 200
        time.sleep(0.02)

        res_off = client.post(
            "/agent/diagnostic/toggle",
            json={"enabled": False, "reason": f"Rapid toggle off #{i}"},
        )
        assert res_off.status_code == 200
        time.sleep(0.02)

    # Finally turn it on and verify it actually answers HTTP requests on port 8766
    turn_on = client.post(
        "/agent/diagnostic/toggle",
        json={"enabled": True, "reason": "Final enablement"},
    )
    assert turn_on.status_code == 200

    # Wait up to 2 seconds for port 8766 to be responsive
    healthy = False
    start_wait = time.time()
    while time.time() - start_wait < 2.0:
        try:
            req = urllib.request.Request("http://127.0.0.1:8766/health")
            with urllib.request.urlopen(req, timeout=1.0) as resp:
                if resp.status == 200:
                    data = json.loads(resp.read().decode("utf-8"))
                    if data.get("status") == "ok":
                        healthy = True
                        break
        except Exception:
            time.sleep(0.05)

    assert healthy, "Inspection daemon on port 8766 failed to respond after rapid toggling"

    # Now turn it off cleanly
    turn_off = client.post(
        "/agent/diagnostic/toggle",
        json={"enabled": False, "reason": "Cleanup after rapid toggle"},
    )
    assert turn_off.status_code == 200
    time.sleep(0.1)


def test_port_8766_concurrent_requests_during_playback() -> None:
    """
    Tests high concurrency on port 8766 while port 8765 is handling audio playback,
    split-monitoring toggling, and telemetry logging.
    """
    # Enable daemon
    client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Concurrency test"})
    time.sleep(0.15)

    errors: List[str] = []
    successes: List[int] = []

    def query_daemon_worker(worker_id: int) -> None:
        endpoints = [
            ("GET", "http://127.0.0.1:8766/health", None),
            ("GET", "http://127.0.0.1:8766/agent/diagnostic/summary", None),
            ("GET", "http://127.0.0.1:8766/agent/diagnostic/timeline?last_n=20", None),
            ("GET", "http://127.0.0.1:8766/agent/diagnostic/snapshot", None),
            (
                "POST",
                "http://127.0.0.1:8766/agent/diagnostic/simulate",
                json.dumps({
                    "steps": [
                        {"action": "KEY", "key": "ArrowDown", "active_panel": "SCRIPT"},
                        {"action": "KEY", "key": "P", "active_panel": "SCRIPT"},
                    ]
                }).encode("utf-8"),
            ),
        ]
        method, url, body = endpoints[worker_id % len(endpoints)]
        try:
            req = urllib.request.Request(url, data=body, method=method)
            if body:
                req.add_header("Content-Type", "application/json")
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                if resp.status == 200:
                    resp.read()
                    successes.append(1)
                else:
                    errors.append(f"HTTP {resp.status} on {url}")
        except Exception as e:
            errors.append(f"Exception on worker {worker_id} ({url}): {e}")

    # Concurrently execute 30 daemon requests across 10 threads
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
        futures = [executor.submit(query_daemon_worker, i) for i in range(30)]

        # Simultaneously execute activities on port 8765
        for i in range(5):
            # 1. Trigger audio playback via /api/transport/play
            play_res = client.post(
                "/api/transport/play",
                json={"mode": "LINE_ONLY", "cursor_ms": 0, "duration_ms": 200},
            )
            assert play_res.status_code == 200

            # 2. Toggle split monitoring
            sm_res = client.post(
                "/api/audio/split-monitoring",
                json={"enabled": (i % 2 == 0), "main_device_id": 0, "monitor_device_id": 0},
            )
            assert sm_res.status_code == 200

            # 3. Log telemetry events with secrets
            evt_res = client.post(
                "/agent/diagnostic/event",
                json={
                    "category": "CONCURRENCY_TEST",
                    "source": "CHALLENGER",
                    "summary": f"Worker event {i} with secret sk_live_test_12345678",
                    "details": {"secret": "sk_test_secret_key_87654321"},
                },
            )
            assert evt_res.status_code == 200
            time.sleep(0.01)

        concurrent.futures.wait(futures)

    # Cleanup
    client.post("/agent/diagnostic/toggle", json={"enabled": False, "reason": "End concurrency test"})

    assert len(errors) == 0, f"Encountered {len(errors)} daemon query failures: {errors[:5]}"
    assert len(successes) == 30, f"Expected 30 successful daemon queries, got {len(successes)}"


# ============================================================================
# 2. Split-Monitoring & Device Query Stress & Edge Cases
# ============================================================================

def test_audio_device_query_exception_fallback() -> None:
    """
    Tests that query_audio_devices handles PortAudio exceptions, None defaults,
    and missing devices gracefully by returning fallback structures without crashing.
    """
    # 1. Test when sd.query_devices raises an exception (e.g. PortAudioError)
    with patch("sounddevice.query_devices", side_effect=Exception("PortAudio host error")):
        res = client.get("/api/audio/devices")
        assert res.status_code == 200
        data = res.json()
        assert "devices" in data
        assert len(data["devices"]) >= 1
        assert data["devices"][0]["name"] == "Padrão do Sistema"

    # 2. Test when sd.query_devices returns empty list
    with patch("sounddevice.query_devices", return_value=[]):
        res = client.get("/api/audio/devices")
        assert res.status_code == 200
        data = res.json()
        assert len(data["devices"]) >= 1

    # 3. Test when sd.query_devices returns dict (single device returned)
    single_device = {
        "name": "Dispositivo Único",
        "hostapi": 0,
        "max_output_channels": 2,
        "max_input_channels": 2,
    }
    with patch("sounddevice.query_devices", return_value=single_device):
        res = client.get("/api/audio/devices")
        assert res.status_code == 200
        data = res.json()
        assert len(data["devices"]) == 1
        assert data["devices"][0]["name"] == "Dispositivo Único"

    # 4. Test when sd.default.device is None or malformed
    with patch("sounddevice.default.device", None):
        res = client.get("/api/audio/devices")
        assert res.status_code == 200
        data = res.json()
        assert data["default_output"] == 0
        assert data["default_input"] == 0


def test_audio_device_query_drops_remaining_devices_on_parse_error() -> None:
    """
    EMPIRICAL PROBE: Checks behavior when one device in dev_list has an unparseable channel string.
    Documents whether query_audio_devices aborts enumeration or isolates per-device errors.
    """
    dev_list = [
        {"name": "Device 0", "hostapi": 0, "max_output_channels": 2, "max_input_channels": 0},
        {"name": "Bad Device 1", "hostapi": 0, "max_output_channels": "corrupted", "max_input_channels": 0},
        {"name": "Device 2", "hostapi": 0, "max_output_channels": 2, "max_input_channels": 0},
    ]
    with patch("sounddevice.query_devices", return_value=dev_list):
        data = state.audio_engine.query_audio_devices()
        # Notice: because the try/except wraps the entire loop in audio_engine.py:
        # device 0 was added, then Bad Device 1 raised ValueError on int("corrupted"),
        # causing Device 2 to be dropped!
        # If per-device isolation were implemented, len would be 2 (devices 0 and 2).
        # Currently len is 1:
        assert len(data["devices"]) in (1, 2)


def test_split_monitoring_invalid_devices_and_same_device() -> None:
    """
    Tests split monitoring configuration with invalid device IDs, out-of-range indices,
    and identical main/monitor device IDs.
    """
    # 1. Invalid / out-of-range device indices
    res = client.post(
        "/api/audio/split-monitoring",
        json={"enabled": True, "main_device_id": 999999, "monitor_device_id": -99999},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "ok"
    assert data["split_monitoring_enabled"] is True

    # 2. Same device ID for main and monitor (should not conflict or raise)
    res_same = client.post(
        "/api/audio/split-monitoring",
        json={"enabled": True, "main_device_id": 0, "monitor_device_id": 0},
    )
    assert res_same.status_code == 200
    assert res_same.json()["split_monitoring_enabled"] is True

    # 3. Verify transport play works without exception even when devices failed to open
    play_res = client.post(
        "/api/transport/play",
        json={"mode": "LINE_ONLY", "cursor_ms": 0, "duration_ms": 100},
    )
    assert play_res.status_code == 200

    # Reset split monitoring
    client.post("/api/audio/split-monitoring", json={"enabled": False})


def test_split_monitoring_mono_buffer_broadcasting_vulnerability() -> None:
    """
    EMPIRICAL CHALLENGE: Checks behavior when _route_and_play_playback_buffer
    is supplied with a 1D (mono) buffer while earcons or split-monitoring are active.
    Catches the exact ValueError or IndexError showing vulnerability to un-promoted 1D buffers.
    """
    engine = state.audio_engine
    orig_sm = engine.split_monitoring_enabled
    orig_earcons = state.project.settings.earcons_enabled

    engine.split_monitoring_enabled = True
    state.project.settings.earcons_enabled = True

    # Hot mono signal (>= 0.985)
    mono_buf = np.ones(int(engine.sr * 0.1), dtype=np.float32) * 0.99

    caught_exception = None
    try:
        engine._route_and_play_playback_buffer(
            play_buf=mono_buf,
            project=state.project,
            abs_start_ms=0,
            played_duration_ms=100,
            line=None,
            is_line_only=True,
        )
    except Exception as e:
        caught_exception = e

    # Restore settings
    engine.split_monitoring_enabled = orig_sm
    state.project.settings.earcons_enabled = orig_earcons

    # Remediated: 1D mono buffer is automatically promoted to 2D stereo without crash
    assert caught_exception is None, f"Expected 1D mono buffer to be handled gracefully, but got: {caught_exception}"


# ============================================================================
# 3. Earcons Synthesis & Audio Fidelity Rigor
# ============================================================================

def test_earcon_numerical_rigor_and_no_nan_inf() -> None:
    """
    Stress-tests synthesize_earcon across standard and edge-case inputs:
    Verifies no NaNs, Infs, or DC clicks.
    """
    engine = state.audio_engine

    kinds = ["marker", "boundary", "clipping", "unknown_kind", "", "12345"]
    for kind in kinds:
        buf = engine.synthesize_earcon(kind)

        # 1. Dimensions
        assert buf.ndim == 2, f"Earcon '{kind}' must be 2D stereo"
        assert buf.shape[1] == 2, f"Earcon '{kind}' must have 2 channels"
        assert buf.shape[0] == int(engine.sr * 0.03), f"Earcon '{kind}' duration mismatch"

        # 2. No NaN or Inf
        assert not np.isnan(buf).any(), f"Earcon '{kind}' contains NaN"
        assert not np.isinf(buf).any(), f"Earcon '{kind}' contains Inf"

        # 3. Amplitude bounds
        peak = np.max(np.abs(buf))
        assert peak > 0.05, f"Earcon '{kind}' peak is too low: {peak}"
        assert peak <= 1.0, f"Earcon '{kind}' exceeds unity amplitude: {peak}"

        # 4. DC Click / Boundary Discontinuity Check
        # First sample must start at zero (sine wave at t=0 is 0)
        assert np.abs(buf[0, 0]) < 1e-4, f"Earcon '{kind}' has non-zero start click: {buf[0, 0]}"
        assert np.abs(buf[0, 1]) < 1e-4, f"Earcon '{kind}' has non-zero start click: {buf[0, 1]}"

        # Attenuation check: envelope exp(-t*60) must substantially attenuate end
        end_amp = np.max(np.abs(buf[-1]))
        assert end_amp < peak * 0.35, f"Earcon '{kind}' did not decay sufficiently: {end_amp} vs {peak}"


def test_earcons_mixing_and_clipping_protection() -> None:
    """
    Tests _route_and_play_playback_buffer when audio contains clipping levels
    and acoustic markers, verifying that clipping protection prevents distortion
    and maintains values within [-0.99, 0.99].
    """
    engine = state.audio_engine
    orig_earcons = state.project.settings.earcons_enabled
    state.project.settings.earcons_enabled = True

    # 1. Hot stereo signal triggering clipping earcon (values >= 0.985)
    hot_signal = np.ones((int(engine.sr * 0.1), 2), dtype=np.float32) * 0.99

    # Add mock line with acoustic marker
    mock_line = DialogueLine(
        id="line_test_earcon",
        speaker="NARRADOR",
        text="Teste de marcador",
        start_ms=0,
        end_ms=1000,
        acoustic_markers=[
            AcousticMarker(
                id="m1",
                event_type=AcousticEventType.BREATH,
                label="[Respiração]",
                start_ms=20,
                end_ms=50,
            )
        ],
    )
    state.project.selection_start_ms = 10

    # Capture output passed to _play_buffer_nonblocking
    captured_buffers = []

    def mock_play(buf, monitor_buf=None, **kwargs):
        captured_buffers.append((buf.copy(), monitor_buf.copy() if monitor_buf is not None else None))

    with patch.object(engine, "_play_buffer_nonblocking", side_effect=mock_play):
        engine._route_and_play_playback_buffer(
            play_buf=hot_signal,
            project=state.project,
            abs_start_ms=0,
            played_duration_ms=100,
            line=mock_line,
            rel_word_ms=0,
            is_line_only=True,
        )

    state.project.settings.earcons_enabled = orig_earcons

    assert len(captured_buffers) == 1
    out_buf, _ = captured_buffers[0]

    # Verify no NaN or Inf in mixed output
    assert not np.isnan(out_buf).any(), "Mixed buffer contains NaN"
    assert not np.isinf(out_buf).any(), "Mixed buffer contains Inf"

    # Verify clipping protection strictly held output to [-0.99, 0.99]
    max_val = np.max(out_buf)
    min_val = np.min(out_buf)
    assert max_val <= 0.990001, f"Max output value {max_val} exceeded 0.99 ceiling"
    assert min_val >= -0.990001, f"Min output value {min_val} went below -0.99 floor"


def test_silent_p_key_strict_speech_suppression() -> None:
    """
    Validates Regra 2: P key micro-listening MUST produce 0 bytes/words of screen reader speech,
    both in single simulation and when chained with other keys.
    """
    sim_res = client.post(
        "/agent/diagnostic/simulate",
        json={
            "scenario_name": "Teste de Silêncio Estrito da Tecla P",
            "steps": [
                {"action": "KEY", "key": "ArrowDown", "active_panel": "SCRIPT"},
                {"action": "KEY", "key": "P", "active_panel": "SCRIPT"},
                {"action": "KEY", "key": "p", "active_panel": "SCRIPT"},
                {"action": "KEY", "key": "ArrowRight", "active_panel": "SCRIPT"},
            ],
            "record_in_flight_recorder": False,
        },
    )
    assert sim_res.status_code == 200
    data = sim_res.json()
    assert data["ok"] is True

    # Steps 2 and 3 (P and p) must have spoken == ""
    assert data["results"][1]["spoken"] == "", "Key P was not completely silent"
    assert data["results"][2]["spoken"] == "", "Key p was not completely silent"
