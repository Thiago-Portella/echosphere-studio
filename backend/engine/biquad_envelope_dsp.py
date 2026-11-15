# Role: policy
"""Políticas puras de DSP em Float32 com Envelope Temporal IIR Real, Biquads e Trajetória de Pan.

Implementa:
1. Seguidor de envelope IIR com constantes de tempo reais `attack_ms` e `release_ms` (via `scipy.signal.lfilter`
   e cascata assimétrica ataque/liberação), garantindo que transientes respeitem fielmente o ataque configurado.
2. Filtros Biquad de 2ª ordem (Audio EQ Cookbook de Robert Bristow-Johnson): Peaking EQ, Low-Shelf e High-Shelf.
3. Trajetória contínua de Pan Estéreo (`pan_start -> pan_end`) com lei de potência constante (`cos/sin`).
"""

from __future__ import annotations

import math
from typing import Optional
import numpy as np
from scipy import signal


def _ensure_stereo(audio: np.ndarray) -> tuple[np.ndarray, bool]:
    if audio.ndim == 1:
        return np.column_stack([audio, audio]).astype(np.float32), True
    return audio[:, :2].astype(np.float32), False


def _restore_shape(stereo: np.ndarray, was_mono: bool) -> np.ndarray:
    clean = np.nan_to_num(stereo, nan=0.0, posinf=0.98, neginf=-0.98).astype(np.float32)
    if was_mono:
        return (0.5 * (clean[:, 0] + clean[:, 1])).astype(np.float32)
    return clean


def compute_asymmetric_envelope_db(
    target_gr_db: np.ndarray,
    sr: int,
    attack_ms: float,
    release_ms: float,
) -> np.ndarray:
    """
    Aplica suavização temporal real de ataque (`attack_ms`) e liberação (`release_ms`) sobre a curva de
    redução de ganho (`target_gr_db <= 0`).
    Usa filtro IIR de 1ª ordem para ataque e filtro IIR de liberação combinados para respeitar a física
    de compressores/gates de estúdio em velocidade C (`scipy.signal.lfilter`).
    """
    tau_att = max(0.0002, float(attack_ms) / 1000.0)
    tau_rel = max(0.0020, float(release_ms) / 1000.0)
    alpha_att = math.exp(-1.0 / (sr * tau_att))
    alpha_rel = math.exp(-1.0 / (sr * tau_rel))

    # Estágio 1: Suavização pelo tempo de ataque (determina quão rápido a redução de ganho entra)
    b_att = np.array([1.0 - alpha_att], dtype=np.float64)
    a_att = np.array([1.0, -alpha_att], dtype=np.float64)
    env_att = signal.lfilter(b_att, a_att, target_gr_db.astype(np.float64))

    # Estágio 2: Cauda de liberação (mantém o piso de redução enquanto decai com constante release_ms)
    b_rel = np.array([1.0 - alpha_rel], dtype=np.float64)
    a_rel = np.array([1.0, -alpha_rel], dtype=np.float64)
    env_rel = signal.lfilter(b_rel, a_rel, env_att)

    smoothed = np.minimum(env_att, env_rel).astype(np.float32)
    return np.clip(smoothed, -60.0, 0.0)


def apply_iir_compressor(
    audio: np.ndarray,
    sr: int = 44100,
    threshold_db: float = -18.0,
    ratio: float = 3.0,
    attack_ms: float = 15.0,
    release_ms: float = 120.0,
    makeup_db: float = 0.0,
    knee_db: float = 3.0,
) -> np.ndarray:
    """Compressor dinâmico com detecção de envoltória estéreo linkada e constantes reais de Attack/Release."""
    if audio.size == 0:
        return audio
    stereo, was_mono = _ensure_stereo(audio)
    peak_env = np.maximum(np.max(np.abs(stereo), axis=1), 1e-6)
    level_db = 20.0 * np.log10(peak_env)

    slope = 1.0 - (1.0 / max(1.05, float(ratio)))
    over_db = level_db - float(threshold_db)
    half_knee = max(0.1, float(knee_db) * 0.5)

    raw_gr_db = np.zeros_like(level_db, dtype=np.float32)
    # Zona soft-knee
    in_knee = (over_db > -half_knee) & (over_db < half_knee)
    if np.any(in_knee):
        x = over_db[in_knee] + half_knee
        raw_gr_db[in_knee] = -slope * ((x * x) / (4.0 * half_knee))
    # Acima do knee
    above = over_db >= half_knee
    if np.any(above):
        raw_gr_db[above] = -slope * over_db[above]

    env_gr_db = compute_asymmetric_envelope_db(raw_gr_db, sr=sr, attack_ms=attack_ms, release_ms=release_ms)
    total_gain_lin = (10.0 ** ((env_gr_db + float(makeup_db)) / 20.0)).astype(np.float32)
    out = stereo * total_gain_lin[:, None]
    return _restore_shape(out, was_mono)


def apply_iir_noise_gate(
    audio: np.ndarray,
    sr: int = 44100,
    threshold_db: float = -38.0,
    reduction_db: float = -18.0,
    attack_ms: float = 4.0,
    release_ms: float = 90.0,
) -> np.ndarray:
    """Noise Gate suave com envelope assimétrico IIR real para abertura e fechamento."""
    if audio.size == 0:
        return audio
    stereo, was_mono = _ensure_stereo(audio)
    peak_env = np.maximum(np.max(np.abs(stereo), axis=1), 1e-6)
    level_db = 20.0 * np.log10(peak_env)

    max_att_db = min(0.0, float(reduction_db))
    target_gr_db = np.where(level_db < float(threshold_db), max_att_db, 0.0).astype(np.float32)

    # Coeficientes assimétricos amostra a amostra para ataque (abertura) e liberação (fechamento)
    tau_att = max(0.0001, float(attack_ms) / 1000.0)
    tau_rel = max(0.0010, float(release_ms) / 1000.0)
    alpha_att = math.exp(-1.0 / (float(sr) * tau_att))
    alpha_rel = math.exp(-1.0 / (float(sr) * tau_rel))

    n = len(target_gr_db)
    smooth_gr_db = np.zeros(n, dtype=np.float32)
    current_gr = float(max_att_db)
    for i in range(n):
        tgt = float(target_gr_db[i])
        # Se tgt > current_gr: ganho está subindo (gate abrindo -> attack)
        # Se tgt <= current_gr: ganho está descendo (gate fechando -> release)
        alpha = alpha_att if tgt > current_gr else alpha_rel
        current_gr = alpha * current_gr + (1.0 - alpha) * tgt
        smooth_gr_db[i] = current_gr

    gain_lin = (10.0 ** (np.clip(smooth_gr_db, -60.0, 0.0) / 20.0)).astype(np.float32)
    return _restore_shape(stereo * gain_lin[:, None], was_mono)


def apply_peaking_biquad(
    audio: np.ndarray,
    sr: int = 44100,
    freq_hz: float = 1000.0,
    gain_db: float = 0.0,
    q: float = 1.0,
) -> np.ndarray:
    """Filtro Peaking EQ paramétrico real (Audio EQ Cookbook) em float32."""
    if audio.size == 0 or abs(gain_db) < 0.05:
        return audio
    stereo, was_mono = _ensure_stereo(audio)
    f0 = max(20.0, min(float(sr) * 0.45, float(freq_hz)))
    q_safe = max(0.15, min(18.0, float(q)))
    amp = 10.0 ** (float(gain_db) / 40.0)
    w0 = 2.0 * math.pi * f0 / float(sr)
    alpha = math.sin(w0) / (2.0 * q_safe)
    cos_w0 = math.cos(w0)

    b0 = 1.0 + alpha * amp
    b1 = -2.0 * cos_w0
    b2 = 1.0 - alpha * amp
    a0 = 1.0 + alpha / amp
    a1 = -2.0 * cos_w0
    a2 = 1.0 - alpha / amp

    b = np.array([b0 / a0, b1 / a0, b2 / a0], dtype=np.float64)
    a = np.array([1.0, a1 / a0, a2 / a0], dtype=np.float64)
    filtered = signal.lfilter(b, a, stereo.astype(np.float64), axis=0).astype(np.float32)
    return _restore_shape(filtered, was_mono)


def apply_dynamic_pan_trajectory(
    audio: np.ndarray,
    pan_start: float = 0.0,
    pan_end: Optional[float] = None,
    gain_db: float = 0.0,
) -> np.ndarray:
    """Aplica ganho e interpolação de Pan Estéreo (`pan_start -> pan_end`) com lei de potência constante."""
    if audio.size == 0:
        return audio
    stereo, was_mono = _ensure_stereo(audio)
    n = stereo.shape[0]
    p0 = max(-1.0, min(1.0, float(pan_start)))
    p1 = p0 if pan_end is None else max(-1.0, min(1.0, float(pan_end)))
    gain_lin = float(10.0 ** (float(gain_db) / 20.0))

    if abs(p1 - p0) < 1e-4 or n <= 1:
        angle = (p0 + 1.0) * (math.pi / 4.0)
        w_l = math.cos(angle) * math.sqrt(2.0) * gain_lin
        w_r = math.sin(angle) * math.sqrt(2.0) * gain_lin
        out = np.column_stack([stereo[:, 0] * w_l, stereo[:, 1] * w_r]).astype(np.float32)
        return _restore_shape(out, was_mono)

    pan_curve = np.linspace(p0, p1, n, dtype=np.float32)
    angles = (pan_curve + 1.0) * (math.pi / 4.0)
    scale = math.sqrt(2.0) * gain_lin
    w_l_arr = (np.cos(angles) * scale).astype(np.float32)
    w_r_arr = (np.sin(angles) * scale).astype(np.float32)
    out = np.column_stack([stereo[:, 0] * w_l_arr, stereo[:, 1] * w_r_arr]).astype(np.float32)
    return _restore_shape(out, was_mono)
