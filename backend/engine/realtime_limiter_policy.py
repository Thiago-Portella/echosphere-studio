# Role: policy
"""Política pura do estágio Master leve em tempo real para reprodução interativa (< 2ms)."""

from __future__ import annotations

import math
import numpy as np

from backend.engine.true_peak_limiter_policy import coerce_stereo_f32


def apply_realtime_master_stage(
    stereo: np.ndarray,
    gain_db: float = 0.0,
    ceiling_dbtp: float = -1.0,
    mono_check: bool = False,
    sample_rate: int = 44100,
) -> np.ndarray:
    """Aplica ganho mestre, checagem mono opcional e limiter leve O(N) sem oversampling."""
    if stereo is None or np.asarray(stereo).size == 0:
        return np.zeros((0, 2), dtype=np.float32)
    clean, orig_ndim, _ = coerce_stereo_f32(stereo)
    n = clean.shape[0]
    if n == 0:
        return np.zeros((0,), dtype=np.float32) if orig_ndim == 1 else np.zeros((0, 2), dtype=np.float32)

    g_db = max(-24.0, min(12.0, float(gain_db if math.isfinite(gain_db) else 0.0)))
    ceil_db = max(-6.0, min(-0.1, float(ceiling_dbtp if math.isfinite(ceiling_dbtp) else -1.0)))
    ceil_lin = float(10.0 ** (ceil_db / 20.0))

    gain_lin = float(10.0 ** (g_db / 20.0))
    out = clean * gain_lin if abs(g_db) > 1e-4 else clean

    if bool(mono_check):
        mono = (0.5 * (out[:, 0] + out[:, 1])).astype(np.float32)
        out = np.column_stack([mono, mono]).astype(np.float32)

    peak = float(np.max(np.abs(out))) if out.size else 0.0
    soft_thresh = ceil_lin * 0.94
    if peak > soft_thresh:
        # Envelope rápido por sub-blocos de 64 amostras + soft-knee tanh acima de 94% do teto
        blk = 64
        n_blks = (n + blk - 1) // blk
        pad_n = n_blks * blk - n
        abs_blk = np.max(np.abs(out), axis=1)
        if pad_n > 0:
            abs_blk = np.pad(abs_blk, (0, pad_n), mode="constant")
        blk_peaks = np.max(abs_blk.reshape(n_blks, blk), axis=1)
        blk_gains = np.where(blk_peaks > soft_thresh, soft_thresh / np.maximum(blk_peaks, 1e-7), 1.0).astype(np.float32)
        if n_blks >= 3:
            kernel = np.array([0.25, 0.50, 0.25], dtype=np.float32)
            blk_gains = np.convolve(np.pad(blk_gains, 1, mode="edge"), kernel, mode="valid")[:n_blks]
        sample_gains = np.repeat(blk_gains, blk)[:n]
        scaled = out * sample_gains[:, None]

        # Soft-clipper tanh residual na faixa [soft_thresh, ceil_lin] garantindo teto rígido
        abs_s = np.abs(scaled)
        over = abs_s > soft_thresh
        if np.any(over):
            margin = max(1e-5, ceil_lin - soft_thresh)
            limited = scaled.copy()
            excess = (abs_s[over] - soft_thresh) / margin
            limited[over] = np.sign(scaled[over]) * (soft_thresh + margin * np.tanh(excess))
            out = limited
        else:
            out = scaled

    final_out = np.clip(np.nan_to_num(out, copy=False, nan=0.0, posinf=ceil_lin, neginf=-ceil_lin), -ceil_lin, ceil_lin).astype(np.float32)
    if orig_ndim == 1:
        return (0.5 * (final_out[:, 0] + final_out[:, 1])).astype(np.float32)
    return final_out
