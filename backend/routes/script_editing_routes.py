# Role: controller
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter

from backend.routes import live_state as state
from backend.routes.schemas_script_tracks import (
    AnalyzeMarkersRequest,
    BatchCleanupRequest,
    LineTextUpdateRequest,
    ScriptDeleteLinesRequest,
    ScriptInsertLinesRequest,
    ScriptPasteRequest,
    ScriptSelectionRequest,
)
from backend.routes.script_insert_service import insert_script_lines_impl, paste_script_impl
from backend.routes.script_lines_service import delete_lines_from_project

router = APIRouter()


@router.post("/api/script/selection")
def set_script_selection(
    req: Optional[ScriptSelectionRequest] = None,
    start_ms: Optional[int] = None,
    end_ms: Optional[int] = None,
    clear: Optional[bool] = None,
) -> Dict[str, Any]:
    is_clear = (req.clear if req else False) or (clear is True)
    if is_clear:
        state.project.selection_start_ms = None
        state.project.selection_end_ms = None
        spoken = "Seleção de intervalo limpa."
    else:
        s_ms = req.start_ms if req and req.start_ms is not None else start_ms
        e_ms = req.end_ms if req and req.end_ms is not None else end_ms
        if s_ms is not None:
            state.project.selection_start_ms = max(0, s_ms)
        if e_ms is not None:
            state.project.selection_end_ms = max(0, e_ms)
        if (
            state.project.selection_start_ms is not None
            and state.project.selection_end_ms is not None
            and state.project.selection_start_ms > state.project.selection_end_ms
        ):
            state.project.selection_start_ms, state.project.selection_end_ms = (
                state.project.selection_end_ms,
                state.project.selection_start_ms,
            )

        if state.project.selection_start_ms is not None and state.project.selection_end_ms is not None:
            dur = state.project.selection_end_ms - state.project.selection_start_ms
            spoken = (
                f"Seleção de intervalo marcada de {(state.project.selection_start_ms / 1000.0):.2f}s "
                f"a {(state.project.selection_end_ms / 1000.0):.2f}s (duração: {dur} ms)."
            )
        elif state.project.selection_start_ms is not None:
            spoken = f"Início de seleção marcado em {(state.project.selection_start_ms / 1000.0):.2f}s."
        elif state.project.selection_end_ms is not None:
            spoken = f"Fim de seleção marcado em {(state.project.selection_end_ms / 1000.0):.2f}s."
        else:
            spoken = "Nenhum ponto de seleção especificado."

    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {
                "selection_start_ms": state.project.selection_start_ms,
                "selection_end_ms": state.project.selection_end_ms,
            },
        }
    )
    return {
        "ok": True,
        "selection_start_ms": state.project.selection_start_ms,
        "selection_end_ms": state.project.selection_end_ms,
        "project": state.project.model_dump(),
        "spoken": spoken,
    }


@router.post("/api/script/batch-cleanup")
def api_batch_cleanup(req: BatchCleanupRequest) -> Dict[str, Any]:
    undo_label = "Limpeza em lote da voz"
    saved_redo = state.push_undo(undo_label)
    try:
        res = state.audio_engine.batch_cleanup(
            state.project, action=req.action,
            attenuation_db=req.attenuation_db if req.attenuation_db is not None else -12.0,
            max_pause_ms=req.max_pause_ms if req.max_pause_ms is not None else 400.0,
            line_id=req.line_id,
        )
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION", "source": "BACKEND", "active_panel": "SCRIPT",
            "cursor_ms": state.project.cursor_ms, "summary": res.get("spoken", "Limpeza em lote processada"), "details": res,
        }
    )
    if res.get("ok"):
        state.auto_save()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@router.post("/api/script/analyze-markers")
def analyze_script_markers(req: AnalyzeMarkersRequest = AnalyzeMarkersRequest()) -> Dict[str, Any]:
    target_id = req.line_id or state.project.selected_line_id
    _, line = state.audio_engine.find_line_by_id(state.project, target_id)
    if not line or not line.audio_path:
        return {"ok": False, "spoken": "Fala ou áudio não encontrado para análise de Raio-X."}
    raw_sig = state.audio_engine._load_wav_cached(line.audio_path)
    if raw_sig is None:
        return {"ok": False, "spoken": "Falha ao carregar áudio da fala."}
    undo_label = "Raio-X Semântico da fala"
    saved_redo = state.push_undo(undo_label)
    try:
        markers = state.audio_engine.dsp.analyze_semantic_xray(raw_sig, line.id, line.start_ms)
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    line.acoustic_markers = markers
    state.audio_engine.invalidate_mix_cache()
    state.auto_save()
    return {
        "ok": True, "line_id": line.id, "markers": [m.model_dump() for m in markers], "count": len(markers),
        "spoken": f"Raio-X Semântico: {len(markers)} marcadores acústicos detectados na fala.",
        "project": state.project.model_dump(),
    }


@router.post("/api/script/paste")
def paste_script(req: ScriptPasteRequest) -> Dict[str, Any]:
    return paste_script_impl(req)


@router.post("/api/script/insert-lines")
def insert_script_lines(req: ScriptInsertLinesRequest) -> Dict[str, Any]:
    return insert_script_lines_impl(req)


@router.post("/api/script/delete-lines")
def api_delete_script_lines(req: ScriptDeleteLinesRequest = ScriptDeleteLinesRequest()) -> Dict[str, Any]:
    raw_ids: List[str] = []
    if req.line_ids:
        raw_ids.extend([lid for lid in req.line_ids if lid])
    if req.line_id and req.line_id not in raw_ids:
        raw_ids.append(req.line_id)
    if not raw_ids and state.project.selected_line_id:
        raw_ids.append(state.project.selected_line_id)

    flat_ids = {ln.id for act in state.project.acts for sc in act.scenes for ln in sc.lines}
    valid_ids = [lid for lid in raw_ids if lid in flat_ids]
    if not valid_ids:
        state.telemetry.record_event(
            {
                "category": "ANOMALY",
                "source": "BACKEND",
                "active_panel": req.active_panel,
                "cursor_ms": state.project.cursor_ms,
                "summary": f"Exclusão de fala(s) inexistente(s): {raw_ids}",
                "details": {"requested_line_ids": raw_ids},
            }
        )
        return {
            "ok": False,
            "spoken": "Fala não encontrada para apagar.",
            "project": state.project.model_dump(),
        }

    label = "Exclusão de fala" if len(valid_ids) == 1 else f"Exclusão de {len(valid_ids)} falas"
    state.push_undo(label)
    res = delete_lines_from_project(state.project, valid_ids, state.audio_engine)
    state.telemetry.record_event(
        {
            "category": "SCRIPT_LINES_DELETED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": res["spoken"],
            "details": {
                "deleted_line_ids": res.get("deleted_line_ids", []),
                "deleted_count": res.get("deleted_count", 0),
                "next_line_id": res.get("next_line_id"),
                "ripple_shift_ms": res.get("ripple_shift_ms", 0),
            },
        }
    )
    state.auto_save()
    return {**res, "project": state.project.model_dump()}


@router.post("/api/script/update-line")
def update_script_line(req: LineTextUpdateRequest) -> Dict[str, Any]:
    undo_label = "Edição de texto ou personagem da fala"
    saved_redo = state.push_undo(undo_label)
    try:
        res = state.elevenlabs.update_line_text(
            state.project, line_id=req.line_id, new_text=req.text, speaker=req.speaker,
            active_panel=req.active_panel, clear_missing_editor_notes=req.clear_missing_editor_notes,
        )
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if not res.get("ok"):
        state.rollback_last_undo(saved_redo)
        return res
    state.auto_save()
    if req.synthesize_now:
        synth_res = state.elevenlabs.generate_dialogue_line(
            state.project, line_id=req.line_id, force_new_take=False, auto_play=True, active_panel=req.active_panel,
        )
        state.auto_save()
        return {**synth_res, "new_speakers": res.get("new_speakers", []), "project": state.project.model_dump()}
    return {**res, "project": state.project.model_dump()}
