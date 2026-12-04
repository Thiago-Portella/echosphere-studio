"""Testes TDD (Rodada 2 - R2-D) para falhas na camada backend/storage/."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from typing import List

import pytest

from backend.storage import async_persistence_worker as apw
from backend.storage.async_persistence_worker import AsyncPersistenceWorker
from backend.storage.sqlite_connection import SqliteConnectionManager


def test_bug15_schedule_undo_immediate_preserves_fifo_order(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bug 15a: schedule_undo_op(..., immediate=True) deve drenar fila pendente em ordem FIFO antes da nova op."""
    monkeypatch.setattr(apw, "_is_test_runtime", lambda: False)
    worker = AsyncPersistenceWorker(debounce_sec=1.5)
    executed: List[str] = []

    try:
        worker.schedule_undo_op(lambda: executed.append("op-1"), immediate=False)
        worker.schedule_undo_op(lambda: executed.append("op-2"), immediate=False)
        worker.schedule_undo_op(lambda: executed.append("op-3-immediate"), immediate=True)
        worker.flush(timeout=1.0)
    finally:
        worker.close(timeout=1.0)

    assert executed == ["op-1", "op-2", "op-3-immediate"]


def test_bug15_flush_respects_deadline_under_continuous_rescheduling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bug 15b: flush(timeout=...) deve retornar ao estourar o deadline mesmo com reagendamento contínuo."""
    monkeypatch.setattr(apw, "_is_test_runtime", lambda: False)
    worker = AsyncPersistenceWorker(debounce_sec=0.05)
    runs = 0
    stop_rescheduling = threading.Event()

    def self_rescheduling_op() -> None:
        nonlocal runs
        runs += 1
        time.sleep(0.02)
        if not stop_rescheduling.is_set():
            worker.schedule_undo_op(self_rescheduling_op, immediate=False)

    worker.schedule_undo_op(self_rescheduling_op, immediate=False)

    finished = threading.Event()
    elapsed_box: List[float] = []

    def run_flush() -> None:
        t0 = time.monotonic()
        worker.flush(timeout=0.15)
        elapsed_box.append(time.monotonic() - t0)
        finished.set()

    flusher = threading.Thread(target=run_flush, daemon=True)
    flusher.start()
    try:
        returned_in_time = finished.wait(timeout=0.6)
        assert returned_in_time, "flush() ignorou o timeout e entrou em espera infinita sob reagendamento contínuo"
        assert elapsed_box and elapsed_box[0] < 0.5
        assert runs >= 1
    finally:
        stop_rescheduling.set()
        worker.close(timeout=0.5)
        flusher.join(timeout=0.5)


def test_bug16_migrate_nullable_selection_cols_permuted_column_order(tmp_path: Path) -> None:
    """Bug 16: migração de projects -> projects_v2 deve mapear colunas por nome, nunca SELECT * posicional."""
    db_path = tmp_path / "legacy_permuted.db"
    conn = sqlite3.connect(str(db_path))
    try:
        # Tabela legada com selected_* NOT NULL e ordem das colunas permutada frente ao novo SCHEMA_SQL.
        conn.executescript(
            """
            CREATE TABLE projects (
                title TEXT NOT NULL,
                slug TEXT UNIQUE NOT NULL,
                id TEXT PRIMARY KEY,
                stems_json TEXT NOT NULL,
                settings_json TEXT NOT NULL,
                modified_at REAL NOT NULL,
                line_count INTEGER NOT NULL DEFAULT 1,
                scene_count INTEGER NOT NULL DEFAULT 1,
                last_generated_speaker TEXT,
                selection_end_ms INTEGER,
                selection_start_ms INTEGER,
                selected_word_id TEXT NOT NULL DEFAULT 'line-1-w-1',
                selected_line_id TEXT NOT NULL DEFAULT 'line-1',
                selected_scene_id TEXT NOT NULL DEFAULT 'scene-1',
                selected_act_id TEXT NOT NULL DEFAULT 'act-1',
                cursor_ms INTEGER NOT NULL DEFAULT 0,
                target_lufs REAL NOT NULL DEFAULT -16.0,
                sample_rate INTEGER NOT NULL DEFAULT 44100
            );
            INSERT INTO projects (
                title, slug, id, stems_json, settings_json, modified_at,
                line_count, scene_count, last_generated_speaker,
                selection_end_ms, selection_start_ms,
                selected_word_id, selected_line_id, selected_scene_id, selected_act_id,
                cursor_ms, target_lufs, sample_rate
            ) VALUES (
                'Historia Permutada', 'historia-permutada', 'proj-perm-1',
                '{"music": []}', '{"ducking": true}', 1700000123.5,
                12, 3, 'NARRADOR',
                950, 250,
                'w-99', 'line-9', 'scene-3', 'act-2',
                4200, -14.5, 48000
            );
            """
        )
        conn.commit()
    finally:
        conn.close()

    mgr = SqliteConnectionManager(db_path)

    with mgr.connection() as check_conn:
        cols_info = {str(r["name"]): int(r["notnull"]) for r in check_conn.execute("PRAGMA table_info(projects)").fetchall()}
        assert cols_info["selected_act_id"] == 0
        assert cols_info["selected_scene_id"] == 0
        assert cols_info["selected_line_id"] == 0
        assert cols_info["selected_word_id"] == 0

        row = check_conn.execute("SELECT * FROM projects WHERE id = ?", ("proj-perm-1",)).fetchone()
        assert row is not None
        assert row["id"] == "proj-perm-1"
        assert row["slug"] == "historia-permutada"
        assert row["title"] == "Historia Permutada"
        assert row["sample_rate"] == 48000
        assert row["target_lufs"] == pytest.approx(-14.5)
        assert row["cursor_ms"] == 4200
        assert row["selected_act_id"] == "act-2"
        assert row["selected_scene_id"] == "scene-3"
        assert row["selected_line_id"] == "line-9"
        assert row["selected_word_id"] == "w-99"
        assert row["selection_start_ms"] == 250
        assert row["selection_end_ms"] == 950
        assert row["last_generated_speaker"] == "NARRADOR"
        assert row["scene_count"] == 3
        assert row["line_count"] == 12
        assert row["modified_at"] == pytest.approx(1700000123.5)
        assert row["settings_json"] == '{"ducking": true}'
        assert row["stems_json"] == '{"music": []}'
