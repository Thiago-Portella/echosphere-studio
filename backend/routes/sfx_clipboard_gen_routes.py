# Role: controller
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter

from backend.models.project import AnchoredEvent, StemLayer
from backend.routes import live_state as state
from backend.routes.project_undo_service import abort_coalesced_undo, begin_coalesced_undo
from backend.routes.schemas_sfx import (
    AutomationKeyframeRequest,
    SfxCopyRequest,
    SfxEventUpdateRequest,
    SfxGenerateRequest,
    SfxPasteRequest,
)
from backend.services.sfx_clipboard_service import (
    paste_from_clipboard_payload,
    serialize_sfx_clipboard,
)
from backend.services.undo_coalesce_policy import build_undo_coalesce_key

router = APIRouter()


@router.post("/api/sfx/update-event")
def update_anchored_sfx_event(req: SfxEventUpdateRequest) -> Dict[str, Any]:
    before_dump = next(
        (ev.model_dump() for act in state.project.acts for sc in act.scenes for ev in sc.scene_events if ev.id == req.event_id),
        None,
    )
    discrete = any(x is not None for x in (req.muted, req.layer, req.entry_mode, req.spatial_preset, req.loop_scene, req.end_anchor_word_id)) or bool(req.clear_end_anchor)
    fld_grp = ""
    if not discrete:
        if req.gain_db is not None or req.delta_gain_db is not None:
            fld_grp = "gain"
        elif req.pan is not None or req.delta_pan is not None or req.pan_end is not None or req.delta_pan_end is not None:
            fld_grp = "pan"
        elif req.offset_ms is not None or req.delta_offset_ms is not None:
            fld_grp = "offset"
        elif req.fade_in_ms is not None or req.fade_out_ms is not None:
            fld_grp = "fade"
    c_key = build_undo_coalesce_key("sfx", req.event_id, fld_grp) if fld_grp else None
    undo_tx = begin_coalesced_undo("Edição de efeito sonoro ancorado na cena", coalesce_key=c_key)
    try:
        res = state.audio_engine.update_anchored_event(
            state.project, event_id=req.event_id, gain_db=req.gain_db, delta_gain_db=req.delta_gain_db,
            pan=req.pan, delta_pan=req.delta_pan, pan_end=req.pan_end, delta_pan_end=req.delta_pan_end,
            offset_ms=req.offset_ms, delta_offset_ms=req.delta_offset_ms, entry_mode=req.entry_mode,
            layer=req.layer, spatial_preset=req.spatial_preset, loop_scene=req.loop_scene,
            fade_in_ms=req.fade_in_ms, fade_out_ms=req.fade_out_ms, muted=req.muted,
            end_anchor_word_id=req.end_anchor_word_id, clear_end_anchor=req.clear_end_anchor, auto_preview=req.auto_preview,
        )
    except Exception:
        abort_coalesced_undo(undo_tx)
        raise
    no_op_limit = bool(res.get("hit_limit") and before_dump is not None and res.get("event") == before_dump)
    if not res.get("ok") or no_op_limit:
        abort_coalesced_undo(undo_tx)
        return {**res, "project": state.project.model_dump()}

    state.telemetry.record_event({
        "category": "SFX_EVENT_UPDATED", "source": "BACKEND", "active_panel": req.active_panel,
        "cursor_ms": state.project.cursor_ms, "summary": res.get("spoken", "Efeito sonoro ancorado atualizado"),
        "details": {"event_id": req.event_id, "event": res.get("event"), "hit_limit": res.get("hit_limit")},
    })
    state.auto_save()
    return {**res, "project": state.project.model_dump()}


@router.post("/api/sfx/copy")
def copy_anchored_sfx_event(req: SfxCopyRequest = SfxCopyRequest()) -> Dict[str, Any]:
    target_ev: Optional[AnchoredEvent] = None
    if req.event_id:
        for act in state.project.acts:
            for sc in act.scenes:
                target_ev = next((e for e in sc.scene_events if e.id == req.event_id), None)
                if target_ev:
                    break
            if target_ev:
                break
    else:
        wid = req.word_id or state.project.selected_word_id
        for act in state.project.acts:
            for sc in act.scenes:
                if req.scene_id and sc.id != req.scene_id:
                    continue
                if wid:
                    target_ev = next((e for e in reversed(sc.scene_events) if e.anchor_word_id == wid), None)
                if target_ev:
                    break
            if target_ev:
                break

    if not target_ev:
        _, _, w_obj = state.audio_engine.find_word_by_id(state.project, req.word_id or state.project.selected_word_id)
        w_hint = f" na palavra '{w_obj.text}'" if w_obj else ""
        spoken = f"Nenhum efeito sonoro ancorado{w_hint} para copiar. Use Ctrl+Shift+C para copiar o texto da fala."
        state.telemetry.record_event({"category": "ANOMALY", "source": "BACKEND", "active_panel": req.active_panel, "cursor_ms": state.project.cursor_ms, "summary": spoken})
        return {"ok": False, "spoken": spoken}

    payload = serialize_sfx_clipboard(target_ev)
    plugs = len(target_ev.fx_chain or [])
    spoken = f"Efeito '{target_ev.name}' copiado com volume, posição e {plugs} plugin(s)."
    state.telemetry.record_event({"category": "SFX_COPIED", "source": "BACKEND", "active_panel": req.active_panel, "cursor_ms": state.project.cursor_ms, "summary": spoken, "details": {"event_id": target_ev.id, "plugins": plugs}})
    return {"ok": True, "event_id": target_ev.id, "clipboard_payload": payload, "spoken": spoken}


@router.post("/api/sfx/paste")
def paste_sfx_at_cursor(req: SfxPasteRequest = SfxPasteRequest()) -> Dict[str, Any]:
    files = list(req.file_paths or [])
    if req.file_path and req.file_path.strip():
        files.insert(0, req.file_path.strip())
    undo_label = "Colagem de efeito sonoro ou áudio na cena"
    saved_redo = state.push_undo(undo_label)
    try:
        res = paste_from_clipboard_payload(
            state.project, state.audio_engine, state.sfx_librarian, state.base_dir,
            word_id=req.word_id, scene_id=req.scene_id, file_paths=files,
            raw_text=req.clipboard_text, auto_preview=req.auto_preview,
        )
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if not res.get("ok"):
        state.rollback_last_undo(saved_redo)
        state.telemetry.record_event({"category": "ANOMALY", "source": "BACKEND", "active_panel": req.active_panel, "cursor_ms": state.project.cursor_ms, "summary": res.get("spoken", "Falha ao colar SFX")})
        return {**res, "project": state.project.model_dump()}

    state.telemetry.record_event({"category": "SFX_PASTED", "source": "BACKEND", "active_panel": req.active_panel, "cursor_ms": state.project.cursor_ms, "summary": res.get("spoken", "Efeito colado"), "details": {"kind": res.get("kind"), "event_id": (res.get("event") or {}).get("id")}})
    state.auto_save()
    return {**res, "project": state.project.model_dump()}


@router.post("/api/sfx/generate")
def generate_sfx_endpoint(req: SfxGenerateRequest) -> Dict[str, Any]:
    res = state.elevenlabs.generate_sound_effect(
        prompt=req.prompt,
        duration_seconds=req.duration_seconds,
        prompt_influence=req.prompt_influence,
        loop=req.loop,
        output_library_folder=None,
        sfx_librarian=state.sfx_librarian,
    )
    if not res.get("ok"):
        return {**res, "project": state.project.model_dump()}

    asset_meta = res.get("asset_meta")
    anchored_evt = None
    if req.anchor_at_cursor and asset_meta:
        undo_label = f"Ancoragem de efeito gerado '{req.prompt}'"
        saved_redo = state.push_undo(undo_label)
        try:
            anchored_evt = state.audio_engine.anchor_sfx_to_word(
                state.project,
                asset_meta,
                word_id=state.project.selected_word_id,
                layer=req.layer or StemLayer.SFX,
                loop_scene=req.loop,
            )
        except Exception:
            state.rollback_last_undo(saved_redo, expected_label=undo_label)
            raise
        state.auto_save()

    state.telemetry.record_event(
        {
            "category": "SFX_GENERATED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": res.get("spoken", f"Efeito gerado: {req.prompt}"),
            "details": {
                "prompt": req.prompt,
                "file_path": res.get("file_path"),
                "cache_hash": res.get("cache_hash"),
                "anchored_event_id": anchored_evt.id if anchored_evt else None,
            },
        }
    )
    return {
        **res,
        "asset": asset_meta,
        "sfx_id": asset_meta.get("id") if isinstance(asset_meta, dict) else None,
        "anchored_event": anchored_evt.model_dump() if anchored_evt else None,
        "project": state.project.model_dump(),
    }


@router.post("/api/sfx/automation")
def api_upsert_automation_keyframe(req: AutomationKeyframeRequest) -> Dict[str, Any]:
    from backend.services.studio_pro_service import upsert_event_automation_keyframe
    undo_label = "Automação elástica em evento da cena"
    saved_redo = state.push_undo(undo_label)
    try:
        res = upsert_event_automation_keyframe(
            state.project, state.audio_engine, event_id=req.event_id, word_id=req.word_id, line_id=req.line_id,
            keyframe_id=req.keyframe_id, offset_ms=req.offset_ms, ramp_ms=req.ramp_ms, curve=req.curve,
            target_gain_db=req.target_gain_db, target_pan=req.target_pan, lowpass_hz=req.lowpass_hz,
            highpass_hz=req.highpass_hz, auto_preview=req.auto_preview,
        )
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if res.get("ok"):
        state.auto_save()
        state.telemetry.record_event({
            "category": "STATE_MUTATION", "source": "BACKEND", "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms, "summary": res.get("spoken", ""), "details": res,
        })
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@router.post("/api/sfx/automation/remove")
def api_remove_automation_keyframe(event_id: str, keyframe_id: str) -> Dict[str, Any]:
    from backend.services.studio_pro_service import remove_event_automation_keyframe
    undo_label = "Remover ponto de automação"
    saved_redo = state.push_undo(undo_label)
    try:
        res = remove_event_automation_keyframe(state.project, state.audio_engine, event_id, keyframe_id)
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if res.get("ok"):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@router.post("/api/sfx/automation/preview")
def api_preview_automation_ramp(event_id: str, keyframe_id: Optional[str] = None) -> Dict[str, Any]:
    from backend.services.studio_pro_service import preview_automation_ramp
    return preview_automation_ramp(state.project, state.audio_engine, event_id, keyframe_id)
