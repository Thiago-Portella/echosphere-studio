# Role: policy
"""Política pura de acústica real por cena: geração de IRs, convolução e atenuação por distância."""

from __future__ import annotations

import math
from typing import Dict, Tuple
import numpy as np
from scipy import signal

from backend.engine.true_peak_limiter_policy import coerce_stereo_f32

_ENV_IR_SPECS: Dict[str, Tuple[float, float, float, int]] = {
    "estudio seco (booth)": (0.14, 0.08, 6800.0, 11),
    "quarto neutro": (0.36, 0.14, 5200.0, 23),
    "sala de estar": (0.55, 0.19, 4400.0, 37),
    "salao amplo (hall)": (1.25, 0.28, 3800.0, 53),
    "caverna / subterraneo": (2.10, 0.36, 2600.0, 71),
    "rua / exterior aberto": (0.42, 0.12, 3200.0, 89),
    "interior de veiculo": (0.22, 0.16, 2900.0, 103),
    "catedral / igreja": (2.80, 0.40, 3400.0, 131),
    "taverna de madeira": (0.78, 0.24, 3900.0, 149),
}


def _norm_ascii(text: str) -> str:
    rep = (
        ("á", "a"), ("à", "a"), ("ã", "a"), ("â", "a"),
        ("é", "e"), ("ê", "e"), ("í", "i"), ("ó", "o"),
        ("ô", "o"), ("õ", "o"), ("ú", "u"), ("ç", "c"),
    )
    out = (text or "").strip().lower()
    for a, b in rep:
        out = out.replace(a, b)
    return out


def resolve_scene_ir_spec(environment_preset: str) -> Tuple[float, float, float, int]:
    """Retorna (rt60_sec, early_level, damping_hz, seed) para o ambiente acústico da cena."""
    key = _norm_ascii(environment_preset)
    if key in _ENV_IR_SPECS:
        return _ENV_IR_SPECS[key]
    for name, spec in _ENV_IR_SPECS.items():
        if name.split(" ")[0] in key:
            return spec
    return _ENV_IR_SPECS["quarto neutro"]


def build_synthetic_scene_ir(environment_preset: str, sample_rate: int = 44100) -> np.ndarray:
    """Sintetiza resposta ao impulso estéreo binaural determinística para o ambiente da cena."""
    sr = max(8000, int(sample_rate))
    rt60_s, early_gain, damping_hz, seed = resolve_scene_ir_spec(environment_preset)
    ir_len = max(256, min(sr * 3, int(sr * min(2.4, rt60_s * 1.1))))
    rng = np.random.default_rng(seed)

    # Cauda difusa estéreo descorrelacionada com decaimento exponencial
    t = np.arange(ir_len, dtype=np.float32) / float(sr)
    tau = max(0.05, rt60_s / 6.907755)
    decay_env = np.exp(-t / tau).astype(np.float32)
    noise_l = rng.standard_normal(ir_len).astype(np.float32)
    noise_r = rng.standard_normal(ir_len).astype(np.float32)
    ir = np.column_stack([noise_l * decay_env * 0.22, noise_r * decay_env * 0.22]).astype(np.float32)

    # Primeiras reflexões assimétricas por canal (efeito sala real sem filtro pente duro)
    tap_ms_l = (7.0, 14.5, 23.0, 34.0, 48.0)
    tap_ms_r = (9.5, 17.0, 27.5, 39.0, 54.0)
    for idx, ms in enumerate(tap_ms_l):
        pos = int(sr * (ms / 1000.0))
        if pos < ir_len:
            ir[pos, 0] += float(early_gain * (0.78 ** idx))
    for idx, ms in enumerate(tap_ms_r):
        pos = int(sr * (ms / 1000.0))
        if pos < ir_len:
            ir[pos, 1] += float(early_gain * (0.76 ** idx))

    cutoff = max(600.0, min(float(sr) * 0.45, float(damping_hz)))
    sos = signal.butter(2, cutoff, btype="lowpass", fs=sr, output="sos")
    ir[:, 0] = signal.sosfilt(sos, ir[:, 0]).astype(np.float32)
    ir[:, 1] = signal.sosfilt(sos, ir[:, 1]).astype(np.float32)

    energy = float(np.sqrt(np.mean(np.sum(ir ** 2, axis=1)) * ir_len))
    if energy > 1e-5:
        ir *= min(1.8, 0.85 / energy)
    return np.nan_to_num(ir, nan=0.0, posinf=0.0, neginf=0.0).astype(np.float32)


def compute_distance_acoustic_send(
    distance_pct: float,
    base_scene_wet_pct: float = 18.0,
) -> Tuple[float, float, float]:
    """Calcula (direct_gain, wet_send_ratio, air_lowpass_hz) a partir da distância 0..100%."""
    dist = max(0.0, min(100.0, float(distance_pct if math.isfinite(distance_pct) else 0.0))) / 100.0
    base_wet = max(0.0, min(100.0, float(base_scene_wet_pct if math.isfinite(base_scene_wet_pct) else 18.0))) / 100.0

    direct_gain = max(0.22, 1.0 - 0.68 * (dist ** 0.85))
    wet_send_ratio = min(0.95, base_wet * (0.55 + 2.4 * dist) + 0.18 * dist)
    air_lowpass_hz = max(1800.0, 18500.0 * ((2200.0 / 18500.0) ** dist))
    return float(direct_gain), float(wet_send_ratio), float(air_lowpass_hz)


def apply_distance_air_absorption(
    audio: np.ndarray,
    distance_pct: float,
    sample_rate: int = 44100,
) -> np.ndarray:
    """Aplica absorção progressiva de altas frequências e redução direta conforme distância."""
    if audio is None or np.asarray(audio).size == 0:
        return np.zeros((0, 2), dtype=np.float32)
    clean, _, _ = coerce_stereo_f32(audio)
    if clean.shape[0] == 0:
        return clean
    dist = max(0.0, min(100.0, float(distance_pct if math.isfinite(distance_pct) else 0.0)))
    if dist <= 1.0:
        return clean.astype(np.float32)

    direct_gain, _, cutoff = compute_distance_acoustic_send(dist)
    sr = max(8000, int(sample_rate))
    nyq = sr * 0.45
    if cutoff < nyq:
        sos = signal.butter(1, max(300.0, cutoff), btype="lowpass", fs=sr, output="sos")
        filt = np.column_stack([
            signal.sosfilt(sos, clean[:, 0]),
            signal.sosfilt(sos, clean[:, 1]),
        ]).astype(np.float32)
    else:
        filt = clean
    return np.nan_to_num(filt * direct_gain, nan=0.0, posinf=0.98, neginf=-0.98).astype(np.float32)


def apply_scene_ir_convolution(
    dry_signal: np.ndarray,
    ir_stereo: np.ndarray,
    wet_send_ratio: float,
    predelay_ms: int = 12,
    sample_rate: int = 44100,
    tail_samples: int = 0,
) -> np.ndarray:
    """Convolui o sinal de cena em blocos (Overlap-Add) preservando comprimento consistente com spillover."""
    if dry_signal is None or np.asarray(dry_signal).size == 0:
        return np.zeros((0, 2), dtype=np.float32)
    dry, _, _ = coerce_stereo_f32(dry_signal)
    dry_len = dry.shape[0]
    if dry_len == 0:
        return dry

    extra_tail = max(0, int(tail_samples))
    target_len = dry_len + extra_tail
    out = np.zeros((target_len, 2), dtype=np.float32)
    out[:dry_len] = dry

    if ir_stereo is None or np.asarray(ir_stereo).size == 0:
        return np.clip(out, -0.98, 0.98).astype(np.float32)
    ir, _, _ = coerce_stereo_f32(ir_stereo)
    if ir.shape[0] == 0:
        return np.clip(out, -0.98, 0.98).astype(np.float32)

    wet_mix = max(0.0, min(1.0, float(wet_send_ratio if math.isfinite(wet_send_ratio) else 0.18)))
    if wet_mix <= 1e-4 or not np.any(dry):
        return np.clip(out, -0.98, 0.98).astype(np.float32)

    sr = max(8000, int(sample_rate))
    delay_samp = max(0, int(sr * (max(0, int(predelay_ms)) / 1000.0)))
    if delay_samp >= target_len:
        return np.clip(out, -0.98, 0.98).astype(np.float32)

    block_size = 65536
    ir_l = ir[:, 0]
    ir_r = ir[:, 1]
    for s0 in range(0, dry_len, block_size):
        w0 = delay_samp + s0
        if w0 >= target_len:
            break
        s1 = min(dry_len, s0 + block_size)
        blk_dry = dry[s0:s1]
        if not np.any(blk_dry):
            continue
        conv_l = signal.fftconvolve(blk_dry[:, 0], ir_l, mode="full")
        conv_r = signal.fftconvolve(blk_dry[:, 1], ir_r, mode="full")
        w1 = min(target_len, w0 + conv_l.shape[0])
        span = w1 - w0
        if span > 0:
            out[w0:w1, 0] += (conv_l[:span] * wet_mix).astype(np.float32)
            out[w0:w1, 1] += (conv_r[:span] * wet_mix).astype(np.float32)

    return np.clip(np.nan_to_num(out, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98).astype(np.float32)


def resolve_chain_distance_pct(spatial_preset: Any, primary_chain: Any = None, cast_chain: Any = None) -> float:
    """Extrai a distância contínua (0..100%) do Pintor Acústico na cadeia ou do preset espacial."""
    for chain in (primary_chain, cast_chain):
        for inst in (chain or []):
            if getattr(inst, "plugin_id", "") == "native.acoustic_painter" and not getattr(inst, "bypassed", False):
                pmap = {getattr(p, "id", ""): float(getattr(p, "value", 0.0) or 0.0) for p in (getattr(inst, "parameters", None) or [])}
                d0 = pmap.get("distance_start_pct", 0.0)
                d1 = pmap.get("distance_end_pct", d0)
                if d0 > 1e-4 or d1 > 1e-4:
                    return max(0.0, min(100.0, 0.5 * (d0 + d1)))
    sp_str = getattr(spatial_preset, "value", str(spatial_preset or "CENTER_CLOSE")).upper()
    if sp_str in ("LEFT_FAR", "RIGHT_FAR"):
        return 75.0
    if sp_str == "OUTSIDE_ROOM":
        return 85.0
    if sp_str in ("MOVE_FAR_TO_CLOSE", "MOVE_CLOSE_TO_FAR"):
        return 50.0
    return 8.0
