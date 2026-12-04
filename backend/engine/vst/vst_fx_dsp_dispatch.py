# Role: policy
"""Política pura de despacho DSP para efeitos espaciais, espectrais, reparo e texturas."""

from __future__ import annotations

from typing import Any, Dict
import numpy as np
from scipy import signal

from backend.engine.vst_dsp_fallbacks_policy import (
    apply_ggrain_or_grevdly,
    apply_gmonobass_or_basstocenter,
    apply_gmulti_multiband,
    apply_spatial_pan_equal_power,
    apply_vocalrediso,
)


def _process_procedural_texture(
    host: Any, stereo: np.ndarray, key: str, params: Dict[str, float], was_mono: bool
) -> np.ndarray:
    sr = host.sr
    n = stereo.shape[0]
    mix = params.get("mix_pct", 25.0) / 100.0
    rng = np.random.default_rng(42)
    t = np.arange(n, dtype=np.float32) / float(sr)
    if key == "firex":
        tex = rng.normal(0.0, 0.08, size=(n, 2)).astype(np.float32) * 0.3 + (rng.random((n, 2)) > 0.992).astype(np.float32) * 0.35
    elif key == "surf-oxy":
        surf_gain = 10.0 ** ((float(params.get("surf_level_db", -12.0)) + 12.0) / 20.0)
        max_hz = float(sr) * 0.45
        wind_f = max(100.0, min(max_hz * 0.6, float(params.get("wind_sweep_hz", 900.0))))
        spread = max(0.0, min(1.0, float(params.get("stereo_spread_pct", 90.0)) / 100.0))
        lo_hz = max(25.0, min(max_hz - 60.0, wind_f * 0.4))
        hi_hz = max(lo_hz + 30.0, min(max_hz - 1.0, wind_f * 1.6))
        sos_wind = host._safe_butter(2, [lo_hz, hi_hz], btype="bandpass")
        p1, p2 = rng.normal(0.0, 0.12, size=n).astype(np.float32), rng.normal(0.0, 0.12, size=n).astype(np.float32)
        tex = np.column_stack([signal.sosfilt(sos_wind, p1), signal.sosfilt(sos_wind, (1.0 - spread) * p1 + spread * p2)]).astype(np.float32) * surf_gain
    elif key == "surf-lfo":
        lfo = (0.5 + 0.5 * np.sin(2.0 * np.pi * (1.0 / max(1.0, params.get("wave_period_s", 5.0))) * t))[:, None]
        foam_hi = max(250.0, min(float(sr) * 0.48, float(params.get("foam_bright_hz", 1800.0))))
        tex = host._apply_sos(rng.normal(0.0, 0.12, size=(n, 2)).astype(np.float32), host._safe_butter(2, [200.0, foam_hi], btype="bandpass")) * lfo
    else:
        freq = params.get("shimmer_freq_hz", 2200.0)
        shimmer = (0.12 * np.sin(2.0 * np.pi * freq * t) + 0.08 * np.sin(2.0 * np.pi * (freq * 1.498) * t)) * np.exp(-2.5 * np.mod(t, 0.45))
        tex = np.column_stack([shimmer, np.roll(shimmer, max(1, int(0.04 * sr)))])
    return host._restore_shape((1.0 - mix * 0.3) * stereo + mix * tex.astype(np.float32), was_mono)


def process_fx_dsp_plugin(
    host: Any,
    stereo: np.ndarray,
    key: str,
    params: Dict[str, float],
    was_mono: bool,
) -> np.ndarray:
    """Executa fallback DSP para efeitos granulares, espaciais, reparo, vocoder e texturas."""
    sr = host.sr
    n = stereo.shape[0]

    if key in ("ggrain", "grevdly"):
        return host._restore_shape(apply_ggrain_or_grevdly(stereo, sr, key, params), was_mono)
    if key in ("gmonobass", "basstocenter"):
        return host._restore_shape(apply_gmonobass_or_basstocenter(stereo, sr, key, params), was_mono)
    if key == "gmulti":
        return host._restore_shape(apply_gmulti_multiband(stereo, sr, params), was_mono)
    if key in ("gstereo", "widener"):
        width = params.get("width_pct", params.get("width_factor_pct", 135.0)) / 100.0
        mid = 0.5 * (stereo[:, 0] + stereo[:, 1])
        side = 0.5 * (stereo[:, 0] - stereo[:, 1]) * width
        if float(np.max(np.abs(side))) <= 1e-7 and width > 1.0 and n > 32:
            side = np.roll(mid, 18) * 0.18 * (width - 1.0)
        return host._restore_shape(np.column_stack([mid + side, mid - side]), was_mono)
    if key in ("grect", "gsnap", "vocoder", "reavocode"):
        freq = max(50.0, min(600.0, params.get("quantize_hz", params.get("carrier_hz", params.get("carrier_freq_hz", 140.0)))))
        wet = params.get("wet_mix", params.get("radar_mix_pct", 75.0)) / 100.0
        t = np.arange(n, dtype=np.float32) / float(sr)
        carrier = np.sign(np.sin(2.0 * np.pi * freq * t)) * 0.5 + 0.5 * np.sin(2.0 * np.pi * freq * 2.0 * t)
        smooth_env = host._apply_sos(np.abs(stereo), host._safe_butter(2, 120.0, btype="lowpass")) * 2.2
        mod = np.column_stack([smooth_env[:, 0] * carrier, smooth_env[:, 1] * carrier])
        return host._restore_shape((1.0 - wet) * stereo + wet * mod, was_mono)
    if key in ("reasurround", "reasurround2", "panlfo2a", "panramp"):
        return host._restore_shape(apply_spatial_pan_equal_power(stereo, sr, key, params), was_mono)
    if key == "clipfix":
        thresh = params.get("threshold_pct", 95.0) / 100.0
        headroom = 10.0 ** (params.get("reduce_gain_db", -3.0) / 20.0)
        peak = float(np.max(np.abs(stereo))) + 1e-6
        clipped = np.abs(stereo) >= (peak * thresh)
        out = stereo.copy()
        if np.any(clipped):
            smoothed = host._apply_sos(out, host._safe_butter(2, 6000.0, btype="lowpass"))
            out[clipped] = smoothed[clipped]
        return host._restore_shape(out * headroom, was_mono)
    if key == "repair-channel":
        mode = int(round(params.get("repair_mode", 3.0)))
        blend = max(0.0, min(1.0, params.get("blend_pct", 100.0) / 100.0))
        out = stereo.copy()
        if mode == 1:
            out[:, 1] = (1.0 - blend) * out[:, 1] + blend * out[:, 0]
        elif mode == 2:
            out[:, 0] = (1.0 - blend) * out[:, 0] + blend * out[:, 1]
        else:
            avg = 0.5 * (out[:, 0] + out[:, 1])
            out[:, 0] = (1.0 - blend) * out[:, 0] + blend * (0.7 * out[:, 0] + 0.3 * avg)
            out[:, 1] = (1.0 - blend) * out[:, 1] + blend * (0.7 * out[:, 1] + 0.3 * avg)
        return host._restore_shape(out, was_mono)
    if key == "pseudostereo":
        d_ms = params.get("delay_ms", 8.5)
        mix = params.get("effect_mix_pct", 65.0) / 100.0
        d_samp = max(1, min(n - 1, int(sr * (d_ms / 1000.0)))) if n > 2 else 1
        side = np.roll(stereo[:, 0], d_samp) * mix * 0.45
        return host._restore_shape(np.column_stack([stereo[:, 0] + side, stereo[:, 1] - side]), was_mono)
    if key == "channel-mixer":
        ll = params.get("left_to_left_pct", 100.0) / 100.0
        rl = params.get("right_to_left_pct", 0.0) / 100.0
        lr = params.get("left_to_right_pct", 0.0) / 100.0
        rr = params.get("right_to_right_pct", 100.0) / 100.0
        return host._restore_shape(np.column_stack([stereo[:, 0] * ll + stereo[:, 1] * rl, stereo[:, 0] * lr + stereo[:, 1] * rr]), was_mono)
    if key == "vocalrediso":
        return host._restore_shape(apply_vocalrediso(stereo, sr, params), was_mono)
    if key == "delaypit":
        d_ms = params.get("delay_ms", 220.0)
        fb = params.get("feedback_pct", 40.0) / 100.0
        pitched = host._pitch_resample(stereo, params.get("pitch_step_st", 2.0))
        d_samp = max(1, min(n - 1, int(sr * (d_ms / 1000.0)))) if n > 2 else 1
        out = stereo.copy()
        if n > d_samp:
            out[d_samp:] += pitched[:-d_samp] * fb
        return host._restore_shape(out, was_mono)
    if key == "bouncingball":
        init_ms = params.get("initial_delay_ms", 280.0)
        bounces = int(max(2, min(12, round(params.get("bounces", 6.0)))))
        decay = params.get("decay_pct", 75.0) / 100.0
        out, offset, cur_ms, amp = stereo.copy(), 0, init_ms, decay
        max_step = max(1, n // (bounces + 1))
        for _ in range(bounces):
            offset += min(max_step, max(1, int(sr * (cur_ms / 1000.0))))
            if offset >= n:
                break
            out[offset:] += stereo[:-offset] * amp
            cur_ms *= 0.72
            amp *= decay
        return host._restore_shape(out, was_mono)
    if key == "studiofadeout":
        tail_pct = max(0.05, min(1.0, params.get("fade_tail_pct", 35.0) / 100.0))
        curve_shape = float(params.get("curve_shape", 0.0))
        high_cut = max(200.0, min(float(sr) * 0.48, float(params.get("high_cut_sweep_hz", 2500.0))))
        tail_len = max(1, min(n, int(n * tail_pct)))
        out = stereo.copy()
        base_curve = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, tail_len, dtype=np.float32)))
        curve = np.power(np.clip(base_curve, 0.0, 1.0), max(0.25, 1.0 + curve_shape * 0.5)).astype(np.float32)
        out[-tail_len:] = host._apply_sos(out[-tail_len:], host._safe_butter(1, high_cut, btype="lowpass")) * curve[:, None]
        return host._restore_shape(out, was_mono)
    if key in ("firex", "surf-lfo", "surf-oxy", "chimesdelay3"):
        return _process_procedural_texture(host, stereo, key, params, was_mono)

    mix_val = params.get("mix", params.get("wet_mix", 50.0)) / 100.0
    gain_lin = 10.0 ** (params.get("output_gain_db", 0.0) / 20.0)
    wet_sig = host._apply_sos(stereo, host._safe_butter(1, 100.0, btype="highpass")) * gain_lin
    return host._restore_shape((1.0 - mix_val) * stereo + mix_val * wet_sig, was_mono)
