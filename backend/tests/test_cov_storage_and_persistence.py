# Role: test
"""Testes unitários de cobertura para módulos de armazenamento e persistência SQLite."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, List

import pytest

from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    StemLayer,
    VoiceCastMember,
    WordToken,
)
from backend.storage import async_persistence_worker as apw_mod
from backend.storage.app_kv_repository import SqliteAppKvRepository
from backend.storage.async_persistence_worker import AsyncPersistenceWorker
from backend.storage.json_to_sqlite_migrator import JsonToSqliteMigrator
from backend.storage.project_repository import SqliteProjectRepository
from backend.storage.sqlite_connection import SqliteConnectionManager


def _make_project(
    project_id: str = "proj-test-1",
    title: str = "Mistério no Farol",
    speaker: str = "MARINA",
    text: str = "Olá mundo",
) -> ProjectModel:
    word1 = WordToken(id=f"{project_id}-w1", text="Olá", start_ms=0, end_ms=400)
    word2 = WordToken(id=f"{project_id}-w2", text="mundo", start_ms=420, end_ms=900)
    line = DialogueLine(
        id=f"{project_id}-l1",
        speaker=speaker,
        text=text,
        start_ms=0,
        end_ms=900,
        words=[word1, word2],
    )
    ev = AnchoredEvent(
        id=f"{project_id}-ev1",
        name="Chuva",
        layer=StemLayer.AMBIENCE,
        asset_path="assets/sfx_library/rain.wav",
        anchor_word_id=word1.id,
        offset_ms=-250,
        duration_ms=2000,
        loop_scene=True,
    )
    scene = Scene(
        id=f"{project_id}-sc1",
        title="Cena 1",
        description="Abertura",
        lines=[line],
        scene_events=[ev],
    )
    act = Act(id=f"{project_id}-act1", title="Ato 1", scenes=[scene])
    cast = {
        speaker: VoiceCastMember(
            speaker=speaker,
            voice_id="v-marina",
            voice_name="Marina Neural",
            description="Protagonista",
            pan=-0.2,
            gain_db=1.5,
        )
    }
    return ProjectModel(
        id=project_id,
        title=title,
        acts=[act],
        voice_cast=cast,
        selected_act_id=act.id,
        selected_scene_id=scene.id,
        selected_line_id=line.id,
        selected_word_id=word1.id,
    )


# ---------------------------------------------------------------------------
# 1. AsyncPersistenceWorker
# ---------------------------------------------------------------------------


def test_async_worker_sync_runtime_executes_immediately() -> None:
    worker = AsyncPersistenceWorker(debounce_sec=0.01)
    assert worker.debounce_sec == pytest.approx(0.05)

    calls: List[str] = []
    worker.schedule_autosave(lambda: calls.append("autosave"))
    worker.schedule_undo_op(lambda: calls.append("undo"))
    worker.schedule_undo_full_sync(lambda: calls.append("sync"))

    assert calls == ["autosave", "undo", "sync"]
    worker.flush()
    worker.close()


def test_async_worker_background_debounce_coalesce_and_flush(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(apw_mod, "_is_test_runtime", lambda: False)
    worker = AsyncPersistenceWorker(debounce_sec=0.08)
    executed: List[str] = []
    done_ev = threading.Event()

    try:
        worker.schedule_autosave(lambda: executed.append("as1"))
        worker.schedule_autosave(lambda: (executed.append("as2"), done_ev.set()))
        worker.schedule_undo_op(lambda: executed.append("u1"))
        worker.schedule_undo_op(lambda: executed.append("u2"), immediate=True)
        assert "u2" in executed

        assert done_ev.wait(timeout=2.0)
        worker.flush(timeout=2.0)
        assert "as1" not in executed
        assert "as2" in executed
        assert "u1" in executed

        # Substituição por full sync descarta undo anterior pendente
        sync_calls: List[str] = []
        worker.schedule_undo_op(lambda: sync_calls.append("stale_undo"))
        worker.schedule_undo_full_sync(lambda: sync_calls.append("full_sync"))
        worker.flush(timeout=2.0)
        assert sync_calls == ["full_sync"]
    finally:
        worker.close(timeout=2.0)

    # Após close(), chamadas executam sincronamente sem reabrir thread
    post_close: List[str] = []
    worker.schedule_autosave(lambda: post_close.append("as_closed"))
    worker.schedule_undo_op(lambda: post_close.append("u_closed"))
    worker.schedule_undo_full_sync(lambda: post_close.append("s_closed"))
    assert post_close == ["as_closed", "u_closed", "s_closed"]


def test_async_worker_handles_callback_exceptions_and_requeued_work(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(apw_mod, "_is_test_runtime", lambda: False)
    worker = AsyncPersistenceWorker(debounce_sec=0.2)
    results: List[str] = []

    def boom_undo() -> None:
        results.append("undo_attempted")
        raise RuntimeError("falha simulada undo")

    def boom_autosave() -> None:
        results.append("autosave_attempted")
        raise ValueError("falha simulada autosave")

    try:
        worker.schedule_undo_op(boom_undo)
        worker.schedule_autosave(boom_autosave)
        # Antes do debounce vencer, _drain_due(force_all=False) devolve tempo restante > 0
        rem = worker._drain_due(force_all=False)
        assert rem is not None and rem > 0.0

        # Flush força execução mesmo com exceções sem travar o worker
        worker.flush(timeout=2.0)
        assert "undo_attempted" in results
        assert "autosave_attempted" in results
    finally:
        worker.close(timeout=2.0)


# ---------------------------------------------------------------------------
# 2. SqliteConnectionManager
# ---------------------------------------------------------------------------


def test_sqlite_connection_manager_schema_wal_and_rollback(tmp_path: Path) -> None:
    db_path = tmp_path / "nested" / "echosphere.db"
    mgr = SqliteConnectionManager(db_path)
    assert db_path.exists()

    with mgr.connection() as conn:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        integrity = conn.execute("PRAGMA integrity_check;").fetchone()[0]
        assert str(mode).lower() == "wal"
        assert fk == 1
        assert integrity == "ok"
        conn.execute(
            "INSERT INTO ui_drafts (draft_key, draft_value, updated_at) VALUES (?, ?, ?)",
            ("k1", "v1", 10.0),
        )

    # Verifica rollback em exceção dentro do context manager
    with pytest.raises(RuntimeError, match="abortar"):
        with mgr.connection() as conn:
            conn.execute(
                "INSERT INTO ui_drafts (draft_key, draft_value, updated_at) VALUES (?, ?, ?)",
                ("k2", "v2", 20.0),
            )
            raise RuntimeError("abortar")

    with mgr.connection() as conn:
        rows = conn.execute("SELECT draft_key FROM ui_drafts ORDER BY draft_key").fetchall()
        assert [r["draft_key"] for r in rows] == ["k1"]


def test_sqlite_connection_manager_migrates_legacy_columns_and_notnull_selection(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    raw_conn = sqlite3.connect(str(db_path))
    raw_conn.executescript(
        """
        CREATE TABLE projects (
            id TEXT PRIMARY KEY, slug TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
            sample_rate INTEGER NOT NULL DEFAULT 44100, target_lufs REAL NOT NULL DEFAULT -16.0,
            cursor_ms INTEGER NOT NULL DEFAULT 0,
            selected_act_id TEXT NOT NULL DEFAULT 'act-1',
            selected_scene_id TEXT NOT NULL DEFAULT 'scene-1',
            selected_line_id TEXT NOT NULL DEFAULT 'line-1',
            selected_word_id TEXT NOT NULL DEFAULT 'line-1-w-1',
            selection_start_ms INTEGER, selection_end_ms INTEGER, last_generated_speaker TEXT,
            scene_count INTEGER NOT NULL DEFAULT 1, line_count INTEGER NOT NULL DEFAULT 1,
            modified_at REAL NOT NULL, settings_json TEXT NOT NULL, stems_json TEXT NOT NULL
        );
        INSERT INTO projects VALUES (
            'p1', 'p1', 'Legado', 44100, -16.0, 0, 'act-1', 'scene-1', 'line-1', 'line-1-w-1',
            NULL, NULL, NULL, 1, 1, 123.0, '{}', '{}'
        );
        CREATE TABLE scene_events (
            id TEXT NOT NULL, project_id TEXT NOT NULL, scene_id TEXT NOT NULL, position INTEGER NOT NULL,
            name TEXT NOT NULL, layer TEXT NOT NULL DEFAULT 'SFX', asset_path TEXT NOT NULL,
            anchor_word_id TEXT, offset_ms INTEGER NOT NULL DEFAULT 0, sync_point_ms INTEGER NOT NULL DEFAULT 0,
            duration_ms INTEGER NOT NULL DEFAULT 1500, gain_db REAL NOT NULL DEFAULT 0.0,
            pan REAL NOT NULL DEFAULT 0.0, spatial_preset TEXT NOT NULL DEFAULT 'CENTER_CLOSE',
            loop_scene INTEGER NOT NULL DEFAULT 0, fade_in_ms INTEGER NOT NULL DEFAULT 20,
            fade_out_ms INTEGER NOT NULL DEFAULT 80, muted INTEGER NOT NULL DEFAULT 0,
            entry_mode TEXT NOT NULL DEFAULT 'RIPPLE', pushed_ripple_ms INTEGER NOT NULL DEFAULT 0,
            fx_chain_json TEXT NOT NULL DEFAULT '[]',
            PRIMARY KEY (project_id, id)
        );
        CREATE TABLE dialogue_lines (
            id TEXT NOT NULL, project_id TEXT NOT NULL, scene_id TEXT NOT NULL, position INTEGER NOT NULL,
            speaker TEXT NOT NULL, text TEXT NOT NULL,
            PRIMARY KEY (project_id, id)
        );
        """
    )
    raw_conn.commit()
    raw_conn.close()

    mgr = SqliteConnectionManager(db_path)
    with mgr.connection() as conn:
        ev_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(scene_events)").fetchall()}
        ln_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(dialogue_lines)").fetchall()}
        proj_info = {str(r["name"]): int(r["notnull"]) for r in conn.execute("PRAGMA table_info(projects)").fetchall()}
        row = conn.execute("SELECT id, title FROM projects WHERE id = 'p1'").fetchone()

        assert {"end_anchor_word_id", "end_line_id", "pan_end", "automation_json"}.issubset(ev_cols)
        assert {"take_mode_explicit", "muted", "hygiene_mode"}.issubset(ln_cols)
        assert proj_info["selected_act_id"] == 0
        assert proj_info["selected_word_id"] == 0
        assert row is not None and row["title"] == "Legado"


# ---------------------------------------------------------------------------
# 3. SqliteAppKvRepository
# ---------------------------------------------------------------------------


def test_app_kv_repository_configs_presets_drafts_and_elevenlabs_cache(tmp_path: Path) -> None:
    mgr = SqliteConnectionManager(tmp_path / "kv.db")
    repo = SqliteAppKvRepository(mgr)

    # Configs: ausente, gravação, sobrescrita, não-dict, JSON corrompido e exclusão
    assert repo.get_config("missing", default={"a": 1}) == {"a": 1}
    repo.set_config("sfx_config", {"volume": -3.0})
    assert repo.get_config("sfx_config") == {"volume": -3.0}
    repo.set_config("sfx_config", {"volume": -1.5, "enabled": True})
    assert repo.get_config("sfx_config") == {"volume": -1.5, "enabled": True}

    with mgr.connection() as conn:
        conn.execute(
            "INSERT INTO app_config (config_key, config_value_json, updated_at) VALUES (?, ?, ?)",
            ("scalar_cfg", '"texto"', 1.0),
        )
        conn.execute(
            "INSERT INTO app_config (config_key, config_value_json, updated_at) VALUES (?, ?, ?)",
            ("bad_json_cfg", "{invalido", 1.0),
        )
    assert repo.get_config("scalar_cfg") == {"value": "texto"}
    assert repo.get_config("bad_json_cfg", default={"fallback": True}) == {"fallback": True}
    repo.delete_config("sfx_config")
    assert repo.get_config("sfx_config") is None

    # Presets FX: deduplicação, entradas inválidas e corrupção de plugins_json
    repo.replace_user_fx_presets(
        [
            {"id": "", "name": "Ignorar"},
            {"id": "p1", "name": "Radio Antigo", "description": "Voz", "plugins": [{"plugin_id": "eq"}]},
            {"id": "p1", "name": "Radio Novo", "description": "Atualizado", "plugins": [{"plugin_id": "comp"}]},
            {"id": "p2", "name": "Eco Caverna", "plugins": []},
        ]
    )
    presets = repo.list_user_fx_presets()
    assert [p["id"] for p in presets] == ["p1", "p2"]
    assert presets[0]["name"] == "Radio Novo"
    assert presets[0]["factory"] is False

    with mgr.connection() as conn:
        conn.execute("UPDATE fx_chain_presets SET plugins_json = '{quebrado' WHERE id = 'p2'")
    presets_after = repo.list_user_fx_presets()
    assert presets_after[1]["plugins"] == []

    # Rascunhos UI: gravar, atualizar, limpar com string vazia e deletar
    repo.set_draft("editor.line1", "Rascunho inicial")
    repo.set_draft("editor.line2", "Outro rascunho")
    assert repo.load_all_drafts() == {"editor.line1": "Rascunho inicial", "editor.line2": "Outro rascunho"}
    repo.set_draft("editor.line1", "   ")
    assert "editor.line1" not in repo.load_all_drafts()
    repo.delete_draft("editor.line2")
    assert repo.load_all_drafts() == {}

    # Cache ElevenLabs: neural, segmento e offline
    assert repo.get_elevenlabs_cache_meta("inexistente") is None
    repo.save_elevenlabs_cache_meta(
        "hash_neural.json",
        {
            "cache_hash": "hash_neural",
            "kind": "LINE",
            "speaker": "MARINA",
            "voice_id": "v1",
            "voice_name": "Marina",
            "model_id": "eleven_v3",
            "duration_ms": 1450,
            "words": [{"text": "Olá"}, {"text": "Mundo"}],
        },
        updated_at=200.0,
    )
    repo.save_elevenlabs_cache_meta(
        "offline_abc",
        {"speaker": "MARINA", "duration_ms": 500, "words": [{"text": "Offline"}]},
        updated_at=300.0,
    )
    repo.save_elevenlabs_cache_meta(
        "seg_123",
        {"kind": "SEGMENT", "speaker": "MARINA", "duration_ms": 300, "words": [{"text": "Trecho"}]},
        updated_at=400.0,
    )

    loaded_neural = repo.get_elevenlabs_cache_meta("hash_neural")
    assert loaded_neural is not None
    assert loaded_neural["norm_text"] == "olá mundo"
    assert loaded_neural["used_offline_fallback"] is False
    assert loaded_neural["duration_ms"] == 1450

    loaded_off = repo.get_elevenlabs_cache_meta("offline_abc")
    assert loaded_off is not None and loaded_off["used_offline_fallback"] is True

    neural_only = repo.list_neural_elevenlabs_cache_entries()
    assert [e["cache_key"] for e in neural_only] == ["hash_neural"]


# ---------------------------------------------------------------------------
# 4. SqliteProjectRepository
# ---------------------------------------------------------------------------


def test_project_repository_crud_slugs_queries_and_cascade_delete(tmp_path: Path) -> None:
    mgr = SqliteConnectionManager(tmp_path / "projects.db")
    repo = SqliteProjectRepository(mgr)

    assert repo.get_most_recent_project() is None
    assert repo.load_project_exact("") is None
    assert repo.load_project("   ") is None
    assert repo.project_exists_exact("") is False

    # Projeto demo é ignorado em get_most_recent_project()
    demo = _make_project(project_id="proj-echosphere-demo", title="Demo Oficial")
    demo_slug = repo.save_project(demo, slug="demo", modified_at=5000.0)
    assert demo_slug == "demo"
    assert repo.get_most_recent_project() is None

    # Salva dois projetos com o mesmo título para exercitar resolução de colisão de slug
    p1 = _make_project(project_id="proj-a", title="Aventura no Mar")
    s1 = repo.save_project(p1, modified_at=1000.0)
    assert s1 == "aventura-no-mar"

    p2 = _make_project(project_id="proj-b", title="Aventura no Mar")
    s2 = repo.save_project(p2, slug="aventura-no-mar.echo.json", modified_at=2000.0)
    assert s2 == "aventura-no-mar-2"

    # allocate_unique_slug respeita exclude_project_id e incrementa quando ocupado
    assert repo.allocate_unique_slug("Aventura no Mar", exclude_project_id="proj-a") == "aventura-no-mar"
    assert repo.allocate_unique_slug("Aventura no Mar") == "aventura-no-mar-3"

    # Atualização preservando slug existente quando slug=None
    p1.title = "Aventura no Mar Revisada"
    s1_updated = repo.save_project(p1, modified_at=1500.0)
    assert s1_updated == "aventura-no-mar"

    listed = repo.list_projects(active_project_id="proj-b")
    assert len(listed) == 3
    by_id = {item["id"]: item for item in listed}
    assert by_id["proj-b"]["is_active"] is True
    assert by_id["proj-b"]["filename"] == "aventura-no-mar-2.echo.json"
    assert by_id["proj-a"]["is_active"] is False

    most_recent = repo.get_most_recent_project()
    assert most_recent is not None
    assert most_recent[0].id == "proj-b"
    assert most_recent[1] == "aventura-no-mar-2"
    assert most_recent[2] == pytest.approx(2000.0)

    # project_exists_exact: por query única, project_id explícito e slug com caminho
    assert repo.project_exists_exact("proj-a") is True
    assert repo.project_exists_exact(slug="projects/aventura-no-mar-2.echo.json") is True
    assert repo.project_exists_exact(project_id="inexistente", slug="inexistente") is False
    assert repo.project_exists_exact(project_id="", slug="") is False

    # load_project_exact e load_project (incluindo fallback LIKE por trecho do título)
    exact = repo.load_project_exact("projects\\aventura-no-mar.echo.json")
    assert exact is not None
    assert exact[0].id == "proj-a"
    assert exact[0].title == "Aventura no Mar Revisada"
    assert len(exact[0].acts[0].scenes[0].scene_events) == 1
    assert repo.load_project_exact("Revisada") is None

    fuzzy = repo.load_project("Revisada")
    assert fuzzy is not None and fuzzy[0].id == "proj-a"

    # Insere snapshot associado e valida delete_project com limpeza de snapshots e cascata
    with mgr.connection() as conn:
        conn.execute(
            """
            INSERT INTO project_snapshots (
                snapshot_id, project_id, slug, kind, seq_order, label, structural_hash,
                scene_count, line_count, created_at_ms, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("snap-1", "proj-a", "aventura-no-mar", "BACKUP", 0, "auto", "h1", 1, 1, 1000, "{}"),
        )

    assert repo.delete_project("aventura-no-mar.echo.json") is True
    assert repo.delete_project("aventura-no-mar") is False
    assert repo.load_project_exact("proj-a") is None

    with mgr.connection() as conn:
        snap_cnt = conn.execute("SELECT COUNT(*) FROM project_snapshots WHERE project_id = 'proj-a'").fetchone()[0]
        line_cnt = conn.execute("SELECT COUNT(*) FROM dialogue_lines WHERE project_id = 'proj-a'").fetchone()[0]
        assert snap_cnt == 0
        assert line_cnt == 0


# ---------------------------------------------------------------------------
# 5. JsonToSqliteMigrator
# ---------------------------------------------------------------------------


def test_json_to_sqlite_migrator_migrates_all_sources_and_cleans_up(tmp_path: Path) -> None:
    mgr = SqliteConnectionManager(tmp_path / "data" / "echosphere.db")
    migrator = JsonToSqliteMigrator(tmp_path, mgr)

    # Diretórios ausentes devem retornar zeros sem erro
    empty_res = migrator.migrate_all(cleanup_legacy_files=True)
    assert empty_res == {
        "ok": True,
        "projects_migrated": 0,
        "backups_migrated": 0,
        "configs_migrated": 0,
        "elevenlabs_cache_migrated": 0,
    }

    # 1) Projetos legados: um válido, um corrompido, um órfão .tmp e um mais antigo que o existente no SQLite
    projects_dir = tmp_path / "projects"
    projects_dir.mkdir(parents=True, exist_ok=True)
    p_valid = _make_project(project_id="proj-mig-1", title="História Migrada")
    p_file = projects_dir / "historia-migrada.echo.json"
    p_file.write_text(p_valid.model_dump_json(), encoding="utf-8")
    (projects_dir / "corrompido.echo.json").write_text("{json invalido", encoding="utf-8")
    (projects_dir / "sobra.tmp").write_text("tmp", encoding="utf-8")

    # Projeto já mais recente no SQLite não deve ser sobrescrito pelo JSON antigo
    p_newer = _make_project(project_id="proj-newer", title="Versão Nova no Banco")
    migrator.project_repo.save_project(p_newer, slug="versao-nova", modified_at=time.time() + 3600.0)
    p_old_json = _make_project(project_id="proj-newer", title="Versão Velha no Disco")
    old_file = projects_dir / "versao-nova.echo.json"
    old_file.write_text(p_old_json.model_dump_json(), encoding="utf-8")

    # 2) Backups rotativos: um válido e um corrompido em pastas separadas
    bkp_ok_dir = tmp_path / "data" / "autosave_backups" / "historia-migrada"
    bkp_ok_dir.mkdir(parents=True, exist_ok=True)
    (bkp_ok_dir / "bkp-001.echo.json").write_text(
        json.dumps(
            {
                "backup_id": "bkp-001",
                "created_at_ms": 1700000000000,
                "reason": "AUTO_SAVE",
                "project": p_valid.model_dump(mode="json"),
            }
        ),
        encoding="utf-8",
    )
    bkp_bad_dir = tmp_path / "data" / "autosave_backups" / "quebrado"
    bkp_bad_dir.mkdir(parents=True, exist_ok=True)
    (bkp_bad_dir / "bkp-bad.echo.json").write_text("{quebrado", encoding="utf-8")

    # 3) Configs, presets FX, rascunhos UI e .tmp órfão em data/
    data_dir = tmp_path / "data"
    (data_dir / "last_project.json").write_text(json.dumps({"slug": "historia-migrada"}), encoding="utf-8")
    (data_dir / "sfx_config.json").write_text(json.dumps({"gain_db": -2.0}), encoding="utf-8")
    (data_dir / "elevenlabs_config.json").write_text(
        json.dumps({"api_key": "sk_test_fake_12345", "updated_at": 99}),
        encoding="utf-8",
    )
    (data_dir / "fx_chain_presets.json").write_text(
        json.dumps([{"id": "fx1", "name": "Telefone", "plugins": []}]),
        encoding="utf-8",
    )
    (data_dir / "ui_drafts.json").write_text(
        json.dumps({"draft.a": "texto salvo", "draft.empty": None}),
        encoding="utf-8",
    )
    (data_dir / "orfao.tmp").write_text("temp", encoding="utf-8")

    # 4) Cache ElevenLabs: um JSON válido, um não-dict e um corrompido
    cache_dir = tmp_path / "assets" / "elevenlabs_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    (cache_dir / "abc123.json").write_text(
        json.dumps(
            {
                "cache_hash": "abc123",
                "speaker": "MARINA",
                "duration_ms": 800,
                "words": [{"text": "Teste"}],
            }
        ),
        encoding="utf-8",
    )
    (cache_dir / "lista.json").write_text(json.dumps(["ignorar"]), encoding="utf-8")
    (cache_dir / "corrupto.json").write_text("{invalido", encoding="utf-8")

    res = migrator.migrate_all(cleanup_legacy_files=True)
    assert res["ok"] is True
    assert res["projects_migrated"] == 1
    assert res["backups_migrated"] == 1
    assert res["configs_migrated"] == 5
    assert res["elevenlabs_cache_migrated"] == 1

    # Valida dados persistidos no SQLite
    loaded_proj = migrator.project_repo.load_project_exact("proj-mig-1")
    assert loaded_proj is not None and loaded_proj[0].title == "História Migrada"
    preserved_proj = migrator.project_repo.load_project_exact("proj-newer")
    assert preserved_proj is not None and preserved_proj[0].title == "Versão Nova no Banco"

    assert migrator.kv_repo.get_config("last_project") == {"slug": "historia-migrada"}
    assert migrator.kv_repo.get_config("sfx_config") == {"gain_db": -2.0}
    el_cfg = migrator.kv_repo.get_config("elevenlabs_config")
    assert el_cfg is not None
    assert "api_key" not in el_cfg
    assert el_cfg.get("dpapi_encrypted_key")
    assert el_cfg.get("encryption") in ("WIN32_DPAPI", "BASE64")

    assert [p["id"] for p in migrator.kv_repo.list_user_fx_presets()] == ["fx1"]
    assert migrator.kv_repo.load_all_drafts() == {"draft.a": "texto salvo"}

    cache_row = migrator.kv_repo.get_elevenlabs_cache_meta("abc123")
    assert cache_row is not None and cache_row["norm_text"] == "teste"

    # Valida limpeza de arquivos migrados e temporários órfãos
    assert not p_file.exists()
    assert not (projects_dir / "sobra.tmp").exists()
    assert not (data_dir / "orfao.tmp").exists()
    assert not bkp_ok_dir.exists()
    assert bkp_bad_dir.exists()
    assert not (cache_dir / "abc123.json").exists()
    assert old_file.exists()
