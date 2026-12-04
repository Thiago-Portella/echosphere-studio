# Role: policy
from __future__ import annotations

from typing import Any, Callable, Dict

from backend.services.speaker_detection import split_speaker_names


def extract_editor_comments(data: Any) -> Any:
    """Move comentários `// ...` para `editor_notes` sem alterar texto falado."""
    if isinstance(data, dict) and isinstance(data.get("text"), str):
        from backend.services.editor_comments import has_editor_comment, split_editor_comment

        if has_editor_comment(data["text"]):
            speech, comment = split_editor_comment(data["text"])
            notes = list(data.get("editor_notes") or [])
            if comment and comment not in notes:
                notes.append(comment)
            data["editor_notes"] = notes
            data["text"] = speech
            words = data.get("words")
            if isinstance(words, list) and words:
                kept = []
                for w in words:
                    w_text = w.get("text", "") if isinstance(w, dict) else getattr(w, "text", "")
                    if str(w_text).startswith("//"):
                        break
                    kept.append(w)
                data["words"] = kept
    return data


def _sync_speakers_in_dict(data: Dict[str, Any]) -> None:
    """Sincroniza `speakers` e `speaker` com normalização e parsing seguro."""
    raw_speakers = data.get("speakers")
    raw_speaker = data.get("speaker")
    if raw_speakers and isinstance(raw_speakers, list):
        clean_speakers = [str(s).strip() for s in raw_speakers if str(s).strip()]
        data["speakers"] = clean_speakers
        if not raw_speaker:
            data["speaker"] = ", ".join(clean_speakers) if clean_speakers else "Locutor"
    elif raw_speaker and isinstance(raw_speaker, str):
        parsed = split_speaker_names(raw_speaker)
        data["speakers"] = (
            parsed if parsed else ([raw_speaker.strip()] if raw_speaker.strip() else ["Locutor"])
        )
    else:
        data["speakers"] = ["Locutor"]
        if not raw_speaker:
            data["speaker"] = "Locutor"


def _build_primary_track_dict(data: Dict[str, Any], track_id: str) -> Dict[str, Any]:
    """Constrói o dicionário de faixa primária a partir dos campos raiz da fala."""
    raw_audio = data.get("audio_path") or data.get("audio_file_path")
    src_type = (
        "mic"
        if data.get("is_recorded") or data.get("generation_source") == "MIC_RECORDING"
        else ("imported" if data.get("generation_source") == "AUDIO_IMPORT" else "elevenlabs")
    )
    spk_candidate = data.get("speakers", [data.get("speaker", "Locutor")])
    speaker = spk_candidate[0] if spk_candidate else data.get("speaker", "Locutor")
    label = f"Voz Principal ({speaker})" if speaker else "Voz Principal"
    preset = data.get("spatial_preset", "CENTER_CLOSE")
    if hasattr(preset, "value"):
        preset = preset.value

    gain_db = float(data.get("gain_db", 0.0))
    vol = max(0.0, 10.0 ** (gain_db / 20.0))

    return {
        "id": track_id,
        "name": label,
        "label": label,
        "speaker": speaker,
        "voice_id": data.get("voice_id"),
        "audio_file_path": raw_audio,
        "audio_path": raw_audio,
        "cache_hash": data.get("cache_hash"),
        "source_type": src_type,
        "enabled": True,
        "volume": vol,
        "gain_db": gain_db,
        "pan": float(data.get("pan", 0.0)),
        "spatial_preset": str(preset),
        "time_offset_ms": 0,
        "offset_ms": 0,
        "words": data.get("words", []),
        "created_at": "2026-11-01T00:00:00Z",
        "fx_chain": data.get("fx_chain", []),
        "spatial_explicitly_set": data.get("spatial_explicitly_set", False),
        "fx_explicitly_set": data.get("fx_explicitly_set", False),
    }


def migrate_legacy_voice_track_dict(data: Any) -> Any:
    """Cria automaticamente uma VoiceTrack padrão primária se voice_tracks estiver ausente ou vazio."""
    data = extract_editor_comments(data)
    if not isinstance(data, dict):
        return data

    from backend.services.legacy_migration import migrate_legacy_emotion_in_line_dict

    data = migrate_legacy_emotion_in_line_dict(data)
    if "active_take_id" in data and "active_track_id" not in data:
        data["active_track_id"] = data["active_take_id"]
    if "take_mode" in data:
        data["take_mode_explicit"] = (
            "SIMULTANEOUS" if str(data["take_mode"]).upper() in ("SIMULTANEOUS", "LAYERS") else "EXCLUSIVE"
        )
        data["is_multi_track"] = data["take_mode_explicit"] == "SIMULTANEOUS"

    _sync_speakers_in_dict(data)

    tracks = data.get("voice_tracks")
    if not tracks:
        line_id = data.get("id", "line")
        track_id = data.get("take_id") or f"track-{line_id}-1"
        data["voice_tracks"] = [_build_primary_track_dict(data, track_id)]
        if not data.get("active_track_id"):
            data["active_track_id"] = track_id
        if "is_multi_track" not in data:
            data["is_multi_track"] = False
    else:
        if "audio_path" not in data and "audio_file_path" not in data:
            first_track = tracks[0] if isinstance(tracks, list) and tracks else None
            if isinstance(first_track, dict):
                data["audio_path"] = first_track.get("audio_file_path") or first_track.get("audio_path")
        if "cache_hash" not in data:
            first_track = tracks[0] if isinstance(tracks, list) and tracks else None
            if isinstance(first_track, dict) and "cache_hash" in first_track:
                data["cache_hash"] = first_track.get("cache_hash")
        if isinstance(tracks, list) and data.get("speakers"):
            spk_list = data["speakers"]
            for idx, trk in enumerate(tracks):
                if isinstance(trk, dict) and not trk.get("speaker"):
                    trk["speaker"] = spk_list[idx % len(spk_list)]
    return data


def sync_active_track_state(line: Any, raw_setattr: Callable[[str, Any], None]) -> Any:
    """
    Sincroniza os campos legados raiz (audio_path, cache_hash, words)
    com a faixa ativa para preservar compatibilidade,
    sem sobrescrever o audio_file_path individual de faixas em falas multi-track.
    """
    if line.voice_tracks:
        if not line.active_track_id or not any(t.id == line.active_track_id for t in line.voice_tracks):
            enabled_t = next((t for t in line.voice_tracks if t.enabled), None)
            line.active_track_id = enabled_t.id if enabled_t else line.voice_tracks[0].id

        if len([t for t in line.voice_tracks if t.enabled]) > 1 and line.take_mode_explicit not in (
            "EXCLUSIVE",
            "TAKE_EXCLUSIVE",
        ):
            raw_setattr("is_multi_track", True)

        active = next((t for t in line.voice_tracks if t.id == line.active_track_id), line.voice_tracks[0])

        if active.audio_file_path:
            raw_setattr("audio_path", active.audio_file_path)
        elif active.audio_path:
            active.audio_file_path = active.audio_path
            raw_setattr("audio_path", active.audio_path)
        elif line.audio_path and len(line.voice_tracks) == 1:
            active.audio_file_path = line.audio_path
            active.audio_path = line.audio_path

        if active.source_type in ("mic", "file", "imported"):
            raw_setattr("cache_hash", None)
        elif active.cache_hash:
            raw_setattr("cache_hash", active.cache_hash)
        elif line.cache_hash is None and len(line.voice_tracks) == 1:
            active.cache_hash = None
        elif line.cache_hash and len(line.voice_tracks) == 1:
            active.cache_hash = line.cache_hash

        if not line.words and active.words:
            raw_setattr("words", [w.model_copy() for w in active.words])
        elif line.words and not active.words:
            active.words = [w.model_copy() for w in line.words]

        if active.source_type in ("mic", "MICROPHONE") or getattr(active, "is_recorded", False):
            line.is_recorded = True
            line.take_id = active.id
    return line
