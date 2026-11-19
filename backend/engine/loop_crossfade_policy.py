# Role: policy
"""Políticas puras de repetição contínua (equal-power crossfade) e transição cruzada entre eventos."""

from __future__ import annotations

import math
from typing import List, Optional, Tuple

import numpy as np

from backend.engine.true_peak_limiter_policy import coerce_stereo_f32


def _sanitize_stereo(signal_data: np.ndarray) -> np.ndarray:
    """Converte sinal de entrada para matriz float32 estéreo finita."""
    stereo, _, _ = coerce_stereo_f32(signal_data)
    return stereo


def _apply_soft_headroom(sig: np.ndarray, threshold: float = 0.90, ceiling: float = 0.98) -> np.ndarray:
    """Atenua picos acima do limiar com curva soft-knee tanh contínua sem hard clip."""
    clean = np.nan_to_num(sig, copy=False, nan=0.0, posinf=ceiling, neginf=-ceiling).astype(np.float32)
    abs_x = np.abs(clean)
    over = abs_x > threshold
    if not np.any(over):
        return clean
    margin = max(1e-4, ceiling - threshold)
    out = clean.copy()
    excess = (abs_x[over] - threshold) / margin
    out[over] = np.sign(clean[over]) * (threshold + margin * np.tanh(excess))
    return out.astype(np.float32)


def render_seamless_loop(
    signal_stereo: np.ndarray,
    target_samples: int,
    sample_rate: int = 44100,
    crossfade_ms: int = 200,
) -> np.ndarray:
    """Repete sinal estéreo até `target_samples` com equal-power crossfade nas emendas."""
    n_target = int(target_samples) if math.isfinite(float(target_samples)) else 0
    if n_target <= 0:
        return np.zeros((0, 2), dtype=np.float32)

    src = _sanitize_stereo(signal_stereo)
    src_len = src.shape[0]
    if src_len == 0:
        return np.zeros((n_target, 2), dtype=np.float32)
    if n_target <= src_len:
        return src[:n_target].copy()

    sr = int(sample_rate) if (sample_rate and math.isfinite(float(sample_rate)) and sample_rate > 0) else 44100
    xfade_req_ms = max(0, int(crossfade_ms)) if math.isfinite(float(crossfade_ms)) else 200
    xfade_samp = int(round(sr * (xfade_req_ms / 1000.0)))
    max_allowed = max(0, src_len // 4)
    xfade_samp = min(xfade_samp, max_allowed)

    if xfade_samp <= 1 or src_len < 8:
        repeats = (n_target // src_len) + 1
        return np.tile(src, (repeats, 1))[:n_target].astype(np.float32)

    step = src_len - xfade_samp
    if step <= 0:
        repeats = (n_target // src_len) + 1
        return np.tile(src, (repeats, 1))[:n_target].astype(np.float32)

    t = np.linspace(0.0, 0.5 * np.pi, xfade_samp, dtype=np.float32)
    fade_out = np.cos(t)[:, None]
    fade_in = np.sin(t)[:, None]

    out = np.zeros((n_target, 2), dtype=np.float32)
    first_copy = min(n_target, src_len)
    out[:first_copy] = src[:first_copy]

    write_pos = step
    while write_pos < n_target:
        # Zona de sobreposição no fim do bloco anterior + início do próximo ciclo
        ov_len = min(xfade_samp, n_target - write_pos)
        if ov_len > 0:
            ov_mix = (
                out[write_pos : write_pos + ov_len] * fade_out[:ov_len]
                + src[:ov_len] * fade_in[:ov_len]
            )
            ov_peak = float(np.max(np.abs(ov_mix)))
            if ov_peak > 0.94 and ov_len > 2:
                # Preserva headroom dinâmico na costura em sino sem ceifar em ±0.99
                bell = np.sin(np.linspace(0.0, math.pi, ov_len, dtype=np.float32))[:, None]
                gain_dip = 1.0 - bell * max(0.0, 1.0 - (0.94 / ov_peak))
                ov_mix = ov_mix * gain_dip
            out[write_pos : write_pos + ov_len] = ov_mix
        tail_start = write_pos + ov_len
        if tail_start < n_target and ov_len < src_len:
            rem_src = src_len - ov_len
            rem_copy = min(rem_src, n_target - tail_start)
            if rem_copy > 0:
                out[tail_start : tail_start + rem_copy] = src[ov_len : ov_len + rem_copy]
        write_pos += step

    return _apply_soft_headroom(out, threshold=0.90, ceiling=0.98)


def resolve_same_layer_auto_crossfade_end_ms(
    events_windows: List[Tuple[str, str, int, int, Optional[str], str]],
    target_event_id: str,
    crossfade_ms: int = 1200,
) -> Optional[int]:
    """
    Calcula o término automático por crossfade quando outro evento ativo da mesma camada
    entra posteriormente na mesma cena.

    Cada item de `events_windows` tem o formato:
        (event_id, layer_value, start_ms, muted_flag_int, end_anchor_word_id, entry_mode)
    """
    target_row = next((row for row in events_windows if row[0] == target_event_id), None)
    if target_row is None:
        return None

    _, tgt_layer, tgt_start, tgt_muted, tgt_end_anchor, _ = target_row
    if tgt_muted or tgt_end_anchor:
        return None
    if tgt_layer not in ("AMBIENCE", "MUSIC"):
        return None

    next_starts: List[int] = []
    for ev_id, layer_val, st_ms, is_muted, _end_w, entry_mode in events_windows:
        if ev_id == target_event_id or is_muted:
            continue
        if layer_val != tgt_layer:
            continue
        if str(entry_mode or "RIPPLE").strip().upper() == "OVERLAP":
            continue
        if st_ms > tgt_start:
            next_starts.append(int(st_ms))

    if not next_starts:
        return None

    earliest_next = min(next_starts)
    xfade_ms = max(0, min(2500, int(crossfade_ms or 0)))
    return max(tgt_start + 50, earliest_next + xfade_ms)
