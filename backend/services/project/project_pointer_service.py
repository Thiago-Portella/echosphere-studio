# Role: service
"""Serviço de gerenciamento de ponteiro do último projeto e restauração de sessão."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from backend.models.project import ProjectModel


def save_last_project_pointer(
    svc: Any,
    project: ProjectModel,
    file_path: Optional[Path] = None,
) -> None:
    """Atualiza o ponteiro `last_project` no cofre de configuração SQLite."""
    with svc._lock:
        if file_path is None or project.id == "proj-echosphere-demo":
            existing = svc.load_last_project_pointer()
            if (
                existing
                and isinstance(existing.get("project_id"), str)
                and existing["project_id"] != "proj-echosphere-demo"
            ):
                loaded = svc.project_repo.load_project_exact(existing["project_id"])
                if loaded is not None:
                    return
            recent = svc.find_most_recent_saved_project()
            if recent is not None:
                project, file_path = recent

        rel_path = None
        slug = None
        if file_path:
            slug = file_path.name.replace(".echo.json", "")
            try:
                rel_path = str(file_path.relative_to(svc.base_dir)).replace("\\", "/")
            except ValueError:
                rel_path = f"projects/{slug}.echo.json"

        svc.kv_repo.set_config(
            "last_project",
            {
                "project_id": project.id,
                "project_title": project.title,
                "project_slug": slug,
                "project_file": rel_path,
                "updated_at": int(time.time()),
            },
        )


def load_last_project_pointer(svc: Any) -> Optional[Dict[str, Any]]:
    """Lê o ponteiro do último projeto migrando o arquivo legado caso ainda exista."""
    with svc._lock:
        if svc.last_project_file.exists():
            svc.migrator._migrate_configs_and_drafts(cleanup=True)
        return svc.kv_repo.get_config("last_project")


def find_most_recent_saved_project(svc: Any) -> Optional[Tuple[ProjectModel, Path]]:
    """Localiza o projeto salvo mais recentemente no banco SQLite."""
    with svc._lock:
        svc._ingest_stray_json_projects()
        res = svc.project_repo.get_most_recent_project()
        if res is None:
            return None
        proj, slug, _ = res
        svc.clear_legacy_acoustic_markers(proj)
        return proj, svc._virtual_project_path(slug)


def restore_last_project(svc: Any) -> Tuple[ProjectModel, Optional[Path]]:
    """Restaura o último projeto válido na inicialização ou recorre à história demo."""
    with svc._lock:
        svc._ingest_stray_json_projects()
        pointer = svc.load_last_project_pointer()
        if pointer and isinstance(pointer, dict):
            target = (
                pointer.get("project_slug")
                or pointer.get("project_id")
                or pointer.get("project_file")
            )
            if isinstance(target, str) and target.strip() and pointer.get("project_id") != "proj-echosphere-demo":
                loaded = svc.project_repo.load_project_exact(target.strip())
                if loaded is not None and loaded[0].id != "proj-echosphere-demo":
                    proj, slug = loaded
                    svc.clear_legacy_acoustic_markers(proj)
                    vpath = svc._virtual_project_path(slug)
                    svc.current_project_path = vpath
                    return proj, vpath

        recent = svc.find_most_recent_saved_project()
        if recent is not None:
            proj, vpath = recent
            svc.current_project_path = vpath
            svc.save_last_project_pointer(proj, vpath)
            return proj, vpath

        demo = svc.demo_gen.ensure_demo_assets_and_project()
        svc.current_project_path = None
        svc.save_last_project_pointer(demo, None)
        return demo, None
