# Role: service
"""Serviço de validação, carga do áudio fonte e preparação de contexto para regeneração de trecho."""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from backend.models.project import DialogueLine, ProjectModel, Scene, VoiceCastMember, VoiceTrack, WordToken
from backend.services.elevenlabs.dialogue_gen_prep_service import resolve_or_create_cast_member
from backend.services.speaker_detection import normalize_speaker_key, split_speaker_names


@dataclass
class SegmentRegenPrep:
    """Dados preparados para a síntese e emenda de um trecho de palavras."""

    scene: Scene
    line: DialogueLine
    words: List[WordToken]
    i: int
    j: int
    target_spk: str
    track: Optional[VoiceTrack]
    raw_src: np.ndarray
    cast: VoiceCastMember
    model_id: str
    credit_mult: float
    stability: float
    style: float
    similarity: float
    segment_text: str
    synth_segment_text: str
    previous_text: Optional[str]
    next_text: Optional[str]
    take_seed: int
    spd_ov: Any
    cache_hash: str
    cache_key: str
    wav_cache_path: Path
    meta_cache_path: Path


def _resolve_segment_target_track(
    line: DialogueLine,
    speaker: Optional[str],
    active_trk: Optional[VoiceTrack],
    target_spk: str,
) -> Optional[VoiceTrack]:
    if not line.voice_tracks:
        return None
    target_key = normalize_speaker_key(target_spk)
    track = next(
        (t for t in line.voice_tracks if normalize_speaker_key(t.speaker or "") == target_key),
        None,
    )
    if track is None and not (speaker and str(speaker).strip()):
        track = active_trk
    elif track is None and len(line.voice_tracks) == 1 and not line.voice_tracks[0].speaker:
        track = line.voice_tracks[0]
    return track


def prepare_segment_regeneration(
    svc: Any,
    project: ProjectModel,
    line_id: str,
    start_word_id: str,
    end_word_id: str,
    force_new_take: bool,
    speaker: Optional[str],
    active_panel: str,
) -> Tuple[Optional[SegmentRegenPrep], Optional[Dict[str, Any]]]:
    """Valida índices do trecho, localiza faixa e áudio fonte, ou aciona fallback de fala inteira."""
    scene, line = svc._find_line_and_scene(project, line_id)
    if not scene or not line:
        return None, {"ok": False, "spoken": "Fala não encontrada no roteiro."}

    words = list(line.words)
    idx_map = {w.id: k for k, w in enumerate(words)}
    if start_word_id not in idx_map or end_word_id not in idx_map:
        return None, {"ok": False, "spoken": "Palavras do trecho não encontradas na fala."}
    i, j = idx_map[start_word_id], idx_map[end_word_id]
    if i > j:
        i, j = j, i

    active_trk = line.get_active_track() if line.voice_tracks else None
    raw_target = (
        (str(speaker).strip() if speaker and str(speaker).strip() else None)
        or line.last_generated_speaker
        or (active_trk.speaker if active_trk is not None and active_trk.speaker else None)
        or (line.speakers[0] if line.speakers else line.speaker)
    )
    target_spk = str(raw_target).strip().upper() if raw_target else "LOCUTOR"
    parts = split_speaker_names(target_spk)
    if parts:
        target_spk = parts[0].upper()

    track = _resolve_segment_target_track(line, speaker, active_trk, target_spk)
    src_path = None
    if track is not None and (track.audio_file_path or getattr(track, "audio_path", None)):
        src_path = track.audio_file_path or getattr(track, "audio_path", None)
    elif not line.voice_tracks and line.audio_path:
        src_path = line.audio_path

    raw_src: Optional[np.ndarray] = None
    if src_path and Path(src_path).exists():
        raw_src = svc.audio_engine._load_wav_cached(str(src_path))
    if raw_src is None or raw_src.shape[0] == 0:
        res = svc.generate_dialogue_line(
            project,
            line_id=line.id,
            force_new_take=force_new_take,
            auto_play=False,
            active_panel=active_panel,
            speaker=target_spk,
        )
        res["fallback_full_line"] = True
        res.setdefault("segment_text", svc._strip_audio_tags(line.text))
        res.setdefault("word_count", len(line.words))
        res.setdefault("delta_ms", res.get("ripple_delta_ms", 0))
        return None, res

    raw_src = np.nan_to_num(np.asarray(raw_src, dtype=np.float32), nan=0.0, posinf=0.0, neginf=0.0)
    if raw_src.ndim == 1:
        raw_src = np.column_stack([raw_src, raw_src])

    cast = resolve_or_create_cast_member(svc, project, target_spk)
    mode_info = svc.MODEL_MAP.get(project.settings.elevenlabs_quality_mode, svc.MODEL_MAP["DRAFT_FLASH"])
    model_id = str(mode_info["model_id"])
    credit_mult = float(mode_info["credit_multiplier"])
    stability = line.stability_override if line.stability_override is not None else cast.stability
    style = line.style_override if line.style_override is not None else cast.style
    similarity = cast.similarity_boost

    from backend.engine.dialogue_leveler_policy import apply_pronunciation_lexicon

    lexicon = dict(getattr(project.settings, "pronunciation_lexicon", None) or {})
    sel_words = words[i : j + 1]
    seg_plain = " ".join(w.text for w in sel_words).strip()
    tag_match = svc._LEADING_TAGS_RE.match(line.text or "")
    tags_prefix = " ".join(tag_match.group(1).split()) if tag_match else ""
    segment_text = f"{tags_prefix} {seg_plain}".strip() if (tags_prefix and not seg_plain.startswith("[")) else seg_plain
    synth_segment_text = apply_pronunciation_lexicon(segment_text, lexicon)

    line_idx = next((k for k, ln in enumerate(scene.lines) if ln.id == line.id), 0)
    prev_line_text = scene.lines[line_idx - 1].text if line_idx > 0 else ""
    next_line_text = scene.lines[line_idx + 1].text if line_idx < len(scene.lines) - 1 else ""
    before_txt = " ".join(w.text for w in words[:i])
    after_txt = " ".join(w.text for w in words[j + 1 :])
    raw_prev = " ".join(p for p in (prev_line_text, before_txt) if p).strip()
    raw_next = " ".join(p for p in (after_txt, next_line_text) if p).strip()
    previous_text = apply_pronunciation_lexicon(raw_prev, lexicon) if raw_prev else None
    next_text = apply_pronunciation_lexicon(raw_next, lexicon) if raw_next else None

    take_seed = int(time.time() * 1000) % 999999 if force_new_take else 0
    spd_ov = getattr(line, "speed_override", None)
    seg_hash_text = f"SEGMENT|{synth_segment_text}|{previous_text}|{next_text}"
    if spd_ov is not None:
        seg_hash_text = f"{seg_hash_text}|spd={spd_ov}"
    cache_hash = svc.compute_line_cache_hash(
        voice_id=cast.voice_id,
        model_id=model_id,
        text=seg_hash_text,
        stability=stability,
        similarity_boost=similarity,
        style=style,
        take_seed=take_seed,
    )
    cache_prefix = "" if svc._api_key else "offline_"
    cache_key = f"{cache_prefix}{cache_hash}"
    wav_cache_path = svc.cache_dir / f"{cache_key}.wav"
    meta_cache_path = svc.cache_dir / f"{cache_key}.json"

    return SegmentRegenPrep(
        scene=scene, line=line, words=words, i=i, j=j, target_spk=target_spk,
        track=track, raw_src=raw_src, cast=cast, model_id=model_id,
        credit_mult=credit_mult, stability=stability, style=style,
        similarity=similarity, segment_text=segment_text,
        synth_segment_text=synth_segment_text, previous_text=previous_text,
        next_text=next_text, take_seed=take_seed, spd_ov=spd_ov,
        cache_hash=cache_hash, cache_key=cache_key,
        wav_cache_path=wav_cache_path, meta_cache_path=meta_cache_path,
    ), None
