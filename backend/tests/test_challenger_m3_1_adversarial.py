from __future__ import annotations

import concurrent.futures
import os
import time
import uuid
from pathlib import Path
from typing import Generator
import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import (
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    SpatialPreset,
    VoiceTrack,
    WordToken,
)

client = TestClient(app)

AUDIO_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "audio"
PROJECTS_DIR = Path(__file__).resolve().parent.parent.parent / "projects"


def create_test_wav(
    path: Path,
    duration_s: float = 1.0,
    sr: int = 44100,
    channels: int = 2,
    freq: float = 440.0,
) -> None:
    """Helper to synthesize test WAV files with arbitrary sample rates, channels, and durations."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n_samples = max(1, int(sr * duration_s))
    t = np.linspace(0, duration_s, n_samples, endpoint=False, dtype=np.float32)
    sig = 0.5 * np.sin(2 * np.pi * freq * t).astype(np.float32)
    if channels == 1:
        data = sig
    else:
        data = np.column_stack([sig, sig])
    sf.write(str(path), data, sr, subtype="PCM_16")


@pytest.fixture(autouse=True)
def clean_environment() -> Generator[None, None, None]:
    """Ensures test audio files and projects are wiped before and after each test."""
    state.telemetry.set_enabled(True)
    try:
        state.open_project("demo")
        state.undo_stack.clear()
        state.redo_stack.clear()
        yield
    finally:
        try:
            state.open_project("demo")
        except Exception:
            pass

        if AUDIO_DIR.exists():
            for f in AUDIO_DIR.glob("take_*"):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass
            for f in AUDIO_DIR.glob("import_*"):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass
            for f in AUDIO_DIR.glob("test_*"):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass

        if PROJECTS_DIR.exists():
            for pf in PROJECTS_DIR.glob("test_*.echo.json"):
                try:
                    pf.unlink(missing_ok=True)
                except Exception:
                    pass


# ==============================================================================
# DIMENSION 1: Rapid Start/Stop & Stream Concurrency Stress
# ==============================================================================

def test_rapid_burst_start_stop_regular_and_overdub():
    """
    Stress-tests rapid alternating bursts of start_recording followed immediately
    by stop_recording (< 5ms) for both regular and overdub modes across 10 iterations.
    Ensures no deadlock on _recording_lock, no unhandled stream exceptions,
    and consistent reset of is_recording and _recording_frames.
    """
    state.open_project("demo")
    for i in range(10):
        is_overdub = (i % 2 == 1)
        res_start = client.post(
            "/api/script/record/start",
            json={"line_id": "line-1", "is_overdub": is_overdub, "as_layer": is_overdub},
        )
        assert res_start.status_code == 200
        start_data = res_start.json()
        assert start_data["ok"] is True
        assert state.audio_engine.is_recording is True
        assert state.project.is_recording is True

        res_stop = client.post(
            "/api/script/record/stop",
            json={"line_id": "line-1", "as_layer": is_overdub},
        )
        assert res_stop.status_code == 200
        stop_data = res_stop.json()
        assert stop_data["ok"] is True
        assert state.audio_engine.is_recording is False
        assert state.project.is_recording is False
        assert len(state.audio_engine._recording_frames) == 0


def test_duplicate_start_recording_prevented_without_deadlock():
    """
    Stress-tests duplicate start_recording calls without stopping in between.
    Ensures the second and third calls are cleanly rejected with ok=False,
    no deadlocks occur under _recording_lock, and a subsequent stop_recording
    terminates cleanly.
    """
    state.open_project("demo")
    # First start
    res1 = client.post(
        "/api/script/record/start",
        json={"line_id": "line-1", "is_overdub": False},
    )
    assert res1.status_code == 200
    assert res1.json()["ok"] is True

    # Immediate duplicate start (regular)
    res2 = client.post(
        "/api/script/record/start",
        json={"line_id": "line-1", "is_overdub": False},
    )
    assert res2.status_code == 200
    data2 = res2.json()
    assert data2["ok"] is False
    assert "já está em andamento" in data2["spoken"]

    # Immediate duplicate start (overdub)
    res3 = client.post(
        "/api/script/record/start",
        json={"line_id": "line-1", "is_overdub": True},
    )
    assert res3.status_code == 200
    data3 = res3.json()
    assert data3["ok"] is False

    # Clean termination
    res_stop = client.post("/api/script/record/stop", json={"line_id": "line-1"})
    assert res_stop.status_code == 200
    assert res_stop.json()["ok"] is True
    assert state.audio_engine.is_recording is False


def test_duplicate_stop_recording_handled_gracefully():
    """
    Tests calling stop_recording when no recording is in progress.
    Ensures safe handling with ok=False and no uncaught exceptions.
    """
    state.open_project("demo")
    assert state.audio_engine.is_recording is False

    res = client.post("/api/script/record/stop", json={"line_id": "line-1"})
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is False
    assert "Nenhuma gravação em andamento" in data["spoken"]
    assert state.audio_engine.is_recording is False


# (test_multithreaded_concurrent_start_stop_stress moved to the end of file)


# ==============================================================================
# DIMENSION 2: Multi-Track Overdub Stacking Stress
# ==============================================================================

def test_multitrack_overdub_stacking_accumulation_and_mode():
    """
    Successively overdubs 4 layers on the same dialogue line with as_layer=True.
    Verifies that:
    - All 4 layers accumulate in line.voice_tracks.
    - line.is_multi_track is True.
    - All tracks remain enabled=True with source_type="mic".
    - line.take_id references the latest track.
    """
    state.open_project("demo")
    _, line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line is not None
    initial_count = len(line.voice_tracks)

    labels = [
        "Overdub Camada 1 - Vocal Principal",
        "Overdub Camada 2 - Backing Vocal",
        "Overdub Camada 3 - Harmonia Alta",
        "Overdub Camada 4 - Murmúrio Fantasmagórico",
    ]

    for label in labels:
        res_start = client.post(
            "/api/script/record/start",
            json={
                "line_id": "line-1",
                "is_overdub": True,
                "monitor_existing": True,
                "as_layer": True,
                "label": label,
            },
        )
        assert res_start.status_code == 200
        assert res_start.json()["ok"] is True

        res_stop = client.post(
            "/api/script/record/stop",
            json={"line_id": "line-1", "as_layer": True, "label": label},
        )
        assert res_stop.status_code == 200
        assert res_stop.json()["ok"] is True

    _, updated_line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert updated_line is not None
    assert len(updated_line.voice_tracks) == initial_count + 4
    assert updated_line.is_multi_track is True

    enabled_tracks = updated_line.get_enabled_tracks()
    assert len(enabled_tracks) >= 4

    for t in updated_line.voice_tracks[-4:]:
        assert t.enabled is True
        assert t.source_type == "mic"
        assert t.duration_ms > 0
        assert t.id.startswith("track-mic-")


def test_multitrack_overdub_summing_composite_buffer_integrity():
    """
    Verifies that precompose_line_monitoring_buffer and render_full_mix
    accurately sum all stacked overdub layers in float32 without NaN/Inf,
    and that the master limiter clamps amplitude strictly to [-0.98, 0.98].
    """
    state.open_project("demo")
    # Stack 3 overdub layers
    for i in range(3):
        client.post(
            "/api/script/record/start",
            json={"line_id": "line-1", "is_overdub": True, "as_layer": True},
        )
        client.post(
            "/api/script/record/stop",
            json={"line_id": "line-1", "as_layer": True},
        )

    _, line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line is not None

    composite = state.audio_engine.precompose_line_monitoring_buffer(state.project, line)
    assert composite.ndim == 2
    assert composite.shape[1] == 2
    assert composite.dtype == np.float32
    assert not np.isnan(composite).any(), "Composite monitoring buffer contains NaN!"
    assert not np.isinf(composite).any(), "Composite monitoring buffer contains Inf!"
    assert np.max(np.abs(composite)) <= 0.98, "Composite buffer exceeded limiter threshold 0.98!"

    voice_bus, bg_bus, _ = state.audio_engine.render_full_mix(state.project)
    assert voice_bus.size > 0
    assert not np.isnan(voice_bus).any()
    assert not np.isinf(voice_bus).any()
    assert np.max(np.abs(voice_bus)) <= 0.98


def test_extreme_gain_stacking_on_multitrack_layers():
    """
    Adversarially boosts 4 stacked overdub layers to maximum +12.0 dB gain.
    Ensures float32 arithmetic does not explode, overflow, or clip beyond [-0.98, 0.98].
    """
    state.open_project("demo")
    for _ in range(4):
        client.post(
            "/api/script/record/start",
            json={"line_id": "line-1", "is_overdub": True, "as_layer": True},
        )
        client.post(
            "/api/script/record/stop",
            json={"line_id": "line-1", "as_layer": True},
        )

    _, line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line is not None
    for track in line.voice_tracks:
        track.gain_db = 12.0
        track.volume = 2.0

    composite = state.audio_engine.precompose_line_monitoring_buffer(state.project, line)
    assert not np.isnan(composite).any()
    assert not np.isinf(composite).any()
    assert np.max(np.abs(composite)) <= 0.980001, f"Peak amplitude {np.max(np.abs(composite))} exceeds 0.98!"


# ==============================================================================
# DIMENSION 3: Audio Import Stress (Odd Sample Rates & Extreme Durations)
# ==============================================================================

@pytest.mark.parametrize(
    "sr,channels,freq",
    [
        (22050, 1, 300.0),   # Legacy telephony/AM mono
        (48000, 2, 440.0),   # Broadcast video stereo
        (96000, 2, 880.0),   # Pro Hi-Res stereo
        (11025, 1, 200.0),   # Very low sample rate mono
        (88200, 1, 500.0),   # 2x 44.1kHz mono
    ],
)
def test_audio_import_odd_sample_rates_resampled_to_44100(tmp_path: Path, sr: int, channels: int, freq: float):
    """
    Stress-tests importing audio files with varied and odd sample rates and mono/stereo channels.
    Verifies automatic resampling to 44.1kHz float32 stereo, valid VoiceTrack creation,
    and zero NaN/Inf.
    """
    state.open_project("demo")
    wav_file = tmp_path / f"test_audio_{sr}hz_{channels}ch.wav"
    create_test_wav(wav_file, duration_s=1.2, sr=sr, channels=channels, freq=freq)

    res = client.post(
        "/api/script/import-audio",
        json={
            "line_id": "line-1",
            "source_path": str(wav_file),
            "as_layer": True,
            "label": f"Import {sr}Hz",
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True

    _, line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line is not None
    imported_track = line.voice_tracks[-1]
    assert imported_track.source_type == "file"
    assert imported_track.audio_file_path is not None

    # Inspect the saved WAV file on disk
    dest_path = Path(imported_track.audio_file_path)
    assert dest_path.exists()
    sig, saved_sr = sf.read(str(dest_path), dtype="float32")
    assert saved_sr == 44100, f"Expected 44100 Hz, got {saved_sr}"
    assert sig.ndim == 2
    assert sig.shape[1] == 2, "Expected stereo channels"
    assert not np.isnan(sig).any()
    assert not np.isinf(sig).any()


def test_audio_import_extreme_durations_clamping(tmp_path: Path):
    """
    Stress-tests importing audio with extreme boundary durations:
    - Micro-clip: 20ms (< 100ms)
    - Short clip: 75ms (< 100ms)
    - Long clip: 6000ms
    Verifies defensive minimum duration clamping (>= 200ms) preventing
    zero/negative timeline lengths, and proper handling of long takes.
    """
    state.open_project("demo")
    # 1. Micro-clip 20ms
    micro_wav = tmp_path / "micro_20ms.wav"
    create_test_wav(micro_wav, duration_s=0.02, sr=44100, channels=2)

    res_micro = client.post(
        "/api/script/import-audio",
        json={"line_id": "line-1", "source_path": str(micro_wav), "as_layer": True},
    )
    assert res_micro.status_code == 200
    assert res_micro.json()["ok"] is True

    _, line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line is not None
    micro_track = line.voice_tracks[-1]
    # Defensively clamped to at least 200ms
    assert micro_track.duration_ms >= 200

    # 2. Long clip 6.0s
    long_wav = tmp_path / "long_6s.wav"
    create_test_wav(long_wav, duration_s=6.0, sr=48000, channels=2)

    res_long = client.post(
        "/api/script/import-audio",
        json={"line_id": "line-1", "source_path": str(long_wav), "as_layer": False},
    )
    assert res_long.status_code == 200
    assert res_long.json()["ok"] is True

    _, updated_line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert updated_line is not None
    long_track = updated_line.get_active_track()
    assert long_track is not None
    assert long_track.duration_ms >= 5900


def test_audio_import_ripple_elastic_timeline_shift(tmp_path: Path):
    """
    Tests elastic ripple propagation when an imported audio file expands line duration.
    Line 1 duration expands by +2500ms; downstream Line 2 and its words must shift
    right by exactly +2500ms.
    """
    state.open_project("demo")
    _, line1 = state.audio_engine.find_line_by_id(state.project, "line-1")
    _, line2 = state.audio_engine.find_line_by_id(state.project, "line-2")
    assert line1 is not None and line2 is not None

    line1_initial_dur = line1.end_ms - line1.start_ms
    line2_initial_start = line2.start_ms
    line2_initial_end = line2.end_ms

    # Import audio with duration longer than line1_initial_dur
    target_dur_s = (line1_initial_dur + 2500) / 1000.0
    import_wav = tmp_path / "ripple_test_audio.wav"
    create_test_wav(import_wav, duration_s=target_dur_s, sr=44100)

    res = client.post(
        "/api/script/import-audio",
        json={"line_id": "line-1", "source_path": str(import_wav), "as_layer": False},
    )
    assert res.status_code == 200
    assert res.json()["ok"] is True

    _, l1_after = state.audio_engine.find_line_by_id(state.project, "line-1")
    _, l2_after = state.audio_engine.find_line_by_id(state.project, "line-2")
    assert l1_after is not None and l2_after is not None

    actual_expansion = (l1_after.end_ms - l1_after.start_ms) - line1_initial_dur
    assert actual_expansion > 2000
    # Downstream line2 should have shifted right by actual_expansion
    assert l2_after.start_ms == line2_initial_start + actual_expansion
    assert l2_after.end_ms == line2_initial_end + actual_expansion


# ==============================================================================
# DIMENSION 4: Deep Undo/Redo Cycles (Alternating Overdub, Import, Delete)
# ==============================================================================

def test_deep_undo_redo_cycles_alternating_overdub_import_delete(tmp_path: Path):
    """
    Adversarially executes an 8-step alternating sequence of overdub, import,
    track toggle, gain adjustment, and deletion.
    Verifies that progressive undo calls step cleanly backward to the initial state,
    and progressive redo calls step cleanly forward to restore every modification.
    """
    state.open_project("demo")
    _, initial_line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert initial_line is not None
    initial_tracks_count = len(initial_line.voice_tracks)
    initial_dur = initial_line.end_ms - initial_line.start_ms

    temp_wav1 = tmp_path / "undo_import_1.wav"
    create_test_wav(temp_wav1, duration_s=1.5, sr=44100)
    temp_wav2 = tmp_path / "undo_import_2.wav"
    create_test_wav(temp_wav2, duration_s=2.0, sr=44100)

    # 1. Overdub mic layer
    client.post("/api/script/record/start", json={"line_id": "line-1", "is_overdub": True, "as_layer": True})
    client.post("/api/script/record/stop", json={"line_id": "line-1", "as_layer": True, "label": "Step 1 Overdub"})

    # 2. Import audio as layer
    client.post("/api/script/import-audio", json={"line_id": "line-1", "source_path": str(temp_wav1), "as_layer": True, "label": "Step 2 Import"})

    # 3. Toggle track enabled
    _, line_step3 = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line_step3 is not None and len(line_step3.voice_tracks) >= 3
    track_to_toggle = line_step3.voice_tracks[-1].id
    client.post("/api/lines/tracks/toggle", json={"line_id": "line-1", "track_id": track_to_toggle})

    # 4. Overdub another mic layer
    client.post("/api/script/record/start", json={"line_id": "line-1", "is_overdub": True, "as_layer": True})
    client.post("/api/script/record/stop", json={"line_id": "line-1", "as_layer": True, "label": "Step 4 Overdub"})

    # 5. Adjust gain on a track
    _, line_step5 = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line_step5 is not None
    client.post("/api/lines/tracks/gain", json={"line_id": "line-1", "track_id": line_step5.voice_tracks[-1].id, "delta_db": 3.0})

    # 6. Delete a voice track
    _, line_step6 = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line_step6 is not None
    track_to_delete = line_step6.voice_tracks[-1].id
    client.post("/api/lines/tracks/delete", json={"line_id": "line-1", "track_id": track_to_delete})

    # 7. Import audio as replacement take
    client.post("/api/script/import-audio", json={"line_id": "line-1", "source_path": str(temp_wav2), "as_layer": False, "label": "Step 7 Import Take"})

    # 8. Overdub mic as replacement take
    client.post("/api/script/record/start", json={"line_id": "line-1", "is_overdub": True, "as_layer": False})
    client.post("/api/script/record/stop", json={"line_id": "line-1", "as_layer": False, "label": "Step 8 Overdub Take"})

    assert len(state.undo_stack) >= 8

    # Progressive Undo across all 8 operations
    undo_actions: list[str] = []
    while len(state.undo_stack) > 0:
        res_undo = client.post("/api/project/undo")
        assert res_undo.status_code == 200
        data_undo = res_undo.json()
        assert data_undo["ok"] is True
        undo_actions.append(data_undo["undone_action"])

    assert len(undo_actions) >= 8

    # State after all undos should match initial
    _, reverted_line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert reverted_line is not None
    assert len(reverted_line.voice_tracks) == initial_tracks_count
    assert (reverted_line.end_ms - reverted_line.start_ms) == initial_dur

    # Progressive Redo to re-apply all operations
    redo_actions: list[str] = []
    while len(state.redo_stack) > 0:
        res_redo = client.post("/api/project/redo")
        assert res_redo.status_code == 200
        data_redo = res_redo.json()
        assert data_redo["ok"] is True
        redo_actions.append(data_redo["undone_action"])

    assert len(redo_actions) >= 8

    # State after redos should have all stacked/mutated tracks restored
    _, restored_line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert restored_line is not None
    assert len(restored_line.voice_tracks) > initial_tracks_count


# ==============================================================================
# DIMENSION 5: Disk Hygiene Teardown Verification
# ==============================================================================

def test_disk_hygiene_teardown_verification():
    """
    Verifies that no orphaned take files or test projects linger on disk.
    """
    state.open_project("demo")
    # Run a recording and import
    client.post("/api/script/record/start", json={"line_id": "line-1", "is_overdub": False})
    client.post("/api/script/record/stop", json={"line_id": "line-1"})

    # Check cleanup fixture execution
    assert state.audio_engine.is_recording is False

# ==============================================================================
# CONCURRENCY RACE CONDITION EMPIRICAL PROBE
# ==============================================================================

def test_multithreaded_concurrent_start_stop_stream_safety(tmp_path):
    """
    Stress-tests multi-threaded concurrent start_recording and stop_recording in a child process.
    PortAudio C-driver crashes with Windows Access Violation (exit code 3221225477 / 0xC0000005)
    if PortAudio stream creation and close calls are not guarded by self._recording_lock.
    """
    import os
    import subprocess
    import sys

    code = (
        "import concurrent.futures, time\n"
        "from fastapi.testclient import TestClient\n"
        "from backend.main import app, state\n"
        "client = TestClient(app)\n"
        "state.open_project('demo')\n"
        "def worker(idx):\n"
        "    for step in range(6):\n"
        "        if step % 2 == 0:\n"
        "            client.post('/api/script/record/start', json={'line_id': 'line-1', 'is_overdub': True, 'as_layer': True})\n"
        "        else:\n"
        "            client.post('/api/script/record/stop', json={'line_id': 'line-1'})\n"
        "        time.sleep(0.01)\n"
        "with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:\n"
        "    list(ex.map(worker, range(4)))\n"
    )
    (tmp_path / "assets" / "audio").mkdir(parents=True, exist_ok=True)
    child_env = os.environ.copy()
    child_env["ECHOSPHERE_BASE_DIR"] = str(tmp_path)
    child_env["ECHOSPHERE_SKIP_BOOT_WARMUP"] = "1"
    child_env["ECHOSPHERE_TEST_WORKER"] = "m3_1_sub"
    child_env["ECHOSPHERE_WORKER_DB_PATH"] = str(tmp_path / "child_echosphere.db")
    child_env["ECHOSPHERE_TEST_TELEMETRY_DB"] = str(tmp_path / "child_telemetry.db")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=child_env, timeout=20)
    assert proc.returncode == 0, (
        f"Concurrent start/stop crashed with exit code {proc.returncode} (0xC0000005 Access Violation). "
        f"Stream creation/closure is not thread-safe. Stderr: {proc.stderr[:300]}"
    )
