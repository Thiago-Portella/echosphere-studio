# Role: policy
"""Política pura de medição LUFS ITU-R BS.1770-4, True Peak e normalização."""

from __future__ import annotations

import math
from typing import Optional, Tuple
import numpy as np
from scipy import signal

from backend.engine.dsp.zero_crossing_policy import sanitize_finite_audio, sanitize_sample_rate


def _resolve_sr(sr_default: int, fs: Optional[int]) -> int:
    fallback = sanitize_sample_rate(sr_default)
    return sanitize_sample_rate(fs, default=fallback) if fs is not None else fallback


def get_k_weighting_filters_for_sr(
    sr_default: int, fs: Optional[int] = None
) -> Tuple[Tuple[np.ndarray, np.ndarray], Tuple[np.ndarray, np.ndarray]]:
    """Retorna coeficientes de filtros K-weighting (High-Shelf + RLB) para o sample rate."""
    sr = float(_resolve_sr(sr_default, fs))
    b_d = np.array([1.53512485958697, -2.69169618940638, 1.19839281085285], dtype=np.float64)
    a_d = np.array([1.0, -1.69065929318241, 0.73248077421585], dtype=np.float64)
    k_ref = 2.0 * 48000.0
    num_s0 = b_d[0] + b_d[1] + b_d[2]
    num_s1 = 2.0 * (b_d[0] - b_d[2]) / k_ref
    num_s2 = (b_d[0] - b_d[1] + b_d[2]) / (k_ref ** 2)
    den_s0 = a_d[0] + a_d[1] + a_d[2]
    den_s1 = 2.0 * (a_d[0] - a_d[2]) / k_ref
    den_s2 = (a_d[0] - a_d[1] + a_d[2]) / (k_ref ** 2)
    kt = 2.0 * sr
    b_s = np.array([
        num_s0 + num_s1 * kt + num_s2 * (kt ** 2),
        2.0 * num_s0 - 2.0 * num_s2 * (kt ** 2),
        num_s0 - num_s1 * kt + num_s2 * (kt ** 2),
    ])
    a_s = np.array([
        den_s0 + den_s1 * kt + den_s2 * (kt ** 2),
        2.0 * den_s0 - 2.0 * den_s2 * (kt ** 2),
        den_s0 - den_s1 * kt + den_s2 * (kt ** 2),
    ])
    b_s /= a_s[0]
    a_s /= a_s[0]

    b_d2 = np.array([1.0, -2.0, 1.0], dtype=np.float64)
    a_d2 = np.array([1.0, -1.99004745483398, 0.99007225036621], dtype=np.float64)
    num2_s0 = b_d2[0] + b_d2[1] + b_d2[2]
    num2_s1 = 2.0 * (b_d2[0] - b_d2[2]) / k_ref
    num2_s2 = (b_d2[0] - b_d2[1] + b_d2[2]) / (k_ref ** 2)
    den2_s0 = a_d2[0] + a_d2[1] + a_d2[2]
    den2_s1 = 2.0 * (a_d2[0] - a_d2[2]) / k_ref
    den2_s2 = (a_d2[0] - a_d2[1] + a_d2[2]) / (k_ref ** 2)
    b_hp = np.array([
        num2_s0 + num2_s1 * kt + num2_s2 * (kt ** 2),
        2.0 * num2_s0 - 2.0 * num2_s2 * (kt ** 2),
        num2_s0 - num2_s1 * kt + num2_s2 * (kt ** 2),
    ])
    a_hp = np.array([
        den2_s0 + den2_s1 * kt + den2_s2 * (kt ** 2),
        2.0 * den2_s0 - 2.0 * den2_s2 * (kt ** 2),
        den2_s0 - den2_s1 * kt + den2_s2 * (kt ** 2),
    ])
    b_hp /= a_hp[0]
    a_hp /= a_hp[0]
    return (b_s, a_s), (b_hp, a_hp)


def measure_integrated_lufs_for_sr(
    audio: np.ndarray, sr_default: int, fs: Optional[int] = None
) -> float:
    """Mede a Sonoridade Integrada segundo a norma ITU-R BS.1770-4."""
    sr = _resolve_sr(sr_default, fs)
    if audio is None or np.asarray(audio).size == 0:
        return -70.0
    data = sanitize_finite_audio(audio, dtype=np.float64)
    if data.ndim == 0:
        data = data.reshape(1, 1)
    elif data.ndim == 1:
        data = data[:, np.newaxis]
    elif data.ndim > 2:
        data = data.reshape(data.shape[0], -1)
    if data.shape[1] == 0:
        return -70.0
    if data.shape[1] > 2:
        data = data[:, :2]
    n_ch = data.shape[1]
    (b_s, a_s), (b_hp, a_hp) = get_k_weighting_filters_for_sr(sr, sr)
    filtered = np.zeros_like(data)
    for ch in range(n_ch):
        y = signal.lfilter(b_s, a_s, data[:, ch])
        filtered[:, ch] = signal.lfilter(b_hp, a_hp, y)

    block_size = max(1, int(round(0.400 * sr)))
    step_size = max(1, int(round(0.100 * sr)))
    n_samples = filtered.shape[0]
    if n_samples < block_size:
        pad = np.zeros((block_size - n_samples, n_ch), dtype=np.float64)
        filtered = np.vstack([filtered, pad])
        n_samples = block_size

    n_blocks = 1 + (n_samples - block_size) // step_size
    weights = [1.0, 1.0] if n_ch == 2 else [1.0] * n_ch
    block_powers = np.zeros(n_blocks, dtype=np.float64)
    for j in range(n_blocks):
        start = j * step_size
        block = filtered[start : start + block_size, :]
        p = 0.0
        for ch in range(n_ch):
            p += weights[ch] * np.mean(block[:, ch] ** 2)
        block_powers[j] = p

    block_l = -0.691 + 10.0 * np.log10(np.maximum(block_powers, 1e-12))
    idx_abs = np.where(block_l > -70.0)[0]
    if len(idx_abs) == 0:
        return -70.0

    mean_p_abs = float(np.mean(block_powers[idx_abs]))
    gamma_rel = -0.691 + 10.0 * np.log10(max(mean_p_abs, 1e-12)) - 10.0

    idx_rel = np.where((block_l > -70.0) & (block_l > gamma_rel))[0]
    if len(idx_rel) == 0:
        return -70.0

    mean_p_rel = float(np.mean(block_powers[idx_rel]))
    lufs = -0.691 + 10.0 * np.log10(max(mean_p_rel, 1e-12))
    return float(round(lufs, 1))


def measure_true_peak_for_sr(
    audio: np.ndarray, sr_default: int, fs: Optional[int] = None
) -> Tuple[float, float]:
    """Mede True Peak resolvendo a função exportada na fachada dsp_analyzer."""
    from backend.engine import dsp_analyzer as _dsp_facade

    return _dsp_facade.measure_true_peak_blockwise(audio, fs=_resolve_sr(sr_default, fs))


def apply_true_peak_limiter_for_sr(
    audio: np.ndarray, sr_default: int, ceiling_dbtp: float = -1.0, fs: Optional[int] = None
) -> np.ndarray:
    """Aplica limiter True-Peak resolvendo dinamicamente via fachada para preservar monkeypatch."""
    from backend.engine import dsp_analyzer as _dsp_facade

    return _dsp_facade.apply_true_peak_limiter_blockwise(
        audio, ceiling_dbtp=ceiling_dbtp, fs=_resolve_sr(sr_default, fs)
    )


def normalize_lufs_for_sr(
    audio: np.ndarray,
    sr_default: int,
    target_lufs: Optional[float] = -16.0,
    ceiling_dbtp: float = -1.0,
    fs: Optional[int] = None,
) -> Tuple[np.ndarray, float, float]:
    """Aplica ganho de normalização para o preset LUFS e limita via True-Peak Limiter."""
    sr = _resolve_sr(sr_default, fs)
    if audio is None:
        return np.zeros((0,), dtype=np.float32), 0.0, -70.0
    arr = np.asarray(audio, dtype=np.float32)
    if arr.size == 0:
        return np.zeros(arr.shape, dtype=np.float32), 0.0, -70.0
    data = sanitize_finite_audio(arr)
    ceil_val = float(ceiling_dbtp) if ceiling_dbtp is not None and math.isfinite(float(ceiling_dbtp)) else -1.0
    target_finite = target_lufs is not None and math.isfinite(float(target_lufs))
    if not target_finite or float(target_lufs) >= 0.0:
        limited = apply_true_peak_limiter_for_sr(data, sr_default, ceil_val, sr)
        final_lufs = measure_integrated_lufs_for_sr(limited, sr_default, sr)
        return limited, 0.0, final_lufs

    current_lufs = measure_integrated_lufs_for_sr(data, sr_default, sr)
    if current_lufs <= -69.5 or not math.isfinite(float(current_lufs)):
        return data.copy(), 0.0, float(current_lufs) if math.isfinite(float(current_lufs)) else -70.0
    gain_db = float(target_lufs) - float(current_lufs)
    if not math.isfinite(gain_db):
        return data.copy(), 0.0, float(current_lufs)
    gain_lin = float(10.0 ** (max(-120.0, min(120.0, gain_db)) / 20.0))
    amplified = sanitize_finite_audio(data * gain_lin)
    limited = apply_true_peak_limiter_for_sr(amplified, sr_default, ceil_val, sr)
    final_lufs = measure_integrated_lufs_for_sr(limited, sr_default, sr)
    return limited, round(gain_db, 2), final_lufs
