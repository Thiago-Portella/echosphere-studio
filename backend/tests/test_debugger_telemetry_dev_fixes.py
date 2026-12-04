# Role: policy
"""Testes TDD (Fase 4 /debugger) para telemetria assíncrona, ponte MCP e higiene de tools/dev.py."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from pathlib import Path
from typing import List

import pytest

import tools.dev as dev_tool
from backend.services.telemetry_async_writer import TelemetryAsyncWriter
from backend.services.telemetry_sqlite_store import TelemetrySqliteStore
from backend.storage.sqlite_connection import SCHEMA_SQL
from mcp.telemetry_server.engine_bridge import StudioEngineBridge


def _make_isolated_dev_workspace(tmp_path: Path) -> Path:
    for d in ("backend", "ui_wx", "specs", "docs", "data", "logs", "assets/audio"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    for spec in dev_tool.REQUIRED_SPECS:
        (tmp_path / spec).write_text("ok", encoding="utf-8")

    db_main = tmp_path / "data" / "echosphere.db"
    with contextlib.closing(sqlite3.connect(str(db_main))) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            "INSERT INTO projects (id, slug, title, modified_at, scene_count, line_count, settings_json, stems_json) "
            "VALUES ('p1', 'proj_dev_fix', 'Proj Dev Fix', 1700000000.0, 1, 1, '{}', '{}')"
        )
        conn.execute("INSERT INTO acts (id, project_id, position, title) VALUES ('a1', 'p1', 0, 'Ato 1')")
        conn.execute("INSERT INTO scenes (id, project_id, act_id, position, title) VALUES ('sc1', 'p1', 'a1', 0, 'Cena 1')")
        conn.execute(
            "INSERT INTO dialogue_lines (id, project_id, scene_id, position, speaker, text, audio_path) "
            "VALUES ('ln1', 'p1', 'sc1', 0, 'NARRADOR', 'Oi', 'assets/audio/take_keep.wav')"
        )
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")

    store = TelemetrySqliteStore(tmp_path / "logs" / "telemetry.db")
    store.close()
    return tmp_path


def test_async_writer_enqueue_after_close_does_not_leak_persistent_connection(tmp_path: Path) -> None:
    db_path = tmp_path / "logs" / "telemetry.db"
    writer = TelemetryAsyncWriter(db_path=db_path, is_test_fn=lambda: False)
    writer.enqueue_write(lambda conn: conn.execute("CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY, val TEXT)"))
    writer.enqueue_write(lambda conn: conn.execute("INSERT INTO items (val) VALUES ('before_close')"))
    writer.flush()
    writer.close()

    assert writer._conn is None

    # Escrita tardia após close() em modo não-teste não pode reabrir nem vazar self._conn.
    writer.enqueue_write(lambda conn: conn.execute("INSERT INTO items (val) VALUES ('after_close')"))
    assert writer._conn is None

    wal_path = Path(f"{db_path}-wal")
    if wal_path.exists():
        # Sidecar não pode estar travado por conexão persistente vazada.
        wal_path.unlink()
    assert not wal_path.exists()


def test_studio_engine_bridge_close_releases_fallback_telemetry_service(tmp_path: Path) -> None:
    bridge = StudioEngineBridge(tmp_path, ipc_port=8797)
    assert hasattr(bridge, "close") and callable(bridge.close)

    res = bridge.inject_input_and_await_trace("space", panel="SCRIPT", trace_id="t-close-1")
    assert res["ok"] is True
    assert bridge._fallback_service is not None

    db_path = bridge._fallback_service.db_path
    bridge.close()

    assert bridge._fallback_service is None
    assert bridge._offline_engine is None
    assert bridge._offline_parser is None

    # Após close(), nenhum handle SQLite permanece aberto sobre o banco de telemetria.
    wal_path = Path(f"{db_path}-wal")
    shm_path = Path(f"{db_path}-shm")
    for sidecar in (wal_path, shm_path):
        if sidecar.exists():
            sidecar.unlink()
    assert not wal_path.exists()
    assert not shm_path.exists()


def test_studio_engine_bridge_context_manager_closes_cleanly(tmp_path: Path) -> None:
    with StudioEngineBridge(tmp_path, ipc_port=8798) as bridge:
        svc = bridge._get_fallback_service()
        assert svc is not None
    assert bridge._fallback_service is None


def test_dev_run_all_tests_checkpoints_wal_and_cleans_0b_sidecars_for_doctor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _make_isolated_dev_workspace(tmp_path)
    tests_dir = ws / "backend" / "tests"
    tests_dir.mkdir(parents=True, exist_ok=True)
    (tests_dir / "test_dummy_noop.py").write_text("def test_noop():\n    assert True\n", encoding="utf-8")

    monkeypatch.setattr(dev_tool, "ROOT_DIR", ws)

    class _FakeProc:
        def wait(self) -> int:
            # Simula efeito colateral de um shard de teste deixando WAL 0B/não-checkpointado e sidecars.
            for rel in ("data/echosphere.db", "logs/telemetry.db"):
                db_p = ws / rel
                with contextlib.closing(sqlite3.connect(str(db_p))) as conn:
                    conn.execute("PRAGMA journal_mode=WAL;")
                    conn.execute("CREATE TABLE IF NOT EXISTS _tmp_ping (x INTEGER)")
                    conn.execute("INSERT INTO _tmp_ping (x) VALUES (1)")
                    conn.commit()
                Path(f"{db_p}-wal").write_bytes(b"")
                Path(f"{db_p}-shm").write_bytes(b"")
            return 0

    monkeypatch.setattr(dev_tool.subprocess, "Popen", lambda *a, **kw: _FakeProc())

    rc = dev_tool.run_all_tests()
    assert rc == 0
    assert dev_tool.check_doctor(fix=False) == []


def test_dev_cleanup_post_test_orphan_audio_removes_dummy_sfx_and_purges_trash(tmp_path: Path) -> None:
    ws = _make_isolated_dev_workspace(tmp_path)
    audio_dir = ws / "assets" / "audio"
    (audio_dir / "take_keep.wav").write_bytes(b"RIFFkeep")
    (audio_dir / "dummy_sfx.wav").write_bytes(b"RIFFdummy")
    (audio_dir / "take_orphan_temp.wav").write_bytes(b"RIFForphan")

    trash_dir = audio_dir / "_trash_orphans" / "dev_check_runner"
    trash_dir.mkdir(parents=True, exist_ok=True)
    (trash_dir / "old_residual.wav").write_bytes(b"RIFFold")

    moved: List[str] = dev_tool.cleanup_post_test_orphan_audio(ws, purge_trash=True)
    assert "dummy_sfx.wav" in moved
    assert "take_orphan_temp.wav" in moved
    assert (audio_dir / "take_keep.wav").exists()
    assert not (audio_dir / "dummy_sfx.wav").exists()
    assert not (audio_dir / "take_orphan_temp.wav").exists()
    assert not trash_dir.exists()
