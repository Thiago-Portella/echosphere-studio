# Role: policy
"""Política pura de recorte cirúrgico por janela para eventos ancorados (zero processamento fora da janela)."""

from __future__ import annotations

import math
from typing import Optional, Tuple
import numpy as np

from backend.engine.loop_crossfade_policy import render_seamless_loop
from backend.engine.sfx_surgical_dsp_policy import _fade_curve_values, apply_surgical_sfx_transform
from backend.engine.true_peak_limiter_policy import coerce_stereo_f32


def _slice_modular_loop(
    src: np.ndarray,
    rel_start_samp: int,
    seg_len: int,
    sample_rate: int,
    loop_xfade_ms: int = 200,
) -> np.ndarray:
    """Extrai exatamente `[rel_start_samp, rel_start_samp + seg_len)` de um sinal repetido com crossfade equal-power."""
    src_len = src.shape[0]
    if seg_len <= 0 or src_len == 0:
        return np.zeros((0, 2), dtype=np.float32)
    if rel_start_samp >= 0 and rel_start_samp + seg_len <= src_len:
        return src[rel_start_samp : rel_start_samp + seg_len].copy()

    sr = max(8000, int(sample_rate))
    xf_samp = min(src_len // 4, max(0, int(round(sr * (max(0, int(loop_xfade_ms)) / 1000.0)))))
    step = src_len - xf_samp
    if xf_samp <= 1 or src_len < 8 or step <= 0:
        idx = (np.arange(rel_start_samp, rel_start_samp + seg_len, dtype=np.int64)) % src_len
        return src[idx].copy()

    t = np.linspace(0.0, 0.5 * np.pi, xf_samp, dtype=np.float32)
    fade_out = np.cos(t)[:, None]
    fade_in = np.sin(t)[:, None]

    win_end = rel_start_samp + seg_len
    out = np.zeros((seg_len, 2), dtype=np.float32)

    # Primeiro ciclo começa em 0; ciclos subsequentes começam em k * step
    k_min = max(0, (rel_start_samp - src_len) // step)
    k_max = max(0, (win_end - 1) // step)
    for k in range(k_min, k_max + 1):
        c_start = k * step
        c_end = c_start + src_len
        ov_s = max(rel_start_samp, c_start)
        ov_e = min(win_end, c_end)
        if ov_e <= ov_s:
            continue
        dst_s, dst_e = ov_s - rel_start_samp, ov_e - rel_start_samp
        src_s, src_e = ov_s - c_start, ov_e - c_start
        chunk = src[src_s:src_e].copy()

        if k > 0 and src_s < xf_samp:
            ov_in_end = min(src_e, xf_samp)
            len_in = ov_in_end - src_s
            if len_in > 0:
                chunk[:len_in] *= fade_in[src_s:ov_in_end]
        if src_e > step:
            tail_s = max(src_s, step)
            if src_e > tail_s:
                off_c = tail_s - src_s
                xf_s = tail_s - step
                xf_e = src_e - step
                chunk[off_c:] *= fade_out[xf_s:xf_e]

        out[dst_s:dst_e] += chunk

    return np.clip(np.nan_to_num(out, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98).astype(np.float32)


def extract_event_raw_window(
    raw_e: np.ndarray,
    sample_rate: int,
    ev_start_ms: int,
    ev_end_ms: int,
    win_start_ms: int,
    win_end_ms: int,
    loop_scene: bool = False,
    head_clip_ms: int = 0,
    trim_start_ms: int = 0,
    trim_end_ms: int = 0,
    reverse: bool = False,
    speed_ratio: float = 1.0,
    pitch_semitones: float = 0.0,
    loop_xfade_ms: int = 200,
) -> Tuple[np.ndarray, int, int]:
    """Recorta `[win_start_ms, win_end_ms)` do evento retornando `(seg_f32, rel_start_samp, ev_total_samp)`."""
    if raw_e is None or np.asarray(raw_e).size == 0:
        return np.zeros((0, 2), dtype=np.float32), 0, 0
    ov_start_ms = max(int(ev_start_ms), int(win_start_ms))
    ov_end_ms = min(int(ev_end_ms), int(win_end_ms))
    if ov_end_ms <= ov_start_ms:
        return np.zeros((0, 2), dtype=np.float32), 0, 0

    sr = max(8000, int(sample_rate))
    ev_total_samp = max(0, int(round(sr * ((int(ev_end_ms) - int(ev_start_ms)) / 1000.0))))
    rel_start_samp = max(0, int(round(sr * ((ov_start_ms - int(ev_start_ms)) / 1000.0))))
    seg_len = min(max(0, ev_total_samp - rel_start_samp), max(0, int(round(sr * ((ov_end_ms - ov_start_ms) / 1000.0)))))
    if seg_len <= 0 or ev_total_samp <= 0:
        return np.zeros((0, 2), dtype=np.float32), 0, 0

    has_surgical_dsp = bool(
        reverse
        or abs(float(speed_ratio or 1.0) - 1.0) > 1e-3
        or abs(float(pitch_semitones or 0.0)) > 0.05
    )
    if has_surgical_dsp:
        sig = apply_surgical_sfx_transform(
            raw_e, sample_rate=sr, trim_start_ms=int(trim_start_ms or 0),
            trim_end_ms=int(trim_end_ms or 0), reverse=bool(reverse),
            speed_ratio=float(speed_ratio or 1.0), pitch_semitones=float(pitch_semitones or 0.0),
            fade_in_ms=0, fade_out_ms=0,
        )
    else:
        sig, _, _ = coerce_stereo_f32(raw_e) if (not isinstance(raw_e, np.ndarray) or raw_e.ndim != 2 or raw_e.shape[1] != 2 or raw_e.dtype != np.float32) else (raw_e, 2, 2)
        t0_ms = max(0, int(trim_start_ms or 0))
        t1_ms = max(0, int(trim_end_ms or 0))
        if t0_ms > 0 or t1_ms > t0_ms:
            s0 = max(0, min(sig.shape[0] - 1, int(sr * (t0_ms / 1000.0)))) if sig.shape[0] > 0 else 0
            s1 = max(s0 + 1, min(sig.shape[0], int(sr * (t1_ms / 1000.0)))) if t1_ms > t0_ms else sig.shape[0]
            sig = sig[s0:s1]

    if head_clip_ms > 0 and sig.shape[0] > 0:
        clip_s = int(sr * (int(head_clip_ms) / 1000.0))
        sig = sig[clip_s:] if clip_s < sig.shape[0] else np.zeros((0, 2), dtype=np.float32)
    if sig.shape[0] == 0:
        return np.zeros((0, 2), dtype=np.float32), 0, 0

    if loop_scene and ev_total_samp > sig.shape[0]:
        seg = _slice_modular_loop(sig, rel_start_samp, seg_len, sr, loop_xfade_ms=loop_xfade_ms)
    else:
        avail_end = min(sig.shape[0], rel_start_samp + seg_len)
        if avail_end <= rel_start_samp:
            return np.zeros((0, 2), dtype=np.float32), 0, 0
        seg = np.ascontiguousarray(sig[rel_start_samp:avail_end], dtype=np.float32)
    return seg, rel_start_samp, ev_total_samp


def apply_window_edge_fades(
    seg: np.ndarray,
    sample_rate: int,
    rel_start_samp: int,
    ev_total_samp: int,
    fade_in_ms: int = 20,
    fade_out_ms: int = 80,
    fade_curve: str = "S_CURVE",
    scene_xfade_ms: int = 0,
    apply_scene_out_xfade: bool = False,
    is_bg_layer: bool = False,
) -> np.ndarray:
    """Aplica fades de borda e crossfade de cena somente nas amostras que tocam o início ou o fim do evento."""
    if seg is None or seg.shape[0] == 0:
        return np.zeros((0, 2), dtype=np.float32)
    out = seg.copy() if not seg.flags.writeable else seg
    n = out.shape[0]
    sr = max(8000, int(sample_rate))
    e_len = max(ev_total_samp, rel_start_samp + n)

    fi = min(e_len // 2, max(0, int(sr * (max(0, int(fade_in_ms or 0)) / 1000.0))))
    fo = min(e_len // 2, max(0, int(sr * (max(0, int(fade_out_ms or 0)) / 1000.0))))
    if fi > 1 and rel_start_samp < fi:
        curve_in = _fade_curve_values(fi, fade_curve, is_out=False)
        ov_e = min(fi, rel_start_samp + n)
        span = ov_e - rel_start_samp
        out[:span] *= curve_in[rel_start_samp:ov_e, None]

    fo_start = e_len - fo
    if fo > 1 and (rel_start_samp + n) > fo_start:
        curve_out = _fade_curve_values(fo, fade_curve, is_out=True)
        ov_s = max(rel_start_samp, fo_start)
        ov_e = min(e_len, rel_start_samp + n)
        span = ov_e - ov_s
        if span > 0:
            dst_s = ov_s - rel_start_samp
            src_s = ov_s - fo_start
            out[dst_s : dst_s + span] *= curve_out[src_s : src_s + span, None]

    if is_bg_layer and scene_xfade_ms > 0:
        cf_len = max(0, int(sr * (int(scene_xfade_ms) / 1000.0)))
        if cf_len > 0 and e_len > cf_len:
            cf_in = min(cf_len, e_len // 3)
            if cf_in > 1 and rel_start_samp < cf_in:
                env_in = (0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, cf_in, dtype=np.float32))))
                ov_e = min(cf_in, rel_start_samp + n)
                out[: ov_e - rel_start_samp] *= env_in[rel_start_samp:ov_e, None]
            if apply_scene_out_xfade:
                cf_out = min(cf_len, e_len // 3)
                co_start = e_len - cf_out
                if cf_out > 1 and (rel_start_samp + n) > co_start:
                    env_out = (0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, cf_out, dtype=np.float32))))
                    ov_s = max(rel_start_samp, co_start)
                    ov_e = min(e_len, rel_start_samp + n)
                    span = ov_e - ov_s
                    if span > 0:
                        out[ov_s - rel_start_samp : ov_s - rel_start_samp + span] *= env_out[ov_s - co_start : ov_s - co_start + span, None]
    return out


def compute_window_pan_endpoints(
    pan: float,
    pan_end: Optional[float],
    rel_start_samp: int,
    seg_len: int,
    ev_total_samp: int,
) -> Tuple[float, Optional[float]]:
    """Interpola `(pan_inicio, pan_fim)` proporcionalmente ao trecho recortado da janela."""
    p0 = float(pan or 0.0)
    if pan_end is None or ev_total_samp <= 1 or abs(float(pan_end) - p0) <= 1e-4:
        return p0, pan_end
    p1 = float(pan_end)
    t0 = max(0.0, min(1.0, rel_start_samp / float(ev_total_samp)))
    t1 = max(t0, min(1.0, (rel_start_samp + max(0, seg_len)) / float(ev_total_samp)))
    return p0 + (p1 - p0) * t0, p0 + (p1 - p0) * t1
