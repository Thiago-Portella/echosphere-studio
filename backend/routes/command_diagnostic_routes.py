# Role: controller
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from backend.routes import get_app_state, live_state as state
from backend.routes.schemas_project_audio import (
    BugFlagRequest,
    PublicationMetadataRequest,
    SimulationApiRequest,
    TelemetryToggleRequest,
)
from backend.routes.schemas_script_tracks import CommandRequest, LineHygieneRequest
from backend.services.script_timeline_policy import (
    READONLY_CMD_ACTIONS as _READONLY_CMD_ACTIONS,
    SELF_PERSISTED_CMD_ACTIONS as _SELF_PERSISTED_CMD_ACTIONS,
    classify_natural_command as _classify_natural_command,
    normalize_command_for_undo as _normalize_command_for_undo,
)

router = APIRouter()


@router.post("/api/script/hygiene")
def api_set_line_hygiene(req: LineHygieneRequest) -> Dict[str, Any]:
    from backend.services.studio_pro_service import cycle_or_set_line_hygiene
    undo_label = "Ajustar higiene acústica da fala"
    saved_redo = state.push_undo(undo_label)
    try:
        res = cycle_or_set_line_hygiene(
            state.project, state.audio_engine, line_id=req.line_id, mode=req.mode,
            direction=req.direction, apply_to_cast=req.apply_to_cast,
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


@router.post("/api/project/metadata")
def api_update_publication_metadata(req: PublicationMetadataRequest) -> Dict[str, Any]:
    from backend.services.studio_pro_service import update_publication_metadata
    undo_label = "Atualizar ficha técnica e metadados"
    saved_redo = state.push_undo(undo_label)
    try:
        res = update_publication_metadata(state.project, req.model_dump(), audio_engine=state.audio_engine)
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if res.get("ok", True):
        state.auto_save()
        state.telemetry.record_event({
            "category": "STATE_MUTATION", "source": "BACKEND", "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms, "summary": res.get("spoken", ""), "details": res,
        })
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@router.post("/api/command")
def run_natural_command(req: CommandRequest) -> Dict[str, Any]:
    cmd_norm = _normalize_command_for_undo(req.command)
    is_readonly, is_self_undo = _classify_natural_command(cmd_norm)
    pushed_undo = False
    undo_label = f"Comando da paleta: {req.command}"
    saved_redo: Optional[List[Dict[str, Any]]] = None
    if cmd_norm and not is_readonly and not is_self_undo:
        saved_redo = state.push_undo(undo_label)
        pushed_undo = True
    try:
        res = state.cmd_parser.execute(req.command, state.project)
    except Exception:
        if pushed_undo:
            state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    is_effective_readonly = is_readonly or (res.get("action") in _READONLY_CMD_ACTIONS)
    if (not res.get("ok", True) or is_effective_readonly) and pushed_undo:
        state.rollback_last_undo(saved_redo)
    action = res.get("action")
    skip_autosave = (
        action is None
        or action in _SELF_PERSISTED_CMD_ACTIONS
        or (action == "AUTO_LEVEL_DONE" and int(res.get("adjusted_count", 0) or 0) == 0)
    )
    if res.get("ok", True) and not is_effective_readonly and not skip_autosave:
        state.auto_save()
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": "COMMAND_PALETTE",
            "cursor_ms": state.project.cursor_ms,
            "summary": f"Comando '{req.command}' -> {res.get('spoken')}",
            "details": res,
        }
    )
    return {**res, "project": state.project.model_dump()}


@router.post("/agent/diagnostic/toggle")
def toggle_agent_diagnostic(req: TelemetryToggleRequest) -> Dict[str, Any]:
    state.project.settings.agent_diagnostic_enabled = req.enabled
    status = state.telemetry.set_enabled(req.enabled, reason=req.reason)
    if req.enabled:
        state.diag_daemon.start(
            get_project_cb=lambda: state.project,
            audio_engine=state.audio_engine,
            command_parser=state.cmd_parser,
        )
    else:
        state.diag_daemon.stop()

    spoken = (
        "Modo Debug ativado. Tudo o que você fizer será registrado na Caixa-Preta para análise."
        if req.enabled
        else "Modo Debug desativado."
    )
    state.auto_save()
    return {**status, "spoken": spoken, "project": state.project.model_dump()}


@router.post("/agent/diagnostic/event")
def record_frontend_diagnostic_event(event: Dict[str, Any]) -> Dict[str, Any]:
    recorded = state.telemetry.record_event(event)
    return {"recorded": recorded is not None}


@router.post("/agent/diagnostic/flag-bug")
def flag_user_bug(req: BugFlagRequest) -> Dict[str, Any]:
    evt = state.telemetry.flag_user_bug(
        note=req.note,
        active_panel=req.active_panel,
        cursor_ms=state.project.cursor_ms,
        project_snapshot=state.project.model_dump(),
    )
    return {
        "ok": True,
        "event_id": evt.event_id,
        "spoken": f"Marcador de Bug F12 gravado para o Agente de IA: {req.note}",
    }


@router.get("/agent/diagnostic/summary")
def get_agent_diagnostic_summary() -> Dict[str, Any]:
    return state.telemetry.get_agent_summary()


@router.get("/agent/diagnostic/timeline")
def get_agent_diagnostic_timeline(last_n: int = 100, category: Optional[str] = None) -> Dict[str, Any]:
    return {
        "enabled": state.telemetry.enabled,
        "events": state.telemetry.get_timeline(last_n=last_n, category=category),
    }


@router.get("/agent/diagnostic/snapshot")
def get_agent_diagnostic_snapshot() -> Dict[str, Any]:
    return {
        "telemetry_enabled": state.telemetry.enabled,
        "project": state.project.model_dump(),
        "recent_anomalies": [a.model_dump() for a in state.telemetry.detected_anomalies[-10:]],
        "user_bug_markers": [m.model_dump() for m in state.telemetry.user_bug_markers],
    }


@router.post("/agent/diagnostic/simulate")
def run_diagnostic_simulation(req: SimulationApiRequest) -> Dict[str, Any]:
    raw_steps = [s.model_dump() for s in req.steps]
    return state.telemetry.simulate_steps(
        project=state.project,
        audio_engine=state.audio_engine,
        command_parser=state.cmd_parser,
        steps=raw_steps,
        scenario_name=req.scenario_name or "Simulação de Diagnóstico",
        app_state=get_app_state(),
    )


@router.post("/agent/diagnostic/clear")
def clear_agent_diagnostic_logs() -> Dict[str, Any]:
    return state.telemetry.clear_logs()


@router.websocket("/ws")
async def websocket_endpoint(ws: WebSocket) -> None:
    await ws.accept()
    try:
        while True:
            msg = await ws.receive_json()
            kind = msg.get("type")
            if kind == "TELEMETRY_EVENT":
                state.telemetry.record_event(msg.get("payload", {}))
            elif kind == "CURSOR_UPDATE":
                state.project.cursor_ms = int(msg.get("cursor_ms", 0))
                state.project.selected_word_id = msg.get("word_id", state.project.selected_word_id)
                await ws.send_json({"type": "ACK", "cursor_ms": state.project.cursor_ms})
    except WebSocketDisconnect as exc:
        state.telemetry.record_event({
            "category": "WS_DISCONNECT", "source": "BACKEND", "active_panel": "GLOBAL",
            "cursor_ms": state.project.cursor_ms, "summary": f"Cliente WebSocket desconectado (code={exc.code})",
        })
