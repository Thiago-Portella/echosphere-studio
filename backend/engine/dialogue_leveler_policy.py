# Role: policy
"""Política pura de direção vocal: léxico fonético, Auto-Level dramático, micro-pausa e comping."""

from __future__ import annotations

import math
import re
from typing import Dict, List, Optional, Tuple
import numpy as np

from backend.engine.room_tone_policy import extract_room_tone_footprint, generate_room_tone_fill
from backend.engine.true_peak_limiter_policy import coerce_stereo_f32
from backend.models.project import WordToken

_WHISPER_TAGS = ("whisper", "whispers", "whispering", "sussurrando", "sussurro", "murmuring", "softly")
_SHOUT_TAGS = ("shout", "shouting", "screaming", "yelling", "gritando", "berrando")
_TAG_SPLIT_RE = re.compile(r"(\[[^\]]+\])")


def apply_pronunciation_lexicon(text: str, lexicon: Dict[str, str]) -> str:
    """Aplica substituições fonéticas apenas ao texto enviado para síntese, preservando tags [...]."""
    raw = str(text or "")
    if not lexicon or not raw.strip():
        return raw
    clean_entries = [
        (str(k).strip(), str(v).strip())
        for k, v in lexicon.items()
        if str(k).strip() and str(v).strip()
    ]
    if not clean_entries:
        return raw
    clean_entries.sort(key=lambda pair: len(pair[0]), reverse=True)
    patterns = [
        (re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE), repl)
        for term, repl in clean_entries
    ]

    parts = _TAG_SPLIT_RE.split(raw)
    out_parts: List[str] = []
    for part in parts:
        if part.startswith("[") and part.endswith("]"):
            out_parts.append(part)
            continue
        seg = part
        for pat, repl in patterns:
            seg = pat.sub(repl, seg)
        out_parts.append(seg)
    return "".join(out_parts)


def compute_dramatic_auto_level_gain(
    measured_lufs: float,
    target_lufs: float,
    text_with_tags: str,
    distance_pct: float = 0.0,
    current_gain_db: float = 0.0,
) -> float:
    """Calcula novo ganho em dB alinhando presença vocal mas preservando sussurros, gritos e distância."""
    m_lufs = float(measured_lufs if math.isfinite(measured_lufs) else -24.0)
    t_lufs = float(target_lufs if math.isfinite(target_lufs) else -18.0)
    cur_db = float(current_gain_db if math.isfinite(current_gain_db) else 0.0)
    dist = max(0.0, min(100.0, float(distance_pct if math.isfinite(distance_pct) else 0.0)))

    dramatic_offset = 0.0
    lower_txt = (text_with_tags or "").lower()
    tags = " ".join(re.findall(r"\[([^\]]+)\]", lower_txt))
    if any(tok in tags for tok in _WHISPER_TAGS):
        dramatic_offset -= 6.0
    if any(tok in tags for tok in _SHOUT_TAGS):
        dramatic_offset += 3.0
    if dist > 1.0:
        dramatic_offset -= 8.0 * (dist / 100.0)

    desired_lufs = t_lufs + dramatic_offset
    delta = desired_lufs - m_lufs
    return round(max(-24.0, min(18.0, cur_db + delta)), 2)


def _snap_zero(stereo: np.ndarray, idx: int, radius: int = 140) -> int:
    n = stereo.shape[0]
    if n < 4:
        return max(0, min(n, idx))
    c = max(0, min(n - 1, idx))
    lo, hi = max(1, c - radius), min(n - 1, c + radius)
    mono = 0.5 * (stereo[lo:hi, 0] + stereo[lo:hi, 1])
    if mono.size < 2:
        return c
    crossings = np.where(np.signbit(mono[:-1]) != np.signbit(mono[1:]))[0]
    if crossings.size > 0:
        return lo + int(crossings[np.argmin(np.abs((lo + crossings) - c))])
    return lo + int(np.argmin(np.abs(mono)))


def splice_intra_line_word_pause(
    audio: np.ndarray,
    words: List[WordToken],
    line_start_ms: int,
    target_word_idx: int,
    delta_ms: int,
    sample_rate: int = 44100,
) -> Tuple[np.ndarray, List[WordToken], int]:
    """Insere ou reduz pausa com Room Tone suave do take antes da palavra `target_word_idx >= 1`."""
    clean, _, _ = coerce_stereo_f32(audio)
    if target_word_idx < 1 or target_word_idx >= len(words) or delta_ms == 0 or clean.shape[0] < 32:
        return clean, [w.model_copy() for w in words], 0

    sr = max(8000, int(sample_rate))
    w_prev = words[target_word_idx - 1]
    w_curr = words[target_word_idx]
    rel_prev_end = max(0, int(w_prev.end_ms) - int(line_start_ms))
    rel_curr_start = max(rel_prev_end, int(w_curr.start_ms) - int(line_start_ms))
    gap_ms = max(0, rel_curr_start - rel_prev_end)

    fade_n = max(4, min(int(sr * 0.008), clean.shape[0] // 8))
    updated = [w.model_copy() for w in words]

    if delta_ms > 0:
        ins_ms = min(4000, int(delta_ms))
        ins_samp = max(16, int(sr * (ins_ms / 1000.0)))
        split_samp = _snap_zero(clean, min(clean.shape[0] - 1, int(sr * (rel_curr_start / 1000.0))))
        footprint = extract_room_tone_footprint(clean, sr=sr, window_ms=100)
        if footprint.size == 0 or float(np.max(np.abs(footprint))) < 1e-6:
            fp_n = max(256, int(sr * 0.100))
            t_fp = np.arange(fp_n, dtype=np.float32) / float(sr)
            bed = (1.6e-4 * np.sin(2.0 * np.pi * 85.0 * t_fp) + 8.0e-5 * np.sin(2.0 * np.pi * 170.0 * t_fp)).astype(np.float32)
            footprint = np.column_stack([bed, bed]).astype(np.float32)
        room = generate_room_tone_fill(footprint, ins_samp, sr=sr)
        left = clean[:split_samp].copy()
        right = clean[split_samp:].copy()
        if left.shape[0] >= fade_n:
            left[-fade_n:] *= np.linspace(1.0, 0.0, fade_n, dtype=np.float32)[:, None]
        if right.shape[0] >= fade_n:
            right[:fade_n] *= np.linspace(0.0, 1.0, fade_n, dtype=np.float32)[:, None]
        merged = np.vstack([left, room, right]).astype(np.float32)
        applied_ms = int(round((ins_samp / float(sr)) * 1000.0))
        for i in range(target_word_idx, len(updated)):
            updated[i].start_ms += applied_ms
            updated[i].end_ms += applied_ms
        return merged, updated, applied_ms

    max_cut_ms = max(0, gap_ms - 15)
    cut_ms = min(max_cut_ms, abs(int(delta_ms)))
    if cut_ms < 10:
        return clean, updated, 0
    s0 = _snap_zero(clean, int(sr * ((rel_prev_end + 8) / 1000.0)))
    s1 = _snap_zero(clean, int(sr * ((rel_prev_end + 8 + cut_ms) / 1000.0)))
    if s1 <= s0 + 8:
        return clean, updated, 0
    left = clean[:s0].copy()
    right = clean[s1:].copy()
    cf = min(fade_n, left.shape[0], right.shape[0])
    if cf > 2:
        t = np.linspace(0.0, math.pi * 0.5, cf, dtype=np.float32)[:, None]
        cross = left[-cf:] * np.cos(t) + right[:cf] * np.sin(t)
        merged = np.vstack([left[:-cf], cross, right[cf:]]).astype(np.float32)
    else:
        merged = np.vstack([left, right]).astype(np.float32)
    removed_samples = max(0, int(clean.shape[0] - merged.shape[0]))
    removed_ms = int(round((removed_samples / float(sr)) * 1000.0))
    for i in range(target_word_idx, len(updated)):
        updated[i].start_ms = max(w_prev.end_ms + 10, updated[i].start_ms - removed_ms)
        updated[i].end_ms = max(updated[i].start_ms + 30, updated[i].end_ms - removed_ms)
    return merged, updated, -removed_ms


def comp_word_range_between_takes(
    primary_audio: np.ndarray,
    primary_words: List[WordToken],
    donor_audio: np.ndarray,
    donor_words: List[WordToken],
    line_start_ms: int,
    start_word_idx: int,
    end_word_idx: int,
    sample_rate: int = 44100,
    donor_line_start_ms: Optional[int] = None,
) -> Tuple[np.ndarray, List[WordToken]]:
    """Substitui o trecho [start_word_idx..end_word_idx] pelo áudio equivalente do take doador."""
    p_sig, _, _ = coerce_stereo_f32(primary_audio)
    d_sig, _, _ = coerce_stereo_f32(donor_audio)
    if not primary_words or not donor_words or p_sig.shape[0] < 32 or d_sig.shape[0] < 32:
        return p_sig, [w.model_copy() for w in primary_words]

    sr = max(8000, int(sample_rate))
    a = max(0, min(len(primary_words) - 1, int(start_word_idx)))
    b = max(a, min(len(primary_words) - 1, int(end_word_idx)))
    da = min(a, len(donor_words) - 1)
    db = max(da, min(len(donor_words) - 1, b))

    p0 = _snap_zero(p_sig, int(sr * (max(0, primary_words[a].start_ms - line_start_ms) / 1000.0)))
    p1 = _snap_zero(p_sig, int(sr * (max(10, primary_words[b].end_ms - line_start_ms) / 1000.0)))
    d_dur_ms = int((d_sig.shape[0] / float(sr)) * 1000.0)
    if donor_line_start_ms is not None:
        d_base = int(donor_line_start_ms)
    elif donor_words[0].start_ms >= line_start_ms and (donor_words[-1].end_ms - line_start_ms) <= d_dur_ms + 150:
        d_base = int(line_start_ms)
    else:
        d_base = int(donor_words[0].start_ms)
    d_rel_start = max(0, donor_words[da].start_ms - d_base)
    d_rel_end = max(d_rel_start + 30, donor_words[db].end_ms - d_base)
    d0 = _snap_zero(d_sig, min(d_sig.shape[0] - 1, int(sr * (d_rel_start / 1000.0))))
    d1 = _snap_zero(d_sig, min(d_sig.shape[0], int(sr * (d_rel_end / 1000.0))))
    if d1 <= d0 + 8:
        return p_sig, [w.model_copy() for w in primary_words]

    left, mid, right = p_sig[:p0].copy(), d_sig[d0:d1].copy(), p_sig[p1:].copy()
    cf = max(4, int(sr * 0.015))
    if left.shape[0] > cf and mid.shape[0] > cf:
        t = np.linspace(0.0, math.pi * 0.5, cf, dtype=np.float32)[:, None]
        front = np.vstack([left[:-cf], left[-cf:] * np.cos(t) + mid[:cf] * np.sin(t), mid[cf:]]).astype(np.float32)
    else:
        front = np.vstack([left, mid]).astype(np.float32)
    if front.shape[0] > cf and right.shape[0] > cf:
        t = np.linspace(0.0, math.pi * 0.5, cf, dtype=np.float32)[:, None]
        merged = np.vstack([front[:-cf], front[-cf:] * np.cos(t) + right[:cf] * np.sin(t), right[cf:]]).astype(np.float32)
    else:
        merged = np.vstack([front, right]).astype(np.float32)

    old_span_ms = max(20, primary_words[b].end_ms - primary_words[a].start_ms)
    shift_ms = int(round(((merged.shape[0] - p_sig.shape[0]) / float(sr)) * 1000.0))
    new_span_ms = max(20, old_span_ms + shift_ms)
    updated = [w.model_copy() for w in primary_words]
    seg_start = updated[a].start_ms
    n_tok = max(1, b - a + 1)
    for i in range(a, b + 1):
        updated[i].start_ms = seg_start + int(round(new_span_ms * (float(i - a) / float(n_tok))))
        updated[i].end_ms = max(updated[i].start_ms + 30, seg_start + int(round(new_span_ms * (float(i - a + 1) / float(n_tok)))))
    for i in range(b + 1, len(updated)):
        updated[i].start_ms = max(0, updated[i].start_ms + shift_ms)
        updated[i].end_ms = max(updated[i].start_ms + 30, updated[i].end_ms + shift_ms)
    return np.clip(merged, -0.98, 0.98).astype(np.float32), updated
