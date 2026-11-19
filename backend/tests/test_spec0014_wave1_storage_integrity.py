# Role: controller
"""Testes de integridade da Onda 1 (Persistência SQLite e Serialização) — Spec 0014."""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict

import pytest
from pydantic import ValidationError

from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    StemBusConfig,
    StemLayer,
)
from backend.services.agent_telemetry import AgentTelemetryService
from backend.services.demo_generator import DemoAssetGenerator
from backend.services.project_service import ProjectStorageService
from backend.storage.app_kv_repository import SqliteAppKvRepository
from backend.storage.json_to_sqlite_migrator import JsonToSqliteMigrator
from backend.storage.project_repository import SqliteProjectRepository
from backend.storage.project_serializer import (
    deserialize_project_from_rows,
    serialize_project_to_rows,
)
from backend.storage.snapshot_repository import SqliteSnapshotRepository
from backend.storage.sqlite_connection import SqliteConnectionManager


def _make_project(
    pid: str,
    title: str,
    text: str = "Fala de teste.",
    spillover_tail_ms: int = 800,
) -> ProjectModel:
    line = DialogueLine(id="line-1", speaker="NARRADOR", text=text)
    ev = AnchoredEvent(
        id="ev-1",
        name="Porta",
        layer=StemLayer.SFX,
        asset_path="assets/sfx_library/door.wav",
        scene_id="scene-1",
        trim_start_ms=0,
        trim_end_ms=0,
        pitch_semitones=0.0,
        speed_ratio=1.0,
    )
    scene = Scene(
        id="scene-1",
        title="Cena 1",
        spillover_tail_ms=spillover_tail_ms,
        lines=[line],
        scene_events=[ev],
    )
    act = Act(id="act-1", title="Ato I", scenes=[scene])
    return ProjectModel(
        id=pid,
        title=title,
        acts=[act],
        stems={StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes")},
    )


def _setup_workspace(tmp_path: Path) -> Path:
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "projects").mkdir(parents=True, exist_ok=True)
    (tmp_path / "logs").mkdir(parents=True, exist_ok=True)
    (tmp_path / "assets" / "audio").mkdir(parents=True, exist_ok=True)
    return tmp_path


def test_project_repository_exact_lookup_ignores_like_substrings(tmp_path: Path) -> None:
    """load_project_exact e project_exists_exact nunca fazem fallback LIKE nem match parcial."""
    base = _setup_workspace(tmp_path)
    conn_mgr = SqliteConnectionManager(base / "data" / "echosphere.db")
    repo = SqliteProjectRepository(conn_mgr)

    proj = _make_project("proj-episodio-piloto-final", "Episódio Piloto Final")
    repo.save_project(proj, slug="episodio-piloto-final")

    assert repo.project_exists_exact(slug="piloto") is False
    assert repo.project_exists_exact(project_id="piloto") is False
    assert repo.project_exists_exact("piloto") is False
    assert repo.load_project_exact("piloto") is None
    assert repo.load_project_exact("Episódio Piloto Final") is None

    assert repo.project_exists_exact(slug="episodio-piloto-final") is True
    assert repo.project_exists_exact(project_id="proj-episodio-piloto-final") is True
    assert repo.project_exists_exact("episodio-piloto-final.echo.json") is True
    loaded = repo.load_project_exact("proj-episodio-piloto-final")
    assert loaded is not None and loaded[0].id == "proj-episodio-piloto-final"


def test_ingest_stray_json_imports_substring_and_quarantines_conflicts(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Cenário 1: substring é importada normalmente; conflitos vão para _quarantine_conflicts sem apagar."""
    base = _setup_workspace(tmp_path)
    svc = ProjectStorageService(base, AgentTelemetryService(base), DemoAssetGenerator(base))
    svc.telemetry.set_enabled(True, "Teste Spec 0014 Onda 1")

    existing = _make_project("proj-episodio-piloto-final", "Episódio Piloto Final", text="Original no SQLite.")
    svc.project_repo.save_project(existing, slug="episodio-piloto-final")

    # 1. Substring inédita deve ser importada normalmente
    new_sub = _make_project("proj-piloto-inedito", "Piloto Inédito", text="Conteúdo inédito.")
    sub_file = base / "projects" / "piloto.echo.json"
    sub_file.write_text(new_sub.model_dump_json(indent=2), encoding="utf-8")

    # 2. Conflito exato de slug (com ID distinto) deve ir para quarentena com dados intactos
    conflict_slug_proj = _make_project("proj-outro-id", "Conflito Slug", text="Dados preservados slug.")
    c_slug_file = base / "projects" / "episodio-piloto-final.echo.json"
    c_slug_file.write_text(conflict_slug_proj.model_dump_json(indent=2), encoding="utf-8")

    # 3. Conflito exato de project_id (com slug distinto) deve ir para quarentena com dados intactos
    conflict_id_proj = _make_project("proj-episodio-piloto-final", "Outro Nome", text="Dados preservados id.")
    c_id_file = base / "projects" / "copia-conflitante.echo.json"
    c_id_file.write_text(conflict_id_proj.model_dump_json(indent=2), encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        svc._ingest_stray_json_projects()

    # Substring importada e removida da pasta projects/
    assert not sub_file.exists()
    loaded_sub = svc.project_repo.load_project_exact("proj-piloto-inedito")
    assert loaded_sub is not None and loaded_sub[1] == "piloto"

    # Projeto existente preservado intacto no SQLite
    loaded_existing = svc.project_repo.load_project_exact("proj-episodio-piloto-final")
    assert loaded_existing is not None
    assert loaded_existing[0].acts[0].scenes[0].lines[0].text == "Original no SQLite."

    # Arquivos conflitantes preservados em _quarantine_conflicts
    q_dir = base / "projects" / "_quarantine_conflicts"
    assert not c_slug_file.exists()
    assert not c_id_file.exists()
    q_slug = q_dir / "episodio-piloto-final.echo.json"
    q_id = q_dir / "copia-conflitante.echo.json"
    assert q_slug.exists() and "Dados preservados slug." in q_slug.read_text(encoding="utf-8")
    assert q_id.exists() and "Dados preservados id." in q_id.read_text(encoding="utf-8")

    # Colisão repetida na quarentena gera novo arquivo com timestamp sem sobrescrever o anterior
    c_slug_again = base / "projects" / "episodio-piloto-final.echo.json"
    c_slug_again.write_text(
        _make_project("proj-outro-id-2", "Conflito Slug 2", text="Segunda colisão.").model_dump_json(),
        encoding="utf-8",
    )
    svc._ingest_stray_json_projects()
    quarantined_matches = sorted(q_dir.glob("episodio-piloto-final*.echo.json"))
    assert len(quarantined_matches) == 2
    assert any("Segunda colisão." in f.read_text(encoding="utf-8") for f in quarantined_matches)
    assert any("Conflito na ingestão" in rec.message for rec in caplog.records)
    assert any(e.category == "PROJECT_INGEST_CONFLICT" for e in svc.telemetry.events)


def test_ingest_stray_json_keeps_corrupted_file_and_logs_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Arquivo JSON inválido não pode ser apagado silenciosamente."""
    base = _setup_workspace(tmp_path)
    svc = ProjectStorageService(base, AgentTelemetryService(base), DemoAssetGenerator(base))
    bad_file = base / "projects" / "corrompido.echo.json"
    bad_file.write_text("{json invalido", encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        svc._ingest_stray_json_projects()

    assert bad_file.exists()
    assert any("Falha ao ingerir arquivo solto" in rec.message for rec in caplog.records)


def test_prune_and_rotation_preserve_undo_redo_and_renamed_project_backups(tmp_path: Path) -> None:
    """Cenário 3 (parte 1): prune atua só em BACKUP e rotação por project_id preserva projeto renomeado."""
    base = _setup_workspace(tmp_path)
    svc = ProjectStorageService(base, AgentTelemetryService(base), DemoAssetGenerator(base))

    proj = _make_project("proj-drama-1", "Título Antigo", text="Versão 1.")
    svc.project_repo.save_project(proj, slug="titulo-antigo")
    svc.current_project_path = svc._virtual_project_path("titulo-antigo")

    # Salva pilhas UNDO/REDO usando slug=project_id (caso típico antes do primeiro slug ou em troca)
    svc.snapshot_repo.save_undo_redo_stacks(
        project_id=proj.id,
        undo_stack=[{"label": "Editar fala", "snapshot": proj.model_dump()}],
        redo_stack=[{"label": "Refazer fala", "snapshot": proj.model_dump()}],
        slug=proj.id,
    )

    # Cria 2 backups sob o slug antigo
    proj.acts[0].scenes[0].lines[0].text = "Versão 2."
    svc.snapshot_repo.create_rotational_backup(proj, slug="titulo-antigo", reason="AUTO_SAVE", max_keep=3, created_at_ms=1000)
    proj.acts[0].scenes[0].lines[0].text = "Versão 3."
    svc.snapshot_repo.create_rotational_backup(proj, slug="titulo-antigo", reason="AUTO_SAVE", max_keep=3, created_at_ms=2000)

    # Adiciona backup órfão de um projeto inexistente
    orphan = _make_project("proj-deletado", "Projeto Deletado")
    svc.snapshot_repo.create_rotational_backup(orphan, slug="projeto-deletado", reason="AUTO_SAVE", max_keep=3, created_at_ms=1500)

    # Renomeia o projeto para um novo slug mantendo o mesmo project.id
    proj.title = "Título Novo Renomeado"
    svc.project_repo.save_project(proj, slug="titulo-novo-renomeado")
    svc._prune_orphan_backups()

    # UNDO/REDO preservados 100%
    undo_stk, redo_stk = svc.snapshot_repo.load_undo_redo_stacks(proj.id)
    assert len(undo_stk) == 1 and undo_stk[0]["label"] == "Editar fala"
    assert len(redo_stk) == 1 and redo_stk[0]["label"] == "Refazer fala"

    # Backup órfão removido, mas backups antigos do projeto renomeado preservados!
    assert svc.snapshot_repo.list_backups("proj-deletado", "projeto-deletado") == []
    backups_before = svc.snapshot_repo.list_backups(proj.id, "titulo-novo-renomeado")
    assert len(backups_before) == 2

    # Rotação por project_id respeita max_keep=3 somando backups antigos e novos após renomear
    proj.acts[0].scenes[0].lines[0].text = "Versão 4."
    svc.snapshot_repo.create_rotational_backup(proj, slug="titulo-novo-renomeado", reason="AUTO_SAVE", max_keep=3, created_at_ms=3000)
    proj.acts[0].scenes[0].lines[0].text = "Versão 5."
    svc.snapshot_repo.create_rotational_backup(proj, slug="titulo-novo-renomeado", reason="AUTO_SAVE", max_keep=3, created_at_ms=4000)

    backups_after = svc.snapshot_repo.list_backups(proj.id, "titulo-novo-renomeado")
    assert len(backups_after) == 3
    assert [b["created_at_ms"] for b in backups_after] == [4000, 3000, 2000]


def test_serializer_preserves_zero_spillover_validates_extras_and_filters_stems(tmp_path: Path) -> None:
    """Cenário 3 (parte 2): spillover_tail_ms=0 preservado, validação Pydantic e filtro de stems_json."""
    base = _setup_workspace(tmp_path)
    conn_mgr = SqliteConnectionManager(base / "data" / "echosphere.db")
    repo = SqliteProjectRepository(conn_mgr)

    proj = _make_project("proj-zero-tail", "Zero Tail", spillover_tail_ms=0)
    sc = proj.acts[0].scenes[0]
    sc.reverb_wet_pct = 0.0
    sc.intro_preroll_ms = 0
    sc.outro_postroll_ms = 0
    sc.lines[0].speed_override = 1.15
    repo.save_project(proj, slug="zero-tail")

    loaded = repo.load_project_exact("proj-zero-tail")
    assert loaded is not None
    loaded_proj, _ = loaded
    loaded_sc = loaded_proj.acts[0].scenes[0]
    assert loaded_sc.spillover_tail_ms == 0
    assert loaded_sc.reverb_wet_pct == 0.0
    assert loaded_sc.lines[0].speed_override == 1.15

    # Injetando chave desconhecida em stems_json e atributos fantasmas em extensões
    with conn_mgr.connection() as conn:
        row = conn.execute("SELECT stems_json FROM projects WHERE id = ?", (proj.id,)).fetchone()
        stems_raw: Dict[str, Any] = json.loads(row["stems_json"])
        stems_raw["UNKNOWN_LAYER_V99"] = {"layer": "UNKNOWN", "name": "Fantasma"}
        stems_raw["__scene_acoustics__"]["scene-1"]["campo_nao_permitido"] = "hack"
        stems_raw["__event_surgical__"]["ev-1"]["campo_evento_invalido"] = "hack_ev"
        stems_raw["__line_overrides__"]["line-1"]["campo_linha_invalido"] = "hack_ln"
        conn.execute("UPDATE projects SET stems_json = ? WHERE id = ?", (json.dumps(stems_raw), proj.id))

    loaded_clean = repo.load_project_exact("proj-zero-tail")
    assert loaded_clean is not None
    assert StemLayer.VOICES in loaded_clean[0].stems
    assert len(loaded_clean[0].stems) == 1
    assert not hasattr(loaded_clean[0].acts[0].scenes[0], "campo_nao_permitido")
    assert not hasattr(loaded_clean[0].acts[0].scenes[0].scene_events[0], "campo_evento_invalido")
    assert not hasattr(loaded_clean[0].acts[0].scenes[0].lines[0], "campo_linha_invalido")

    # Tipo inválido em extensões deve falhar na validação Pydantic (sem setattr cego)
    bundles = serialize_project_to_rows(proj, "zero-tail", time.time())
    with conn_mgr.connection() as conn:
        conn.execute(
            "UPDATE projects SET stems_json = ? WHERE id = ?",
            (json.dumps({"__scene_acoustics__": {"scene-1": {"spillover_tail_ms": "nao_inteiro"}}}), proj.id),
        )
        proj_row = dict(conn.execute("SELECT * FROM projects WHERE id = ?", (proj.id,)).fetchone())
        scene_rows = [dict(r) for r in conn.execute("SELECT * FROM scenes WHERE project_id = ?", (proj.id,)).fetchall()]
        act_rows = [dict(r) for r in conn.execute("SELECT * FROM acts WHERE project_id = ?", (proj.id,)).fetchall()]
    assert bundles["project"][0] == proj.id
    with pytest.raises(ValidationError):
        deserialize_project_from_rows(proj_row, [], act_rows, scene_rows, [], [])

    with conn_mgr.connection() as conn:
        conn.execute(
            "UPDATE projects SET stems_json = ? WHERE id = ?",
            (json.dumps({"__event_surgical__": {"ev-1": {"trim_start_ms": "nao_inteiro"}}}), proj.id),
        )
        proj_row_ev = dict(conn.execute("SELECT * FROM projects WHERE id = ?", (proj.id,)).fetchone())
        event_rows = [dict(r) for r in conn.execute("SELECT * FROM scene_events WHERE project_id = ?", (proj.id,)).fetchall()]
    with pytest.raises(ValidationError):
        deserialize_project_from_rows(proj_row_ev, [], act_rows, scene_rows, [], event_rows)


def test_migrator_does_not_overwrite_newer_sqlite_project(tmp_path: Path) -> None:
    """JsonToSqliteMigrator nunca sobrescreve projeto mais recente já presente no SQLite."""
    base = _setup_workspace(tmp_path)
    conn_mgr = SqliteConnectionManager(base / "data" / "echosphere.db")
    repo = SqliteProjectRepository(conn_mgr)

    newer_proj = _make_project("proj-mig-1", "Versão Nova SQLite", text="Texto mais recente no banco.")
    repo.save_project(newer_proj, slug="mig-teste", modified_at=2000.0)

    older_proj = _make_project("proj-mig-1", "Versão Antiga JSON", text="Texto obsoleto no JSON.")
    legacy_file = base / "projects" / "mig-teste.echo.json"
    legacy_file.write_text(older_proj.model_dump_json(indent=2), encoding="utf-8")
    os.utime(legacy_file, (1000.0, 1000.0))

    migrator = JsonToSqliteMigrator(base, conn_mgr)
    report = migrator.migrate_all(cleanup_legacy_files=True)
    assert report["projects_migrated"] == 0

    loaded = repo.load_project_exact("proj-mig-1")
    assert loaded is not None
    assert loaded[0].title == "Versão Nova SQLite"
    assert loaded[0].acts[0].scenes[0].lines[0].text == "Texto mais recente no banco."
    assert legacy_file.exists()


def test_app_kv_repository_deduplicates_fx_presets_by_id(tmp_path: Path) -> None:
    """replace_user_fx_presets deduplica IDs repetidos sem IntegrityError mantendo último valor."""
    base = _setup_workspace(tmp_path)
    conn_mgr = SqliteConnectionManager(base / "data" / "echosphere.db")
    kv_repo = SqliteAppKvRepository(conn_mgr)

    kv_repo.replace_user_fx_presets([
        {"id": "preset.voz", "name": "Voz v1", "description": "Antigo", "plugins": []},
        {"id": "preset.sala", "name": "Sala", "description": "Reverb", "plugins": []},
        {"id": "preset.voz", "name": "Voz v2", "description": "Atualizado", "plugins": [{"plugin_id": "gcomp"}]},
        {"id": "", "name": "Sem ID", "plugins": []},
    ])

    presets = kv_repo.list_user_fx_presets()
    assert len(presets) == 2
    by_id = {p["id"]: p for p in presets}
    assert by_id["preset.voz"]["name"] == "Voz v2"
    assert by_id["preset.voz"]["description"] == "Atualizado"
    assert by_id["preset.voz"]["plugins"] == [{"plugin_id": "gcomp"}]
    assert by_id["preset.sala"]["name"] == "Sala"


def test_project_service_zero_arg_constructor_example_works(tmp_path: Path) -> None:
    """Confirma que o padrão de chamada do Exemplo Concreto (ProjectStorageService(base_dir)) funciona."""
    base = _setup_workspace(tmp_path)
    svc = ProjectStorageService(base)
    try:
        svc._ingest_stray_json_projects()
        assert svc.project_repo.list_projects_metadata() == []
    finally:
        svc.telemetry.close()
