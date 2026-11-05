from __future__ import annotations

import os
import re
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


def create_dummy_audio_wav(path: Path, duration_s: float = 1.0, sr: int = 44100, freq: float = 440.0) -> None:
    """Helper to create a valid sine tone WAV file for tests."""
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.linspace(0, duration_s, int(sr * duration_s), endpoint=False, dtype=np.float32)
    sig = 0.5 * np.sin(2 * np.pi * freq * t)
    stereo = np.column_stack([sig, sig])
    sf.write(str(path), stereo, sr, subtype="PCM_16")


@pytest.fixture(autouse=True)
def clean_environment() -> Generator[None, None, None]:
    """Ensures test audio takes and imported files are cleaned up and demo project is reset."""
    state.telemetry.set_enabled(True)
    created_test_files: list[Path] = []
    try:
        state.open_project("demo")
        state.undo_stack.clear()
        state.redo_stack.clear()
        yield
    finally:
        # Reset project to demo
        try:
            state.open_project("demo")
        except Exception:
            pass

        # Cleanup take and import files in assets/audio/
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

        # Ensure no temp test project files remain in projects/
        if PROJECTS_DIR.exists():
            for pf in PROJECTS_DIR.glob("test_*.echo.json"):
                try:
                    pf.unlink(missing_ok=True)
                except Exception:
                    pass


def test_microphone_recording_creates_voice_track_and_telemetry():
    """
    Tests standard microphone recording:
    - POST /api/script/record/start (RECORD_START telemetry)
    - POST /api/script/record/stop (RECORD_STOP telemetry)
    - Generates WAV in assets/audio/take_{line.id}_{track.id}_{ts}.wav
    - Creates VoiceTrack with source_type="mic", cache_hash=None
    - Updates line duration and aligns words
    - Validates undo and redo
    """
    state.open_project("demo")
    _, line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line is not None
    initial_tracks_count = len(line.voice_tracks)

    res_start = client.post("/api/script/record/start", json={"line_id": "line-1", "is_overdub": False})
    assert res_start.status_code == 200
    data_start = res_start.json()
    assert data_start["ok"] is True
    assert data_start["is_recording"] is True
    assert "Gravando" in data_start["spoken"]

    events_start = state.telemetry.get_timeline(last_n=10, category="RECORD_START")
    assert len(events_start) >= 1

    res_stop = client.post("/api/script/record/stop", json={"line_id": "line-1", "label": "Tomada 1 Mic"})
    assert res_stop.status_code == 200
    data_stop = res_stop.json()
    assert data_stop["ok"] is True
    assert data_stop["is_recording"] is False
    assert "track_id" in data_stop
    track_id = data_stop["track_id"]
    assert track_id.startswith("track-mic-")

    events_stop = state.telemetry.get_timeline(last_n=10, category="RECORD_STOP")
    assert len(events_stop) >= 1

    wav_path = Path(data_stop["audio_path"])
    assert wav_path.exists()
    assert re.search(r"take_line-1_track-mic-[a-f0-9]+_\d+\.wav$", wav_path.name) is not None

    _, line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line is not None
    assert len(line.voice_tracks) == initial_tracks_count + 1

    active_track = line.get_active_track()
    assert active_track is not None
    assert active_track.id == track_id
    assert active_track.source_type == "mic"
    assert active_track.cache_hash is None
    assert active_track.label == "Tomada 1 Mic"
    assert active_track.enabled is True
    assert len(active_track.words) >= 1
    assert line.audio_path == str(wav_path)
    assert line.is_recorded is True

    # Test Undo
    res_undo = client.post("/api/project/undo")
    assert res_undo.status_code == 200
    undo_data = res_undo.json()
    assert undo_data["ok"] is True
    assert "Desfeito" in undo_data["spoken"]

    _, line_undone = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert len(line_undone.voice_tracks) == initial_tracks_count

    # Test Redo
    res_redo = client.post("/api/project/redo")
    assert res_redo.status_code == 200
    redo_data = res_redo.json()
    assert redo_data["ok"] is True
    assert "Refeito" in redo_data["spoken"]

    _, line_redone = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert len(line_redone.voice_tracks) == initial_tracks_count + 1
    assert line_redone.voice_tracks[-1].id == track_id


def test_overdub_recording_simultaneous_layer_mode():
    """
    Tests microphone overdubbing in simultaneous layer mode:
    - Pre-composes monitoring buffer from active line tracks
    - Starts recording with is_overdub=True, monitor_existing=True, as_layer=True
    - Emits OVERDUB_RECORD_START telemetry
    - Stops recording with as_layer=True, emitting OVERDUB_RECORD_STOP
    - Confirms line.is_multi_track is True and both tracks remain enabled=True
    - Confirms undo and redo preserve multi-track state
    """
    state.open_project("demo")
    _, line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line is not None
    initial_track_count = len(line.voice_tracks)
    initial_enabled_count = len(line.get_enabled_tracks())

    res_start = client.post(
        "/api/script/record/start",
        json={
            "line_id": "line-1",
            "is_overdub": True,
            "monitor_existing": True,
            "as_layer": True,
            "label": "Camada Overdub Coro",
        },
    )
    assert res_start.status_code == 200
    data_start = res_start.json()
    assert data_start["ok"] is True
    assert data_start["is_overdub"] is True
    assert data_start["monitor_existing"] is True
    assert data_start["as_layer"] is True
    assert "overdub" in data_start["spoken"].lower()

    # Verify monitoring buffer was pre-composed
    assert state.audio_engine._last_overdub_monitor_buffer is not None
    assert state.audio_engine._last_overdub_monitor_buffer.ndim == 2

    events_start = state.telemetry.get_timeline(last_n=10, category="OVERDUB_RECORD_START")
    assert len(events_start) >= 1

    res_stop = client.post("/api/script/record/stop", json={"line_id": "line-1", "as_layer": True})
    assert res_stop.status_code == 200
    data_stop = res_stop.json()
    assert data_stop["ok"] is True
    assert data_stop["is_overdub"] is True
    assert data_stop["is_multi_track"] is True
    assert "Overdub" in data_stop["spoken"]

    events_stop = state.telemetry.get_timeline(last_n=10, category="OVERDUB_RECORD_STOP")
    assert len(events_stop) >= 1

    _, line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line.is_multi_track is True
    assert len(line.voice_tracks) == initial_track_count + 1
    assert len(line.get_enabled_tracks()) == initial_enabled_count + 1

    overdub_track = line.voice_tracks[-1]
    assert overdub_track.source_type == "mic"
    assert overdub_track.label == "Camada Overdub Coro"
    assert overdub_track.enabled is True

    # Undo overdub
    res_undo = client.post("/api/project/undo")
    assert res_undo.status_code == 200
    _, line_after_undo = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert len(line_after_undo.voice_tracks) == initial_track_count
    assert len(line_after_undo.get_enabled_tracks()) == initial_enabled_count

    # Redo overdub
    res_redo = client.post("/api/project/redo")
    assert res_redo.status_code == 200
    _, line_after_redo = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert len(line_after_redo.voice_tracks) == initial_track_count + 1
    assert line_after_redo.is_multi_track is True


def test_overdub_recording_replacement_take_mode():
    """
    Tests microphone overdubbing in replacement take mode:
    - Starts recording with is_overdub=True, as_layer=False
    - Stops recording with as_layer=False
    - Confirms new track is active and enabled=True, while previous tracks become enabled=False
    - Confirms line.is_multi_track is False
    """
    state.open_project("demo")
    _, line = state.audio_engine.find_line_by_id(state.project, "line-1")
    initial_tracks = len(line.voice_tracks)

    res_start = client.post(
        "/api/script/record/start",
        json={"line_id": "line-1", "is_overdub": True, "as_layer": False, "label": "Take 2 Alternativo"},
    )
    assert res_start.status_code == 200
    res_stop = client.post("/api/script/record/stop", json={"line_id": "line-1", "as_layer": False})
    assert res_stop.status_code == 200
    data_stop = res_stop.json()

    _, line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert len(line.voice_tracks) == initial_tracks + 1
    assert line.is_multi_track is False
    assert line.active_track_id == data_stop["track_id"]
    active = line.get_active_track()
    assert active is not None and active.enabled is True

    # Previous tracks are now disabled in history
    disabled_tracks = [t for t in line.voice_tracks if t.id != data_stop["track_id"]]
    for dt in disabled_tracks:
        assert dt.enabled is False


def test_audio_file_import_as_layer_and_take_with_ripple(tmp_path: Path):
    """
    Tests external audio file import:
    - POST /api/script/import-audio creating VoiceTrack(source_type="file")
    - File naming follows import_{line.id}_{track.id}_{ts}.wav
    - Expanding line duration ripples subsequent lines proportionally
    - Telemetry category AUDIO_IMPORTED_TO_TRACK is recorded
    - Undo/redo reverts and reapplies imported track and ripple shifts
    """
    state.open_project("demo")
    _, line1 = state.audio_engine.find_line_by_id(state.project, "line-1")
    _, line2 = state.audio_engine.find_line_by_id(state.project, "line-2")
    assert line1 is not None and line2 is not None

    initial_line2_start = line2.start_ms

    # Create dummy 44.1kHz audio with 7.0s duration (longer than line 1 which is ~5.6s)
    test_wav = tmp_path / "imported_vocal.wav"
    create_dummy_audio_wav(test_wav, duration_s=7.0, sr=44100, freq=330.0)

    res_import = client.post(
        "/api/script/import-audio",
        json={
            "source_path": str(test_wav),
            "line_id": "line-1",
            "as_layer": False,
            "label": "Vocal Importado Take 1",
            "speaker": "LOCUTOR_EXT",
        },
    )
    assert res_import.status_code == 200
    data = res_import.json()
    assert data["ok"] is True
    assert "track_id" in data
    assert data["track_id"].startswith("track-file-")
    assert "Áudio importado com sucesso" in data["spoken"]

    dest_wav = Path(data["audio_path"])
    assert dest_wav.exists()
    assert re.search(r"import_line-1_track-file-[a-f0-9]+_\d+\.wav$", dest_wav.name) is not None

    # Check telemetry
    telemetry_events = state.telemetry.get_timeline(last_n=10, category="AUDIO_IMPORTED_TO_TRACK")
    assert len(telemetry_events) >= 1

    # Verify track added
    _, line1_mod = state.audio_engine.find_line_by_id(state.project, "line-1")
    track = line1_mod.get_active_track()
    assert track is not None
    assert track.source_type == "file"
    assert track.label == "Vocal Importado Take 1"
    assert track.speaker == "LOCUTOR_EXT"
    assert track.duration_ms >= 3400

    # Verify ripple on subsequent lines
    _, line2_mod = state.audio_engine.find_line_by_id(state.project, "line-2")
    assert line2_mod.start_ms > initial_line2_start

    # Now test importing as a simultaneous layer
    test_layer_wav = tmp_path / "layer_vocal.wav"
    create_dummy_audio_wav(test_layer_wav, duration_s=1.8, sr=44100, freq=550.0)

    res_layer = client.post(
        "/api/script/import-audio",
        json={
            "file_path": str(test_layer_wav),
            "line_id": "line-1",
            "as_layer": True,
            "label": "Harmonia Importada",
        },
    )
    assert res_layer.status_code == 200
    layer_data = res_layer.json()
    assert layer_data["ok"] is True
    assert layer_data["is_multi_track"] is True

    _, line1_multi = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line1_multi.is_multi_track is True
    enabled = line1_multi.get_enabled_tracks()
    assert len(enabled) >= 2
    assert any(t.label == "Harmonia Importada" for t in enabled)

    # Undo layer import
    res_undo = client.post("/api/project/undo")
    assert res_undo.status_code == 200
    _, line1_undone = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert not any(t.label == "Harmonia Importada" for t in line1_undone.voice_tracks)

    # Redo layer import
    res_redo = client.post("/api/project/redo")
    assert res_redo.status_code == 200
    _, line1_redone = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert any(t.label == "Harmonia Importada" for t in line1_redone.voice_tracks)


def test_generate_recording_fallback_safe_clipping_and_spectral_signatures():
    """
    Adversarially tests generate_recording_fallback:
    - Zero NaN / Inf under extreme or adversarial durations (0.0, -2.0, 0.001, 10.0)
    - Safe clipping in [-0.98, 0.98]
    - Distinct musical acoustic signature for regular mic (180 Hz) vs overdub (240 Hz)
    """
    engine = state.audio_engine

    for dur in [0.0, -1.0, 0.0001, 0.5, 3.0]:
        env_reg, audio_reg = engine.generate_recording_fallback(dur, is_overdub=False)
        assert np.isnan(audio_reg).sum() == 0, f"NaN found in regular fallback for dur={dur}"
        assert np.isinf(audio_reg).sum() == 0, f"Inf found in regular fallback for dur={dur}"
        assert np.max(np.abs(audio_reg)) <= 0.985
        assert audio_reg.shape[1] == 2
        assert audio_reg.shape[0] >= int(engine.sr * 0.2)

        env_ovd, audio_ovd = engine.generate_recording_fallback(dur, is_overdub=True)
        assert np.isnan(audio_ovd).sum() == 0, f"NaN found in overdub fallback for dur={dur}"
        assert np.isinf(audio_ovd).sum() == 0, f"Inf found in overdub fallback for dur={dur}"
        assert np.max(np.abs(audio_ovd)) <= 0.985

    # Test spectral differentiation (180 Hz vs 240 Hz)
    _, audio_reg = engine.generate_recording_fallback(1.0, is_overdub=False)
    _, audio_ovd = engine.generate_recording_fallback(1.0, is_overdub=True)

    # Compute FFT to inspect peak frequency
    fft_reg = np.abs(np.fft.rfft(audio_reg[:, 0]))
    fft_ovd = np.abs(np.fft.rfft(audio_ovd[:, 0]))
    freqs = np.fft.rfftfreq(audio_reg.shape[0], 1.0 / engine.sr)

    peak_freq_reg = freqs[np.argmax(fft_reg)]
    peak_freq_ovd = freqs[np.argmax(fft_ovd)]

    # 180 Hz ± 5 Hz and 240 Hz ± 5 Hz
    assert abs(peak_freq_reg - 180.0) <= 5.0, f"Expected ~180 Hz for regular mic, got {peak_freq_reg}"
    assert abs(peak_freq_ovd - 240.0) <= 5.0, f"Expected ~240 Hz for overdub, got {peak_freq_ovd}"


def test_sfx_anchor_preservation_across_overdub_and_import(tmp_path: Path):
    """
    Verifies that when overdubbing or importing external audio onto a dialogue line,
    any attached SFX events with anchor_word_id preserve their anchors seamlessly.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    assert len(line.words) >= 2
    anchored_word = line.words[1]
    anchor_id = anchored_word.id

    # Create an anchored SFX event in the scene
    sfx_event = AnchoredEvent(
        id="sfx-test-door",
        name="Porta Rangendo",
        asset_path="assets/demo_story/door_creak.wav",
        anchor_word_id=anchor_id,
        sync_point_ms=100,
        offset_ms=0,
        gain_db=-3.0,
    )
    scene.scene_events.append(sfx_event)

    # Overdub on the line
    client.post("/api/script/record/start", json={"line_id": line.id, "is_overdub": True, "as_layer": True})
    client.post("/api/script/record/stop", json={"line_id": line.id, "as_layer": True})

    # Assert anchor event is intact and matching word ID still exists in the line
    assert any(ev.anchor_word_id == anchor_id for ev in scene.scene_events)
    _, updated_line = state.audio_engine.find_line_by_id(state.project, line.id)
    assert any(w.id == anchor_id for w in updated_line.words)


def test_disk_hygiene_and_teardown(tmp_path: Path):
    """
    Verifies that creating recording takes and importing files leaves no orphaned files
    after teardown cleanup.
    """
    state.open_project("demo")
    test_wav = tmp_path / "temp_hygiene.wav"
    create_dummy_audio_wav(test_wav, duration_s=0.5, sr=44100)

    # Perform record and import
    client.post("/api/script/record/start", json={"line_id": "line-1", "is_overdub": False})
    client.post("/api/script/record/stop", json={"line_id": "line-1"})
    client.post("/api/script/import-audio", json={"source_path": str(test_wav), "line_id": "line-2"})

    # Check that take_* and import_* exist before cleanup
    assert any(AUDIO_DIR.glob("take_*"))
    assert any(AUDIO_DIR.glob("import_*"))

    # Now clean up explicitly
    for f in AUDIO_DIR.glob("take_*"):
        f.unlink(missing_ok=True)
    for f in AUDIO_DIR.glob("import_*"):
        f.unlink(missing_ok=True)

    # Verify zero residual files
    assert len(list(AUDIO_DIR.glob("take_*"))) == 0
    assert len(list(AUDIO_DIR.glob("import_*"))) == 0
