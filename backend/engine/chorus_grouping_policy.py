# Role: policy
"""Política pura de segmentação fonológica e detecção acústica de ataques/vales para coro."""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple
import numpy as np

from backend.models.project import WordToken

PROCLITIC_WORDS = {
    "a", "o", "as", "os", "um", "uma", "uns", "umas",
    "de", "da", "do", "das", "dos", "em", "na", "no", "nas", "nos",
    "por", "pelo", "pela", "para", "pra", "pro", "com", "sem",
    "que", "se", "me", "te", "lhe", "ao", "aos", "à", "às", "e", "ou", "mas",
}

PUNCT_TUPLE = (",", ".", "!", "?", ";", ":", "…", "—")


def detect_segment_acoustic_onset_samp(
    seg: np.ndarray,
    sr: int,
    expected_samp: int,
    max_search_ms: float = 220.0,
) -> int:
    """Detecta o ataque fonético sustentado ignorando respirações leves pré-fala."""
    n = seg.shape[0]
    if n <= 4:
        return 0
    mono = 0.5 * (seg[:, 0] + seg[:, 1]) if seg.ndim > 1 else seg
    win = max(16, int(sr * 0.010))
    if n <= win:
        return max(0, min(n - 1, expected_samp))
    rms_env = np.sqrt(np.convolve(mono * mono, np.ones(win, dtype=np.float32) / win, mode="valid"))
    peak_rms = float(np.max(rms_env)) if rms_env.size > 0 else 0.0
    if peak_rms < 1e-4:
        return max(0, min(n - 1, expected_samp))
    search_end = min(rms_env.size, max(expected_samp + int(sr * 0.16), int(sr * (max_search_ms / 1000.0))))
    thresh = max(1e-3, min(0.065, peak_rms * 0.22))
    sustain_samps = max(1, int(sr * 0.035))
    above = np.where(rms_env[:search_end] >= thresh)[0]
    for idx_cand in above:
        end_chk = min(rms_env.size, int(idx_cand) + sustain_samps)
        if float(np.mean(rms_env[int(idx_cand) : end_chk])) >= thresh * 0.85:
            return max(0, int(idx_cand) - int(sr * 0.008))
    if above.size > 0:
        return int(above[0])
    return max(0, min(n - 1, expected_samp))


def has_clear_acoustic_valley_across_tracks(
    sr: int,
    track_raws: Sequence[np.ndarray],
    track_words_list: Sequence[Sequence[WordToken]],
    s0: int,
    w_idx: int,
) -> bool:
    """Verifica se há queda acústica real (silêncio/pausa) entre w_idx e w_idx+1 em todas as faixas."""
    if not track_raws or not track_words_list:
        return True
    win = max(16, int(sr * 0.010))
    for ti, sig in enumerate(track_raws):
        if ti >= len(track_words_list):
            continue
        tw = track_words_list[ti]
        if w_idx + 1 >= len(tw):
            continue
        prev_s_ms = max(0.0, float(tw[w_idx].start_ms - s0))
        prev_e_ms = max(prev_s_ms + 30.0, float(tw[w_idx].end_ms - s0))
        next_s_ms = max(prev_e_ms, float(tw[w_idx + 1].start_ms - s0))
        next_e_ms = max(next_s_ms + 30.0, float(tw[w_idx + 1].end_ms - s0))
        mono = 0.5 * (sig[:, 0] + sig[:, 1]) if sig.ndim > 1 else sig
        n = mono.shape[0]
        b_a = max(0, min(n - 1, int(sr * (prev_e_ms - 35.0) / 1000.0)))
        b_b = max(b_a + 1, min(n, int(sr * (next_s_ms + 35.0) / 1000.0)))
        w_a = max(0, min(n - 1, int(sr * prev_s_ms / 1000.0)))
        w_b = max(w_a + 1, min(n, int(sr * next_e_ms / 1000.0)))
        bnd_seg, w_seg = mono[b_a:b_b], mono[w_a:w_b]
        if bnd_seg.shape[0] > win and w_seg.shape[0] > win:
            bnd_env = np.sqrt(np.convolve(bnd_seg * bnd_seg, np.ones(win, dtype=np.float32) / win, mode="valid"))
            w_env = np.sqrt(np.convolve(w_seg * w_seg, np.ones(win, dtype=np.float32) / win, mode="valid"))
            min_bnd_rms = float(np.min(bnd_env)) if bnd_env.size > 0 else 0.0
            peak_w_rms = float(np.max(w_env)) if w_env.size > 0 else 1e-4
            valley_thresh = max(1e-3, peak_w_rms * 0.10)
            if min_bnd_rms > valley_thresh:
                return False
    return True


def build_chorus_word_groups(
    words: Sequence[WordToken],
    idx_a: int,
    idx_b: int,
    technique: str,
    sr: int = 44100,
    track_raws: Optional[Sequence[np.ndarray]] = None,
    track_words_list: Optional[Sequence[Sequence[WordToken]]] = None,
    s0: int = 0,
) -> List[Tuple[int, int]]:
    """Agrupa palavras em macro-frases (pontuação/pausa) ou sub-blocos fonológicos curtos."""
    groups: List[Tuple[int, int]] = []
    g_start = idx_a
    if technique == "PHRASES":
        for k in range(idx_a, idx_b + 1):
            w_txt = (words[k].text or "").rstrip()
            w_clean = w_txt.lower().rstrip(".,!?;:…—")
            has_punct = w_txt.endswith(PUNCT_TUPLE)
            is_pause_break = False
            if not has_punct and k < idx_b and track_words_list:
                gaps = [
                    max(0.0, float(tw[k + 1].start_ms - tw[k].end_ms))
                    for tw in track_words_list
                    if k + 1 < len(tw)
                ]
                min_gap = float(np.min(gaps)) if gaps else 0.0
                if min_gap >= 160.0 and w_clean not in PROCLITIC_WORDS:
                    is_pause_break = (
                        has_clear_acoustic_valley_across_tracks(sr, track_raws, track_words_list, s0, k)
                        if track_raws
                        else True
                    )
            if k == idx_b or has_punct or is_pause_break:
                groups.append((g_start, k))
                g_start = k + 1
        return groups

    k = idx_a
    while k <= idx_b:
        w_txt = (words[k].text or "").rstrip()
        w_clean = w_txt.lower().rstrip(".,!?;:…—")
        has_punct = w_txt.endswith(PUNCT_TUPLE)
        chunk_len = k - g_start + 1
        remaining_after = idx_b - k
        next_has_punct = (k + 1 <= idx_b) and (words[k + 1].text or "").rstrip().endswith(PUNCT_TUPLE)

        gap_to_next_ms = 999.0
        max_gap_to_next_ms = 999.0
        if k + 1 <= idx_b:
            if track_words_list:
                gaps = [
                    max(0.0, float(tw[k + 1].start_ms - tw[k].end_ms))
                    for tw in track_words_list
                    if k + 1 < len(tw)
                ]
                gap_to_next_ms = float(np.min(gaps)) if gaps else 0.0
                max_gap_to_next_ms = float(np.max(gaps)) if gaps else 0.0
            else:
                cur_end = getattr(words[k], "end_ms", 0) or 0
                nxt_start = getattr(words[k + 1], "start_ms", 0) or 0
                gap_to_next_ms = max(0.0, float(nxt_start - cur_end))
                max_gap_to_next_ms = gap_to_next_ms

        has_valley = True
        if k + 1 <= idx_b and track_raws and track_words_list:
            has_valley = has_clear_acoustic_valley_across_tracks(sr, track_raws, track_words_list, s0, k)

        if k == idx_b or has_punct or chunk_len >= 4:
            groups.append((g_start, k))
            g_start = k + 1
        elif w_clean in PROCLITIC_WORDS or (next_has_punct and not has_valley) or (remaining_after == 1 and not has_valley):
            pass
        elif (
            chunk_len == 1
            and has_valley
            and max_gap_to_next_ms >= 140.0
            and remaining_after >= 2
            and ((words[k + 1].text or "").strip().lower().rstrip(".,!?;:…—") in PROCLITIC_WORDS)
        ):
            groups.append((g_start, k))
            g_start = k + 1
        elif chunk_len >= 2 and (has_valley or gap_to_next_ms >= 75.0 or max_gap_to_next_ms >= 110.0):
            groups.append((g_start, k))
            g_start = k + 1
        elif k + 1 <= idx_b and chunk_len >= 2:
            next_clean = (words[k + 1].text or "").strip().lower().rstrip(".,!?;:…—")
            if next_clean in PROCLITIC_WORDS and (k + 2 <= idx_b):
                groups.append((g_start, k))
                g_start = k + 1
        k += 1

    return groups
