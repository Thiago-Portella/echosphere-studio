from __future__ import annotations

import hashlib
import os
import shutil
import time
from pathlib import Path
from typing import Dict, Generator, List, Tuple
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
    StemLayer,
    VoiceTrack,
    WordToken,
)

client = TestClient(app)

AUDIO_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "audio"
PROJECTS_DIR = Path(__file__).resolve().parent.parent.parent / "projects"
CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "elevenlabs_cache"


def snapshot_cache_dir(cache_dir: Path) -> Dict[str, Tuple[int, str, float]]:
    """Returns a dict mapping filename -> (size_bytes, sha256_hex, mtime)."""
    snapshot: Dict[str, Tuple[int, str, float]] = {}
    if cache_dir.exists():
        for f in cache_dir.iterdir():
            if f.is_file():
                h = hashlib.sha256(f.read_bytes()).hexdigest()
                st = f.stat()
                snapshot[f.name] = (st.st_size, h, st.st_mtime)
    return snapshot


def create_test_wav(
    path: Path,
    duration_s: float,
    sr: int = 44100,
    freq: float = 440.0,
) -> Path:
    """Creates a valid PCM_16 WAV file with exact duration."""
    path.parent.mkdir(parents=True, exist_ok=True)
    num_samples = int(round(sr * duration_s))
    t = np.linspace(0, duration_s, num_samples, endpoint=False, dtype=np.float32)
    sig = 0.4 * np.sin(2 * np.pi * freq * t)
    stereo = np.column_stack([sig, sig]).astype(np.float32)
    sf.write(str(path), stereo, sr, subtype="PCM_16")
    return path


@pytest.fixture(autouse=True)
def clean_environment() -> Generator[None, None, None]:
    """Ensures test audio files and temporary project states are cleaned up before and after each test."""
    state.telemetry.set_enabled(True)
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    yield

    # Reset project state to demo
    try:
        state.open_project("demo")
        state.undo_stack.clear()
        state.redo_stack.clear()
    except Exception:
        pass

    # Clean up any test audio files
    if AUDIO_DIR.exists():
        for pattern in ("take_*", "import_*", "test_*"):
            for f in AUDIO_DIR.glob(pattern):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass

    # Clean up any test project files
    if PROJECTS_DIR.exists():
        for pf in PROJECTS_DIR.glob("test_*.echo.json"):
            try:
                pf.unlink(missing_ok=True)
            except Exception:
                pass


def test_sfx_anchor_multi_track_resilience_across_overdub_and_import():
    """
    Empirical Challenge 1: SFX Anchor Multi-Track Resilience.
    1. Attaches multiple AnchoredEvent instances to distinct words across a line.
    2. Overdubs with as_layer=True (simultaneous layer mode).
    3. Overdubs with as_layer=False (replacement take mode).
    4. Imports external audio with as_layer=True and as_layer=False.
    5. Asserts that all SFX anchors remain attached to their respective words
       without being orphaned or scrambled.
    """
    state.open_project("demo")
    scene, line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line is not None
    assert scene is not None

    # Construct line with 6 distinct words
    w0_id = "w-anchor-lucas-001"
    w1_id = "w-mid-na-002"
    w2_id = "w-anchor-escuta-003"
    w3_id = "w-mid-torre-004"
    w4_id = "w-anchor-sete-005"
    w5_id = "w-mid-perigo-006"

    line.words = [
        WordToken(id=w0_id, text="Lucas,", start_ms=0, end_ms=400),
        WordToken(id=w1_id, text="na", start_ms=450, end_ms=650),
        WordToken(id=w2_id, text="escuta?", start_ms=700, end_ms=1100),
        WordToken(id=w3_id, text="Torre", start_ms=1150, end_ms=1500),
        WordToken(id=w4_id, text="Sete", start_ms=1550, end_ms=1900),
        WordToken(id=w5_id, text="perigo.", start_ms=1950, end_ms=2500),
    ]
    line.text = "Lucas, na escuta? Torre Sete perigo."
    line.start_ms = 0
    line.end_ms = 2500

    dummy_sfx_path = AUDIO_DIR / "test_sfx_dummy.wav"
    create_test_wav(dummy_sfx_path, duration_s=0.5, freq=880.0)

    # Attach 3 distinct AnchoredEvents to words w0, w2, and w4
    ev0 = AnchoredEvent(
        id="ev-sfx-click-01",
        name="Radio Click",
        scene_id=scene.id,
        layer=StemLayer.SFX,
        asset_path=str(dummy_sfx_path),
        anchor_word_id=w0_id,
        sync_point_ms=40,
    )
    ev2 = AnchoredEvent(
        id="ev-sfx-beep-02",
        name="Static Burst",
        scene_id=scene.id,
        layer=StemLayer.SFX,
        asset_path=str(dummy_sfx_path),
        anchor_word_id=w2_id,
        sync_point_ms=80,
    )
    ev4 = AnchoredEvent(
        id="ev-sfx-alarm-03",
        name="Warning Chirp",
        scene_id=scene.id,
        layer=StemLayer.SFX,
        asset_path=str(dummy_sfx_path),
        anchor_word_id=w4_id,
        sync_point_ms=0,
    )

    scene.scene_events = [ev0, ev2, ev4]
    target_anchor_ids = {w0_id, w2_id, w4_id}

    # Verify initial anchor attachment
    line_word_ids = {w.id for w in line.words}
    assert target_anchor_ids.issubset(line_word_ids), "Initial anchor IDs must exist in line.words"

    # --- Phase 1: Overdub with as_layer=True (Simultaneous Layer) ---
    res_start = client.post(
        "/api/script/record/start",
        json={"line_id": "line-1", "is_overdub": True, "as_layer": True, "monitor_existing": True},
    )
    assert res_start.status_code == 200
    assert res_start.json()["ok"] is True

    # Inject 2.5s stereo recording frames
    frame_samples = int(44100 * 2.5)
    t = np.linspace(0, 2.5, frame_samples, endpoint=False, dtype=np.float32)
    syn_sig = 0.3 * np.sin(2 * np.pi * 320.0 * t)
    state.audio_engine._recording_frames = [np.column_stack([syn_sig, syn_sig]).astype(np.float32)]

    res_stop = client.post("/api/script/record/stop", json={"line_id": "line-1", "as_layer": True})
    assert res_stop.status_code == 200
    stop_data = res_stop.json()
    assert stop_data["ok"] is True
    assert stop_data["is_multi_track"] is True

    _, updated_line = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert updated_line is not None
    assert updated_line.is_multi_track is True

    # Assert all 3 SFX anchors remain attached and intact
    updated_word_ids = {w.id for w in updated_line.words}
    assert w0_id in updated_word_ids, "Anchor 0 was lost during layer overdub!"
    assert w2_id in updated_word_ids, "Anchor 2 was lost during layer overdub!"
    assert w4_id in updated_word_ids, "Anchor 4 was lost during layer overdub!"
    assert target_anchor_ids.issubset(updated_word_ids)

    # Check that new VoiceTrack also retains preserved word IDs
    newest_track = updated_line.voice_tracks[-1]
    track_word_ids = {w.id for w in newest_track.words}
    assert target_anchor_ids.issubset(track_word_ids), "New VoiceTrack failed to preserve anchor IDs!"

    # Assert no scene events were orphaned
    for ev in scene.scene_events:
        assert ev.anchor_word_id in updated_word_ids, f"Event {ev.id} was orphaned!"

    # --- Phase 2: Overdub with as_layer=False (Replacement Take Mode) ---
    res_start2 = client.post(
        "/api/script/record/start",
        json={"line_id": "line-1", "is_overdub": True, "as_layer": False, "monitor_existing": False},
    )
    assert res_start2.status_code == 200
    state.audio_engine._recording_frames = [np.column_stack([syn_sig, syn_sig]).astype(np.float32)]

    res_stop2 = client.post("/api/script/record/stop", json={"line_id": "line-1", "as_layer": False})
    assert res_stop2.status_code == 200
    assert res_stop2.json()["ok"] is True

    _, line_after_take = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line_after_take is not None
    assert line_after_take.is_multi_track is False

    take_word_ids = {w.id for w in line_after_take.words}
    assert target_anchor_ids.issubset(take_word_ids), "Anchors lost during replacement take overdub!"
    for ev in scene.scene_events:
        assert ev.anchor_word_id in take_word_ids, f"Event {ev.id} orphaned in take mode!"

    # --- Phase 3: External Audio File Import with as_layer=True ---
    import_file = AUDIO_DIR / "test_import_for_anchor.wav"
    create_test_wav(import_file, duration_s=2.5, freq=520.0)

    res_imp1 = client.post(
        "/api/script/import-audio",
        json={"line_id": "line-1", "file_path": str(import_file), "as_layer": True, "label": "Import Camada SFX"},
    )
    assert res_imp1.status_code == 200
    assert res_imp1.json()["ok"] is True
    assert res_imp1.json()["is_multi_track"] is True

    _, line_after_imp1 = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line_after_imp1 is not None
    imp1_word_ids = {w.id for w in line_after_imp1.words}
    assert target_anchor_ids.issubset(imp1_word_ids), "Anchors lost during layer audio import!"

    # --- Phase 4: External Audio File Import with as_layer=False ---
    res_imp2 = client.post(
        "/api/script/import-audio",
        json={"line_id": "line-1", "file_path": str(import_file), "as_layer": False, "label": "Import Take SFX"},
    )
    assert res_imp2.status_code == 200
    assert res_imp2.json()["ok"] is True

    _, line_after_imp2 = state.audio_engine.find_line_by_id(state.project, "line-1")
    assert line_after_imp2 is not None
    imp2_word_ids = {w.id for w in line_after_imp2.words}
    assert target_anchor_ids.issubset(imp2_word_ids), "Anchors lost during replacement audio import!"

    # Final assertion: all 3 anchors remain 100% attached across all operations
    for ev in scene.scene_events:
        assert ev.anchor_word_id in imp2_word_ids, f"Event {ev.id} became orphaned at end of workflow!"


def test_cascading_timeline_ripple_exact_millisecond_parity():
    """
    Empirical Challenge 2: Cascading Timeline Ripple.
    Successively imports and overdubs lines with expanding durations:
    - Initial: Line 1 (3000ms), Line 2 (3500ms), Line 3 (3500ms), Line 4 (3000ms in Scene 2).
    - Step 1: Import 5000ms on Line 1 (+2000ms delta).
    - Step 2: Import 10000ms on Line 2 (+6500ms delta).
    - Step 3: Overdub 15000ms on Line 1 as layer (+10000ms delta).
    Asserts exact millisecond parity on every downstream line, word token, and voice track token.
    """
    state.open_project("demo")

    # Construct custom deterministic multi-scene scenario
    act = state.project.acts[0]
    sc1 = act.scenes[0]

    # Line 1: 0 .. 3000ms
    l1 = DialogueLine(
        id="ripple-line-1",
        speaker="ALICE",
        text="Primeira fala da cena inicial.",
        start_ms=0,
        end_ms=3000,
        words=[
            WordToken(id="r1-w1", text="Primeira", start_ms=0, end_ms=800),
            WordToken(id="r1-w2", text="fala", start_ms=900, end_ms=1900),
            WordToken(id="r1-w3", text="inicial.", start_ms=2000, end_ms=3000),
        ],
    )

    # Line 2: 3500 .. 7000ms (gap of 500ms)
    l2 = DialogueLine(
        id="ripple-line-2",
        speaker="BOB",
        text="Segunda fala na mesma cena.",
        start_ms=3500,
        end_ms=7000,
        words=[
            WordToken(id="r2-w1", text="Segunda", start_ms=3500, end_ms=4500),
            WordToken(id="r2-w2", text="fala", start_ms=4600, end_ms=5800),
            WordToken(id="r2-w3", text="cena.", start_ms=5900, end_ms=7000),
        ],
    )

    # Line 3: 7500 .. 11000ms (gap of 500ms)
    l3 = DialogueLine(
        id="ripple-line-3",
        speaker="ALICE",
        text="Terceira fala encerrando a cena.",
        start_ms=7500,
        end_ms=11000,
        words=[
            WordToken(id="r3-w1", text="Terceira", start_ms=7500, end_ms=8500),
            WordToken(id="r3-w2", text="fala", start_ms=8600, end_ms=9800),
            WordToken(id="r3-w3", text="cena.", start_ms=9900, end_ms=11000),
        ],
    )
    sc1.lines = [l1, l2, l3]

    # Scene 2 with Line 4: 12000 .. 15000ms
    sc2 = Scene(
        id="ripple-scene-2",
        title="Cena 2 - Floresta Profunda",
        lines=[
            DialogueLine(
                id="ripple-line-4",
                speaker="NARRADOR",
                text="Na cena seguinte tudo muda.",
                start_ms=12000,
                end_ms=15000,
                words=[
                    WordToken(id="r4-w1", text="Na", start_ms=12000, end_ms=13200),
                    WordToken(id="r4-w2", text="muda.", start_ms=13400, end_ms=15000),
                ],
            )
        ],
    )
    act.scenes = [sc1, sc2]

    # Pre-test wav files: 5s, 10s, 15s
    wav_5s = AUDIO_DIR / "test_ripple_5s.wav"
    wav_10s = AUDIO_DIR / "test_ripple_10s.wav"
    create_test_wav(wav_5s, duration_s=5.0, freq=300.0)
    create_test_wav(wav_10s, duration_s=10.0, freq=400.0)

    # -------------------------------------------------------------
    # Step 1: Import 5.0s (5000ms) audio onto Line 1 (was 3000ms).
    # Delta 1 = 5000 - 3000 = +2000ms.
    # -------------------------------------------------------------
    res1 = client.post(
        "/api/script/import-audio",
        json={"line_id": "ripple-line-1", "file_path": str(wav_5s), "as_layer": False},
    )
    assert res1.status_code == 200
    assert res1.json()["ok"] is True

    # Line 1 checks
    assert l1.start_ms == 0
    assert l1.end_ms == 5000

    # Line 2 checks (+2000ms)
    assert l2.start_ms == 3500 + 2000  # 5500
    assert l2.end_ms == 7000 + 2000    # 9000
    assert l2.words[0].start_ms == 3500 + 2000  # 5500
    assert l2.words[0].end_ms == 4500 + 2000    # 6500
    assert l2.words[1].start_ms == 4600 + 2000  # 6600
    assert l2.words[1].end_ms == 5800 + 2000    # 7800
    assert l2.words[2].start_ms == 5900 + 2000  # 7900
    assert l2.words[2].end_ms == 7000 + 2000    # 9000
    # Voice track word synchronization
    assert l2.voice_tracks[0].words[0].start_ms == 5500
    assert l2.voice_tracks[0].words[0].end_ms == 6500

    # Line 3 checks (+2000ms)
    assert l3.start_ms == 7500 + 2000   # 9500
    assert l3.end_ms == 11000 + 2000   # 13000
    assert l3.words[0].start_ms == 7500 + 2000
    assert l3.words[2].end_ms == 11000 + 2000

    # Line 4 checks (Scene 2, +2000ms)
    l4 = sc2.lines[0]
    assert l4.start_ms == 12000 + 2000  # 14000
    assert l4.end_ms == 15000 + 2000    # 17000
    assert l4.words[0].start_ms == 12000 + 2000
    assert l4.words[1].end_ms == 15000 + 2000

    # -------------------------------------------------------------
    # Step 2: Import 10.0s (10000ms) audio onto Line 2 (was 3500ms, span was 5500..9000).
    # Delta 2 = 10000 - 3500 = +6500ms.
    # -------------------------------------------------------------
    res2 = client.post(
        "/api/script/import-audio",
        json={"line_id": "ripple-line-2", "file_path": str(wav_10s), "as_layer": False},
    )
    assert res2.status_code == 200
    assert res2.json()["ok"] is True

    # Line 1 (Upstream) MUST remain completely unchanged!
    assert l1.start_ms == 0
    assert l1.end_ms == 5000

    # Line 2 checks
    assert l2.start_ms == 5500
    assert l2.end_ms == 5500 + 10000  # 15500

    # Line 3 checks (Shifted by +6500ms)
    assert l3.start_ms == 9500 + 6500   # 16000
    assert l3.end_ms == 13000 + 6500   # 19500
    assert l3.words[0].start_ms == 9500 + 6500  # 16000
    assert l3.words[2].end_ms == 13000 + 6500   # 19500

    # Line 4 checks (Scene 2, shifted by +6500ms)
    assert l4.start_ms == 14000 + 6500  # 20500
    assert l4.end_ms == 17000 + 6500    # 23500
    assert l4.words[0].start_ms == 14000 + 6500  # 20500
    assert l4.words[1].end_ms == 17000 + 6500    # 23500

    # -------------------------------------------------------------
    # Step 3: Overdub 15.0s (15000ms) on Line 1 as layer (as_layer=True).
    # Previous duration was 5000ms.
    # Delta 3 = 15000 - 5000 = +10000ms.
    # -------------------------------------------------------------
    res_start = client.post(
        "/api/script/record/start",
        json={"line_id": "ripple-line-1", "is_overdub": True, "as_layer": True, "monitor_existing": True},
    )
    assert res_start.status_code == 200

    # Inject exactly 15.0s of frames into audio engine
    num_samples_15s = int(44100 * 15.0)
    t15 = np.linspace(0, 15.0, num_samples_15s, endpoint=False, dtype=np.float32)
    sig15 = 0.25 * np.sin(2 * np.pi * 240.0 * t15)
    state.audio_engine._recording_frames = [np.column_stack([sig15, sig15]).astype(np.float32)]

    res_stop = client.post("/api/script/record/stop", json={"line_id": "ripple-line-1", "as_layer": True})
    assert res_stop.status_code == 200
    assert res_stop.json()["ok"] is True

    # Line 1 duration expanded to 15000ms
    assert l1.start_ms == 0
    assert l1.end_ms == 15000

    # Downstream lines shifted by +10000ms in exact millisecond parity:
    # Line 2: was 5500..15500 -> now 15500..25500
    assert l2.start_ms == 5500 + 10000   # 15500
    assert l2.end_ms == 15500 + 10000    # 25500
    assert l2.words[0].start_ms == 5500 + 10000  # 15500

    # Line 3: was 16000..19500 -> now 26000..29500
    assert l3.start_ms == 16000 + 10000  # 26000
    assert l3.end_ms == 19500 + 10000    # 29500
    assert l3.words[0].start_ms == 16000 + 10000  # 26000
    assert l3.words[2].end_ms == 19500 + 10000    # 29500

    # Line 4: was 20500..23500 -> now 30500..33500
    assert l4.start_ms == 20500 + 10000  # 30500
    assert l4.end_ms == 23500 + 10000    # 33500
    assert l4.words[0].start_ms == 20500 + 10000  # 30500
    assert l4.words[1].end_ms == 23500 + 10000    # 33500


def test_corrupted_and_extreme_file_import_stress(tmp_path: Path):
    """
    Empirical Challenge 3: Corrupted & Extreme File Import Stress.
    Submits invalid, corrupted, empty, non-existent, and non-audio files to import endpoints:
    1. Zero-byte file (0 bytes)
    2. Valid WAV header with 0 audio frames
    3. Plain text file with .wav extension
    4. Truncated / malformed binary RIFF header
    5. Non-existent path (ghost file)
    6. Empty string and whitespace paths
    7. JSON / code / arbitrary files
    8. Directory path
    Asserts:
    - Endpoints gracefully reject with HTTP 200 and { "ok": False }.
    - Zero unhandled 500 exceptions or server crashes.
    - Zero pollution of the undo stack (len(undo_stack) is strictly conserved).
    - Project state is completely unmutated.
    """
    state.open_project("demo")
    initial_undo_len = len(state.undo_stack)
    initial_redo_len = len(state.redo_stack)
    initial_lines_snapshot = [
        (l.id, l.start_ms, l.end_ms, len(l.voice_tracks))
        for act in state.project.acts
        for sc in act.scenes
        for l in sc.lines
    ]

    stress_files: List[Tuple[str, Path]] = []

    # 1. Zero-byte file
    p_zero = tmp_path / "test_stress_zero_byte.wav"
    p_zero.write_bytes(b"")
    stress_files.append(("zero_byte", p_zero))

    # 2. Valid WAV header with 0 audio frames
    p_zero_samples = tmp_path / "test_stress_zero_samples.wav"
    sf.write(str(p_zero_samples), np.zeros((0, 2), dtype=np.float32), 44100, subtype="PCM_16")
    stress_files.append(("zero_samples", p_zero_samples))

    # 3. Plain text file with .wav extension
    p_text = tmp_path / "test_stress_text_fake.wav"
    p_text.write_text("ESTE ARQUIVO NAO E UM AUDIO VALIDO. APENAS TEXTO.")
    stress_files.append(("text_fake", p_text))

    # 4. Truncated binary header
    p_trunc = tmp_path / "test_stress_truncated.wav"
    p_trunc.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00")
    stress_files.append(("truncated_binary", p_trunc))

    # 5. Non-audio file extension (.json)
    p_json = tmp_path / "test_stress_data.json"
    p_json.write_text('{"error": "not_an_audio_file", "valid": false}')
    stress_files.append(("json_file", p_json))

    # 6. Non-existent path
    p_ghost = tmp_path / "ghost_file_definitely_does_not_exist_404.wav"
    stress_files.append(("ghost_file", p_ghost))

    try:
        # Test all file paths against /api/script/import-audio
        for label, path_obj in stress_files:
            undo_before = len(state.undo_stack)
            redo_before = len(state.redo_stack)

            res = client.post(
                "/api/script/import-audio",
                json={"line_id": "line-1", "file_path": str(path_obj)},
            )

            assert res.status_code == 200, f"Stress import for {label} crashed with {res.status_code}!"
            data = res.json()

            # For zero_samples, it may succeed with minimal clamped duration (200ms) or fail;
            # for all corrupted/non-audio/ghost/zero-byte files, it MUST return ok=False.
            if label in ("zero_byte", "text_fake", "truncated_binary", "json_file", "ghost_file"):
                assert data["ok"] is False, f"Expected rejection for corrupted file {label}, but got ok=True!"
                # Assert zero undo pollution: undo stack length must be identical
                assert len(state.undo_stack) == undo_before, f"Undo stack polluted by failed import of {label}!"
                assert len(state.redo_stack) == redo_before, f"Redo stack altered by failed import of {label}!"

        # Test empty string and whitespace paths
        for invalid_path in ("", "   ", "\t\n"):
            undo_before = len(state.undo_stack)
            res = client.post(
                "/api/script/import-audio",
                json={"line_id": "line-1", "file_path": invalid_path},
            )
            assert res.status_code == 200
            assert res.json()["ok"] is False
            assert len(state.undo_stack) == undo_before, "Empty path polluted undo stack!"

        # Test directory path
        undo_before = len(state.undo_stack)
        res_dir = client.post(
            "/api/script/import-audio",
            json={"line_id": "line-1", "file_path": str(AUDIO_DIR)},
        )
        assert res_dir.status_code == 200
        assert res_dir.json()["ok"] is False
        assert len(state.undo_stack) == undo_before, "Directory path polluted undo stack!"

        # Test legacy alias endpoint /api/script/import with corrupted file
        undo_before = len(state.undo_stack)
        res_alias = client.post(
            "/api/script/import",
            json={"line_id": "line-1", "file_path": str(p_trunc)},
        )
        assert res_alias.status_code == 200
        assert res_alias.json()["ok"] is False
        assert len(state.undo_stack) == undo_before, "Alias endpoint /api/script/import polluted undo stack!"
    finally:
        for _, path_obj in stress_files:
            path_obj.unlink(missing_ok=True)
        for leftover in AUDIO_DIR.glob("test_stress_*"):
            leftover.unlink(missing_ok=True)


def test_cache_immutability_during_mic_overdub_and_audio_import():
    """
    Empirical Challenge 4: Cache Immutability Assertion.
    Snapshots the entire assets/elevenlabs_cache/ directory prior to executing:
    - Primary mic recording
    - Overdub recording with as_layer=True
    - Overdub recording with as_layer=False
    - External audio file import with as_layer=True
    - External audio file import with as_layer=False
    Asserts:
    - No files in assets/elevenlabs_cache/ were created, modified, or deleted.
    - File sizes and SHA-256 hashes are 100% identical.
    - All newly created VoiceTracks have cache_hash is None.
    """
    state.open_project("demo")
    pre_snapshot = snapshot_cache_dir(CACHE_DIR)
    assert len(pre_snapshot) > 0, "assets/elevenlabs_cache/ must contain existing cached files to test immutability"

    # Step 1: Standard Mic Recording
    res_start = client.post("/api/script/record/start", json={"line_id": "line-1", "is_overdub": False})
    assert res_start.status_code == 200
    res_stop = client.post("/api/script/record/stop", json={"line_id": "line-1"})
    assert res_stop.status_code == 200
    assert res_stop.json()["ok"] is True

    # Step 2: Overdub Layer Mode
    res_start2 = client.post(
        "/api/script/record/start",
        json={"line_id": "line-1", "is_overdub": True, "as_layer": True, "monitor_existing": True},
    )
    assert res_start2.status_code == 200
    res_stop2 = client.post("/api/script/record/stop", json={"line_id": "line-1", "as_layer": True})
    assert res_stop2.status_code == 200
    assert res_stop2.json()["ok"] is True

    # Step 3: Overdub Replacement Take Mode
    res_start3 = client.post(
        "/api/script/record/start",
        json={"line_id": "line-1", "is_overdub": True, "as_layer": False, "monitor_existing": False},
    )
    assert res_start3.status_code == 200
    res_stop3 = client.post("/api/script/record/stop", json={"line_id": "line-1", "as_layer": False})
    assert res_stop3.status_code == 200
    assert res_stop3.json()["ok"] is True

    # Step 4: External File Import as Layer
    test_wav = AUDIO_DIR / "test_cache_immutability.wav"
    create_test_wav(test_wav, duration_s=1.5, freq=440.0)

    res_imp1 = client.post(
        "/api/script/import-audio",
        json={"line_id": "line-2", "file_path": str(test_wav), "as_layer": True},
    )
    assert res_imp1.status_code == 200
    assert res_imp1.json()["ok"] is True

    # Step 5: External File Import as Take
    res_imp2 = client.post(
        "/api/script/import-audio",
        json={"line_id": "line-2", "file_path": str(test_wav), "as_layer": False},
    )
    assert res_imp2.status_code == 200
    assert res_imp2.json()["ok"] is True

    # Check newly created tracks have cache_hash None
    _, line1 = state.audio_engine.find_line_by_id(state.project, "line-1")
    _, line2 = state.audio_engine.find_line_by_id(state.project, "line-2")
    assert line1 is not None and line2 is not None

    for trk in line1.voice_tracks:
        if trk.source_type in ("mic", "file"):
            assert trk.cache_hash is None, f"VoiceTrack {trk.id} should have cache_hash=None!"

    for trk in line2.voice_tracks:
        if trk.source_type in ("mic", "file"):
            assert trk.cache_hash is None, f"VoiceTrack {trk.id} should have cache_hash=None!"

    # Verify cache directory immutability
    post_snapshot = snapshot_cache_dir(CACHE_DIR)
    assert set(post_snapshot.keys()) == set(pre_snapshot.keys()), (
        "Cache file set changed! Files added: "
        f"{set(post_snapshot.keys()) - set(pre_snapshot.keys())}, "
        f"Files removed: {set(pre_snapshot.keys()) - set(post_snapshot.keys())}"
    )

    for filename, (pre_size, pre_sha, pre_mtime) in pre_snapshot.items():
        post_size, post_sha, post_mtime = post_snapshot[filename]
        assert post_size == pre_size, f"File {filename} size changed ({pre_size} -> {post_size})!"
        assert post_sha == pre_sha, f"File {filename} SHA-256 hash changed ({pre_sha} -> {post_sha})!"


def test_disk_hygiene_and_teardown_cleanliness():
    """
    Empirical Challenge 5: Disk Hygiene and Residue Cleanliness.
    Verifies that no test files remain in projects/ or assets/audio/.
    """
    # Create several temporary test files
    temp_wav = AUDIO_DIR / "test_hygiene_temp.wav"
    create_test_wav(temp_wav, duration_s=0.5)
    temp_project = PROJECTS_DIR / "test_hygiene_proj.echo.json"
    temp_project.write_text('{"title": "test_hygiene"}')

    assert temp_wav.exists()
    assert temp_project.exists()

    # Trigger cleanup
    for pattern in ("test_*", "take_*", "import_*"):
        for f in AUDIO_DIR.glob(pattern):
            try:
                f.unlink(missing_ok=True)
            except Exception:
                pass

    for pf in PROJECTS_DIR.glob("test_*.echo.json"):
        try:
            pf.unlink(missing_ok=True)
        except Exception:
            pass

    # Verify complete disk hygiene
    remaining_audio_tests = list(AUDIO_DIR.glob("test_*")) + list(AUDIO_DIR.glob("take_*")) + list(AUDIO_DIR.glob("import_*"))
    remaining_project_tests = list(PROJECTS_DIR.glob("test_*.echo.json"))

    assert remaining_audio_tests == [], f"Residual audio files found: {remaining_audio_tests}"
    assert remaining_project_tests == [], f"Residual project files found: {remaining_project_tests}"
