# Role: policy
"""Políticas puras de DSP para atenuação de respirações, corte de pausas e Clip Gain cirúrgico."""

import math
from typing import List, Tuple
import numpy as np

from backend.engine.audio.waveform_splice_policy import (
    bounded_sample_rate,
    ensure_finite_stereo_f32,
    sanitize_sample_index,
)
from backend.engine.dsp.zero_crossing_policy import find_nearest_zero_crossing_for_sr


def _finite_scalar(val: float, default: float) -> float:
    if val is None or isinstance(val, bool):
        return default
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def attenuate_breath_markers(
    audio: np.ndarray,
    breath_windows_ms: List[Tuple[int, int]],
    attenuation_db: float,
    sr: int,
) -> Tuple[np.ndarray, bool]:
    """Atenua intervalos de respiração em dB com micro-crossfade linear de 10ms nas bordas."""
    out = ensure_finite_stereo_f32(audio).copy()
    safe_sr = bounded_sample_rate(sr)
    if not breath_windows_ms or out.shape[0] < 4:
        return out, False
    safe_db = max(-96.0, min(24.0, _finite_scalar(attenuation_db, -12.0)))
    gain_lin = float(10.0 ** (safe_db / 20.0))
    fade_len = max(8, int(safe_sr * 0.010))
    modified = False
    for start_ms, end_ms in breath_windows_ms:
        s_ms = max(0.0, min(86400000.0, _finite_scalar(start_ms, 0.0)))
        e_ms = max(s_ms, min(86400000.0, _finite_scalar(end_ms, s_ms)))
        s_samp = sanitize_sample_index(safe_sr * (s_ms / 1000.0), max_index=out.shape[0] - 1, default=0)
        e_samp = max(s_samp + 1, sanitize_sample_index(safe_sr * (e_ms / 1000.0), max_index=out.shape[0], default=s_samp + 1))
        dur_samp = e_samp - s_samp
        if dur_samp < 4:
            continue
        f_in = min(fade_len, dur_samp // 2)
        f_out = min(fade_len, dur_samp // 2)
        if f_in > 0:
            out[s_samp : s_samp + f_in] *= np.linspace(1.0, gain_lin, f_in, dtype=np.float32)[:, None]
        if s_samp + f_in < e_samp - f_out:
            out[s_samp + f_in : e_samp - f_out] *= gain_lin
        if f_out > 0:
            out[e_samp - f_out : e_samp] *= np.linspace(gain_lin, 1.0, f_out, dtype=np.float32)[:, None]
        modified = True
    clean_out = np.ascontiguousarray(
        np.nan_to_num(out, copy=False, nan=0.0, posinf=1.0, neginf=-1.0),
        dtype=np.float32,
    )
    return clean_out, modified


def trim_pause_segment_zero_crossing(
    audio: np.ndarray,
    cut_s_ms: int,
    cut_e_ms: int,
    sr: int,
) -> Tuple[np.ndarray, int]:
    """Recorta excesso de pausa no cruzamento por zero com crossfade de 10ms."""
    stereo = ensure_finite_stereo_f32(audio)
    safe_sr = bounded_sample_rate(sr)
    if stereo.shape[0] < 4:
        return stereo, 0
    s_ms = max(0.0, min(86400000.0, _finite_scalar(cut_s_ms, 0.0)))
    e_ms = max(s_ms, min(86400000.0, _finite_scalar(cut_e_ms, s_ms)))
    s_target = sanitize_sample_index(safe_sr * (s_ms / 1000.0), max_index=stereo.shape[0] - 1, default=0)
    e_target = sanitize_sample_index(safe_sr * (e_ms / 1000.0), max_index=stereo.shape[0], default=s_target)
    s_zc = find_nearest_zero_crossing_for_sr(stereo, s_target, safe_sr, search_window_ms=10)
    e_zc = find_nearest_zero_crossing_for_sr(stereo, e_target, safe_sr, search_window_ms=10)
    if not (e_zc > s_zc and e_zc < stereo.shape[0]):
        return stereo, 0
    pre, post = stereo[:s_zc], stereo[e_zc:]
    m_len = min(int(safe_sr * 0.010), min(pre.shape[0], post.shape[0]))
    if m_len > 0:
        xf_out = np.linspace(1.0, 0.0, m_len, dtype=np.float32)[:, None]
        xf_in = np.linspace(0.0, 1.0, m_len, dtype=np.float32)[:, None]
        spliced = np.vstack([pre[:-m_len], pre[-m_len:] * xf_out + post[:m_len] * xf_in, post[m_len:]])
    else:
        spliced = np.vstack([pre, post])
    actual_cut_ms = int(((stereo.shape[0] - spliced.shape[0]) / float(safe_sr)) * 1000.0)
    if actual_cut_ms <= 0:
        return stereo, 0
    clean_spliced = np.ascontiguousarray(
        np.nan_to_num(spliced, copy=False, nan=0.0, posinf=1.0, neginf=-1.0),
        dtype=np.float32,
    )
    return clean_spliced, actual_cut_ms


def compute_clip_gain_slice(
    raw_sig: np.ndarray,
    rel_s_ms: int,
    rel_e_ms: int,
    sr: int,
) -> Tuple[int, int, int]:
    """Resolve amostras `[s_zc, e_zc]` em cruzamento por zero e comprimento da rampa cosseno de 10ms."""
    stereo = ensure_finite_stereo_f32(raw_sig)
    safe_sr = bounded_sample_rate(sr)
    n_len = stereo.shape[0]
    if n_len == 0:
        return 0, 0, 0
    s_ms = max(0.0, min(86400000.0, _finite_scalar(rel_s_ms, 0.0)))
    e_ms = max(s_ms, min(86400000.0, _finite_scalar(rel_e_ms, s_ms)))
    s_target = sanitize_sample_index(safe_sr * (s_ms / 1000.0), max_index=n_len - 1, default=0)
    e_target = max(s_target + 1, sanitize_sample_index(safe_sr * (e_ms / 1000.0), max_index=n_len, default=s_target + 1))
    s_zc = max(0, min(n_len - 1, find_nearest_zero_crossing_for_sr(stereo, s_target, safe_sr, search_window_ms=15)))
    e_zc = max(s_zc + 1, min(n_len, find_nearest_zero_crossing_for_sr(stereo, e_target, safe_sr, search_window_ms=15)))
    seg_len = e_zc - s_zc
    fade_len = min(max(8, int(safe_sr * 0.010)), seg_len // 2) if seg_len >= 4 else 0
    return s_zc, e_zc, fade_len


def apply_clip_gain_to_buffer(
    raw_sig: np.ndarray,
    rel_s_ms: int,
    rel_e_ms: int,
    gain_lin: float,
    sr: int,
) -> np.ndarray:
    """Aplica envelope de ganho suave com rampa cosseno de 10ms nas bordas em cruzamento por zero."""
    out = ensure_finite_stereo_f32(raw_sig).copy()
    safe_sr = bounded_sample_rate(sr)
    if out.shape[0] < 16:
        return out
    safe_gain = max(0.0, min(64.0, _finite_scalar(gain_lin, 1.0)))
    s_zc, e_zc, fade_len = compute_clip_gain_slice(out, rel_s_ms, rel_e_ms, safe_sr)
    if e_zc - s_zc < 4:
        return out
    if fade_len > 0:
        t_ramp = np.linspace(0.0, np.pi, fade_len, dtype=np.float32)
        cos_01 = 0.5 * (1.0 - np.cos(t_ramp))
        ramp_in = (1.0 + (safe_gain - 1.0) * cos_01)[:, None]
        ramp_out = (safe_gain + (1.0 - safe_gain) * cos_01)[:, None]
        out[s_zc : s_zc + fade_len] *= ramp_in
        if s_zc + fade_len < e_zc - fade_len:
            out[s_zc + fade_len : e_zc - fade_len] *= safe_gain
        out[e_zc - fade_len : e_zc] *= ramp_out
    else:
        out[s_zc:e_zc] *= safe_gain
    return np.ascontiguousarray(
        np.clip(np.nan_to_num(out, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98),
        dtype=np.float32,
    )
