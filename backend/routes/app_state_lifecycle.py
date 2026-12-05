# Role: service
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.services.project.project_lifecycle_service import auto_save as _lifecycle_auto_save


class AppStateLifecycleMixin:
    """Métodos de ciclo de vida de projetos e persistência de estado do Echosphere Studio."""

    def _refresh_mix_on_project_load(self) -> None:
        self.audio_engine.invalidate_mix_cache()
        self.audio_engine._sync_line_durations_and_prevent_overlap(self.project)

    def _flush_persistence_worker_unlocked(self) -> None:
        worker = getattr(self, "_persistence_worker", None)
        if worker is not None:
            worker.flush()

    def create_new_project(self, title: str) -> Tuple[Any, Path, str]:
        self._flush_persistence_worker_unlocked()
        with self._lock:
            self._last_undo_coalesce = (None, 0.0)
            new_proj, path, spoken = self.project_service.create_new_project(
                title, current_settings=self.project.settings
            )
            self.project = new_proj
            self.current_project_path = path
            self.undo_stack.clear()
            self.redo_stack.clear()
            self._sync_undo_redo_to_sqlite()
            self._refresh_mix_on_project_load()
        self._flush_persistence_worker_unlocked()
        return new_proj, path, spoken

    def save_project(self, title: Optional[str] = None) -> Tuple[Path, str]:
        self._flush_persistence_worker_unlocked()
        with self._lock:
            path, spoken = self.project_service.save_project(
                self.project, target_title=title, is_auto_save=False
            )
            self.current_project_path = path
            self._sync_undo_redo_to_sqlite()
        self._flush_persistence_worker_unlocked()
        return path, spoken

    def auto_save(self, force: bool = False, reason: str = "STATE_MUTATION") -> Optional[Path]:
        if force:
            self._flush_persistence_worker_unlocked()
        with self._lock:
            if not force and not getattr(self.project.settings, "auto_save_enabled", True):
                return None
            if self.current_project_path is None and self.project.id == "proj-echosphere-demo":
                return None
            captured_path = self.current_project_path
            worker = getattr(self, "_persistence_worker", None)
            if force or worker is None or captured_path is None:
                need_pre_flush = (not force) and (worker is not None)
                if not need_pre_flush:
                    return _lifecycle_auto_save(
                        self.project_service,
                        self.project,
                        force=force,
                        reason=reason,
                        target_path=captured_path,
                    )
            else:
                need_pre_flush = False
                proj_copy = self.project.model_copy(deep=True)
        if need_pre_flush:
            self._flush_persistence_worker_unlocked()
            with self._lock:
                return _lifecycle_auto_save(
                    self.project_service,
                    self.project,
                    force=force,
                    reason=reason,
                    target_path=self.current_project_path,
                )
        # Dispara o agendamento fora do lock principal preservando o snapshot e o caminho alvo fixos.
        worker.schedule_autosave(
            lambda p_snap=proj_copy, r_str=reason, t_path=captured_path: _lifecycle_auto_save(
                self.project_service,
                p_snap,
                force=False,
                reason=r_str,
                target_path=t_path,
            )
        )
        return captured_path

    def restore_backup(
        self,
        target_backup: str = "latest",
        active_panel: str = "SETTINGS",
        push_undo: bool = True,
    ) -> Tuple[Any, Path, str]:
        self._flush_persistence_worker_unlocked()
        with self._lock:
            self._last_undo_coalesce = (None, 0.0)
            saved_redo: Optional[List[Dict[str, Any]]] = None
            if push_undo:
                saved_redo = self.push_undo("Restauração de backup automático")
            try:
                restored, path, spoken = self.project_service.restore_backup(
                    self.project,
                    target_backup=target_backup,
                    current_settings=self.project.settings,
                    active_panel=active_panel,
                )
            except Exception:
                if push_undo:
                    self.rollback_last_undo(saved_redo, expected_label="Restauração de backup automático")
                raise
            self.project = restored
            self.current_project_path = path
            self._sync_undo_redo_to_sqlite()
            self.elevenlabs.hydrate_project_from_cache(self.project)
            self._refresh_mix_on_project_load()
        self._flush_persistence_worker_unlocked()
        return restored, path, spoken

    def list_projects(self) -> List[Dict[str, Any]]:
        return self.project_service.list_projects(active_project_id=self.project.id)

    def open_project(self, target: str) -> Tuple[Any, Optional[Path], str]:
        self._flush_persistence_worker_unlocked()
        with self._lock:
            self._last_undo_coalesce = (None, 0.0)
            proj, path, spoken = self.project_service.open_project(
                target, current_settings=self.project.settings
            )
            self.project = proj
            self.current_project_path = path
            if self.project.settings.agent_diagnostic_enabled and not self.telemetry.enabled:
                self.telemetry.set_enabled(True, reason="Ativado pelas configurações do projeto")
                self.diag_daemon.start(
                    get_project_cb=lambda: self.project,
                    audio_engine=self.audio_engine,
                    command_parser=self.cmd_parser,
                )
            self.undo_stack, self.redo_stack = self.project_service.snapshot_repo.load_undo_redo_stacks(
                self.project.id
            )
            self.elevenlabs.hydrate_project_from_cache(self.project)
            self._refresh_mix_on_project_load()
            return proj, path, spoken

    def activate_imported_project(self, proj: Any) -> Any:
        """Substitui o projeto ativo após importação de pacote sincronizando caminho, pilhas de Undo/Redo e cache."""
        self._flush_persistence_worker_unlocked()
        with self._lock:
            self._last_undo_coalesce = (None, 0.0)
            self.project = proj
            self.current_project_path = self.project_service.current_project_path
            if self.project.settings.agent_diagnostic_enabled and not self.telemetry.enabled:
                self.telemetry.set_enabled(True, reason="Ativado pelas configurações do projeto")
                self.diag_daemon.start(
                    get_project_cb=lambda: self.project,
                    audio_engine=self.audio_engine,
                    command_parser=self.cmd_parser,
                )
            self.undo_stack, self.redo_stack = self.project_service.snapshot_repo.load_undo_redo_stacks(
                self.project.id
            )
            self.elevenlabs.hydrate_project_from_cache(self.project)
            self._refresh_mix_on_project_load()
            return proj

    def close(self) -> None:
        if hasattr(self, "_persistence_worker") and self._persistence_worker is not None:
            self._persistence_worker.close()
        if hasattr(self, "diag_daemon") and self.diag_daemon is not None:
            self.diag_daemon.stop()
        if hasattr(self, "audio_engine") and self.audio_engine is not None:
            self.audio_engine.close()
        if hasattr(self, "telemetry") and self.telemetry is not None:
            self.telemetry.close()
