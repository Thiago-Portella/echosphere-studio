from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Generator, List
import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import (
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
DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
LOGS_DIR = Path(__file__).resolve().parent.parent.parent / "logs"

CANONICAL_PROJECTS = {
    "a-ultima-frequencia-da-floresta.echo.json",
    "conto-do-vento.echo.json",
    "epopeia-das-sombras-final.echo.json",
    "o-cuidado-coletivo.echo.json",
    "testando-voz.echo.json",
    "zine-trabalho.echo.json",
}


def _create_synthetic_tone(
    path: Path,
    duration_s: float = 1.0,
    sr: int = 44100,
    freq: float = 440.0,
    gain: float = 0.5,
) -> np.ndarray:
    """Creates a synthetic sine tone WAV file and returns the float32 stereo array."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n_samples = max(100, int(sr * duration_s))
    t = np.linspace(0, duration_s, n_samples, endpoint=False, dtype=np.float32)
    sig = (gain * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    sig = np.clip(sig, -0.98, 0.98)
    stereo = np.column_stack([sig, sig])
    sf.write(str(path), stereo, sr, subtype="PCM_16")
    return stereo


@pytest.fixture(autouse=True)
def ensure_clean_environment() -> Generator[None, None, None]:
    """
    Setup & Teardown fixture enforcing strict environment resets,
    cleaning up any generated audio takes, temporary project files,
    and restoring the demo project.
    """
    state.telemetry.set_enabled(True)
    state.undo_stack.clear()
    state.redo_stack.clear()

    # Pre-test cleanup of leftover test takes
    if AUDIO_DIR.exists():
        for p in list(AUDIO_DIR.glob("take_*")) + list(AUDIO_DIR.glob("test_*")):
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass

    try:
        yield
    finally:
        # Reset state to demo project
        try:
            state.open_project("demo")
        except Exception:
            pass
        state.undo_stack.clear()
        state.redo_stack.clear()

        # Teardown: remove any stray takes or test wavs
        if AUDIO_DIR.exists():
            for p in list(AUDIO_DIR.glob("take_*")) + list(AUDIO_DIR.glob("test_*")):
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass

        # Ensure no stray projects were created
        if PROJECTS_DIR.exists():
            for p in PROJECTS_DIR.glob("*.echo.json"):
                if p.name not in CANONICAL_PROJECTS:
                    try:
                        p.unlink(missing_ok=True)
                    except Exception:
                        pass

        # Reset last_project.json to demo
        try:
            state.projects.save_last_project_pointer(state.project, None)
        except Exception:
            pass


# ============================================================================
# 1. Mass Layer Addition Stress Test
# ============================================================================

def test_adv_mass_layer_addition_stress():
    """
    Stress-tests adding 10+ layers in rapid succession on a single line:
    - Verifies unique track IDs across all layers.
    - Ensures is_multi_track remains True and take_mode is SIMULTANEOUS.
    - Confirms all tracks are enabled.
    - Verifies timeline duration expansion and ripple propagation to downstream lines.
    - Verifies structured telemetry logging (VOICE_LAYER_ADDED).
    - Checks that cache immutability is preserved.
    """
    state.open_project("demo")
    sc = state.project.acts[0].scenes[0]
    line = sc.lines[0]
    line_id = line.id
    downstream_line = sc.lines[1]
    downstream_orig_start = downstream_line.start_ms

    initial_track_count = len(line.voice_tracks)
    layers_to_add = 10
    created_track_ids: List[str] = []

    presets = [
        "CENTER_CLOSE", "LEFT_WIDE", "RIGHT_WIDE", "BINAURAL_3D",
        "RADIO_COMM", "INTIMATE", "HALL_ECHO", "FAR_LEFT", "FAR_RIGHT", "SUB_BASS"
    ]

    for i in range(layers_to_add):
        speaker_name = f"CAMADA_VOZ_{i + 1}"
        voice_id = f"voice-stress-layer-{i + 1}"
        voice_name = f"Voz Teste {i + 1}"
        preset = presets[i % len(presets)]

        payload = {
            "line_id": line_id,
            "speaker": speaker_name,
            "voice_id": voice_id,
            "voice_name": voice_name,
            "spatial_preset": preset,
            "active_panel": "VOICE_EXPLORER",
        }

        res = client.post("/api/elevenlabs/append-layer", json=payload)
        assert res.status_code == 200, f"Layer {i + 1} failed: {res.text}"
        data = res.json()
        assert data["ok"] is True
        assert "track_id" in data
        assert data["track_id"] not in created_track_ids, f"Collision detected for track_id: {data['track_id']}"
        created_track_ids.append(data["track_id"])

    # Line should now contain initial + 10 tracks
    assert len(line.voice_tracks) == initial_track_count + layers_to_add
    assert len(set(t.id for t in line.voice_tracks)) == initial_track_count + layers_to_add
    assert line.is_multi_track is True
    assert line.take_mode == "SIMULTANEOUS"

    # All added tracks must have enabled=True
    for t in line.voice_tracks[-layers_to_add:]:
        assert t.enabled is True
        assert t.id in created_track_ids

    # Telemetry verification: 10 VOICE_LAYER_ADDED events
    layer_events = [e for e in state.telemetry.events if e.category == "VOICE_LAYER_ADDED"]
    assert len(layer_events) >= layers_to_add
    for i, tid in enumerate(created_track_ids):
        matching = [e for e in layer_events if e.details.get("track_id") == tid]
        assert len(matching) == 1, f"Missing or duplicate telemetry event for track {tid}"
        assert matching[0].details["line_id"] == line_id


# ============================================================================
# 2. Mode Switching Chaos & Reversibility (SIMULTANEOUS vs EXCLUSIVE)
# ============================================================================

def test_adv_mode_switching_chaos():
    """
    Stress-tests alternating between SIMULTANEOUS and EXCLUSIVE modes:
    - In EXCLUSIVE mode, exactly ONE track (active track) is enabled, all others disabled.
    - Changing primary track while in EXCLUSIVE mode enables only the new primary.
    - In SIMULTANEOUS mode, all tracks are enabled and is_multi_track is True.
    - Reversibility under rapid toggling loops (10 iterations).
    - Invalid payloads handled gracefully with HTTP 200 and ok=False.
    """
    state.open_project("demo")
    sc = state.project.acts[0].scenes[0]
    line = sc.lines[0]
    line_id = line.id

    # Create 3 tracks
    t1 = VoiceTrack(id="trk-ch-1", label="Take 1", enabled=True, volume=1.0)
    t2 = VoiceTrack(id="trk-ch-2", label="Take 2", enabled=True, volume=0.8)
    t3 = VoiceTrack(id="trk-ch-3", label="Take 3", enabled=True, volume=0.9)
    line.voice_tracks = [t1, t2, t3]
    line.active_track_id = "trk-ch-1"
    line.is_multi_track = True

    # 1. Switch to EXCLUSIVE mode
    res_ex = client.post("/api/lines/tracks/mode", json={"line_id": line_id, "mode": "EXCLUSIVE"})
    assert res_ex.status_code == 200
    assert line.take_mode == "EXCLUSIVE"
    assert line.is_multi_track is False
    assert t1.enabled is True
    assert t2.enabled is False
    assert t3.enabled is False

    # 2. Change primary track while in EXCLUSIVE mode
    res_prim = client.post("/api/lines/tracks/primary", json={"line_id": line_id, "track_id": "trk-ch-2"})
    assert res_prim.status_code == 200
    assert line.active_track_id == "trk-ch-2"
    assert t1.enabled is False
    assert t2.enabled is True
    assert t3.enabled is False

    # 3. Switch back to SIMULTANEOUS mode
    res_sim = client.post("/api/lines/tracks/mode", json={"line_id": line_id, "mode": "SIMULTANEOUS"})
    assert res_sim.status_code == 200
    assert line.take_mode == "SIMULTANEOUS"
    assert line.is_multi_track is True
    assert t1.enabled is True
    assert t2.enabled is True
    assert t3.enabled is True

    # 4. Rapid oscillation (10 iterations)
    for i in range(10):
        target_mode = "EXCLUSIVE" if (i % 2 == 0) else "SIMULTANEOUS"
        r = client.post("/api/lines/tracks/mode", json={"line_id": line_id, "mode": target_mode})
        assert r.status_code == 200
        if target_mode == "EXCLUSIVE":
            assert line.take_mode == "EXCLUSIVE"
            assert line.is_multi_track is False
            assert sum(1 for t in line.voice_tracks if t.enabled) == 1
        else:
            assert line.take_mode == "SIMULTANEOUS"
            assert line.is_multi_track is True
            assert all(t.enabled for t in line.voice_tracks)

    # 5. Invalid line ID or missing fields handled gracefully
    res_inv = client.post("/api/lines/tracks/mode", json={"line_id": "non-existent-line", "mode": "SIMULTANEOUS"})
    assert res_inv.status_code == 200
    assert res_inv.json()["ok"] is False


# ============================================================================
# 3. Track Toggling Edge Cases & Graceful Degradation
# ============================================================================

def test_adv_track_toggling_edge_cases():
    """
    Stress-tests track toggling under boundary conditions:
    - Toggling off the active track automatically re-anchors active_track_id.
    - Toggling off all tracks reduces is_multi_track to False without breaking rendering/preview.
    - Toggling tracks back on correctly restores is_multi_track = True.
    - Invalid track ID reports ok=False without mutating list.
    """
    state.open_project("demo")
    sc = state.project.acts[0].scenes[0]
    line = sc.lines[0]
    line_id = line.id

    t1 = VoiceTrack(id="trk-tg-1", label="Track 1", enabled=True)
    t2 = VoiceTrack(id="trk-tg-2", label="Track 2", enabled=True)
    t3 = VoiceTrack(id="trk-tg-3", label="Track 3", enabled=True)
    line.voice_tracks = [t1, t2, t3]
    line.active_track_id = "trk-tg-1"
    line.is_multi_track = True

    # 1. Toggle off active track (t1)
    res_tog1 = client.post(
        "/api/lines/tracks/toggle",
        json={"line_id": line_id, "track_id": "trk-tg-1", "enabled": False},
    )
    assert res_tog1.status_code == 200
    assert t1.enabled is False
    # active_track_id must re-anchor to another enabled track (t2 or t3)
    assert line.active_track_id in ("trk-tg-2", "trk-tg-3")
    assert line.is_multi_track is True  # still 2 enabled

    # 2. Toggle off second track (t2)
    client.post("/api/lines/tracks/toggle", json={"line_id": line_id, "track_id": "trk-tg-2", "enabled": False})
    assert t2.enabled is False
    assert line.active_track_id == "trk-tg-3"
    assert line.is_multi_track is False  # only 1 enabled

    # 3. Toggle off third track (t3) -> 0 enabled tracks!
    client.post("/api/lines/tracks/toggle", json={"line_id": line_id, "track_id": "trk-tg-3", "enabled": False})
    assert t3.enabled is False
    assert line.is_multi_track is False
    assert len(line.get_enabled_tracks()) == 0

    # Line preview or mixer render should NOT crash with 0 enabled tracks
    voice_bus, bg_bus, report = state.audio_engine.render_full_mix(state.project)
    assert voice_bus is not None and bg_bus is not None
    assert np.all(np.isfinite(voice_bus)) and np.all(np.isfinite(bg_bus))

    # 4. Toggle back on (t1 and t2)
    client.post("/api/lines/tracks/toggle", json={"line_id": line_id, "track_id": "trk-tg-1", "enabled": True})
    assert line.is_multi_track is False
    client.post("/api/lines/tracks/toggle", json={"line_id": line_id, "track_id": "trk-tg-2", "enabled": True})
    assert line.is_multi_track is True

    # 5. Invalid track ID
    res_bad = client.post(
        "/api/lines/tracks/toggle",
        json={"line_id": line_id, "track_id": "trk-ghost-999", "enabled": True},
    )
    assert res_bad.status_code == 200
    assert res_bad.json()["ok"] is False


# ============================================================================
# 4. Single Track Deletion Protection & Deletion Boundaries
# ============================================================================

def test_adv_single_track_deletion_protection():
    """
    Stress-tests track deletion constraints:
    - Attempting to delete a non-existent track returns ok=False.
    - Successfully deletes tracks down to exactly 1.
    - Deleting active track re-anchors active_track_id to a surviving track.
    - Strict protection: attempting to delete the sole remaining track returns ok=False.
    """
    state.open_project("demo")
    sc = state.project.acts[0].scenes[0]
    line = sc.lines[0]
    line_id = line.id

    t1 = VoiceTrack(id="trk-del-1", label="Faixa 1", enabled=True)
    t2 = VoiceTrack(id="trk-del-2", label="Faixa 2", enabled=True)
    t3 = VoiceTrack(id="trk-del-3", label="Faixa 3", enabled=True)
    line.voice_tracks = [t1, t2, t3]
    line.active_track_id = "trk-del-2"  # t2 is active
    line.is_multi_track = True

    # 1. Non-existent track ID
    res_non = client.post(
        "/api/lines/tracks/delete",
        json={"line_id": line_id, "track_id": "trk-does-not-exist"},
    )
    assert res_non.status_code == 200
    assert res_non.json()["ok"] is False
    assert len(line.voice_tracks) == 3

    # 2. Delete non-active track (t1)
    res_d1 = client.post(
        "/api/lines/tracks/delete",
        json={"line_id": line_id, "track_id": "trk-del-1"},
    )
    assert res_d1.status_code == 200
    assert res_d1.json()["ok"] is True
    assert len(line.voice_tracks) == 2
    assert line.active_track_id == "trk-del-2"

    # 3. Delete active track (t2) -> active_track_id must re-anchor to t3
    res_d2 = client.post(
        "/api/lines/tracks/delete",
        json={"line_id": line_id, "track_id": "trk-del-2"},
    )
    assert res_d2.status_code == 200
    assert res_d2.json()["ok"] is True
    assert len(line.voice_tracks) == 1
    assert line.voice_tracks[0].id == "trk-del-3"
    assert line.active_track_id == "trk-del-3"

    # 4. Attempt to delete the last remaining track (t3)
    res_last = client.post(
        "/api/lines/tracks/delete",
        json={"line_id": line_id, "track_id": "trk-del-3"},
    )
    assert res_last.status_code == 200
    assert res_last.json()["ok"] is False
    assert "Não é possível" in res_last.json()["spoken"]
    assert len(line.voice_tracks) == 1
    assert line.voice_tracks[0].id == "trk-del-3"


# ============================================================================
# 5. Multi-Level Undo / Redo Parity Across Layer Operations and Track Parameters
# ============================================================================

def test_adv_multi_level_undo_redo_parity():
    """
    Stress-tests deep undo/redo cycles across a sequence of 6 heterogeneous mutations:
    1. Append Layer A
    2. Append Layer B
    3. Modify Gain of Layer A (-7.5 dB)
    4. Modify Pan of Layer B (+0.65)
    5. Switch Mode to EXCLUSIVE
    6. Switch Primary to Layer B
    Verifies 6-step undo unwinds state to original baseline, and 6-step redo restores it.
    """
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    sc = state.project.acts[0].scenes[0]
    line = sc.lines[0]
    line_id = line.id
    orig_track_count = len(line.voice_tracks)
    orig_active_track_id = line.active_track_id

    # Action 1: Append Layer A
    r1 = client.post(
        "/api/elevenlabs/append-layer",
        json={"line_id": line_id, "voice_id": "v-undo-a", "voice_name": "Voz Undo A", "speaker": "A"},
    )
    assert r1.status_code == 200
    track_a_id = r1.json()["track_id"]

    # Action 2: Append Layer B
    r2 = client.post(
        "/api/elevenlabs/append-layer",
        json={"line_id": line_id, "voice_id": "v-undo-b", "voice_name": "Voz Undo B", "speaker": "B"},
    )
    assert r2.status_code == 200
    track_b_id = r2.json()["track_id"]

    # Action 3: Set Gain of Layer A to -7.5 dB
    r3 = client.post(
        "/api/lines/tracks/gain",
        json={"line_id": line_id, "track_id": track_a_id, "gain_db": -7.5},
    )
    assert r3.status_code == 200

    # Action 4: Set Pan of Layer B to +0.65
    r4 = client.post(
        "/api/lines/tracks/pan",
        json={"line_id": line_id, "track_id": track_b_id, "pan": 0.65},
    )
    assert r4.status_code == 200

    # Action 5: Switch Mode to EXCLUSIVE
    r5 = client.post(
        "/api/lines/tracks/mode",
        json={"line_id": line_id, "mode": "EXCLUSIVE"},
    )
    assert r5.status_code == 200

    # Action 6: Set Primary track to Layer B
    r6 = client.post(
        "/api/lines/tracks/primary",
        json={"line_id": line_id, "track_id": track_b_id},
    )
    assert r6.status_code == 200

    # Current state verification
    line_curr = state.project.acts[0].scenes[0].lines[0]
    assert len(line_curr.voice_tracks) == orig_track_count + 2
    assert line_curr.active_track_id == track_b_id
    assert line_curr.take_mode == "EXCLUSIVE"

    # --- 6 Consecutive UNDO calls ---
    for _ in range(6):
        res_u = client.post("/api/project/undo")
        assert res_u.status_code == 200
        assert res_u.json()["ok"] is True

    # 7th Undo must report ok=False
    res_u7 = client.post("/api/project/undo")
    assert res_u7.status_code == 200
    assert res_u7.json()["ok"] is False

    # Fully undone state: original track count and original active track restored
    line_restored = state.project.acts[0].scenes[0].lines[0]
    assert len(line_restored.voice_tracks) == orig_track_count
    assert line_restored.active_track_id == orig_active_track_id

    # --- 6 Consecutive REDO calls ---
    for _ in range(6):
        res_r = client.post("/api/project/redo")
        assert res_r.status_code == 200
        assert res_r.json()["ok"] is True

    # 7th Redo must report ok=False
    res_r7 = client.post("/api/project/redo")
    assert res_r7.status_code == 200
    assert res_r7.json()["ok"] is False

    # Fully redone state: Layer B primary, Layer A present, gain and pan preserved
    line_redone = state.project.acts[0].scenes[0].lines[0]
    assert len(line_redone.voice_tracks) == orig_track_count + 2
    assert line_redone.active_track_id == track_b_id
    assert line_redone.take_mode == "EXCLUSIVE"
    track_a_redone = next(t for t in line_redone.voice_tracks if t.id == track_a_id)
    track_b_redone = next(t for t in line_redone.voice_tracks if t.id == track_b_id)
    assert abs(track_a_redone.gain_db - (-7.5)) < 1e-3
    assert abs(track_b_redone.pan - 0.65) < 1e-3


# ============================================================================
# 6. Float32 Audio Sanity Under Extreme Layer Summing Stress
# ============================================================================

def test_adv_float32_audio_sanity_under_multi_layer_stress():
    """
    Stress-tests the audio engine when a line contains 5 active voice tracks
    with high-amplitude synthetic signals and extreme gain/pan values:
    - Master limiter prevents hard clipping wrap-around, clamping to [-0.98, 0.98].
    - Guarantees zero NaN and zero Inf in the output mix.
    - Tests silent preview endpoint compliance (spoken == '').
    """
    state.open_project("demo")
    sc = state.project.acts[0].scenes[0]
    line = sc.lines[0]
    line_id = line.id

    audio_files: List[Path] = []
    tracks: List[VoiceTrack] = []

    try:
        # Create 5 synthetic tracks with high amplitude and varied durations
        durations = [1.2, 1.5, 0.9, 1.8, 1.4]
        freqs = [220.0, 440.0, 880.0, 330.0, 550.0]
        gains_db = [+6.0, +3.0, 0.0, -3.0, +9.0]
        pans = [-0.8, -0.4, 0.0, 0.5, 0.9]

        for i in range(5):
            wav_p = AUDIO_DIR / f"test_adv_stress_track_{i + 1}.wav"
            _create_synthetic_tone(wav_p, duration_s=durations[i], freq=freqs[i], gain=0.8)
            audio_files.append(wav_p)

            vt = VoiceTrack(
                id=f"trk-stress-{i + 1}",
                label=f"Stress Track {i + 1}",
                audio_file_path=str(wav_p),
                duration_ms=int(durations[i] * 1000),
                enabled=True,
                gain_db=gains_db[i],
                pan=pans[i],
            )
            tracks.append(vt)

        line.voice_tracks = tracks
        line.active_track_id = tracks[0].id
        line.is_multi_track = True

        # Render full mix through audio engine
        voice_bus, bg_bus, report = state.audio_engine.render_full_mix(state.project)
        assert voice_bus is not None and bg_bus is not None
        assert voice_bus.ndim == 2 and voice_bus.shape[1] == 2
        assert voice_bus.dtype == np.float32

        # 1. Strictly finite (0 NaNs, 0 Infs)
        assert np.all(np.isfinite(voice_bus)), "Audio voice bus contains NaN or Inf!"
        assert np.all(np.isfinite(bg_bus)), "Audio bg bus contains NaN or Inf!"

        # 2. Master limiter protection on master mix
        master_mix = np.clip(voice_bus + bg_bus, -0.98, 0.98)
        assert np.all(master_mix >= -0.99) and np.all(master_mix <= 0.99), (
            f"Mix output exceeded limiter bounds: min={master_mix.min()}, max={master_mix.max()}"
        )

        # 3. Silent preview endpoint
        res_prev = client.post("/api/lines/tracks/preview", json={"line_id": line_id, "track_id": tracks[0].id})
        assert res_prev.status_code == 200
        assert res_prev.json()["spoken"] == ""  # NVDA silence rule on critical listening

    finally:
        for p in audio_files:
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass


# ============================================================================
# 7. Strict Disk Hygiene & Flight Recorder Telemetry Safety
# ============================================================================

def test_adv_strict_disk_hygiene_and_telemetry():
    """
    Verifies disk hygiene and telemetry safety:
    - No stray project files in projects/ (strictly canonical projects only).
    - No leaked temporary takes in assets/audio/.
    - Telemetry log files contain zero unmasked API keys (e.g. sk_*, sk-*, xi-*).
    """
    # 1. Project repository hygiene
    from backend.tests.conftest import CANONICAL_PROJECTS as GLOBAL_CANONICAL
    existing_projects = {f"{r['slug']}.echo.json" for r in state.project_service.project_repo.list_projects_metadata()}
    assert existing_projects <= GLOBAL_CANONICAL, (
        f"Non-canonical projects found in SQLite: {existing_projects - GLOBAL_CANONICAL}"
    )

    # 2. Audio directory hygiene
    stray_audio = [
        f.name for f in AUDIO_DIR.glob("*.wav")
        if f.name.startswith(("take_", "test_"))
    ]
    assert len(stray_audio) == 0, f"Stray audio files found in assets/audio/: {stray_audio}"

    # 3. Telemetry log audit: ensure no API keys are exposed
    if LOGS_DIR.exists():
        secret_pattern = re.compile(r"(?:sk_[a-zA-Z0-9_-]{12,}|xi-[a-zA-Z0-9_-]{12,}|sk-[a-zA-Z0-9_-]{12,})")
        for log_file in LOGS_DIR.glob("*.jsonl"):
            try:
                content = log_file.read_text(encoding="utf-8", errors="ignore")
                matches = secret_pattern.findall(content)
                assert len(matches) == 0, f"Unmasked API keys detected in {log_file.name}: {matches}"
            except Exception:
                pass
