# Role: service
"""Serviço de quarentena de conflitos e ingestão segura de arquivos `.echo.json` soltos."""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path
from typing import Any, Optional

from backend.models.project import ProjectModel

logger = logging.getLogger("backend.services.project_service")


def quarantine_conflict_file(
    svc: Any,
    src_path: Path,
    reason: str,
    project_id: Optional[str] = None,
    slug: Optional[str] = None,
) -> Path:
    """Move um arquivo `.echo.json` conflitante para `_quarantine_conflicts` preservando dados."""
    quarantine_dir = svc.projects_dir / "_quarantine_conflicts"
    quarantine_dir.mkdir(parents=True, exist_ok=True)
    dest = quarantine_dir / src_path.name
    if dest.exists():
        ts_ms = int(time.time() * 1000)
        if src_path.name.endswith(".echo.json"):
            stem, suffix = src_path.name[: -len(".echo.json")], ".echo.json"
        else:
            stem, suffix = src_path.stem, src_path.suffix
        dest = quarantine_dir / f"{stem}_{ts_ms}{suffix}"
        counter = 2
        while dest.exists():
            dest = quarantine_dir / f"{stem}_{ts_ms}_{counter}{suffix}"
            counter += 1
    shutil.move(str(src_path), str(dest))
    msg = f"Conflito na ingestão de '{src_path.name}' ({reason}); arquivo movido para '{dest.name}'."
    logger.warning(msg)
    svc.telemetry.record_event({
        "category": "PROJECT_INGEST_CONFLICT",
        "source": "BACKEND",
        "active_panel": "SCRIPT",
        "cursor_ms": 0,
        "summary": msg,
        "details": {
            "source_file": src_path.name,
            "quarantine_path": str(dest),
            "reason": reason,
            "project_id": project_id,
            "slug": slug,
        },
    })
    return dest


def ingest_stray_json_projects(svc: Any) -> None:
    """Importa arquivos `.echo.json` inéditos em `projects/` preservando conflitos em quarentena."""
    if not svc.projects_dir.exists():
        return
    for p in sorted(svc.projects_dir.glob("*.echo.json")):
        if not p.is_file():
            continue
        try:
            slug_cand = p.name[: -len(".echo.json")]
            if svc.project_repo.project_exists_exact(slug=slug_cand):
                svc._quarantine_conflict_file(p, "slug já existente no banco SQLite", slug=slug_cand)
                continue
            raw = p.read_text(encoding="utf-8")
            proj = ProjectModel.model_validate_json(raw)
            svc.clear_legacy_acoustic_markers(proj)
            if proj.id == "proj-echosphere-demo" or svc.project_repo.project_exists_exact(project_id=proj.id):
                svc._quarantine_conflict_file(
                    p, "project_id já existente ou reservado", project_id=proj.id, slug=slug_cand
                )
                continue
            mtime = p.stat().st_mtime
            saved_slug = svc.project_repo.save_project(proj, slug=slug_cand, modified_at=mtime)
            verified = svc.project_repo.load_project_exact(proj.id)
            if verified is not None and verified[0].id == proj.id and saved_slug:
                p.unlink(missing_ok=True)
            else:
                msg = f"Persistência não confirmada para '{p.name}'; arquivo mantido em projects/."
                logger.warning(msg)
                svc.telemetry.record_event({
                    "category": "PROJECT_INGEST_WARNING",
                    "source": "BACKEND",
                    "active_panel": "SCRIPT",
                    "cursor_ms": 0,
                    "summary": msg,
                    "details": {"source_file": p.name, "project_id": proj.id},
                })
        except Exception as exc:
            msg = f"Falha ao ingerir arquivo solto '{p.name}': {exc}"
            logger.warning(msg)
            svc.telemetry.record_event({
                "category": "PROJECT_INGEST_WARNING",
                "source": "BACKEND",
                "active_panel": "SCRIPT",
                "cursor_ms": 0,
                "summary": msg,
                "details": {"source_file": p.name, "error": str(exc)},
            })
            continue
