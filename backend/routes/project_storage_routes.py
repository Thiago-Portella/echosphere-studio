# Role: controller
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter

from backend.routes import live_state as state
from backend.routes.schemas_project_audio import BackupRestoreRequest, ProjectOpenRequest
from backend.routes.spatial_peaks_service import clear_peaks_cache

router = APIRouter()


@router.get("/api/projects/backups")
def api_list_project_backups(active_panel: str = "SETTINGS") -> Dict[str, Any]:
    backups = state.project_service.list_backups(state.project)
    spoken = (
        f"{len(backups)} ponto(s) de restauração automáticos disponíveis para '{state.project.title}'."
        if backups
        else f"Nenhum ponto de restauração automático para '{state.project.title}'."
    )
    state.telemetry.record_event(
        {
            "category": "PROJECT_BACKUPS_LISTED",
            "source": "BACKEND",
            "active_panel": active_panel,
            "cursor_ms": state.project.cursor_ms,
            "summary": spoken,
            "details": {"count": len(backups), "project_id": state.project.id},
        }
    )
    return {
        "ok": True,
        "count": len(backups),
        "backups": backups,
        "project_id": state.project.id,
        "project_title": state.project.title,
        "spoken": spoken,
    }


@router.post("/api/projects/backups/restore")
def api_restore_project_backup(req: BackupRestoreRequest = BackupRestoreRequest()) -> Dict[str, Any]:
    try:
        restored, path, spoken = state.restore_backup(
            target_backup=req.backup_id,
            active_panel=req.active_panel,
        )
        return {
            "ok": True,
            "project": restored.model_dump(),
            "filename": path.name,
            "backup_id": req.backup_id,
            "spoken": spoken,
        }
    except (FileNotFoundError, ValueError) as e:
        return {
            "ok": False,
            "spoken": str(e),
            "project": state.project.model_dump(),
        }


@router.post("/api/projects/consolidate")
def api_consolidate_project_media() -> Dict[str, Any]:
    from backend.services.media_consolidator import MediaConsolidator

    undo_label = "Consolidação de mídias do projeto"
    saved_redo = state.push_undo(undo_label)
    try:
        res = MediaConsolidator(state.base_dir).consolidate_project_media(state.project)
    except Exception:
        state.rollback_last_undo(saved_redo, expected_label=undo_label)
        raise
    if res.get("ok", True):
        state.audio_engine.invalidate_mix_cache()
        clear_peaks_cache()
        state.save_project()
    else:
        state.rollback_last_undo(saved_redo)
    return {**res, "project": state.project.model_dump()}


@router.post("/api/projects/purge-orphans")
def api_purge_orphan_takes() -> Dict[str, Any]:
    from backend.services.media_consolidator import MediaConsolidator

    with state._lock:
        undo_copy = list(state.undo_stack)
        redo_copy = list(state.redo_stack)
    res = MediaConsolidator(state.base_dir).purge_orphan_takes(
        state.project, undo_stack=undo_copy, redo_stack=redo_copy
    )
    return {**res, "project": state.project.model_dump()}


@router.get("/api/projects")
def api_list_projects() -> Dict[str, Any]:
    projects = state.list_projects()
    return {
        "ok": True,
        "projects": projects,
        "active_project_id": state.project.id,
    }


@router.post("/api/projects/open")
def api_open_project(req: ProjectOpenRequest) -> Dict[str, Any]:
    target = req.target or req.filename or req.project_id or req.title or "demo"
    try:
        proj, path, spoken = state.open_project(target)
        return {
            "ok": True,
            "project": proj.model_dump(),
            "spoken": spoken,
            "filename": path.name if path else "demo",
        }
    except (FileNotFoundError, ValueError) as e:
        return {
            "ok": False,
            "spoken": str(e),
            "project": state.project.model_dump(),
        }
    except Exception as e:
        return {
            "ok": False,
            "spoken": f"Erro inesperado ao abrir projeto '{target}': {e}",
            "project": state.project.model_dump(),
        }
