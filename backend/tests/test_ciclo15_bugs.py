# Role: policy
"""Testes determinísticos do Ciclo 15: BUG-105 (idempotência do doctor e sidecars RO) e BUG-106 (limpeza pós-teste)."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from pathlib import Path

import pytest

import tools.dev as dev_tool
from backend.services.media_consolidator import MediaConsolidator
from backend.services.telemetry_sqlite_store import TelemetrySqliteStore
from backend.storage.sqlite_connection import SCHEMA_SQL
from mcp.telemetry_server.sqlite_repository import TelemetrySqliteRepository


def _create_isolated_workspace(tmp_path: Path) -> Path:
    """Cria estrutura mínima de workspace em diretório temporário com Dual-SQLite em WAL checkpointado."""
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
            "VALUES ('p1', 'projeto_teste', 'Projeto Teste', 1700000000.0, 1, 1, '{}', ?)",
            (json.dumps({"__scene_acoustics__": {"sc1": {"custom_ir_path": "assets/audio/take_custom_ir.wav"}}}),),
        )
        conn.execute("INSERT INTO acts (id, project_id, position, title) VALUES ('a1', 'p1', 0, 'Ato 1')")
        conn.execute("INSERT INTO scenes (id, project_id, act_id, position, title) VALUES ('sc1', 'p1', 'a1', 0, 'Cena 1')")
        conn.execute(
            "INSERT INTO dialogue_lines (id, project_id, scene_id, position, speaker, text, audio_path) "
            "VALUES ('ln1', 'p1', 'sc1', 0, 'NARRADOR', 'Teste', 'assets/audio/take_line_ref.wav')"
        )
        conn.execute(
            "INSERT INTO scene_events (id, project_id, scene_id, position, name, layer, asset_path) "
            "VALUES ('ev1', 'p1', 'sc1', 0, 'Porta', 'SFX', 'assets/audio/IMPORT_EVENT_REF.WAV')"
        )
        snap_payload = {
            "project": {
                "acts": [
                    {
                        "scenes": [
                            {
                                "lines": [{"audio_path": "assets/audio/take_backup_ref.wav"}],
                                "scene_events": [],
                            }
                        ]
                    }
                ]
            }
        }
        conn.execute(
            "INSERT INTO project_snapshots (snapshot_id, project_id, slug, kind, seq_order, label, created_at_ms, payload_json) "
            "VALUES ('snap1', 'p1', 'projeto_teste', 'backup', 1, 'rotativo', 1700000000000, ?)",
            (json.dumps(snap_payload),),
        )
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")

    store = TelemetrySqliteStore(tmp_path / "logs" / "telemetry.db")
    store.close()
    return tmp_path


def test_bug105_readonly_readers_do_not_leave_sidecars_and_doctor_passes_first_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BUG-105: MediaConsolidator e TelemetrySqliteRepository não criam sidecars órfãos e doctor passa de 1ª."""
    ws = _create_isolated_workspace(tmp_path)
    monkeypatch.setattr(dev_tool, "ROOT_DIR", ws)

    consolidator = MediaConsolidator(ws)
    res_purge = consolidator.purge_orphan_takes()
    assert res_purge["ok"] is True

    repo = TelemetrySqliteRepository(ws)
    inspection = repo.inspect_project_and_saves_readonly()
    assert len(inspection["projects"]) == 1
    assert repo.list_sessions() == []

    sidecars = sorted(p.name for p in (ws / "data").glob("*.db-*")) + sorted(p.name for p in (ws / "logs").glob("*.db-*"))
    assert sidecars == []

    first = dev_tool.check_doctor(fix=False)
    second = dev_tool.check_doctor(fix=False)
    assert first == []
    assert second == []


def test_bug105_readonly_readers_still_see_uncheckpointed_wal_from_active_writer(tmp_path: Path) -> None:
    """BUG-105: Quando existe escritor WAL ativo com -wal no disco, leitores RO leem dados novos consistentemente."""
    ws = _create_isolated_workspace(tmp_path)
    db_main = ws / "data" / "echosphere.db"

    with contextlib.closing(sqlite3.connect(str(db_main))) as writer:
        writer.execute("PRAGMA wal_autocheckpoint=0;")
        writer.execute(
            "INSERT INTO projects (id, slug, title, modified_at, scene_count, line_count, settings_json, stems_json) "
            "VALUES ('p2', 'ao_vivo', 'Projeto Ao Vivo', 1700000100.0, 0, 0, '{}', '{}')"
        )
        writer.commit()
        assert Path(f"{db_main}-wal").exists()

        repo = TelemetrySqliteRepository(ws)
        inspection = repo.inspect_project_and_saves_readonly()
        ids = {p["id"] for p in inspection["projects"]}
        assert "p2" in ids


def test_bug105_check_doctor_is_strictly_idempotent_on_artificial_sidecars_and_wal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BUG-105: check_doctor(fix=False) nunca muta sidecars e retorna o mesmo resultado em chamadas consecutivas."""
    ws = _create_isolated_workspace(tmp_path)
    monkeypatch.setattr(dev_tool, "ROOT_DIR", ws)

    wal_file = ws / "data" / "echosphere.db-wal"
    wal_file.write_bytes(b"1234")
    err_wal_1 = dev_tool.check_doctor(fix=False)
    err_wal_2 = dev_tool.check_doctor(fix=False)
    assert err_wal_1 == err_wal_2
    assert any("WAL não checkpointado" in e for e in err_wal_1)
    assert wal_file.exists() and wal_file.stat().st_size == 4
    assert not (ws / "data" / "echosphere.db-shm").exists()

    wal_file.write_bytes(b"")
    err_orphan_1 = dev_tool.check_doctor(fix=False)
    err_orphan_2 = dev_tool.check_doctor(fix=False)
    assert err_orphan_1 == err_orphan_2
    assert any("Sidecar SQLite órfão" in e for e in err_orphan_1)
    assert wal_file.exists() and wal_file.stat().st_size == 0
    assert not (ws / "data" / "echosphere.db-shm").exists()

    wal_file.unlink()
    assert dev_tool.check_doctor(fix=False) == []


def test_bug106_post_test_cleanup_protects_snapshots_events_stems_case_insensitively(tmp_path: Path) -> None:
    """BUG-106: Limpeza pós-teste protege referências em snapshots, scene_events, stems_json e move órfãos reais."""
    ws = _create_isolated_workspace(tmp_path)
    audio_dir = ws / "assets" / "audio"

    protected_files = (
        "take_line_ref.wav",
        "take_backup_ref.wav",
        "import_event_ref.wav",
        "take_custom_ir.wav",
    )
    for name in protected_files:
        (audio_dir / name).write_bytes(b"RIFFdata")

    orphan_name = "take_truly_orphan.wav"
    (audio_dir / orphan_name).write_bytes(b"RIFForphan")

    moved = dev_tool.cleanup_post_test_orphan_audio(ws)
    assert moved == [orphan_name]

    for name in protected_files:
        assert (audio_dir / name).exists(), f"Arquivo protegido não deveria ser movido: {name}"

    trash_dir = audio_dir / "_trash_orphans" / "dev_check_runner"
    assert not (audio_dir / orphan_name).exists()
    assert (trash_dir / orphan_name).exists()

    sidecars = sorted(p.name for p in (ws / "data").glob("*.db-*"))
    assert sidecars == []
