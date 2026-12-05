# Role: adapter
"""Testes TDD da Wave 4 (subtask_03) — Persistência SQLite, Ciclo de Vida sem Lock+Flush, Telemetria Pós-Close e WAL RO."""

from __future__ import annotations

import gc
import inspect
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import soundfile as sf

from backend.models.project import Act, DialogueLine, ProjectModel, Scene
from backend.routes.app_state_lifecycle import AppStateLifecycleMixin
from backend.services.agent_telemetry import AgentTelemetryService
from backend.services.media_consolidator import MediaConsolidator
from backend.services.project_service import ProjectStorageService
from backend.services.telemetry_async_writer import TelemetryAsyncWriter
from backend.services.telemetry_sqlite_store import TelemetrySqliteStore
from backend.storage.project_repository import SqliteProjectRepository
from backend.storage.sqlite_connection import SqliteConnectionManager
from mcp.telemetry_server.sqlite_repository import TelemetrySqliteRepository


def _write_short_wav(path: Path, seconds: float = 0.1, sr: int = 44100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = max(1, int(sr * seconds))
    data = np.zeros((n, 2), dtype=np.float32)
    sf.write(str(path), data, sr, subtype="PCM_16")
    return path


def test_project_repository_load_project_rejects_partial_like_substrings(tmp_path: Path) -> None:
    """load_project_exact() e project_exists_exact() rejeitam substrings parciais sem LIKE, enquanto load_project() mantém fallback controlado."""
    conn_mgr = SqliteConnectionManager(tmp_path / "data" / "echosphere.db")
    repo = SqliteProjectRepository(conn_mgr)

    proj = ProjectModel(id="proj-aurora-01", title="Crônicas da Aurora Boreal")
    saved_slug = repo.save_project(proj, slug="cronicas-da-aurora-boreal")
    assert saved_slug == "cronicas-da-aurora-boreal"

    # Contratos estritamente exatos sem LIKE em load_project_exact() e project_exists_exact()
    assert repo.project_exists_exact("proj-aurora-01") is True
    assert repo.project_exists_exact("cronicas-da-aurora-boreal.echo.json") is True
    assert repo.project_exists_exact("aurora") is False

    exact_id = repo.load_project_exact("proj-aurora-01")
    assert exact_id is not None and exact_id[0].id == "proj-aurora-01"
    exact_slug = repo.load_project_exact("cronicas-da-aurora-boreal.echo.json")
    assert exact_slug is not None and exact_slug[0].id == "proj-aurora-01"
    assert repo.load_project_exact("aurora") is None
    assert repo.load_project_exact("cronicas") is None
    assert repo.load_project_exact("Boreal") is None
    assert repo.load_project_exact("a") is None

    # load_project() prioriza correspondência exata e suporta fallback natural controlado para a Paleta '/'
    by_id = repo.load_project("proj-aurora-01")
    assert by_id is not None and by_id[0].id == "proj-aurora-01"

    by_slug = repo.load_project("cronicas-da-aurora-boreal")
    assert by_slug is not None and by_slug[0].id == "proj-aurora-01"

    by_slug_upper = repo.load_project("CRONICAS-DA-AURORA-BOREAL.echo.json")
    assert by_slug_upper is not None and by_slug_upper[0].id == "proj-aurora-01"

    by_title_ci = repo.load_project("crônicas da aurora boreal")
    assert by_title_ci is not None and by_title_ci[0].id == "proj-aurora-01"

    by_partial = repo.load_project("Aurora")
    assert by_partial is not None and by_partial[0].id == "proj-aurora-01"
    assert repo.load_project("nao-existe-999") is None


def test_app_state_lifecycle_never_calls_flush_while_holding_lock(tmp_path: Path) -> None:
    """Bug 2: métodos de ciclo de vida não podem invocar _persistence_worker.flush() segurando self._lock."""

    class TrackedRLock:
        def __init__(self) -> None:
            self._inner = threading.RLock()
            self.depth = 0

        def __enter__(self) -> "TrackedRLock":
            self._inner.acquire()
            self.depth += 1
            return self

        def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            self.depth -= 1
            self._inner.release()

    class RecordingWorker:
        def __init__(self, lock: TrackedRLock) -> None:
            self._lock = lock
            self.flush_depths: List[int] = []
            self.autosaves: List[Any] = []

        def flush(self, timeout: float = 5.0) -> None:
            self.flush_depths.append(self._lock.depth)

        def schedule_autosave(self, fn: Any) -> None:
            # Em produção o worker pode rodar fora do lock principal; registra e executa.
            assert self._lock.depth == 0
            self.autosaves.append(fn)
            fn()

        def close(self) -> None:
            self.flush()

    class DummyAudio:
        def invalidate_mix_cache(self) -> None:
            return None

        def _sync_line_durations_and_prevent_overlap(self, proj: Any) -> None:
            return None

        def close(self) -> None:
            return None

    class DummyEleven:
        def hydrate_project_from_cache(self, proj: Any) -> None:
            return None

    class DummyDiag:
        def start(self, **kwargs: Any) -> None:
            return None

        def stop(self) -> None:
            return None

    tel = AgentTelemetryService(tmp_path / "ws_lifecycle")
    tel.set_enabled(False)
    real_svc = ProjectStorageService(tmp_path / "ws_lifecycle", tel)

    class DummyState(AppStateLifecycleMixin):
        def __init__(self) -> None:
            self._lock = TrackedRLock()
            self._persistence_worker = RecordingWorker(self._lock)
            self.project_service = real_svc
            self.project = ProjectModel(id="p-init", title="Inicial")
            self.current_project_path: Optional[Path] = None
            self.undo_stack: List[Dict[str, Any]] = []
            self.redo_stack: List[Dict[str, Any]] = []
            self._last_undo_coalesce = (None, 0.0)
            self.audio_engine = DummyAudio()
            self.elevenlabs = DummyEleven()
            self.telemetry = tel
            self.diag_daemon = DummyDiag()
            self.cmd_parser = None
            self.sync_calls = 0

        def _sync_undo_redo_to_sqlite(self) -> None:
            self.sync_calls += 1

        def push_undo(self, label: str) -> List[Dict[str, Any]]:
            self.undo_stack.append({"label": label, "snapshot": self.project.model_dump()})
            return []

        def rollback_last_undo(self, saved_redo: Any = None, expected_label: Optional[str] = None) -> bool:
            if self.undo_stack:
                self.undo_stack.pop()
                return True
            return False

    st = DummyState()
    try:
        proj_new, _, _ = st.create_new_project("Projeto Ciclo Sem Deadlock")
        st.save_project()
        st.auto_save(force=True, reason="TEST_FORCE")
        st.auto_save(force=False, reason="TEST_ASYNC")
        # Força um backup real para exercitar restore_backup de ponta a ponta
        real_svc.snapshot_repo.create_rotational_backup(proj_new, slug="projeto-ciclo-sem-deadlock", reason="MANUAL_SAVE")
        st.restore_backup(push_undo=True)
        st.open_project(proj_new.id)
        st.activate_imported_project(proj_new.model_copy(deep=True))

        assert len(st._persistence_worker.flush_depths) >= 6
        assert all(depth == 0 for depth in st._persistence_worker.flush_depths), (
            f"flush() foi chamado segurando self._lock: depths={st._persistence_worker.flush_depths}"
        )
        assert st._lock.depth == 0
    finally:
        tel.close()


def test_telemetry_async_writer_never_reopens_self_conn_after_close_even_with_slow_worker(tmp_path: Path) -> None:
    """Bug 3: após close() marcar _closed=True, nem get_connection() nem worker atrasado podem reabrir self._conn."""
    db_path = tmp_path / "logs" / "telemetry.db"
    store = TelemetrySqliteStore(db_path)
    store.close()

    writer = TelemetryAsyncWriter(db_path=db_path, is_test_fn=lambda: False)
    started_evt = threading.Event()
    release_evt = threading.Event()

    def _slow_op(conn: sqlite3.Connection) -> None:
        started_evt.set()
        release_evt.wait(timeout=2.0)
        conn.execute(
            "INSERT OR IGNORE INTO telemetry_sessions (session_id, started_at_ms, is_ephemeral) VALUES (?, ?, 1);",
            ("sess-slow-before-close", 1000),
        )

    def _late_op(conn: sqlite3.Connection) -> None:
        conn.execute(
            "INSERT OR IGNORE INTO telemetry_sessions (session_id, started_at_ms, is_ephemeral) VALUES (?, ?, 1);",
            ("sess-late-after-close", 2000),
        )

    try:
        writer.enqueue_write(_slow_op)
        assert started_evt.wait(timeout=2.0)

        # Enfileira uma 2ª operação que será drenada pelo worker após close() expirar no join
        writer.enqueue_write(_late_op)

        # Força join curto para simular worker ainda executando quando close() retorna
        orig_thread = writer._thread
        assert orig_thread is not None
        orig_join = orig_thread.join

        def _short_join(timeout: Optional[float] = None) -> None:
            orig_join(timeout=0.02)

        orig_thread.join = _short_join  # type: ignore[method-assign]
        writer.close()
        assert writer._closed is True
        assert writer._conn is None

        # Libera a operação lenta para que o worker continue e tente executar _late_op após close()
        release_evt.set()
        orig_join(timeout=2.0)

        # Mesmo após o worker atrasado terminar, self._conn DEVE continuar None
        assert writer._conn is None

        # Chamadas subsequentes a get_connection() ou enqueue_write() também nunca devem reatribuir self._conn
        post_conn = writer.get_connection()
        try:
            assert post_conn is not None
            assert writer._conn is None
        finally:
            post_conn.close()

        writer.enqueue_write(
            lambda c: c.execute(
                "INSERT OR IGNORE INTO telemetry_sessions (session_id, started_at_ms, is_ephemeral) VALUES (?, ?, 1);",
                ("sess-post-close-ephemeral", 3000),
            )
        )
        assert writer._conn is None
    finally:
        release_evt.set()
        writer.close()


def test_readonly_wal_connections_avoid_immutable_and_telemetry_repo_exposes_close(tmp_path: Path) -> None:
    """MediaConsolidator e TelemetrySqliteRepository usam immutable=1 só sem -wal/-shm, ?mode=ro com WAL ativo, e repo expõe close()."""
    base_dir = tmp_path / "ws_wal"
    tel = AgentTelemetryService(base_dir)
    tel.set_enabled(True)
    svc = ProjectStorageService(base_dir, tel)
    try:
        take_wav = _write_short_wav(base_dir / "assets" / "audio" / "take_vivo.wav", 0.1)
        orphan_wav = _write_short_wav(base_dir / "assets" / "audio" / "take_sobra.wav", 0.1)
        proj = ProjectModel(
            id="proj-wal-ro",
            title="WAL Concorrente",
            acts=[
                Act(
                    id="a1",
                    title="Ato 1",
                    scenes=[
                        Scene(
                            id="s1",
                            title="Cena 1",
                            lines=[DialogueLine(id="l1", speaker="ANA", text="Oi", audio_path=str(take_wav))],
                        )
                    ],
                )
            ],
        )
        svc.project_repo.save_project(proj, slug="wal-concorrente")
        tel.flag_user_bug("Bug WAL", "SCRIPT", 0, {"id": proj.id})

        # 1. Sem sidecars -wal/-shm em disco (banco em repouso), usa ?mode=ro&immutable=1 para não criar sidecars órfãos
        plain_db = tmp_path / "plain.db"
        with sqlite3.connect(str(plain_db)) as c:
            c.execute("CREATE TABLE t (x INT);")
        plain_tel_uri = TelemetrySqliteRepository._build_readonly_uri(plain_db)
        plain_media_uri = MediaConsolidator._build_readonly_uri(plain_db)
        assert plain_tel_uri.startswith("file:") and plain_tel_uri.endswith("?mode=ro&immutable=1")
        assert plain_media_uri.startswith("file:") and plain_media_uri.endswith("?mode=ro&immutable=1")

        # 2. Com escritor WAL ativo gerando sidecar -wal em disco, ambos usam ?mode=ro sem immutable=1
        db_main = base_dir / "data" / "echosphere.db"
        db_tel = base_dir / "logs" / "telemetry.db"
        orig_connect = sqlite3.connect
        seen_calls: List[Dict[str, Any]] = []

        def _spy_connect(database: Any, *args: Any, **kwargs: Any) -> Any:
            seen_calls.append({"database": str(database), "uri": kwargs.get("uri"), "timeout": kwargs.get("timeout")})
            return orig_connect(database, *args, **kwargs)

        writer_main = orig_connect(str(db_main))
        writer_tel = orig_connect(str(db_tel))
        try:
            writer_main.execute("PRAGMA wal_autocheckpoint=0;")
            writer_main.execute(
                "INSERT INTO projects (id, slug, title, modified_at, scene_count, line_count, settings_json, stems_json) "
                "VALUES ('proj-live-wal', 'live-wal', 'Projeto Live WAL', 1700000200.0, 0, 0, '{}', '{}')"
            )
            writer_main.commit()
            writer_tel.execute("PRAGMA wal_autocheckpoint=0;")
            writer_tel.execute(
                "INSERT OR IGNORE INTO telemetry_sessions (session_id, started_at_ms, is_ephemeral) VALUES ('sess-live-wal', 1700000200000, 1);"
            )
            writer_tel.commit()

            assert Path(f"{db_main}-wal").exists()
            assert Path(f"{db_tel}-wal").exists()
            tel_uri = TelemetrySqliteRepository._build_readonly_uri(db_tel)
            media_uri = MediaConsolidator._build_readonly_uri(db_main)
            assert tel_uri.startswith("file:") and tel_uri.endswith("?mode=ro")
            assert "immutable=1" not in tel_uri
            assert media_uri.startswith("file:") and media_uri.endswith("?mode=ro")
            assert "immutable=1" not in media_uri

            with TelemetrySqliteRepository(base_dir) as repo:
                sqlite3.connect = _spy_connect  # type: ignore[assignment]
                try:
                    sessions = repo.list_sessions(limit=5)
                    insp = repo.inspect_project_and_saves_readonly()
                    purge_res = MediaConsolidator(base_dir).purge_orphan_takes()
                finally:
                    sqlite3.connect = orig_connect  # type: ignore[assignment]

                assert any(s["session_id"] == "sess-live-wal" for s in sessions)
                assert insp["storage_engine"] == "SQLITE_WAL"
                assert any(p["id"] == "proj-live-wal" for p in insp["projects"])
                assert purge_res["ok"] is True and purge_res["removed_count"] == 1
                assert take_wav.exists() and not orphan_wav.exists()
                assert seen_calls and all("immutable=1" not in c["database"] for c in seen_calls)
                assert all(c["uri"] is True and c["timeout"] == 5.0 for c in seen_calls)

                # 3. TelemetrySqliteRepository expõe close() idempotente e __enter__/__exit__ fechando self._store
                assert hasattr(repo, "close") and callable(repo.close)
                repo.record_mcp_audit(
                    session_id=tel.session_id,
                    trace_id="trc-close-check",
                    tool_name="ping",
                    request_data={},
                    response_data={"ok": True},
                    latency_ms=1.0,
                )
                assert repo._store is not None
            assert repo._store is None
            repo.close()
            assert repo._store is None
        finally:
            writer_main.close()
            writer_tel.close()
    finally:
        tel.close()
        gc.collect()
