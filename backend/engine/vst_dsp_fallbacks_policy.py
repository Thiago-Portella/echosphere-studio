# Role: policy
"""Políticas puras de fallbacks DSP em float32 para plugins VST/Nyquist e normalização multicanal."""

from __future__ import annotations

import math
from typing import Any, Dict, Tuple
import numpy as np
from scipy import ndimage, signal

from backend.engine.biquad_envelope_dsp import apply_iir_compressor, compute_asymmetric_envelope_db


def normalize_stereo_f32(audio: np.ndarray) -> Tuple[np.ndarray, bool]:
    """Normaliza buffers mono 1D, (N, 1) e multicanal (>2ch) para estéreo (N, 2) float32 finito."""
    clean = np.nan_to_num(np.asarray(audio, dtype=np.float32), nan=0.0, posinf=1.0, neginf=-1.0)
    if clean.ndim == 1:
        return np.column_stack([clean, clean]).astype(np.float32), True
    if clean.ndim > 2:
        clean = clean.reshape(clean.shape[0], -1)
    ch = clean.shape[1]
    if ch == 0:
        return np.zeros((clean.shape[0], 2), dtype=np.float32), False
    if ch == 1:
        return np.column_stack([clean[:, 0], clean[:, 0]]).astype(np.float32), False
    if ch == 2:
        return clean.astype(np.float32), False
    return np.column_stack([
        np.mean(clean[:, 0::2], axis=1, dtype=np.float32),
        np.mean(clean[:, 1::2], axis=1, dtype=np.float32),
    ]).astype(np.float32), False


def restore_stereo_shape(stereo: np.ndarray, was_mono_1d: bool) -> np.ndarray:
    """Limpa valores não-finitos e restaura 1D apenas quando a entrada original era 1D."""
    out = np.nan_to_num(np.asarray(stereo, dtype=np.float32), nan=0.0, posinf=0.99, neginf=-0.99).astype(np.float32)
    return (0.5 * (out[:, 0] + out[:, 1])).astype(np.float32) if was_mono_1d else out


def safe_butter(sr: int, order: int, wn: Any, btype: str = "lowpass") -> np.ndarray:
    nyq = float(sr) * 0.48
    if isinstance(wn, (list, tuple, np.ndarray)):
        low = max(20.0, min(nyq * 0.85, float(wn[0])))
        return signal.butter(order, [low, max(low + 20.0, min(nyq, float(wn[1])))], btype=btype, fs=sr, output="sos")
    return signal.butter(order, max(20.0, min(nyq, float(wn))), btype=btype, fs=sr, output="sos")


def apply_sos_stereo(stereo: np.ndarray, sos: np.ndarray) -> np.ndarray:
    return np.column_stack([signal.sosfilt(sos, stereo[:, 0]), signal.sosfilt(sos, stereo[:, 1])]).astype(np.float32)


def apply_lr4_crossover(stereo: np.ndarray, sr: int, cutoff_hz: float) -> Tuple[np.ndarray, np.ndarray]:
    """Crossover Linkwitz-Riley de 4ª ordem (LR4): soma em fase unitária sem cancelamento no corte."""
    sos_lp, sos_hp = safe_butter(sr, 2, cutoff_hz, "lowpass"), safe_butter(sr, 2, cutoff_hz, "highpass")
    return apply_sos_stereo(apply_sos_stereo(stereo, sos_lp), sos_lp), apply_sos_stereo(apply_sos_stereo(stereo, sos_hp), sos_hp)


def _pv_shift_channel(x: np.ndarray, factor: float, sr: int) -> np.ndarray:
    n = x.shape[0]
    if n < 64:
        half = (n - 1) * 0.5
        pos = np.clip(half + (np.arange(n, dtype=np.float64) - half) * factor, 0.0, float(n - 1))
        i0 = np.floor(pos).astype(np.int64)
        frac = pos - i0
        return (x[i0] * (1.0 - frac) + x[np.minimum(i0 + 1, n - 1)] * frac).astype(np.float32)
    nfft = min(1024, max(32, 1 << int(np.floor(np.log2(max(32, n // 2))))))
    hop = max(8, nfft // 4)
    _, _, z = signal.stft(x.astype(np.float64), fs=sr, nperseg=nfft, noverlap=nfft - hop)
    n_frames = z.shape[1]
    if n_frames < 2:
        return x.astype(np.float32)
    t_steps = np.linspace(0.0, float(n_frames - 1), max(2, int(round((n_frames - 1) * factor)) + 1), dtype=np.float64)
    i0 = np.floor(t_steps).astype(np.int64)
    i1, frac = np.minimum(i0 + 1, n_frames - 1), (t_steps - i0)[None, :]
    omega = (2.0 * np.pi * hop * np.arange(z.shape[0], dtype=np.float64) / float(nfft))[:, None]
    mag = (1.0 - frac) * np.abs(z[:, i0]) + frac * np.abs(z[:, i1])
    dp = np.angle(z[:, i1]) - np.angle(z[:, i0]) - omega
    phase_step = omega + (dp - 2.0 * np.pi * np.round(dp / (2.0 * np.pi)))
    phase_acc = np.angle(z[:, :1]) + np.cumsum(phase_step, axis=1) - phase_step[:, :1]
    _, stretched = signal.istft(mag * np.exp(1j * phase_acc), fs=sr, nperseg=nfft, noverlap=nfft - hop)
    m = stretched.shape[0]
    if m < 2:
        return x.astype(np.float32)
    return np.interp(np.linspace(0.0, 1.0, n, dtype=np.float64), np.linspace(0.0, 1.0, m, dtype=np.float64), stretched).astype(np.float32)


def apply_pitch_shift_preserve_duration(sig: np.ndarray, sr: int, semitones: float) -> np.ndarray:
    """Altera afinação via Phase Vocoder em float64 preservando duração sem `np.mod`."""
    clean = np.nan_to_num(np.asarray(sig, dtype=np.float32), nan=0.0, posinf=1.0, neginf=-1.0)
    if not np.isfinite(semitones) or abs(float(semitones)) < 0.05 or clean.shape[0] < 8:
        return clean
    factor = 2.0 ** (max(-36.0, min(36.0, float(semitones))) / 12.0)
    if clean.ndim == 1:
        return _pv_shift_channel(clean, factor, sr)
    return np.column_stack([_pv_shift_channel(clean[:, c], factor, sr) for c in range(clean.shape[1])]).astype(np.float32)


def apply_gmulti_multiband(stereo: np.ndarray, sr: int, params: Dict[str, float]) -> np.ndarray:
    """Compressor multibanda real de 3 bandas (LR4) com ajuste de largura estéreo."""
    low, mid_high = apply_lr4_crossover(stereo, sr, 200.0)
    mid_b, high = apply_lr4_crossover(mid_high, sr, 2500.0)
    recombined = (
        apply_iir_compressor(low, sr=sr, threshold_db=float(params.get("low_comp_db", -16.0)), ratio=2.8, attack_ms=15.0, release_ms=140.0)
        + apply_iir_compressor(mid_b, sr=sr, threshold_db=float(params.get("mid_comp_db", -18.0)), ratio=3.0, attack_ms=10.0, release_ms=110.0)
        + apply_iir_compressor(high, sr=sr, threshold_db=float(params.get("high_comp_db", -18.0)), ratio=3.5, attack_ms=4.0, release_ms=80.0)
    )
    width = max(0.0, min(2.5, float(params.get("stereo_width_pct", 115.0)) / 100.0))
    m_ch, s_ch = 0.5 * (recombined[:, 0] + recombined[:, 1]), 0.5 * (recombined[:, 0] - recombined[:, 1]) * width
    return np.column_stack([m_ch + s_ch, m_ch - s_ch]).astype(np.float32)


def apply_vocalrediso(stereo: np.ndarray, sr: int, params: Dict[str, float]) -> np.ndarray:
    """Isolamento (strength > 0) ou remoção (strength < 0) do canal central (Mid) na faixa vocal."""
    strength = max(-1.0, min(1.0, float(params.get("isolation_strength_pct", 75.0)) / 100.0))
    action_mode = int(round(float(params.get("action_mode", 0.0))))
    nyq = float(sr) * 0.48
    low_c = max(30.0, min(nyq * 0.5, float(params.get("low_cut_hz", 120.0))))
    high_c = max(low_c + 50.0, min(nyq, float(params.get("high_cut_hz", 8000.0))))
    voice_band = apply_sos_stereo(stereo, safe_butter(sr, 2, [low_c, high_c], "bandpass"))
    out_band = stereo - voice_band
    mid, side = 0.5 * (voice_band[:, 0] + voice_band[:, 1]), 0.5 * (voice_band[:, 0] - voice_band[:, 1])
    eff = -abs(strength) if action_mode == 1 else strength
    if eff >= 0.0:
        out_mid, out_side, out_band_s = mid, side * (1.0 - eff * 0.95), out_band * (1.0 - eff * 0.85)
    else:
        out_mid, out_side, out_band_s = mid * (1.0 - abs(eff) * 0.95), side, out_band
    return (out_band_s + np.column_stack([out_mid + out_side, out_mid - out_side])).astype(np.float32)


def apply_gduckdly(stereo: np.ndarray, sr: int, params: Dict[str, float]) -> np.ndarray:
    """Ducking Delay com detector de envoltória RMS suave sem cortes booleanos."""
    n = stereo.shape[0]
    d_ms = float(params.get("delay_ms", 300.0))
    thresh_db = float(params.get("duck_threshold_db", -24.0))
    duck_db = min(0.0, float(params.get("duck_amount_db", -14.0)))
    wet = max(0.0, min(1.0, float(params.get("wet_mix", 32.0)) / 100.0))
    d_samples = max(1, min(n - 1, int(sr * (d_ms / 1000.0)))) if n > 2 else 1
    echo = np.zeros_like(stereo)
    if n > d_samples:
        echo[d_samples:] = stereo[:-d_samples]
    alpha = math.exp(-1.0 / (float(sr) * 0.008))
    rms_sq = signal.lfilter([1.0 - alpha], [1.0, -alpha], np.mean(stereo.astype(np.float64) ** 2, axis=1))
    duck_ratio = np.clip((10.0 * np.log10(np.maximum(rms_sq, 1e-12)) - thresh_db + 3.0) / 6.0, 0.0, 1.0).astype(np.float32)
    env_db = compute_asymmetric_envelope_db(duck_ratio * duck_db, sr=sr, attack_ms=8.0, release_ms=float(params.get("release_ms", 55.0)))
    return (stereo + wet * (echo * (10.0 ** (env_db / 20.0))[:, None])).astype(np.float32)


def apply_ggrain_or_grevdly(stereo: np.ndarray, sr: int, key: str, params: Dict[str, float]) -> np.ndarray:
    """Granular / Reverse Delay com janela Hanning sobreposta (COLA 50%) livre de estalos."""
    n = stereo.shape[0]
    g_ms = float(params.get("grain_size_ms", params.get("grain_ms", 45.0 if key == "ggrain" else 220.0)))
    wet = max(0.0, min(1.0, float(params.get("wet_mix", 40.0)) / 100.0))
    if n < 16:
        return ((1.0 - wet) * stereo + wet * stereo[::-1]).astype(np.float32)
    g_len = max(16, min(n, int(sr * (g_ms / 1000.0))))
    hop, win = max(4, g_len // 2), np.hanning(g_len).astype(np.float32)
    acc, w_acc = np.zeros_like(stereo, dtype=np.float32), np.zeros(n, dtype=np.float32)
    for idx, start in enumerate(range(0, n, hop)):
        end = min(n, start + g_len)
        grain = stereo[start:end][::-1] if key == "grevdly" or (idx % 2 == 1) else stereo[start:end]
        w = win[: end - start]
        acc[start:end] += grain * w[:, None]
        w_acc[start:end] += w
    valid = w_acc > 1e-6
    acc[valid] /= w_acc[valid, None]
    acc[~valid] = stereo[~valid]
    return ((1.0 - wet) * stereo + wet * acc).astype(np.float32)


def _interp_delay_1d(x: np.ndarray, delay_samp: np.ndarray) -> np.ndarray:
    n = x.shape[0]
    pos = np.arange(n, dtype=np.float64) - delay_samp
    rp = np.clip(pos, 0.0, float(max(0, n - 1)))
    i0 = np.floor(rp).astype(np.int64)
    frac = rp - i0
    out = x[i0] * (1.0 - frac) + x[np.minimum(i0 + 1, max(0, n - 1))] * frac
    out[pos < 0.0] = 0.0
    return out.astype(np.float32)


def apply_chorus_or_tape(stereo: np.ndarray, sr: int, key: str, params: Dict[str, float]) -> np.ndarray:
    """Chorus, Tri-Chorus e Fita Analógica com interpolação linear em float64 sem zipper nem salto inicial."""
    n = stereo.shape[0]
    t = np.arange(n, dtype=np.float64) / float(sr)
    if key == "dualtapedecks":
        rate, depth_s = float(params.get("wow_rate_hz", 1.5)), float(params.get("flutter_depth_ms", 3.5)) / 1000.0
        drive = 1.0 + max(0.0, min(1.0, float(params.get("warmth_pct", 50.0)) / 100.0)) * 0.9
        d = depth_s * sr * (0.5 - 0.5 * np.cos(2.0 * np.pi * rate * t))
        taped = np.column_stack([_interp_delay_1d(stereo[:, 0], d), _interp_delay_1d(stereo[:, 1], d)])
        return (np.tanh(taped * drive) / math.tanh(drive)).astype(np.float32)
    depth_s, rate = float(params.get("depth_ms", 12.0)) / 1000.0, float(params.get("rate_hz", 1.1))
    mix = max(0.0, min(1.0, float(params.get("mix", params.get("wet_mix", 35.0))) / 100.0))
    phases = (0.0, 2.0 * math.pi / 3.0, 4.0 * math.pi / 3.0) if key == "gtrichorus" else (0.0, math.pi * 0.5)
    wet_l, wet_r = np.zeros(n, dtype=np.float32), np.zeros(n, dtype=np.float32)
    for ph in phases:
        dl = depth_s * sr * (0.5 - 0.5 * np.cos(2.0 * np.pi * rate * t + ph))
        dr = depth_s * sr * (0.5 - 0.5 * np.cos(2.0 * np.pi * rate * t + ph + math.pi * 0.5))
        wet_l += _interp_delay_1d(stereo[:, 0], dl) * (1.0 / len(phases))
        wet_r += _interp_delay_1d(stereo[:, 1], dr) * (1.0 / len(phases))
    return ((1.0 - mix) * stereo + mix * np.column_stack([wet_l, wet_r])).astype(np.float32)


def apply_gmonobass_or_basstocenter(stereo: np.ndarray, sr: int, key: str, params: Dict[str, float]) -> np.ndarray:
    """Centralizador de graves com crossover Linkwitz-Riley (LR4) livre de cancelamento de fase."""
    fc = max(40.0, min(500.0, float(params.get("crossover_hz", params.get("cutoff_hz", 140.0)))))
    sub_lin = 10.0 ** (float(params.get("sub_gain_db", 1.2 if key == "gmonobass" else 0.0)) / 20.0)
    strength = max(0.0, min(1.0, float(params.get("mono_strength_pct", 100.0)) / 100.0))
    low, high = apply_lr4_crossover(stereo, sr, fc)
    mono_low = 0.5 * (low[:, 0] + low[:, 1])
    low_mono = np.column_stack([mono_low, mono_low])
    return (high + ((1.0 - strength) * low + strength * low_mono) * sub_lin).astype(np.float32)


def apply_lookahead_limiter(stereo: np.ndarray, sr: int, key: str, params: Dict[str, float]) -> np.ndarray:
    """Limitador lookahead com release suave sem hard clipping puro nem boost cego `abs(threshold_db)`."""
    ceil_lin = max(1e-4, 10.0 ** (float(params.get("ceiling_db", params.get("clip_ceiling_db", -1.0))) / 20.0))
    if key in ("gclip", "gsatmax"):
        drive_lin = 10.0 ** (float(params.get("boost_db", params.get("drive_db", 2.0))) / 20.0)
        k = 1.0 + max(0.15, float(params.get("softness", params.get("warmth_pct", 50.0))) / 100.0) * 1.5
        return (np.tanh((stereo * drive_lin * k) / ceil_lin) * ceil_lin).astype(np.float32)
    driven = (stereo * (10.0 ** (float(params.get("boost_db", params.get("drive_db", 0.0))) / 20.0))).astype(np.float32)
    limit_lin = min(ceil_lin, 10.0 ** (float(params.get("threshold_db", 0.0)) / 20.0)) if key == "realimit" else ceil_lin
    la_samp = max(1, min(driven.shape[0], int(sr * 0.003)))
    look_peak = ndimage.maximum_filter1d(np.max(np.abs(driven), axis=1).astype(np.float64), size=la_samp * 2 + 1, mode="nearest")
    raw_gr_db = np.minimum(0.0, 20.0 * np.log10(np.maximum(limit_lin, 1e-6) / np.maximum(look_peak, 1e-6)))
    smooth_db = compute_asymmetric_envelope_db(raw_gr_db.astype(np.float32), sr=sr, attack_ms=0.8, release_ms=max(10.0, float(params.get("release_ms", 60.0))))
    out = driven * (10.0 ** (smooth_db / 20.0))[:, None]
    over = np.abs(out) > ceil_lin
    if np.any(over):
        out[over] = np.sign(out[over]) * ceil_lin * np.tanh(np.abs(out[over]) / ceil_lin)
    return out.astype(np.float32)


def apply_spatial_pan_equal_power(stereo: np.ndarray, sr: int, key: str, params: Dict[str, float]) -> np.ndarray:
    """Pan igual-potência (-3 dB centro, 0 dB extremidades) sem boost positivo acima de 0 dB."""
    n = stereo.shape[0]
    if key in ("reasurround", "reasurround2"):
        pan = max(-1.0, min(1.0, float(params.get("azimuth_deg", params.get("x_pan", -35.0))) / 100.0))
        atten = max(0.25, 1.0 - 0.5 * abs(float(params.get("distance_pct", params.get("y_depth", 30.0))) / 100.0))
        ang = (pan + 1.0) * (math.pi / 4.0)
        return np.column_stack([stereo[:, 0] * math.cos(ang) * atten, stereo[:, 1] * math.sin(ang) * atten]).astype(np.float32)
    if key == "panlfo2a":
        t = np.arange(n, dtype=np.float32) / float(sr)
        pan_c = np.sin(2.0 * np.pi * float(params.get("lfo_freq_hz", 0.6)) * t) * (float(params.get("pan_width_pct", 80.0)) / 100.0)
    else:
        pan_c = np.linspace(float(params.get("start_pan", -80.0)) / 100.0, float(params.get("end_pan", 80.0)) / 100.0, n, dtype=np.float32)
    angles = (np.clip(pan_c, -1.0, 1.0) + 1.0) * (np.pi / 4.0)
    return np.column_stack([stereo[:, 0] * np.cos(angles), stereo[:, 1] * np.sin(angles)]).astype(np.float32)
