# Role: service
"""Serviço de síntese e cache para anexação de camada de voz (`append_voice_layer`)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.models.project import DialogueLine, ProjectModel, Scene

_RESTRICTED_VOICE_ERRORS = (
    "paid_plan_required",
    "famous_voice_not_permitted",
    "voice_access_denied",
)


@dataclass
class VoiceLayerSynthResult:
    """Resultado da etapa de cache/síntese de uma nova camada de voz."""

    wav_cache_path: Path
    cache_hash: str
    cache_hit: bool
    audio_duration_ms: int
    word_timings_rel_ms: List[Tuple[str, int, int]]
    voice_id: str = ""
    voice_name: str = ""


def synthesize_voice_layer(
    svc: Any,
    project: ProjectModel,
    scene: Scene,
    line: DialogueLine,
    voice_id: str,
    voice_name: str,
    active_panel: str,
) -> Tuple[Optional[VoiceLayerSynthResult], Optional[Dict[str, Any]]]:
    """Resolve modelo, parâmetros da voz, cache SHA-256 e executa síntese API/offline."""
    mode_info = svc.MODEL_MAP.get(project.settings.elevenlabs_quality_mode, svc.MODEL_MAP["DRAFT_FLASH"])
    model_id = str(mode_info["model_id"])
    credit_mult = float(mode_info["credit_multiplier"])

    all_voices = svc._get_merged_voice_catalog()
    v_info = next((v for v in all_voices if v["voice_id"] == voice_id), None)
    stability = line.stability_override if line.stability_override is not None else (float(v_info["stability"]) if v_info else 0.50)
    style = line.style_override if line.style_override is not None else (float(v_info["style"]) if v_info else 0.40)
    similarity = float(v_info["similarity_boost"]) if v_info else 0.75

    from backend.engine.dialogue_leveler_policy import apply_pronunciation_lexicon
    from backend.services.elevenlabs.dialogue_gen_synth_service import _apply_speed_override_to_wav

    lexicon = dict(getattr(project.settings, "pronunciation_lexicon", None) or {})
    synth_text = apply_pronunciation_lexicon(line.text, lexicon)
    line_idx = next((i for i, ln in enumerate(scene.lines) if ln.id == line.id), 0)
    previous_text = apply_pronunciation_lexicon(scene.lines[line_idx - 1].text, lexicon) if line_idx > 0 else None
    next_text = apply_pronunciation_lexicon(scene.lines[line_idx + 1].text, lexicon) if line_idx < len(scene.lines) - 1 else None

    spd_ov = getattr(line, "speed_override", None)
    cache_hash = svc.compute_line_cache_hash(
        voice_id=voice_id,
        model_id=model_id,
        text=f"{synth_text}|spd={spd_ov}" if spd_ov is not None else synth_text,
        emotion_cue=line.emotion_cue,
        stability=stability,
        similarity_boost=similarity,
        style=style,
        take_seed=0,
    )

    cache_prefix = "" if svc._api_key else "offline_"
    cache_key = f"{cache_prefix}{cache_hash}"
    wav_cache_path = svc.cache_dir / f"{cache_key}.wav"
    meta_cache_path = svc.cache_dir / f"{cache_key}.json"

    cache_hit = False
    used_offline_fallback = False
    word_timings_rel_ms: List[Tuple[str, int, int]] = []
    audio_duration_ms = max(800, line.end_ms - line.start_ms)

    if wav_cache_path.exists():
        meta = svc._load_cache_meta_by_key(cache_key, meta_cache_path)
        if meta is not None and not (svc._api_key and meta.get("used_offline_fallback", False)):
            cache_hit = True
            svc._session_cache_hits += 1
            word_timings_rel_ms = [
                (str(w["text"]), int(w["rel_start_ms"]), int(w["rel_end_ms"]))
                for w in meta.get("words", [])
            ]
            audio_duration_ms = int(meta.get("duration_ms", audio_duration_ms))

    if not cache_hit:
        char_cost = len(synth_text)
        if svc._api_key:
            api_ok, audio_duration_ms, word_timings_rel_ms, api_err = svc._call_elevenlabs_with_timestamps(
                voice_id=voice_id,
                model_id=model_id,
                text=synth_text,
                previous_text=previous_text,
                next_text=next_text,
                stability=stability,
                similarity_boost=similarity,
                style=style,
                seed=None,
                out_wav_path=wav_cache_path,
            )
            if not api_ok and any(err_code in api_err for err_code in _RESTRICTED_VOICE_ERRORS):
                orig_gender = v_info.get("gender", "Feminino") if v_info else "Feminino"
                fallback_vid = "XrExE9yKIg1WjnnlVkGX" if orig_gender == "Feminino" else "JBFqnCBsd6RMkjVDRZzb"
                fallback_vname = "Matilda (Voz Oficial)" if orig_gender == "Feminino" else "George (Voz Oficial)"
                fb_info = next((v for v in all_voices if v["voice_id"] == fallback_vid), None)
                fb_stab = line.stability_override if line.stability_override is not None else (float(fb_info["stability"]) if fb_info else stability)
                fb_style = line.style_override if line.style_override is not None else (float(fb_info["style"]) if fb_info else style)
                fb_sim = float(fb_info["similarity_boost"]) if fb_info else similarity
                fb_hash = svc.compute_line_cache_hash(
                    voice_id=fallback_vid,
                    model_id=model_id,
                    text=f"{synth_text}|spd={spd_ov}" if spd_ov is not None else synth_text,
                    emotion_cue=line.emotion_cue,
                    stability=fb_stab,
                    similarity_boost=fb_sim,
                    style=fb_style,
                    take_seed=0,
                )
                fb_wav_path = svc.cache_dir / f"{fb_hash}.wav"
                api_ok, audio_duration_ms, word_timings_rel_ms, api_err = svc._call_elevenlabs_with_timestamps(
                    voice_id=fallback_vid,
                    model_id=model_id,
                    text=synth_text,
                    previous_text=previous_text,
                    next_text=next_text,
                    stability=fb_stab,
                    similarity_boost=fb_sim,
                    style=fb_style,
                    seed=None,
                    out_wav_path=fb_wav_path,
                )
                if api_ok:
                    voice_id = fallback_vid
                    voice_name = fallback_vname
                    cache_hash = fb_hash
                    cache_key = fb_hash
                    wav_cache_path = fb_wav_path
            if api_ok:
                svc._session_api_calls += 1
                credits_charged = round(char_cost * credit_mult, 1)
                svc._session_credits_used += credits_charged
            else:
                if not svc._is_test_runtime():
                    err_msg = svc._format_api_error_message(line.speaker, api_err)
                    svc.telemetry.record_event(
                        {
                            "category": "ANOMALY",
                            "source": "BACKEND",
                            "active_panel": active_panel,
                            "cursor_ms": line.start_ms,
                            "is_playing": False,
                            "summary": err_msg,
                            "details": {"line_id": line.id, "speaker": line.speaker, "api_error_note": api_err},
                        }
                    )
                    return None, {
                        "ok": False, "line_id": line.id, "speaker": line.speaker,
                        "api_error_note": api_err, "spoken": err_msg,
                    }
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
            cache_key = f"offline_{cache_hash}"
            wav_cache_path = svc.cache_dir / f"{cache_key}.wav"
            audio_duration_ms, word_timings_rel_ms = svc._synthesize_expressive_local_take(
                text=synth_text,
                voice_id=voice_id,
                emotion_cue=line.emotion_cue,
                take_seed=0,
                out_wav_path=wav_cache_path,
            )

        audio_duration_ms, word_timings_rel_ms = _apply_speed_override_to_wav(
            wav_cache_path, spd_ov, audio_duration_ms, word_timings_rel_ms
        )

        svc._save_cache_meta_by_key(
            cache_key,
            {
                "cache_hash": cache_hash,
                "speaker": line.speaker,
                "voice_id": voice_id,
                "voice_name": voice_name,
                "model_id": model_id,
                "emotion_cue": line.emotion_cue,
                "used_offline_fallback": used_offline_fallback,
                "duration_ms": audio_duration_ms,
                "words": [
                    {"text": w_txt, "rel_start_ms": s_ms, "rel_end_ms": e_ms}
                    for w_txt, s_ms, e_ms in word_timings_rel_ms
                ],
            },
        )

    return VoiceLayerSynthResult(
        wav_cache_path=wav_cache_path,
        cache_hash=cache_hash,
        cache_hit=cache_hit,
        audio_duration_ms=audio_duration_ms,
        word_timings_rel_ms=word_timings_rel_ms,
        voice_id=voice_id,
        voice_name=voice_name,
    ), None
