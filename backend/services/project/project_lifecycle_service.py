# Role: service
"""Serviço de ciclo de vida de projetos: criação, salvamento, abertura e listagem."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.models.project import AccessibilitySettings, ProjectModel
from backend.services.project.autosave_config_policy import (
    apply_inherited_settings,
    build_initial_project_model,
    build_project_list_items,
    is_demo_project_target,
)
from backend.storage import slugify_project_title

logger = logging.getLogger("backend.services.project_service")


def create_new_project(
    svc: Any,
    title: str,
    current_settings: Optional[AccessibilitySettings] = None,
) -> Tuple[ProjectModel, Path, str]:
    """Cria e persiste um novo projeto com cena, fala e barramento de stems padrão."""
    clean_title = title.strip() or "Novo Projeto"
    with svc._lock:
        svc._ingest_stray_json_projects()
        slug = svc.project_repo.allocate_unique_slug(clean_title)
        vpath = svc._virtual_project_path(slug)
        proj_id = f"proj-{slug}"
        project = build_initial_project_model(proj_id, clean_title, current_settings)

        svc.project_repo.save_project(project, slug=slug)
        svc.current_project_path = vpath
        svc.save_last_project_pointer(project, vpath)
        svc._create_rotational_backup(project, vpath, reason="PROJECT_CREATED")

    spoken = f"Novo projeto '{clean_title}' criado. Cena 1, Fala 1 pronta para edição."
    svc.telemetry.record_event({
        "category": "PROJECT_CREATED", "source": "BACKEND", "active_panel": "SCRIPT",
        "cursor_ms": 0, "summary": spoken,
        "details": {"project_id": proj_id, "title": clean_title, "filename": vpath.name, "file_path": str(vpath)},
    })
    return project, vpath, spoken


def save_project(
    svc: Any,
    project: ProjectModel,
    target_title: Optional[str] = None,
    is_auto_save: bool = False,
    reason: str = "MANUAL_SAVE",
    target_path: Optional[Path] = None,
) -> Tuple[Path, str]:
    """Persiste o projeto no SQLite, migrando pilhas de Undo/Redo e preservando `modified_at` em `CURSOR_SYNC`."""
    with svc._lock:
        old_id = project.id
        explicit_path = target_path
        active_switched = explicit_path is not None and svc.current_project_path != explicit_path
        if target_title and target_title.strip():
            project.title = target_title.strip()
            new_slug = svc.project_repo.allocate_unique_slug(
                project.title, exclude_project_id=None if project.id == "proj-echosphere-demo" else project.id
            )
            if project.id == "proj-echosphere-demo":
                project.id = f"proj-{new_slug}"
            svc.current_project_path = svc._virtual_project_path(new_slug)
        elif explicit_path is not None:
            new_slug = explicit_path.name.replace(".echo.json", "")
        elif svc.current_project_path is None:
            new_slug = svc.project_repo.allocate_unique_slug(
                project.title, exclude_project_id=None if project.id == "proj-echosphere-demo" else project.id
            )
            if project.id == "proj-echosphere-demo":
                project.id = f"proj-{new_slug}"
            svc.current_project_path = svc._virtual_project_path(new_slug)
        else:
            new_slug = svc.current_project_path.name.replace(".echo.json", "")

        if old_id == "proj-echosphere-demo" and project.id != "proj-echosphere-demo":
            try:
                u_stack, r_stack = svc.snapshot_repo.load_undo_redo_stacks(old_id)
                if u_stack or r_stack:
                    svc.snapshot_repo.save_undo_redo_stacks(project.id, u_stack, r_stack, slug=new_slug)
            except Exception as exc:
                logger.warning("Falha ao migrar pilhas Undo/Redo de '%s' para '%s': %s", old_id, project.id, exc)

        custom_mtime = None
        if reason == "CURSOR_SYNC":
            with svc.conn_mgr.connection() as conn:
                row = conn.execute(
                    "SELECT modified_at FROM projects WHERE id = ? OR slug = ?", (project.id, new_slug)
                ).fetchone()
                if row is not None and row["modified_at"] is not None:
                    custom_mtime = float(row["modified_at"])

        saved_slug = svc.project_repo.save_project(project, slug=new_slug, modified_at=custom_mtime)
        resolved_path = svc._virtual_project_path(saved_slug)
        # Se o projeto ativo mudou antes do auto-save atrasado executar, preserva o ponteiro do projeto atual.
        if not active_switched:
            svc.current_project_path = resolved_path
            svc.save_last_project_pointer(project, resolved_path)

        if is_auto_save:
            svc.last_auto_save_at = time.time()
            svc.auto_save_count += 1
        if reason != "CURSOR_SYNC":
            svc._create_rotational_backup(project, resolved_path, reason="AUTO_SAVE" if is_auto_save else reason)

    spoken = f"Projeto '{project.title}' auto-salvo." if is_auto_save else f"Projeto '{project.title}' salvo com sucesso."
    svc.telemetry.record_event({
        "category": "PROJECT_SAVED", "source": "BACKEND", "active_panel": "SCRIPT",
        "cursor_ms": project.cursor_ms, "summary": spoken,
        "details": {
            "project_id": project.id, "title": project.title, "filename": resolved_path.name,
            "file_path": str(resolved_path), "auto_save": is_auto_save, "reason": reason,
        },
    })
    return resolved_path, spoken


def auto_save(
    svc: Any,
    project: ProjectModel,
    force: bool = False,
    reason: str = "STATE_MUTATION",
    target_path: Optional[Path] = None,
) -> Optional[Path]:
    """Executa salvamento automático respeitando a configuração ativa e proteção da história demo."""
    if not force and not getattr(project.settings, "auto_save_enabled", True):
        return None
    if target_path is None and svc.current_project_path is None and project.id == "proj-echosphere-demo":
        return None
    if target_path is not None:
        path, _ = save_project(svc, project, is_auto_save=True, reason=reason, target_path=target_path)
    else:
        path, _ = svc.save_project(project, is_auto_save=True, reason=reason)
    return path


def list_projects(svc: Any, active_project_id: Optional[str] = None) -> List[Dict[str, Any]]:
    """Lista os projetos persistidos no SQLite mais a entrada da história demo."""
    with svc._lock:
        svc._ingest_stray_json_projects()
        curr_slug = svc.current_project_path.name.replace(".echo.json", "") if svc.current_project_path else None
        items = build_project_list_items(
            metadata_rows=svc.project_repo.list_projects_metadata(),
            curr_slug=curr_slug,
            active_project_id=active_project_id,
            has_current_project_path=svc.current_project_path is not None,
        )
        svc.telemetry.record_event({
            "category": "PROJECT_LISTED", "source": "BACKEND", "active_panel": "COMMAND_PALETTE",
            "cursor_ms": 0, "summary": f"{len(items)} projetos listados", "details": {"count": len(items)},
        })
        return items


def open_project(
    svc: Any,
    target: str,
    current_settings: Optional[AccessibilitySettings] = None,
) -> Tuple[ProjectModel, Optional[Path], str]:
    """Abre um projeto pelo slug/ID, importa arquivo explícito `.echo.json` ou carrega a demo."""
    with svc._lock:
        svc._ingest_stray_json_projects()
        target_clean = (target or "").strip()
        low = target_clean.lower()
        is_explicit_file = target_clean.endswith(".echo.json") or "/" in target_clean or "\\" in target_clean

        if is_explicit_file:
            ext_path = Path(target_clean) if Path(target_clean).is_absolute() else (svc.projects_dir / target_clean)
            if ext_path.exists() and ext_path.is_file():
                return svc.import_project_from_json_file(ext_path, current_settings=current_settings)

        if is_demo_project_target(target_clean, slugify_project_title(target_clean), is_explicit_file):
            return svc._open_builtin_demo(current_settings)

        loaded = svc.project_repo.load_project(target_clean)
        if loaded is None:
            if low == "demo" or any(k in low for k in ("taverna", "corvo", "misterio", "mistério")):
                return svc._open_builtin_demo(current_settings)
            raise FileNotFoundError(f"Projeto '{target_clean}' não encontrado.")

        loaded_project, slug = loaded
        svc.clear_legacy_acoustic_markers(loaded_project)
        apply_inherited_settings(loaded_project, current_settings)

        vpath = svc._virtual_project_path(slug)
        svc.current_project_path = vpath
        svc.save_last_project_pointer(loaded_project, vpath)
        svc._prune_orphan_backups()

        spoken = f"Projeto '{loaded_project.title}' aberto com sucesso."
        svc.telemetry.record_event({
            "category": "PROJECT_OPENED", "source": "BACKEND", "active_panel": "SCRIPT",
            "cursor_ms": 0, "summary": spoken,
            "details": {"project_id": loaded_project.id, "title": loaded_project.title, "filename": vpath.name, "file_path": str(vpath)},
        })
        return loaded_project, vpath, spoken


def open_builtin_demo(
    svc: Any,
    current_settings: Optional[AccessibilitySettings] = None,
) -> Tuple[ProjectModel, None, str]:
    """Carrega a história demo em memória sem vincular caminho em disco."""
    demo = svc.demo_gen.ensure_demo_assets_and_project()
    if current_settings:
        demo.settings = current_settings.model_copy()
    svc.current_project_path = None
    svc.save_last_project_pointer(demo, None)
    spoken = f"Projeto '{demo.title}' aberto com sucesso."
    svc.telemetry.record_event({
        "category": "PROJECT_OPENED", "source": "BACKEND", "active_panel": "SCRIPT",
        "cursor_ms": 0, "summary": spoken, "details": {"project_id": demo.id, "title": demo.title, "filename": "demo"},
    })
    return demo, None, spoken
