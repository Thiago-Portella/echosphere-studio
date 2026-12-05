# Role: service
"""Serviço de execução de síntese TTS, fallback de voz restrita/offline e velocidade para diálogos."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import uuid

import soundfile as sf

from backend.services.elevenlabs.dialogue_gen_prep_service import DialogueGenPrep

_RESTRICTED_VOICE_ERRORS = (
    "paid_plan_required",
    "famous_voice_not_permitted",
    "voice_access_denied",
)
_FEM_KEYWORDS = ("MULHER", "FEM", "DAMA", "MAE", "MÃE", "AVO", "AVÓ", "GAROTA", "MENINA", "SENHORA", "VOZ")


@dataclass
class DialogueSynthResult:
    """Resultado consolidado da etapa de síntese/cache de diálogo."""

    wav_cache_path: Path
    cache_hash: str
    cache_key: str
    cache_hit: bool
    used_offline_fallback: bool
    api_error_note: str
    tier_fallback_voice_name: str
    char_cost: int
    credits_charged: float
    audio_duration_ms: int
    word_timings_rel_ms: List[Tuple[str, int, int]]


def _resolve_restricted_fallback_voice(svc: Any, voice_id: str, norm_speaker: str) -> Tuple[str, str]:
    all_v = svc._get_merged_voice_catalog()
    orig_v = next((v for v in all_v if v["voice_id"] == voice_id), None)
    if orig_v:
        default_gender = "Feminino" if any(w in norm_speaker for w in _FEM_KEYWORDS) else "Masculino"
        orig_gender = orig_v.get("gender", default_gender)
    else:
        orig_gender = (
            "Feminino"
            if any(w in norm_speaker for w in _FEM_KEYWORDS if w != "VOZ")
            else "Masculino"
        )
    fallback_vid = "XrExE9yKIg1WjnnlVkGX" if orig_gender == "Feminino" else "JBFqnCBsd6RMkjVDRZzb"
    fallback_vname = "Matilda" if orig_gender == "Feminino" else "George"
    return fallback_vid, fallback_vname


def _staged_path(target: Path) -> Path:
    return target.with_name(f".{target.stem}.{uuid.uuid4().hex[:8]}.tmp.wav")


def _apply_speed_override_to_wav(
    wav_cache_path: Path,
    spd_ov: Any,
    audio_duration_ms: int,
    word_timings_rel_ms: List[Tuple[str, int, int]],
    *,
    final_wav_path: Optional[Path] = None,
) -> Tuple[int, List[Tuple[str, int, int]]]:
    dest_path = final_wav_path or wav_cache_path
    if not wav_cache_path.exists():
        return audio_duration_ms, word_timings_rel_ms
    if spd_ov is None or abs(float(spd_ov) - 1.0) <= 0.02:
        if wav_cache_path != dest_path:
            os.replace(str(wav_cache_path), str(dest_path))
        return audio_duration_ms, word_timings_rel_ms
    from backend.engine.sfx_surgical_dsp_policy import apply_surgical_sfx_transform

    raw_sp, sp_sr = sf.read(str(wav_cache_path), dtype="float32", always_2d=True)
    scaled_sp = apply_surgical_sfx_transform(
        raw_sp, sample_rate=int(sp_sr), speed_ratio=float(spd_ov), fade_in_ms=0, fade_out_ms=0
    )
    out_tmp = _staged_path(dest_path)
    try:
        sf.write(str(out_tmp), scaled_sp, int(sp_sr))
        os.replace(str(out_tmp), str(dest_path))
    finally:
        out_tmp.unlink(missing_ok=True)
    new_dur = max(200, int(round((scaled_sp.shape[0] / float(sp_sr)) * 1000.0)))
    ratio_sp = float(scaled_sp.shape[0]) / float(max(1, raw_sp.shape[0]))
    scaled_timings = [(wt, int(round(s * ratio_sp)), int(round(e * ratio_sp))) for wt, s, e in word_timings_rel_ms]
    return new_dur, scaled_timings


def execute_dialogue_synthesis(
    svc: Any, prep: DialogueGenPrep, force_new_take: bool, active_panel: str
) -> Tuple[Optional[DialogueSynthResult], Optional[Dict[str, Any]]]:
    """Executa síntese na API ou simulação offline quando não há cache hit."""
    wav_cache_path, cache_hash, cache_key = prep.wav_cache_path, prep.cache_hash, prep.cache_key
    audio_duration_ms, word_timings_rel_ms = prep.audio_duration_ms, list(prep.word_timings_rel_ms)
    if prep.cache_hit:
        return DialogueSynthResult(
            wav_cache_path=wav_cache_path, cache_hash=cache_hash, cache_key=cache_key, cache_hit=True,
            used_offline_fallback=False, api_error_note="", tier_fallback_voice_name="",
            char_cost=0, credits_charged=0.0, audio_duration_ms=audio_duration_ms, word_timings_rel_ms=word_timings_rel_ms,
        ), None

    line, cast = prep.line, prep.cast
    used_offline_fallback, api_error_note, tier_fallback_voice_name = False, "", ""
    char_cost, credits_charged = len(prep.synth_text), 0.0
    staged_wav: Optional[Path] = None
    try:
        if svc._api_key:
            staged_wav = _staged_path(wav_cache_path)
            api_ok, audio_duration_ms, word_timings_rel_ms, api_err = svc._call_elevenlabs_with_timestamps(
                voice_id=cast.voice_id, model_id=prep.model_id, text=prep.synth_text,
                previous_text=prep.previous_text, next_text=prep.next_text, stability=prep.stability,
                similarity_boost=prep.similarity, style=prep.style,
                seed=prep.take_seed if force_new_take else None, out_wav_path=staged_wav,
            )
            if not api_ok and any(err_code in api_err for err_code in _RESTRICTED_VOICE_ERRORS):
                staged_wav.unlink(missing_ok=True)
                fallback_vid, fallback_vname = _resolve_restricted_fallback_voice(svc, cast.voice_id, prep.norm_speaker)
                # Recalcula hash e caminho com a voz substituta para não contaminar o cache da voz restrita.
                if hasattr(svc, "compute_line_cache_hash"):
                    fb_hash = svc.compute_line_cache_hash(
                        voice_id=fallback_vid, model_id=prep.model_id,
                        text=f"{prep.synth_text}|spd={prep.spd_ov}" if prep.spd_ov is not None else prep.synth_text,
                        emotion_cue=line.emotion_cue, stability=prep.stability,
                        similarity_boost=prep.similarity, style=prep.style, take_seed=prep.take_seed,
                    )
                else:
                    fb_hash = hashlib.sha256(f"{fallback_vid}|{prep.cache_hash}".encode("utf-8")).hexdigest()[:32]
                fb_wav_path = svc.cache_dir / f"{fb_hash}.wav"
                staged_wav = _staged_path(fb_wav_path)
                api_ok, audio_duration_ms, word_timings_rel_ms, api_err2 = svc._call_elevenlabs_with_timestamps(
                    voice_id=fallback_vid, model_id=prep.model_id, text=prep.synth_text,
                    previous_text=prep.previous_text, next_text=prep.next_text, stability=prep.stability,
                    similarity_boost=prep.similarity, style=prep.style,
                    seed=prep.take_seed if force_new_take else None, out_wav_path=staged_wav,
                )
                if api_ok:
                    cache_hash, cache_key, wav_cache_path = fb_hash, fb_hash, fb_wav_path
                    tier_fallback_voice_name = fallback_vname
                    cast.voice_id, cast.voice_name = fallback_vid, f"{fallback_vname} (Voz Oficial)"
                    api_error_note = f"voice_restricted_on_api_substituted_with_{fallback_vname}"
                else:
                    api_error_note = api_err2
            elif not api_ok:
                api_error_note = api_err

            if api_ok:
                svc._session_api_calls += 1
                credits_charged = round(char_cost * prep.credit_mult, 1)
                svc._session_credits_used += credits_charged
            else:
                effective_err = api_error_note or api_err
                if not svc._is_test_runtime():
                    err_msg = svc._format_api_error_message(line.speaker, effective_err)
                    svc.telemetry.record_event({
                        "category": "ANOMALY", "source": "BACKEND", "active_panel": active_panel,
                        "cursor_ms": line.start_ms, "is_playing": False, "summary": err_msg,
                        "details": {"line_id": line.id, "speaker": line.speaker, "api_error_note": effective_err},
                    })
                    return None, {"ok": False, "line_id": line.id, "speaker": line.speaker, "api_error_note": effective_err, "spoken": err_msg}
                used_offline_fallback = True
        else:
            if not svc._is_test_runtime():
                err_msg = (
                    f"Chave da API ElevenLabs não configurada para gerar a voz de {line.speaker}. "
                    "Abra as Configurações (Alt+5, opção 7) e informe sua chave."
                )
                return None, {"ok": False, "line_id": line.id, "speaker": line.speaker, "spoken": err_msg}
            used_offline_fallback = True

        if used_offline_fallback:
            if staged_wav is not None:
                staged_wav.unlink(missing_ok=True)
            # Prefixamos com offline_ para nunca contaminar o cache de síntese neural da API.
            cache_key = f"offline_{cache_hash}"
            wav_cache_path = svc.cache_dir / f"{cache_key}.wav"
            staged_wav = _staged_path(wav_cache_path)
            char_cost, credits_charged = 0, 0.0
            audio_duration_ms, word_timings_rel_ms = svc._synthesize_expressive_local_take(
                text=prep.synth_text, voice_id=cast.voice_id, emotion_cue=line.emotion_cue,
                take_seed=prep.take_seed, out_wav_path=staged_wav,
            )

        audio_duration_ms, word_timings_rel_ms = _apply_speed_override_to_wav(
            staged_wav or wav_cache_path, prep.spd_ov, audio_duration_ms, word_timings_rel_ms, final_wav_path=wav_cache_path
        )
    finally:
        if staged_wav is not None:
            staged_wav.unlink(missing_ok=True)
    svc._save_cache_meta_by_key(
        cache_key,
        {
            "cache_hash": cache_hash, "speaker": prep.norm_speaker, "voice_id": cast.voice_id,
            "voice_name": cast.voice_name, "model_id": prep.model_id, "emotion_cue": line.emotion_cue,
            "used_offline_fallback": used_offline_fallback, "duration_ms": audio_duration_ms,
            "words": [{"text": w_txt, "rel_start_ms": s_ms, "rel_end_ms": e_ms} for w_txt, s_ms, e_ms in word_timings_rel_ms],
        },
    )
    return DialogueSynthResult(
        wav_cache_path=wav_cache_path, cache_hash=cache_hash, cache_key=cache_key, cache_hit=False,
        used_offline_fallback=used_offline_fallback, api_error_note=api_error_note,
        tier_fallback_voice_name=tier_fallback_voice_name, char_cost=char_cost,
        credits_charged=credits_charged, audio_duration_ms=audio_duration_ms, word_timings_rel_ms=word_timings_rel_ms,
    ), None
