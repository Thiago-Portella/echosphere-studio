# Role: policy
"""Política pura de auto-cura de alinhamento e reconstrução monotônica de trechos regenerados."""

from __future__ import annotations

from typing import List, Sequence, Set, Tuple

from backend.models.project import WordToken
from backend.services.elevenlabs_anchor_policy import match_word_ids_prioritizing_anchors


def heal_track_words_alignment(
    trk_words: List[WordToken],
    ref_words: Sequence[WordToken],
    line_start_ms: int,
    base_abs_ms: int,
    src_dur_ms: int,
) -> None:
    """Realinha `trk_words` apenas se realmente extrapolarem `[base_abs_ms, base_abs_ms + src_dur_ms]`."""
    if not trk_words or src_dur_ms <= 0:
        return
    max_valid_end = base_abs_ms + src_dur_ms + 250
    out_of_bounds = (
        trk_words[0].start_ms < base_abs_ms
        or trk_words[0].start_ms >= base_abs_ms + src_dur_ms
        or trk_words[-1].end_ms > max_valid_end
    )
    if not out_of_bounds:
        return
    span_ms = max(40, trk_words[-1].end_ms - trk_words[0].start_ms)
    ref_rel = (ref_words[0].start_ms - line_start_ms) if ref_words else 80
    if ref_rel < 0 or ref_rel >= src_dur_ms:
        ref_rel = 80
    first_rel_ref = max(0, min(ref_rel, max(0, src_dur_ms - span_ms)))
    shift_fix = (base_abs_ms + first_rel_ref) - trk_words[0].start_ms
    for w in trk_words:
        w.start_ms = max(base_abs_ms, w.start_ms + shift_fix)
        w.end_ms = max(w.start_ms + 40, w.end_ms + shift_fix)


def reconstruct_spliced_segment_words(
    base_words: Sequence[WordToken],
    i: int,
    j: int,
    seg_timings: Sequence[Tuple[str, int, int]],
    base_abs_ms: int,
    mid_start_ms: float,
    trim_s_ms: int,
    delta_ms: int,
    anchored_ids: Set[str],
    id_prefix: str,
) -> Tuple[List[WordToken], List[WordToken], List[WordToken]]:
    """Reconstrói `(all_words, old_sel, new_mid_tokens)` com monotonicidade estrita e sem misturar IDs."""
    before_words = [w.model_copy(deep=True) for w in base_words[:i]]
    old_sel = [w.model_copy(deep=True) for w in base_words[i : j + 1]]
    after_words = [w.model_copy(deep=True) for w in base_words[j + 1 :]]

    mid_texts = [w_txt for w_txt, _, _ in seg_timings]
    mid_ids = match_word_ids_prioritizing_anchors(old_sel, mid_texts, anchored_ids, id_prefix)

    new_mid_tokens: List[WordToken] = []
    for tok_id, (w_txt, rel_s, rel_e) in zip(mid_ids, seg_timings):
        abs_s = max(base_abs_ms, int(round(base_abs_ms + mid_start_ms + (rel_s - trim_s_ms))))
        abs_e = max(abs_s + 40, int(round(base_abs_ms + mid_start_ms + (rel_e - trim_s_ms))))
        new_mid_tokens.append(WordToken(id=tok_id, text=w_txt, start_ms=abs_s, end_ms=abs_e, confidence=0.99))

    prev_end = max(base_abs_ms, before_words[-1].end_ms) if before_words else base_abs_ms
    for tok in new_mid_tokens:
        if tok.start_ms < prev_end:
            tok.start_ms = prev_end
        if tok.end_ms < tok.start_ms + 40:
            tok.end_ms = tok.start_ms + 40
        prev_end = tok.end_ms

    for w in after_words:
        w.start_ms = max(base_abs_ms, w.start_ms + delta_ms)
        w.end_ms = max(w.start_ms + 40, w.end_ms + delta_ms)

    if after_words and new_mid_tokens and new_mid_tokens[-1].end_ms > after_words[0].start_ms:
        if after_words[0].start_ms >= new_mid_tokens[-1].start_ms + 40:
            new_mid_tokens[-1].end_ms = after_words[0].start_ms
        else:
            push_ms = new_mid_tokens[-1].end_ms - after_words[0].start_ms
            for w in after_words:
                w.start_ms = max(base_abs_ms, w.start_ms + push_ms)
                w.end_ms = max(w.start_ms + 40, w.end_ms + push_ms)

    cur_end = max(
        base_abs_ms,
        new_mid_tokens[-1].end_ms if new_mid_tokens else (before_words[-1].end_ms if before_words else base_abs_ms),
    )
    for w in after_words:
        if w.start_ms < cur_end:
            w.start_ms = cur_end
        if w.end_ms < w.start_ms + 40:
            w.end_ms = w.start_ms + 40
        cur_end = w.end_ms

    return before_words + new_mid_tokens + after_words, old_sel, new_mid_tokens
