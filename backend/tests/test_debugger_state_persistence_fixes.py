"""Testes TDD para causas raiz de persistência, estado, integridade .echopack e Undo (Subtarefa 02)."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from unittest.mock import patch

import pytest

from backend.main import state
from backend.models.project import Act, DialogueLine, ProjectModel, Scene, WordToken
from backend.routes.app_state_lifecycle import AppStateLifecycleMixin
from backend.routes.schemas_sfx import AnchorSfxRequest
from backend.routes.transport_sfx_routes import anchor_sfx
from backend.services.agent_telemetry import AgentTelemetryService
from backend.services.demo_generator import DemoAssetGenerator
from backend.services.echopack_archive_service import (
    export_portable_echopack,
    import_portable_echopack,
    toggle_ab_comparison_impl,
)
from backend.services.project_service import ProjectStorageService


class _TrackingRLock:
    """Wrapper de RLock que contabiliza se o lock está mantido durante chamadas críticas."""

    def __init__(self) -> None:
        self._inner = threading.RLock()
        self.depth = 0

    def __enter__(self) -> "_TrackingRLock":
        self._inner.acquire()
        self.depth += 1
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.depth -= 1
        self._inner.release()


class _DeferredWorker:
    """Worker determinístico que retém o callback agendado até disparo manual."""

    def __init__(self) -> None:
        self.pending: List[Callable[[], Any]] = []

    def schedule_autosave(self, fn: Callable[[], Any]) -> None:
        self.pending.append(fn)

    def flush(self) -> None:
        while self.pending:
            fn = self.pending.pop(0)
            fn()


class _MinimalLifecycleState(AppStateLifecycleMixin):
    """Instância enxuta de AppStateLifecycleMixin com lock rastreável e worker diferido."""

    def __init__(self, project_service: ProjectStorageService, project: ProjectModel, path: Path) -> None:
        self._lock = _TrackingRLock()
        self.project_service = project_service
        self.project = project
        self.current_project_path: Optional[Path] = path
        self._persistence_worker = _DeferredWorker()
        self.undo_stack: List[Dict[str, Any]] = []
        self.redo_stack: List[Dict[str, Any]] = []
        self._last_undo_coalesce = (None, 0.0)


def _make_isolated_project_service(base_dir: Path) -> ProjectStorageService:
    tel = AgentTelemetryService(base_dir)
    demo = DemoAssetGenerator(base_dir)
    return ProjectStorageService(base_dir, telemetry=tel, demo_gen=demo)


def test_autosave_acquires_lock_and_writes_to_captured_target_path_after_project_switch(tmp_path: Path) -> None:
    """Snapshot agendado deve copiar sob self._lock e salvar no projeto A mesmo após trocar para o projeto B."""
    svc = _make_isolated_project_service(tmp_path)
    try:
        proj_a, path_a, _ = svc.create_new_project("Projeto Alfa")
        proj_b, path_b, _ = svc.create_new_project("Projeto Beta")

        # Volta ao Projeto A como ativo
        loaded_a, loaded_path_a, _ = svc.open_project(proj_a.id)
        assert loaded_path_a == path_a
        loaded_a.acts[0].scenes[0].lines[0].text = "Alteração exclusiva do Projeto Alfa"

        host = _MinimalLifecycleState(svc, loaded_a, loaded_path_a)
        lock_held_on_copy: List[bool] = []
        orig_model_copy = ProjectModel.model_copy

        def _spy_model_copy(self_model: ProjectModel, *args: Any, **kwargs: Any) -> ProjectModel:
            if self_model is loaded_a:
                lock_held_on_copy.append(host._lock.depth > 0)
            return orig_model_copy(self_model, *args, **kwargs)

        with patch.object(ProjectModel, "model_copy", _spy_model_copy):
            returned_path = host.auto_save(force=False, reason="STATE_MUTATION")

        assert returned_path == path_a
        assert lock_held_on_copy == [True], "auto_save() deve adquirir self._lock antes de clonar self.project"
        assert len(host._persistence_worker.pending) == 1

        # Simula troca concorrente para o Projeto B ANTES do worker assíncrono executar o callback de A
        loaded_b, loaded_path_b, _ = svc.open_project(proj_b.id)
        assert loaded_path_b == path_b
        loaded_b.acts[0].scenes[0].lines[0].text = "Texto original intacto do Projeto Beta"
        svc.save_project(loaded_b, is_auto_save=False)
        host.project = loaded_b
        host.current_project_path = loaded_path_b

        # Executa agora o callback atrasado de auto_save do Projeto A
        host._persistence_worker.flush()

        # Projeto B no SQLite NÃO pode ter sido sobrescrito pelos dados do Projeto A
        reloaded_b = svc.project_repo.load_project(proj_b.id)
        reloaded_a = svc.project_repo.load_project(proj_a.id)
        assert reloaded_b is not None and reloaded_a is not None
        assert reloaded_b[0].id == proj_b.id
        assert reloaded_b[0].title == "Projeto Beta"
        assert reloaded_b[0].acts[0].scenes[0].lines[0].text == "Texto original intacto do Projeto Beta"
        assert reloaded_a[0].acts[0].scenes[0].lines[0].text == "Alteração exclusiva do Projeto Alfa"
        # E o caminho ativo no serviço continua apontando para o Projeto B
        assert svc.current_project_path == path_b
    finally:
        svc.telemetry.close()


def test_import_echopack_prevents_post_sanitization_id_collision(tmp_path: Path) -> None:
    """Importar pacote com id='proj.ep1' não pode sobrescrever projeto existente com id='proj_ep1'."""
    svc = _make_isolated_project_service(tmp_path)
    try:
        existing = ProjectModel(
            id="proj_ep1",
            title="Episódio Existente Intocável",
            acts=[
                Act(
                    id="a-orig",
                    title="Ato Original",
                    scenes=[
                        Scene(
                            id="s-orig",
                            title="Cena Original",
                            lines=[DialogueLine(id="l-orig", speaker="ANA", text="Conteúdo original salvo.")],
                        )
                    ],
                )
            ],
        )
        svc.project_repo.save_project(existing, slug="episodio-existente-intocavel")

        incoming = ProjectModel(
            id="proj.ep1",
            title="Episódio Importado Colidente",
            acts=[
                Act(
                    id="a-imp",
                    title="Ato Importado",
                    scenes=[
                        Scene(
                            id="s-imp",
                            title="Cena Importada",
                            lines=[DialogueLine(id="l-imp", speaker="LEO", text="Conteúdo do pacote.")],
                        )
                    ],
                )
            ],
        )
        pack_path = tmp_path / "colisao.echopack"
        exp = export_portable_echopack(incoming, tmp_path, pack_path)
        assert exp["ok"] is True

        imp = import_portable_echopack(pack_path, tmp_path, svc)
        assert imp["ok"] is True
        imported_proj = imp["project"]
        assert imported_proj.id != "proj_ep1", "ID pós-sanitização não pode colidir com proj_ep1 existente"

        # Garante que o projeto original permaneceu intacto no SQLite
        persisted_existing = svc.project_repo.load_project("proj_ep1")
        assert persisted_existing is not None
        assert persisted_existing[0].title == "Episódio Existente Intocável"
        assert persisted_existing[0].acts[0].scenes[0].lines[0].text == "Conteúdo original salvo."

        # Garante que o projeto importado foi salvo separadamente
        persisted_imported = svc.project_repo.load_project(imported_proj.id)
        assert persisted_imported is not None
        assert persisted_imported[0].title == "Episódio Importado Colidente"
    finally:
        svc.telemetry.close()


def test_toggle_ab_comparison_records_undo_snapshot_and_supports_ctrl_z() -> None:
    """toggle_ab_comparison_impl deve registrar snapshot na pilha de Undo com rótulo explícito e permitir reversão."""
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()
    try:
        proj = state.project
        proj.settings.ab_slots = {}
        proj.settings.master_gain_db = 0.0

        # Salva estado A e alterna para B
        r1 = toggle_ab_comparison_impl(proj, state.audio_engine, "MIXER")
        assert r1["ok"] is True
        assert r1["active_slot"] == "B"
        assert len(state.undo_stack) >= 1
        assert state.undo_stack[-1]["label"], "Rótulo de Undo em toggle_ab_comparison_impl deve ser não-nulo"

        # Altera ganho no slot B e alterna de volta para A
        proj.settings.master_gain_db = -6.0
        undo_before_switch = len(state.undo_stack)
        r2 = toggle_ab_comparison_impl(proj, state.audio_engine, "MIXER")
        assert r2["ok"] is True
        assert r2["active_slot"] == "A"
        assert pytest.approx(proj.settings.master_gain_db, abs=1e-4) == 0.0
        assert len(state.undo_stack) == undo_before_switch + 1
        top_entry = state.undo_stack[-1]
        assert isinstance(top_entry["label"], str) and len(top_entry["label"].strip()) > 0
        # Snapshot no topo deve capturar o estado ANTERIOR à alternância (-6.0 dB no slot B) para Ctrl+Z restaurar
        assert pytest.approx(top_entry["snapshot"]["settings"]["master_gain_db"], abs=1e-4) == -6.0
    finally:
        state.open_project("demo")


def test_anchor_sfx_rolls_back_undo_stack_when_anchor_fails() -> None:
    """Se anchor_sfx_to_word lançar exceção, nenhum snapshot fantasma deve permanecer em undo_stack."""
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()
    try:
        # Coloca uma entrada legítima anterior e um redo pendente para provar restauração exata
        state.push_undo("Mutação anterior válida")
        state.redo_stack = [{"label": "Redo preservado", "snapshot": state.project.model_dump()}]
        undo_before = len(state.undo_stack)
        redo_before = list(state.redo_stack)

        fake_candidate = {
            "id": "sfx-fake",
            "name": "Explosão Fake",
            "path": "assets/sfx_library/fake.wav",
            "sync_point_ms": 0,
        }
        req = AnchorSfxRequest(sfx_id="sfx-fake", word_id="w-inexistente")

        with (
            patch("backend.routes.transport_sfx_routes.resolve_sfx_candidate", return_value=(fake_candidate, None)),
            patch.object(
                state.audio_engine,
                "anchor_sfx_to_word",
                side_effect=RuntimeError("Falha simulada de ancoragem"),
            ),
        ):
            with pytest.raises(RuntimeError, match="Falha simulada de ancoragem"):
                anchor_sfx(req)

        assert len(state.undo_stack) == undo_before
        assert state.undo_stack[-1]["label"] == "Mutação anterior válida"
        assert len(state.redo_stack) == len(redo_before)
        assert state.redo_stack[0]["label"] == "Redo preservado"
    finally:
        state.open_project("demo")
