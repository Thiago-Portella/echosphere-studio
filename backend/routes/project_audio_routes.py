# Role: controller
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter

from backend.routes import live_state as state
from backend.routes.schemas_project_audio import (
    AutoSaveConfigRequest,
    AutoSaveStateSyncRequest,
    EarconRequest,
    ProjectCreateRequest,
    ProjectSaveRequest,
    SplitMonitoringRequest,
)
from backend.version import get_version_info

router = APIRouter()


@router.get("/api/audio/devices")
def get_audio_devices() -> Dict[str, Any]:
    return state.audio_engine.query_audio_devices()


@router.post("/api/audio/split-monitoring")
def configure_split_monitoring(req: SplitMonitoringRequest) -> Dict[str, Any]:
    prev_enabled = state.project.settings.split_monitoring_enabled
    saved_redo = state.push_undo("Configuração de Split-Monitoring")
    state.project.settings.split_monitoring_enabled = req.enabled
    try:
        res = state.audio_engine.set_split_monitoring(
            enabled=req.enabled,
            main_device_id=req.main_device_id,
            monitor_device_id=req.monitor_device_id,
        )
    except Exception:
        state.project.settings.split_monitoring_enabled = prev_enabled
        state.rollback_last_undo(saved_redo)
        raise
    if isinstance(res, dict) and (res.get("ok") is False or res.get("status") == "error"):
        state.project.settings.split_monitoring_enabled = prev_enabled
        state.rollback_last_undo(saved_redo)
        return {**res, "split_monitoring_enabled": prev_enabled, "project": state.project.model_dump()}
    spoken = f"Split-Monitoring {'ATIVADO' if req.enabled else 'DESATIVADO'}."
    state.telemetry.record_event(
        {
            "category": "STATE_MUTATION",
            "source": "BACKEND",
            "active_panel": "SETTINGS",
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": res,
        }
    )
    state.auto_save()
    return {
        "status": "ok",
        "split_monitoring_enabled": req.enabled,
        "main_device_id": req.main_device_id,
        "monitor_device_id": req.monitor_device_id,
        "spoken": spoken,
        "project": state.project.model_dump(),
    }


@router.get("/api/version")
def api_get_version() -> Dict[str, Any]:
    return get_version_info()


@router.post("/api/audio/earcon")
def api_play_earcon(req: EarconRequest = EarconRequest()) -> Dict[str, Any]:
    sig = state.audio_engine.play_earcon(req.kind)
    return {"ok": True, "kind": req.kind, "samples": int(sig.shape[0])}


@router.post("/api/projects/new")
def api_create_new_project(req: ProjectCreateRequest) -> Dict[str, Any]:
    new_proj, path, spoken = state.create_new_project(req.title)
    return {
        "ok": True,
        "project": new_proj.model_dump(),
        "spoken": spoken,
        "filename": path.name,
    }


@router.post("/api/projects/save")
def api_save_project(req: ProjectSaveRequest = ProjectSaveRequest()) -> Dict[str, Any]:
    if req.selected_scene_id:
        state.project.selected_scene_id = req.selected_scene_id
    if req.selected_line_id:
        state.project.selected_line_id = req.selected_line_id
    if req.selected_word_id:
        state.project.selected_word_id = req.selected_word_id
    if req.cursor_ms is not None:
        state.project.cursor_ms = req.cursor_ms
    path, spoken = state.save_project(req.title)
    return {
        "ok": True,
        "project": state.project.model_dump(),
        "spoken": spoken,
        "filename": path.name,
    }


@router.post("/api/projects/autosave-state")
def api_autosave_state_sync(req: AutoSaveStateSyncRequest = AutoSaveStateSyncRequest()) -> Dict[str, Any]:
    """Sincroniza silenciosamente cursor, seleção de fala/palavra e preferências, salvando sem poluir o Ctrl+Z."""
    settings_changed = False
    if req.selected_act_id:
        state.project.selected_act_id = req.selected_act_id
    if req.selected_scene_id:
        state.project.selected_scene_id = req.selected_scene_id
    if req.selected_line_id:
        state.project.selected_line_id = req.selected_line_id
    if req.selected_word_id:
        state.project.selected_word_id = req.selected_word_id
    if req.cursor_ms is not None:
        state.project.cursor_ms = int(req.cursor_ms)
    if req.smart_ducking_announcements is not None:
        state.project.settings.smart_ducking_announcements = bool(req.smart_ducking_announcements)
        settings_changed = True
    if req.web_speech_fallback is not None:
        state.project.settings.web_speech_fallback = bool(req.web_speech_fallback)
        settings_changed = True
    if req.earcons_enabled is not None:
        state.project.settings.earcons_enabled = bool(req.earcons_enabled)
        settings_changed = True
    if req.speech_rate is not None:
        state.project.settings.speech_rate = float(req.speech_rate)
        settings_changed = True

    reason = "SETTINGS_SYNC" if settings_changed else "CURSOR_SYNC"
    path = state.auto_save(reason=reason)
    state.telemetry.record_event(
        {
            "category": "PROJECT_AUTOSAVED",
            "source": "BACKEND",
            "active_panel": req.active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": f"Auto-save silencioso ({reason}) para '{state.project.title}'",
            "details": {
                "project_id": state.project.id,
                "saved_to_disk": path is not None,
                "filename": path.name if path else None,
                "selected_scene_id": state.project.selected_scene_id,
                "selected_line_id": state.project.selected_line_id,
                "selected_word_id": state.project.selected_word_id,
                "cursor_ms": state.project.cursor_ms,
                "reason": reason,
            },
        }
    )
    # Silencioso no NVDA para não interromper a audição/navegação do usuário
    return {
        "ok": True,
        "saved": path is not None,
        "filename": path.name if path else None,
        "last_auto_save_at": state.project_service.last_auto_save_at,
        "auto_save_count": state.project_service.auto_save_count,
        "spoken": "",
        "project": state.project.model_dump(),
    }


@router.post("/api/projects/autosave/config")
def api_update_autosave_config(req: AutoSaveConfigRequest = AutoSaveConfigRequest()) -> Dict[str, Any]:
    undo_label = "Alteração de modo do salvamento automático"
    saved_redo = state.push_undo(undo_label)
    try:
        res = state.project_service.update_autosave_config(
            state.project, enabled=req.enabled, interval_sec=req.interval_sec,
            mode=req.mode, direction=req.direction, max_backups=req.max_backups, active_panel=req.active_panel,
        )
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if not res.get("ok", True):
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@router.get("/api/projects/autosave/status")
def api_get_autosave_status(active_panel: str = "SETTINGS") -> Dict[str, Any]:
    res = state.project_service.get_autosave_status(state.project, active_panel=active_panel)
    return {**res, "project": state.project.model_dump()}
