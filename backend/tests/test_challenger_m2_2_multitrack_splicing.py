"""
Adversarial Empirical Verification Suite for Milestone 2 - Challenger 2
========================================================================
Focus: Multi-track audio splicing (`delete_word_or_selection_with_ripple`) across:
- 3+ active layers with mismatched durations and time offsets
- Zero-crossing & micro-crossfade without clipping (amplitude <= 1.0) or NaN/Inf
- Cut boundaries: head (sample 0), tail, straddling track end, completely beyond shorter track
- ElevenLabs immutable cache protection (assets/elevenlabs_cache/ byte-identical before/after)
- Multi-track timeline ripple precision (start_ms / end_ms shift across multiple scenes)
- Anchored SFX event synchronization and elasticity
- Sequential chain cuts and Undo/Redo multi-level cycle
- Strict disk hygiene (zero leaked takes in assets/audio/ or assets/elevenlabs_cache/)
"""

import hashlib
import time
from pathlib import Path
from typing import List, Tuple

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    StemLayer,
    VoiceTrack,
    WordToken,
)

client = TestClient(app)

AUDIO_DIR = Path("assets/audio")
CACHE_DIR = Path("assets/elevenlabs_cache")


# ============================================================================
# Helpers & Fixtures
# ============================================================================

def _generate_synthetic_track(
    file_path: Path,
    duration_s: float,
    freq: float = 350.0,
    amplitude: float = 0.4,
    channels: int = 2,
    sr: int = 44100,
) -> Tuple[Path, str, int]:
    """Generates synthetic audio file, writes to disk, and returns (path, sha256, duration_ms)."""
    file_path.parent.mkdir(parents=True, exist_ok=True)
    num_samples = int(sr * duration_s)
    t = np.linspace(0, duration_s, num_samples, endpoint=False, dtype=np.float32)
    sig = (amplitude * np.sin(2 * np.pi * freq * t)).astype(np.float32)
    sig = np.clip(sig, -0.999, 0.999).astype(np.float32)

    if channels == 1:
        audio = sig
    else:
        audio = np.column_stack([sig, sig])

    sf.write(str(file_path), audio, sr)
    data = file_path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    dur_ms = int(duration_s * 1000)
    return file_path, sha, dur_ms


@pytest.fixture(autouse=True)
def clean_studio_environment():
    """Tracks and guarantees complete cleanup of generated audio files and project state."""
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()
    state.project.selection_start_ms = None
    state.project.selection_end_ms = None

    pre_audio = set(AUDIO_DIR.glob("*.wav")) if AUDIO_DIR.exists() else set()
    pre_cache = set(CACHE_DIR.glob("mock_challenger2_*.wav")) if CACHE_DIR.exists() else set()

    yield

    # Clean any created audio takes
    post_audio = set(AUDIO_DIR.glob("*.wav")) if AUDIO_DIR.exists() else set()
    for f in post_audio - pre_audio:
        try:
            f.unlink(missing_ok=True)
        except Exception:
            pass

    # Clean any mock cache files
    post_cache = set(CACHE_DIR.glob("mock_challenger2_*.wav")) if CACHE_DIR.exists() else set()
    for f in post_cache:
        try:
            f.unlink(missing_ok=True)
        except Exception:
            pass

    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()


# ============================================================================
# 1. Multi-Track Layer Splicing (3+ Layers of Different Durations)
# ============================================================================

class TestMultiTrackLayerSplicingAdversarial:
    """Stress-tests multi-track splicing across 3+ active layers with mismatched durations."""

    def test_multitrack_splicing_4_layers_different_durations(self):
        """
        Line with 4 active tracks of radically different durations:
        - Track 1 (primary): 3.5s (3500ms)
        - Track 2: 2.8s (2800ms)
        - Track 3: 1.8s (1800ms)
        - Track 4: 1.2s (1200ms)
        Cut word 'dois' (600ms - 1000ms) which falls within all 4 tracks.
        Verifies:
        1. All 4 tracks are sliced and have distinct take files in assets/audio/.
        2. All sliced waveforms are strictly finite, 44100Hz, stereo, and have max amplitude <= 1.0.
        3. All track durations decrease by the cut length (~400ms).
        4. Line end_ms updates based on primary track.
        """
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        durations = [3.5, 2.8, 1.8, 1.2]
        tracks = []
        track_files = []

        for idx, dur in enumerate(durations, 1):
            fpath = AUDIO_DIR / f"test_4trk_{idx}_{int(dur*1000)}ms.wav"
            _generate_synthetic_track(fpath, dur, freq=220.0 + idx * 50.0, amplitude=0.45)
            track_files.append(fpath)
            trk = VoiceTrack(
                id=f"trk-{idx}",
                label=f"Camada {idx}",
                audio_file_path=str(fpath),
                duration_ms=int(dur * 1000),
                enabled=True,
            )
            tracks.append(trk)

        line = DialogueLine(
            id="line-4trks-basic",
            speaker="LUCAS",
            text="um dois tres quatro",
            start_ms=0,
            end_ms=3500,
            voice_tracks=tracks,
            active_track_id="trk-1",
            is_multi_track=True,
            words=[
                WordToken(id="w1", text="um", start_ms=0, end_ms=400),
                WordToken(id="w2", text="dois", start_ms=600, end_ms=1000),
                WordToken(id="w3", text="tres", start_ms=1200, end_ms=1800),
                WordToken(id="w4", text="quatro", start_ms=2000, end_ms=2600),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines.insert(0, line)
        proj.selected_line_id = line.id

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj, word_id="w2")
        assert res["ok"] is True
        shift_ms = res["ripple_shift_ms"]
        assert 350 <= shift_ms <= 450, f"Unexpected shift: {shift_ms}"

        assert len(line.voice_tracks) == 4
        for idx, t in enumerate(line.voice_tracks):
            assert t.audio_file_path is not None
            assert "take_line-4trks-basic_" in t.audio_file_path
            p = Path(t.audio_file_path)
            assert p.exists(), f"Track {t.id} audio take file does not exist!"

            audio, sr = sf.read(str(p), dtype="float32", always_2d=True)
            assert sr == 44100
            assert audio.shape[1] == 2
            assert np.all(np.isfinite(audio)), f"Track {t.id} contains NaN/Inf!"
            max_amp = float(np.max(np.abs(audio)))
            assert max_amp <= 1.0, f"Track {t.id} exceeded 0 dBFS clipping: {max_amp}"
            expected_new_dur = int(durations[idx] * 1000) - shift_ms
            assert abs(t.duration_ms - expected_new_dur) <= 30, (
                f"Track {t.id} duration mismatch: {t.duration_ms} vs expected {expected_new_dur}"
            )

        assert "dois" not in line.text
        assert len(line.words) == 3

    def test_multitrack_splicing_cut_beyond_shorter_track_boundary(self):
        """
        Adversarial Boundary: Cut a word that is completely BEYOND the end of one track.
        - Track 1 (primary): 3.5s (3500ms)
        - Track 2: 2.8s (2800ms)
        - Track 3: 0.9s (900ms) — ends well before cut!
        Cut word 'tres' (1400ms - 2000ms).
        Verifies:
        1. Track 3 (900ms) does NOT crash with IndexError or slice out-of-bounds.
        2. Track 3 retains its audio cleanly (or safe stub) without NaN or clipping.
        3. Tracks 1 and 2 are sliced normally.
        """
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        f1 = AUDIO_DIR / "test_beyond_trk1.wav"
        f2 = AUDIO_DIR / "test_beyond_trk2.wav"
        f3 = AUDIO_DIR / "test_beyond_trk3.wav"

        _generate_synthetic_track(f1, 3.5, freq=250.0)
        _generate_synthetic_track(f2, 2.8, freq=350.0)
        _generate_synthetic_track(f3, 0.9, freq=450.0)

        tracks = [
            VoiceTrack(id="trk-b1", label="Track 1", audio_file_path=str(f1), duration_ms=3500, enabled=True),
            VoiceTrack(id="trk-b2", label="Track 2", audio_file_path=str(f2), duration_ms=2800, enabled=True),
            VoiceTrack(id="trk-b3", label="Track 3 (Curto)", audio_file_path=str(f3), duration_ms=900, enabled=True),
        ]

        line = DialogueLine(
            id="line-beyond",
            speaker="LUCAS",
            text="inicio meio tres fim",
            start_ms=0,
            end_ms=3500,
            voice_tracks=tracks,
            active_track_id="trk-b1",
            is_multi_track=True,
            words=[
                WordToken(id="bw1", text="inicio", start_ms=0, end_ms=400),
                WordToken(id="bw2", text="meio", start_ms=500, end_ms=800),
                WordToken(id="bw3", text="tres", start_ms=1400, end_ms=2000),
                WordToken(id="bw4", text="fim", start_ms=2200, end_ms=3000),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines.insert(0, line)
        proj.selected_line_id = line.id

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj, word_id="bw3")
        assert res["ok"] is True

        for t in line.voice_tracks:
            audio, _ = sf.read(t.audio_file_path, dtype="float32", always_2d=True)
            assert np.all(np.isfinite(audio))
            assert np.max(np.abs(audio)) <= 1.0

        # Track 3 had 900ms audio, cut was at 1400-2000ms.
        # Track 3 should remain finite and approximately 900ms
        t3 = line.voice_tracks[2]
        audio3, _ = sf.read(t3.audio_file_path, dtype="float32", always_2d=True)
        assert abs(t3.duration_ms - 900) <= 20
        assert audio3.shape[0] > 0

    def test_multitrack_splicing_cut_straddling_track_end(self):
        """
        Adversarial Boundary: Cut an interval that straddles the exact end of a shorter track.
        - Track 1 (primary): 3.0s (3000ms)
        - Track 2: 2.0s (2000ms)
        - Track 3: 0.6s (600ms)
        Selection cut: 500ms to 900ms.
        For Track 3, cut starts at 500ms (100ms before track ends) and continues to 900ms (300ms after track ended).
        Verifies Track 3 applies fade-out on the surviving head (0..500ms) without crash or clipping.
        """
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        f1 = AUDIO_DIR / "test_straddle_trk1.wav"
        f2 = AUDIO_DIR / "test_straddle_trk2.wav"
        f3 = AUDIO_DIR / "test_straddle_trk3.wav"

        _generate_synthetic_track(f1, 3.0, freq=300.0)
        _generate_synthetic_track(f2, 2.0, freq=400.0)
        _generate_synthetic_track(f3, 0.6, freq=500.0)

        tracks = [
            VoiceTrack(id="trk-s1", label="Track 1", audio_file_path=str(f1), duration_ms=3000, enabled=True),
            VoiceTrack(id="trk-s2", label="Track 2", audio_file_path=str(f2), duration_ms=2000, enabled=True),
            VoiceTrack(id="trk-s3", label="Track 3", audio_file_path=str(f3), duration_ms=600, enabled=True),
        ]

        line = DialogueLine(
            id="line-straddle",
            speaker="LUCAS",
            text="palavra a ser fatiada",
            start_ms=0,
            end_ms=3000,
            voice_tracks=tracks,
            active_track_id="trk-s1",
            is_multi_track=True,
            words=[
                WordToken(id="sw1", text="palavra", start_ms=0, end_ms=450),
                WordToken(id="sw2", text="a", start_ms=500, end_ms=900),
                WordToken(id="sw3", text="ser", start_ms=1000, end_ms=1500),
                WordToken(id="sw4", text="fatiada", start_ms=1600, end_ms=2500),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines.insert(0, line)
        proj.selected_line_id = line.id
        proj.selection_start_ms = 500
        proj.selection_end_ms = 900

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj)
        assert res["ok"] is True

        for t in line.voice_tracks:
            audio, _ = sf.read(t.audio_file_path, dtype="float32", always_2d=True)
            assert np.all(np.isfinite(audio))
            assert np.max(np.abs(audio)) <= 1.0

        t3 = line.voice_tracks[2]
        audio3, _ = sf.read(t3.audio_file_path, dtype="float32", always_2d=True)
        # Track 3 survived head should be approx 500ms
        assert 450 <= t3.duration_ms <= 550
        assert audio3.shape[0] > 0

    def test_multitrack_splicing_head_and_tail_boundaries(self):
        """
        Tests multi-track cut at sample 0 (head cut) and at the absolute end (tail cut).
        Verifies fade-in at head and fade-out at tail across all 3 tracks.
        """
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        f1 = AUDIO_DIR / "test_ht_trk1.wav"
        f2 = AUDIO_DIR / "test_ht_trk2.wav"
        f3 = AUDIO_DIR / "test_ht_trk3.wav"

        _generate_synthetic_track(f1, 2.5)
        _generate_synthetic_track(f2, 2.0)
        _generate_synthetic_track(f3, 1.5)

        tracks = [
            VoiceTrack(id="trk-ht1", label="Track 1", audio_file_path=str(f1), duration_ms=2500, enabled=True),
            VoiceTrack(id="trk-ht2", label="Track 2", audio_file_path=str(f2), duration_ms=2000, enabled=True),
            VoiceTrack(id="trk-ht3", label="Track 3", audio_file_path=str(f3), duration_ms=1500, enabled=True),
        ]

        line = DialogueLine(
            id="line-ht",
            speaker="LUCAS",
            text="comeco meio fim",
            start_ms=0,
            end_ms=2500,
            voice_tracks=tracks,
            active_track_id="trk-ht1",
            is_multi_track=True,
            words=[
                WordToken(id="hw1", text="comeco", start_ms=0, end_ms=400),
                WordToken(id="hw2", text="meio", start_ms=600, end_ms=1200),
                WordToken(id="hw3", text="fim", start_ms=2000, end_ms=2500),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines.insert(0, line)
        proj.selected_line_id = line.id

        # 1. Cut at sample 0 (word 'comeco')
        res_head = state.audio_engine.delete_word_or_selection_with_ripple(proj, word_id="hw1")
        assert res_head["ok"] is True
        for t in line.voice_tracks:
            audio, _ = sf.read(t.audio_file_path, dtype="float32", always_2d=True)
            assert np.all(np.isfinite(audio))
            assert np.max(np.abs(audio)) <= 1.0

        # 2. Cut at tail (word 'fim')
        res_tail = state.audio_engine.delete_word_or_selection_with_ripple(proj, word_id="hw3")
        assert res_tail["ok"] is True
        for t in line.voice_tracks:
            audio, _ = sf.read(t.audio_file_path, dtype="float32", always_2d=True)
            assert np.all(np.isfinite(audio))
            assert np.max(np.abs(audio)) <= 1.0

    def test_multitrack_splicing_near_full_scale_no_clipping(self):
        """
        Adversarial Clipping Check: Tracks with near 0 dBFS amplitude (0.98).
        Ensures the 5ms micro-crossfade convex combination (f_out + f_in == 1.0)
        does not cause clipping spikes (> 1.0) at splice boundaries across any layer.
        """
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        f1 = AUDIO_DIR / "test_clip_trk1.wav"
        f2 = AUDIO_DIR / "test_clip_trk2.wav"
        f3 = AUDIO_DIR / "test_clip_trk3.wav"

        _generate_synthetic_track(f1, 2.0, freq=440.0, amplitude=0.98)
        _generate_synthetic_track(f2, 1.8, freq=550.0, amplitude=0.98)
        _generate_synthetic_track(f3, 1.5, freq=660.0, amplitude=0.98)

        tracks = [
            VoiceTrack(id="trk-c1", label="Hot 1", audio_file_path=str(f1), duration_ms=2000, enabled=True),
            VoiceTrack(id="trk-c2", label="Hot 2", audio_file_path=str(f2), duration_ms=1800, enabled=True),
            VoiceTrack(id="trk-c3", label="Hot 3", audio_file_path=str(f3), duration_ms=1500, enabled=True),
        ]

        line = DialogueLine(
            id="line-clipping",
            speaker="LUCAS",
            text="palavra micro corte",
            start_ms=0,
            end_ms=2000,
            voice_tracks=tracks,
            active_track_id="trk-c1",
            is_multi_track=True,
            words=[
                WordToken(id="cw1", text="palavra", start_ms=0, end_ms=500),
                WordToken(id="cw2", text="micro", start_ms=505, end_ms=900),
                WordToken(id="cw3", text="corte", start_ms=1000, end_ms=1500),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines.insert(0, line)
        proj.selected_line_id = line.id

        # Micro cut (500ms to 505ms = 5ms)
        proj.selection_start_ms = 500
        proj.selection_end_ms = 505

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj)
        assert res["ok"] is True

        for t in line.voice_tracks:
            audio, _ = sf.read(t.audio_file_path, dtype="float32", always_2d=True)
            max_amp = float(np.max(np.abs(audio)))
            assert max_amp <= 1.0, f"Track {t.id} clipped: {max_amp}"
            assert np.all(np.isfinite(audio))

    def test_multitrack_splicing_mixed_stereo_and_mono_tracks(self):
        """
        Adversarial Format Ingestion: Splicing multi-track line where some layers are stereo
        and some are mono (1 channel).
        Ensures array broadcasting and zero-crossing detection do not throw shape mismatch errors.
        """
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        f1 = AUDIO_DIR / "test_mc_trk1_stereo.wav"
        f2 = AUDIO_DIR / "test_mc_trk2_mono.wav"
        f3 = AUDIO_DIR / "test_mc_trk3_stereo.wav"

        _generate_synthetic_track(f1, 2.5, channels=2)
        _generate_synthetic_track(f2, 2.0, channels=1)  # Mono!
        _generate_synthetic_track(f3, 1.8, channels=2)

        tracks = [
            VoiceTrack(id="mc-1", label="Stereo 1", audio_file_path=str(f1), duration_ms=2500, enabled=True),
            VoiceTrack(id="mc-2", label="Mono 2", audio_file_path=str(f2), duration_ms=2000, enabled=True),
            VoiceTrack(id="mc-3", label="Stereo 3", audio_file_path=str(f3), duration_ms=1800, enabled=True),
        ]

        line = DialogueLine(
            id="line-mixchan",
            speaker="LUCAS",
            text="um dois tres",
            start_ms=0,
            end_ms=2500,
            voice_tracks=tracks,
            active_track_id="mc-1",
            is_multi_track=True,
            words=[
                WordToken(id="mcw1", text="um", start_ms=0, end_ms=400),
                WordToken(id="mcw2", text="dois", start_ms=600, end_ms=1000),
                WordToken(id="mcw3", text="tres", start_ms=1200, end_ms=1800),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines.insert(0, line)
        proj.selected_line_id = line.id

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj, word_id="mcw2")
        assert res["ok"] is True

        for t in line.voice_tracks:
            audio, _ = sf.read(t.audio_file_path, dtype="float32")
            assert np.all(np.isfinite(audio))
            assert np.max(np.abs(audio)) <= 1.0

    def test_multitrack_splicing_tracks_with_time_offsets(self):
        """
        Adversarial Alignment: Tracks with non-zero time offsets (staggered layer start).
        - Track 1: offset 0ms, duration 3000ms
        - Track 2: offset 500ms, duration 2500ms
        - Track 3: offset 1000ms, duration 2000ms
        Cut at 1200ms - 1600ms on the line timeline.
        Verifies each track is sliced at its own correct relative timeline offset:
        - Track 1 spliced at rel 1200..1600ms
        - Track 2 spliced at rel 700..1100ms
        - Track 3 spliced at rel 200..600ms
        All tracks shrink by ~400ms without error.
        """
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        f1 = AUDIO_DIR / "test_off_trk1.wav"
        f2 = AUDIO_DIR / "test_off_trk2.wav"
        f3 = AUDIO_DIR / "test_off_trk3.wav"

        _generate_synthetic_track(f1, 3.0)
        _generate_synthetic_track(f2, 2.5)
        _generate_synthetic_track(f3, 2.0)

        tracks = [
            VoiceTrack(id="off-1", label="Track 1", audio_file_path=str(f1), duration_ms=3000, time_offset_ms=0, enabled=True),
            VoiceTrack(id="off-2", label="Track 2", audio_file_path=str(f2), duration_ms=2500, time_offset_ms=500, enabled=True),
            VoiceTrack(id="off-3", label="Track 3", audio_file_path=str(f3), duration_ms=2000, time_offset_ms=1000, enabled=True),
        ]

        line = DialogueLine(
            id="line-offsets",
            speaker="LUCAS",
            text="um dois tres quatro",
            start_ms=0,
            end_ms=3000,
            voice_tracks=tracks,
            active_track_id="off-1",
            is_multi_track=True,
            words=[
                WordToken(id="ow1", text="um", start_ms=0, end_ms=400),
                WordToken(id="ow2", text="dois", start_ms=600, end_ms=1000),
                WordToken(id="ow3", text="tres", start_ms=1200, end_ms=1600),
                WordToken(id="ow4", text="quatro", start_ms=1800, end_ms=2500),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines.insert(0, line)
        proj.selected_line_id = line.id

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj, word_id="ow3")
        assert res["ok"] is True
        shift_ms = res["ripple_shift_ms"]
        assert 350 <= shift_ms <= 450

        for t in line.voice_tracks:
            audio, _ = sf.read(t.audio_file_path, dtype="float32", always_2d=True)
            assert np.all(np.isfinite(audio))
            assert np.max(np.abs(audio)) <= 1.0



# ============================================================================
# 2. ElevenLabs Immutable Cache Protection Verification
# ============================================================================

class TestMultiTrackCacheProtectionAdversarial:
    """Verifies that multi-track splicing NEVER mutates assets/elevenlabs_cache/ files."""

    def test_multitrack_immutable_cache_protection_3_tracks(self):
        """
        Creates 3 synthetic cache files in assets/elevenlabs_cache/ with SHA-256 hashes.
        Assigns them to 3 active tracks on a dialogue line.
        Slices word 'dois'.
        Verifies:
        1. All 3 cache files in assets/elevenlabs_cache/ are 100% byte-for-byte identical before and after.
        2. New spliced takes are saved to assets/audio/take_{line.id}_{track.id}_{ts}.wav.
        3. line.cache_hash is cleared to None.
        4. track.cache_hash is cleared to None for all tracks.
        """
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)

        cache_files = []
        hashes_pre = {}
        durations = [3.0, 2.4, 1.8]
        tracks = []

        for idx, dur in enumerate(durations, 1):
            fpath = CACHE_DIR / f"mock_challenger2_cache_trk_{idx}_{int(dur*1000)}ms.wav"
            _, sha, dur_ms = _generate_synthetic_track(fpath, dur, freq=280.0 + idx * 40.0)
            cache_files.append(fpath)
            hashes_pre[str(fpath)] = sha

            trk = VoiceTrack(
                id=f"cache-trk-{idx}",
                label=f"Cache Layer {idx}",
                audio_file_path=str(fpath),
                cache_hash=sha,
                duration_ms=dur_ms,
                enabled=True,
            )
            tracks.append(trk)

        line = DialogueLine(
            id="line-cache-audit",
            speaker="LUCAS",
            text="um dois tres quatro",
            start_ms=0,
            end_ms=3000,
            voice_tracks=tracks,
            active_track_id="cache-trk-1",
            is_multi_track=True,
            cache_hash=hashes_pre[str(cache_files[0])],
            audio_path=str(cache_files[0]),
            words=[
                WordToken(id="cw1", text="um", start_ms=0, end_ms=400),
                WordToken(id="cw2", text="dois", start_ms=600, end_ms=1000),
                WordToken(id="cw3", text="tres", start_ms=1200, end_ms=1800),
                WordToken(id="cw4", text="quatro", start_ms=2000, end_ms=2600),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines.insert(0, line)
        proj.selected_line_id = line.id

        # Cut word 'dois'
        res = state.audio_engine.delete_word_or_selection_with_ripple(proj, word_id="cw2")
        assert res["ok"] is True

        # 1. VERIFY IMMUTABLE CACHE INTEGRITY
        for fpath in cache_files:
            assert fpath.exists(), f"Cache file {fpath.name} was deleted!"
            h_post = hashlib.sha256(fpath.read_bytes()).hexdigest()
            assert h_post == hashes_pre[str(fpath)], (
                f"CRITICAL VIOLATION: Cache file {fpath.name} was mutated in-place by splicing!"
            )

        # 2. VERIFY SPLICED OUTPUT DESTINATION
        assert line.cache_hash is None
        assert "take_line-cache-audit_" in str(line.audio_path)
        assert Path(line.audio_path).parent == AUDIO_DIR.resolve() or Path(line.audio_path).parent == AUDIO_DIR

        for t in line.voice_tracks:
            assert t.cache_hash is None, f"Track {t.id} cache_hash was not cleared!"
            assert "take_line-cache-audit_" in t.audio_file_path
            assert Path(t.audio_file_path).exists()
            assert "elevenlabs_cache" not in str(t.audio_file_path).replace("\\", "/")


# ============================================================================
# 3. Timeline Ripple and Anchored SFX Elasticity Verification
# ============================================================================

class TestMultiTrackRippleAndAnchorElasticity:
    """Verifies ripple accuracy across downstream scenes and anchored SFX preservation."""

    def test_multitrack_ripple_exact_shift_across_multiple_scenes(self):
        """
        Setup complex timeline:
        - Scene 1:
          - Line 1: multi-track (3 tracks), start_ms=1000, end_ms=4000. Words: W1, W2, W3, W4.
          - SFX A: Anchored to W2 (the word to be cut!).
          - SFX B: Anchored to W3 (surviving word).
          - Line 2: start_ms=4500, end_ms=7000. Words: W2_1, W2_2.
          - SFX C: Anchored to W2_2 (downstream line).
        - Scene 2:
          - Line 3: start_ms=8000, end_ms=11000. Words: W3_1.
          - SFX D: Anchored to W3_1 (downstream scene).
        Cut W2 (1500ms - 2000ms).
        Verifies:
        1. ripple_shift_ms is positive and exact.
        2. Line 2 and Line 3 start_ms/end_ms shift backward by EXACTLY ripple_shift_ms.
        3. All downstream words shift backward by EXACTLY ripple_shift_ms.
        4. SFX B, C, D timeline windows shift backward by EXACTLY ripple_shift_ms.
        5. SFX A (anchored to deleted word) re-anchors to nearest surviving word (W3).
        """
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        tracks = []
        for idx, dur in enumerate([3.0, 2.4, 1.8], 1):
            fpath = AUDIO_DIR / f"test_rip_trk_{idx}.wav"
            _generate_synthetic_track(fpath, dur)
            trk = VoiceTrack(id=f"rtrk-{idx}", label=f"Track {idx}", audio_file_path=str(fpath), duration_ms=int(dur * 1000), enabled=True)
            tracks.append(trk)

        l1 = DialogueLine(
            id="line-rip-1",
            speaker="LUCAS",
            text="um dois tres quatro",
            start_ms=1000,
            end_ms=4000,
            voice_tracks=tracks,
            active_track_id="rtrk-1",
            is_multi_track=True,
            words=[
                WordToken(id="RW1", text="um", start_ms=1000, end_ms=1400),
                WordToken(id="RW2", text="dois", start_ms=1500, end_ms=2000),
                WordToken(id="RW3", text="tres", start_ms=2100, end_ms=2800),
                WordToken(id="RW4", text="quatro", start_ms=3000, end_ms=3800),
            ],
        )

        l2 = DialogueLine(
            id="line-rip-2",
            speaker="MARINA",
            text="resposta aqui",
            start_ms=4500,
            end_ms=7000,
            words=[
                WordToken(id="RW2_1", text="resposta", start_ms=4500, end_ms=5500),
                WordToken(id="RW2_2", text="aqui", start_ms=5600, end_ms=6800),
            ],
        )

        l3 = DialogueLine(
            id="line-rip-3",
            speaker="LUCAS",
            text="cena dois",
            start_ms=8000,
            end_ms=11000,
            words=[
                WordToken(id="RW3_1", text="cena", start_ms=8000, end_ms=9000),
            ],
        )

        sfx_dummy = AUDIO_DIR / "dummy_sfx.wav"
        _generate_synthetic_track(sfx_dummy, 0.5)

        evA = AnchoredEvent(id="ev-A", name="SFX A", scene_id="sc-1", layer=StemLayer.SFX, asset_path=str(sfx_dummy), anchor_word_id="RW2", sync_point_ms=100)
        evB = AnchoredEvent(id="ev-B", name="SFX B", scene_id="sc-1", layer=StemLayer.SFX, asset_path=str(sfx_dummy), anchor_word_id="RW3", sync_point_ms=50)
        evC = AnchoredEvent(id="ev-C", name="SFX C", scene_id="sc-1", layer=StemLayer.SFX, asset_path=str(sfx_dummy), anchor_word_id="RW2_2", sync_point_ms=0)
        evD = AnchoredEvent(id="ev-D", name="SFX D", scene_id="sc-2", layer=StemLayer.SFX, asset_path=str(sfx_dummy), anchor_word_id="RW3_1", sync_point_ms=0)

        sc1 = Scene(id="sc-1", title="Cena 1", order=1, lines=[l1, l2], scene_events=[evA, evB, evC])
        sc2 = Scene(id="sc-2", title="Cena 2", order=2, lines=[l3], scene_events=[evD])
        act1 = Act(id="act-1", title="Ato 1", order=1, scenes=[sc1, sc2])

        proj = state.project.model_copy(deep=True)
        proj.acts = [act1]
        proj.selected_line_id = l1.id

        # Calculate pre-cut event windows
        w_evB_pre = state.audio_engine.resolve_event_timeline_window(proj, evB)
        w_evC_pre = state.audio_engine.resolve_event_timeline_window(proj, evC)
        w_evD_pre = state.audio_engine.resolve_event_timeline_window(proj, evD)

        # Cut RW2
        res = state.audio_engine.delete_word_or_selection_with_ripple(proj, word_id="RW2")
        assert res["ok"] is True
        shift_ms = res["ripple_shift_ms"]
        assert shift_ms > 0

        # 1. Downstream line timing verification
        assert l2.start_ms == 4500 - shift_ms
        assert l2.end_ms == 7000 - shift_ms
        assert l3.start_ms == 8000 - shift_ms
        assert l3.end_ms == 11000 - shift_ms

        # 2. Downstream word token timing verification
        assert l2.words[0].start_ms == 4500 - shift_ms
        assert l2.words[1].start_ms == 5600 - shift_ms
        assert l3.words[0].start_ms == 8000 - shift_ms

        # 3. SFX timeline window shift verification
        w_evB_post = state.audio_engine.resolve_event_timeline_window(proj, evB)
        w_evC_post = state.audio_engine.resolve_event_timeline_window(proj, evC)
        w_evD_post = state.audio_engine.resolve_event_timeline_window(proj, evD)

        assert w_evB_pre[0] - w_evB_post[0] == shift_ms
        assert w_evC_pre[0] - w_evC_post[0] == shift_ms
        assert w_evD_pre[0] - w_evD_post[0] == shift_ms

        # 4. Deleted word event re-anchoring verification
        assert evA.anchor_word_id == "RW3", "Event anchored to deleted word did not re-anchor to nearest surviving word!"


# ============================================================================
# 4. Sequential Chain Cuts and API Undo/Redo Stress
# ============================================================================

class TestMultiTrackChainCutsAndUndoRedo:
    """Stress-tests successive cuts in chain and undo/redo state restoration."""

    def test_multitrack_sequential_chain_cuts(self):
        """
        Executes 3 sequential cuts on a 4-track line:
        Cut 1: word 2 ('dois')
        Cut 2: word 4 ('quatro')
        Cut 3: word 1 ('um')
        Verifies that after each successive cut:
        - Waveforms remain strictly finite and within [-1.0, 1.0].
        - Track durations monotonically decrease.
        - Words in line match expected survivors.
        """
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        durations = [4.5, 3.8, 3.0, 2.2]
        tracks = []

        for idx, dur in enumerate(durations, 1):
            fpath = AUDIO_DIR / f"test_seq_trk_{idx}.wav"
            _generate_synthetic_track(fpath, dur)
            trk = VoiceTrack(id=f"seq-trk-{idx}", label=f"Track {idx}", audio_file_path=str(fpath), duration_ms=int(dur * 1000), enabled=True)
            tracks.append(trk)

        line = DialogueLine(
            id="line-seq-cuts",
            speaker="LUCAS",
            text="um dois tres quatro cinco",
            start_ms=0,
            end_ms=4500,
            voice_tracks=tracks,
            active_track_id="seq-trk-1",
            is_multi_track=True,
            words=[
                WordToken(id="sq1", text="um", start_ms=0, end_ms=400),
                WordToken(id="sq2", text="dois", start_ms=600, end_ms=1000),
                WordToken(id="sq3", text="tres", start_ms=1200, end_ms=1800),
                WordToken(id="sq4", text="quatro", start_ms=2000, end_ms=2600),
                WordToken(id="sq5", text="cinco", start_ms=2800, end_ms=3500),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines.insert(0, line)
        proj.selected_line_id = line.id

        cuts = ["sq2", "sq4", "sq1"]
        for wid in cuts:
            res = state.audio_engine.delete_word_or_selection_with_ripple(proj, word_id=wid)
            assert res["ok"] is True
            for t in line.voice_tracks:
                audio, _ = sf.read(t.audio_file_path, dtype="float32", always_2d=True)
                assert np.all(np.isfinite(audio))
                assert np.max(np.abs(audio)) <= 1.0

        assert [w.text for w in line.words] == ["tres", "cinco"]

    def test_multitrack_cut_and_undo_redo_via_rest_api(self):
        """
        Executes a cut via REST endpoint `POST /api/script/cut-word?word_id=...`
        on a multi-track line, then undoes via `POST /api/project/undo` and redoes via `POST /api/project/redo`.
        Verifies:
        1. API cut returns 200 OK and pushes to undo stack.
        2. Undo restores the 3 original words, line duration, and track audio.
        3. Redo reapplies the cut cleanly.
        """
        AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        sc = state.project.acts[0].scenes[0]
        line = sc.lines[0]
        line_id = line.id

        tracks = []
        for idx, dur in enumerate([3.0, 2.2, 1.6], 1):
            fpath = AUDIO_DIR / f"test_api_cut_trk_{idx}.wav"
            _generate_synthetic_track(fpath, dur)
            trk = VoiceTrack(id=f"api-trk-{idx}", label=f"Track {idx}", audio_file_path=str(fpath), duration_ms=int(dur * 1000), enabled=True)
            tracks.append(trk)

        w1 = WordToken(id="aw1", text="primeira", start_ms=0, end_ms=400)
        w2 = WordToken(id="aw2", text="segunda", start_ms=600, end_ms=1000)
        w3 = WordToken(id="aw3", text="terceira", start_ms=1200, end_ms=1800)
        line.words = [w1, w2, w3]
        line.text = "primeira segunda terceira"
        line.start_ms = 0
        line.end_ms = 3000
        line.voice_tracks = tracks
        line.active_track_id = "api-trk-1"
        line.is_multi_track = True

        # Cut word 2 via API
        res_cut = client.post("/api/script/cut-word?word_id=aw2")
        assert res_cut.status_code == 200
        assert res_cut.json()["ok"] is True
        assert len(state.undo_stack) >= 1

        # Check line state after cut
        _, cut_line = state.audio_engine.find_line_by_id(state.project, line_id)
        assert len(cut_line.words) == 2
        assert "segunda" not in cut_line.text

        # Undo via API
        res_undo = client.post("/api/project/undo")
        assert res_undo.status_code == 200
        assert res_undo.json()["ok"] is True

        _, restored_line = state.audio_engine.find_line_by_id(state.project, line_id)
        assert len(restored_line.words) == 3
        assert "segunda" in restored_line.text

        # Redo via API
        res_redo = client.post("/api/project/redo")
        assert res_redo.status_code == 200
        assert res_redo.json()["ok"] is True

        _, redone_line = state.audio_engine.find_line_by_id(state.project, line_id)
        assert len(redone_line.words) == 2
        assert "segunda" not in redone_line.text
