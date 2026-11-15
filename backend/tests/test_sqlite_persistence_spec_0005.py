# Role: controller
"""Testes de validação da persistência em SQLite e unificação MCP (Spec 0005).

Cobre o Exemplo Concreto de Uso e os 6 Cenários da especificação:
1. Cenário 1: Salvamento, listagem e carregamento de projeto 100% no SQLite.
2. Cenário 2: Pilhas de Undo/Redo e Backups rotacionais no SQLite.
3. Cenário 3: Cache de metadados da ElevenLabs e chave DPAPI criptografada.
4. Cenário 4: Inspeção e reconstrução via MCP no banco SQLite.
5. Cenário 5: Exportação e importação de arquivo de backup para migração.
6. Cenário 6: Limpeza de disco com proteção de áudios referenciados no banco.
"""

from __future__ import annotations

import gc
import json
import sqlite3
import tempfile
import time
from pathlib import Path

import pytest

from backend.models.project import Act, DialogueLine, ProjectModel, Scene
from backend.services.dpapi_vault import load_api_key_from_sqlite, save_api_key_to_sqlite
from backend.services.media_consolidator import MediaConsolidator
from backend.services.project_service import ProjectStorageService
from backend.storage.app_kv_repository import SqliteAppKvRepository
from backend.storage.project_repository import SqliteProjectRepository
from backend.storage.snapshot_repository import SqliteSnapshotRepository
from backend.storage.sqlite_connection import SqliteConnectionManager
from mcp.telemetry_server.engine_bridge import StudioEngineBridge
from mcp.telemetry_server.sqlite_repository import TelemetrySqliteRepository


def _make_sample_project(pid: str, title: str) -> ProjectModel:
    line = DialogueLine(id=f"{pid}-l1", speaker="Narrador", text="Texto de teste.")
    scene = Scene(id=f"{pid}-s1", title="Cena 1", lines=[line])
    act = Act(id=f"{pid}-a1", title="Ato 1", scenes=[scene])
    return ProjectModel(id=pid, title=title, acts=[act])


@pytest.fixture
def temp_workspace() -> Path:
    tmp = tempfile.mkdtemp()
    base = Path(tmp)
    (base / "data").mkdir(parents=True, exist_ok=True)
    (base / "projects").mkdir(parents=True, exist_ok=True)
    (base / "logs").mkdir(parents=True, exist_ok=True)
    (base / "assets" / "audio").mkdir(parents=True, exist_ok=True)
    yield base
    gc.collect()
    import shutil
    shutil.rmtree(tmp, ignore_errors=True)


def test_spec_0005_concrete_usage_example(temp_workspace: Path) -> None:
    """Validação fiel do Exemplo Concreto de Uso da Behaviour Spec 0005."""
    db_path = temp_workspace / "data" / "echosphere.db"
    conn_mgr = SqliteConnectionManager(db_path)
    proj_repo = SqliteProjectRepository(conn_mgr)
    snap_repo = SqliteSnapshotRepository(conn_mgr)
    kv_repo = SqliteAppKvRepository(conn_mgr)

    # 1. Salvar projeto estruturado no SQLite
    proj = _make_sample_project("proj-demo-spec", "O Conto do Vento")
    slug = proj_repo.save_project(proj, slug="o-conto-do-vento")
    assert slug == "o-conto-do-vento"

    # 2. Carregar projeto do SQLite
    loaded = proj_repo.load_project(proj.id)
    assert loaded is not None
    loaded_proj, loaded_slug = loaded
    assert loaded_proj.title == "O Conto do Vento"
    assert loaded_slug == "o-conto-do-vento"

    # 3. Snapshot rotacional de Undo/Redo no SQLite
    snap_repo.save_undo_redo_stacks(
        project_id=proj.id,
        undo_stack=[{"label": "Ajuste de volume", "snapshot": loaded_proj.model_dump()}],
        redo_stack=[],
        slug=loaded_slug,
    )
    undo_stk, redo_stk = snap_repo.load_undo_redo_stacks(proj.id)
    assert len(undo_stk) == 1
    assert undo_stk[0]["label"] == "Ajuste de volume"

    # 4. Cofre de chave de API cifrado com DPAPI no SQLite
    enc = save_api_key_to_sqlite(kv_repo, "sk_live_teste_seguro_123")
    assert enc.startswith("dpapi:v1:") or enc.startswith("b64:")
    recovered = load_api_key_from_sqlite(kv_repo)
    assert recovered == "sk_live_teste_seguro_123"

    # 5. MCP inspecionando diretamente data/echosphere.db em modo ro
    mcp_repo = TelemetrySqliteRepository(temp_workspace)
    summary = mcp_repo.inspect_project_and_saves_readonly()
    assert summary["storage_engine"] == "SQLITE_WAL"
    assert len(summary["projects"]) == 1
    assert summary["projects"][0]["slug"] == "o-conto-do-vento"
    assert summary["vault_status"]["uses_dpapi"] is True


def test_scenario_1_save_list_load_sqlite(temp_workspace: Path) -> None:
    """Cenário 1: Salvamento, listagem e carregamento de projeto 100% no SQLite."""
    conn_mgr = SqliteConnectionManager(temp_workspace / "data" / "echosphere.db")
    repo = SqliteProjectRepository(conn_mgr)

    p1 = _make_sample_project("p1", "Projeto Um")
    p2 = _make_sample_project("p2", "Projeto Dois")
    repo.save_project(p1, slug="projeto-um")
    repo.save_project(p2, slug="projeto-dois")

    metas = repo.list_projects_metadata()
    assert len(metas) == 2
    slugs = {m["slug"] for m in metas}
    assert "projeto-um" in slugs and "projeto-dois" in slugs

    loaded_p1 = repo.load_project("p1")
    assert loaded_p1 is not None and loaded_p1[0].title == "Projeto Um"


def test_scenario_2_undo_redo_and_rotational_backups(temp_workspace: Path) -> None:
    """Cenário 2: Pilhas de Undo/Redo e Backups rotacionais no SQLite."""
    conn_mgr = SqliteConnectionManager(temp_workspace / "data" / "echosphere.db")
    repo = SqliteSnapshotRepository(conn_mgr)
    proj = _make_sample_project("p-snap", "Snap Test")

    # Pilhas de Undo/Redo
    repo.save_undo_redo_stacks(
        project_id=proj.id,
        undo_stack=[{"label": "Edição 1", "snapshot": proj.model_dump()}],
        redo_stack=[],
        slug="snap-test",
    )
    undo_stk, _ = repo.load_undo_redo_stacks(proj.id)
    assert len(undo_stk) == 1
    assert undo_stk[0]["label"] == "Edição 1"

    # Backups rotacionais (teto de 5) com mutação real entre eles
    for i in range(7):
        proj.title = f"Snap Test Versão {i}"
        repo.create_rotational_backup(proj, slug="snap-test", reason="AUTO_SAVE", max_keep=5, created_at_ms=1000 + i * 100)
    backups = repo.list_backups("p-snap", "snap-test")
    assert len(backups) == 5


def test_scenario_3_elevenlabs_cache_and_vault(temp_workspace: Path) -> None:
    """Cenário 3: Cache de metadados da ElevenLabs e chave DPAPI criptografada."""
    conn_mgr = SqliteConnectionManager(temp_workspace / "data" / "echosphere.db")
    kv_repo = SqliteAppKvRepository(conn_mgr)

    # Chave DPAPI
    save_api_key_to_sqlite(kv_repo, "sk_minha_chave_secreta")
    plain = load_api_key_from_sqlite(kv_repo)
    assert plain == "sk_minha_chave_secreta"

    # Metadados de cache ElevenLabs
    with conn_mgr.connection() as conn:
        conn.execute(
            """
            INSERT INTO elevenlabs_cache_meta (
                cache_key, cache_hash, is_offline, kind, speaker, voice_id,
                voice_name, model_id, emotion_cue, norm_text, duration_ms, words_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            ("c_key_1", "hash123", 0, "LINE", "Narrador", "v1", "Voz 1", "m1", "NEUTRO", "olá mundo", 1200, "[]", time.time()),
        )
        cnt = conn.execute("SELECT COUNT(*) FROM elevenlabs_cache_meta").fetchone()[0]
        assert cnt == 1


def test_scenario_4_mcp_inspection_and_reconstruction(temp_workspace: Path) -> None:
    """Cenário 4: Inspeção e reconstrução via MCP no banco SQLite."""
    conn_mgr = SqliteConnectionManager(temp_workspace / "data" / "echosphere.db")
    proj_repo = SqliteProjectRepository(conn_mgr)
    kv_repo = SqliteAppKvRepository(conn_mgr)

    proj = _make_sample_project("p-mcp", "MCP Integration")
    proj_repo.save_project(proj, slug="mcp-integration")
    kv_repo.set_config("last_project", {"id": "p-mcp", "slug": "mcp-integration"})

    mcp_repo = TelemetrySqliteRepository(temp_workspace)
    status = mcp_repo.inspect_project_and_saves_readonly()
    assert status["storage_engine"] == "SQLITE_WAL"
    assert status["last_project"]["id"] == "p-mcp"
    assert len(status["projects"]) == 1

    bridge = StudioEngineBridge(temp_workspace)
    offline_proj = bridge._load_offline_project()
    assert offline_proj is not None
    assert offline_proj.title == "MCP Integration"


def test_scenario_5_backup_export_and_import(temp_workspace: Path) -> None:
    """Cenário 5: Exportação e importação de arquivo de backup para migração."""
    from backend.services.agent_telemetry import AgentTelemetryService
    from backend.services.demo_generator import DemoAssetGenerator

    telemetry = AgentTelemetryService(temp_workspace)
    demo_gen = DemoAssetGenerator(temp_workspace)
    svc = ProjectStorageService(temp_workspace, telemetry, demo_gen)
    proj = _make_sample_project("p-export", "Para Exportar")
    svc.save_project(proj)

    export_path = temp_workspace / "backup_externo.echo.json"
    created_path = svc.export_project_to_json_file(proj, export_path)
    assert created_path.exists()
    assert export_path.exists()

    # Importa sob outro nome/caminho
    imported_proj, virtual_path, spoken = svc.import_project_from_json_file(export_path)
    assert imported_proj.title == "Para Exportar"
    assert "aberto com sucesso" in spoken


def test_scenario_6_media_consolidator_protects_sqlite_takes(temp_workspace: Path) -> None:
    """Cenário 6: Limpeza de disco com proteção de áudios referenciados no banco."""
    conn_mgr = SqliteConnectionManager(temp_workspace / "data" / "echosphere.db")
    proj_repo = SqliteProjectRepository(conn_mgr)

    audio_dir = temp_workspace / "assets" / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    take1 = audio_dir / "take_referenced_in_db.wav"
    take2 = audio_dir / "take_orphan_to_delete.wav"
    take1.write_bytes(b"RIFFdummydata1")
    take2.write_bytes(b"RIFFdummydata2")

    # Salva projeto no SQLite referenciando take1 na linha 1
    proj = _make_sample_project("p-media", "Projeto Midia")
    proj.acts[0].scenes[0].lines[0].audio_path = str(take1)
    proj_repo.save_project(proj, slug="projeto-midia")

    consolidator = MediaConsolidator(temp_workspace)
    res = consolidator.purge_orphan_takes()

    assert res["ok"] is True
    assert res["removed_count"] == 1
    assert take1.exists(), "Take referenciado no SQLite foi incorretamente removido!"
    assert not take2.exists(), "Take órfão não foi removido pelo consolidator!"


def test_scenario_7_master_fx_chain_and_anchored_events_persistence(temp_workspace: Path) -> None:
    """Cenário 7: Preservação de master_fx_chain, end_anchor_word_id, end_line_id e pan_end no SQLite."""
    from backend.models.project import AnchoredEvent, PluginInstance, PluginParameter

    conn_mgr = SqliteConnectionManager(temp_workspace / "data" / "echosphere.db")
    proj_repo = SqliteProjectRepository(conn_mgr)

    proj = _make_sample_project("p-fx-master", "Projeto com Master FX e Pan End")
    plugin = PluginInstance(
        instance_id="inst-limiter-1",
        plugin_id="brickwall_limiter",
        name="Limitador Master",
        format="NATIVE_DSP",
        parameters=[PluginParameter(id="ceiling_db", name="Ceiling", value=-0.5, default_value=-0.5, min_value=-6.0, max_value=0.0)],
    )
    proj.master_fx_chain = [plugin]

    sc = proj.acts[0].scenes[0]
    sc.scene_events = [
        AnchoredEvent(
            id="ev-test-1",
            name="Passos na Madeira",
            asset_path="assets/sfx/passos.wav",
            anchor_word_id="line-1-w-1",
            end_anchor_word_id="line-1-w-3",
            end_line_id="line-1",
            pan=-0.8,
            pan_end=0.8,
        )
    ]

    proj_repo.save_project(proj, slug="master-fx-test")
    loaded_pair = proj_repo.load_project("master-fx-test")
    assert loaded_pair is not None
    loaded_proj, slug = loaded_pair

    assert len(loaded_proj.master_fx_chain) == 1
    assert loaded_proj.master_fx_chain[0].plugin_id == "brickwall_limiter"
    assert loaded_proj.master_fx_chain[0].parameters[0].value == -0.5

    loaded_ev = loaded_proj.acts[0].scenes[0].scene_events[0]
    assert loaded_ev.end_anchor_word_id == "line-1-w-3"
    assert loaded_ev.end_line_id == "line-1"
    assert loaded_ev.pan == -0.8
    assert loaded_ev.pan_end == 0.8


def test_scenario_8_cursor_sync_preserves_modified_at_and_deletes_snapshots(temp_workspace: Path) -> None:
    """Cenário 8: CURSOR_SYNC não altera modified_at e exclusão de projeto limpa todos os snapshots."""
    from backend.services.agent_telemetry import AgentTelemetryService
    from backend.services.demo_generator import DemoAssetGenerator

    telemetry = AgentTelemetryService(temp_workspace)
    demo_gen = DemoAssetGenerator(temp_workspace)
    svc = ProjectStorageService(temp_workspace, telemetry, demo_gen)

    proj = _make_sample_project("p-sync-cursor", "Projeto Sincronia Cursor")
    svc.save_project(proj, reason="MANUAL_SAVE")

    initial_meta = [p for p in svc.project_repo.list_projects_metadata() if p["id"] == "p-sync-cursor"][0]
    initial_mtime = float(initial_meta["modified_at"])

    # Simula espera temporal e chamada de CURSOR_SYNC
    proj.cursor_ms = 4500
    svc.save_project(proj, reason="CURSOR_SYNC")

    synced_meta = [p for p in svc.project_repo.list_projects_metadata() if p["id"] == "p-sync-cursor"][0]
    assert float(synced_meta["modified_at"]) == initial_mtime

    # Cria snapshot rotativo e verifica limpeza ao deletar
    svc._create_rotational_backup(proj, svc._virtual_project_path("projeto-sincronia-cursor"), reason="MANUAL_SAVE")
    assert len(svc.snapshot_repo.list_backups("p-sync-cursor", "projeto-sincronia-cursor")) > 0

    assert svc.project_repo.delete_project("p-sync-cursor") is True
    assert len(svc.snapshot_repo.list_backups("p-sync-cursor", "projeto-sincronia-cursor")) == 0


def test_scenario_9_sfx_librarian_resilient_search_and_closing(temp_workspace: Path) -> None:
    """Cenário 9: Busca resiliente em memória sem criar data/sfx_catalog.db."""
    from backend.services.sfx_librarian import SfxLibrarianService

    db_path = temp_workspace / "data" / "sfx_catalog.db"
    lib = SfxLibrarianService(db_path)

    res1 = lib.search("gota d'agua OR chuva")
    assert isinstance(res1, list)

    res2 = lib.search("passos 'lama' AND floresta")
    assert isinstance(res2, list)

    res3 = lib.search("NOT existing ' OR '")
    assert isinstance(res3, list)
    assert not db_path.exists()
