# Role: adapter
"""Adaptador DSP e I/O para recorte, cruzamento por zero e emenda crossfade de trechos."""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import soundfile as sf

from backend.models.project import WordToken
from backend.services.elevenlabs.segment_regen_prep_service import SegmentRegenPrep
from backend.services.elevenlabs.segment_regen_synth_service import SegmentSynthResult
from backend.services.elevenlabs_segment_policy import heal_track_words_alignment


@dataclass
class SegmentSpliceOutput:
    """Resultado físico da emenda em `assets/audio/take_*.wav` e métricas temporais."""

    dest_path: Path
    ts_ms: int
    new_dur_ms: int
    delta_ms: int
    mid_start_samp: int
    trim_s_ms: int
    trk_words: List[WordToken]
    t_offset_ms: int
    seg_timings: List[Tuple[str, int, int]]


def _eq_power_fade(n: int) -> Tuple[np.ndarray, np.ndarray]:
    t = np.clip(np.linspace(0.0, 1.0, n, dtype=np.float32), 0.0, 1.0)
    return (
        np.cos(t * np.pi / 2.0)[:, None].astype(np.float32),
        np.sin(t * np.pi / 2.0)[:, None].astype(np.float32),
    )


def splice_regenerated_segment_wav(
    svc: Any,
    prep: SegmentRegenPrep,
    synth: SegmentSynthResult,
) -> Tuple[Optional[SegmentSpliceOutput], Optional[Dict[str, Any]]]:
    """Recorta o trecho sintetizado, emenda com crossfade equal-power e grava novo take WAV."""
    wav_key = str(synth.wav_cache_path)
    if wav_key in svc.audio_engine._wav_ram_cache and not synth.cache_hit:
        del svc.audio_engine._wav_ram_cache[wav_key]
    seg_sig = svc.audio_engine._load_wav_cached(wav_key)
    if seg_sig is None or seg_sig.shape[0] == 0:
        return None, {"ok": False, "spoken": "Falha ao carregar o áudio do trecho regenerado."}
    seg_sig = np.nan_to_num(np.asarray(seg_sig, dtype=np.float32), nan=0.0, posinf=0.0, neginf=0.0)
    seg_total_ms = int(seg_sig.shape[0] * 1000.0 / svc.sr)

    seg_timings = list(synth.seg_timings)
    if not seg_timings:
        seg_timings = svc._estimate_word_timings_proportional(prep.synth_segment_text, max(200, seg_total_ms))

    trim_s_ms = max(0, int(seg_timings[0][1]) - 30)
    trim_e_ms = min(seg_total_ms, int(seg_timings[-1][2]) + 80)
    if trim_e_ms <= trim_s_ms:
        trim_s_ms, trim_e_ms = 0, seg_total_ms
    s_samp = int(svc.sr * trim_s_ms / 1000.0)
    e_samp = max(s_samp + 1, min(seg_sig.shape[0], int(svc.sr * trim_e_ms / 1000.0)))
    mid = np.ascontiguousarray(seg_sig[s_samp:e_samp, :2], dtype=np.float32)

    line = prep.line
    track = prep.track
    raw_src = prep.raw_src
    trk_words = (
        [w.model_copy(deep=True) for w in track.words]
        if (track is not None and getattr(track, "words", None) and len(track.words) > prep.j)
        else [w.model_copy(deep=True) for w in prep.words]
    )
    t_offset_ms = int(getattr(track, "time_offset_ms", 0) or 0) if track is not None else 0
    src_len = raw_src.shape[0]
    src_dur_ms = int(round(src_len * 1000.0 / svc.sr))
    base_abs_ms = line.start_ms + t_offset_ms

    heal_track_words_alignment(trk_words, prep.words, line.start_ms, base_abs_ms, src_dur_ms)

    reg_s_ms = max(0, trk_words[prep.i].start_ms - base_abs_ms)
    reg_e_ms = max(reg_s_ms + 40, trk_words[prep.j].end_ms - base_abs_ms)
    reg_s = min(src_len, int(svc.sr * reg_s_ms / 1000.0))
    reg_e = min(src_len, int(svc.sr * reg_e_ms / 1000.0))
    dsp = svc.audio_engine.dsp
    if 0 < reg_s < src_len:
        reg_s = max(0, min(src_len, dsp.find_nearest_zero_crossing(raw_src, reg_s, search_window_ms=10)))
    if 0 < reg_e < src_len:
        reg_e = max(0, min(src_len, dsp.find_nearest_zero_crossing(raw_src, reg_e, search_window_ms=10)))
    reg_e = max(reg_s, reg_e)

    pre = raw_src[:reg_s, :2]
    post = raw_src[reg_e:, :2]
    xf_target = max(8, int(svc.sr * 0.008))
    xf1 = min(xf_target, pre.shape[0], mid.shape[0] // 2)
    xf2 = min(xf_target, post.shape[0], max(0, (mid.shape[0] - xf1)) // 2)

    pieces: List[np.ndarray] = []
    if xf1 > 0:
        f_out, f_in = _eq_power_fade(xf1)
        pieces.append(pre[:-xf1])
        pieces.append(pre[-xf1:] * f_out + mid[:xf1] * f_in)
    else:
        pieces.append(pre)
    mid_body = mid[xf1:]
    if xf2 > 0:
        f_out, f_in = _eq_power_fade(xf2)
        pieces.append(mid_body[:-xf2])
        pieces.append(mid_body[-xf2:] * f_out + post[:xf2] * f_in)
        pieces.append(post[xf2:])
    else:
        pieces.append(mid_body)
        pieces.append(post)

    out = np.vstack([p for p in pieces if p.shape[0] > 0]) if any(p.shape[0] > 0 for p in pieces) else mid
    out = np.clip(np.nan_to_num(out.astype(np.float32), nan=0.0, posinf=0.0, neginf=0.0), -1.0, 1.0).astype(np.float32)

    mid_start_samp = pre.shape[0] - xf1
    delta_samples = out.shape[0] - src_len
    delta_ms = int(round(delta_samples * 1000.0 / svc.sr))

    # Grava sempre em assets/audio/ para nunca sobrescrever o cache imutável SHA-256.
    audio_dir = svc.base_dir / "assets" / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    ts_ms = int(time.time() * 1000)
    track_suffix = f"_{track.id}" if (track is not None and len(line.voice_tracks) > 1) else ""
    dest_path = audio_dir / f"take_{line.id}{track_suffix}_{ts_ms}.wav"
    bump = 0
    while dest_path.exists():
        bump += 1
        dest_path = audio_dir / f"take_{line.id}{track_suffix}_{ts_ms + bump}.wav"
    sf.write(str(dest_path), out, svc.sr, subtype="FLOAT")
    svc.audio_engine._wav_ram_cache[str(dest_path)] = out
    new_dur_ms = int(out.shape[0] * 1000.0 / svc.sr)

    return SegmentSpliceOutput(
        dest_path=dest_path,
        ts_ms=ts_ms,
        new_dur_ms=new_dur_ms,
        delta_ms=delta_ms,
        mid_start_samp=mid_start_samp,
        trim_s_ms=trim_s_ms,
        trk_words=trk_words,
        t_offset_ms=t_offset_ms,
        seg_timings=seg_timings,
    ), None
