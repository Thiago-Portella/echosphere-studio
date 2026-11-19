# Role: policy
"""Política pura de alinhamento acústico contínuo para coro multi-vozes (WSOLA e busca de vale pós-fonação)."""

from __future__ import annotations

from typing import List, Tuple
import numpy as np


def _to_mono_finite(sig: np.ndarray) -> np.ndarray:
    arr = np.nan_to_num(np.asarray(sig, dtype=np.float32), nan=0.0, posinf=0.98, neginf=-0.98)
    if arr.ndim > 1:
        return 0.5 * (arr[:, 0] + arr[:, 1])
    return arr


def _nearest_zero_crossing(mono: np.ndarray, target_samp: int, radius_samp: int) -> int:
    n = mono.shape[0]
    if n < 2:
        return max(0, min(n, target_samp))
    target = max(0, min(n - 1, int(target_samp)))
    a = max(0, target - max(1, radius_samp))
    b = min(n - 1, target + max(1, radius_samp))
    seg = mono[a : b + 1]
    if seg.size < 2:
        return target
    crossings = np.where(np.diff(np.sign(seg)) != 0)[0]
    if crossings.size > 0:
        cands = a + crossings
        return int(cands[int(np.argmin(np.abs(cands - target)))])
    return int(a + int(np.argmin(np.abs(seg))))


def find_phrase_valley_cut_sample(
    sig: np.ndarray,
    sr: int,
    prev_start_ms: float,
    prev_end_ms: float,
    next_start_ms: float,
    next_end_ms: float,
) -> int:
    """Localiza o ponto silencioso em zero-crossing entre duas frases mesmo quando `prev_end_ms` invade a pausa."""
    n = sig.shape[0]
    if n <= 4 or sr <= 0:
        return 0
    mono = _to_mono_finite(sig)
    p_start = float(prev_start_ms)
    p_end = float(prev_end_ms)
    n_start = float(next_start_ms)
    n_end = float(next_end_ms)
    prev_dur = max(60.0, p_end - p_start)
    next_dur = max(60.0, n_end - n_start)
    limit_next_ms = min(n_start + min(90.0, next_dur * 0.35), max(n_start + 25.0, n_end - 40.0))
    if p_end > n_start:
        prev_span = max(0.0, n_start - p_start)
        lo_bound = max(0.0, min(p_start, n_start))
        retreat_ms = max(lo_bound, n_start - min(380.0, max(80.0, prev_span * 0.65)))
    else:
        core_prev_ms = p_start + min(prev_dur * 0.65, max(80.0, prev_dur * 0.35))
        retreat_ms = max(core_prev_ms, p_end - 380.0)
    if limit_next_ms <= retreat_ms + 25.0:
        anchor_ms = max(0.0, min(p_end, n_start))
        retreat_ms = max(0.0, min(anchor_ms, max(min(p_start, anchor_ms), anchor_ms - 80.0)))
        limit_next_ms = min(max(n_end, anchor_ms + 25.0), max(retreat_ms + 25.0, n_start + 45.0))
        if limit_next_ms <= retreat_ms:
            retreat_ms = max(0.0, anchor_ms - 25.0)
            limit_next_ms = retreat_ms + 50.0

    a = max(0, min(n - 2, int(sr * retreat_ms / 1000.0)))
    b = max(a + 2, min(n, int(sr * limit_next_ms / 1000.0)))
    win = max(16, int(sr * 0.010))
    sub = mono[a:b]
    if sub.shape[0] <= win * 2:
        return _nearest_zero_crossing(mono, (a + b) // 2, int(sr * 0.008))

    energy = np.convolve(sub * sub, np.ones(win, dtype=np.float32) / float(win), mode="valid")
    rms = np.sqrt(np.maximum(energy, 0.0))
    min_rms = float(np.min(rms))
    max_rms = float(np.max(rms))
    # Prioriza o trecho de vale mais profundo próximo ao centro do silêncio após o decaimento da frase anterior
    quiet_thresh = max(min_rms * 1.8, min(0.0035, max_rms * 0.08))
    quiet_idxs = np.where(rms <= quiet_thresh)[0]
    if quiet_idxs.size > 0:
        # Escolhe o maior bloco contíguo de silêncio e posiciona o corte após a queda inicial da consoante
        breaks = np.where(np.diff(quiet_idxs) > 2)[0]
        runs = np.split(quiet_idxs, breaks + 1) if breaks.size > 0 else [quiet_idxs]
        best_run = max(runs, key=lambda r: (r.size, -float(np.mean(rms[r]))))
        pick_local = int(best_run[min(best_run.size - 1, max(0, int(best_run.size * 0.45)))])
    else:
        pick_local = int(np.argmin(rms))
    cand = a + pick_local + win // 2
    return _nearest_zero_crossing(mono, cand, int(sr * 0.008))


def _wsola_piecewise_stereo(
    seg: np.ndarray,
    sr: int,
    in_anchors: List[int],
    out_anchors: List[int],
) -> np.ndarray:
    """Executa WSOLA estéreo contínuo ao longo de segmentos mapeados por âncoras sem quebrar fase."""
    arr = np.nan_to_num(np.asarray(seg, dtype=np.float32), nan=0.0, posinf=0.98, neginf=-0.98)
    was_1d = arr.ndim == 1
    stereo = np.column_stack([arr, arr]) if was_1d else arr[:, :2].copy()
    n_in = stereo.shape[0]
    n_out = max(1, int(out_anchors[-1]))
    if n_in < max(64, int(sr * 0.055)) or n_out < max(64, int(sr * 0.055)):
        return arr.copy()

    if len(in_anchors) == 2 and abs(n_out - n_in) <= int(sr * 0.012):
        return arr.copy()

    win_size = max(128, int(sr * 0.032))
    if win_size % 2 != 0:
        win_size += 1
    if n_in <= win_size + 16:
        return arr.copy()
    hop_syn = win_size // 2
    tol = max(16, int(sr * 0.010))

    hann = np.hanning(win_size).astype(np.float32)
    hann_col = hann[:, None]
    mono = 0.5 * (stereo[:, 0] + stereo[:, 1])

    out = np.zeros((n_out + win_size, 2), dtype=np.float32)
    win_sum = np.zeros(n_out + win_size, dtype=np.float32)

    # Copia o primeiro quadro exatamente da origem para preservar o ataque inicial limpo
    out[:win_size] += stereo[:win_size] * hann_col
    win_sum[:win_size] += hann

    in_arr = np.asarray(in_anchors, dtype=np.float64)
    out_arr = np.asarray(out_anchors, dtype=np.float64)

    syn_pos = hop_syn
    while syn_pos < n_out:
        expected_in = int(round(np.interp(float(syn_pos), out_arr, in_arr)))
        expected_in = max(0, min(n_in - win_size, expected_in))

        # Busca por similaridade na região de overlap com a metade inicial do quadro candidato
        ov_len = hop_syn
        ref_slice = out[syn_pos : syn_pos + ov_len]
        ref_mono = 0.5 * (ref_slice[:, 0] + ref_slice[:, 1])
        norm_slice = np.maximum(win_sum[syn_pos : syn_pos + ov_len], 1e-4)
        ref_mono = ref_mono / norm_slice
        ref_energy = float(np.dot(ref_mono, ref_mono))

        best_in = expected_in
        if ref_energy > 1e-7:
            lo = max(0, expected_in - tol)
            hi = min(n_in - win_size, expected_in + tol)
            if hi > lo:
                best_score = -2.0
                # Passo de 2 amostras (~0.045ms) mantém alta precisão com metade do custo de busca
                step = 2 if (hi - lo) > 96 else 1
                ref_w = ref_mono * hann[:ov_len]
                ref_norm = float(np.sqrt(np.dot(ref_w, ref_w))) + 1e-9
                for cand in range(lo, hi + 1, step):
                    cand_seg = mono[cand : cand + ov_len] * hann[:ov_len]
                    cand_norm = float(np.sqrt(np.dot(cand_seg, cand_seg))) + 1e-9
                    score = float(np.dot(ref_w, cand_seg)) / (ref_norm * cand_norm)
                    if score > best_score:
                        best_score = score
                        best_in = cand

        out[syn_pos : syn_pos + win_size] += stereo[best_in : best_in + win_size] * hann_col
        win_sum[syn_pos : syn_pos + win_size] += hann
        syn_pos += hop_syn

    valid_w = np.where(win_sum[:n_out] > 1e-4, win_sum[:n_out], 1.0)
    res = out[:n_out] / valid_w[:, None]
    res = np.clip(np.nan_to_num(res, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98).astype(np.float32)
    return res[:, 0] if was_1d else res


def wsola_time_scale_stereo(
    seg: np.ndarray,
    sr: int,
    target_frames: int,
    min_ratio: float = 0.72,
    max_ratio: float = 1.38,
) -> np.ndarray:
    """Escala a duração de um trecho vocal estéreo via WSOLA mantendo 100% do pitch original."""
    n_in = int(seg.shape[0])
    if n_in <= 0:
        return seg.copy()
    lo_frames = max(1, int(round(n_in * float(min_ratio))))
    hi_frames = max(lo_frames, int(round(n_in * float(max_ratio))))
    clamped_target = max(lo_frames, min(hi_frames, int(target_frames)))
    return _wsola_piecewise_stereo(seg, sr, [0, n_in], [0, clamped_target])


def warp_phrase_by_internal_subblocks(
    phrase_seg: np.ndarray,
    sr: int,
    rel_anchor_samps: List[int],
    target_anchor_samps: List[int],
    max_ratio_dev: float = 0.28,
) -> Tuple[np.ndarray, List[int]]:
    """
    Ajusta continuamente a cadência de uma frase inteira através de âncoras internas de sub-blocos
    usando um único acumulador WSOLA contínuo (zero cortes e zero buracos mudos intra-frase).
    Retorna `(audio_deformado, ancoras_finais_alcancadas)`.
    """
    n_in = int(phrase_seg.shape[0])
    m = len(rel_anchor_samps) - 1
    if n_in <= 0 or m < 1 or len(rel_anchor_samps) != len(target_anchor_samps) or n_in < m:
        return phrase_seg.copy(), list(rel_anchor_samps)

    in_pts = [max(0, min(n_in, int(x))) for x in rel_anchor_samps]
    in_pts[0] = 0
    in_pts[-1] = n_in
    for i in range(1, m):
        lo = in_pts[i - 1] + 1
        hi = n_in - (m - i)
        in_pts[i] = max(lo, min(hi, in_pts[i]))

    min_r = max(0.55, 1.0 - float(max_ratio_dev))
    max_r = min(1.50, 1.0 + float(max_ratio_dev))
    out_pts: List[int] = [0]
    for i in range(1, len(in_pts)):
        seg_in_len = max(1, in_pts[i] - in_pts[i - 1])
        req_out_len = max(1, int(target_anchor_samps[i]) - int(target_anchor_samps[i - 1]))
        clamped_len = max(max(1, int(round(seg_in_len * min_r))), min(int(round(seg_in_len * max_r)), req_out_len))
        out_pts.append(out_pts[-1] + clamped_len)

    warped = _wsola_piecewise_stereo(phrase_seg, sr, in_pts, out_pts)
    return warped, out_pts
