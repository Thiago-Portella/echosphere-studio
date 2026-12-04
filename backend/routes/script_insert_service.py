# Role: service
from __future__ import annotations

from typing import Any, Dict, List

from backend.routes import live_state as state
from backend.routes.schemas_script_tracks import ScriptInsertLinesRequest, ScriptPasteRequest
from backend.routes.script_lines_service import (
    apply_cast_acoustic_inheritance,
    compute_new_speakers,
)
from backend.services.script_timeline_policy import shift_line_timing as _shift_line_timing
from backend.services.speaker_detection import collect_known_speakers


def paste_script_impl(req: ScriptPasteRequest) -> Dict[str, Any]:
    all_scenes = [sc for act in state.project.acts for sc in act.scenes]
    target_idx = next((i for i, sc in enumerate(all_scenes) if sc.id == req.scene_id), 0)
    target_scene = all_scenes[target_idx]
    if target_scene.lines:
        last_end = max(ln.end_ms for ln in target_scene.lines)
    else:
        last_end = max((ln.end_ms for sc in all_scenes[:target_idx] for ln in sc.lines), default=0)
    start_offset = (last_end + 300) if last_end > 0 else 0
    known_before = collect_known_speakers(state.project)
    detected: List[str] = []
    new_lines = state.whisper.parse_raw_script_into_lines(
        req.script_text,
        start_offset_ms=start_offset,
        known_speakers=known_before,
        detected_speakers_out=detected,
    )
    state.push_undo("Inserção de novas falas no roteiro")
    apply_cast_acoustic_inheritance(new_lines)
    new_speakers = compute_new_speakers(detected, known_before)
    if new_lines:
        following_lines = [ln for sc in all_scenes[target_idx + 1 :] for ln in sc.lines]
        if following_lines:
            base_shift = (
                (new_lines[-1].end_ms - last_end)
                if last_end > 0
                else (max(0, new_lines[-1].end_ms - new_lines[0].start_ms) + 300)
            )
            min_needed_shift = (new_lines[-1].end_ms + 300) - following_lines[0].start_ms
            ripple_ms = max(0, base_shift, min_needed_shift)
            if ripple_ms > 0:
                for sub_ln in following_lines:
                    _shift_line_timing(sub_ln, ripple_ms)
    target_scene.lines.extend(new_lines)
    state.audio_engine.invalidate_mix_cache()
    notes_count = sum(len(ln.editor_notes) for ln in new_lines)
    spoken = f"{len(new_lines)} novas falas adicionadas ao Roteiro Vivo com palavras alinhadas."
    if notes_count:
        spoken += f" {notes_count} comentários do editor (//) preservados e ignorados na síntese."
    if new_speakers:
        spoken += f" Novo personagem: {', '.join(new_speakers)}."
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "scene_id": req.scene_id,
                "added_lines": len(new_lines),
                "editor_notes": notes_count,
                "new_speakers": new_speakers,
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "added_lines": len(new_lines),
        "new_speakers": new_speakers,
        "project": state.project.model_dump(),
        "spoken": spoken,
    }


def insert_script_lines_impl(req: ScriptInsertLinesRequest) -> Dict[str, Any]:
    position = "before" if str(req.position or "after").strip().lower() == "before" else "after"
    anchor_scene, anchor = state.elevenlabs._find_line_and_scene(state.project, req.anchor_line_id)
    if anchor is None or anchor_scene is None:
        state.telemetry.record_event(
            {
                "category": "ANOMALY",
                "source": "BACKEND",
                "active_panel": req.active_panel,
                "cursor_ms": state.project.cursor_ms,
                "summary": f"Inserção de falas com âncora inexistente: {req.anchor_line_id}",
                "details": {"anchor_line_id": req.anchor_line_id, "position": position},
            }
        )
        return {"ok": False, "spoken": "Fala de referência não encontrada.", "project": state.project.model_dump()}

    flat = [(sc, ln) for act in state.project.acts for sc in act.scenes for ln in sc.lines]
    anchor_flat_idx = next(k for k, (_, ln) in enumerate(flat) if ln.id == anchor.id)
    known_before = collect_known_speakers(state.project)
    default_spk = (req.default_speaker or "").strip() or (
        anchor.speakers[0] if anchor.speakers else anchor.speaker
    )
    if position == "after":
        start_ms = anchor.end_ms + 300
    else:
        prev_ln = flat[anchor_flat_idx - 1][1] if anchor_flat_idx > 0 else None
        has_neg_overlap = prev_ln is not None and (
            anchor.start_ms < prev_ln.end_ms
            or (anchor.custom_gap_ms is not None and anchor.custom_gap_ms < 0)
        )
        start_ms = max(anchor.start_ms, prev_ln.end_ms + 300) if has_neg_overlap else anchor.start_ms
    detected: List[str] = []
    new_lines = state.whisper.parse_raw_script_into_lines(
        req.script_text or "",
        start_offset_ms=start_ms,
        known_speakers=known_before,
        default_speaker=default_spk,
        detected_speakers_out=detected,
    )
    if not new_lines:
        return {"ok": False, "spoken": "Nenhuma fala para inserir.", "project": state.project.model_dump()}

    state.push_undo("Inserção de falas entre falas")
    apply_cast_acoustic_inheritance(new_lines)
    new_speakers = compute_new_speakers(detected, known_before)

    inserted_span = max(0, new_lines[-1].end_ms - new_lines[0].start_ms)
    shift_ms = inserted_span + 300
    first_shift_idx = anchor_flat_idx + 1 if position == "after" else anchor_flat_idx
    if first_shift_idx < len(flat):
        first_shifted = flat[first_shift_idx][1]
        min_shift_for_next = (new_lines[-1].end_ms + 300) - first_shifted.start_ms
        if min_shift_for_next > shift_ms:
            shift_ms = min_shift_for_next
        if first_shifted.custom_gap_ms is not None and first_shifted.custom_gap_ms < 0:
            first_shifted.custom_gap_ms = None
            first_shifted.timing_explicitly_set = False
    for _, ln in flat[first_shift_idx:]:
        _shift_line_timing(ln, shift_ms)

    anchor_idx_in_scene = next(k for k, ln in enumerate(anchor_scene.lines) if ln.id == anchor.id)
    insert_at = anchor_idx_in_scene + 1 if position == "after" else anchor_idx_in_scene
    anchor_scene.lines[insert_at:insert_at] = new_lines

    first = new_lines[0]
    state.project.selected_scene_id = anchor_scene.id
    state.project.selected_line_id = first.id
    state.project.selected_word_id = first.words[0].id if first.words else None
    state.project.cursor_ms = first.start_ms
    state.audio_engine.invalidate_mix_cache()

    inserted_ids = [ln.id for ln in new_lines]
    where = "depois" if position == "after" else "antes"
    spoken = f"{len(new_lines)} fala(s) inserida(s) {where} da fala de {anchor.speaker}."
    if new_speakers:
        spoken += f" Novo personagem: {', '.join(new_speakers)}."
    state.telemetry.record_event(
        {
            "category": "SCRIPT_LINES_INSERTED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "anchor_line_id": anchor.id,
                "position": position,
                "inserted_line_ids": inserted_ids,
                "new_speakers": new_speakers,
                "ripple_shift_ms": shift_ms,
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "inserted_line_ids": inserted_ids,
        "new_speakers": new_speakers,
        "project": state.project.model_dump(),
        "spoken": spoken,
    }
