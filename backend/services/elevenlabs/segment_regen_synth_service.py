# Role: service
"""Serviço de síntese e cache para regeneração de trecho de fala (`regenerate_line_segment`)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import soundfile as sf

from backend.services.elevenlabs.segment_regen_prep_service import SegmentRegenPrep


@dataclass
class SegmentSynthResult:
    """Resultado da síntese/cache do trecho antes da emenda no áudio da fala."""

    wav_cache_path: Path
    cache_key: str
    cache_hit: bool
    used_offline_fallback: bool
    api_error_note: str
    char_cost: int
    credits_charged: float
    seg_timings: List[Tuple[str, int, int]]
    seg_duration_ms: int


def synthesize_segment_audio(
    svc: Any,
    prep: SegmentRegenPrep,
    force_new_take: bool,
) -> Tuple[Optional[SegmentSynthResult], Optional[Dict[str, Any]]]:
    """Consulta cache do trecho ou sintetiza via ElevenLabs API / simulação local."""
    wav_cache_path = prep.wav_cache_path
    cache_key = prep.cache_key
    cache_hit = False
    used_offline_fallback = False
    api_error_note = ""
    char_cost = 0
    credits_charged = 0.0
    seg_timings: List[Tuple[str, int, int]] = []
    seg_duration_ms = 0

    if not force_new_take and wav_cache_path.exists():
        meta = svc._load_cache_meta_by_key(cache_key, prep.meta_cache_path)
        if meta is not None and not (svc._api_key and meta.get("used_offline_fallback", False)):
            cache_hit = True
            svc._session_cache_hits += 1
            seg_timings = [
                (str(w["text"]), int(w["rel_start_ms"]), int(w["rel_end_ms"]))
                for w in meta.get("words", [])
            ]
            seg_duration_ms = int(meta.get("duration_ms", 0))

    if not cache_hit:
        char_cost = len(prep.synth_segment_text)
        if svc._api_key:
            api_ok, seg_duration_ms, seg_timings, api_err = svc._call_elevenlabs_with_timestamps(
                voice_id=prep.cast.voice_id,
                model_id=prep.model_id,
                text=prep.synth_segment_text,
                previous_text=prep.previous_text,
                next_text=prep.next_text,
                stability=prep.stability,
                similarity_boost=prep.similarity,
                style=prep.style,
                seed=prep.take_seed if force_new_take else None,
                out_wav_path=wav_cache_path,
            )
            if api_ok:
                svc._session_api_calls += 1
                credits_charged = round(char_cost * prep.credit_mult, 1)
                svc._session_credits_used += credits_charged
            else:
                api_error_note = api_err
                if not svc._is_test_runtime():
                    return None, {
                        "ok": False,
                        "line_id": prep.line.id,
                        "speaker": prep.target_spk,
                        "api_error_note": api_error_note,
                        "spoken": svc._format_api_error_message(prep.target_spk, api_error_note),
                    }
                used_offline_fallback = True
        else:
            if not svc._is_test_runtime():
                return None, {
                    "ok": False,
                    "line_id": prep.line.id,
                    "speaker": prep.target_spk,
                    "spoken": "Chave da API ElevenLabs não configurada. Configure em Alt+5.",
                }
            used_offline_fallback = True

        if used_offline_fallback:
            cache_key = f"offline_{prep.cache_hash}"
            wav_cache_path = svc.cache_dir / f"{cache_key}.wav"
            char_cost = 0
            credits_charged = 0.0
            seg_duration_ms, seg_timings = svc._synthesize_expressive_local_take(
                text=prep.synth_segment_text,
                voice_id=prep.cast.voice_id,
                emotion_cue="NEUTRO",
                take_seed=prep.take_seed,
                out_wav_path=wav_cache_path,
            )

        if prep.spd_ov is not None and abs(float(prep.spd_ov) - 1.0) > 0.02 and wav_cache_path.exists():
            from backend.engine.sfx_surgical_dsp_policy import apply_surgical_sfx_transform

            raw_sp, sp_sr = sf.read(str(wav_cache_path), dtype="float32", always_2d=True)
            scaled_sp = apply_surgical_sfx_transform(
                raw_sp, sample_rate=int(sp_sr), speed_ratio=float(prep.spd_ov), fade_in_ms=0, fade_out_ms=0
            )
            sf.write(str(wav_cache_path), scaled_sp, int(sp_sr))
            seg_duration_ms = max(200, int(round((scaled_sp.shape[0] / float(sp_sr)) * 1000.0)))
            ratio_sp = scaled_sp.shape[0] / float(max(1, raw_sp.shape[0]))
            seg_timings = [(wt, int(round(s * ratio_sp)), int(round(e * ratio_sp))) for wt, s, e in seg_timings]

        svc._save_cache_meta_by_key(
            cache_key,
            {
                "cache_hash": prep.cache_hash,
                "kind": "SEGMENT",
                "speaker": prep.target_spk,
                "voice_id": prep.cast.voice_id,
                "voice_name": prep.cast.voice_name,
                "model_id": prep.model_id,
                "segment_text": prep.synth_segment_text,
                "used_offline_fallback": used_offline_fallback,
                "duration_ms": seg_duration_ms,
                "words": [
                    {"text": w_txt, "rel_start_ms": s_ms, "rel_end_ms": e_ms}
                    for w_txt, s_ms, e_ms in seg_timings
                ],
            },
        )

    return SegmentSynthResult(
        wav_cache_path=wav_cache_path,
        cache_key=cache_key,
        cache_hit=cache_hit,
        used_offline_fallback=used_offline_fallback,
        api_error_note=api_error_note,
        char_cost=char_cost,
        credits_charged=credits_charged,
        seg_timings=seg_timings,
        seg_duration_ms=seg_duration_ms,
    ), None
