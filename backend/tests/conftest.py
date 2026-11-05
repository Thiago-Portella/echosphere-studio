from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Generator, Tuple
import pytest

from backend.main import state

PROJECTS_DIR = Path(__file__).resolve().parent.parent.parent / "projects"
CANONICAL_PROJECTS = {
    "a-ultima-frequencia-da-floresta.echo.json",
    "conto-do-vento.echo.json",
    "epopeia-das-sombras-final.echo.json",
    "o-cuidado-coletivo.echo.json",
    "testando-voz.echo.json",
    "zine-trabalho.echo.json",
}

AUDIO_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "audio"
FLORESTA_PATH = PROJECTS_DIR / "a-ultima-frequencia-da-floresta.echo.json"
CANONICAL_FLORESTA_BACKUP = FLORESTA_PATH.read_text(encoding="utf-8") if FLORESTA_PATH.exists() else None
LAST_PROJECT_FILE = Path(__file__).resolve().parent.parent.parent / "data" / "last_project.json"

# Snapshot byte-a-byte (incluindo atime/mtime originais) de TODOS os projetos reais do usuário
# existentes antes da sessão de testes. Preservar o mtime original garante que a ordem de
# "último projeto editado" jamais seja alterada pelos testes.
USER_PROJECT_SNAPSHOTS: dict[str, Tuple[bytes, float, float]] = {}
if PROJECTS_DIR.exists():
    for _p in PROJECTS_DIR.glob("*.echo.json"):
        try:
            _st = _p.stat()
            USER_PROJECT_SNAPSHOTS[_p.name] = (_p.read_bytes(), _st.st_atime, _st.st_mtime)
        except Exception:
            pass


def restore_user_projects() -> None:
    """Restaura projetos do usuário apagados ou modificados (auto_save) durante os testes, preservando mtime original."""
    for name, (content, atime, mtime) in USER_PROJECT_SNAPSHOTS.items():
        target = PROJECTS_DIR / name
        try:
            if not target.exists() or target.read_bytes() != content:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content)
            os.utime(target, (atime, mtime))
        except Exception:
            pass


def restore_last_project_pointer_to_latest() -> None:
    """Garante que data/last_project.json aponte sempre para o último projeto real editado em projects/."""
    try:
        recent = state.project_service.find_most_recent_saved_project()
        if recent is not None:
            proj, proj_path = recent
            state.project_service.save_last_project_pointer(proj, proj_path)
    except Exception:
        pass


def perform_disk_hygiene() -> None:
    """Removes non-canonical project files, temporary audio takes, and restores canonical state."""
    # 1. Restore canonical floresta content if modified by auto_save during test
    if CANONICAL_FLORESTA_BACKUP and FLORESTA_PATH.exists():
        try:
            if FLORESTA_PATH.read_text(encoding="utf-8") != CANONICAL_FLORESTA_BACKUP:
                FLORESTA_PATH.write_text(CANONICAL_FLORESTA_BACKUP, encoding="utf-8")
        except Exception:
            pass

    # 2. Cleanup any non-canonical project files created during tests in projects/
    #    (projetos reais do usuário presentes no snapshot pré-sessão nunca são apagados)
    if PROJECTS_DIR.exists():
        for p in PROJECTS_DIR.glob("*.echo.json"):
            if p.name not in CANONICAL_PROJECTS and p.name not in USER_PROJECT_SNAPSHOTS:
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass
    restore_user_projects()

    # 3. Clean any temporary audio takes created during tests in assets/audio/
    if AUDIO_DIR.exists():
        for f in AUDIO_DIR.glob("*.wav"):
            if f.name.startswith("take_") or f.name.startswith("import_"):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass

    # 4. Ensure data/last_project.json points to the most recently edited user project
    restore_last_project_pointer_to_latest()


@pytest.fixture(scope="session", autouse=True)
def ensure_session_hygiene() -> Generator[None, None, None]:
    """Universal session-level fixture: guarantees clean state before tests and 100% disk hygiene after tests."""
    perform_disk_hygiene()
    try:
        yield
    finally:
        try:
            state.open_project("proj-echosphere-demo")
        except Exception:
            pass
        perform_disk_hygiene()


def _demo_project_has_missing_take() -> bool:
    try:
        for act in state.project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.audio_path and not Path(ln.audio_path).exists():
                        return True
    except Exception:
        return True
    return False


@pytest.fixture(autouse=True)
def ensure_test_hygiene() -> Generator[None, None, None]:
    """Guarantees clean disk state and resets demo project in memory before/after every test."""
    try:
        perform_disk_hygiene()
        if (
            state.project.id != "proj-echosphere-demo"
            or state.current_project_path is not None
            or _demo_project_has_missing_take()
        ):
            state.open_project("proj-echosphere-demo")
            restore_last_project_pointer_to_latest()
        yield
    finally:
        perform_disk_hygiene()
        try:
            if (
                state.project.id != "proj-echosphere-demo"
                or state.current_project_path is not None
                or _demo_project_has_missing_take()
            ):
                state.open_project("proj-echosphere-demo")
                restore_last_project_pointer_to_latest()
        except Exception:
            pass



