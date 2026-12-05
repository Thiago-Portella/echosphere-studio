# Role: controller
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter

from backend.routes import live_state as state
from backend.routes.project_undo_service import abort_coalesced_undo, begin_coalesced_undo
from backend.routes.schemas_script_tracks import (
    ScriptAdjustTimingRequest,
    ScriptImportRequest,
    ScriptRecordStartRequest,
    ScriptRecordStopRequest,
)
from backend.services.undo_coalesce_policy import build_undo_coalesce_key

router = APIRouter()


@router.post("/api/script/adjust-timing")
def adjust_script_timing(req: ScriptAdjustTimingRequest) -> Dict[str, Any]:
    before_starts = [ln.start_ms for act in state.project.acts for sc in act.scenes for ln in sc.lines]
    timing_target = req.line_id or state.project.selected_line_id or "all"
    undo_tx = begin_coalesced_undo(
        "Ajuste de pausa dramática / timing entre falas",
        coalesce_key=build_undo_coalesce_key("timing", timing_target, "gap"),
    )
    try:
        res = state.audio_engine.adjust_line_dramatic_pause(
            state.project, line_id=req.line_id, delta_ms=req.delta_ms,
            abs_gap_ms=req.abs_gap_ms, line_ids=req.line_ids, auto_preview=req.auto_preview,
        )
    except Exception:
        abort_coalesced_undo(undo_tx)
        raise
    after_starts = [ln.start_ms for act in state.project.acts for sc in act.scenes for ln in sc.lines]
    no_op_limit = bool(res.get("hit_limit") and before_starts == after_starts)
    if not res.get("ok") or no_op_limit:
        abort_coalesced_undo(undo_tx)
        return {**res, "project": state.project.model_dump()}

    state.telemetry.record_event(
        {
            "category": "TIMING_ADJUSTED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": res.get("spoken", "Timing entre falas ajustado"),
            "details": {
                "line_id": res.get("line_id"),
                "line_ids": res.get("line_ids"),
                "gap_ms": res.get("gap_ms"),
                "shift_ms": res.get("shift_ms"),
                "hit_limit": res.get("hit_limit"),
            },
        }
    )
    state.auto_save()
    return {**res, "project": state.project.model_dump()}


@router.post("/api/script/cut-word")
def cut_word(
    word_id: Optional[str] = None,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
) -> Dict[str, Any]:
    saved_redo = state.push_undo("Corte de palavra ou seleção de intervalo")
    prev_sel_start = state.project.selection_start_ms
    prev_sel_end = state.project.selection_end_ms
    explicit_range = start_ms is not None and end_ms is not None and int(end_ms) > int(start_ms)
    try:
        if explicit_range:
            # Intervalo explícito (seleção Shift+Setas no frontend): um único corte de intervalo
            state.project.selection_start_ms = int(start_ms)
            state.project.selection_end_ms = int(end_ms)
            res = state.audio_engine.delete_word_or_selection_with_ripple(state.project, None)
            res["explicit_range"] = {"start_ms": int(start_ms), "end_ms": int(end_ms)}
        else:
            res = state.audio_engine.delete_word_or_selection_with_ripple(state.project, word_id)
    except Exception:
        if explicit_range:
            state.project.selection_start_ms = prev_sel_start
            state.project.selection_end_ms = prev_sel_end
        state.rollback_last_undo(saved_redo)
        raise
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": res["spoken"],
            "details": res,
        }
    )
    if res.get("ok"):
        state.auto_save()
    else:
        if explicit_range:
            state.project.selection_start_ms = prev_sel_start
            state.project.selection_end_ms = prev_sel_end
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@router.post("/api/script/preview-cut")
def preview_cut(word_id: Optional[str] = None) -> Dict[str, Any]:
    return state.audio_engine.preview_cut_boundary_microloop(state.project, word_id)


@router.post("/api/script/record/start")
def start_mic_recording(
    req: Optional[ScriptRecordStartRequest] = None,
    line_id: Optional[str] = None,
    scene_id: Optional[str] = None,
    is_overdub: Optional[bool] = None,
    monitor_existing: Optional[bool] = None,
    as_layer: Optional[bool] = None,
    label: Optional[str] = None,
) -> Dict[str, Any]:
    target_line_id = (req.line_id if req else None) or line_id
    target_scene_id = (req.scene_id if req else None) or scene_id
    opt_overdub = (req.is_overdub if req else False) or (is_overdub is True)
    opt_monitor = (
        req.monitor_existing
        if req and req.monitor_existing is not None
        else (monitor_existing if monitor_existing is not None else True)
    )
    opt_as_layer = (req.as_layer if req else False) or (as_layer is True)
    opt_label = (req.label if req else None) or label

    res = state.audio_engine.start_recording(
        state.project,
        line_id=target_line_id,
        scene_id=target_scene_id,
        is_overdub=opt_overdub,
        monitor_existing=opt_monitor,
        as_layer=opt_as_layer,
        label=opt_label,
    )
    event_category = "OVERDUB_RECORD_START" if opt_overdub else "RECORD_START"
    state.telemetry.record_event(
        {
            "category": event_category,
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": res.get("spoken", "Gravação iniciada"),
            "details": {**res, "is_overdub": opt_overdub, "monitor_existing": opt_monitor, "as_layer": opt_as_layer},
        }
    )
    return {**res, "project": state.project.model_dump()}


@router.post("/api/script/record/stop")
def stop_mic_recording(
    req: Optional[ScriptRecordStopRequest] = None,
    line_id: Optional[str] = None,
    as_layer: Optional[bool] = None,
    label: Optional[str] = None,
) -> Dict[str, Any]:
    _target_line_id = (req.line_id if req else None) or line_id
    req_as_layer = req.as_layer if req and req.as_layer is not None else as_layer
    req_label = req.label if req else label

    is_overdub = getattr(state.audio_engine, "is_overdub", False)
    undo_label = "Gravação de overdub (camada de voz)" if (is_overdub or req_as_layer) else "Gravação de voz por microfone"
    saved_redo = state.push_undo(undo_label)
    try:
        res = state.audio_engine.stop_recording(state.project, state.whisper, as_layer=req_as_layer, label=req_label)
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    event_category = "OVERDUB_RECORD_STOP" if is_overdub else "RECORD_STOP"
    state.telemetry.record_event(
        {
            "category": event_category, "source": "BACKEND", "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms, "summary": res.get("spoken", "Gravação finalizada"), "details": res,
        }
    )
    if res.get("ok"):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)

    return {**res, "project": state.project.model_dump()}


@router.post("/api/script/import")
@router.post("/api/script/import-audio")
def import_audio_to_script(
    req: Optional[ScriptImportRequest] = None,
    line_id: Optional[str] = None,
    source_path: Optional[str] = None,
    file_path: Optional[str] = None,
    as_layer: Optional[bool] = None,
    label: Optional[str] = None,
) -> Dict[str, Any]:
    target_file = ((req.target_file_path if req else "") or source_path or file_path or "").strip()
    if not target_file:
        return {"ok": False, "spoken": "Caminho do arquivo de áudio não fornecido.", "project": state.project.model_dump()}

    target_line_id = (req.line_id if req else None) or line_id or state.project.selected_line_id
    opt_as_layer = (req.as_layer if req else False) or (as_layer is True)
    opt_label = (req.label if req else None) or label
    opt_scene_id = req.scene_id if req else None
    opt_speaker = req.speaker if req else None

    _, line = state.audio_engine.find_line_by_id(state.project, target_line_id)
    speaker_name = line.speaker if line else (opt_speaker or "Locutor")
    action_label = f"Importação de nova camada de áudio para {speaker_name}" if opt_as_layer else f"Importação de áudio para fala de {speaker_name}"
    saved_redo = state.push_undo(action_label)
    try:
        res = state.audio_engine.import_audio_file(
            state.project, state.whisper, source_path=target_file, line_id=target_line_id,
            scene_id=opt_scene_id, speaker=opt_speaker, as_layer=opt_as_layer, label=opt_label,
        )
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=action_label)
        raise
    if res.get("ok"):
        state.telemetry.record_event(
            {
                "category": "AUDIO_IMPORTED_TO_TRACK", "source": "BACKEND", "active_panel": "SCRIPT",
                "cursor_ms": state.project.cursor_ms, "summary": res.get("spoken", "Importação de áudio processada"),
                "details": {**res, "as_layer": opt_as_layer, "label": opt_label},
            }
        )
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}
