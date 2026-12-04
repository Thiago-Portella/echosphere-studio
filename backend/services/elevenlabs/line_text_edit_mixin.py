# Role: service
"""Mixin de edição de texto/personagem da fala e cálculo do hash SHA-256 de cache."""
from __future__ import annotations

import hashlib
from typing import Any, Dict, List, Optional

from backend.models.project import ProjectModel
from backend.services.editor_comments import (
    has_editor_comment,
    split_editor_comment,
    strip_editor_comments,
)
from backend.services.elevenlabs_chorus_policy import (
    sync_voice_tracks_words_on_text_update,
    update_tracks_on_speaker_change,
)
from backend.services.elevenlabs_context_policy import (
    capitalize_first_spoken_letter,
    has_leading_audio_tag,
)
from backend.services.speaker_detection import (
    collect_known_speakers,
    detect_speaker_prefix,
    normalize_speaker_key,
    split_speaker_names,
)


def _apply_editor_notes_and_speaker(
    line: Any,
    cleaned_text: Optional[str],
    parsed_speaker: Optional[str],
    known_before: List[str],
    clear_missing_editor_notes: bool = True,
) -> tuple[Optional[str], Optional[str], bool, bool]:
    notes_changed = False
    notes_only_edit = False
    if cleaned_text is not None and has_editor_comment(cleaned_text):
        speech_part, comment = split_editor_comment(cleaned_text)
        new_notes = [comment] if comment else []
        if new_notes != list(line.editor_notes):
            line.editor_notes = new_notes
            notes_changed = True
        cleaned_text = speech_part
        if not cleaned_text and not parsed_speaker:
            cleaned_text = line.text
            notes_only_edit = True
    elif clear_missing_editor_notes and cleaned_text and line.editor_notes:
        line.editor_notes = []
        notes_changed = True

    if cleaned_text and not parsed_speaker and not notes_only_edit and ":" in cleaned_text:
        detected_spk, rest_text = detect_speaker_prefix(cleaned_text, known_before)
        if detected_spk:
            parsed_speaker = detected_spk
            cleaned_text = rest_text
    return cleaned_text, parsed_speaker, notes_changed, notes_only_edit


def _build_update_spoken_feedback(
    line: Any,
    old_speaker: str,
    char_count: int,
    est_credits: float,
    notes_changed: bool,
    notes_only_edit: bool,
    speaker_changed: bool,
    text_changed: bool,
    known_before_norm: set[str],
) -> tuple[str, List[str]]:
    if notes_only_edit or (notes_changed and not text_changed and not speaker_changed):
        spoken = (
            f"Comentário do editor atualizado: {' | '.join(line.editor_notes)}. Não será falado."
            if line.editor_notes
            else "Comentário do editor removido da fala."
        )
    elif speaker_changed and not text_changed:
        spoken = f"Personagem da fala alterado de {old_speaker} para {line.speaker}. Pressione V para escolher a voz ou G para sintetizar."
    elif speaker_changed and text_changed:
        spoken = (
            f"Personagem alterado para {line.speaker} e texto atualizado ({char_count} caracteres, custo estimado: {est_credits} créditos). "
            f"Pressione G para sintetizar a voz."
        )
    else:
        spoken = (
            f"Texto de {line.speaker} atualizado ({char_count} caracteres, custo estimado: {est_credits} créditos). "
            f"Pressione G para sintetizar a voz."
        )
    if notes_changed and not notes_only_edit and (text_changed or speaker_changed):
        if line.editor_notes:
            spoken += " Comentário do editor salvo e ignorado na síntese."
        else:
            spoken += " Comentário do editor removido."

    new_speakers: List[str] = []
    if speaker_changed:
        for spk in line.speakers:
            spk_up = spk.strip().upper()
            if spk_up and normalize_speaker_key(spk_up) not in known_before_norm and spk_up not in new_speakers:
                new_speakers.append(spk_up)
    if new_speakers:
        spoken += f" Novo personagem: {', '.join(new_speakers)}."
    return spoken, new_speakers


class LineTextEditMixin:
    """Fornece edição segura de fala/notas do editor e cálculo determinístico do cache SHA-256."""

    def update_line_text(
        self,
        project: ProjectModel,
        line_id: str,
        new_text: Optional[str] = None,
        speaker: Optional[str] = None,
        active_panel: str = "SCRIPT",
        clear_missing_editor_notes: bool = True,
    ) -> Dict[str, Any]:
        scene, line = self._find_line_and_scene(project, line_id)
        if not line or not scene:
            return {"ok": False, "spoken": "Fala não encontrada."}

        old_speaker = line.speaker
        old_text = line.text
        known_before = collect_known_speakers(project)
        known_before_norm = {normalize_speaker_key(k) for k in known_before}

        parsed_speaker = speaker.strip().upper() if speaker and speaker.strip() else None
        cleaned_text = new_text.strip() if new_text is not None else None
        cleaned_text, parsed_speaker, notes_changed, notes_only_edit = _apply_editor_notes_and_speaker(
            line,
            cleaned_text,
            parsed_speaker,
            known_before,
            clear_missing_editor_notes=clear_missing_editor_notes,
        )

        if cleaned_text is not None and not cleaned_text and not parsed_speaker:
            return {"ok": False, "spoken": "O texto da fala não pode ficar vazio."}

        speaker_changed = False
        if parsed_speaker and parsed_speaker != line.speaker:
            parsed_spks = [s.strip() for s in split_speaker_names(parsed_speaker) if s.strip()]
            line.speaker = parsed_speaker
            line.speakers = parsed_spks if parsed_spks else [parsed_speaker]
            update_tracks_on_speaker_change(line, line.speakers)
            speaker_changed = True

        text_changed = False
        if cleaned_text and cleaned_text != line.text:
            old_trk_words = {
                trk.id: [w.model_copy(deep=True) for w in (trk.words or [])]
                for trk in (line.voice_tracks or [])
            }
            line.text = cleaned_text
            self._rebuild_words_preserving_anchors(scene, line, cleaned_text, line.start_ms, line.end_ms, project=project)
            sync_voice_tracks_words_on_text_update(line, old_trk_words)
            text_changed = True

        self.audio_engine.invalidate_mix_cache()
        char_count = len(line.text)
        mult = self.MODEL_MAP.get(project.settings.elevenlabs_quality_mode, self.MODEL_MAP["DRAFT_FLASH"])["credit_multiplier"]
        est_credits = round(char_count * mult, 1)
        spoken, new_speakers = _build_update_spoken_feedback(
            line, old_speaker, char_count, est_credits, notes_changed, notes_only_edit,
            speaker_changed, text_changed, known_before_norm,
        )

        self.telemetry.record_event(
            {
                "category": "STATE_MUTATION",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms,
                "summary": spoken,
                "details": {
                    "line_id": line.id,
                    "old_speaker": old_speaker,
                    "speaker": line.speaker,
                    "old_text": old_text,
                    "new_text": line.text,
                    "char_count": char_count,
                    "estimated_credits": est_credits,
                    "editor_notes": list(line.editor_notes),
                    "editor_notes_changed": notes_changed,
                    "new_speakers": new_speakers,
                },
            }
        )
        return {
            "ok": True,
            "line_id": line.id,
            "speaker": line.speaker,
            "char_count": char_count,
            "estimated_credits": est_credits,
            "editor_notes": list(line.editor_notes),
            "new_speakers": new_speakers,
            "spoken": spoken,
        }

    def compute_line_cache_hash(
        self,
        voice_id: str,
        model_id: str,
        text: str,
        emotion_cue: Optional[str] = None,
        stability: float = 0.5,
        similarity_boost: float = 0.75,
        style: float = 0.3,
        take_seed: int = 0,
    ) -> str:
        # Mantém o literal "NEUTRO" no slot legado para preservar cache hits de falas antigas sem custo adicional.
        clean_t = strip_editor_comments(text)
        hash_text = clean_t if has_leading_audio_tag(clean_t) else capitalize_first_spoken_letter(clean_t)[0]
        payload = (
            f"{voice_id}|{model_id}|{hash_text}|NEUTRO|"
            f"{stability:.2f}|{similarity_boost:.2f}|{style:.2f}|seed={take_seed}"
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]
