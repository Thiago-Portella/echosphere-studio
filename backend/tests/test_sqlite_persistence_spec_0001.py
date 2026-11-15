"""Testes automatizados 1-para-1 para a Behaviour Spec 0001 (Persistência SQLite Relacional)."""

from __future__ import annotations

import json
from pathlib import Path
from fastapi.testclient import TestClient

import backend.main as bm
from backend.models.project import AnchoredEvent, ProjectModel, StemLayer
from backend.storage.app_kv_repository import SqliteAppKvRepository
from backend.storage.json_to_sqlite_migrator import JsonToSqliteMigrator
from backend.storage.project_repository import SqliteProjectRepository
from backend.storage.snapshot_repository import SqliteSnapshotRepository
from backend.storage.sqlite_connection import SqliteConnectionManager


def test_concrete_usage_example_from_behaviour_spec(tmp_path: Path) -> None:
    """Executa literalmente o Exemplo Concreto de Uso aprovado na Behaviour Spec 0001."""
    (tmp_path / "projects").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    sample = bm.state.demo_gen.ensure_demo_assets_and_project().model_copy(deep=True)
    sample.id = "proj-conto-do-vento"
    sample.title = "Conto do Vento"
    (tmp_path / "projects" / "conto-do-vento.echo.json").write_text(
        sample.model_dump_json(indent=2), encoding="utf-8"
    )

    conn_mgr = SqliteConnectionManager(tmp_path / "data" / "echosphere.db")
    conn_mgr.ensure_schema()

    migrator = JsonToSqliteMigrator(base_dir=tmp_path, conn_mgr=conn_mgr)
    report = migrator.migrate_all(cleanup_legacy_files=True)
    assert report["ok"] is True

    proj_repo = SqliteProjectRepository(conn_mgr)
    projects = proj_repo.list_projects(active_project_id="proj-conto-do-vento")
    assert any(p["id"] == "proj-conto-do-vento" and p["is_active"] is True for p in projects)
    loaded_pair = proj_repo.load_project("conto-do-vento")
    assert loaded_pair is not None
    loaded, loaded_slug = loaded_pair
    assert loaded_slug == "conto-do-vento"

    snap_repo = SqliteSnapshotRepository(conn_mgr)
    snap_repo.save_undo_redo_stacks(
        project_id=loaded.id,
        undo_stack=[{"label": "Ajuste de volume", "snapshot": loaded.model_dump()}],
        redo_stack=[],
    )
    restored_undo, restored_redo = snap_repo.load_undo_redo_stacks(loaded.id)
    assert len(restored_undo) == 1
    assert len(restored_redo) == 0


def test_scenario_1_automatic_migration_and_legacy_json_cleanup(tmp_path: Path) -> None:
    """Cenário 1: Migração Automática e Limpeza de Arquivos .json Legados preservando .wav."""
    proj_dir = tmp_path / "projects"
    data_dir = tmp_path / "data"
    bkp_dir = data_dir / "autosave_backups" / "historia-teste"
    cache_dir = tmp_path / "assets" / "elevenlabs_cache"
    for d in (proj_dir, data_dir, bkp_dir, cache_dir):
        d.mkdir(parents=True, exist_ok=True)

    proj = bm.state.demo_gen.ensure_demo_assets_and_project().model_copy(deep=True)
    proj.id = "proj-historia-teste"
    proj.title = "História Teste"
    proj_file = proj_dir / "historia-teste.echo.json"
    proj_file.write_text(proj.model_dump_json(indent=2), encoding="utf-8")

    bkp_file = bkp_dir / "bkp-1700000000000-0001.echo.json"
    bkp_file.write_text(
        json.dumps({"backup_id": "bkp-1700000000000-0001", "project": proj.model_dump()}),
        encoding="utf-8",
    )

    (data_dir / "last_project.json").write_text(
        json.dumps({"project_id": proj.id, "project_title": proj.title}), encoding="utf-8"
    )
    (data_dir / "sfx_config.json").write_text(
        json.dumps({"primary_folder": "G:/Midias", "sfx_library_folders": ["G:/Midias"]}),
        encoding="utf-8",
    )
    (data_dir / "elevenlabs_config.json").write_text(
        json.dumps({"api_key": "sk_test_1234567890"}), encoding="utf-8"
    )
    (data_dir / "fx_chain_presets.json").write_text(
        json.dumps([{"id": "user.1", "name": "Voz Quente", "plugins": []}]), encoding="utf-8"
    )
    (data_dir / "ui_drafts.json").write_text(
        json.dumps({"insert_lines": "NARRADOR: Olá mundo"}), encoding="utf-8"
    )

    wav_file = cache_dir / "hash12345.wav"
    meta_file = cache_dir / "hash12345.json"
    wav_file.write_bytes(b"RIFF____WAVEfmt ")
    meta_file.write_text(
        json.dumps({
            "cache_hash": "hash12345",
            "speaker": "NARRADOR",
            "voice_id": "v1",
            "voice_name": "George",
            "duration_ms": 1200,
            "words": [{"text": "Olá", "rel_start_ms": 0, "rel_end_ms": 500}],
        }),
        encoding="utf-8",
    )

    conn_mgr = SqliteConnectionManager(data_dir / "echosphere.db")
    migrator = JsonToSqliteMigrator(tmp_path, conn_mgr)
    res = migrator.migrate_all(cleanup_legacy_files=True)

    assert res["projects_migrated"] == 1
    assert res["backups_migrated"] == 1
    assert res["configs_migrated"] == 5
    assert res["elevenlabs_cache_migrated"] == 1

    assert not proj_file.exists()
    assert not bkp_file.exists()
    assert not (data_dir / "last_project.json").exists()
    assert not (data_dir / "sfx_config.json").exists()
    assert not (data_dir / "elevenlabs_config.json").exists()
    assert not (data_dir / "fx_chain_presets.json").exists()
    assert not (data_dir / "ui_drafts.json").exists()
    assert not meta_file.exists()
    assert wav_file.exists()


def test_scenario_2_relational_project_roundtrip_fidelity(tmp_path: Path) -> None:
    """Cenário 2: Persistência e Reconstrução Fiel do ProjectModel Relacional."""
    conn_mgr = SqliteConnectionManager(tmp_path / "echosphere.db")
    repo = SqliteProjectRepository(conn_mgr)

    proj = bm.state.demo_gen.ensure_demo_assets_and_project().model_copy(deep=True)
    proj.id = "proj-roundtrip"
    proj.title = "Projeto Roundtrip Relacional"
    proj.acts[0].scenes[0].scene_events.append(
        AnchoredEvent(
            id="ev-test-1",
            name="Trovão Forte",
            layer=StemLayer.SFX,
            asset_path="assets/sfx_library/thunder.wav",
            anchor_word_id=proj.acts[0].scenes[0].lines[0].words[0].id,
            scene_id=proj.acts[0].scenes[0].id,
            offset_ms=-400,
            pushed_ripple_ms=400,
            gain_db=-1.5,
        )
    )

    saved_slug = repo.save_project(proj, slug="projeto-roundtrip")
    assert saved_slug == "projeto-roundtrip"

    loaded_pair = repo.load_project("proj-roundtrip")
    assert loaded_pair is not None
    loaded_proj, loaded_slug = loaded_pair
    assert loaded_slug == "projeto-roundtrip"
    assert loaded_proj.title == proj.title
    assert len(loaded_proj.acts[0].scenes[0].scene_events) == len(proj.acts[0].scenes[0].scene_events)
    ev = loaded_proj.acts[0].scenes[0].scene_events[-1]
    assert ev.id == "ev-test-1"
    assert ev.pushed_ripple_ms == 400
    assert ev.offset_ms == -400


def test_scenario_3_persistent_undo_redo_across_project_switches() -> None:
    """Cenário 3: Persistência de Ctrl+Z / Ctrl+Y Entre Sessões e Trocas de Projeto."""
    client = TestClient(bm.app)
    res_new = client.post("/api/projects/new", json={"title": "Teste Undo SQLite"}).json()
    assert res_new["ok"] is True
    proj_id = res_new["project"]["id"]

    try:
        client.post(
            "/api/script/update-line",
            json={"line_id": "line-1", "text": "NARRADOR: Texto alterado para testar undo no banco."},
        )
        assert len(bm.state.undo_stack) >= 1

        # Alterna para a História Demo (limpando a pilha em RAM do projeto anterior) e reabre o projeto salvo
        client.post("/api/projects/open", json={"target": "demo"})
        assert len(bm.state.undo_stack) == 0

        reopened = client.post("/api/projects/open", json={"target": proj_id}).json()
        assert reopened["ok"] is True
        assert len(bm.state.undo_stack) >= 1

        undo_res = client.post("/api/project/undo").json()
        assert undo_res["ok"] is True
        line_text = undo_res["project"]["acts"][0]["scenes"][0]["lines"][0]["text"]
        assert "Início da história" in line_text
    finally:
        bm.state.project_service.project_repo.delete_project(proj_id)


def test_scenario_4_elevenlabs_cache_metadata_in_sqlite(tmp_path: Path) -> None:
    """Cenário 4: Cache de Metadados e Timestamps da ElevenLabs no SQLite com cache_hit=True e zero .json solto."""
    from backend.services.elevenlabs_service import ElevenLabsDialogueService

    conn_mgr = SqliteConnectionManager(tmp_path / "data" / "echosphere.db")
    kv_repo = SqliteAppKvRepository(conn_mgr)
    svc = ElevenLabsDialogueService(
        base_dir=tmp_path,
        audio_engine=bm.state.audio_engine,
        telemetry=bm.state.telemetry,
        kv_repo=kv_repo,
    )
    svc._api_key = ""
    proj = bm.state.demo_gen.ensure_demo_assets_and_project().model_copy(deep=True)
    line = proj.acts[0].scenes[0].lines[0]

    res1 = svc.generate_dialogue_line(proj, line_id=line.id, force_new_take=False, auto_play=False)
    assert res1["ok"] is True
    assert list(svc.cache_dir.glob("*.json")) == []

    res2 = svc.generate_dialogue_line(proj, line_id=line.id, force_new_take=False, auto_play=False)
    assert res2["ok"] is True
    assert res2["cache_hit"] is True
    assert res2["credits_charged"] == 0.0
    assert list(svc.cache_dir.glob("*.json")) == []

    neural_hash = str(line.cache_hash)
    neural_wav = svc.cache_dir / f"{neural_hash}.wav"
    off_wav = svc.cache_dir / f"offline_{neural_hash}.wav"
    neural_wav.write_bytes(off_wav.read_bytes())
    meta_off = kv_repo.get_elevenlabs_cache_meta(f"offline_{neural_hash}")
    assert meta_off is not None
    kv_repo.save_elevenlabs_cache_meta(
        neural_hash,
        {**meta_off, "cache_hash": neural_hash, "used_offline_fallback": False},
    )

    hydrated = svc.hydrate_project_from_cache(proj)
    assert hydrated >= 1
    meta = kv_repo.get_elevenlabs_cache_meta(neural_hash)
    assert meta is not None
    assert len(meta["words"]) >= 1


def test_scenario_5_on_demand_export_and_import_echo_json(tmp_path: Path) -> None:
    """Cenário 5: Exportação e Importação Sob Demanda de .echo.json."""
    proj = bm.state.demo_gen.ensure_demo_assets_and_project().model_copy(deep=True)
    proj.id = "proj-export-import-test"
    proj.title = "Export Import Test"

    export_file = tmp_path / "exported.echo.json"
    out_path = bm.state.project_service.export_project_to_json_file(proj, export_file)
    assert out_path.exists()

    try:
        imported_proj, vpath, spoken = bm.state.project_service.import_project_from_json_file(
            out_path, cleanup_if_inside_projects_dir=False
        )
        assert imported_proj.id == "proj-export-import-test"
        assert "aberto com sucesso" in spoken
        loaded = bm.state.project_service.project_repo.load_project("proj-export-import-test")
        assert loaded is not None
    finally:
        bm.state.project_service.project_repo.delete_project("proj-export-import-test")


REQUIRED_GATES_IN_MANUAL = (
    "Role:",
    "250 linhas",
    "utils",
    "Decided",
    "tools/dev.py check",
)


def test_the_checks_are_those_the_agents_manual_requires() -> None:
    """Verifica sincronia entre AGENTS.md e tools/dev.py (test_manual_sync)."""
    root = Path(__file__).resolve().parent.parent.parent
    agents_md = (root / "AGENTS.md").read_text(encoding="utf-8")
    dev_py = (root / "tools" / "dev.py").read_text(encoding="utf-8")
    for token in REQUIRED_GATES_IN_MANUAL:
        assert token in agents_md, f"Token obrigatório ausente do AGENTS.md: {token}"
    for step in ("check_roles", "check_line_limits", "check_forbidden_filenames", "run_all_tests"):
        assert step in dev_py, f"Etapa de verificação ausente em tools/dev.py: {step}"

