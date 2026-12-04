# Role: policy
"""Política pura de saúde de mixagem, sonda de compressão e solo de banda de EQ."""

from __future__ import annotations

import math
from typing import Any, Dict
import numpy as np
from scipy import signal

from backend.engine.dsp.loudness_lufs_policy import (
    measure_integrated_lufs_for_sr,
    measure_true_peak_for_sr,
)
from backend.engine.dsp.zero_crossing_policy import sanitize_sample_rate
from backend.engine.true_peak_limiter_policy import coerce_stereo_f32


def measure_mix_health_for_sr(
    voice_bus: np.ndarray,
    bg_bus: np.ndarray,
    sr: int,
) -> Dict[str, Any]:
    """Gera o Resumo Falado de Mixagem (LUFS, True Peak dBTP e Mascaramento Vocal)."""
    safe_sr = sanitize_sample_rate(sr)
    v_st, _, _ = coerce_stereo_f32(voice_bus)
    b_st, _, _ = coerce_stereo_f32(bg_bus)
    n_m = max(v_st.shape[0], b_st.shape[0])
    if n_m == 0:
        return {
            "integrated_lufs": -70.0,
            "true_peak_db": -70.0,
            "headroom_db": 70.0,
            "voice_masking_percent": 0.0,
            "status_spoken": "Silêncio total na mixagem.",
        }
    if v_st.shape[0] < n_m:
        v_st = np.pad(v_st, ((0, n_m - v_st.shape[0]), (0, 0)))
    if b_st.shape[0] < n_m:
        b_st = np.pad(b_st, ((0, n_m - b_st.shape[0]), (0, 0)))
    voice_bus, bg_bus = v_st, b_st
    master = voice_bus + bg_bus

    lufs = measure_integrated_lufs_for_sr(master, safe_sr, safe_sr)
    _, peak_db = measure_true_peak_for_sr(master, safe_sr, safe_sr)
    headroom_db = round(-peak_db, 1)

    nyq = safe_sr * 0.5
    bp_high = min(3500.0, nyq * 0.92)
    bp_low = min(300.0, bp_high * 0.25)
    if bp_low <= 0.0 or bp_low >= bp_high:
        bp_low = bp_high * 0.25
    sos = signal.butter(2, [bp_low, bp_high], btype="bandpass", fs=safe_sr, output="sos")
    v_mono = np.mean(voice_bus, axis=1) if voice_bus.ndim > 1 else voice_bus
    b_mono = np.mean(bg_bus, axis=1) if bg_bus.ndim > 1 else bg_bus

    v_mid_rms = float(np.sqrt(np.mean(signal.sosfilt(sos, v_mono) ** 2))) + 1e-6
    b_mid_rms = float(np.sqrt(np.mean(signal.sosfilt(sos, b_mono) ** 2)))

    masking_ratio = min(100.0, round((b_mid_rms / (v_mid_rms + b_mid_rms)) * 100.0, 1))
    clip_warning = "Atenção: risco de distorção no pico!" if peak_db > -0.5 else "Margem de pico segura."
    mask_warning = (
        f"Atenção: Música e efeitos ocupam {masking_ratio:.0f}% da faixa de frequência da voz."
        if masking_ratio > 38.0
        else f"Clareza vocal excelente (mascaramento de apenas {masking_ratio:.0f}%)."
    )

    spoken = (
        f"Resumo de Mixagem: Volume integrado em {lufs} LUFS. "
        f"Pico máximo em {peak_db} dBTP ({clip_warning}) "
        f"{mask_warning}"
    )
    return {
        "integrated_lufs": lufs,
        "true_peak_db": peak_db,
        "headroom_db": headroom_db,
        "voice_masking_percent": masking_ratio,
        "status_spoken": spoken,
    }


def synthesize_gain_reduction_probe_for_sr(
    gain_reduction_db_curve: np.ndarray,
    sr: int,
    duration_ms: int = 600,
) -> np.ndarray:
    """Sonifica a atuação do compressor via tom senoidal modulado pela redução média."""
    safe_sr = max(8000, sanitize_sample_rate(sr))
    safe_dur_ms = max(0.0, float(duration_ms)) if duration_ms is not None and math.isfinite(float(duration_ms)) else 0.0
    n = max(0, int(safe_sr * (safe_dur_ms / 1000.0)))
    if n == 0:
        return np.zeros((0, 2), dtype=np.float32)
    t = np.linspace(0.0, safe_dur_ms / 1000.0, n, endpoint=False)
    if gain_reduction_db_curve is None:
        avg_gr = 3.0
    else:
        curve_arr = np.nan_to_num(
            np.asarray(gain_reduction_db_curve, dtype=np.float64),
            nan=0.0,
            posinf=0.0,
            neginf=0.0,
        )
        avg_gr = float(np.mean(np.abs(curve_arr))) if curve_arr.size > 0 else 3.0
    freq = max(180.0, 520.0 - min(avg_gr, 20.0) * 25.0)
    tone = 0.25 * np.sin(2 * np.pi * freq * t) * np.exp(-t * 2.5)
    return np.column_stack([tone, tone]).astype(np.float32)


def apply_eq_band_solo_for_sr(
    audio: np.ndarray,
    center_hz: float,
    sr: int,
    q: float = 3.0,
) -> np.ndarray:
    """Isola a faixa de frequência selecionada no EQ para varredura de ressonância."""
    if audio is None or np.asarray(audio).size == 0:
        return audio
    safe_sr = sanitize_sample_rate(sr)
    stereo, orig_ndim, _ = coerce_stereo_f32(audio)
    nyq = safe_sr * 0.5
    raw_center = float(center_hz) if center_hz is not None and math.isfinite(float(center_hz)) else 1000.0
    raw_q = float(q) if q is not None and math.isfinite(float(q)) else 3.0
    safe_center = max(min(40.0, nyq * 0.25), min(safe_sr * 0.45, raw_center))
    bw = max(min(20.0, nyq * 0.15), safe_center / max(0.5, raw_q))
    high = min(safe_sr * 0.48, safe_center + bw / 2.0)
    low = max(min(20.0, high * 0.25), min(high * 0.85, safe_center - bw / 2.0))
    if low <= 0.0 or low >= high:
        low = high * 0.25
    sos = signal.butter(2, [low, high], btype="bandpass", fs=safe_sr, output="sos")
    filtered = np.column_stack([signal.sosfilt(sos, stereo[:, 0]), signal.sosfilt(sos, stereo[:, 1])]).astype(np.float32)
    if orig_ndim == 1:
        return (0.5 * (filtered[:, 0] + filtered[:, 1])).astype(np.float32)
    return filtered
