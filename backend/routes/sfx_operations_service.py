# Role: service
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from backend.routes import live_state as state
from backend.routes.schemas_sfx import SfxRemoveRequest
from backend.services.script_timeline_policy import (
    compute_safe_ripple_reclaim_ms as _compute_safe_ripple_reclaim_ms,
)


def resolve_sfx_candidate(
    sfx_id: Optional[str] = None,
    file_path: Optional[str] = None,
    custom_name: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Resolve direct audio file path first, falling back to built-in/cached SFX stem ID."""
    clean_path = (file_path or "").strip()
    if clean_path:
        try:
            return state.sfx_librarian.inspect_audio_file(clean_path, custom_name=custom_name), None
        except (FileNotFoundError, ValueError, OSError) as exc:
            return None, str(exc)
    if sfx_id:
        candidate = state.sfx_librarian.get_by_id(sfx_id, analyze_if_needed=True)
        if not candidate:
            items = state.sfx_librarian.search("", limit=100)
            candidate = next((i for i in items if i["id"] == sfx_id), None)
        if candidate:
            if custom_name:
                candidate = {**candidate, "name": custom_name.strip()}
            return candidate, None
    return None, "Informe um arquivo de áudio válido ou um efeito local."


def remove_anchored_sfx_impl(req: SfxRemoveRequest) -> Dict[str, Any]:
    target_word_id = req.word_id or state.project.selected_word_id
    target_event_id = req.event_id
    target_scene_id = req.scene_id or state.project.selected_scene_id

    sc_found, ln_found, word_obj = (
        state.audio_engine.find_word_by_id(state.project, target_word_id)
        if target_word_id
        else (None, None, None)
    )
    word_text = word_obj.text if word_obj else ""

    target_scene = sc_found
    if target_scene is None and target_scene_id:
        for act in state.project.acts:
            for sc in act.scenes:
                if sc.id == target_scene_id:
                    target_scene = sc
                    break
            if target_scene:
                break
    if target_scene is None and state.project.acts and state.project.acts[0].scenes:
        target_scene = state.project.acts[0].scenes[0]

    if target_scene is None:
        return {
            "ok": False,
            "removed_count": 0,
            "spoken": "Nenhuma cena ativa encontrada.",
            "project": state.project.model_dump(),
        }

    matching_events = []
    if target_event_id:
        matching_events = [e for e in target_scene.scene_events if e.id == target_event_id]
        if not matching_events:
            for act in state.project.acts:
                for sc in act.scenes:
                    found_ev = [e for e in sc.scene_events if e.id == target_event_id]
                    if found_ev:
                        target_scene = sc
                        matching_events = found_ev
                        break
                if matching_events:
                    break
        if matching_events:
            if matching_events[0].anchor_word_id:
                _, _, w_ev = state.audio_engine.find_word_by_id(
                    state.project, matching_events[0].anchor_word_id
                )
                word_text = w_ev.text if w_ev else ""
            else:
                word_text = ""
    elif target_word_id:
        matching_events = [e for e in target_scene.scene_events if e.anchor_word_id == target_word_id]

    if not matching_events:
        spoken = (
            f"Nenhum efeito sonoro ancorado na palavra '{word_text}'."
            if word_text
            else "Nenhum efeito sonoro ancorado nesta palavra."
        )
        state.telemetry.record_event(
            {
                "category": "SFX_REMOVE_NONE",
                "source": "BACKEND",
                "active_panel": req.active_panel,
                "cursor_ms": state.project.cursor_ms,
                "summary": spoken,
                "details": {
                    "word_id": target_word_id,
                    "event_id": target_event_id,
                    "scene_id": target_scene.id,
                },
            }
        )
        return {
            "ok": False,
            "removed_count": 0,
            "spoken": spoken,
            "project": state.project.model_dump(),
        }

    removed_names = [e.name for e in matching_events]
    removed_ids = {e.id for e in matching_events}
    names_str = ", ".join(removed_names)
    state.push_undo(f"Remoção de efeito sonoro '{names_str}'")

    target_scene.scene_events = [e for e in target_scene.scene_events if e.id not in removed_ids]

    # Se algum evento removido havia aberto espaço com Ripple (pushed_ripple_ms > 0), recua as falas sem invadir prev_ln
    total_reclaimed_ms = 0
    for rm_ev in matching_events:
        pushed = int(getattr(rm_ev, "pushed_ripple_ms", 0) or 0)
        if pushed > 0:
            ev_ln = None
            if rm_ev.anchor_word_id:
                _, ev_ln, _ = state.audio_engine.find_word_by_id(state.project, rm_ev.anchor_word_id)
            elif target_scene.lines:
                ev_ln = target_scene.lines[0]
            if ev_ln is None:
                ev_ln = ln_found
            if ev_ln is not None:
                reclaim = _compute_safe_ripple_reclaim_ms(state.project, ev_ln.id, pushed)
                if reclaim > 0:
                    state.audio_engine._shift_line_and_following_by_ms(state.project, ev_ln.id, -reclaim)
                    state.audio_engine._adjust_explicit_custom_gap_on_ripple(state.project, ev_ln, -reclaim)
                    total_reclaimed_ms += reclaim
    if total_reclaimed_ms > 0 and word_obj is not None:
        state.project.cursor_ms = word_obj.start_ms

    state.audio_engine.invalidate_mix_cache()

    if len(matching_events) == 1:
        if word_text:
            spoken = f"Efeito sonoro '{removed_names[0]}' removido da palavra '{word_text}'."
        else:
            spoken = f"Efeito sonoro '{removed_names[0]}' removido da cena."
    else:
        if word_text:
            spoken = f"{len(matching_events)} efeitos sonoros ({names_str}) removidos da palavra '{word_text}'."
        else:
            spoken = f"{len(matching_events)} efeitos sonoros ({names_str}) removidos da cena."

    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "action": "SFX_REMOVED",
                "scene_id": target_scene.id,
                "word_id": target_word_id,
                "removed_event_ids": list(removed_ids),
                "removed_names": removed_names,
                "removed_count": len(matching_events),
            },
        }
    )
    state.auto_save()
    return {
        "ok": True,
        "removed_count": len(matching_events),
        "removed_event_ids": list(removed_ids),
        "removed_names": removed_names,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }
