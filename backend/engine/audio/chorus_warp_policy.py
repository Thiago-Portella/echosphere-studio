# Role: policy
"""Política pura de warp elástico WSOLA, sincronização de ataques e reconstrução de faixas em coro."""

from __future__ import annotations

from typing import Any, List, Optional, Sequence, Tuple
import numpy as np

from backend.engine.audio.chorus_breath_cut_policy import _ms_int, apply_chorus_fade_edges_stereo, detect_segment_acoustic_onset_samp
from backend.engine.audio.waveform_splice_policy import bounded_sample_rate, ensure_finite_stereo_f32, sanitize_sample_index, sanitize_word_tokens, signed_idx
from backend.engine.chorus_alignment_policy import warp_phrase_by_internal_subblocks, wsola_time_scale_stereo
from backend.models.project import WordToken


def _safe_pairs(pairs: Sequence[Any]) -> List[Tuple[int, int]]:
    return [(a, max(a, _ms_int(p[1], a))) for p in pairs if p is not None and len(p) >= 2 for a in (max(0, _ms_int(p[0], 0)),)]


def _warp_single_phrase_across_tracks(
    raw_segs: Sequence[np.ndarray], onset_row: Sequence[int], split_col: Sequence[int],
    track_words_list: Sequence[Sequence[WordToken]], track_is_offline: Sequence[bool],
    m_a: int, m_b: int, s0: int, sr: int,
) -> Tuple[List[np.ndarray], List[List[Tuple[int, int]]]]:
    n_tracks, safe_sr, safe_s0 = len(raw_segs), bounded_sample_rate(sr), sanitize_sample_index(s0, 10**9)
    target_post_len = int(round(float(np.median([max(1, raw_segs[ti].shape[0] - sanitize_sample_index(onset_row[ti], raw_segs[ti].shape[0])) for ti in range(n_tracks)]))))
    segs_out, spans_out = [], []
    for ti in range(n_tracks):
        seg_ti, sa, on_s = raw_segs[ti], sanitize_sample_index(split_col[ti], 10**9), sanitize_sample_index(onset_row[ti], raw_segs[ti].shape[0])
        tw = track_words_list[ti] if ti < len(track_words_list) else []
        lead_part, body_part = seg_ti[:on_s], seg_ti[on_s:]
        orig_body_len = max(1, body_part.shape[0])
        warped_body = wsola_time_scale_stereo(body_part, safe_sr, target_post_len, min_ratio=0.80, max_ratio=1.24) if (not track_is_offline[ti] and orig_body_len >= int(safe_sr * 0.14)) else body_part
        scale_r = float(warped_body.shape[0]) / float(orig_body_len)
        full_seg = np.vstack([lead_part, warped_body]) if lead_part.shape[0] > 0 else warped_body
        segs_out.append(apply_chorus_fade_edges_stereo(full_seg, safe_sr, fade_ms=8.0))
        w_spans: List[Tuple[int, int]] = []
        w0_start = _ms_int(tw[m_a].start_ms, safe_s0) if m_a < len(tw) else safe_s0
        w0_ref_samp = max(0, min(on_s, int(safe_sr * max(0, w0_start - safe_s0) / 1000.0) - sa))
        body_end_rel_ms = int(round(full_seg.shape[0] * 1000.0 / safe_sr))
        for w_idx in range(m_a, m_b + 1):
            ws_ms = _ms_int(tw[w_idx].start_ms, safe_s0) if w_idx < len(tw) else safe_s0
            we_ms = _ms_int(tw[w_idx].end_ms, ws_ms + 40) if w_idx < len(tw) else ws_ms + 40
            ws_samp = int(safe_sr * max(0, ws_ms - safe_s0) / 1000.0) - sa
            we_samp = int(safe_sr * max(0, we_ms - safe_s0) / 1000.0) - sa
            ws_rel = 0 if w_idx == m_a else max(0, ws_samp - on_s)
            we_rel = max(ws_rel + 1, we_samp - on_s)
            ws_new_ms = int(round((on_s + ws_rel * scale_r) * 1000.0 / safe_sr))
            we_new_ms = min(body_end_rel_ms, int(round((on_s + we_rel * scale_r) * 1000.0 / safe_sr)))
            if w_idx == m_a and w0_ref_samp == on_s:
                ws_new_ms = int(round(on_s * 1000.0 / safe_sr))
            w_spans.append((ws_new_ms, max(ws_new_ms + 35, we_new_ms)))
        spans_out.append(w_spans)
    return segs_out, spans_out


def _warp_subblocks_across_tracks(
    raw_segs: Sequence[np.ndarray], onset_row: Sequence[int], split_col: Sequence[int],
    track_words_list: Sequence[Sequence[WordToken]], track_is_offline: Sequence[bool],
    sub_groups: Sequence[Tuple[int, int]], m_a: int, m_b: int, s0: int, sr: int,
) -> Tuple[List[np.ndarray], List[List[Tuple[int, int]]]]:
    n_tracks, safe_sr, safe_s0 = len(raw_segs), bounded_sample_rate(sr), sanitize_sample_index(s0, 10**9)
    track_anchors: List[List[int]] = []
    for ti in range(n_tracks):
        sa = sanitize_sample_index(split_col[ti], 10**9)
        on_s = sanitize_sample_index(onset_row[ti], raw_segs[ti].shape[0])
        tw = track_words_list[ti] if ti < len(track_words_list) else []
        body_len = max(1, raw_segs[ti].shape[0] - on_s)
        anc, min_step = [0], max(1, int(safe_sr * 0.04))
        for s_i in range(1, len(sub_groups)):
            g_idx = signed_idx(sub_groups[s_i][0], 0)
            g_start = _ms_int(tw[g_idx].start_ms, safe_s0) if 0 <= g_idx < len(tw) else safe_s0
            w_samp = int(safe_sr * max(0, g_start - safe_s0) / 1000.0) - sa
            lo_a = min(body_len - 1, anc[-1] + min_step)
            anc.append(max(lo_a, min(max(lo_a, body_len - min_step), w_samp - on_s)))
        anc.append(max(anc[-1] + 1, body_len) if body_len <= anc[-1] else body_len)
        track_anchors.append(anc)
    target_anchors: List[int] = [0]
    for s_i in range(len(sub_groups)):
        sub_durs = [max(1, track_anchors[ti][s_i + 1] - track_anchors[ti][s_i]) for ti in range(n_tracks)]
        target_anchors.append(target_anchors[-1] + int(round(float(np.median(sub_durs)))))
    segs_out, spans_out = [], []
    for ti in range(n_tracks):
        sa = sanitize_sample_index(split_col[ti], 10**9)
        on_s = sanitize_sample_index(onset_row[ti], raw_segs[ti].shape[0])
        tw = track_words_list[ti] if ti < len(track_words_list) else []
        lead_part, body_part = raw_segs[ti][:on_s], raw_segs[ti][on_s:]
        if not track_is_offline[ti] and body_part.shape[0] >= int(safe_sr * 0.14):
            warped_body, reached = warp_phrase_by_internal_subblocks(body_part, safe_sr, track_anchors[ti], target_anchors, max_ratio_dev=0.35)
        else:
            warped_body, reached = body_part, list(track_anchors[ti])
        full_seg = np.vstack([lead_part, warped_body]) if lead_part.shape[0] > 0 else warped_body
        segs_out.append(apply_chorus_fade_edges_stereo(full_seg, safe_sr, fade_ms=8.0))
        in_pts, out_pts = np.asarray(track_anchors[ti], dtype=np.float64), np.asarray(reached, dtype=np.float64)
        body_end_rel_ms = int(round(full_seg.shape[0] * 1000.0 / safe_sr))
        w_spans: List[Tuple[int, int]] = []
        for w_idx in range(m_a, m_b + 1):
            ws_ms = _ms_int(tw[w_idx].start_ms, safe_s0) if w_idx < len(tw) else safe_s0
            we_ms = _ms_int(tw[w_idx].end_ms, ws_ms + 40) if w_idx < len(tw) else ws_ms + 40
            ws_raw = (int(safe_sr * max(0, ws_ms - safe_s0) / 1000.0) - sa) - on_s
            we_raw = (int(safe_sr * max(0, we_ms - safe_s0) / 1000.0) - sa) - on_s
            ws_in = 0.0 if w_idx == m_a else max(0.0, float(ws_raw))
            we_in = max(ws_in + 10.0, float(we_raw))
            ws_new_ms = int(round((on_s + float(np.interp(ws_in, in_pts, out_pts))) * 1000.0 / safe_sr))
            we_new_ms = min(body_end_rel_ms, int(round((on_s + float(np.interp(we_in, in_pts, out_pts))) * 1000.0 / safe_sr)))
            w_spans.append((ws_new_ms, max(ws_new_ms + 35, we_new_ms)))
        spans_out.append(w_spans)
    return segs_out, spans_out


def warp_macro_phrases_for_chorus(
    track_raws: Sequence[np.ndarray], track_words_list: Sequence[Sequence[WordToken]],
    track_is_offline: Sequence[bool], split_samps: Sequence[Sequence[int]],
    macro_phrases: Sequence[Tuple[int, int]], groups: Sequence[Tuple[int, int]],
    resolved_tech: str, s0: int, sr: int,
) -> Tuple[List[List[np.ndarray]], List[List[int]], List[List[List[Tuple[int, int]]]]]:
    """Aplica WSOLA contínuo por macro-frase ou sub-blocos em todas as faixas."""
    safe_sr, safe_s0 = bounded_sample_rate(sr), sanitize_sample_index(s0, 10**9)
    safe_raws = [ensure_finite_stereo_f32(r) for r in track_raws]
    safe_macros, safe_groups = _safe_pairs(macro_phrases), _safe_pairs(groups)
    safe_tws, safe_tech = [sanitize_word_tokens(tw, safe_s0) for tw in track_words_list], str(resolved_tech or "SUBBLOCKS").strip().upper()
    n_tracks, n_macros = len(safe_raws), len(safe_macros)
    if n_tracks == 0 or n_macros == 0:
        return [[] for _ in range(n_tracks)], [[] for _ in range(n_tracks)], [[] for _ in range(n_tracks)]
    seg_list: List[List[np.ndarray]] = [[np.zeros((0, 2), dtype=np.float32)] * n_macros for _ in range(n_tracks)]
    onset_samps, macro_word_rel_spans = [[0] * n_macros for _ in range(n_tracks)], [[[] for _ in range(n_macros)] for _ in range(n_tracks)]
    for mi, (m_a, m_b) in enumerate(safe_macros):
        raw_segs: List[np.ndarray] = []
        for ti in range(n_tracks):
            n_sig, row_sp = safe_raws[ti].shape[0], (split_samps[ti] if ti < len(split_samps) else [])
            sa = sanitize_sample_index(row_sp[mi] if mi < len(row_sp) else 0, n_sig)
            sb = max(sa + 1, sanitize_sample_index(row_sp[mi + 1] if mi + 1 < len(row_sp) else n_sig, n_sig, n_sig))
            raw_seg = safe_raws[ti][sa:sb, :2].copy()
            raw_segs.append(raw_seg)
            tw = safe_tws[ti] if ti < len(safe_tws) else []
            w_start_samp = int(safe_sr * max(0, (tw[m_a].start_ms if m_a < len(tw) else safe_s0) - safe_s0) / 1000.0)
            expected_rel = max(0, min(raw_seg.shape[0] // 2, w_start_samp - sa))
            is_off = track_is_offline[ti] if ti < len(track_is_offline) else False
            onset_samps[ti][mi] = expected_rel if is_off else max(0, min(raw_seg.shape[0] // 2, detect_segment_acoustic_onset_samp(raw_seg, safe_sr, expected_rel, max_search_ms=180.0)))
        sub_groups = [g for g in safe_groups if g[0] >= m_a and g[1] <= m_b] or [(m_a, m_b)]
        onset_row = [onset_samps[ti][mi] for ti in range(n_tracks)]
        split_col = [sanitize_sample_index(split_samps[ti][mi] if ti < len(split_samps) and mi < len(split_samps[ti]) else 0, safe_raws[ti].shape[0]) for ti in range(n_tracks)]
        off_flags = [track_is_offline[ti] if ti < len(track_is_offline) else False for ti in range(n_tracks)]
        use_single = safe_tech == "PHRASES" or len(sub_groups) <= 1
        segs_m, spans_m = _warp_single_phrase_across_tracks(raw_segs, onset_row, split_col, safe_tws, off_flags, m_a, m_b, safe_s0, safe_sr) if use_single else _warp_subblocks_across_tracks(raw_segs, onset_row, split_col, safe_tws, off_flags, sub_groups, m_a, m_b, safe_s0, safe_sr)
        for ti in range(n_tracks):
            seg_list[ti][mi], macro_word_rel_spans[ti][mi] = segs_m[ti], spans_m[ti]
    return seg_list, onset_samps, macro_word_rel_spans


def compute_chorus_onset_schedule(
    seg_list: Sequence[Sequence[np.ndarray]], onset_samps: Sequence[Sequence[int]],
    split_samps: Sequence[Sequence[int]], macro_phrases: Sequence[Tuple[int, int]],
    track_words_list: Sequence[Sequence[WordToken]], lead_breath_segs: Sequence[Optional[np.ndarray]],
    lead_breath_onsets: Sequence[int], idx_a: int, sr: int,
) -> Tuple[bool, int, List[int], int]:
    """Calcula posições absolutas de ataque sincronizado para respiração e macro-frases."""
    safe_sr, safe_idx_a = bounded_sample_rate(sr), max(0, _ms_int(idx_a, 0))
    safe_macros = _safe_pairs(macro_phrases)
    n_tracks, n_macros = len(seg_list), len(safe_macros)
    if n_tracks == 0 or n_macros == 0 or any(len(row) < n_macros for row in seg_list):
        return False, 0, [], 0
    safe_segs = [[ensure_finite_stereo_f32(seg_list[ti][mi]) for mi in range(n_macros)] for ti in range(n_tracks)]
    safe_onsets = [[sanitize_sample_index(onset_samps[ti][mi] if ti < len(onset_samps) and mi < len(onset_samps[ti]) else 0, safe_segs[ti][mi].shape[0]) for mi in range(n_macros)] for ti in range(n_tracks)]
    safe_splits0 = [sanitize_sample_index(split_samps[ti][0] if ti < len(split_samps) and split_samps[ti] else 0, 10**9) for ti in range(n_tracks)]
    safe_breaths = [ensure_finite_stereo_f32(b) if b is not None else None for b in lead_breath_segs]
    breath_target_onset_samp = 0
    active_b = [ti for ti in range(min(n_tracks, len(safe_breaths))) if safe_breaths[ti] is not None and safe_breaths[ti].shape[0] > 0]
    has_lead_breath = safe_idx_a == 0 and bool(active_b)
    if has_lead_breath:
        b_ons = [sanitize_sample_index(lead_breath_onsets[ti] if ti < len(lead_breath_onsets) else 0, safe_breaths[ti].shape[0]) for ti in active_b]
        breath_target_onset_samp = int(safe_sr * 0.035) + max(b_ons)
        breath_block_end_samp = max(breath_target_onset_samp - b_ons[idx] + safe_breaths[ti].shape[0] for idx, ti in enumerate(active_b))
        first_onset_samp = breath_block_end_samp + int(safe_sr * 0.045) + max(safe_onsets[ti][0] for ti in range(n_tracks))
    elif safe_idx_a == 0:
        first_onset_samp = max(safe_onsets[ti][0] for ti in range(n_tracks))
    else:
        first_onset_samp = max(safe_splits0[ti] + safe_onsets[ti][0] for ti in range(n_tracks))
    macro_onset_positions: List[int] = []
    cursor_onset_samp = max(0, first_onset_samp)
    for mi in range(n_macros):
        macro_onset_positions.append(cursor_onset_samp)
        post_lengths = [safe_segs[ti][mi].shape[0] - safe_onsets[ti][mi] for ti in range(n_tracks)]
        if mi + 1 < n_macros:
            p_end_idx, n_start_idx = safe_macros[mi][1], safe_macros[mi + 1][0]
            raw_gaps_ms = [max(0.0, float(_ms_int(track_words_list[ti][n_start_idx].start_ms, 0) - _ms_int(track_words_list[ti][p_end_idx].end_ms, 0))) for ti in range(min(n_tracks, len(track_words_list))) if n_start_idx < len(track_words_list[ti]) and p_end_idx < len(track_words_list[ti])]
            med_gap_ms = float(np.median(raw_gaps_ms)) if raw_gaps_ms else 90.0
            pause_samp = int(safe_sr * max(70.0, min(320.0, med_gap_ms)) / 1000.0)
            next_max_lead = max(safe_onsets[ti][mi + 1] for ti in range(n_tracks))
            cursor_onset_samp += max(max(post_lengths) + next_max_lead + int(safe_sr * 0.008), max(post_lengths) + pause_samp)
    aligned_region_end_samp = max(macro_onset_positions[mi] - safe_onsets[ti][mi] + safe_segs[ti][mi].shape[0] for mi in range(n_macros) for ti in range(n_tracks))
    return has_lead_breath, breath_target_onset_samp, macro_onset_positions, aligned_region_end_samp


def stitch_aligned_chorus_track(
    sig: np.ndarray, track_words: Sequence[WordToken], split_row: Sequence[int],
    segs_row: Sequence[np.ndarray], onsets_row: Sequence[int], spans_row: Sequence[Sequence[Tuple[int, int]]],
    macro_phrases: Sequence[Tuple[int, int]], macro_onset_positions: Sequence[int], aligned_region_end_samp: int,
    has_lead_breath: bool, breath_seg: Optional[np.ndarray], breath_onset: int, breath_target_onset_samp: int,
    idx_a: int, idx_b: int, s0: int, sr: int,
) -> Tuple[np.ndarray, List[WordToken]]:
    """Reconstrói o buffer estéreo alinhado e os WordTokens monotônicos de uma faixa."""
    safe_sr, safe_s0 = bounded_sample_rate(sr), sanitize_sample_index(s0, 10**9)
    safe_a, safe_b = max(0, _ms_int(idx_a, 0)), max(0, _ms_int(idx_b, 0))
    safe_macros, stereo_sig = _safe_pairs(macro_phrases), ensure_finite_stereo_f32(sig)
    n_macros, tw = len(safe_macros), sanitize_word_tokens(track_words, safe_s0)
    if n_macros == 0 or len(split_row) <= n_macros or len(segs_row) < n_macros or len(macro_onset_positions) < n_macros:
        return stereo_sig.copy(), tw
    pre_s = sanitize_sample_index(split_row[0], stereo_sig.shape[0])
    post_s = sanitize_sample_index(split_row[n_macros], stereo_sig.shape[0])
    pre_sig = stereo_sig[:pre_s, :2] if safe_a > 0 else np.zeros((0, 2), dtype=np.float32)
    post_sig = stereo_sig[post_s:, :2]
    safe_segs = [ensure_finite_stereo_f32(segs_row[mi]) for mi in range(n_macros)]
    max_span = max(1, stereo_sig.shape[0] + sum(s.shape[0] for s in safe_segs) + max(1, n_macros) * safe_sr * 2)
    safe_end_samp = sanitize_sample_index(aligned_region_end_samp, max_span)
    safe_m_pos = [sanitize_sample_index(macro_onset_positions[mi], max_span) for mi in range(n_macros)]
    safe_ons = [sanitize_sample_index(onsets_row[mi] if mi < len(onsets_row) else 0, safe_segs[mi].shape[0]) for mi in range(n_macros)]
    req_len = max([max(safe_end_samp, pre_sig.shape[0]) + post_sig.shape[0]] + [max(0, safe_m_pos[mi] - safe_ons[mi]) + safe_segs[mi].shape[0] for mi in range(n_macros)])
    out_buf = np.zeros((req_len, 2), dtype=np.float32)
    if pre_sig.shape[0] > 0:
        out_buf[: pre_sig.shape[0]] += apply_chorus_fade_edges_stereo(pre_sig, safe_sr, fade_ms=4.0)
    elif has_lead_breath and breath_seg is not None:
        safe_breath = ensure_finite_stereo_f32(breath_seg)
        b_pos = max(0, sanitize_sample_index(breath_target_onset_samp, req_len) - sanitize_sample_index(breath_onset, req_len))
        if b_pos + safe_breath.shape[0] <= out_buf.shape[0]:
            out_buf[b_pos : b_pos + safe_breath.shape[0]] += safe_breath
    for mi, (m_a, m_b) in enumerate(safe_macros):
        seg, start_p = safe_segs[mi], max(0, safe_m_pos[mi] - safe_ons[mi])
        out_buf[start_p : start_p + seg.shape[0]] += seg
        seg_start_ms = int(round(start_p * 1000.0 / safe_sr))
        sp_row = spans_row[mi] if mi < len(spans_row) else []
        for offset_k, w_idx in enumerate(range(m_a, m_b + 1)):
            if w_idx >= len(tw) or offset_k >= len(sp_row):
                continue
            rel_s_ms, rel_e_ms = _ms_int(sp_row[offset_k][0], 0), _ms_int(sp_row[offset_k][1], 0)
            tw[w_idx].start_ms = max(safe_s0, safe_s0 + seg_start_ms + rel_s_ms)
            tw[w_idx].end_ms = max(tw[w_idx].start_ms + 35, safe_s0 + seg_start_ms + rel_e_ms)
    if post_sig.shape[0] > 0:
        out_buf[safe_end_samp : safe_end_samp + post_sig.shape[0]] += apply_chorus_fade_edges_stereo(post_sig, safe_sr, fade_ms=6.0)
        post_delta_ms = int(round(safe_end_samp * 1000.0 / safe_sr)) - int(round(post_s * 1000.0 / safe_sr))
        for w_idx in range(max(0, safe_b + 1), len(tw)):
            tw[w_idx].start_ms = max(safe_s0, _ms_int(tw[w_idx].start_ms, safe_s0) + post_delta_ms)
            tw[w_idx].end_ms = max(tw[w_idx].start_ms + 40, _ms_int(tw[w_idx].end_ms, tw[w_idx].start_ms) + post_delta_ms)
    prev_e = safe_s0
    for w_tok in tw:
        w_tok.start_ms = max(prev_e, _ms_int(w_tok.start_ms, prev_e))
        w_tok.end_ms = max(w_tok.start_ms + 40, _ms_int(w_tok.end_ms, w_tok.start_ms))
        prev_e = w_tok.end_ms
    return np.clip(np.nan_to_num(out_buf, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98).astype(np.float32), tw
