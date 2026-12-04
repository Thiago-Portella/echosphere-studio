# Role: policy
"""Política pura de despacho DSP para EQ, dinâmica, reverb, delay e pitch."""

from __future__ import annotations

from typing import Any, Dict, Optional
import numpy as np

from backend.engine.biquad_envelope_dsp import (
    apply_iir_compressor,
    apply_iir_noise_gate,
    apply_peaking_biquad,
)
from backend.engine.vst_dsp_fallbacks_policy import (
    apply_chorus_or_tape,
    apply_gduckdly,
    apply_lookahead_limiter,
)


def process_core_dsp_plugin(
    host: Any,
    stereo: np.ndarray,
    pid: str,
    key: str,
    params: Dict[str, float],
    was_mono: bool,
) -> Optional[np.ndarray]:
    """Executa fallback DSP para EQ, compressores, reverb, gates, limitadores, filtros, delay e pitch."""
    sr = host.sr
    n = stereo.shape[0]

    if pid == "native.vocal_clarity_eq" or key == "reaeq":
        low_cut = max(20.0, min(500.0, params.get("low_cut_hz", params.get("hp_freq_hz", 85.0))))
        out = host._apply_sos(stereo, host._safe_butter(2, low_cut, btype="highpass"))
        out = apply_peaking_biquad(
            out, sr=sr, freq_hz=250.0,
            gain_db=params.get("mud_cut_db", params.get("low_mid_gain_db", -2.5)), q=1.2,
        )
        out = apply_peaking_biquad(
            out, sr=sr, freq_hz=3500.0,
            gain_db=params.get("presence_boost_db", params.get("high_presence_db", 2.5)), q=0.9,
        )
        out_gain_db = params.get("output_gain_db", 0.0)
        return host._restore_shape((out * (10.0 ** (out_gain_db / 20.0))).astype(np.float32), was_mono)

    if pid == "native.studio_compressor" or key in ("gcomp", "gcomp2", "reacomp"):
        out = apply_iir_compressor(
            stereo, sr=sr, threshold_db=params.get("threshold_db", -18.0),
            ratio=max(1.1, params.get("ratio", 3.0)), attack_ms=params.get("attack_ms", 15.0),
            release_ms=params.get("release_ms", 120.0), makeup_db=params.get("makeup_db", 1.5),
        )
        return host._restore_shape(out, was_mono)

    if pid == "native.story_reverb" or key in ("gspace", "reaverb", "reaverbate"):
        room = params.get("room_size", params.get("room_size_pct", 50.0)) / 100.0
        wet = params.get("wet_mix", 25.0) / 100.0
        pre_ms = params.get("pre_delay_ms", 20.0)
        d1 = max(1, int(sr * ((pre_ms / 1000.0) + 0.025 * room)))
        d2 = max(2, int(sr * ((pre_ms / 1000.0) + 0.061 * room)))
        wet_sig = np.zeros_like(stereo)
        if n > d1:
            wet_sig[d1:] += stereo[:-d1] * (0.45 * room)
        if n > d2:
            wet_sig[d2:] += stereo[:-d2] * (0.28 * room)
        if "damping_hz" in params:
            damp_hz = float(params["damping_hz"])
        else:
            damp_pct = params.get("damping", params.get("damping_pct", params.get("dampen_pct")))
            if damp_pct is not None:
                pct = max(0.0, min(100.0, float(damp_pct))) / 100.0
                damp_hz = 14000.0 - pct * (14000.0 - 600.0)
            else:
                damp_hz = 5500.0
        damp_hz = max(600.0, min(14000.0, damp_hz))
        wet_sig = host._apply_sos(wet_sig, host._safe_butter(1, damp_hz, btype="lowpass"))
        return host._restore_shape(((1.0 - wet) * stereo + wet * (stereo + wet_sig)).astype(np.float32), was_mono)

    if pid == "native.noise_gate_debreath" or key in ("ggate", "noisegate", "trimsilence"):
        out = apply_iir_noise_gate(
            stereo, sr=sr,
            threshold_db=params.get("threshold_db", params.get("gate_thresh_db", -40.0)),
            reduction_db=params.get("reduction_db", params.get("floor_db", params.get("level_reduction_db", -20.0))),
            attack_ms=params.get("attack_ms", 4.0), release_ms=params.get("release_ms", 90.0),
        )
        if "low_cut_hz" in params:
            out = host._apply_sos(out, host._safe_butter(2, max(20.0, min(400.0, params["low_cut_hz"])), btype="highpass"))
        return host._restore_shape(out, was_mono)

    if pid == "native.master_limiter" or key in ("gclip", "gmax", "gsatmax", "realimit"):
        return host._restore_shape(apply_lookahead_limiter(stereo, sr, key, params), was_mono)

    if key == "gband":
        low_c = max(30.0, min(3000.0, params.get("low_cut_hz", 350.0)))
        high_c = max(low_c + 200.0, min(18000.0, params.get("high_cut_hz", 3200.0)))
        mix = params.get("mix", 100.0) / 100.0
        filtered = host._apply_sos(stereo, host._safe_butter(2, [low_c, high_c], btype="bandpass"))
        return host._restore_shape((1.0 - mix) * stereo + mix * filtered, was_mono)

    if key == "ghi":
        mix = params.get("mix", 100.0) / 100.0
        filtered = host._apply_sos(stereo, host._safe_butter(2, max(20.0, min(2000.0, params.get("cutoff_hz", 100.0))), btype="highpass"))
        return host._restore_shape((1.0 - mix) * stereo + mix * filtered, was_mono)

    if key == "glow":
        mix = params.get("mix", 100.0) / 100.0
        filtered = host._apply_sos(stereo, host._safe_butter(2, max(100.0, min(12000.0, params.get("cutoff_hz", 850.0))), btype="lowpass"))
        return host._restore_shape((1.0 - mix) * stereo + mix * filtered, was_mono)

    if key in ("gchorus", "gtrichorus", "dualtapedecks"):
        return host._restore_shape(apply_chorus_or_tape(stereo, sr, key, params), was_mono)

    if key in ("gdelay", "readelay", "delayreb"):
        d_ms = params.get("delay_ms", params.get("tap1_ms", 220.0))
        fb = params.get("feedback_pct", 35.0) / 100.0
        wet = params.get("wet_mix", 25.0) / 100.0
        out = host._delay_line(stereo, d_ms, fb, wet)
        if "tap2_ms" in params:
            out[:, 1] = host._delay_line(stereo[:, 1], params["tap2_ms"], fb, wet)
        return host._restore_shape(out, was_mono)

    if key == "gduckdly":
        return host._restore_shape(apply_gduckdly(stereo, sr, params), was_mono)

    if key in ("gform", "reapitch", "gpitchgate"):
        shift_st = params.get("pitch_shift_st", params.get("shift_semitones", -3.0))
        formant_st = params.get("formant_shift_st", -2.0)
        mix = params.get("mix", params.get("wet_mix", 100.0)) / 100.0
        shifted = host._pitch_resample(stereo, shift_st)
        f_center = max(250.0, min(4000.0, 900.0 * (2.0 ** (formant_st / 12.0))))
        sos = host._safe_butter(2, [max(100.0, f_center * 0.7), min(8000.0, f_center * 1.4)], btype="bandpass")
        formant_layer = host._apply_sos(shifted, sos) * 0.6 + shifted * 0.7
        return host._restore_shape((1.0 - mix) * stereo + mix * formant_layer, was_mono)

    if key == "reavoice":
        wet = params.get("wet_mix", 45.0) / 100.0
        v1 = host._pitch_resample(stereo[:, 0], params.get("voice1_shift_st", 4.0))
        v2 = host._pitch_resample(stereo[:, 1], params.get("voice2_shift_st", -5.0))
        return host._restore_shape((1.0 - wet * 0.5) * stereo + wet * np.column_stack([v1, v2]), was_mono)

    return None
