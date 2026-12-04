# Role: service
"""Serviço de validação, contexto dramático, elenco e consulta de cache para `generate_dialogue_line`."""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.models.project import DialogueLine, ProjectModel, Scene, VoiceCastMember
from backend.services.speaker_detection import split_speaker_names


@dataclass
class DialogueGenPrep:
    """Dados preparados antes da etapa de síntese/cache e construção de faixa."""

    scene: Scene
    line: DialogueLine
    target_spk: str
    norm_speaker: str
    cast: VoiceCastMember
    model_id: str
    credit_mult: float
    stability: float
    style: float
    similarity: float
    synth_text: str
    previous_text: Optional[str]
    next_text: Optional[str]
    take_seed: int
    spd_ov: Any
    cache_hash: str
    cache_key: str
    wav_cache_path: Path
    cache_hit: bool
    word_timings_rel_ms: List[Tuple[str, int, int]]
    audio_duration_ms: int


def _resolve_target_speaker(
    line: DialogueLine,
    project: ProjectModel,
    force_new_take: bool,
    speaker: Optional[str],
    target_speaker: Optional[str],
) -> str:
    resolved_speaker = speaker or target_speaker
    if resolved_speaker and str(resolved_speaker).strip():
        raw_target = str(resolved_speaker).strip().upper()
    elif force_new_take:
        raw_target = (
            line.last_generated_speaker
            or project.last_generated_speaker
            or (line.speakers[0] if line.speakers else line.speaker)
        )
    else:
        raw_target = line.last_generated_speaker or (line.speakers[0] if line.speakers else line.speaker)

    target_spk = str(raw_target).strip().upper() if raw_target else "LOCUTOR"
    parts = [p.upper() for p in split_speaker_names(target_spk)]
    return parts[0] if parts else target_spk


def resolve_or_create_cast_member(
    svc: Any,
    project: ProjectModel,
    target_spk: str,
) -> VoiceCastMember:
    cast = project.voice_cast.get(target_spk)
    if cast:
        return cast
    found_key = next((k for k in project.voice_cast if k.upper() == target_spk), None)
    if found_key:
        return project.voice_cast[found_key]
    default_v = svc.VOICE_CATALOG[0]
    cast = VoiceCastMember(
        speaker=target_spk,
        voice_id=default_v["voice_id"],
        voice_name=default_v["voice_name"],
        description=default_v.get("description", ""),
        stability=float(default_v.get("stability", 0.50)),
        similarity_boost=float(default_v.get("similarity_boost", 0.75)),
        style=float(default_v.get("style", 0.35)),
    )
    project.voice_cast[target_spk] = cast
    return cast


def prepare_dialogue_generation(
    svc: Any,
    project: ProjectModel,
    line_id: Optional[str],
    force_new_take: bool,
    speaker: Optional[str],
    target_speaker: Optional[str],
) -> Tuple[Optional[DialogueGenPrep], Optional[Dict[str, Any]]]:
    """Valida a fala alvo, resolve elenco/léxico/contexto e consulta o cache SHA-256."""
    target_id = line_id or project.selected_line_id
    scene, line = svc._find_line_and_scene(project, target_id)
    if not scene or not line:
        return None, {"ok": False, "spoken": "Fala não encontrada no roteiro."}

    target_spk = _resolve_target_speaker(line, project, force_new_take, speaker, target_speaker)
    norm_speaker = target_spk
    cast = resolve_or_create_cast_member(svc, project, target_spk)

    mode_info = svc.MODEL_MAP.get(project.settings.elevenlabs_quality_mode, svc.MODEL_MAP["DRAFT_FLASH"])
    model_id = str(mode_info["model_id"])
    credit_mult = float(mode_info["credit_multiplier"])
    stability = line.stability_override if line.stability_override is not None else cast.stability
    style = line.style_override if line.style_override is not None else cast.style
    similarity = cast.similarity_boost

    from backend.engine.dialogue_leveler_policy import apply_pronunciation_lexicon

    lexicon = dict(getattr(project.settings, "pronunciation_lexicon", None) or {})
    synth_text = apply_pronunciation_lexicon(line.text, lexicon)
    line_idx = next((i for i, ln in enumerate(scene.lines) if ln.id == line.id), 0)
    previous_text = apply_pronunciation_lexicon(scene.lines[line_idx - 1].text, lexicon) if line_idx > 0 else None
    next_text = apply_pronunciation_lexicon(scene.lines[line_idx + 1].text, lexicon) if line_idx < len(scene.lines) - 1 else None

    take_seed = int(time.time() * 1000) % 999999 if force_new_take else 0
    spd_ov = getattr(line, "speed_override", None)
    cache_hash = svc.compute_line_cache_hash(
        voice_id=cast.voice_id,
        model_id=model_id,
        text=f"{synth_text}|spd={spd_ov}" if spd_ov is not None else synth_text,
        emotion_cue=line.emotion_cue,
        stability=stability,
        similarity_boost=similarity,
        style=style,
        take_seed=take_seed,
    )

    cache_prefix = "" if svc._api_key else "offline_"
    cache_key = f"{cache_prefix}{cache_hash}"
    wav_cache_path = svc.cache_dir / f"{cache_key}.wav"
    meta_cache_path = svc.cache_dir / f"{cache_key}.json"

    cache_hit = False
    word_timings_rel_ms: List[Tuple[str, int, int]] = []
    audio_duration_ms = max(800, line.end_ms - line.start_ms)
    if not force_new_take and wav_cache_path.exists():
        meta = svc._load_cache_meta_by_key(cache_key, meta_cache_path)
        if meta is not None and not (svc._api_key and meta.get("used_offline_fallback", False)):
            cache_hit = True
            svc._session_cache_hits += 1
            word_timings_rel_ms = [
                (str(w["text"]), int(w["rel_start_ms"]), int(w["rel_end_ms"]))
                for w in meta.get("words", [])
            ]
            audio_duration_ms = int(meta.get("duration_ms", audio_duration_ms))

    return DialogueGenPrep(
        scene=scene, line=line, target_spk=target_spk, norm_speaker=norm_speaker,
        cast=cast, model_id=model_id, credit_mult=credit_mult, stability=stability,
        style=style, similarity=similarity, synth_text=synth_text,
        previous_text=previous_text, next_text=next_text, take_seed=take_seed,
        spd_ov=spd_ov, cache_hash=cache_hash, cache_key=cache_key,
        wav_cache_path=wav_cache_path, cache_hit=cache_hit,
        word_timings_rel_ms=word_timings_rel_ms, audio_duration_ms=audio_duration_ms,
    ), None
