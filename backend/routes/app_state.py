# Role: service
from __future__ import annotations

import copy
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.engine.audio_engine import AudioEngine
from backend.engine.export_service import ExportService
from backend.routes.app_state_lifecycle import AppStateLifecycleMixin
from backend.services.agent_telemetry import (
    AgentTelemetryService,
    DiagnosticInspectionDaemon,
)
from backend.services.command_parser import NaturalCommandParser
from backend.services.demo_generator import DemoAssetGenerator
from backend.services.elevenlabs_service import ElevenLabsDialogueService
from backend.services.project_service import ProjectStorageService
from backend.services.sfx_librarian import SfxLibrarianService
from backend.services.undo_coalesce_policy import should_coalesce_undo
from backend.services.whisper_service import WhisperAlignmentService
from backend.storage.async_persistence_worker import AsyncPersistenceWorker


class AppState(AppStateLifecycleMixin):
    def __init__(self, base_dir: Path) -> None:
        self._lock = threading.RLock()
        self.base_dir = base_dir
        self.telemetry = AgentTelemetryService(base_dir)
        self.demo_gen = DemoAssetGenerator(base_dir)
        self.project_service = ProjectStorageService(base_dir, self.telemetry, self.demo_gen)
        self.project, self.current_project_path = self.project_service.restore_last_project()
        cli_debug = os.environ.get("ECHOSPHERE_DEBUG", "").strip().lower() in (
            "1",
            "true",
            "yes",
            "on",
        ) or any(arg in ("--debug", "--modo-debug", "-d") for arg in sys.argv)
        if cli_debug:
            self.project.settings.agent_diagnostic_enabled = True
            self.telemetry.set_enabled(
                True, reason="Iniciado em Modo Debug via flag de linha de comando (--debug)"
            )
        elif self.project.settings.agent_diagnostic_enabled and not self.telemetry.enabled:
            self.telemetry.set_enabled(
                True, reason="Ativado pelas configurações do projeto"
            )
        self.sfx_librarian = SfxLibrarianService(base_dir=base_dir, kv_repo=self.project_service.kv_repo)
        self.audio_engine = AudioEngine(base_dir)
        self.export_service = ExportService(base_dir=base_dir)
        self.whisper = WhisperAlignmentService()
        self.elevenlabs = ElevenLabsDialogueService(
            base_dir,
            self.audio_engine,
            self.telemetry,
            kv_repo=self.project_service.kv_repo,
        )
        self.project.settings.elevenlabs_api_key_configured = self.elevenlabs.has_api_key()
        self.elevenlabs.hydrate_project_from_cache(self.project)
        self.cmd_parser = NaturalCommandParser(
            self.audio_engine, self.sfx_librarian, self.telemetry, self.elevenlabs, app_state=self
        )
        self.available_plugins = self.audio_engine.vst_host.scan_available_plugins(
            self.project.settings.vst3_folders
        )
        # Servidor secundário de observabilidade na porta 8766
        self.diag_daemon = DiagnosticInspectionDaemon(
            self.telemetry, host="127.0.0.1", port=8766
        )
        if self.project.settings.agent_diagnostic_enabled and not os.environ.get("ECHOSPHERE_TEST_WORKER"):
            self.diag_daemon.start(
                get_project_cb=lambda: self.project,
                audio_engine=self.audio_engine,
                command_parser=self.cmd_parser,
            )
        self.audio_engine._sync_line_durations_and_prevent_overlap(self.project)
        self.audio_engine._mix_dirty = True
        self._persistence_worker = AsyncPersistenceWorker(debounce_sec=0.35)
        self._last_undo_coalesce: Tuple[Optional[str], float] = (None, 0.0)
        self.max_undo_depth: int = 50
        self.undo_stack, self.redo_stack = self.project_service.snapshot_repo.load_undo_redo_stacks(
            self.project.id
        )

    def _sync_undo_redo_to_sqlite(self) -> None:
        slug = (
            self.current_project_path.name.replace(".echo.json", "")
            if self.current_project_path is not None
            else ""
        )
        proj_id = self.project.id
        u_copy = list(self.undo_stack)
        r_copy = list(self.redo_stack)
        max_d = self.max_undo_depth

        def _run_sync() -> None:
            self.project_service.snapshot_repo.save_undo_redo_stacks(
                project_id=proj_id,
                undo_stack=u_copy,
                redo_stack=r_copy,
                slug=slug,
                max_depth=max_d,
            )

        if hasattr(self, "_persistence_worker") and self._persistence_worker is not None:
            self._persistence_worker.schedule_undo_full_sync(_run_sync)
        else:
            _run_sync()

    def push_undo(
        self,
        action_label: str,
        snapshot_override: Optional[Dict[str, Any]] = None,
        coalesce_key: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        with self._lock:
            if not hasattr(self, "undo_stack"):
                self.undo_stack = []
            if not hasattr(self, "redo_stack"):
                self.redo_stack = []
            saved_redo = list(self.redo_stack)
            now_ms = time.monotonic() * 1000.0
            last_key, last_ts = getattr(self, "_last_undo_coalesce", (None, 0.0))
            if (
                coalesce_key
                and snapshot_override is None
                and self.undo_stack
                and should_coalesce_undo(last_key, last_ts, coalesce_key, now_ms, window_ms=600.0)
            ):
                self.undo_stack[-1]["label"] = action_label
                self._last_undo_coalesce = (coalesce_key, now_ms)
                proj_id = self.project.id
                if hasattr(self, "_persistence_worker") and self._persistence_worker is not None:
                    self._persistence_worker.schedule_undo_op(
                        lambda pid=proj_id, lbl=action_label: self.project_service.snapshot_repo.update_latest_undo_label(pid, lbl)
                    )
                else:
                    self.project_service.snapshot_repo.update_latest_undo_label(proj_id, action_label)
                return saved_redo

            snapshot = (
                copy.deepcopy(snapshot_override)
                if snapshot_override is not None
                else copy.deepcopy(self.project.model_dump())
            )
            self.undo_stack.append({"label": action_label, "snapshot": snapshot})
            if len(self.undo_stack) > self.max_undo_depth:
                self.undo_stack.pop(0)
            self.redo_stack.clear()
            self._last_undo_coalesce = (coalesce_key, now_ms) if coalesce_key else (None, 0.0)

            slug = (
                self.current_project_path.name.replace(".echo.json", "")
                if self.current_project_path is not None
                else ""
            )
            proj_id = self.project.id
            max_d = self.max_undo_depth

            def _append_sql() -> None:
                self.project_service.snapshot_repo.append_undo_entry(
                    project_id=proj_id,
                    slug=slug,
                    label=action_label,
                    snapshot=snapshot,
                    max_depth=max_d,
                )

            if hasattr(self, "_persistence_worker") and self._persistence_worker is not None:
                self._persistence_worker.schedule_undo_op(_append_sql)
            else:
                _append_sql()
            return saved_redo

    def rollback_last_undo(
        self,
        saved_redo: Optional[List[Dict[str, Any]]] = None,
        expected_label: Optional[str] = None,
    ) -> bool:
        with self._lock:
            if not getattr(self, "undo_stack", None):
                return False
            if expected_label is not None and self.undo_stack[-1].get("label") != expected_label:
                return False
            self.undo_stack.pop()
            if saved_redo is not None:
                self.redo_stack = list(saved_redo)
            self._last_undo_coalesce = (None, 0.0)
            self._sync_undo_redo_to_sqlite()
            return True


_live_state: Optional[AppState] = None


def set_app_state(instance: AppState) -> AppState:
    global _live_state
    _live_state = instance
    parser = getattr(instance, "cmd_parser", None)
    if parser is not None and getattr(parser, "_app_state", None) is instance and hasattr(parser, "bind_live_app_state_resolver"):
        parser.bind_live_app_state_resolver(get_app_state)
    bm = sys.modules.get("backend.main")
    if bm is not None and hasattr(bm, "state") and not isinstance(bm.state, LiveAppStateProxy):
        bm.state = instance
    return instance


def get_app_state() -> AppState:
    bm = sys.modules.get("backend.main")
    if bm is not None and hasattr(bm, "state") and not isinstance(bm.state, LiveAppStateProxy):
        return bm.state
    if _live_state is None:
        raise RuntimeError("AppState ainda não foi inicializado via set_app_state().")
    return _live_state


class LiveAppStateProxy:
    """Proxy não-circular que delega acessos ao estado vivo ou monkeypatches em backend.main.state."""

    def __getattr__(self, name: str) -> Any:
        return getattr(get_app_state(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(get_app_state(), name, value)

    def __delattr__(self, name: str) -> None:
        delattr(get_app_state(), name)

    def __eq__(self, other: object) -> bool:
        target = get_app_state()
        if isinstance(other, LiveAppStateProxy):
            other = get_app_state()
        return bool(target == other)

    def __dir__(self) -> List[str]:
        return dir(get_app_state())

    def __repr__(self) -> str:
        return repr(get_app_state())


state = LiveAppStateProxy()
