# Role: policy
"""Política pura de edição cirúrgica não-destrutiva e sidechain de efeitos sonoros."""

from __future__ import annotations

import math
from typing import Optional
import numpy as np
from scipy import signal

from backend.engine.true_peak_limiter_policy import coerce_stereo_f32

VALID_FADE_CURVES = ("S_CURVE", "LINEAR", "LOG", "EXP")


def _ensure_stereo_finite(audio: np.ndarray) -> np.ndarray:
    stereo, _, _ = coerce_stereo_f32(audio)
    return stereo


def _snap_zero_crossing(buf: np.ndarray, idx: int, radius: int = 160) -> int:
    n = buf.shape[0]
    if n < 4:
        return max(0, min(n, idx))
    center = max(0, min(n - 1, idx))
    lo = max(1, center - radius)
    hi = min(n - 1, center + radius)
    mono = 0.5 * (buf[lo:hi, 0] + buf[lo:hi, 1])
    if mono.size < 2:
        return center
    signs = np.signbit(mono)
    crossings = np.where(signs[:-1] != signs[1:])[0]
    if crossings.size > 0:
        best = int(crossings[np.argmin(np.abs((lo + crossings) - center))])
        return lo + best
    return lo + int(np.argmin(np.abs(mono)))


def _fade_curve_values(length: int, curve: str, is_out: bool) -> np.ndarray:
    if length <= 0:
        return np.ones(0, dtype=np.float32)
    t = np.linspace(0.0, 1.0, length, dtype=np.float32)
    c = str(curve or "S_CURVE").strip().upper()
    if c == "LINEAR":
        env = t
    elif c == "LOG":
        env = np.sqrt(np.clip(t, 0.0, 1.0))
    elif c == "EXP":
        env = np.clip(t, 0.0, 1.0) ** 2.2
    else:
        env = 0.5 * (1.0 - np.cos(t * np.float32(math.pi)))
    return (1.0 - env).astype(np.float32) if is_out else env.astype(np.float32)


def _ola_time_scale(stereo: np.ndarray, scale: float, sample_rate: int) -> np.ndarray:
    """Altera duração mantendo afinação via WSOLA simples com janela Hanning."""
    if abs(scale - 1.0) <= 1e-3 or stereo.shape[0] < 256:
        return stereo
    win_len = max(256, min(stereo.shape[0] // 2, int(sample_rate * 0.04)))
    if win_len % 2 == 1:
        win_len += 1
    hop_out = win_len // 4
    hop_in = max(8, int(round(hop_out / max(0.25, min(4.0, scale)))))
    win = np.hanning(win_len).astype(np.float32)[:, None]

    out_len = max(win_len, int(round(stereo.shape[0] * scale)) + win_len)
    out = np.zeros((out_len, 2), dtype=np.float32)
    norm = np.zeros((out_len, 1), dtype=np.float32)

    in_pos = 0
    out_pos = 0
    while in_pos + win_len <= stereo.shape[0] and out_pos + win_len <= out_len:
        frame = stereo[in_pos : in_pos + win_len] * win
        out[out_pos : out_pos + win_len] += frame
        norm[out_pos : out_pos + win_len] += win
        in_pos += hop_in
        out_pos += hop_out

    valid = norm[:, 0] > 1e-4
    out[valid] /= norm[valid]
    final_len = max(1, min(out_len, int(round(stereo.shape[0] * scale))))
    return out[:final_len].astype(np.float32)


def apply_surgical_sfx_transform(
    audio: np.ndarray,
    sample_rate: int = 44100,
    trim_start_ms: int = 0,
    trim_end_ms: int = 0,
    reverse: bool = False,
    speed_ratio: float = 1.0,
    pitch_semitones: float = 0.0,
    fade_in_ms: int = 20,
    fade_out_ms: int = 80,
    fade_curve: str = "S_CURVE",
) -> np.ndarray:
    """Aplica corte não-destrutivo, reverso, afinação, velocidade e curva de fade em SFX."""
    if audio is None or audio.size == 0:
        return np.zeros((0, 2), dtype=np.float32)
    sig = _ensure_stereo_finite(audio).copy()
    sr = max(8000, int(sample_rate))

    t0_ms = max(0, int(trim_start_ms or 0))
    t1_ms = max(0, int(trim_end_ms or 0))
    if t0_ms > 0 or (t1_ms > t0_ms):
        s0 = _snap_zero_crossing(sig, int(sr * (t0_ms / 1000.0))) if t0_ms > 0 else 0
        s1 = _snap_zero_crossing(sig, int(sr * (t1_ms / 1000.0))) if t1_ms > t0_ms else sig.shape[0]
        s0 = max(0, min(sig.shape[0] - 1, s0))
        s1 = max(s0 + 16, min(sig.shape[0], s1))
        sig = sig[s0:s1].copy()

    if bool(reverse) and sig.shape[0] > 1:
        sig = sig[::-1].copy()

    spd = float(speed_ratio if math.isfinite(speed_ratio) else 1.0)
    spd = max(0.5, min(2.0, spd))
    semi = float(pitch_semitones if math.isfinite(pitch_semitones) else 0.0)
    semi = max(-12.0, min(12.0, semi))

    pitch_factor = 2.0 ** (semi / 12.0)
    resample_ratio = 1.0 / pitch_factor
    if abs(semi) > 0.05 and sig.shape[0] > 64:
        up = max(10, min(400, int(round(100.0 * resample_ratio))))
        down = 100
        sig_l = signal.resample_poly(sig[:, 0], up, down).astype(np.float32)
        sig_r = signal.resample_poly(sig[:, 1], up, down).astype(np.float32)
        sig = np.column_stack([sig_l, sig_r]).astype(np.float32)
        # Compensa variação de duração provocada pelo resample do pitch + speed_ratio alvo
        ola_scale = (1.0 / spd) / resample_ratio
        sig = _ola_time_scale(sig, ola_scale, sr)
    elif abs(spd - 1.0) > 1e-3 and sig.shape[0] > 64:
        sig = _ola_time_scale(sig, 1.0 / spd, sr)

    n = sig.shape[0]
    if n > 0:
        fi = min(n // 2, max(0, int(sr * (max(0, int(fade_in_ms or 0)) / 1000.0))))
        fo = min(n // 2, max(0, int(sr * (max(0, int(fade_out_ms or 0)) / 1000.0))))
        if fi > 1:
            sig[:fi] *= _fade_curve_values(fi, fade_curve, is_out=False)[:, None]
        if fo > 1:
            sig[-fo:] *= _fade_curve_values(fo, fade_curve, is_out=True)[:, None]

    return np.clip(np.nan_to_num(sig, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98).astype(np.float32)


def build_sfx_sidechain_duck_envelope(
    sfx_trigger_bus: np.ndarray,
    sample_rate: int = 44100,
    duck_db: float = -6.0,
    attack_ms: int = 15,
    release_ms: int = 240,
) -> np.ndarray:
    """Calcula envelope causal (ou lookahead <= 10ms) para atenuar fundo durante impactos de SFX."""
    if sfx_trigger_bus is None or np.asarray(sfx_trigger_bus).size == 0:
        return np.ones((0, 1), dtype=np.float32)
    clean = _ensure_stereo_finite(sfx_trigger_bus)
    n = clean.shape[0]
    if n == 0:
        return np.ones((0, 1), dtype=np.float32)
    d_db = min(0.0, max(-24.0, float(duck_db if math.isfinite(duck_db) else 0.0)))
    if d_db >= -0.05 or not np.any(clean):
        return np.ones((n, 1), dtype=np.float32)

    sr = max(8000, int(sample_rate))
    mono_env = np.max(np.abs(clean), axis=1).astype(np.float32)
    active_raw = np.clip((mono_env - 0.02) / 0.12, 0.0, 1.0).astype(np.float64)

    # Detector causal em blocos de 1ms com ataque rápido e liberação suave exponencial
    hop = max(1, int(sr * 0.001))
    n_hops = (n + hop - 1) // hop
    pad_n = n_hops * hop - n
    blk_peak = np.max(np.pad(active_raw, (0, pad_n), mode="constant").reshape(n_hops, hop), axis=1)
    hop_sr = float(sr) / float(hop)
    alpha_att = math.exp(-1.0 / max(1.0, hop_sr * (max(5, int(attack_ms)) / 1000.0)))
    alpha_rel = math.exp(-1.0 / max(1.0, hop_sr * (max(30, int(release_ms)) / 1000.0)))

    env_hops = np.empty(n_hops, dtype=np.float64)
    curr = 0.0
    for idx in range(n_hops):
        tgt = float(blk_peak[idx])
        a = alpha_att if tgt > curr else alpha_rel
        curr = a * curr + (1.0 - a) * tgt
        env_hops[idx] = curr

    active = np.clip(
        np.interp(np.arange(n, dtype=np.float64), np.arange(n_hops, dtype=np.float64) * hop, env_hops),
        0.0,
        1.0,
    ).astype(np.float32)
    min_gain = 10.0 ** (d_db / 20.0)
    gain_env = 1.0 - active * (1.0 - min_gain)
    return np.clip(gain_env, min_gain, 1.0).astype(np.float32)[:, None]
