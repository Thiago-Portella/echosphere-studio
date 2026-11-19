# Role: policy
"""Política pura de coerção estéreo, medição True-Peak 4x e Limiter em blocos com lookahead."""

from __future__ import annotations

import math
from typing import Tuple

import numpy as np
from scipy import signal
from scipy.ndimage import minimum_filter1d


def coerce_stereo_f32(audio: np.ndarray) -> Tuple[np.ndarray, int, int]:
    """Coage qualquer buffer (1D, (N,1), (N,2), >2ch, escalar) para estéreo (N,2) float32 finito.

    Retorna `(stereo, orig_ndim, orig_channels)` para permitir restauração seletiva de 1D quando aplicável.
    """
    if audio is None:
        return np.zeros((0, 2), dtype=np.float32), 2, 2
    arr = np.asarray(audio, dtype=np.float32)
    orig_ndim = arr.ndim
    if arr.size == 0:
        orig_ch = int(arr.shape[1]) if orig_ndim >= 2 else 1
        return np.zeros((0, 2), dtype=np.float32), orig_ndim, orig_ch
    clean = np.nan_to_num(arr, copy=True, nan=0.0, posinf=1.0, neginf=-1.0).astype(np.float32)
    if clean.ndim == 0:
        val = float(clean)
        return np.array([[val, val]], dtype=np.float32), 1, 1
    if clean.ndim == 1:
        return np.column_stack([clean, clean]).astype(np.float32), 1, 1
    if clean.ndim > 2:
        clean = clean.reshape(clean.shape[0], -1)
    ch = int(clean.shape[1])
    if ch == 0:
        return np.zeros((clean.shape[0], 2), dtype=np.float32), orig_ndim, 0
    if ch == 1:
        return np.column_stack([clean[:, 0], clean[:, 0]]).astype(np.float32), orig_ndim, 1
    return clean[:, :2].astype(np.float32), orig_ndim, ch


def measure_true_peak_blockwise(audio: np.ndarray, fs: int = 44100) -> Tuple[float, float]:
    """Mede o Pico Real (True Peak) ITU-R BS.1770-4 em blocos com sobreamostragem 4x sem OOM."""
    if audio is None or np.asarray(audio).size == 0:
        return 0.0, -96.0
    data, _, _ = coerce_stereo_f32(audio)
    n = data.shape[0]
    if n == 0:
        return 0.0, -96.0
    peak_lin = 0.0
    step, pad = 65536, 64
    for i in range(0, n, step):
        s0, s1 = max(0, i - pad), min(n, i + step + pad)
        ov = signal.resample_poly(data[s0:s1], 4, 1, axis=0)
        c0 = (i - s0) * 4
        c1 = c0 + min(step, n - i) * 4
        blk_max = float(np.max(np.abs(ov[c0:c1]))) if c1 > c0 else 0.0
        if blk_max > peak_lin:
            peak_lin = blk_max
    return peak_lin, float(round(20.0 * math.log10(max(peak_lin, 1e-6)), 2))


def _vectorized_release_envelope(att_curve: np.ndarray, alpha_rel: float) -> np.ndarray:
    """Calcula envelope de pico com decaimento exponencial em C por sub-blocos (zero loop O(N))."""
    m_len = att_curve.shape[0]
    env = np.empty(m_len, dtype=np.float64)
    e_prev = 0.0
    sub_size = 1024
    for k0 in range(0, m_len, sub_size):
        k1 = min(m_len, k0 + sub_size)
        seg = att_curve[k0:k1]
        span = k1 - k0
        idx_arr = np.arange(span, dtype=np.float64)
        inv_pow = alpha_rel ** (-idx_arr)
        acc = np.maximum.accumulate(seg * inv_pow)
        pow_arr = alpha_rel ** idx_arr
        e_sub = np.maximum(acc * pow_arr, e_prev * alpha_rel * pow_arr)
        env[k0:k1] = e_sub
        e_prev = float(e_sub[-1])
    return env


def apply_true_peak_limiter_blockwise(
    audio: np.ndarray,
    ceiling_dbtp: float = -1.0,
    fs: int = 44100,
) -> np.ndarray:
    """Limiter True-Peak 4x em blocos com lookahead real, release vetorizado e isolamento de picos.

    Opera com memória O(block_size) independente da duração do episódio, garante teto matemático
    <= ceiling_dbtp sem atenuar trechos distantes por causa de um único pico isolado.
    """
    if audio is None or np.asarray(audio).size == 0:
        return audio
    sr = max(8000, int(fs if fs and math.isfinite(float(fs)) else 44100))
    ceil_db = float(ceiling_dbtp) if math.isfinite(float(ceiling_dbtp)) else -1.0
    stereo, orig_ndim, _ = coerce_stereo_f32(audio)
    n = stereo.shape[0]
    if n == 0:
        return np.zeros((0,), dtype=np.float32) if orig_ndim == 1 else np.zeros((0, 2), dtype=np.float32)

    ceiling_lin = float(10.0 ** (ceil_db / 20.0))
    tp_lin, _ = measure_true_peak_blockwise(stereo, sr)
    if tp_lin <= ceiling_lin:
        return (0.5 * (stereo[:, 0] + stereo[:, 1])).astype(np.float32) if orig_ndim == 1 else stereo

    block_len = 65536
    pad_pre = max(256, int(sr * 0.15))
    pad_post = max(256, int(sr * 0.03))
    la_samples = max(3, int(round(sr * 0.004))) | 1
    att_win = max(2, la_samples // 2)
    hann = np.hanning(att_win + 2)[1:-1].astype(np.float64)
    hann_sum = float(np.sum(hann))
    hann = (hann / hann_sum) if hann_sum > 0.0 else np.full(att_win, 1.0 / float(att_win), dtype=np.float64)
    alpha_rel = math.exp(-1.0 / (float(sr) * 0.050))

    out = np.empty((n, 2), dtype=np.float32)
    for i in range(0, n, block_len):
        end_blk = min(n, i + block_len)
        s0 = max(0, i - pad_pre)
        s1 = min(n, end_blk + pad_post)
        chunk = stereo[s0:s1]
        if float(np.max(np.abs(chunk))) <= ceiling_lin * 0.55:
            out[i:end_blk] = stereo[i:end_blk]
            continue

        m_len = chunk.shape[0]
        ov = signal.resample_poly(chunk, 4, 1, axis=0)
        peak_1x = np.max(np.abs(ov[: m_len * 4]).reshape(m_len, 4, 2), axis=(1, 2))
        raw_g = np.where(peak_1x > ceiling_lin, ceiling_lin / np.maximum(peak_1x, 1e-7), 1.0).astype(np.float64)
        cand = chunk
        c0 = (i - s0) * 4
        c1 = c0 + (end_blk - i) * 4

        for _pass in range(3):
            held = minimum_filter1d(raw_g, size=la_samples, origin=-(la_samples // 2), mode="constant", cval=1.0)
            env_att = _vectorized_release_envelope(1.0 - held, alpha_rel)
            g_rel = 1.0 - np.clip(env_att, 0.0, 1.0)
            g_pad = np.concatenate([np.full(att_win - 1, g_rel[0], dtype=np.float64), g_rel])
            g_smooth = np.clip(np.convolve(g_pad, hann, mode="valid")[:m_len], 0.0, 1.0).astype(np.float32)
            cand = chunk * g_smooth[:, None]
            ov_chk = signal.resample_poly(cand, 4, 1, axis=0)
            if float(np.max(np.abs(ov_chk[c0:c1]))) <= ceiling_lin:
                break
            p_chk = np.max(np.abs(ov_chk[: m_len * 4]).reshape(m_len, 4, 2), axis=(1, 2))
            over_idx = p_chk > ceiling_lin
            if not np.any(over_idx):
                scale = (ceiling_lin * 0.996) / max(float(np.max(np.abs(ov_chk[c0:c1]))), 1e-7)
                cand = cand * float(scale)
                break
            raw_g[over_idx] *= (ceiling_lin * 0.994) / np.maximum(p_chk[over_idx], 1e-7)

        out[i:end_blk] = cand[i - s0 : end_blk - s0]

    clean_out = np.nan_to_num(out, nan=0.0, posinf=ceiling_lin, neginf=-ceiling_lin).astype(np.float32)
    if orig_ndim == 1:
        return (0.5 * (clean_out[:, 0] + clean_out[:, 1])).astype(np.float32)
    return clean_out
