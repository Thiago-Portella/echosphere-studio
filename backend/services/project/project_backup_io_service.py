# Role: service
"""Serviço de backups rotativos, configuração de salvamento automático e importação/exportação `.echo.json`."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.models.project import AccessibilitySettings, ProjectModel
from backend.services.project.autosave_config_policy import (
    AUTOSAVE_MODES,
    apply_inherited_settings,
    format_elapsed_autosave_label,
    select_backup_entry,
    select_target_autosave_mode,
)
from backend.storage import slugify_project_title


def prune_orphan_backups(svc: Any) -> None:
    """Remove backups cujo projeto pai não existe mais na tabela `projects`."""
    with svc._lock:
        metas = svc.project_repo.list_projects_metadata()
        valid_slugs = {str(r["slug"]) for r in metas}
        valid_project_ids = {str(r["id"]) for r in metas}
        svc.snapshot_repo.prune_orphan_backups(valid_slugs, valid_project_ids=valid_project_ids)


def create_rotational_backup(
    svc: Any,
    project: ProjectModel,
    target_path: Path,
    reason: str = "AUTO_SAVE",
) -> Optional[Path]:
    """Cria um snapshot rotativo do projeto respeitando o teto `auto_save_max_backups`."""
    with svc._lock:
        svc._prune_orphan_backups()
        slug = target_path.name.replace(".echo.json", "")
        snap_id = svc.snapshot_repo.create_rotational_backup(
            project=project, slug=slug, reason=reason, max_keep=int(project.settings.auto_save_max_backups or 10)
        )
        if snap_id is None:
            return None
        return svc.backups_dir / slug / f"{snap_id}.echo.json"


def list_backups(svc: Any, project: ProjectModel) -> List[Dict[str, Any]]:
    """Lista os pontos de restauração do projeto migrando backups legados se necessário."""
    with svc._lock:
        if svc.backups_dir.exists() and any(svc.backups_dir.rglob("bkp-*.echo.json")):
            svc.migrator._migrate_backups(cleanup=True)
        svc._prune_orphan_backups()
        slug = (
            svc.current_project_path.name.replace(".echo.json", "")
            if svc.current_project_path is not None
            else slugify_project_title(project.title)
        )
        items = svc.snapshot_repo.list_backups(project.id, slug)
        for item in items:
            item["project_title"] = project.title
        return items


def restore_backup(
    svc: Any,
    project: ProjectModel,
    target_backup: str = "latest",
    current_settings: Optional[AccessibilitySettings] = None,
    active_panel: str = "SETTINGS",
) -> Tuple[ProjectModel, Path, str]:
    """Restaura um snapshot automático específico e persiste o projeto restaurado."""
    with svc._lock:
        backups = svc.list_backups(project)
        if not backups:
            raise FileNotFoundError(f"Nenhum ponto de restauração automático disponível para '{project.title}'.")
        target_clean = (target_backup or "latest").strip()
        chosen = select_backup_entry(backups, target_clean)
        if chosen is None:
            raise FileNotFoundError(f"Ponto de restauração '{target_clean}' não encontrado.")

        restored = svc.snapshot_repo.load_backup_model(chosen["backup_id"])
        if restored is None:
            raise FileNotFoundError("Ponto de restauração não encontrado no banco SQLite.")
        svc.clear_legacy_acoustic_markers(restored)
        apply_inherited_settings(restored, current_settings)

        path, _ = svc.save_project(restored, is_auto_save=False, reason="BACKUP_RESTORE")
        spoken = (
            f"Ponto de restauração '{chosen['backup_id']}' restaurado em '{restored.title}' "
            f"({chosen['scene_count']} cenas, {chosen['line_count']} falas). Pressione Ctrl+Z se quiser desfazer."
        )
        svc.telemetry.record_event({
            "category": "PROJECT_BACKUP_RESTORED", "source": "BACKEND", "active_panel": active_panel,
            "cursor_ms": restored.cursor_ms, "summary": spoken,
            "details": {
                "backup_id": chosen["backup_id"], "project_id": restored.id, "title": restored.title,
                "scene_count": chosen["scene_count"], "line_count": chosen["line_count"],
            },
        })
        return restored, path, spoken


def update_autosave_config(
    svc: Any,
    project: ProjectModel,
    enabled: Optional[bool] = None,
    interval_sec: Optional[int] = None,
    mode: Optional[str] = None,
    direction: Optional[int] = None,
    max_backups: Optional[int] = None,
    active_panel: str = "SETTINGS",
) -> Dict[str, Any]:
    """Atualiza o modo e o limite de backups rotativos do salvamento automático."""
    with svc._lock:
        if max_backups is not None:
            project.settings.auto_save_max_backups = max(1, min(50, int(max_backups)))
        target_mode = select_target_autosave_mode(
            project, enabled=enabled, interval_sec=interval_sec, mode=mode, direction=direction
        )
        project.settings.auto_save_enabled = bool(target_mode["enabled"])
        project.settings.auto_save_interval_sec = int(target_mode["interval_sec"])
        from backend.routes import live_state as _live_state
        if getattr(_live_state, "project_service", None) is svc and getattr(_live_state, "project", None) is project:
            _live_state.auto_save(force=True, reason="CONFIG_CHANGE")
        else:
            svc.auto_save(project, force=True, reason="CONFIG_CHANGE")

        mode_idx = next((i for i, m in enumerate(AUTOSAVE_MODES) if m["id"] == target_mode["id"]), 0)
        spoken = f"Salvamento Automático: {target_mode['label']} ({mode_idx + 1} de {len(AUTOSAVE_MODES)})."
        svc.telemetry.record_event({
            "category": "AUTOSAVE_CONFIG_UPDATED", "source": "BACKEND", "active_panel": active_panel,
            "cursor_ms": project.cursor_ms, "summary": spoken,
            "details": {
                "mode_id": target_mode["id"], "auto_save_enabled": project.settings.auto_save_enabled,
                "auto_save_interval_sec": project.settings.auto_save_interval_sec,
                "auto_save_max_backups": project.settings.auto_save_max_backups,
            },
        })
        return {
            "ok": True, "mode": target_mode["id"], "mode_id": target_mode["id"],
            "mode_label": target_mode["label"], "enabled": project.settings.auto_save_enabled,
            "auto_save_enabled": project.settings.auto_save_enabled,
            "interval_sec": project.settings.auto_save_interval_sec,
            "auto_save_interval_sec": project.settings.auto_save_interval_sec,
            "max_backups": project.settings.auto_save_max_backups,
            "auto_save_max_backups": project.settings.auto_save_max_backups,
            "modes": svc.AUTOSAVE_MODES, "spoken": spoken,
        }


def get_autosave_status(svc: Any, project: ProjectModel, active_panel: str = "SETTINGS") -> Dict[str, Any]:
    """Retorna o estado atual do salvamento automático e a lista de snapshots disponíveis."""
    with svc._lock:
        mode_info = svc._resolve_autosave_mode_info(project)
        backups = svc.list_backups(project)
        is_demo_unsaved = svc.current_project_path is None and project.id == "proj-echosphere-demo"
        elapsed = int(time.time() - svc.last_auto_save_at) if svc.last_auto_save_at is not None else None
        last_str = format_elapsed_autosave_label(elapsed)
        note = (
            "História Demo em memória (pressione Ctrl+S ou crie um novo projeto para gravar em disco)."
            if is_demo_unsaved
            else f"Último salvamento automático: {last_str}. {len(backups)} ponto(s) de restauração disponíveis."
        )
        spoken = f"Salvamento Automático ({mode_info['label']}). {note}"
        svc.telemetry.record_event({
            "category": "AUTOSAVE_STATUS_QUERIED", "source": "BACKEND", "active_panel": active_panel,
            "cursor_ms": project.cursor_ms, "summary": spoken,
            "details": {
                "mode_id": mode_info["id"], "auto_save_enabled": project.settings.auto_save_enabled,
                "auto_save_interval_sec": project.settings.auto_save_interval_sec,
                "backup_count": len(backups), "auto_save_count": svc.auto_save_count,
            },
        })
        return {
            "ok": True, "mode": mode_info["id"], "mode_id": mode_info["id"],
            "mode_label": mode_info["label"], "enabled": project.settings.auto_save_enabled,
            "auto_save_enabled": project.settings.auto_save_enabled,
            "interval_sec": project.settings.auto_save_interval_sec,
            "auto_save_interval_sec": project.settings.auto_save_interval_sec,
            "max_backups": project.settings.auto_save_max_backups,
            "auto_save_max_backups": project.settings.auto_save_max_backups,
            "last_auto_save_at": svc.last_auto_save_at, "auto_save_count": svc.auto_save_count,
            "backup_count": len(backups), "backups": backups,
            "is_demo_unsaved": is_demo_unsaved, "modes": svc.AUTOSAVE_MODES, "spoken": spoken,
        }


def export_project_to_json_file(svc: Any, project: ProjectModel, target_file: Path) -> Path:
    """Exporta sob demanda o projeto atual para um arquivo `.echo.json` externo."""
    with svc._lock:
        target_file.parent.mkdir(parents=True, exist_ok=True)
        target_file.write_text(project.model_dump_json(indent=2), encoding="utf-8")
        return target_file.resolve()


def import_project_from_json_file(
    svc: Any,
    source_file: Path,
    current_settings: Optional[AccessibilitySettings] = None,
    cleanup_if_inside_projects_dir: bool = True,
) -> Tuple[ProjectModel, Path, str]:
    """Importa um arquivo `.echo.json` para `data/echosphere.db`."""
    with svc._lock:
        try:
            raw = source_file.read_text(encoding="utf-8")
            loaded_project = ProjectModel.model_validate_json(raw)
            svc.clear_legacy_acoustic_markers(loaded_project)
        except Exception as exc:
            raise ValueError(f"Arquivo de projeto '{source_file.name}' está corrompido ou em formato inválido: {exc}")
        slug = source_file.name.replace(".echo.json", "").replace(".json", "")
        mtime = source_file.stat().st_mtime if source_file.exists() else time.time()
        saved_slug = svc.project_repo.save_project(loaded_project, slug=slug, modified_at=mtime)
        if cleanup_if_inside_projects_dir and source_file.resolve().is_relative_to(svc.projects_dir.resolve()):
            source_file.unlink(missing_ok=True)
        apply_inherited_settings(loaded_project, current_settings)

        vpath = svc._virtual_project_path(saved_slug)
        svc.current_project_path = vpath
        svc.save_last_project_pointer(loaded_project, vpath)
        spoken = f"Projeto '{loaded_project.title}' aberto com sucesso."
        return loaded_project, vpath, spoken
