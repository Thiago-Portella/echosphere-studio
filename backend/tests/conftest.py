from __future__ import annotations

import copy
import os
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Generator, Iterator, Optional, Set, Tuple
import pytest
import soundfile as sf

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
_OWNED_AUDIO_FILES: Set[str] = set()
_ORIG_SF_WRITE = sf.write
_ORIG_SHUTIL_COPY2 = shutil.copy2
_ORIG_PATH_GLOB = Path.glob


def _tracked_sf_write(file: Any, data: Any, samplerate: int, *args: Any, **kwargs: Any) -> Any:
    try:
        _OWNED_AUDIO_FILES.add(Path(str(file)).name.lower())
    except Exception:
        pass
    return _ORIG_SF_WRITE(file, data, samplerate, *args, **kwargs)


def _tracked_copy2(src: Any, dst: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        _OWNED_AUDIO_FILES.add(Path(str(dst)).name.lower())
    except Exception:
        pass
    return _ORIG_SHUTIL_COPY2(src, dst, *args, **kwargs)


def _isolated_path_glob(self: Path, pattern: str, **kwargs: Any) -> Iterator[Path]:
    it = _ORIG_PATH_GLOB(self, pattern, **kwargs)
    if not _WORKER_ID:
        yield from it
        return
    try:
        is_audio_dir = self.resolve() == (ROOT_DIR / "assets" / "audio").resolve()
    except Exception:
        is_audio_dir = False
    for item in it:
        if is_audio_dir and (item.name.startswith("take_") or item.name.startswith("import_") or item.name.startswith("test_")):
            if item.name.lower() not in _OWNED_AUDIO_FILES:
                continue
        yield item


sf.write = _tracked_sf_write  # type: ignore[assignment]
shutil.copy2 = _tracked_copy2  # type: ignore[assignment]
Path.glob = _isolated_path_glob  # type: ignore[assignment]
if str(ROOT_DIR) in sys.path:
    sys.path.remove(str(ROOT_DIR))
sys.path.insert(0, str(ROOT_DIR))
for _mod_name in list(sys.modules.keys()):
    if _mod_name == "mcp" or _mod_name.startswith("mcp."):
        _mod_obj = sys.modules.get(_mod_name)
        _mod_file = getattr(_mod_obj, "__file__", "") or ""
        if _mod_file and str(ROOT_DIR).lower() not in _mod_file.lower():
            sys.modules.pop(_mod_name, None)

_ORIG_WORKER_DB_ENV = os.environ.get("ECHOSPHERE_WORKER_DB_PATH")
_ORIG_TEST_TEL_ENV = os.environ.get("ECHOSPHERE_TEST_TELEMETRY_DB")
_WORKER_ID = os.environ.get("ECHOSPHERE_TEST_WORKER", "").strip()
_WORKER_TMP_DIR: Optional[Path] = None
_TEST_TEL_TMP_DIR: Optional[Path] = None
if _WORKER_ID:
    import sqlite3
    _WORKER_TMP_DIR = Path(tempfile.mkdtemp(prefix=f"echo_worker_{_WORKER_ID}_"))
    _src_db = ROOT_DIR / "data" / "echosphere.db"
    _dst_db = _WORKER_TMP_DIR / "echosphere.db"
    if _src_db.exists():
        _src_conn = sqlite3.connect(f"file:{_src_db.resolve().as_posix()}?mode=ro", uri=True, timeout=15.0)
        _dst_conn = sqlite3.connect(str(_dst_db), timeout=15.0)
        try:
            _src_conn.backup(_dst_conn)
        finally:
            _dst_conn.close()
            _src_conn.close()
    os.environ["ECHOSPHERE_WORKER_DB_PATH"] = str(_dst_db)
else:
    _TEST_TEL_TMP_DIR = Path(tempfile.mkdtemp(prefix="echo_test_tel_"))

_w_tel_db = (_WORKER_TMP_DIR or _TEST_TEL_TMP_DIR) / "telemetry.db"  # type: ignore[operator]
if not os.environ.get("ECHOSPHERE_TEST_TELEMETRY_DB"):
    os.environ["ECHOSPHERE_TEST_TELEMETRY_DB"] = str(_w_tel_db)

os.environ.setdefault("ECHOSPHERE_SKIP_BOOT_WARMUP", "1")
try:
    from backend.main import state
finally:
    os.environ.pop("ECHOSPHERE_SKIP_BOOT_WARMUP", None)
from backend.models.project import ProjectModel
from backend.storage import (
    SqliteAppKvRepository,
    SqliteConnectionManager,
    SqliteProjectRepository,
    SqliteSnapshotRepository,
)

state.audio_engine._headless_test_stream_disabled = True
if getattr(state.audio_engine, "_stream", None) is not None:
    try:
        state.audio_engine._stream.stop()
        state.audio_engine._stream.close()
    except Exception:
        pass
    state.audio_engine._stream = None

PROJECTS_DIR = ROOT_DIR / "projects"
CANONICAL_SLUGS = {
    "a-ultima-frequencia-da-floresta",
    "conto-do-vento",
    "epopeia-das-sombras-final",
    "o-cuidado-coletivo",
    "roteiro-cuidado",
    "testando-voz",
    "zine-trabalho",
}
CANONICAL_PROJECTS = {f"{s}.echo.json" for s in CANONICAL_SLUGS}

AUDIO_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "audio"

# Snapshot inicial em memória (ProjectModel JSON + modified_at original) de todos os projetos reais no SQLite
USER_SQLITE_SNAPSHOTS: Dict[str, Tuple[str, float]] = {}
for _meta in state.project_service.project_repo.list_projects_metadata():
    _slug = str(_meta["slug"])
    if _slug not in CANONICAL_SLUGS or str(_meta["id"]) == "proj-echosphere-demo":
        state.project_service.project_repo.delete_project(str(_meta["id"]))
        continue
    _loaded = state.project_service.project_repo.load_project(str(_meta["id"]))
    if _loaded is not None:
        USER_SQLITE_SNAPSHOTS[_slug] = (_loaded[0].model_dump_json(), float(_meta["modified_at"]))

USER_PROJECT_SNAPSHOTS: Dict[str, Tuple[str, float]] = {
    f"{slug}.echo.json": val for slug, val in USER_SQLITE_SNAPSHOTS.items()
}

_ORIG_VOICE_FAVORITES_CFG = state.project_service.kv_repo.get_config("voice_favorites_v1", default=None)
_CLEAN_DEMO_PROJECT_TEMPLATE: Optional[ProjectModel] = None
_CLEAN_DEMO_JSON: Optional[str] = None


def _ensure_clean_demo_template() -> str:
    global _CLEAN_DEMO_PROJECT_TEMPLATE, _CLEAN_DEMO_JSON
    if _CLEAN_DEMO_JSON is None:
        state.open_project("proj-echosphere-demo")
        _CLEAN_DEMO_PROJECT_TEMPLATE = copy.deepcopy(state.project)
        _CLEAN_DEMO_JSON = _CLEAN_DEMO_PROJECT_TEMPLATE.model_dump_json()
    return _CLEAN_DEMO_JSON


def restore_user_projects() -> None:
    """Restaura projetos canônicos do usuário no banco SQLite apenas quando houve alteração real."""
    repo = state.project_service.project_repo
    current_rows = repo.list_projects_metadata()
    current_by_slug = {str(r["slug"]): r for r in current_rows}
    for row in current_rows:
        slug = str(row["slug"])
        if slug not in CANONICAL_SLUGS and slug not in USER_SQLITE_SNAPSHOTS:
            repo.delete_project(str(row["id"]))

    for slug, (raw_json, orig_mtime) in USER_SQLITE_SNAPSHOTS.items():
        cur_row = current_by_slug.get(slug)
        if cur_row is not None and abs(float(cur_row["modified_at"]) - orig_mtime) < 1e-4:
            continue
        try:
            proj = ProjectModel.model_validate_json(raw_json)
            repo.save_project(proj, slug=slug, modified_at=orig_mtime)
        except Exception:
            pass

    if state.undo_stack or state.redo_stack:
        try:
            with state.project_service.conn_mgr.connection() as conn:
                conn.execute("DELETE FROM project_snapshots WHERE kind IN ('UNDO', 'REDO')")
        except Exception:
            pass


def restore_last_project_pointer_to_latest() -> None:
    """Garante que o ponteiro last_project no SQLite aponte sempre para o último projeto real editado."""
    try:
        recent = state.project_service.find_most_recent_saved_project()
        if recent is not None:
            proj, proj_path = recent
            state.project_service.save_last_project_pointer(proj, proj_path)
    except Exception:
        pass


def perform_disk_hygiene(clear_shared_audio: bool = True) -> None:
    """Limpa arquivos temporários, projetos de teste no SQLite e restaura o estado canônico."""
    if not _WORKER_ID and PROJECTS_DIR.exists():
        for p in PROJECTS_DIR.glob("*.echo.json"):
            if p.name not in CANONICAL_PROJECTS:
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass
    restore_user_projects()

    if clear_shared_audio and AUDIO_DIR.exists():
        for f in AUDIO_DIR.glob("*.wav"):
            if f.name.startswith("take_") or f.name.startswith("import_"):
                try:
                    f.unlink(missing_ok=True)
                    _OWNED_AUDIO_FILES.discard(f.name.lower())
                except Exception:
                    pass

    try:
        if _ORIG_VOICE_FAVORITES_CFG is not None:
            state.project_service.kv_repo.set_config("voice_favorites_v1", _ORIG_VOICE_FAVORITES_CFG)
        else:
            state.project_service.kv_repo.delete_config("voice_favorites_v1")
    except Exception:
        pass
    restore_last_project_pointer_to_latest()


def _fast_reset_demo_in_memory() -> None:
    """Restaura instantaneamente o projeto demo em memória (< 1ms) sem regerar WAVs no disco."""
    raw_json = _ensure_clean_demo_template()
    if _demo_project_has_missing_take():
        state.open_project("proj-echosphere-demo")
        return
    state.project = ProjectModel.model_validate_json(raw_json)
    state.current_project_path = None
    state.project_service.current_project_path = None
    state.undo_stack.clear()
    state.redo_stack.clear()
    state.audio_engine.invalidate_mix_cache()


@pytest.fixture(scope="session", autouse=True)
def ensure_session_hygiene() -> Generator[None, None, None]:
    """Garante estado limpo antes e depois da sessão completa de testes."""
    _ensure_clean_demo_template()
    perform_disk_hygiene()
    try:
        yield
    finally:
        sf.write = _ORIG_SF_WRITE  # type: ignore[assignment]
        shutil.copy2 = _ORIG_SHUTIL_COPY2  # type: ignore[assignment]
        Path.glob = _ORIG_PATH_GLOB  # type: ignore[assignment]
        if _ORIG_WORKER_DB_ENV is None:
            os.environ.pop("ECHOSPHERE_WORKER_DB_PATH", None)
        else:
            os.environ["ECHOSPHERE_WORKER_DB_PATH"] = _ORIG_WORKER_DB_ENV
        if _ORIG_TEST_TEL_ENV is None:
            os.environ.pop("ECHOSPHERE_TEST_TELEMETRY_DB", None)
        else:
            os.environ["ECHOSPHERE_TEST_TELEMETRY_DB"] = _ORIG_TEST_TEL_ENV
        try:
            state.diag_daemon.stop()
        except Exception:
            pass
        try:
            state.telemetry.close()
        except Exception:
            pass
        if _WORKER_TMP_DIR is not None:
            shutil.rmtree(_WORKER_TMP_DIR, ignore_errors=True)
        else:
            try:
                _fast_reset_demo_in_memory()
            except Exception:
                pass
            perform_disk_hygiene()
            _live_db = ROOT_DIR / "data" / "echosphere.db"
            if _live_db.exists():
                import contextlib, sqlite3
                with contextlib.closing(sqlite3.connect(str(_live_db), timeout=5.0)) as _c:
                    _c.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        if _TEST_TEL_TMP_DIR is not None:
            shutil.rmtree(_TEST_TEL_TMP_DIR, ignore_errors=True)


def _demo_project_has_missing_take() -> bool:
    try:
        if _CLEAN_DEMO_PROJECT_TEMPLATE is None:
            return True
        for act in _CLEAN_DEMO_PROJECT_TEMPLATE.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.audio_path and not Path(ln.audio_path).exists():
                        return True
    except Exception:
        return True
    return False


@pytest.fixture(autouse=True)
def ensure_test_hygiene(request: pytest.FixtureRequest) -> Generator[None, None, None]:
    """Garante higiene incremental do banco SQLite e reseta o projeto demo em memória rapidamente."""
    try:
        perform_disk_hygiene(clear_shared_audio=True)
        _fast_reset_demo_in_memory()
        yield
    finally:
        perform_disk_hygiene(clear_shared_audio=True)
        try:
            _fast_reset_demo_in_memory()
        except Exception:
            pass
