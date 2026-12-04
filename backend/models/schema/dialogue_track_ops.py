# Role: policy
from __future__ import annotations

from typing import Any, Optional, Tuple

from backend.models.schema.timeline_events import VoiceTrack
from backend.services.speaker_detection import split_speaker_names

_TAKE_KEYWORDS = (
    "take",
    "camada",
    "overdub",
    "harmonia",
    "coro",
    "tomada",
    "mic",
    "gravação",
    "gravacao",
)


def _sync_line_from_active_track(line: Any, track: VoiceTrack) -> None:
    """Propaga caminho, hash e palavras da faixa ativa para os atributos raiz da fala."""
    if track.audio_file_path:
        line.audio_path = track.audio_file_path
    line.cache_hash = None if track.source_type in ("mic", "file", "imported") else track.cache_hash
    if track.words:
        line.words = list(track.words)
    if track.source_type in ("mic", "MICROPHONE"):
        line.is_recorded = True
        line.take_id = track.id
    else:
        line.is_recorded = False


def _apply_track_activation(
    line: Any, target: VoiceTrack, as_active: bool, as_layer: bool
) -> None:
    """Atualiza flags `enabled`, `active_track_id` e `is_multi_track` após inserção/edição."""
    if as_layer:
        target.enabled = True
        line.is_multi_track = len(line.get_enabled_tracks()) > 1
        if as_active:
            line.active_track_id = target.id
    elif as_active:
        line.active_track_id = target.id
        target.enabled = True
        for t in line.voice_tracks:
            if t.id != target.id:
                t.enabled = False
        line.is_multi_track = False
    else:
        target.enabled = False

    if as_active:
        _sync_line_from_active_track(line, target)


def _update_existing_voice_track(existing_track: VoiceTrack, track: VoiceTrack) -> None:
    """Atualiza metadados e atributos acústicos de uma faixa já existente."""
    if track.voice_id:
        existing_track.voice_id = track.voice_id
    if track.voice_name:
        existing_track.voice_name = track.voice_name
    if track.audio_file_path:
        existing_track.audio_file_path = track.audio_file_path
    existing_track.cache_hash = (
        None if track.source_type in ("mic", "file", "imported") else track.cache_hash
    )
    if track.source_type:
        existing_track.source_type = track.source_type
    if track.label:
        existing_track.label = track.label
    if track.duration_ms:
        existing_track.duration_ms = track.duration_ms
    existing_track.time_offset_ms = track.time_offset_ms
    existing_track.volume = track.volume
    existing_track.pan = track.pan
    existing_track.spatial_preset = track.spatial_preset
    if track.words:
        existing_track.words = list(track.words)
    if track.fx_chain:
        existing_track.fx_chain = list(track.fx_chain)
    if getattr(track, "spatial_explicitly_set", False):
        existing_track.spatial_explicitly_set = True
    if getattr(track, "fx_explicitly_set", False):
        existing_track.fx_explicitly_set = True


def _resolve_track_speaker_and_take_kind(
    line: Any, track: VoiceTrack, as_layer: bool
) -> Tuple[str, bool]:
    """Determina o locutor efetivo da faixa e se ela representa uma tomada/camada distinta."""
    target_spk = track.speaker.strip() if track.speaker and track.speaker.strip() else None
    clean_label = (track.label or "").strip()
    is_default_label = (
        not clean_label
        or clean_label == "Voz Principal"
        or clean_label.startswith("Voz Principal (")
    )
    has_custom_label = not is_default_label
    is_take_label = bool(clean_label and any(w in clean_label.lower() for w in _TAKE_KEYWORDS))
    is_distinct_take = (
        is_take_label
        or (has_custom_label and not target_spk)
        or (track.source_type in ("mic", "file", "imported"))
    )
    if not target_spk:
        if as_layer and len(line.voice_tracks) >= len(line.speakers):
            target_spk = clean_label if has_custom_label else f"Voz {len(line.voice_tracks) + 1}"
            track.speaker = target_spk
        else:
            target_spk = line.speakers[0] if line.speakers else "Locutor"
            track.speaker = target_spk
    return target_spk, is_distinct_take


def add_voice_track_to_line(
    line: Any, track: VoiceTrack, as_active: bool = True, as_layer: bool = False
) -> VoiceTrack:
    """Adiciona ou atualiza faixa respeitando 1 faixa por locutor ou camadas de coro/overdub."""
    if not hasattr(line, "speakers") or not line.speakers:
        if hasattr(line, "speaker") and line.speaker:
            parsed = split_speaker_names(line.speaker)
            line.speakers = parsed if parsed else [line.speaker.strip()]
        else:
            line.speakers = ["Locutor"]

    target_spk, is_distinct_take = _resolve_track_speaker_and_take_kind(line, track, as_layer)

    existing_track = None
    if target_spk and not is_distinct_take:
        for t in line.voice_tracks:
            if t.speaker and t.speaker.strip().upper() == target_spk.upper():
                existing_track = t
                break
    elif any(t.id == track.id for t in line.voice_tracks):
        existing_track = next(t for t in line.voice_tracks if t.id == track.id)

    is_overdub_layer = "overdub" in (track.label or "").lower()
    if (
        existing_track is not None
        and (as_layer or is_overdub_layer)
        and track.source_type in ("mic", "file", "imported")
    ):
        layer_spk = (
            track.label.strip()
            if track.label and track.label.strip()
            else f"{target_spk} (Overdub {len(line.voice_tracks) + 1})"
        )
        track.speaker = layer_spk
        target_spk = layer_spk
        existing_track = None
        if is_overdub_layer:
            as_layer = True

    if existing_track is not None:
        _update_existing_voice_track(existing_track, track)
        _apply_track_activation(line, existing_track, as_active, as_layer)
        return existing_track

    norm_speakers = [s.strip().upper() for s in line.speakers]
    if target_spk.upper() not in norm_speakers:
        if as_layer or (not is_distinct_take and len(line.voice_tracks) >= len(line.speakers)):
            line.speakers.append(target_spk)
            line.speaker = ", ".join(line.speakers)

    # Garante limite estrito len(voice_tracks) <= len(speakers) quando não for tomada/camada distinta
    if not is_distinct_take and len(line.voice_tracks) >= len(line.speakers):
        target_idx = next(
            (i for i, t in enumerate(line.voice_tracks) if t.id == line.active_track_id), -1
        )
        if target_idx == -1 and line.voice_tracks:
            target_idx = len(line.voice_tracks) - 1
        if target_idx != -1:
            line.voice_tracks[target_idx] = track
        else:
            line.voice_tracks.append(track)
    else:
        line.voice_tracks.append(track)

    _apply_track_activation(line, track, as_active, as_layer)
    return track


def remove_voice_track_from_line(line: Any, track_id: str) -> bool:
    """Remove a faixa especificada se houver mais de uma."""
    if len(line.voice_tracks) <= 1:
        return False
    idx = next((i for i, t in enumerate(line.voice_tracks) if t.id == track_id), -1)
    if idx == -1:
        return False
    line.voice_tracks.pop(idx)
    if line.active_track_id == track_id:
        enabled = line.get_enabled_tracks()
        line.active_track_id = enabled[0].id if enabled else line.voice_tracks[0].id
    line.is_multi_track = len(line.get_enabled_tracks()) > 1
    active = line.get_active_track()
    if active:
        _sync_line_from_active_track(line, active)
    return True


def set_active_track_on_line(line: Any, track_id: str) -> bool:
    """Define a faixa ativa."""
    target = next((t for t in line.voice_tracks if t.id == track_id), None)
    if target is None:
        return False
    line.active_track_id = track_id
    if target.speaker and target.speaker.strip():
        line.last_generated_speaker = target.speaker.strip().upper()
    if not line.is_multi_track:
        target.enabled = True
        for t in line.voice_tracks:
            if t.id != track_id:
                t.enabled = False
    else:
        target.enabled = True
    _sync_line_from_active_track(line, target)
    return True


def toggle_track_enabled_on_line(
    line: Any, track_id: str, enabled: Optional[bool] = None
) -> bool:
    """Alterna ou define o estado enabled de uma faixa."""
    target = next((t for t in line.voice_tracks if t.id == track_id), None)
    if target is None:
        return False
    target.enabled = (not target.enabled) if enabled is None else bool(enabled)
    enabled_tracks = line.get_enabled_tracks()
    line.is_multi_track = len(enabled_tracks) > 1
    if target.enabled and not line.active_track_id:
        line.active_track_id = target.id
    elif not target.enabled and line.active_track_id == track_id and enabled_tracks:
        line.active_track_id = enabled_tracks[0].id
    active = line.get_active_track()
    if active:
        _sync_line_from_active_track(line, active)
    return True
