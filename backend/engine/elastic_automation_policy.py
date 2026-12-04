# Role: policy
"""Política pura de Automação Elástica por Palavra (`elastic_automation_policy.py`)."""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Tuple
import numpy as np
from scipy import signal

from backend.engine.true_peak_limiter_policy import coerce_stereo_f32


def _shape_curve(progress: np.ndarray, curve: str) -> np.ndarray:
    p = np.clip(progress, 0.0, 1.0).astype(np.float32)
    if str(curve or "S_CURVE").upper() == "LINEAR":
        return p
    return (0.5 * (1.0 - np.cos(math.pi * p))).astype(np.float32)


def _kf_field(kf: Any, key: str, default: Any = None) -> Any:
    return kf.get(key, default) if isinstance(kf, dict) else getattr(kf, key, default)


def resolve_event_keyframes_ms(
    event: Any, word_start_lookup: Dict[str, int], line_start_lookup: Dict[str, int],
    ev_start_ms: int, ev_end_ms: int,
) -> List[Dict[str, Any]]:
    """Resolve keyframes ancorados em palavras/falas para offsets relativos ao evento."""
    raw_kfs = getattr(event, "automation_keyframes", None) or []
    resolved: List[Dict[str, Any]] = []
    ev_dur_ms = max(1, int(ev_end_ms - ev_start_ms))
    for kf in raw_kfs:
        w_id, l_id = _kf_field(kf, "anchor_word_id"), _kf_field(kf, "anchor_line_id")
        off_ms = int(_kf_field(kf, "offset_ms", 0) or 0)
        ramp_ms = max(20, min(15000, int(_kf_field(kf, "ramp_ms", 1000) or 1000)))
        curve = str(_kf_field(kf, "curve", "S_CURVE") or "S_CURVE").upper()
        t_gain, t_pan = _kf_field(kf, "target_gain_db"), _kf_field(kf, "target_pan")
        lp_hz, hp_hz = _kf_field(kf, "lowpass_hz"), _kf_field(kf, "highpass_hz")
        if w_id and w_id in word_start_lookup:
            anchor_abs = int(word_start_lookup[w_id])
        elif l_id and l_id in line_start_lookup:
            anchor_abs = int(line_start_lookup[l_id])
        else:
            anchor_abs = int(ev_start_ms)
        abs_ms = max(0, anchor_abs + off_ms)
        resolved.append({
            "id": str(_kf_field(kf, "id", "") or ""),
            "anchor_word_id": w_id,
            "anchor_line_id": l_id,
            "abs_ms": abs_ms,
            "rel_ms": max(0, min(ev_dur_ms, abs_ms - int(ev_start_ms))),
            "ramp_ms": ramp_ms,
            "curve": curve,
            "target_gain_db": float(t_gain) if t_gain is not None else None,
            "target_pan": max(-1.0, min(1.0, float(t_pan))) if t_pan is not None else None,
            "lowpass_hz": max(80.0, min(20000.0, float(lp_hz))) if lp_hz is not None else None,
            "highpass_hz": max(20.0, min(4000.0, float(hp_hz))) if hp_hz is not None else None,
        })
    resolved.sort(key=lambda item: (item["rel_ms"], item["abs_ms"]))
    return resolved


def _build_param_curve(
    n_samples: int, sr: int, base_val: float, keyframes: List[Dict[str, Any]], key: str,
    end_val: Optional[float] = None, slice_offset_samples: int = 0, total_event_samples: Optional[int] = None,
) -> np.ndarray:
    offset = max(0, int(slice_offset_samples))
    total_n = max(offset + n_samples, int(total_event_samples)) if total_event_samples is not None else (offset + n_samples)
    has_slope = end_val is not None and abs(end_val - base_val) > 1e-4 and total_n > 1
    if has_slope:
        idx_arr = np.arange(offset, offset + n_samples, dtype=np.float32)
        curve_arr = (float(base_val) + (float(end_val) - float(base_val)) * (idx_arr / float(total_n - 1))).astype(np.float32)
    else:
        curve_arr = np.full(n_samples, float(base_val), dtype=np.float32)
    pts = [kf for kf in keyframes if kf.get(key) is not None]
    if not pts:
        return curve_arr
    win_start, win_end, prev_val, prev_end_global = offset, offset + n_samples, float(base_val), 0
    for idx, kf in enumerate(pts):
        target = float(kf[key])
        s_global = max(0, int(sr * (kf["rel_ms"] / 1000.0)))
        r_len = max(1, int(sr * (kf["ramp_ms"] / 1000.0)))
        e_global = s_global + r_len
        next_start_global = max(e_global, int(sr * (pts[idx + 1]["rel_ms"] / 1000.0))) if idx + 1 < len(pts) else total_n
        base_at_s = (float(base_val) + (float(end_val) - float(base_val)) * max(0.0, min(1.0, float(s_global) / float(total_n - 1)))) if has_slope else float(base_val)
        start_v = prev_val if (idx > 0 and s_global >= prev_end_global) else base_at_s
        ov_s, ov_e = max(win_start, s_global), min(win_end, e_global)
        if ov_e > ov_s:
            t_lin = ((np.arange(ov_s, ov_e, dtype=np.float32) - float(s_global)) / float(r_len - 1)) if r_len > 1 else np.ones(ov_e - ov_s, dtype=np.float32)
            curve_arr[ov_s - win_start : ov_e - win_start] = start_v + (target - start_v) * _shape_curve(t_lin, kf["curve"])
        hold_s, hold_e = max(win_start, e_global), min(win_end, next_start_global)
        if hold_e > hold_s:
            curve_arr[hold_s - win_start : hold_e - win_start] = target
        prev_val, prev_end_global = target, e_global
    return curve_arr


def _run_variable_sos_pass(
    stereo: np.ndarray,
    sr: int,
    fc_curve: np.ndarray,
    btype: str,
    is_bypass: Callable[[float], bool],
    min_wn: float,
    max_wn: float,
) -> np.ndarray:
    """Filtra em blocos curtos com `sos` e crossfade cosseno de overlap, eliminando cliques."""
    n = stereo.shape[0]
    nyq = 0.5 * float(sr)
    block = 512
    ov = min(64, n)
    hist_len = 256
    out = np.empty_like(stereo, dtype=np.float32)

    prev_fc: Optional[float] = None
    prev_sos: Optional[np.ndarray] = None
    prev_zi: Optional[np.ndarray] = None
    prev_was_bypass = True

    for s0 in range(0, n, block):
        s1 = min(n, s0 + block)
        fc = float(np.mean(fc_curve[s0:s1]))
        curr_bypass = is_bypass(fc)

        same_mode = (
            prev_fc is not None
            and curr_bypass == prev_was_bypass
            and (curr_bypass or abs(fc - prev_fc) / max(1.0, prev_fc) < 0.015)
        )
        if same_mode:
            if curr_bypass:
                out[s0:s1] = stereo[s0:s1]
            else:
                chunk, prev_zi = signal.sosfilt(prev_sos, stereo[s0:s1].astype(np.float64), axis=0, zi=prev_zi)
                out[s0:s1] = chunk.astype(np.float32)
            continue

        if curr_bypass:
            y_new = stereo[s0:s1].astype(np.float32)
            curr_sos = None
            curr_zi = None
        else:
            wn = max(min_wn, min(max_wn, fc / nyq))
            curr_sos = signal.butter(2, wn, btype=btype, output="sos")
            base_zi = signal.sosfilt_zi(curr_sos)
            h0 = max(0, s0 - hist_len)
            init_sample = stereo[h0].astype(np.float64)
            zi_warm = np.stack([base_zi * init_sample[0], base_zi * init_sample[1]], axis=-1)
            if s0 > h0:
                _, zi_warm = signal.sosfilt(curr_sos, stereo[h0:s0].astype(np.float64), axis=0, zi=zi_warm)
            y_new_64, curr_zi = signal.sosfilt(curr_sos, stereo[s0:s1].astype(np.float64), axis=0, zi=zi_warm)
            y_new = y_new_64.astype(np.float32)

        cf = min(ov, s1 - s0)
        if prev_fc is not None and cf > 1:
            if prev_was_bypass or prev_sos is None or prev_zi is None:
                y_old = stereo[s0 : s0 + cf].astype(np.float32)
            else:
                y_old_64, _ = signal.sosfilt(prev_sos, stereo[s0 : s0 + cf].astype(np.float64), axis=0, zi=prev_zi)
                y_old = y_old_64.astype(np.float32)
            fade = (0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, cf, dtype=np.float32))))[:, None]
            y_new[:cf] = y_old * (1.0 - fade) + y_new[:cf] * fade

        out[s0:s1] = y_new
        prev_fc = fc
        prev_sos = curr_sos
        prev_zi = curr_zi
        prev_was_bypass = curr_bypass
    return out


def _apply_variable_biquad_filter(
    stereo: np.ndarray,
    sr: int,
    lp_curve: Optional[np.ndarray],
    hp_curve: Optional[np.ndarray],
) -> np.ndarray:
    if stereo.shape[0] <= 0 or (lp_curve is None and hp_curve is None):
        return stereo
    out = stereo.astype(np.float32, copy=True)
    if lp_curve is not None:
        out = _run_variable_sos_pass(out, sr, lp_curve, "low", lambda fc: fc >= 19500.0, 0.005, 0.95)
    if hp_curve is not None:
        out = _run_variable_sos_pass(out, sr, hp_curve, "high", lambda fc: fc <= 22.0, 0.002, 0.85)
    return np.nan_to_num(out, nan=0.0, posinf=0.98, neginf=-0.98).astype(np.float32)


def apply_elastic_automation_to_signal(
    audio: np.ndarray, sr: int, base_gain_db: float, base_pan: float, pan_end: Optional[float],
    keyframes_resolved: List[Dict[str, Any]], slice_offset_samples: int = 0, total_event_samples: Optional[int] = None,
) -> np.ndarray:
    """Aplica automação contínua de ganho, pan (-3 dB centro) e filtragem LPF/HPF ancorada."""
    if audio is None or np.asarray(audio).size == 0 or not keyframes_resolved:
        return audio if audio is not None else np.zeros((0, 2), dtype=np.float32)
    stereo, _, _ = coerce_stereo_f32(audio)
    n = stereo.shape[0]
    if n == 0:
        return stereo
    sr_safe = max(8000, int(sr if sr else 44100))
    kw = {"slice_offset_samples": slice_offset_samples, "total_event_samples": total_event_samples}
    gain_db_curve = _build_param_curve(n, sr_safe, float(base_gain_db), keyframes_resolved, "target_gain_db", **kw)
    pan_curve = _build_param_curve(n, sr_safe, float(base_pan), keyframes_resolved, "target_pan", end_val=pan_end, **kw)
    lp_curve = _build_param_curve(n, sr_safe, 20000.0, keyframes_resolved, "lowpass_hz", **kw) if any(kf.get("lowpass_hz") is not None for kf in keyframes_resolved) else None
    hp_curve = _build_param_curve(n, sr_safe, 20.0, keyframes_resolved, "highpass_hz", **kw) if any(kf.get("highpass_hz") is not None for kf in keyframes_resolved) else None
    proc = _apply_variable_biquad_filter(stereo, sr_safe, lp_curve, hp_curve)
    gain_lin = np.power(10.0, np.clip(gain_db_curve - float(base_gain_db), -60.0, 24.0) / 20.0).astype(np.float32)
    if any(kf.get("target_pan") is not None for kf in keyframes_resolved):
        angles = (np.clip(pan_curve, -1.0, 1.0) + 1.0) * (math.pi / 4.0)
        out = np.column_stack([proc[:, 0] * np.cos(angles) * gain_lin, proc[:, 1] * np.sin(angles) * gain_lin]).astype(np.float32)
    else:
        out = (proc * gain_lin[:, None]).astype(np.float32)
    return np.nan_to_num(out, nan=0.0, posinf=0.98, neginf=-0.98).astype(np.float32)


def build_automation_ramp_preview_window(
    ev_start_ms: int,
    kf_abs_ms: int,
    ramp_ms: int,
    pre_ms: int = 2000,
    post_ms: int = 2000,
) -> Tuple[int, int]:
    """Calcula janela `[win_start_ms, win_end_ms]` (2s antes até 2s depois da rampa) para pré-escuta."""
    anchor = max(int(ev_start_ms), int(kf_abs_ms))
    win_start = max(0, anchor - max(250, int(pre_ms)))
    win_end = max(win_start + 500, anchor + max(100, int(ramp_ms)) + max(250, int(post_ms)))
    return win_start, win_end
