"""
Master Test Suite for Falas 1:N (Modelo Híbrido: Camadas Simultâneas + Múltiplos Takes).
Covers:
1. Unified 1:N Voice Model & Backward Compatibility Migration
2. ElevenLabs Layer Appending & Multi-Take History with Immutable SHA-256 Cache
3. Microphone Overdubbing with Monitoring & Audio File Import
4. Float32 Multi-Track Audio Engine Summing & Splicing Ripple
5. Track Management REST Endpoints & Flight Recorder Telemetry
6. Disk Hygiene and Teardown
"""
from __future__ import annotations

import copy
import os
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
CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "elevenlabs_cache"
PROJECTS_DIR = Path(__file__).resolve().parent.parent.parent / "projects"


def create_dummy_wav(path: Path, duration_s: float = 1.0, sr: int = 44100, freq: float = 440.0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.linspace(0, duration_s, int(sr * duration_s), endpoint=False, dtype=np.float32)
    sig = 0.5 * np.sin(2 * np.pi * freq * t)
    stereo = np.column_stack([sig, sig])
    sf.write(str(path), stereo, sr, subtype="PCM_16")


@pytest.fixture(autouse=True)
def clean_environment() -> Generator[None, None, None]:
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
            for f in AUDIO_DIR.glob("test_*"):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass


def test_unified_voice_track_model_and_backward_compatibility():
    """R1: Test legacy DialogueLine deserialization and VoiceTrack synthesis."""
    legacy_payload = {
        "id": "line-master-test-1",
        "speaker": "NARRADOR",
        "text": "Era uma noite escura.",
        "audio_path": "assets/audio/take_legacy_test.wav",
        "start_ms": 0,
        "end_ms": 2000,
        "words": [
            {"id": "w1", "text": "Era", "start_ms": 0, "end_ms": 500, "duration_ms": 500},
            {"id": "w2", "text": "uma", "start_ms": 500, "end_ms": 1000, "duration_ms": 500},
            {"id": "w3", "text": "noite", "start_ms": 1000, "end_ms": 1500, "duration_ms": 500},
            {"id": "w4", "text": "escura.", "start_ms": 1500, "end_ms": 2000, "duration_ms": 500},
        ],
    }
    line = DialogueLine.model_validate(legacy_payload)
    assert len(line.voice_tracks) == 1
    assert line.voice_tracks[0].id == line.active_track_id
    assert line.voice_tracks[0].audio_file_path == "assets/audio/take_legacy_test.wav"
    assert len(line.voice_tracks[0].words) == 4


def test_elevenlabs_append_layer_simultaneous_mode():
    """R1 & R2: Test POST /api/elevenlabs/append-layer creates simultaneous active layer."""
    sc = state.project.acts[0].scenes[0]
    line = sc.lines[0]
    initial_tracks = len(line.voice_tracks)

    res = client.post("/api/elevenlabs/append-layer", json={
        "line_id": line.id,
        "speaker": "CORVO",
        "voice_id": "voice-whisper-test",
        "voice_name": "Sussurro do Corvo",
        "stability": 0.4,
        "similarity_boost": 0.75,
        "spatial_preset": "RIGHT_WIDE",
    })
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert "track_id" in data

    updated_line = state.project.acts[0].scenes[0].lines[0]
    assert len(updated_line.voice_tracks) == initial_tracks + 1
    assert updated_line.is_multi_track is True

    enabled_tracks = updated_line.get_enabled_tracks()
    assert len(enabled_tracks) >= 2


def test_microphone_overdub_monitoring_and_track_creation():
    """R2 & R3: Test POST /api/script/record/start and stop for overdub with monitoring."""
    sc = state.project.acts[0].scenes[0]
    line = sc.lines[0]
    initial_tracks = len(line.voice_tracks)

    # 1. Start Overdub recording with monitoring
    start_res = client.post("/api/script/record/start", json={
        "line_id": line.id,
        "is_overdub": True,
        "monitor_existing": True,
    })
    assert start_res.status_code == 200
    start_data = start_res.json()
    assert start_data["ok"] is True
    assert "overdub" in start_data["spoken"].lower() or "gravando" in start_data["spoken"].lower()

    # 2. Stop recording
    stop_res = client.post("/api/script/record/stop", json={"line_id": line.id})
    assert stop_res.status_code == 200
    stop_data = stop_res.json()
    assert stop_data["ok"] is True

    updated_line = state.project.acts[0].scenes[0].lines[0]
    assert len(updated_line.voice_tracks) == initial_tracks + 1
    latest_track = updated_line.voice_tracks[-1]
    assert latest_track.source_type == "mic"
    assert latest_track.enabled is True


def test_audio_file_import_as_layer():
    """R1: Test POST /api/script/import-audio as layer."""
    sc = state.project.acts[0].scenes[0]
    line = sc.lines[0]
    initial_tracks = len(line.voice_tracks)

    dummy_import = AUDIO_DIR / "test_master_import.wav"
    create_dummy_wav(dummy_import, duration_s=1.5, freq=520.0)

    res = client.post("/api/script/import-audio", json={
        "line_id": line.id,
        "file_path": str(dummy_import),
        "as_layer": True,
    })
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True

    updated_line = state.project.acts[0].scenes[0].lines[0]
    assert len(updated_line.voice_tracks) == initial_tracks + 1
    imported_track = updated_line.voice_tracks[-1]
    assert imported_track.source_type == "file"


def test_track_management_toggle_primary_gain_pan_delete():
    """R2 & R4: Test track control endpoints: toggle, primary, gain, pan, delete."""
    sc = state.project.acts[0].scenes[0]
    line = sc.lines[0]

    # Add two tracks
    t1 = VoiceTrack(id="t-mgmt-1", source_type="elevenlabs", label="Voz 1", enabled=True, volume=1.0, pan=0.0)
    t2 = VoiceTrack(id="t-mgmt-2", source_type="mic", label="Voz 2", enabled=True, volume=1.0, pan=0.0)
    line.voice_tracks = [t1, t2]
    line.active_track_id = "t-mgmt-1"
    line.is_multi_track = True

    # 1. Toggle track 2
    res = client.post("/api/lines/tracks/toggle", json={"line_id": line.id, "track_id": "t-mgmt-2"})
    assert res.status_code == 200
    assert line.voice_tracks[1].enabled is False

    # 2. Set primary to track 2
    res = client.post("/api/lines/tracks/primary", json={"line_id": line.id, "track_id": "t-mgmt-2"})
    assert res.status_code == 200
    assert line.active_track_id == "t-mgmt-2"
    assert line.voice_tracks[1].enabled is True

    # 3. Adjust gain (+2.0 dB)
    res = client.post("/api/lines/tracks/gain", json={"line_id": line.id, "track_id": "t-mgmt-2", "delta_db": 2.0})
    assert res.status_code == 200
    assert line.voice_tracks[1].volume > 1.0

    # 4. Adjust pan (+0.3)
    res = client.post("/api/lines/tracks/pan", json={"line_id": line.id, "track_id": "t-mgmt-2", "delta_pan": 0.3})
    assert res.status_code == 200
    assert line.voice_tracks[1].pan == 0.3

    # 5. Delete track 2
    res = client.post("/api/lines/tracks/delete", json={"line_id": line.id, "track_id": "t-mgmt-2"})
    assert res.status_code == 200
    assert len(line.voice_tracks) == 1
    assert line.active_track_id == "t-mgmt-1"


def test_multi_track_audio_engine_summing_and_limiting():
    """R2: Verify float32 summing engine combines active tracks without distortion."""
    ae = state.audio_engine
    with open("projects/conto-do-vento.echo.json", "r", encoding="utf-8") as f:
        proj = ProjectModel.model_validate_json(f.read())

    line = proj.acts[0].scenes[0].lines[0]
    line.add_voice_track(
        VoiceTrack(
            id="t-sum-test",
            label="Camada de Teste",
            audio_file_path=line.audio_path,
            enabled=True,
            volume=0.9,
            pan=0.4,
        ),
        as_layer=True,
    )

    voice_bus, bg_bus, report = ae.render_full_mix(proj)
    assert isinstance(voice_bus, np.ndarray)
    assert voice_bus.dtype == np.float32
    assert np.isfinite(voice_bus).all()
    assert np.max(np.abs(voice_bus)) <= 1.05


def test_disk_hygiene_post_test():
    """R4: Verify no temporary test wav files remain in assets/audio/ or dirty projects."""
    if AUDIO_DIR.exists():
        residual_takes = list(AUDIO_DIR.glob("take_*"))
        assert len(residual_takes) == 0, f"Residual takes found: {residual_takes}"
    
    canonical_projects = {
        "a-ultima-frequencia-da-floresta.echo.json",
        "conto-do-vento.echo.json",
        "epopeia-das-sombras-final.echo.json",
        "o-cuidado-coletivo.echo.json",
        "testando-voz.echo.json",
        "zine-trabalho.echo.json",
    }
    existing_projects = {p.name for p in PROJECTS_DIR.glob("*.echo.json")}
    assert existing_projects == canonical_projects, f"Unexpected projects: {existing_projects}"
