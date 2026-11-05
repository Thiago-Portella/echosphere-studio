from __future__ import annotations

import math
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import (
    AcousticEventType,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    StemLayer,
    WordToken,
)

client = TestClient(app)


# ============================================================================
# Helper: Create clean synthetic test audio files
# ============================================================================

def _create_synthetic_wav(
    file_path: Path,
    duration_s: float = 2.0,
    sr: int = 44100,
    channels: int = 2,
    freq: float = 440.0,
    dc_offset: float = 0.0,
    waveform: str = "sine",
) -> np.ndarray:
    file_path.parent.mkdir(parents=True, exist_ok=True)
    num_samples = int(sr * duration_s)
    t = np.linspace(0, duration_s, num_samples, endpoint=False, dtype=np.float32)

    if waveform == "sine":
        sig = 0.5 * np.sin(2 * np.pi * freq * t) + dc_offset
    elif waveform == "noise":
        rng = np.random.default_rng(42)
        sig = 0.3 * rng.standard_normal(num_samples).astype(np.float32) + dc_offset
    elif waveform == "silence":
        sig = np.zeros(num_samples, dtype=np.float32)
    elif waveform == "high_freq":
        sig = 0.4 * np.sin(2 * np.pi * 12000.0 * t) + dc_offset
    else:
        sig = 0.5 * np.sin(2 * np.pi * freq * t)

    sig = np.clip(sig, -0.99, 0.99).astype(np.float32)

    if channels == 1:
        audio = sig[:, None]
    else:
        audio = np.column_stack([sig, sig])

    sf.write(str(file_path), audio, sr)
    return audio


# ============================================================================
# 1. Adversarial Waveform Splicing: Zero-Crossing, DC Offset, NaN/Inf, Crossfades
# ============================================================================

class TestWaveformSplicingAdversarial:
    """Stress-tests the audio splicing DSP, zero-crossings, and 5ms micro-crossfades."""

    def test_splicing_pure_sine_no_dc_offset_no_nan_inf(self, tmp_path: Path) -> None:
        """
        Verify that splicing a 440 Hz sine wave:
        1. Contains strictly finite numbers (zero NaN, zero Inf).
        2. Maintains zero-mean balance (no parasitic DC offset introduced by crossfading).
        3. Splice transition is smooth without massive discontinuity spikes.
        """
        wav_path = tmp_path / "sine_440.wav"
        sr = 44100
        orig_audio = _create_synthetic_wav(wav_path, duration_s=1.5, sr=sr, freq=440.0)

        line = DialogueLine(
            id="test-splice-1",
            speaker="TESTER",
            text="um dois tres quatro cinco",
            start_ms=0,
            end_ms=1500,
            audio_path=str(wav_path),
            words=[
                WordToken(id="w1", text="um", start_ms=0, end_ms=250),
                WordToken(id="w2", text="dois", start_ms=300, end_ms=550),
                WordToken(id="w3", text="tres", start_ms=600, end_ms=850),
                WordToken(id="w4", text="quatro", start_ms=900, end_ms=1150),
                WordToken(id="w5", text="cinco", start_ms=1200, end_ms=1450),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines = [line]
        proj.selected_line_id = line.id
        proj.selection_start_ms = 400
        proj.selection_end_ms = 800

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj)
        assert res["ok"] is True
        assert "micro-crossfade de 5ms" in res["spoken"]

        # Read spliced audio
        spliced, s_sr = sf.read(line.audio_path, dtype="float32", always_2d=True)
        assert s_sr == sr

        # Rule 1: Zero NaN, zero Inf
        assert np.all(np.isfinite(spliced)), "Spliced audio contains NaN or Inf values!"

        # Rule 2: No parasitic DC offset
        dc_offset = np.mean(spliced)
        assert abs(dc_offset) < 0.05, f"Unexpected DC offset introduced: {dc_offset}"

        # Rule 3: Output duration is strictly shorter than original
        assert spliced.shape[0] < orig_audio.shape[0]

        # Rule 4: Splice boundary discontinuity check
        max_diff = np.max(np.abs(np.diff(spliced, axis=0)))
        assert max_diff < 0.35, f"High-frequency click spike detected at splice boundary: max diff = {max_diff}"

    def test_splicing_signal_with_heavy_dc_offset(self, tmp_path: Path) -> None:
        """
        Verify that splicing a signal with an intentional DC offset (+0.6)
        handles zero-crossing search gracefully (finding minimum absolute amplitude)
        without producing NaNs, Infs, or array shape mismatch.
        """
        wav_path = tmp_path / "dc_offset_audio.wav"
        _create_synthetic_wav(wav_path, duration_s=1.0, dc_offset=0.6)

        line = DialogueLine(
            id="test-dc-line",
            speaker="TESTER",
            text="palavra teste de corte",
            start_ms=1000,
            end_ms=2000,
            audio_path=str(wav_path),
            words=[
                WordToken(id="w_dc_1", text="palavra", start_ms=1000, end_ms=1300),
                WordToken(id="w_dc_2", text="teste", start_ms=1350, end_ms=1650),
                WordToken(id="w_dc_3", text="corte", start_ms=1700, end_ms=1950),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines = [line]
        proj.selected_line_id = line.id
        proj.selection_start_ms = 1350
        proj.selection_end_ms = 1650

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj)
        assert res["ok"] is True

        spliced, _ = sf.read(line.audio_path, dtype="float32", always_2d=True)
        assert np.all(np.isfinite(spliced)), "Spliced audio with DC offset produced NaN/Inf!"
        assert spliced.shape[0] > 0

    def test_splicing_high_frequency_tone_and_silence(self, tmp_path: Path) -> None:
        """
        Tests audio splicing on a 12 kHz tone and complete digital silence.
        Verifies zero-crossing detection and crossfading behave numerically stably.
        """
        # 1. 12 kHz high-frequency tone
        hf_wav = tmp_path / "hf_12k.wav"
        _create_synthetic_wav(hf_wav, duration_s=1.0, waveform="high_freq")

        line_hf = DialogueLine(
            id="test-hf-line",
            speaker="TESTER",
            text="agudo teste",
            start_ms=0,
            end_ms=1000,
            audio_path=str(hf_wav),
            words=[
                WordToken(id="w_hf_1", text="agudo", start_ms=0, end_ms=450),
                WordToken(id="w_hf_2", text="teste", start_ms=500, end_ms=950),
            ],
        )
        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines = [line_hf]
        proj.selected_line_id = line_hf.id
        proj.selection_start_ms = 300
        proj.selection_end_ms = 600

        res_hf = state.audio_engine.delete_word_or_selection_with_ripple(proj)
        assert res_hf["ok"] is True
        spliced_hf, _ = sf.read(line_hf.audio_path, dtype="float32", always_2d=True)
        assert np.all(np.isfinite(spliced_hf))

        # 2. Complete digital silence (all zeros)
        silence_wav = tmp_path / "silence.wav"
        _create_synthetic_wav(silence_wav, duration_s=1.0, waveform="silence")

        line_sil = DialogueLine(
            id="test-sil-line",
            speaker="TESTER",
            text="silencio total",
            start_ms=0,
            end_ms=1000,
            audio_path=str(silence_wav),
            words=[
                WordToken(id="w_sil_1", text="silencio", start_ms=0, end_ms=450),
                WordToken(id="w_sil_2", text="total", start_ms=500, end_ms=950),
            ],
        )
        proj2 = state.project.model_copy(deep=True)
        proj2.acts[0].scenes[0].lines = [line_sil]
        proj2.selected_line_id = line_sil.id
        proj2.selection_start_ms = 200
        proj2.selection_end_ms = 700

        res_sil = state.audio_engine.delete_word_or_selection_with_ripple(proj2)
        assert res_sil["ok"] is True
        spliced_sil, _ = sf.read(line_sil.audio_path, dtype="float32", always_2d=True)
        assert np.all(np.isfinite(spliced_sil))
        assert np.all(spliced_sil == 0.0), "Silence cut should remain pure silence!"


# ============================================================================
# 2. Splicing with Inverted or Zero Ranges (`start_ms >= end_ms`)
# ============================================================================

class TestSelectionRangeAdversarial:
    """Stress-tests selection boundary normalization and inverted/zero range handling."""

    def test_selection_endpoint_inverted_range_auto_normalization(self) -> None:
        """
        Verify that passing start_ms > end_ms to /api/script/selection
        swaps the bounds so selection_start_ms <= selection_end_ms.
        """
        res = client.post("/api/script/selection", json={"start_ms": 1500, "end_ms": 500})
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["selection_start_ms"] == 500
        assert data["selection_end_ms"] == 1500
        assert state.project.selection_start_ms == 500
        assert state.project.selection_end_ms == 1500

        # Clean up
        client.post("/api/script/selection", json={"clear": True})

    def test_selection_endpoint_zero_range(self) -> None:
        """
        Verify that passing start_ms == end_ms (zero duration selection)
        is registered without crash.
        """
        res = client.post("/api/script/selection", json={"start_ms": 750, "end_ms": 750})
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["selection_start_ms"] == 750
        assert data["selection_end_ms"] == 750
        assert "duração: 0 ms" in data["spoken"]

        # Clean up
        client.post("/api/script/selection", json={"clear": True})

    def test_direct_inverted_selection_cut_fallback_behavior(self, tmp_path: Path) -> None:
        """
        Adversarially bypasses the API and injects an inverted range (start_ms > end_ms)
        directly into project model, then calls delete_word_or_selection_with_ripple.
        Verifies it does not enter an infinite loop, crash, or corrupt the waveform.
        """
        wav_path = tmp_path / "inv_test.wav"
        _create_synthetic_wav(wav_path, duration_s=1.0)

        proj = state.project.model_copy(deep=True)
        # Inverted range directly set
        proj.selection_start_ms = 800
        proj.selection_end_ms = 200
        proj.selected_word_id = None  # No word selected

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj)
        # has_range (sel_end > sel_start) is False, and no word_id is selected
        assert res["ok"] is False
        assert "Nenhuma palavra ou seleção válida" in res["spoken"]

    def test_zero_duration_selection_cut_does_not_corrupt_timeline(self, tmp_path: Path) -> None:
        """
        Tests cutting when selection_start_ms == selection_end_ms.
        Verifies has_range is False, preventing 0-length splice corruption.
        """
        wav_path = tmp_path / "zero_dur.wav"
        _create_synthetic_wav(wav_path, duration_s=1.0)

        proj = state.project.model_copy(deep=True)
        proj.selection_start_ms = 500
        proj.selection_end_ms = 500
        proj.selected_word_id = None

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj)
        assert res["ok"] is False


# ============================================================================
# 3. Cutting Audio on Extreme Boundaries (First sample, Last sample, Full file)
# ============================================================================

class TestExtremeBoundaryCuts:
    """Stress-tests cuts aligned exactly at sample 0, last sample, or the entire file."""

    def test_cut_at_first_sample_boundary(self, tmp_path: Path) -> None:
        """
        Cut starting at the very first millisecond of the line (start_ms = line.start_ms).
        Tests branch where pre_cut is empty (zc_start == 0) and verifies fade-in
        is applied cleanly on post_cut.
        """
        wav_path = tmp_path / "boundary_first.wav"
        sr = 44100
        orig_audio = _create_synthetic_wav(wav_path, duration_s=2.0, sr=sr)

        line = DialogueLine(
            id="boundary-first-line",
            speaker="NARRADOR",
            text="começo meio fim",
            start_ms=1000,
            end_ms=3000,
            audio_path=str(wav_path),
            words=[
                WordToken(id="w_first", text="começo", start_ms=1000, end_ms=1500),
                WordToken(id="w_mid", text="meio", start_ms=1600, end_ms=2200),
                WordToken(id="w_end", text="fim", start_ms=2300, end_ms=2900),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines = [line]
        proj.selected_line_id = line.id

        # Cut exactly from line.start_ms to 1500ms (removing "começo")
        proj.selection_start_ms = 1000
        proj.selection_end_ms = 1500

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj)
        assert res["ok"] is True
        assert res["ripple_shift_ms"] > 0

        spliced, _ = sf.read(line.audio_path, dtype="float32", always_2d=True)
        assert np.all(np.isfinite(spliced))
        assert spliced.shape[0] < orig_audio.shape[0]

        remaining_words = [w.text for w in line.words]
        assert "começo" not in remaining_words
        assert "meio" in remaining_words

    def test_cut_at_last_sample_boundary(self, tmp_path: Path) -> None:
        """
        Cut reaching the exact end of the line (end_ms = line.end_ms).
        Tests branch where post_cut is empty (zc_end == orig_len_samp) and verifies
        fade-out is applied cleanly on pre_cut.
        """
        wav_path = tmp_path / "boundary_last.wav"
        sr = 44100
        orig_audio = _create_synthetic_wav(wav_path, duration_s=2.0, sr=sr)

        line = DialogueLine(
            id="boundary-last-line",
            speaker="NARRADOR",
            text="primeira segunda ultima",
            start_ms=0,
            end_ms=2000,
            audio_path=str(wav_path),
            words=[
                WordToken(id="w_l1", text="primeira", start_ms=0, end_ms=600),
                WordToken(id="w_l2", text="segunda", start_ms=700, end_ms=1300),
                WordToken(id="w_l3", text="ultima", start_ms=1400, end_ms=2000),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines = [line]
        proj.selected_line_id = line.id

        # Cut from 1400ms to 2000ms (removing "ultima")
        proj.selection_start_ms = 1400
        proj.selection_end_ms = 2000

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj)
        assert res["ok"] is True

        spliced, _ = sf.read(line.audio_path, dtype="float32", always_2d=True)
        assert np.all(np.isfinite(spliced))
        assert spliced.shape[0] < orig_audio.shape[0]

        remaining_words = [w.text for w in line.words]
        assert "ultima" not in remaining_words
        assert "primeira" in remaining_words

    def test_cut_entire_line_audio(self, tmp_path: Path) -> None:
        """
        Cut covering the full audio duration (0ms to 1500ms).
        Tests the fallback branch where pre_cut and post_cut are both empty.
        Verifies system returns 100ms safe silence buffer without crashing.
        """
        wav_path = tmp_path / "total_cut.wav"
        _create_synthetic_wav(wav_path, duration_s=1.5)

        line = DialogueLine(
            id="total-cut-line",
            speaker="NARRADOR",
            text="apagar tudo",
            start_ms=0,
            end_ms=1500,
            audio_path=str(wav_path),
            words=[
                WordToken(id="w_tot1", text="apagar", start_ms=0, end_ms=700),
                WordToken(id="w_tot2", text="tudo", start_ms=750, end_ms=1500),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines = [line]
        proj.selected_line_id = line.id

        # Cut entire span
        proj.selection_start_ms = 0
        proj.selection_end_ms = 1500

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj)
        assert res["ok"] is True

        spliced, _ = sf.read(line.audio_path, dtype="float32", always_2d=True)
        assert np.all(np.isfinite(spliced))
        # Total cut reduces 66150 samples down to near-zero stub (< 1000 samples)
        assert spliced.shape[0] < 1000
        assert line.end_ms == line.start_ms + 50
        assert len(line.words) == 0

    def test_cut_micro_interval_shorter_than_crossfade(self, tmp_path: Path) -> None:
        """
        Cut a micro-interval of only 2ms (shorter than the 5ms crossfade length).
        Verifies min(pre_cut, post_cut) crossfade adaptive scaling executes without bounds error.
        """
        wav_path = tmp_path / "micro_cut.wav"
        _create_synthetic_wav(wav_path, duration_s=1.0)

        line = DialogueLine(
            id="micro-cut-line",
            speaker="NARRADOR",
            text="palavra micro",
            start_ms=0,
            end_ms=1000,
            audio_path=str(wav_path),
            words=[
                WordToken(id="w_m1", text="palavra", start_ms=0, end_ms=500),
                WordToken(id="w_m2", text="micro", start_ms=502, end_ms=1000),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines = [line]
        proj.selected_line_id = line.id

        # 2ms cut
        proj.selection_start_ms = 500
        proj.selection_end_ms = 502

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj)
        assert res["ok"] is True
        spliced, _ = sf.read(line.audio_path, dtype="float32", always_2d=True)
        assert np.all(np.isfinite(spliced))


# ============================================================================
# 4. Microphone Recording and Audio Import Adversarial Stress
# ============================================================================

class TestRecordingAndImportAdversarial:
    """Stress-tests microphone recording lifecycle and external audio import."""

    def test_recording_rapid_start_when_already_recording(self) -> None:
        """
        Calling /api/script/record/start while recording is active
        must return ok: False and not corrupt the current stream.
        """
        # First start
        res1 = client.post("/api/script/record/start", json={"line_id": "line-1"})
        assert res1.status_code == 200
        assert res1.json()["ok"] is True

        # Second rapid start
        res2 = client.post("/api/script/record/start", json={"line_id": "line-1"})
        assert res2.status_code == 200
        data2 = res2.json()
        assert data2["ok"] is False
        assert "já está em andamento" in data2["spoken"]

        # Clean stop
        res_stop = client.post("/api/script/record/stop", json={"line_id": "line-1"})
        assert res_stop.status_code == 200
        assert res_stop.json()["ok"] is True

    def test_recording_stop_when_not_recording(self) -> None:
        """
        Calling /api/script/record/stop when no recording is active
        must return ok: False cleanly.
        """
        # Ensure not recording
        state.audio_engine.is_recording = False
        res = client.post("/api/script/record/stop", json={"line_id": "line-1"})
        assert res.status_code == 200
        assert res.json()["ok"] is False
        assert "Nenhuma gravação em andamento" in res.json()["spoken"]

    def test_import_missing_file_error_handling(self) -> None:
        """
        Attempting to import a non-existent file must return ok: False
        with an informative error message.
        """
        res = client.post(
            "/api/script/import",
            json={
                "source_path": "non_existent_audio_file_12345.wav",
                "line_id": "line-1",
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is False
        assert "não encontrado" in data["spoken"]

    def test_import_mono_audio_upmixing_and_alignment(self, tmp_path: Path) -> None:
        """
        Imports a 1-channel (mono) audio file, verifying it is correctly
        handled and aligned without stereo broadcasting crashes.
        """
        mono_wav = tmp_path / "actor_take_mono.wav"
        _create_synthetic_wav(mono_wav, duration_s=1.8, channels=1, freq=220.0)

        res = client.post(
            "/api/script/import",
            json={
                "source_path": str(mono_wav),
                "line_id": "line-1",
                "speaker": "ATRIZ",
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True

        imported_wav = Path(data["audio_path"])
        assert imported_wav.exists()

        # Check line state
        _, line = state.audio_engine.find_line_by_id(state.project, "line-1")
        assert line is not None
        assert line.speaker == "ATRIZ"
        assert line.generation_source == "AUDIO_IMPORT"
        assert len(line.words) >= 1


# ============================================================================
# 5. Token Ripple & Anchoring Elasticity
# ============================================================================

class TestRippleElasticityAdversarial:
    """Stress-tests word timestamp monotonicity and anchored SFX position shifting."""

    def test_anchored_sfx_elastic_tracking_during_ripple_cut(self, tmp_path: Path) -> None:
        """
        Verifies that when a word prior to an anchored SFX is cut:
        1. Downstream words shift backward by cut_duration_ms.
        2. Anchored SFX resolve_event_timeline_window shifts backward along with its anchor word.
        """
        wav_path = tmp_path / "ripple_test.wav"
        _create_synthetic_wav(wav_path, duration_s=3.0)

        line = DialogueLine(
            id="ripple-line-1",
            speaker="HEROI",
            text="o monstro ataca ferozmente agora",
            start_ms=0,
            end_ms=3000,
            audio_path=str(wav_path),
            words=[
                WordToken(id="rw1", text="o", start_ms=0, end_ms=300),
                WordToken(id="rw2", text="monstro", start_ms=350, end_ms=900),
                WordToken(id="rw3", text="ataca", start_ms=950, end_ms=1500),
                WordToken(id="rw4", text="ferozmente", start_ms=1550, end_ms=2200),
                WordToken(id="rw5", text="agora", start_ms=2250, end_ms=2900),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines = [line]

        # Anchor a sword hit SFX to word "ataca" (rw3)
        sfx_event = AnchoredEvent(
            id="sfx-hit-1",
            scene_id=proj.acts[0].scenes[0].id,
            layer=StemLayer.SFX,
            name="Espada Impacto",
            asset_path=str(wav_path),
            duration_ms=800,
            sync_point_ms=250,
            offset_ms=0,
            anchor_word_id="rw3",
        )
        proj.acts[0].scenes[0].scene_events.append(sfx_event)

        # Pre-cut window of the SFX
        pre_start, pre_end = state.audio_engine.resolve_event_timeline_window(proj, sfx_event)
        # Expected = rw3.start_ms - sync_point_ms = 950 - 250 = 700ms
        assert pre_start == 700

        # Cut word "monstro" (rw2, 350ms to 900ms)
        res = state.audio_engine.delete_word_or_selection_with_ripple(proj, word_id="rw2")
        assert res["ok"] is True
        shift_ms = res["ripple_shift_ms"]
        assert shift_ms > 0

        # Post-cut window of the SFX
        post_start, post_end = state.audio_engine.resolve_event_timeline_window(proj, sfx_event)

        # The SFX start must have shifted backward by exactly shift_ms
        assert post_start == pre_start - shift_ms
        assert post_end == pre_end - shift_ms


# ============================================================================
# 6. Empirical Defect Regression Demonstrators (Reviewer Findings)
# ============================================================================

class TestDefectDemonstrators:
    """
    Specifically demonstrates the two empirical defects uncovered during review:
    1. Audio splicing writes directly to line.audio_path, mutating immutable ElevenLabs cache files.
    2. Fallback recording synthesis produces NaN on the final sample due to sin(pi)**0.5 float32 precision.
    """

    def test_defect_splicing_must_not_mutate_shared_elevenlabs_cache(self, tmp_path: Path) -> None:
        """
        DEFECT 1: If line.audio_path points to an immutable cache file in assets/elevenlabs_cache/,
        splicing must NOT overwrite the cache file on disk. It must save to assets/audio/ and update
        line.audio_path while invalidating line.cache_hash.
        """
        cache_dir = state.audio_engine.base_dir / "assets" / "elevenlabs_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        mock_cache_file = cache_dir / "mock_test_take_immutable_12345.wav"
        _create_synthetic_wav(mock_cache_file, duration_s=2.0)
        orig_cache_size = mock_cache_file.stat().st_size

        line = DialogueLine(
            id="test-cache-protect-line",
            speaker="NARRADOR",
            text="palavra1 palavra2 palavra3",
            start_ms=0,
            end_ms=2000,
            audio_path=str(mock_cache_file),
            cache_hash="mock_hash_12345",
            words=[
                WordToken(id="cp1", text="palavra1", start_ms=0, end_ms=600),
                WordToken(id="cp2", text="palavra2", start_ms=700, end_ms=1300),
                WordToken(id="cp3", text="palavra3", start_ms=1400, end_ms=2000),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines = [line]
        proj.selected_line_id = line.id

        # Cut word "palavra2"
        res = state.audio_engine.delete_word_or_selection_with_ripple(proj, word_id="cp2")
        assert res["ok"] is True

        try:
            # The cache file in elevenlabs_cache must remain UNTOUCHED!
            assert mock_cache_file.stat().st_size == orig_cache_size, (
                "CRITICAL: Audio splicing directly overwrote and mutated the immutable ElevenLabs cache file on disk!"
            )
            # The line should now point to a new take in assets/audio/
            assert "elevenlabs_cache" not in str(line.audio_path).replace("\\", "/"), (
                "line.audio_path still points to elevenlabs_cache after being spliced!"
            )
            assert line.cache_hash is None, "line.cache_hash was not invalidated after splice!"
        finally:
            if mock_cache_file.exists():
                mock_cache_file.unlink()

    def test_defect_recording_fallback_env_must_have_no_nan(self) -> None:
        """
        DEFECT 2: In AudioEngine.stop_recording (audio_engine.py:678),
        np.sin(np.pi * np.linspace(0, 1, n_samp, dtype=np.float32)) ** 0.5
        evaluates to NaN at the final sample because sin(pi) in float32 is negative (-8.74e-8).
        Verifies that no NaN or Inf is produced by the fallback tone generation.
        """
        dur_sec = 1.2
        # Engine implementation with np.clip(..., 0.0, 1.0) ** 0.5:
        env, audio_stereo = state.audio_engine.generate_recording_fallback(dur_sec)

        assert not np.isnan(env).any(), "Fallback recording envelope produced NaN on final sample!"
        assert np.all(np.isfinite(audio_stereo)), "Fallback recording audio contains NaN!"

    def test_defect_import_audio_48khz_resampling(self, tmp_path: Path) -> None:
        """
        DEFECT 4: Imported audio at 48000 Hz or other sample rates must be resampled
        to 44100 Hz stereo so playback pitch/tempo and word alignment do not desynchronize.
        """
        wav_48k = tmp_path / "voice_48k.wav"
        sr_in = 48000
        dur_s = 2.0
        n_samp = int(sr_in * dur_s)
        t = np.linspace(0, dur_s, n_samp, endpoint=False, dtype=np.float32)
        sig = (0.4 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
        sf.write(str(wav_48k), sig, sr_in)

        res = client.post(
            "/api/script/import",
            json={
                "source_path": str(wav_48k),
                "line_id": "line-1",
                "speaker": "NARRADOR",
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True

        imported_path = Path(data["audio_path"])
        assert imported_path.exists()
        info = sf.info(str(imported_path))
        assert info.samplerate == 44100, f"Sample rate was not resampled to 44.1kHz: {info.samplerate}"
        assert info.channels == 2, f"Channels not converted to stereo: {info.channels}"
        assert abs(info.duration - dur_s) < 0.05, f"Resampled duration distorted: {info.duration}"

    def test_defect_sub_word_range_clamp_monotonicity(self, tmp_path: Path) -> None:
        """
        DEFECT 5: Sub-word cut bisecting a word must clamp word boundaries and maintain
        strict monotonicity between consecutive words without overlap or inverted durations.
        """
        wav_path = tmp_path / "bisect_test.wav"
        _create_synthetic_wav(wav_path, duration_s=2.0)

        line = DialogueLine(
            id="bisect-line",
            speaker="NARRADOR",
            text="bissectada segunda terceira",
            start_ms=0,
            end_ms=2000,
            audio_path=str(wav_path),
            words=[
                WordToken(id="bw1", text="bissectada", start_ms=100, end_ms=500),
                WordToken(id="bw2", text="segunda", start_ms=600, end_ms=1000),
                WordToken(id="bw3", text="terceira", start_ms=1100, end_ms=1500),
            ],
        )

        proj = state.project.model_copy(deep=True)
        proj.acts[0].scenes[0].lines = [line]
        proj.selected_line_id = line.id

        # Cut from 200ms to 400ms (strictly inside word 1)
        proj.selection_start_ms = 200
        proj.selection_end_ms = 400

        res = state.audio_engine.delete_word_or_selection_with_ripple(proj)
        assert res["ok"] is True

        # Words must maintain non-negative durations and strictly monotonic boundaries
        assert len(line.words) == 3
        for w in line.words:
            assert w.end_ms > w.start_ms, f"Word {w.text} has invalid inverted/zero duration: {w.start_ms}-{w.end_ms}"

        for i in range(len(line.words) - 1):
            assert line.words[i].end_ms <= line.words[i + 1].start_ms, (
                f"Word boundary overlap: {line.words[i].text} [{line.words[i].start_ms}-{line.words[i].end_ms}] "
                f"collides with {line.words[i+1].text} [{line.words[i+1].start_ms}-{line.words[i+1].end_ms}]"
            )
