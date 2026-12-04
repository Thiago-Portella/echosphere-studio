# Role: service
"""Serviço de Armazenamento e Gerenciamento de Projetos do Echosphere Studio sobre SQLite (`data/echosphere.db`)."""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from backend.models.project import AccessibilitySettings, ProjectModel
from backend.services.project import (
    AUTOSAVE_MODES as _AUTOSAVE_MODES,
    auto_save as _auto_save,
    clear_legacy_acoustic_markers as _clear_legacy_acoustic_markers,
    create_new_project as _create_new_project,
    create_rotational_backup as _create_rotational_backup,
    export_project_to_json_file as _export_project_to_json_file,
    find_most_recent_saved_project as _find_most_recent_saved_project,
    get_autosave_status as _get_autosave_status,
    import_project_from_json_file as _import_project_from_json_file,
    ingest_stray_json_projects as _ingest_stray_json_projects,
    list_backups as _list_backups,
    list_projects as _list_projects,
    load_last_project_pointer as _load_last_project_pointer,
    open_builtin_demo as _open_builtin_demo,
    open_project as _open_project,
    prune_orphan_backups as _prune_orphan_backups,
    quarantine_conflict_file as _quarantine_conflict_file,
    resolve_autosave_mode_info as _resolve_autosave_mode_info,
    restore_backup as _restore_backup,
    restore_last_project as _restore_last_project,
    save_last_project_pointer as _save_last_project_pointer,
    save_project as _save_project,
    update_autosave_config as _update_autosave_config,
)
from backend.storage import (
    JsonToSqliteMigrator,
    SqliteAppKvRepository,
    SqliteConnectionManager,
    SqliteProjectRepository,
    SqliteSnapshotRepository,
    compute_structural_hash,
    slugify_project_title,
)

if TYPE_CHECKING:
    from backend.services.agent_telemetry import AgentTelemetryService
    from backend.services.demo_generator import DemoAssetGenerator

logger = logging.getLogger(__name__)
AUTOSAVE_MODES: List[Dict[str, Any]] = _AUTOSAVE_MODES


def slugify(text: str) -> str:
    """Gera um slug ASCII limpo para identificadores de projeto."""
    return slugify_project_title(text)


class ProjectStorageService:
    """Orquestra persistência relacional de projetos, backups rotativos e exportação/importação sob demanda."""

    AUTOSAVE_MODES: List[Dict[str, Any]] = _AUTOSAVE_MODES

    def __init__(
        self,
        base_dir: Path,
        telemetry: Optional[AgentTelemetryService] = None,
        demo_gen: Optional[DemoAssetGenerator] = None,
        conn_mgr: Optional[SqliteConnectionManager] = None,
    ) -> None:
        self.base_dir = base_dir
        if telemetry is None:
            from backend.services.agent_telemetry import AgentTelemetryService as _TelemetrySvc
            telemetry = _TelemetrySvc(base_dir)
        if demo_gen is None:
            from backend.services.demo_generator import DemoAssetGenerator as _DemoGen
            demo_gen = _DemoGen(base_dir)
        self.telemetry = telemetry
        self.demo_gen = demo_gen
        self.projects_dir = base_dir / "projects"
        self.data_dir = base_dir / "data"
        self.backups_dir = self.data_dir / "autosave_backups"
        self.last_project_file = self.data_dir / "last_project.json"
        self._lock = threading.RLock()

        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)

        env_db = os.environ.get("ECHOSPHERE_WORKER_DB_PATH", "").strip()
        default_root_data = Path(__file__).resolve().parent.parent.parent / "data"
        db_target = Path(env_db) if (env_db and self.data_dir.resolve() == default_root_data.resolve()) else (self.data_dir / "echosphere.db")
        self.conn_mgr = conn_mgr or SqliteConnectionManager(db_target)
        self.project_repo = SqliteProjectRepository(self.conn_mgr)
        self.snapshot_repo = SqliteSnapshotRepository(self.conn_mgr)
        self.kv_repo = SqliteAppKvRepository(self.conn_mgr)
        self.migrator = JsonToSqliteMigrator(base_dir, self.conn_mgr)
        self.migrator.migrate_all(cleanup_legacy_files=True)

        self.current_project_path: Optional[Path] = None
        self.last_auto_save_at: Optional[float] = None
        self.auto_save_count: int = 0

    def _virtual_project_path(self, slug: str) -> Path:
        clean_slug = slug.replace(".echo.json", "").strip() or "projeto"
        return (self.projects_dir / f"{clean_slug}.echo.json").resolve()

    def _quarantine_conflict_file(
        self,
        src_path: Path,
        reason: str,
        project_id: Optional[str] = None,
        slug: Optional[str] = None,
    ) -> Path:
        return _quarantine_conflict_file(self, src_path, reason, project_id=project_id, slug=slug)

    def _ingest_stray_json_projects(self) -> None:
        _ingest_stray_json_projects(self)

    def save_last_project_pointer(self, project: ProjectModel, file_path: Optional[Path] = None) -> None:
        _save_last_project_pointer(self, project, file_path)

    def load_last_project_pointer(self) -> Optional[Dict[str, Any]]:
        return _load_last_project_pointer(self)

    @staticmethod
    def clear_legacy_acoustic_markers(project: ProjectModel) -> None:
        _clear_legacy_acoustic_markers(project)

    def find_most_recent_saved_project(self) -> Optional[Tuple[ProjectModel, Path]]:
        return _find_most_recent_saved_project(self)

    def restore_last_project(self) -> Tuple[ProjectModel, Optional[Path]]:
        return _restore_last_project(self)

    def create_new_project(
        self,
        title: str,
        current_settings: Optional[AccessibilitySettings] = None,
    ) -> Tuple[ProjectModel, Path, str]:
        return _create_new_project(self, title, current_settings=current_settings)

    def _resolve_autosave_mode_info(self, project: ProjectModel) -> Dict[str, Any]:
        return _resolve_autosave_mode_info(project)

    def _prune_orphan_backups(self) -> None:
        _prune_orphan_backups(self)

    def _compute_structural_hash(self, project: ProjectModel) -> str:
        return compute_structural_hash(project)

    def _create_rotational_backup(
        self,
        project: ProjectModel,
        target_path: Path,
        reason: str = "AUTO_SAVE",
    ) -> Optional[Path]:
        return _create_rotational_backup(self, project, target_path, reason=reason)

    def save_project(
        self,
        project: ProjectModel,
        target_title: Optional[str] = None,
        is_auto_save: bool = False,
        reason: str = "MANUAL_SAVE",
    ) -> Tuple[Path, str]:
        return _save_project(self, project, target_title=target_title, is_auto_save=is_auto_save, reason=reason)

    def auto_save(
        self,
        project: ProjectModel,
        force: bool = False,
        reason: str = "STATE_MUTATION",
    ) -> Optional[Path]:
        return _auto_save(self, project, force=force, reason=reason)

    def list_backups(self, project: ProjectModel) -> List[Dict[str, Any]]:
        return _list_backups(self, project)

    def restore_backup(
        self,
        project: ProjectModel,
        target_backup: str = "latest",
        current_settings: Optional[AccessibilitySettings] = None,
        active_panel: str = "SETTINGS",
    ) -> Tuple[ProjectModel, Path, str]:
        return _restore_backup(
            self,
            project,
            target_backup=target_backup,
            current_settings=current_settings,
            active_panel=active_panel,
        )

    def update_autosave_config(
        self,
        project: ProjectModel,
        enabled: Optional[bool] = None,
        interval_sec: Optional[int] = None,
        mode: Optional[str] = None,
        direction: Optional[int] = None,
        max_backups: Optional[int] = None,
        active_panel: str = "SETTINGS",
    ) -> Dict[str, Any]:
        return _update_autosave_config(
            self,
            project,
            enabled=enabled,
            interval_sec=interval_sec,
            mode=mode,
            direction=direction,
            max_backups=max_backups,
            active_panel=active_panel,
        )

    def get_autosave_status(self, project: ProjectModel, active_panel: str = "SETTINGS") -> Dict[str, Any]:
        return _get_autosave_status(self, project, active_panel=active_panel)

    def list_projects(self, active_project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        return _list_projects(self, active_project_id=active_project_id)

    def open_project(
        self,
        target: str,
        current_settings: Optional[AccessibilitySettings] = None,
    ) -> Tuple[ProjectModel, Optional[Path], str]:
        return _open_project(self, target, current_settings=current_settings)

    def _open_builtin_demo(
        self,
        current_settings: Optional[AccessibilitySettings] = None,
    ) -> Tuple[ProjectModel, None, str]:
        return _open_builtin_demo(self, current_settings=current_settings)

    def export_project_to_json_file(self, project: ProjectModel, target_file: Path) -> Path:
        return _export_project_to_json_file(self, project, target_file)

    def import_project_from_json_file(
        self,
        source_file: Path,
        current_settings: Optional[AccessibilitySettings] = None,
        cleanup_if_inside_projects_dir: bool = True,
    ) -> Tuple[ProjectModel, Path, str]:
        return _import_project_from_json_file(
            self,
            source_file,
            current_settings=current_settings,
            cleanup_if_inside_projects_dir=cleanup_if_inside_projects_dir,
        )
