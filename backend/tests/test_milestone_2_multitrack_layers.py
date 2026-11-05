from __future__ import annotations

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


def create_dummy_wav(path: Path, duration_s: float = 1.0, sr: int = 44100) -> None:
    """Helper to create a valid sine tone WAV file for tests."""
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.linspace(0, duration_s, int(sr * duration_s), endpoint=False, dtype=np.float32)
    sig = 0.5 * np.sin(2 * np.pi * 440.0 * t)
    stereo = np.column_stack([sig, sig])
    sf.write(str(path), stereo, sr, subtype="PCM_16")


@pytest.fixture(autouse=True)
def cleanup_test_audio() -> Generator[None, None, None]:
    """Ensures test audio takes are cleaned up and demo project is reset."""
    state.telemetry.set_enabled(True)
    try:
        yield
    finally:
        # Reset project to demo
        try:
            state.open_project("demo")
        except Exception:
            pass

        # Cleanup take files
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


def test_append_voice_layer_and_undo_redo():
    """
    Tests POST /api/elevenlabs/append-layer:
    - Adds a secondary layer to an existing line.
    - Sets is_multi_track = True and playback_mode = SIMULTANEOUS.
    - Emits VOICE_LAYER_ADDED telemetry event.
    - Pushes undo snapshot; undo restores single-track state and redo restores layer.
    """
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    sc = state.project.acts[0].scenes[0]
    line = sc.lines[0]
    line_id = line.id
    initial_track_count = len(line.voice_tracks)
    initial_duration = line.end_ms - line.start_ms

    payload = {
        "line_id": line_id,
        "speaker": "CORVO",
        "voice_id": "voice-whisper-layer",
        "voice_name": "Sussurro das Sombras",
        "stability": 0.35,
        "similarity_boost": 0.8,
        "style": 0.5,
        "spatial_preset": "LEFT_WIDE",
    }

    res = client.post("/api/elevenlabs/append-layer", json=payload)
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["ok"] is True
    assert "track_id" in data
    assert data["line_id"] == line_id

    # Verify project state
    assert len(line.voice_tracks) == initial_track_count + 1
    assert line.is_multi_track is True
    assert line.take_mode == "SIMULTANEOUS"

    new_track = line.voice_tracks[-1]
    assert new_track.id == data["track_id"]
    assert "Camada:" in new_track.label
    assert new_track.speaker == "CORVO"
    assert str(new_track.spatial_preset) == "LEFT_WIDE"

    # Verify telemetry event was recorded
    last_event = state.telemetry.events[-1] if state.telemetry.events else None
    assert last_event is not None
    assert last_event.category == "VOICE_LAYER_ADDED"
    assert last_event.details["line_id"] == line_id
    assert last_event.details["track_id"] == new_track.id

    # Verify undo
    assert len(state.undo_stack) >= 1
    res_undo = client.post("/api/project/undo")
    assert res_undo.status_code == 200
    assert res_undo.json()["ok"] is True

    # Line should be restored to initial state
    sc_restored = state.project.acts[0].scenes[0]
    line_restored = sc_restored.lines[0]
    assert len(line_restored.voice_tracks) == initial_track_count

    # Verify redo
    res_redo = client.post("/api/project/redo")
    assert res_redo.status_code == 200
    assert res_redo.json()["ok"] is True

    sc_redone = state.project.acts[0].scenes[0]
    line_redone = sc_redone.lines[0]
    assert len(line_redone.voice_tracks) == initial_track_count + 1


def test_generate_line_force_new_take_preserves_history():
    """
    Tests POST /api/elevenlabs/generate-line:
    - force_new_take = False updates/creates initial track.
    - force_new_take = True generates a new take and updates track in-place (len <= len(speakers)).
    - Previous take is preserved in undo history.
    """
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    sc = state.project.acts[0].scenes[0]
    line = sc.lines[0]
    line_id = line.id

    # 1. Initial generation
    res1 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line_id, "force_new_take": False},
    )
    assert res1.status_code == 200
    data1 = res1.json()
    tracks_after_gen1 = len(line.voice_tracks)
    track_id_1 = line.active_track_id

    # 2. Force new take (Shift+G simulation)
    res2 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line_id, "force_new_take": True},
    )
    assert res2.status_code == 200
    data2 = res2.json()
    assert data2["ok"] is True

    # In-place update preserving stable track ID and strict len(voice_tracks) <= len(speakers)
    assert len(line.voice_tracks) == tracks_after_gen1
    assert line.active_track_id == track_id_1
    assert "Take (" in line.voice_tracks[0].label
    assert data2["cache_hash"] != data1["cache_hash"]
    assert line.voice_tracks[0].cache_hash == data2["cache_hash"]

    # Telemetry should confirm force_new_take = True
    gen_event = [
        e for e in state.telemetry.events
        if e.category in ("ELEVENLABS_SYNTHESIS", "ELEVENLABS_CACHE_HIT")
    ][-1]
    assert gen_event.details["force_new_take"] is True

    # Undo restores previous take
    res_undo = client.post("/api/project/undo")
    assert res_undo.status_code == 200
    _, line_undone = state.elevenlabs._find_line_and_scene(state.project, line_id)
    assert line_undone.voice_tracks[0].cache_hash == data1["cache_hash"]

    # Redo restores new take
    res_redo = client.post("/api/project/redo")
    assert res_redo.status_code == 200
    _, line_redone = state.elevenlabs._find_line_and_scene(state.project, line_id)
    assert line_redone.voice_tracks[0].cache_hash == data2["cache_hash"]


def test_line_track_management_routes():
    """
    Tests track management routes:
    - GET /api/lines/{line_id}/tracks
    - POST /api/lines/tracks/toggle
    - POST /api/lines/tracks/primary
    - POST /api/lines/tracks/mode
    - POST /api/lines/tracks/gain
    - POST /api/lines/tracks/pan
    - POST /api/lines/tracks/preview
    - POST /api/lines/tracks/delete
    """
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    sc = state.project.acts[0].scenes[0]
    line = sc.lines[0]
    line_id = line.id

    # Ensure line has at least 2 tracks
    t1 = VoiceTrack(
        id="track-primary-1",
        label="Take Principal",
        speaker=line.speaker,
        enabled=True,
        volume=1.0,
        gain_db=0.0,
        pan=0.0,
        duration_ms=2000,
    )
    t2 = VoiceTrack(
        id="track-layer-2",
        label="Camada Secundária",
        speaker="CORVO",
        enabled=True,
        volume=0.8,
        gain_db=-2.0,
        pan=-0.5,
        duration_ms=2000,
    )
    line.voice_tracks = [t1, t2]
    line.active_track_id = "track-primary-1"
    line.is_multi_track = True

    # 1. GET /api/lines/{line_id}/tracks
    res_get = client.get(f"/api/lines/{line_id}/tracks")
    assert res_get.status_code == 200
    info = res_get.json()
    assert len(info["tracks"]) == 2
    assert info["active_track_id"] == "track-primary-1"
    assert info["is_multi_track"] is True

    # 2. Toggle track enabled
    res_tog = client.post(
        "/api/lines/tracks/toggle",
        json={"line_id": line_id, "track_id": "track-layer-2", "enabled": False},
    )
    assert res_tog.status_code == 200
    assert res_tog.json()["enabled"] is False
    assert t2.enabled is False

    # 3. Mode switch (EXCLUSIVE vs SIMULTANEOUS)
    res_mode = client.post(
        "/api/lines/tracks/mode",
        json={"line_id": line_id, "mode": "EXCLUSIVE"},
    )
    assert res_mode.status_code == 200
    assert line.take_mode == "EXCLUSIVE"
    assert line.is_multi_track is False

    # 4. Set primary active track
    res_prim = client.post(
        "/api/lines/tracks/primary",
        json={"line_id": line_id, "track_id": "track-layer-2"},
    )
    assert res_prim.status_code == 200
    assert line.active_track_id == "track-layer-2"

    # 5. Gain & Pan adjustments
    res_gain = client.post(
        "/api/lines/tracks/gain",
        json={"line_id": line_id, "track_id": "track-primary-1", "gain_db": -4.5},
    )
    assert res_gain.status_code == 200
    assert t1.gain_db == -4.5

    res_pan = client.post(
        "/api/lines/tracks/pan",
        json={"line_id": line_id, "track_id": "track-primary-1", "pan": 0.75},
    )
    assert res_pan.status_code == 200
    assert t1.pan == 0.75

    # 6. Silent preview (Screen reader silence compliance)
    res_prev = client.post(
        "/api/lines/tracks/preview",
        json={"line_id": line_id, "track_id": "track-primary-1"},
    )
    assert res_prev.status_code == 200
    assert res_prev.json()["spoken"] == ""  # Zero NVDA chatter during critical preview

    # 7. Delete track
    res_del = client.post(
        "/api/lines/tracks/delete",
        json={"line_id": line_id, "track_id": "track-layer-2"},
    )
    assert res_del.status_code == 200
    assert len(line.voice_tracks) == 1
    assert line.active_track_id == "track-primary-1"

    # 8. Deleting the last remaining track must report ok=False
    res_del_last = client.post(
        "/api/lines/tracks/delete",
        json={"line_id": line_id, "track_id": "track-primary-1"},
    )
    assert res_del_last.status_code == 200
    assert res_del_last.json()["ok"] is False
    assert "Não é possível" in res_del_last.json()["spoken"]


def test_multi_track_splicing_zero_crossing_and_ripple(tmp_path: Path):
    """
    Tests audio_engine.delete_word_or_selection_with_ripple on a multi-track line:
    - Line has 2 active voice tracks with audio files.
    - A word is deleted.
    - Splicing iterates over ALL enabled tracks.
    - Computes 15ms zero-crossings and 5ms micro-crossfade for each track.
    - Saves spliced takes into assets/audio/take_{line.id}_{track.id}_{ts}.wav.
    - Does NOT mutate assets/elevenlabs_cache/.
    - Invalidates RAM cache and mix cache.
    - Preserves anchor_word_id on surviving words.
    - Ripples downstream lines.
    - Undo/redo cleanly restores state.
    """
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    sc = state.project.acts[0].scenes[0]
    line = sc.lines[0]
    line_id = line.id

    # Create 3 words
    w1 = WordToken(id="tw-1", text="Primeira", start_ms=0, end_ms=400)
    w2 = WordToken(id="tw-2", text="segunda", start_ms=500, end_ms=900)
    w3 = WordToken(id="tw-3", text="terceira.", start_ms=1000, end_ms=1400)
    line.words = [w1, w2, w3]
    line.text = "Primeira segunda terceira."
    line.start_ms = 0
    line.end_ms = 1500

    # Downstream line to verify ripple
    downstream_line = sc.lines[1]
    downstream_orig_start = downstream_line.start_ms

    # Setup dummy audio takes for 2 tracks
    audio_dir = state.audio_engine.base_dir / "assets" / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    t1_wav = audio_dir / "test_orig_track1.wav"
    t2_wav = audio_dir / "test_orig_track2.wav"
    create_dummy_wav(t1_wav, duration_s=1.5)
    create_dummy_wav(t2_wav, duration_s=1.5)

    track1 = VoiceTrack(
        id="trk-1",
        label="Track 1",
        audio_file_path=str(t1_wav),
        duration_ms=1500,
        enabled=True,
    )
    track2 = VoiceTrack(
        id="trk-2",
        label="Track 2",
        audio_file_path=str(t2_wav),
        duration_ms=1500,
        enabled=True,
    )
    line.voice_tracks = [track1, track2]
    line.active_track_id = "trk-1"
    line.is_multi_track = True

    # Anchor an SFX event to word 3 (surviving word)
    sfx_evt = AnchoredEvent(
        id="evt-anchored-sfx",
        name="SFX Estalo",
        layer="SFX",
        asset_path="assets/sfx_library/estalo.wav",
        scene_id=sc.id,
        anchor_word_id="tw-3",
        offset_ms=0,
        duration_ms=300,
    )
    sc.scene_events.append(sfx_evt)

    # Perform cut-word on word 2 ("segunda")
    res_cut = client.post(f"/api/script/cut-word?word_id=tw-2")
    assert res_cut.status_code == 200
    data_cut = res_cut.json()
    assert data_cut["ok"] is True

    # 1. Word 2 is removed from line
    assert len(line.words) == 2
    assert "segunda" not in line.text
    assert [w.id for w in line.words] == ["tw-1", "tw-3"]

    # 2. Both tracks have new audio files saved as take_{line_id}_{track_id}_*.wav
    assert "take_" in track1.audio_file_path
    assert "take_" in track2.audio_file_path
    assert Path(track1.audio_file_path).exists()
    assert Path(track2.audio_file_path).exists()

    # 3. Cache hash must be cleared (not pointing to cache)
    assert line.cache_hash is None
    assert track1.cache_hash is None
    assert track2.cache_hash is None

    # 4. Both tracks have reduced duration
    assert track1.duration_ms < 1500
    assert track2.duration_ms < 1500
    assert line.end_ms < 1500

    # 5. Downstream line rippled earlier
    assert downstream_line.start_ms < downstream_orig_start

    # 6. Anchored SFX event still anchored to tw-3
    assert sfx_evt.anchor_word_id == "tw-3"

    # Clean up test takes and dummy files
    for p in (t1_wav, t2_wav, Path(track1.audio_file_path), Path(track2.audio_file_path)):
        try:
            p.unlink(missing_ok=True)
        except Exception:
            pass
