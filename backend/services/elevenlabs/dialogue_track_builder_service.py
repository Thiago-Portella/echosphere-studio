# Role: service
"""Serviço de criação e atualização de VoiceTrack espacial/FX durante geração de diálogo."""
from __future__ import annotations

import uuid
from pathlib import Path
from typing import List, Optional, Tuple

from backend.models.project import (
    DialogueLine,
    PluginInstance,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)


def resolve_track_spatial_and_fx(
    line: DialogueLine,
    cast: VoiceCastMember,
) -> Tuple[str, float, float, List[PluginInstance]]:
    """Extrai preset espacial, pan, ganho e cadeia FX respeitando overrides explícitos da fala."""
    if line.spatial_explicitly_set:
        preset_val = line.spatial_preset.value if hasattr(line.spatial_preset, "value") else str(line.spatial_preset)
        pan_val = line.pan
        gain_db_val = line.gain_db
    else:
        preset_val = cast.spatial_preset.value if hasattr(cast.spatial_preset, "value") else str(getattr(cast, "spatial_preset", line.spatial_preset))
        pan_val = cast.pan if hasattr(cast, "pan") else line.pan
        gain_db_val = cast.gain_db if hasattr(cast, "gain_db") else getattr(line, "gain_db", 0.0)

    if line.fx_explicitly_set:
        fx_copy = [PluginInstance.model_validate(p.model_dump()) for p in line.fx_chain] if line.fx_chain else []
    else:
        fx_copy = [PluginInstance.model_validate(p.model_dump()) for p in cast.fx_chain] if hasattr(cast, "fx_chain") and cast.fx_chain else []
    return preset_val, pan_val, gain_db_val, fx_copy


def upsert_dialogue_voice_track(
    line: DialogueLine,
    target_track: Optional[VoiceTrack],
    cast: VoiceCastMember,
    target_spk: str,
    wav_cache_path: Path,
    cache_hash: str,
    audio_duration_ms: int,
    track_words: List[WordToken],
    force_new_take: bool,
    preset_val: str,
    pan_val: float,
    gain_db_val: float,
    fx_copy: List[PluginInstance],
) -> VoiceTrack:
    """Atualiza a faixa do personagem alvo ou cria uma nova `VoiceTrack` na fala."""
    label = f"Take ({cast.voice_name})" if force_new_take else f"Voz ({cast.voice_name})"
    if target_track is not None:
        if not target_track.spatial_explicitly_set:
            target_track.spatial_preset = preset_val
            target_track.pan = pan_val
            target_track.gain_db = gain_db_val
            if line.spatial_explicitly_set:
                target_track.spatial_explicitly_set = True
        if not target_track.fx_explicitly_set:
            target_track.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in fx_copy]
            if line.fx_explicitly_set:
                target_track.fx_explicitly_set = True
        target_track.audio_file_path = str(wav_cache_path)
        target_track.audio_path = str(wav_cache_path)
        target_track.cache_hash = cache_hash
        target_track.voice_id = cast.voice_id
        target_track.voice_name = cast.voice_name
        target_track.speaker = target_spk
        target_track.duration_ms = audio_duration_ms
        target_track.words = track_words
        target_track.unaligned_audio_path = None
        target_track.unaligned_words = []
        target_track.unaligned_duration_ms = 0
        target_track.label = label
        target_track.enabled = True
        return target_track

    new_track = VoiceTrack(
        id=f"track-{uuid.uuid4().hex[:6]}",
        voice_id=cast.voice_id,
        voice_name=cast.voice_name,
        speaker=target_spk,
        audio_file_path=str(wav_cache_path),
        audio_path=str(wav_cache_path),
        cache_hash=cache_hash,
        source_type="elevenlabs",
        label=label,
        enabled=True,
        volume=max(0.0, 10.0 ** (gain_db_val / 20.0)),
        pan=pan_val,
        spatial_preset=preset_val,
        time_offset_ms=0,
        duration_ms=audio_duration_ms,
        words=track_words,
        fx_chain=[PluginInstance.model_validate(p.model_dump()) for p in fx_copy],
        spatial_explicitly_set=line.spatial_explicitly_set,
        fx_explicitly_set=line.fx_explicitly_set,
    )
    line.voice_tracks.append(new_track)
    return new_track
