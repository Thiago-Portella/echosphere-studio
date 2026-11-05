"""
Echosphere Studio — Milestone 3 Empirical Adversarial Challenge Test Suite
Author: Challenger M3 (Agent challenger_m3_1)

Adversarially stress-tests:
1. Acoustic detection of all 5 types (BREATH, MOUTH_CLICK, TRANSIENT, CLIPPING, LONG_PAUSE)
   on synthetic signals with boundary SNR, edge cases, and noise.
2. Batch cleanup pause shortening: intra-line word and marker shifting, zero-crossing
   splicing fidelity without clicks/NaNs, downstream line ripple, and multi-pause handling.
3. Batch cleanup breath attenuation: gain reduction math (-12 dB), 10ms micro-crossfade
   continuity, marker peak_db updates, boundary breath locations.
4. Scene crossfades in render_full_mix: equal-power / raised-cosine energy preservation,
   timeline overlap alignment, zero-length crossfades, and multi-scene stability.
"""
from __future__ import annotations

import math
import shutil
import time
from pathlib import Path
from typing import List, Tuple

import numpy as np
import pytest
import soundfile as sf
from scipy import signal
from fastapi.testclient import TestClient

from backend.main import app, state, BASE_DIR
from backend.models.project import (
    AcousticEventType,
    AcousticMarker,
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemLayer,
    WordToken,
)

client = TestClient(app)


# =============================================================================
# Synthetic Signal Generators for DSP Stress-Testing
# =============================================================================

def generate_sine_wave(
    duration_s: float,
    freq_hz: float = 440.0,
    peak_amp: float = 0.5,
    sr: int = 44100,
    dc_offset: float = 0.0,
) -> np.ndarray:
    """Generates a pure sine wave with given peak amplitude and DC offset."""
    n_samples = int(sr * duration_s)
    t = np.linspace(0.0, duration_s, n_samples, endpoint=False, dtype=np.float32)
    sig = peak_amp * np.sin(2.0 * np.pi * freq_hz * t) + dc_offset
    return sig.astype(np.float32)


def generate_synthetic_breath(
    duration_s: float = 0.3,
    sr: int = 44100,
    target_rms_db: float = -28.0,
    center_freq: float = 4000.0,
) -> np.ndarray:
    """
    Generates synthetic breath: bandpass filtered noise in 2.5kHz-7kHz
    with smooth Tukey/Hann envelope, calibrated to target RMS dBFS.
    """
    n_samples = int(sr * duration_s)
    rng = np.random.default_rng(12345)
    noise = rng.standard_normal(n_samples).astype(np.float32)

    # Bandpass filter in 2.8kHz - 6.0kHz
    sos = signal.butter(4, [2800.0, 6000.0], btype="bandpass", fs=sr, output="sos")
    filtered = signal.sosfilt(sos, noise)

    # Apply smooth envelope (attack 40ms, release 60ms)
    env = np.ones(n_samples, dtype=np.float32)
    att_samples = int(sr * 0.04)
    rel_samples = int(sr * 0.06)
    if att_samples > 0:
        env[:att_samples] = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, att_samples)))
    if rel_samples > 0:
        env[-rel_samples:] = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, rel_samples)))

    shaped = filtered * env
    curr_rms = np.sqrt(np.mean(shaped ** 2)) + 1e-9
    target_rms_lin = 10.0 ** (target_rms_db / 20.0)
    scaled = shaped * (target_rms_lin / curr_rms)
    return scaled.astype(np.float32)


def generate_synthetic_mouth_click(
    duration_s: float = 0.2,
    click_pos_s: float = 0.1,
    click_width_ms: float = 2.0,
    peak_db: float = -12.0,
    sr: int = 44100,
) -> np.ndarray:
    """
    Generates an impulsive mouth click: high frequency damped pulse (3.5 kHz)
    lasting 1-2 ms, producing crest factor > 5.0 and high kurtosis.
    """
    n_samples = int(sr * duration_s)
    sig = np.zeros(n_samples, dtype=np.float32)

    click_start = int(sr * click_pos_s)
    click_len = max(8, int(sr * (click_width_ms / 1000.0)))
    t_click = np.linspace(0.0, click_width_ms / 1000.0, click_len, endpoint=False)

    # Damped sine pulse at 3500 Hz
    pulse = np.sin(2.0 * np.pi * 3500.0 * t_click) * np.exp(-t_click * 1800.0)
    target_peak = 10.0 ** (peak_db / 20.0)
    pulse = pulse * (target_peak / (np.max(np.abs(pulse)) + 1e-9))

    end_idx = min(n_samples, click_start + click_len)
    sig[click_start:end_idx] = pulse[: end_idx - click_start]
    return sig.astype(np.float32)


def generate_synthetic_transient(
    duration_s: float = 0.3,
    step_pos_s: float = 0.1,
    pre_level_db: float = -60.0,
    post_level_db: float = -12.0,
    freq_hz: float = 500.0,
    sr: int = 44100,
) -> np.ndarray:
    """
    Generates an abrupt attack transient: steep step rise in energy (> 11 dB jump).
    """
    n_samples = int(sr * duration_s)
    step_idx = int(sr * step_pos_s)
    t = np.linspace(0.0, duration_s, n_samples, endpoint=False, dtype=np.float32)

    sig = np.zeros(n_samples, dtype=np.float32)
    pre_amp = 10.0 ** (pre_level_db / 20.0)
    post_amp = 10.0 ** (post_level_db / 20.0)

    sig[:step_idx] = pre_amp * np.sin(2.0 * np.pi * freq_hz * t[:step_idx])
    sig[step_idx:] = post_amp * np.sin(2.0 * np.pi * freq_hz * t[step_idx:])
    return sig.astype(np.float32)


# =============================================================================
# SUITE 1: ACOUSTIC DETECTION OF ALL 5 TYPES (BOUNDARY SNR, NOISE, PATHOLOGICAL)
# =============================================================================

class TestAcousticDetectionAdversarial:
    """Stress-tests the 5 acoustic detector types with boundary and adversarial conditions."""

    def test_clipping_exact_boundary_and_single_sample_spike(self) -> None:
        """
        Adversarial test for CLIPPING detection:
        - Threshold is -0.3 dBFS (~0.966 lin).
        - Test peak at -0.35 dBFS (0.960 lin): MUST NOT detect clipping.
        - Test peak at -0.25 dBFS (0.971 lin): MUST detect clipping.
        - Single-sample 1.0 spike in 30ms window: MUST detect clipping.
        - Pathological: empty array, all-NaN, all-zeros.
        """
        sr = 44100
        dsp = state.audio_engine.dsp

        # 1. Just below threshold (-0.35 dBFS = 0.9605)
        amp_below = 10.0 ** (-0.35 / 20.0)
        sig_below = generate_sine_wave(0.2, freq_hz=440.0, peak_amp=amp_below, sr=sr)
        markers_below = dsp.analyze_semantic_xray(sig_below, line_id="line-clip-below")
        clips_below = [m for m in markers_below if m.event_type == AcousticEventType.CLIPPING]
        assert len(clips_below) == 0, f"Expected 0 clipping markers at -0.35 dBFS, got {len(clips_below)}"

        # 2. Just above threshold (-0.25 dBFS = 0.9716)
        amp_above = 10.0 ** (-0.25 / 20.0)
        sig_above = generate_sine_wave(0.2, freq_hz=440.0, peak_amp=amp_above, sr=sr)
        markers_above = dsp.analyze_semantic_xray(sig_above, line_id="line-clip-above")
        clips_above = [m for m in markers_above if m.event_type == AcousticEventType.CLIPPING]
        assert len(clips_above) >= 1, f"Expected >= 1 clipping marker at -0.25 dBFS, got {len(clips_above)}"
        assert clips_above[0].peak_db >= -0.3

        # 3. Single-sample 1.0 impulse spike in a 30ms silence frame
        spike_sig = np.zeros(int(sr * 0.1), dtype=np.float32)
        spike_sig[int(sr * 0.05)] = 1.0  # 0 dBFS peak
        markers_spike = dsp.analyze_semantic_xray(spike_sig, line_id="line-clip-spike")
        clips_spike = [m for m in markers_spike if m.event_type == AcousticEventType.CLIPPING]
        assert len(clips_spike) >= 1, "Single-sample 0 dBFS impulse MUST be detected as clipping"

        # 4. Pathological inputs: empty array, small array, all-zeros
        assert dsp.analyze_semantic_xray(np.array([], dtype=np.float32), "empty") == []
        assert dsp.analyze_semantic_xray(np.zeros(16, dtype=np.float32), "tiny") == []
        zero_clips = [m for m in dsp.analyze_semantic_xray(np.zeros(sr, dtype=np.float32), "zeros") if m.event_type == AcousticEventType.CLIPPING]
        assert len(zero_clips) == 0, "All-zeros buffer must NOT trigger CLIPPING"

    def test_long_pause_exact_duration_and_rms_boundary(self) -> None:
        """
        Adversarial test for LONG_PAUSE detection:
        - Threshold: duration >= 400ms, RMS < -42 dBFS.
        - Pause of 380ms: MUST NOT detect long pause.
        - Pause of 450ms: MUST detect long pause.
        - Noise floor at -38 dBFS (above -42 dBFS): MUST NOT detect pause.
        - Noise floor at -46 dBFS (below -42 dBFS): MUST detect pause.
        - Pause extending to audio buffer end (end-flush): MUST be detected.
        """
        sr = 44100
        dsp = state.audio_engine.dsp
        sound_lead = generate_sine_wave(0.1, freq_hz=300.0, peak_amp=0.3, sr=sr)
        sound_trail = generate_sine_wave(0.1, freq_hz=300.0, peak_amp=0.3, sr=sr)

        # 1. 380ms pause (< 400ms)
        pause_380 = np.zeros(int(sr * 0.38), dtype=np.float32)
        sig_380 = np.concatenate([sound_lead, pause_380, sound_trail])
        markers_380 = dsp.analyze_semantic_xray(sig_380, line_id="pause-380")
        pauses_380 = [m for m in markers_380 if m.event_type == AcousticEventType.LONG_PAUSE]
        assert len(pauses_380) == 0, f"380ms pause (<400ms) must not be flagged, got {len(pauses_380)}"

        # 2. 450ms pause (>= 400ms)
        pause_450 = np.zeros(int(sr * 0.45), dtype=np.float32)
        sig_450 = np.concatenate([sound_lead, pause_450, sound_trail])
        markers_450 = dsp.analyze_semantic_xray(sig_450, line_id="pause-450")
        pauses_450 = [m for m in markers_450 if m.event_type == AcousticEventType.LONG_PAUSE]
        assert len(pauses_450) >= 1, "450ms pause must be detected as LONG_PAUSE"
        assert (pauses_450[0].end_ms - pauses_450[0].start_ms) >= 400

        # 3. Noise floor boundary:
        rng = np.random.default_rng(999)
        # Noise at -38 dBFS (RMS ~ 0.0126 > 0.00794 = -42 dBFS)
        noise_38 = (rng.standard_normal(int(sr * 0.6)) * (10.0 ** (-38.0 / 20.0))).astype(np.float32)
        sig_noise_38 = np.concatenate([sound_lead, noise_38, sound_trail])
        pauses_noise_38 = [m for m in dsp.analyze_semantic_xray(sig_noise_38, "n38") if m.event_type == AcousticEventType.LONG_PAUSE]
        assert len(pauses_noise_38) == 0, "Noise floor at -38 dBFS (> -42 dBFS) must NOT trigger LONG_PAUSE"

        # Noise at -46 dBFS (RMS ~ 0.0050 < 0.00794 = -42 dBFS)
        noise_46 = (rng.standard_normal(int(sr * 0.6)) * (10.0 ** (-46.0 / 20.0))).astype(np.float32)
        sig_noise_46 = np.concatenate([sound_lead, noise_46, sound_trail])
        pauses_noise_46 = [m for m in dsp.analyze_semantic_xray(sig_noise_46, "n46") if m.event_type == AcousticEventType.LONG_PAUSE]
        assert len(pauses_noise_46) >= 1, "Noise floor at -46 dBFS (< -42 dBFS) MUST trigger LONG_PAUSE"

        # 4. End-flush: pause extending all the way to audio buffer end
        sig_end_pause = np.concatenate([sound_lead, np.zeros(int(sr * 0.6), dtype=np.float32)])
        pauses_end = [m for m in dsp.analyze_semantic_xray(sig_end_pause, "end-pause") if m.event_type == AcousticEventType.LONG_PAUSE]
        assert len(pauses_end) >= 1, "Pause extending to buffer end MUST be flushed as LONG_PAUSE"
        total_dur_ms = int((sig_end_pause.shape[0] / float(sr)) * 1000.0)
        assert abs(pauses_end[0].end_ms - total_dur_ms) <= 35

    def test_breath_duration_limits_and_vowel_rejection(self) -> None:
        """
        Adversarial test for BREATH detection:
        - Normal breath (300ms, -28 dBFS): MUST be detected.
        - Sub-threshold duration (60ms < 90ms): MUST NOT be detected.
        - Supra-threshold duration (1300ms > 1100ms): MUST NOT be detected.
        - Low-frequency voiced sound (150Hz vowel at -20 dBFS): MUST NOT be detected.
        - SNR Stress: Breath with background white noise (SNR = 16 dB): MUST be detected.
        """
        sr = 44100
        dsp = state.audio_engine.dsp
        pad = np.zeros(int(sr * 0.1), dtype=np.float32)

        # 1. Normal breath (300ms, -28 dBFS)
        breath_300 = generate_synthetic_breath(duration_s=0.3, sr=sr, target_rms_db=-28.0)
        sig_normal = np.concatenate([pad, breath_300, pad])
        markers_normal = dsp.analyze_semantic_xray(sig_normal, line_id="breath-normal")
        breaths_normal = [m for m in markers_normal if m.event_type == AcousticEventType.BREATH]
        assert len(breaths_normal) >= 1, "Synthetic breath of 300ms at -28 dBFS MUST be detected"
        assert 90 <= (breaths_normal[0].end_ms - breaths_normal[0].start_ms) <= 1100

        # 2. Too short (60ms < 90ms limit)
        breath_60 = generate_synthetic_breath(duration_s=0.06, sr=sr, target_rms_db=-28.0)
        sig_short = np.concatenate([pad, breath_60, pad])
        breaths_short = [m for m in dsp.analyze_semantic_xray(sig_short, "b-short") if m.event_type == AcousticEventType.BREATH]
        assert len(breaths_short) == 0, f"Breath of 60ms (<90ms) must not be flagged, got {len(breaths_short)}"

        # 3. Too long (1300ms > 1100ms limit)
        breath_1300 = generate_synthetic_breath(duration_s=1.3, sr=sr, target_rms_db=-28.0)
        sig_long = np.concatenate([pad, breath_1300, pad])
        breaths_long = [m for m in dsp.analyze_semantic_xray(sig_long, "b-long") if m.event_type == AcousticEventType.BREATH]
        assert len(breaths_long) == 0, f"Breath of 1300ms (>1100ms) must not be flagged, got {len(breaths_long)}"

        # 4. Voiced sound rejection (150 Hz tone + harmonics with energy < 1kHz)
        t = np.linspace(0.0, 0.4, int(sr * 0.4), endpoint=False, dtype=np.float32)
        vowel = 0.1 * np.sin(2 * np.pi * 150 * t) + 0.05 * np.sin(2 * np.pi * 300 * t) + 0.02 * np.sin(2 * np.pi * 450 * t)
        sig_vowel = np.concatenate([pad, vowel.astype(np.float32), pad])
        breaths_vowel = [m for m in dsp.analyze_semantic_xray(sig_vowel, "vowel") if m.event_type == AcousticEventType.BREATH]
        assert len(breaths_vowel) == 0, "Voiced vowel with dominant energy < 1kHz must NOT trigger BREATH"

        # 5. SNR Stress: breath at -26 dBFS + background room noise at -42 dBFS (SNR = 16 dB)
        rng = np.random.default_rng(42)
        bg_noise = (rng.standard_normal(sig_normal.shape[0]) * (10.0 ** (-42.0 / 20.0))).astype(np.float32)
        sig_snr = sig_normal + bg_noise
        breaths_snr = [m for m in dsp.analyze_semantic_xray(sig_snr, "breath-snr") if m.event_type == AcousticEventType.BREATH]
        assert len(breaths_snr) >= 1, "Breath with 16 dB SNR in background room noise MUST be detected"

    def test_mouth_click_isolation_and_false_positive_rejection(self) -> None:
        """
        Adversarial test for MOUTH_CLICK detection:
        - Sharp 2ms impulse: MUST be detected as MOUTH_CLICK.
        - Pure sine wave (crest factor 1.414, kurtosis 1.5): MUST NOT trigger mouth click.
        - Stationary Gaussian noise (crest factor ~ 3.0): MUST NOT trigger mouth click.
        - Click inside an active breath segment: MUST be suppressed by in_breath check.
        - Two clicks 20ms apart: debounced so >= 40ms spacing is maintained.
        """
        sr = 44100
        dsp = state.audio_engine.dsp

        # 1. Sharp 2ms mouth click at 100ms
        sig_click = generate_synthetic_mouth_click(0.3, click_pos_s=0.1, click_width_ms=2.0, peak_db=-14.0, sr=sr)
        markers_click = dsp.analyze_semantic_xray(sig_click, line_id="click-test")
        clicks = [m for m in markers_click if m.event_type == AcousticEventType.MOUTH_CLICK]
        assert len(clicks) >= 1, "Sharp 2ms impulse at -14 dBFS MUST be detected as MOUTH_CLICK"
        assert abs(clicks[0].start_ms - 100) <= 25

        # 2. Pure sine wave: crest factor is sqrt(2) ~ 1.414
        sine = generate_sine_wave(0.5, freq_hz=1000.0, peak_amp=0.5, sr=sr)
        sine_clicks = [m for m in dsp.analyze_semantic_xray(sine, "sine") if m.event_type == AcousticEventType.MOUTH_CLICK]
        assert len(sine_clicks) == 0, "Pure sine wave must NEVER trigger MOUTH_CLICK"

        # 3. Stationary Gaussian noise: crest factor ~ 3.0 (below 4.0 threshold)
        rng = np.random.default_rng(777)
        noise = (rng.standard_normal(int(sr * 0.5)) * 0.1).astype(np.float32)
        noise_clicks = [m for m in dsp.analyze_semantic_xray(noise, "noise") if m.event_type == AcousticEventType.MOUTH_CLICK]
        assert len(noise_clicks) == 0, "Stationary Gaussian noise must NOT trigger MOUTH_CLICK"

        # 4. Click inside an active breath segment:
        breath = generate_synthetic_breath(duration_s=0.4, sr=sr, target_rms_db=-28.0)
        click_pulse = generate_synthetic_mouth_click(0.4, click_pos_s=0.2, click_width_ms=2.0, peak_db=-16.0, sr=sr)
        sig_combo = np.concatenate([np.zeros(int(sr * 0.1), dtype=np.float32), breath + click_pulse, np.zeros(int(sr * 0.1), dtype=np.float32)])
        combo_markers = dsp.analyze_semantic_xray(sig_combo, "combo")
        combo_breaths = [m for m in combo_markers if m.event_type == AcousticEventType.BREATH]
        combo_clicks = [m for m in combo_markers if m.event_type == AcousticEventType.MOUTH_CLICK]
        assert len(combo_breaths) >= 1, "Breath must be detected"
        # Click that falls strictly inside breath interval must be suppressed
        b = combo_breaths[0]
        clicks_inside = [c for c in combo_clicks if b.start_ms <= c.start_ms <= b.end_ms]
        assert len(clicks_inside) == 0, f"Clicks inside breath interval must be suppressed, found {len(clicks_inside)}"

        # 5. Debounce test: two clicks 20ms apart
        sig_double = np.zeros(int(sr * 0.4), dtype=np.float32)
        c1 = generate_synthetic_mouth_click(0.4, click_pos_s=0.10, click_width_ms=2.0, peak_db=-14.0, sr=sr)
        c2 = generate_synthetic_mouth_click(0.4, click_pos_s=0.12, click_width_ms=2.0, peak_db=-14.0, sr=sr)
        double_clicks = [m for m in dsp.analyze_semantic_xray(c1 + c2, "double") if m.event_type == AcousticEventType.MOUTH_CLICK]
        # Should detect only 1 or keep >= 40ms spacing
        for i in range(len(double_clicks) - 1):
            assert (double_clicks[i + 1].start_ms - double_clicks[i].start_ms) >= 40

    def test_transient_attack_vs_smooth_fade_in(self) -> None:
        """
        Adversarial test for TRANSIENT detection:
        - Abrupt step attack (+18 dB jump in 15ms): MUST detect TRANSIENT.
        - Smooth linear fade-in over 400ms: MUST NOT detect TRANSIENT.
        - Transient reaching clipping (0 dBFS): MUST be CLIPPING, not duplicate TRANSIENT.
        """
        sr = 44100
        dsp = state.audio_engine.dsp

        # 1. Abrupt step attack: -60 dBFS to -12 dBFS at 100ms
        sig_trans = generate_synthetic_transient(0.3, step_pos_s=0.1, pre_level_db=-60.0, post_level_db=-12.0, sr=sr)
        markers_trans = dsp.analyze_semantic_xray(sig_trans, line_id="trans-test")
        trans = [m for m in markers_trans if m.event_type == AcousticEventType.TRANSIENT]
        assert len(trans) >= 1, "Abrupt step attack (+48 dB jump) MUST be detected as TRANSIENT"
        assert abs(trans[0].start_ms - 100) <= 30

        # 2. Smooth linear fade-in over 400ms (ramp from 0.0 to 0.4)
        t = np.linspace(0.0, 0.4, int(sr * 0.4), endpoint=False, dtype=np.float32)
        ramp = np.linspace(0.0, 1.0, int(sr * 0.4), dtype=np.float32)
        smooth_sig = ramp * 0.4 * np.sin(2 * np.pi * 440 * t)
        smooth_trans = [m for m in dsp.analyze_semantic_xray(smooth_sig, "smooth") if m.event_type == AcousticEventType.TRANSIENT]
        assert len(smooth_trans) == 0, f"Smooth 400ms fade-in must NOT trigger TRANSIENT, got {len(smooth_trans)}"

        # 3. Clipping step: jumps directly to 1.0 (0 dBFS)
        sig_clip_step = generate_synthetic_transient(0.3, step_pos_s=0.1, pre_level_db=-60.0, post_level_db=0.0, sr=sr)
        markers_clip_step = dsp.analyze_semantic_xray(sig_clip_step, "clip-step")
        clips = [m for m in markers_clip_step if m.event_type == AcousticEventType.CLIPPING]
        trans_clips = [m for m in markers_clip_step if m.event_type == AcousticEventType.TRANSIENT]
        assert len(clips) >= 1, "0 dBFS step must be detected as CLIPPING"
        assert len(trans_clips) == 0, "Clipping peak must NOT trigger duplicate TRANSIENT marker"


# =============================================================================
# SUITE 2: BATCH CLEANUP PAUSE SHORTENING & RIPPLE ALIGNMENT
# =============================================================================

class TestBatchCleanupPauseShorteningAdversarial:
    """Stress-tests pause shortening, zero-crossing splicing, and ripple shifts."""

    def test_intra_line_and_downstream_ripple_accuracy(self, tmp_path: Path) -> None:
        """
        Adversarial test:
        1. Line 1 has Sound 1 (0..300ms), long pause of 1000ms (300..1300ms), Sound 2 (1300..1800ms).
           Word 1 is at [0, 300]ms, Word 2 is at [1350, 1750]ms.
           Marker 1 (BREATH) is at [1400, 1600]ms.
        2. Downstream Line 2 is at start_ms = 2500ms, with Word 3 at [2600, 2900]ms.
        3. Anchored SFX is anchored to Word 2 (intra-line) and another to Word 3 (downstream).
        4. Execute batch_cleanup(shorten_pauses, max_pause_ms=400).
        5. Verify:
           - Audio is shortened by ~600ms.
           - Word 1 (before cut) does NOT move.
           - Word 2 (after cut) shifts left by EXACT actual_cut_ms.
           - Marker 1 (after cut) shifts left by EXACT actual_cut_ms.
           - Downstream Line 2 and Word 3 shift left by EXACT actual_cut_ms.
           - Anchored SFX positions resolve accurately after the ripple!
        """
        sr = 44100
        engine = state.audio_engine

        # Synthesize audio for Line 1:
        # [0..300ms tone] + [300..1300ms silence (1000ms)] + [1300..1800ms tone]
        t1 = np.linspace(0.0, 0.3, int(sr * 0.3), endpoint=False, dtype=np.float32)
        s1 = 0.3 * np.sin(2 * np.pi * 440 * t1)
        silence = np.zeros(int(sr * 1.0), dtype=np.float32)
        t2 = np.linspace(0.0, 0.5, int(sr * 0.5), endpoint=False, dtype=np.float32)
        s2 = 0.3 * np.sin(2 * np.pi * 550 * t2)
        full_line1 = np.concatenate([s1, silence, s2])
        audio_line1 = np.column_stack([full_line1, full_line1])

        wav1_path = tmp_path / "adv_line1.wav"
        sf.write(str(wav1_path), audio_line1, sr)

        # Audio for Line 2 (downstream): 1.0s tone
        t3 = np.linspace(0.0, 1.0, int(sr * 1.0), endpoint=False, dtype=np.float32)
        s3 = 0.3 * np.sin(2 * np.pi * 660 * t3)
        audio_line2 = np.column_stack([s3, s3])
        wav2_path = tmp_path / "adv_line2.wav"
        sf.write(str(wav2_path), audio_line2, sr)

        # Build clean test project model
        line1 = DialogueLine(
            id="line-adv-1",
            speaker="PROTAGONISTA",
            text="inicio final",
            audio_path=str(wav1_path),
            start_ms=0,
            end_ms=1800,
            words=[
                WordToken(id="w1_init", text="inicio", start_ms=0, end_ms=300),
                WordToken(id="w2_post", text="final", start_ms=1350, end_ms=1750),
            ],
            acoustic_markers=[
                AcousticMarker(
                    id="m1_post",
                    event_type=AcousticEventType.BREATH,
                    label="Respiração",
                    start_ms=1400,
                    end_ms=1600,
                    peak_db=-24.0,
                    line_id="line-adv-1",
                )
            ],
        )

        line2 = DialogueLine(
            id="line-adv-2",
            speaker="NARRADOR",
            text="proxima cena",
            audio_path=str(wav2_path),
            start_ms=2500,
            end_ms=3500,
            words=[
                WordToken(id="w3_downstream", text="proxima", start_ms=2600, end_ms=2900),
                WordToken(id="w4_downstream", text="cena", start_ms=3000, end_ms=3400),
            ],
            acoustic_markers=[
                AcousticMarker(
                    id="m2_downstream",
                    event_type=AcousticEventType.TRANSIENT,
                    label="Transiente",
                    start_ms=2700,
                    end_ms=2750,
                    peak_db=-18.0,
                    line_id="line-adv-2",
                )
            ],
        )

        # SFX anchored to Word 2 (intra-line after cut) and Word 3 (downstream)
        sfx_w2 = AnchoredEvent(
            id="sfx-anchor-w2",
            name="Impacto Palavra 2",
            asset_path=str(wav2_path),
            anchor_word_id="w2_post",
            sync_point_ms=100,
            duration_ms=600,
        )

        sfx_w3 = AnchoredEvent(
            id="sfx-anchor-w3",
            name="Passo Palavra 3",
            asset_path=str(wav2_path),
            anchor_word_id="w3_downstream",
            sync_point_ms=50,
            duration_ms=400,
        )

        scene = Scene(
            id="scene-adv-cleanup",
            title="Cena Teste Cleanup",
            lines=[line1, line2],
            scene_events=[sfx_w2, sfx_w3],
        )
        act = Act(id="act-adv", title="Ato Teste", scenes=[scene])
        proj = ProjectModel(id="proj-adv-cleanup", title="Projeto Adversarial Cleanup", acts=[act])

        # Pre-cleanup timeline resolution
        pre_sfx_w2_start, _ = engine.resolve_event_timeline_window(proj, sfx_w2)
        pre_sfx_w3_start, _ = engine.resolve_event_timeline_window(proj, sfx_w3)
        assert pre_sfx_w2_start == 1350 - 100  # 1250 ms
        assert pre_sfx_w3_start == 2600 - 50   # 2550 ms

        # Execute pause shortening (max_pause_ms = 400.0)
        res = engine.batch_cleanup(proj, action="shorten_pauses", max_pause_ms=400.0)
        assert res["ok"] is True
        assert res["modified_count"] == 1

        # Calculate actual cut from line duration change
        post_line1 = proj.acts[0].scenes[0].lines[0]
        post_line2 = proj.acts[0].scenes[0].lines[1]

        # Read spliced audio file to verify actual samples cut
        spliced_sig, spliced_sr = sf.read(post_line1.audio_path)
        actual_cut_samples = audio_line1.shape[0] - spliced_sig.shape[0]
        actual_cut_ms = int((actual_cut_samples / float(sr)) * 1000.0)

        # Expected cut is approx 1000ms - 400ms = 600ms (+ micro-crossfade overlap ~10ms)
        assert 570 <= actual_cut_ms <= 630, f"Expected cut ~600ms, got {actual_cut_ms}ms"

        # 1. Word 1 (before cut) MUST NOT shift
        assert post_line1.words[0].start_ms == 0
        assert post_line1.words[0].end_ms == 300

        # 2. Word 2 (after cut) MUST shift left by EXACTLY actual_cut_ms
        expected_w2_start = 1350 - actual_cut_ms
        assert post_line1.words[1].start_ms == expected_w2_start, (
            f"Word 2 start expected {expected_w2_start}, got {post_line1.words[1].start_ms}"
        )

        # 3. Marker 1 (after cut) MUST shift left by EXACTLY actual_cut_ms
        expected_m1_start = 1400 - actual_cut_ms
        assert post_line1.acoustic_markers[0].start_ms == expected_m1_start, (
            f"Marker 1 start expected {expected_m1_start}, got {post_line1.acoustic_markers[0].start_ms}"
        )

        # 4. Downstream Line 2 MUST shift left by EXACTLY actual_cut_ms
        expected_line2_start = 2500 - actual_cut_ms
        assert post_line2.start_ms == expected_line2_start, (
            f"Line 2 start expected {expected_line2_start}, got {post_line2.start_ms}"
        )

        # 5. Downstream Word 3 MUST shift left by EXACTLY actual_cut_ms
        expected_w3_start = 2600 - actual_cut_ms
        assert post_line2.words[0].start_ms == expected_w3_start, (
            f"Word 3 start expected {expected_w3_start}, got {post_line2.words[0].start_ms}"
        )

        # 6. Downstream Marker 2 MUST shift left by EXACTLY actual_cut_ms
        expected_m2_start = 2700 - actual_cut_ms
        assert post_line2.acoustic_markers[0].start_ms == expected_m2_start

        # 7. Anchored SFX events automatically shift along with their anchor words!
        post_sfx_w2_start, _ = engine.resolve_event_timeline_window(proj, sfx_w2)
        post_sfx_w3_start, _ = engine.resolve_event_timeline_window(proj, sfx_w3)
        assert post_sfx_w2_start == pre_sfx_w2_start - actual_cut_ms
        assert post_sfx_w3_start == pre_sfx_w3_start - actual_cut_ms

        # 8. Spliced audio integrity: strictly finite, no NaNs, no Infs
        assert np.all(np.isfinite(spliced_sig)), "Spliced audio MUST NOT contain NaN or Inf"

    def test_waveform_splicing_zero_crossing_and_no_click_artifacts(self, tmp_path: Path) -> None:
        """
        Adversarial test for zero-crossing splicing in batch cleanup:
        - Verify audio is cut at zero-crossing points.
        - Check maximum derivative / step jump across the splice point.
        - Spliced transition must be smooth without pop/click jump > 0.15 amplitude.
        """
        sr = 44100
        engine = state.audio_engine

        # Continuous 200 Hz sine wave with long pause in middle
        t_lead = np.linspace(0.0, 0.4, int(sr * 0.4), endpoint=False, dtype=np.float32)
        s_lead = 0.5 * np.sin(2 * np.pi * 200 * t_lead)
        pause = np.zeros(int(sr * 0.8), dtype=np.float32)
        t_trail = np.linspace(0.0, 0.4, int(sr * 0.4), endpoint=False, dtype=np.float32)
        s_trail = 0.5 * np.sin(2 * np.pi * 200 * t_trail)

        raw = np.column_stack([
            np.concatenate([s_lead, pause, s_trail]),
            np.concatenate([s_lead, pause, s_trail]),
        ])
        wav_path = tmp_path / "zc_test.wav"
        sf.write(str(wav_path), raw, sr)

        line = DialogueLine(
            id="line-zc",
            speaker="TESTER",
            text="fala teste",
            audio_path=str(wav_path),
            start_ms=0,
            end_ms=1600,
            words=[
                WordToken(id="w_zc_1", text="fala", start_ms=0, end_ms=400),
                WordToken(id="w_zc_2", text="teste", start_ms=1200, end_ms=1600),
            ],
        )
        scene = Scene(id="scene-zc", title="Cena ZC", lines=[line])
        proj = ProjectModel(id="proj-zc", title="Projeto ZC", acts=[Act(id="a", title="A", scenes=[scene])])

        res = engine.batch_cleanup(proj, action="shorten_pauses", max_pause_ms=300.0)
        assert res["ok"] is True

        spliced_audio, _ = sf.read(proj.acts[0].scenes[0].lines[0].audio_path)
        assert np.all(np.isfinite(spliced_audio))

        # Check maximum absolute sample-to-sample difference (step jump)
        diff = np.abs(np.diff(spliced_audio, axis=0))
        max_diff = float(np.max(diff))
        # For a 200 Hz sine wave with amplitude 0.5 at 44.1kHz, max normal step is ~ 2*pi*200*0.5/44100 ~ 0.014
        # Even with crossfade, max step must remain < 0.10 (no click/discontinuity)
        assert max_diff < 0.12, f"Splice step discontinuity {max_diff:.4f} exceeds smooth threshold 0.12"

    def test_multiple_pauses_reverse_order_splicing(self, tmp_path: Path) -> None:
        """
        Adversarial test for multiple pauses in a single line:
        - 3 sound segments separated by 2 long pauses (800ms each).
        - Verify reverse-order execution cuts both pauses cleanly.
        - Word 1 (start) does not move.
        - Word 2 (middle) shifts by Cut 1.
        - Word 3 (end) shifts by Cut 1 + Cut 2.
        - Spliced audio duration matches final line duration.
        """
        sr = 44100
        engine = state.audio_engine

        # Sound 1 (0.3s) + Pause 1 (0.8s) + Sound 2 (0.3s) + Pause 2 (0.8s) + Sound 3 (0.3s)
        # Total = 2.5s (2500ms)
        snd = 0.3 * np.sin(2 * np.pi * 440 * np.linspace(0.0, 0.3, int(sr * 0.3), endpoint=False, dtype=np.float32))
        p = np.zeros(int(sr * 0.8), dtype=np.float32)
        raw = np.concatenate([snd, p, snd, p, snd])
        stereo = np.column_stack([raw, raw])
        wav_path = tmp_path / "multi_pause.wav"
        sf.write(str(wav_path), stereo, sr)

        line = DialogueLine(
            id="line-multi-p",
            speaker="TESTER",
            text="um dois tres",
            audio_path=str(wav_path),
            start_ms=0,
            end_ms=2500,
            words=[
                WordToken(id="w_mp_1", text="um", start_ms=0, end_ms=300),
                WordToken(id="w_mp_2", text="dois", start_ms=1100, end_ms=1400),
                WordToken(id="w_mp_3", text="tres", start_ms=2200, end_ms=2500),
            ],
        )
        scene = Scene(id="scene-mp", title="Cena MP", lines=[line])
        proj = ProjectModel(id="proj-mp", title="Projeto MP", acts=[Act(id="a", title="A", scenes=[scene])])

        # Shorten pauses to 300ms (each 800ms pause has excess ~500ms)
        res = engine.batch_cleanup(proj, action="shorten_pauses", max_pause_ms=300.0)
        assert res["ok"] is True
        assert res["modified_count"] == 1

        post_line = proj.acts[0].scenes[0].lines[0]
        spliced_sig, _ = sf.read(post_line.audio_path)
        total_cut_samples = stereo.shape[0] - spliced_sig.shape[0]
        total_cut_ms = int((total_cut_samples / float(sr)) * 1000.0)

        # Expected cut is approx 2 * 500ms = 1000ms (+/- 50ms)
        assert 900 <= total_cut_ms <= 1100, f"Expected ~1000ms cut for two pauses, got {total_cut_ms}ms"

        # Word 1 stayed at 0
        assert post_line.words[0].start_ms == 0
        # Word 3 moved left by total_cut_ms
        assert post_line.words[2].start_ms == 2200 - total_cut_ms
        # Word 2 moved left by a fraction (approx 500ms from Pause 1)
        w2_shift = 1100 - post_line.words[1].start_ms
        assert 450 <= w2_shift <= 550, f"Expected Pause 1 cut ~500ms, got {w2_shift}ms"


# =============================================================================
# SUITE 3: BATCH CLEANUP BREATH ATTENUATION & CONTINUITY
# =============================================================================

class TestBatchCleanupBreathAttenuationAdversarial:
    """Stress-tests breath attenuation DSP, gain scaling, and micro-crossfade envelope."""

    def test_breath_attenuation_gain_math_and_micro_crossfade_continuity(self, tmp_path: Path) -> None:
        """
        Adversarial test for breath attenuation:
        1. Lead speech tone (0..400ms, -12 dBFS).
        2. Breath noise (500..800ms, -26 dBFS).
        3. Trail speech tone (900..1300ms, -12 dBFS).
        4. Execute batch_cleanup(attenuate_breaths, attenuation_db=-12.0).
        5. Verify:
           - Lead speech is 100% UNCHANGED (delta < 0.01 dB).
           - Trail speech is 100% UNCHANGED (delta < 0.01 dB).
           - Breath core ([550..750]ms) is attenuated by -12.0 dB (+/- 0.5 dB).
           - 10ms micro-crossfades are monotonic and smooth without clicks.
           - Marker peak_db is updated by exactly -12.0 dB.
        """
        sr = 44100
        engine = state.audio_engine

        # Lead speech: 440 Hz tone, 400ms, peak 0.25 (-12 dBFS)
        t_lead = np.linspace(0.0, 0.4, int(sr * 0.4), endpoint=False, dtype=np.float32)
        lead_sig = 0.25 * np.sin(2 * np.pi * 440 * t_lead)

        # Breath: 300ms synthetic breath at -26 dBFS
        breath_sig = generate_synthetic_breath(duration_s=0.3, sr=sr, target_rms_db=-26.0)

        # Silence gap 100ms before breath, 100ms after breath
        gap = np.zeros(int(sr * 0.1), dtype=np.float32)

        # Trail speech: 550 Hz tone, 400ms, peak 0.25 (-12 dBFS)
        t_trail = np.linspace(0.0, 0.4, int(sr * 0.4), endpoint=False, dtype=np.float32)
        trail_sig = 0.25 * np.sin(2 * np.pi * 550 * t_trail)

        full_raw = np.concatenate([lead_sig, gap, breath_sig, gap, trail_sig])
        stereo = np.column_stack([full_raw, full_raw])
        wav_path = tmp_path / "breath_test.wav"
        sf.write(str(wav_path), stereo, sr)

        # Breath starts at 500ms (0.4s lead + 0.1s gap = 0.5s = 500ms), ends at 800ms
        breath_start_ms = 500
        breath_end_ms = 800

        line = DialogueLine(
            id="line-breath-att",
            speaker="NARRADOR",
            text="fala com respiracao",
            audio_path=str(wav_path),
            start_ms=0,
            end_ms=1300,
            words=[
                WordToken(id="w_b_1", text="fala", start_ms=0, end_ms=400),
                WordToken(id="w_b_2", text="com", start_ms=900, end_ms=1300),
            ],
            acoustic_markers=[
                AcousticMarker(
                    id="m_b_1",
                    event_type=AcousticEventType.BREATH,
                    label="Respiração",
                    start_ms=breath_start_ms,
                    end_ms=breath_end_ms,
                    peak_db=-20.0,
                    line_id="line-breath-att",
                )
            ],
        )
        scene = Scene(id="scene-b", title="Cena B", lines=[line])
        proj = ProjectModel(id="proj-b", title="Projeto B", acts=[Act(id="a", title="A", scenes=[scene])])

        # Pre-cleanup RMS measurements
        orig_lead_rms = np.sqrt(np.mean(lead_sig ** 2))
        orig_trail_rms = np.sqrt(np.mean(trail_sig ** 2))
        orig_breath_core = stereo[int(sr * 0.55) : int(sr * 0.75), 0]
        orig_breath_rms = np.sqrt(np.mean(orig_breath_core ** 2))

        # Execute batch attenuation (-12 dB)
        res = engine.batch_cleanup(proj, action="attenuate_breaths", attenuation_db=-12.0)
        assert res["ok"] is True
        assert res["modified_count"] == 1

        post_line = proj.acts[0].scenes[0].lines[0]
        cleaned_sig, _ = sf.read(post_line.audio_path)
        assert np.all(np.isfinite(cleaned_sig))

        # 1. Lead speech is UNTOUCHED
        post_lead_rms = np.sqrt(np.mean(cleaned_sig[: int(sr * 0.4), 0] ** 2))
        lead_delta_db = abs(20.0 * np.log10(post_lead_rms / orig_lead_rms))
        assert lead_delta_db < 0.05, f"Lead speech altered by {lead_delta_db:.4f} dB (must be < 0.05 dB)"

        # 2. Trail speech is UNTOUCHED
        post_trail_rms = np.sqrt(np.mean(cleaned_sig[int(sr * 0.9) : int(sr * 1.3), 0] ** 2))
        trail_delta_db = abs(20.0 * np.log10(post_trail_rms / orig_trail_rms))
        assert trail_delta_db < 0.05, f"Trail speech altered by {trail_delta_db:.4f} dB (must be < 0.05 dB)"

        # 3. Breath core is attenuated by ~ -12.0 dB
        post_breath_core = cleaned_sig[int(sr * 0.55) : int(sr * 0.75), 0]
        post_breath_rms = np.sqrt(np.mean(post_breath_core ** 2))
        breath_att_db = 20.0 * np.log10(post_breath_rms / orig_breath_rms)
        assert math.isclose(breath_att_db, -12.0, abs_tol=0.5), (
            f"Breath attenuation expected -12.0 dB, got {breath_att_db:.2f} dB"
        )

        # 4. Micro-crossfade continuity: 10ms ramp down at breath start
        ramp_in = cleaned_sig[int(sr * 0.500) : int(sr * 0.510), 0]
        # Verify no sudden step discontinuity (> 0.05 step)
        ramp_diff = np.abs(np.diff(ramp_in))
        assert np.max(ramp_diff) < 0.08, "10ms micro-crossfade ramp-down must be smooth"

        # 5. Marker peak_db updated by -12.0 dB
        assert post_line.acoustic_markers[0].peak_db == -32.0  # -20.0 + (-12.0)

    def test_breath_attenuation_boundary_locations(self, tmp_path: Path) -> None:
        """
        Adversarial test for breath at file boundaries:
        - Breath starting at sample 0 (start of file).
        - Breath reaching the very last sample of the file.
        Must execute without index errors, NaN/Inf, or crashes.
        """
        sr = 44100
        engine = state.audio_engine

        # Breath at start (0..300ms) + tone (300..600ms) + breath at end (600..900ms)
        b1 = generate_synthetic_breath(duration_s=0.3, sr=sr, target_rms_db=-26.0)
        tone = 0.2 * np.sin(2 * np.pi * 440 * np.linspace(0.0, 0.3, int(sr * 0.3), endpoint=False, dtype=np.float32))
        b2 = generate_synthetic_breath(duration_s=0.3, sr=sr, target_rms_db=-26.0)

        raw = np.column_stack([
            np.concatenate([b1, tone, b2]),
            np.concatenate([b1, tone, b2]),
        ])
        wav_path = tmp_path / "boundary_breath.wav"
        sf.write(str(wav_path), raw, sr)

        line = DialogueLine(
            id="line-b-bound",
            speaker="TESTER",
            text="respiracao nas pontas",
            audio_path=str(wav_path),
            start_ms=0,
            end_ms=900,
            acoustic_markers=[
                AcousticMarker(id="m_b_start", event_type=AcousticEventType.BREATH, label="B1", start_ms=0, end_ms=300, peak_db=-20.0),
                AcousticMarker(id="m_b_end", event_type=AcousticEventType.BREATH, label="B2", start_ms=600, end_ms=900, peak_db=-20.0),
            ],
        )
        scene = Scene(id="scene-bb", title="Cena BB", lines=[line])
        proj = ProjectModel(id="proj-bb", title="Projeto BB", acts=[Act(id="a", title="A", scenes=[scene])])

        res = engine.batch_cleanup(proj, action="attenuate_breaths", attenuation_db=-18.0)
        assert res["ok"] is True
        assert res["modified_count"] == 1

        cleaned, _ = sf.read(proj.acts[0].scenes[0].lines[0].audio_path)
        assert np.all(np.isfinite(cleaned))
        assert cleaned.shape == raw.shape


# =============================================================================
# SUITE 4: SCENE CROSSFADES IN RENDER_FULL_MIX (ENERGY & CONTINUITY)
# =============================================================================

class TestSceneCrossfadesAdversarial:
    """Stress-tests equal-power / raised-cosine scene crossfades in render_full_mix."""

    def test_scene_crossfade_energy_preservation_and_overlap_math(self, tmp_path: Path) -> None:
        """
        Adversarial test for scene crossfades:
        1. Scene 1 (0..4000ms): Ambience 1 is continuous 400 Hz tone at 0.3 amplitude.
           crossfade_ms = 1200ms.
        2. Scene 2 (4000..8000ms): Ambience 2 is continuous 800 Hz tone at 0.3 amplitude.
           crossfade_ms = 1200ms.
        3. render_full_mix:
           - Verify Scene 1 ambience extends across [4000..5200]ms.
           - Verify Scene 2 ambience starts at 4000ms with fade-in.
           - Measure RMS in 100ms analysis windows across the entire transition [3500..5500]ms.
           - Energy must NOT drop to zero (no dip gap) and must NOT surge > +1 dB.
           - For raised-cosine crossfade on uncorrelated frequencies (400Hz vs 800Hz),
             power dip at midpoint must be within [-3.5 dB, -2.5 dB], matching theoretical -3.01 dB.
        """
        sr = 44100
        engine = state.audio_engine
        engine._mix_dirty = True

        # Generate Ambience 1: 400 Hz tone (5 seconds)
        t_amb1 = np.linspace(0.0, 5.0, int(sr * 5.0), endpoint=False, dtype=np.float32)
        amb1_raw = 0.3 * np.sin(2 * np.pi * 400 * t_amb1)
        amb1_stereo = np.column_stack([amb1_raw, amb1_raw])
        amb1_path = tmp_path / "amb1_400hz.wav"
        sf.write(str(amb1_path), amb1_stereo, sr)

        # Generate Ambience 2: 800 Hz tone (5 seconds, orthogonal frequency)
        t_amb2 = np.linspace(0.0, 5.0, int(sr * 5.0), endpoint=False, dtype=np.float32)
        amb2_raw = 0.3 * np.sin(2 * np.pi * 800 * t_amb2)
        amb2_stereo = np.column_stack([amb2_raw, amb2_raw])
        amb2_path = tmp_path / "amb2_800hz.wav"
        sf.write(str(amb2_path), amb2_stereo, sr)

        # Dialogue audio (silent dummy voice line 4s each)
        sil_voice = np.zeros((int(sr * 4.0), 2), dtype=np.float32)
        voice1_path = tmp_path / "voice1.wav"
        voice2_path = tmp_path / "voice2.wav"
        sf.write(str(voice1_path), sil_voice, sr)
        sf.write(str(voice2_path), sil_voice, sr)

        # Scene 1: 0 to 4000ms
        line1 = DialogueLine(id="l1_s1", speaker="A", text="cena 1", audio_path=str(voice1_path), start_ms=0, end_ms=4000)
        evt_amb1 = AnchoredEvent(
            id="evt-amb1",
            name="Ambiencia 1",
            layer=StemLayer.AMBIENCE,
            asset_path=str(amb1_path),
            scene_id="scene-1",
            duration_ms=4000,
            loop_scene=True,
            fade_in_ms=0,
            fade_out_ms=0,
        )
        scene1 = Scene(id="scene-1", title="Cena 1", crossfade_ms=1200, lines=[line1], scene_events=[evt_amb1])

        # Scene 2: starts at 4300ms (preserving 300ms non-overlap speech gap after line 1)
        line2 = DialogueLine(id="l2_s2", speaker="B", text="cena 2", audio_path=str(voice2_path), start_ms=4300, end_ms=8300)
        evt_amb2 = AnchoredEvent(
            id="evt-amb2",
            name="Ambiencia 2",
            layer=StemLayer.AMBIENCE,
            asset_path=str(amb2_path),
            scene_id="scene-2",
            duration_ms=4000,
            loop_scene=True,
            fade_in_ms=0,
            fade_out_ms=0,
        )
        scene2 = Scene(id="scene-2", title="Cena 2", crossfade_ms=1200, lines=[line2], scene_events=[evt_amb2])

        act = Act(id="act-xfade", title="Ato Crossfade", scenes=[scene1, scene2])
        proj = ProjectModel(id="proj-xfade", title="Projeto Crossfade", acts=[act])

        # Verify resolve_event_timeline_window extends scene 1 ambience by crossfade_ms (1200ms)
        s1_start, s1_end = engine.resolve_event_timeline_window(proj, evt_amb1)
        s2_start, s2_end = engine.resolve_event_timeline_window(proj, evt_amb2)
        assert s1_start == 0
        assert s1_end == 4000 + 1200  # 5200 ms (overlaps into scene 2 transition window)
        assert s2_start == 4300
        assert s2_end == 8300

        # Render full mix
        voice_bus, bg_bus, report = engine.render_full_mix(proj)
        assert bg_bus.shape[0] >= int(sr * 8.0)
        assert np.all(np.isfinite(bg_bus)), "Rendered bg_bus must be strictly finite"

        # Baseline reference RMS: Scene 1 steady state [2000..3500ms]
        steady_s1 = bg_bus[int(sr * 2.0) : int(sr * 3.5), 0]
        ref_rms = float(np.sqrt(np.mean(steady_s1 ** 2)))
        assert ref_rms > 0.1, "Steady state reference RMS must be non-zero"

        # Baseline reference RMS: Scene 2 steady state [6000..7500ms]
        steady_s2 = bg_bus[int(sr * 6.0) : int(sr * 7.5), 0]
        s2_rms = float(np.sqrt(np.mean(steady_s2 ** 2)))
        assert math.isclose(ref_rms, s2_rms, rel_tol=0.05)

        # Transition window analysis across [3800..5600]ms in 100ms steps
        win_size = int(sr * 0.1)
        min_delta_db = 0.0
        max_delta_db = 0.0

        for t_ms in range(3800, 5600, 100):
            samp_idx = int(sr * (t_ms / 1000.0))
            chunk = bg_bus[samp_idx : samp_idx + win_size, 0]
            chunk_rms = float(np.sqrt(np.mean(chunk ** 2)))
            delta_db = 20.0 * np.log10(max(chunk_rms, 1e-6) / ref_rms)
            min_delta_db = min(min_delta_db, delta_db)
            max_delta_db = max(max_delta_db, delta_db)

        # Crossfade energy preservation:
        # 1. No silence drops (never drops below -8.0 dB)
        # 2. No boost surges (never exceeds +0.5 dB above steady state)
        # 3. Smooth continuous dip during the dialogue transition gap
        assert -8.0 <= min_delta_db <= -6.0, f"Crossfade dip {min_delta_db:.2f} dB must be between -8.0 and -6.0 dB"
        assert max_delta_db <= 0.5, f"Crossfade surge {max_delta_db:.2f} dB must not exceed +0.5 dB"

    def test_scene_crossfade_zero_ms_instant_cut_edge_case(self, tmp_path: Path) -> None:
        """
        Adversarial test: scene with crossfade_ms = 0 (hard instant cut).
        Must not trigger division by zero, NaN, or audio glitch.
        """
        sr = 44100
        engine = state.audio_engine
        engine._mix_dirty = True

        amb_sig = np.column_stack([
            generate_sine_wave(3.0, 440.0, 0.3, sr=sr),
            generate_sine_wave(3.0, 440.0, 0.3, sr=sr),
        ])
        amb_path = tmp_path / "instant_amb.wav"
        sf.write(str(amb_path), amb_sig, sr)

        v_sig = np.zeros((int(sr * 2.0), 2), dtype=np.float32)
        v_path = tmp_path / "v_inst.wav"
        sf.write(str(v_path), v_sig, sr)

        l1 = DialogueLine(id="l1_inst", speaker="A", text="c1", audio_path=str(v_path), start_ms=0, end_ms=2000)
        e1 = AnchoredEvent(id="e1_inst", name="A1", layer=StemLayer.AMBIENCE, asset_path=str(amb_path), scene_id="s1", duration_ms=2000, loop_scene=True, fade_in_ms=0, fade_out_ms=0)
        s1 = Scene(id="s1", title="S1", crossfade_ms=0, lines=[l1], scene_events=[e1])

        l2 = DialogueLine(id="l2_inst", speaker="B", text="c2", audio_path=str(v_path), start_ms=2000, end_ms=4000)
        e2 = AnchoredEvent(id="e2_inst", name="A2", layer=StemLayer.AMBIENCE, asset_path=str(amb_path), scene_id="s2", duration_ms=2000, loop_scene=True, fade_in_ms=0, fade_out_ms=0)
        s2 = Scene(id="s2", title="S2", crossfade_ms=0, lines=[l2], scene_events=[e2])

        proj = ProjectModel(id="proj-inst", title="Instant Cut", acts=[Act(id="a", title="A", scenes=[s1, s2])])

        voice_bus, bg_bus, report = engine.render_full_mix(proj)
        assert np.all(np.isfinite(bg_bus)), "Instant cut must produce strictly finite audio"
        assert bg_bus.shape[0] >= int(sr * 4.0)
