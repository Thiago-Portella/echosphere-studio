# Role: policy
"""Política pura de corte de respirações, detecção de ataques e divisão de frases para coro."""

from __future__ import annotations

from typing import Any, List, Optional, Sequence, Tuple
import numpy as np

from backend.engine.audio.waveform_splice_policy import (
    apply_fade_edges_stereo, bounded_sample_rate, ensure_finite_stereo_f32,
    finite_ms as _finite_ms, find_quiet_zero_crossing, ms_int as _ms_int,
    sanitize_sample_index, sanitize_word_tokens, signed_idx as _signed_idx,
)
from backend.engine.chorus_alignment_policy import find_phrase_valley_cut_sample
from backend.engine.chorus_grouping_policy import (
    build_chorus_word_groups as _raw_build_word_groups, detect_segment_acoustic_onset_samp as _raw_detect_onset_samp,
    has_clear_acoustic_valley_across_tracks as _raw_has_clear_valley,
)
from backend.engine.dsp.zero_crossing_policy import find_nearest_zero_crossing_for_sr
from backend.models.project import WordToken

def apply_chorus_fade_edges_stereo(seg: np.ndarray, sr: int, fade_ms: float = 12.0) -> np.ndarray:
    """Aplica micro-fade cosseno nas bordas preservando a assinatura (seg, sr, fade_ms)."""
    return apply_fade_edges_stereo(seg, fade_ms=fade_ms, sr=sr)

def detect_segment_acoustic_onset_samp(
    seg: np.ndarray, sr: int, expected_samp: int, max_search_ms: float = 220.0,
) -> int:
    """Detecta ataque fonético sustentado garantindo entrada estéreo finita."""
    stereo = ensure_finite_stereo_f32(seg)
    safe_sr = bounded_sample_rate(sr)
    safe_exp = sanitize_sample_index(expected_samp, max_index=max(0, stereo.shape[0] - 1), default=0)
    raw_max = _finite_ms(max_search_ms, 220.0)
    safe_max_ms = min(60000.0, max(0.0, raw_max))
    return _raw_detect_onset_samp(stereo, safe_sr, safe_exp, max_search_ms=safe_max_ms)


def has_clear_acoustic_valley_across_tracks(
    sr: int, track_raws: Sequence[np.ndarray], track_words_list: Sequence[Sequence[WordToken]], s0: int, w_idx: int,
) -> bool:
    """Verifica queda acústica entre palavras após sanitizar faixas, palavras, s0 e índice."""
    raw_idx = _signed_idx(w_idx, -1)
    if not track_raws or not track_words_list or raw_idx < 0:
        return True
    safe_s0 = sanitize_sample_index(s0, 86400000, 0)
    return _raw_has_clear_valley(
        bounded_sample_rate(sr), [ensure_finite_stereo_f32(sig) for sig in track_raws],
        [sanitize_word_tokens(tw, safe_s0) for tw in track_words_list], safe_s0, raw_idx,
    )

def build_chorus_word_groups(
    words: Sequence[WordToken], idx_a: int, idx_b: int, technique: str, sr: int = 44100,
    track_raws: Optional[Sequence[np.ndarray]] = None, track_words_list: Optional[Sequence[Sequence[WordToken]]] = None, s0: int = 0,
) -> List[Tuple[int, int]]:
    """Agrupa palavras do coro após sanitizar índices, tokens, taxa de amostragem e faixas."""
    if not words:
        return []
    n_words, raw_a, raw_b = len(words), _signed_idx(idx_a, 0), _signed_idx(idx_b, len(words) - 1)
    if raw_a > raw_b or raw_b < 0 or raw_a >= n_words:
        return []
    safe_a, safe_b = max(0, min(n_words - 1, raw_a)), max(max(0, min(n_words - 1, raw_a)), min(n_words - 1, raw_b))
    safe_s0 = sanitize_sample_index(s0, 86400000, 0)
    safe_raws = [ensure_finite_stereo_f32(sig) for sig in track_raws] if track_raws is not None else None
    safe_tws = [sanitize_word_tokens(tw, safe_s0) for tw in track_words_list] if track_words_list is not None else None
    return _raw_build_word_groups(
        sanitize_word_tokens(words, safe_s0), safe_a, safe_b, str(technique or "SUBBLOCKS").strip().upper(),
        sr=bounded_sample_rate(sr), track_raws=safe_raws, track_words_list=safe_tws, s0=safe_s0,
    )


def find_chorus_quiet_zero_crossing(sig: np.ndarray, sr: int, min_ms: float, max_ms: float) -> int:
    """Encontra o cruzamento por zero no ponto de menor energia dentro de [min_ms, max_ms]."""
    stereo = ensure_finite_stereo_f32(sig)
    n = stereo.shape[0]
    if n <= 2:
        return 0
    safe_sr = bounded_sample_rate(sr)
    lo_ms = max(0.0, _finite_ms(min_ms, 0.0))
    hi_ms = max(lo_ms, _finite_ms(max_ms, lo_ms))
    a = sanitize_sample_index(safe_sr * lo_ms / 1000.0, max_index=n - 1, default=0)
    b = max(a + 1, sanitize_sample_index(safe_sr * hi_ms / 1000.0, max_index=n, default=a + 1))
    mono = 0.5 * (stereo[a:b, 0] + stereo[a:b, 1])
    win = max(16, int(safe_sr * 0.008))
    if mono.shape[0] > win * 2:
        energy = np.convolve(mono * mono, np.ones(win, dtype=np.float32) / win, mode="valid")
        cand = a + int(np.argmin(energy)) + win // 2
    else:
        cand = (a + b) // 2
    return max(0, min(n, find_nearest_zero_crossing_for_sr(stereo, cand, safe_sr, search_window_ms=8)))


def calibrate_track_words_acoustic_onset(
    sig: np.ndarray, sr: int, src_w: List[WordToken], t_base: int,
    is_offline_synth: bool, has_valid_meta_json: bool,
) -> List[WordToken]:
    """Ajusta o ataque acústico da 1ª palavra ignorando respirações ou tags iniciais."""
    stereo, safe_sr = ensure_finite_stereo_f32(sig), bounded_sample_rate(sr)
    safe_base = max(0, _ms_int(t_base, 0))
    out_w = sanitize_word_tokens(src_w, safe_base)
    if not out_w or is_offline_synth or stereo.shape[0] <= int(safe_sr * 0.12):
        return out_w
    w0_s, w0_e = out_w[0].start_ms, out_w[0].end_ms
    w0_rel_s = min(86400000, max(0, w0_s - safe_base))
    w0_rel_e = min(86400000, max(w0_rel_s + 60, w0_e - safe_base))
    first_onset_samp = detect_segment_acoustic_onset_samp(
        stereo, safe_sr, sanitize_sample_index(safe_sr * w0_rel_s / 1000.0, stereo.shape[0]), max_search_ms=min(60000.0, max(450.0, float(w0_rel_e))),
    )
    first_voice_ms = int(round(first_onset_samp * 1000.0 / safe_sr))
    if has_valid_meta_json:
        if first_voice_ms > w0_rel_s + 60 and first_voice_ms < w0_rel_e - 50:
            out_w[0].start_ms = safe_base + first_voice_ms
        elif first_voice_ms < w0_rel_s - 40 and (w0_rel_s - first_voice_ms) <= 350:
            out_w[0].start_ms = safe_base + first_voice_ms
        out_w[0].end_ms = max(out_w[0].start_ms + 40, w0_e)
    elif abs(w0_rel_s - first_voice_ms) > 25:
        orig_dur = max(120, int(w0_rel_e - w0_rel_s))
        out_w[0].start_ms = safe_base + first_voice_ms
        if len(out_w) >= 2:
            w1_rel_s = max(first_voice_ms + 120, out_w[1].start_ms - safe_base)
            out_w[0].end_ms = safe_base + min(w1_rel_s - 20, first_voice_ms + orig_dur)
        else:
            out_w[0].end_ms = max(out_w[0].start_ms + 120, w0_e)
    return out_w


def _extract_leading_breath_and_cut(
    sig: np.ndarray, sr: int, w0_start_ms: int, w0_end_ms: int, s0: int,
) -> Tuple[int, Optional[np.ndarray], int]:
    """Separa eventual respiração pré-fala do início da primeira palavra em zero-crossing."""
    stereo, safe_sr = ensure_finite_stereo_f32(sig), bounded_sample_rate(sr)
    w0_s_ms = min(86400000.0, max(0.0, _finite_ms(w0_start_ms, 0.0) - _finite_ms(s0, 0.0)))
    w0_e_ms = min(86400000.0, max(w0_s_ms + 80.0, _finite_ms(w0_end_ms, 0.0) - _finite_ms(s0, 0.0)))
    mono_t = 0.5 * (stereo[:, 0] + stereo[:, 1])
    win_b = max(16, int(safe_sr * 0.012))
    if mono_t.shape[0] <= win_b or w0_s_ms <= 180.0:
        return 0, None, 0

    env_t = np.sqrt(np.convolve(mono_t * mono_t, np.ones(win_b, dtype=np.float32) / win_b, mode="valid"))
    search_lim = min(env_t.size, sanitize_sample_index(safe_sr * (max(450.0, w0_e_ms) / 1000.0), env_t.size))
    pk_t = float(np.max(env_t[:search_lim])) if search_lim > 0 else 0.0
    th_v = max(0.035, min(0.075, pk_t * 0.24))
    sust_v = max(1, int(safe_sr * 0.035))
    vowel_s = sanitize_sample_index(safe_sr * (w0_s_ms / 1000.0), max(0, env_t.size - 1))
    for c_idx in np.where(env_t[:search_lim] >= th_v)[0]:
        if float(np.mean(env_t[int(c_idx) : min(env_t.size, int(c_idx) + sust_v)])) >= th_v * 0.85:
            vowel_s = int(c_idx)
            break

    word_cut = min(env_t.size - 1, max(0, vowel_s))
    while word_cut > 0 and env_t[word_cut] > 0.0032:
        word_cut -= 1
    pre_lim = max(0, word_cut - int(safe_sr * 0.015))
    b_cands = np.where(env_t[:pre_lim] >= 0.0030)[0] if pre_lim > 0 else np.array([], dtype=int)
    if b_cands.size > 0 and word_cut > int(safe_sr * 0.16):
        b_s = max(0, int(b_cands[0]) - int(safe_sr * 0.025))
        b_e = min(word_cut, int(b_cands[-1]) + int(safe_sr * 0.030))
        zc_cut = find_nearest_zero_crossing_for_sr(stereo, word_cut, safe_sr, search_window_ms=12)
        zc_bs = find_nearest_zero_crossing_for_sr(stereo, b_s, safe_sr, search_window_ms=12)
        zc_be = min(zc_cut, find_nearest_zero_crossing_for_sr(stereo, b_e, safe_sr, search_window_ms=12))
        if zc_be > zc_bs + int(safe_sr * 0.06):
            breath_seg = apply_chorus_fade_edges_stereo(stereo[zc_bs:zc_be, :2], safe_sr, fade_ms=12.0)
            return zc_cut, breath_seg, max(0, int(b_cands[0]) - zc_bs)
        return zc_cut, None, 0
    if w0_s_ms > 240.0:
        return find_chorus_quiet_zero_crossing(stereo, safe_sr, max(0.0, w0_s_ms - 180.0), max(20.0, w0_s_ms - 40.0)), None, 0
    return 0, None, 0


def _valley_cut_between(
    sig: np.ndarray, sr: int, tw: Sequence[WordToken], i_a: int, i_b: int, s0: int,
) -> int:
    return find_phrase_valley_cut_sample(
        sig, sr, _ms_int(tw[i_a].start_ms, s0) - s0, _ms_int(tw[i_a].end_ms, s0) - s0,
        _ms_int(tw[i_b].start_ms, s0) - s0, _ms_int(tw[i_b].end_ms, s0) - s0,
    )


def compute_macro_phrase_splits_and_breaths(
    track_raws: Sequence[np.ndarray], track_words_list: Sequence[Sequence[WordToken]],
    macro_phrases: Sequence[Tuple[int, int]], idx_a: int, idx_b: int,
    total_words: int, s0: int, sr: int,
) -> Tuple[List[List[int]], List[Optional[np.ndarray]], List[int]]:
    """Calcula cortes em vales entre macro-frases e isola respirações iniciais de cada faixa."""
    safe_sr, safe_s0 = bounded_sample_rate(sr), sanitize_sample_index(s0, 86400000, 0)
    s_a, s_b, s_tot = _signed_idx(idx_a, 0), _signed_idx(idx_b, 0), max(0, _ms_int(total_words, 0))
    n_tracks, n_macros = len(track_raws), len(macro_phrases)
    split_samps = [[0] * (n_macros + 1) for _ in range(n_tracks)]
    lead_breath_segs: List[Optional[np.ndarray]] = [None] * n_tracks
    lead_breath_onsets: List[int] = [0] * n_tracks
    if n_tracks == 0 or n_macros == 0:
        return split_samps, lead_breath_segs, lead_breath_onsets

    for ti in range(n_tracks):
        sig = ensure_finite_stereo_f32(track_raws[ti])
        tw = sanitize_word_tokens(track_words_list[ti], safe_s0) if ti < len(track_words_list) else []
        n_tw = len(tw)
        if n_tw == 0:
            split_samps[ti][n_macros] = sig.shape[0]
            continue
        if s_a <= 0:
            s_cut, b_seg, b_on = _extract_leading_breath_and_cut(sig, safe_sr, tw[0].start_ms, tw[0].end_ms, safe_s0)
            split_samps[ti][0], lead_breath_segs[ti], lead_breath_onsets[ti] = s_cut, b_seg, b_on
        elif s_a < n_tw:
            split_samps[ti][0] = _valley_cut_between(sig, safe_sr, tw, s_a - 1, s_a, safe_s0)
        else:
            split_samps[ti][0] = 0
        if s_b >= s_tot - 1 or s_b < 0 or s_b + 1 >= n_tw:
            split_samps[ti][n_macros] = sig.shape[0]
        else:
            split_samps[ti][n_macros] = _valley_cut_between(sig, safe_sr, tw, s_b, s_b + 1, safe_s0)
        for mi in range(1, n_macros):
            p_idx = _signed_idx(macro_phrases[mi - 1][1], -1) if len(macro_phrases[mi - 1]) > 1 else -1
            n_idx = _signed_idx(macro_phrases[mi][0], -1) if len(macro_phrases[mi]) > 0 else -1
            cut_s = _valley_cut_between(sig, safe_sr, tw, p_idx, n_idx, safe_s0) if (0 <= p_idx < n_tw and 0 <= n_idx < n_tw) else (split_samps[ti][mi - 1] + 1)
            split_samps[ti][mi] = min(split_samps[ti][n_macros], max(split_samps[ti][mi - 1], cut_s))
    return split_samps, lead_breath_segs, lead_breath_onsets


def build_synced_canonical_words(
    words: Sequence[WordToken], tracks_words: Sequence[Sequence[WordToken]], s0: int,
) -> List[WordToken]:
    """Consolida os tempos das palavras canônicas usando início mínimo e fim máximo entre faixas."""
    safe_s0 = sanitize_sample_index(s0, 86400000, 0)
    canonical = sanitize_word_tokens(words, safe_s0)
    if not any(tracks_words):
        return canonical
    for w_idx in range(len(canonical)):
        s_vals = [_ms_int(tw[w_idx].start_ms, safe_s0) for tw in tracks_words if w_idx < len(tw)]
        e_vals = [_ms_int(tw[w_idx].end_ms, safe_s0) for tw in tracks_words if w_idx < len(tw)]
        if not s_vals or not e_vals:
            continue
        avg_s, max_e = min(s_vals), max(e_vals)
        if w_idx + 1 < len(canonical):
            next_vals = [_ms_int(tw[w_idx + 1].start_ms, safe_s0) for tw in tracks_words if w_idx + 1 < len(tw)]
            if next_vals and max_e > min(next_vals) > avg_s + 40:
                max_e = min(next_vals)
        canonical[w_idx].start_ms = max(safe_s0, avg_s)
        canonical[w_idx].end_ms = max(canonical[w_idx].start_ms + 40, max_e)
    return canonical


__all__ = [
    "apply_chorus_fade_edges_stereo", "build_chorus_word_groups", "build_synced_canonical_words",
    "calibrate_track_words_acoustic_onset", "compute_macro_phrase_splits_and_breaths", "detect_segment_acoustic_onset_samp",
    "find_chorus_quiet_zero_crossing", "find_quiet_zero_crossing", "has_clear_acoustic_valley_across_tracks",
]
