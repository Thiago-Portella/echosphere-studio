# Role: policy
"""Política pura de sanitização finita, busca de Zero-Crossing e ponto de sincronia."""

from __future__ import annotations

import math
from typing import Any, Tuple
import numpy as np

from backend.engine.true_peak_limiter_policy import coerce_stereo_f32


def sanitize_sample_rate(sr: Any, default: int = 44100) -> int:
    """Normaliza taxa de amostragem para inteiro positivo finito seguro."""
    safe_default = default if isinstance(default, int) and not isinstance(default, bool) and default > 0 else 44100
    if sr is None or isinstance(sr, bool):
        return safe_default
    try:
        val = float(sr)
    except (TypeError, ValueError):
        return safe_default
    if not math.isfinite(val) or val <= 0.0:
        return safe_default
    sr_int = int(round(val))
    return sr_int if sr_int > 0 else safe_default


def sanitize_finite_audio(audio: np.ndarray, dtype: Any = np.float32) -> np.ndarray:
    """Converte buffer para o dtype alvo substituindo valores não-finitos."""
    arr = np.asarray(audio, dtype=dtype)
    return np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=-1.0)


def find_nearest_zero_crossing_for_sr(
    audio: np.ndarray,
    target_sample: int,
    sr: int,
    search_window_ms: int = 15,
) -> int:
    """Localiza o cruzamento por zero mais próximo do alvo dentro da janela informada."""
    if audio is None or np.asarray(audio).size == 0:
        return 0
    safe_sr = sanitize_sample_rate(sr)
    stereo, _, _ = coerce_stereo_f32(audio)
    mono = 0.5 * (stereo[:, 0] + stereo[:, 1])
    n = mono.shape[0]
    if n == 0:
        return 0
    target_sample = max(0, min(n - 1, target_sample))
    radius = max(1, int(safe_sr * search_window_ms / 1000.0))
    start = max(0, target_sample - radius)
    end = min(n - 1, target_sample + radius)
    segment = mono[start : end + 1]
    if segment.size < 2:
        return target_sample

    signs = np.sign(segment)
    zero_crossings = np.where(np.diff(signs) != 0)[0]
    if zero_crossings.size > 0:
        candidates = start + zero_crossings
        best_idx = int(candidates[np.argmin(np.abs(candidates - target_sample))])
        return best_idx

    return int(start + np.argmin(np.abs(segment)))


def detect_sync_point_ms(audio: np.ndarray, sr: int = 44100) -> Tuple[int, float, float]:
    """Detecta o milissegundo do pico principal (Sync Point), Peak dBFS e RMS dBFS."""
    if audio is None or np.asarray(audio).size == 0:
        return 0, -96.0, -96.0

    safe_sr = sanitize_sample_rate(sr)
    stereo, _, _ = coerce_stereo_f32(audio)
    mono = 0.5 * (stereo[:, 0] + stereo[:, 1])
    abs_sig = np.abs(mono)
    peak_idx = int(np.argmax(abs_sig))
    peak_val = float(abs_sig[peak_idx])
    rms_val = float(np.sqrt(np.mean(mono ** 2)))

    peak_db = 20.0 * math.log10(max(peak_val, 1e-6))
    rms_db = 20.0 * math.log10(max(rms_val, 1e-6))
    sync_point_ms = int((peak_idx / float(safe_sr)) * 1000.0)
    return sync_point_ms, round(peak_db, 2), round(rms_db, 2)
