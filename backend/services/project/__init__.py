# Role: service
"""Subpacote modular do serviço de projetos do Echosphere Studio."""

from __future__ import annotations

from backend.services.project.autosave_config_policy import (
    AUTOSAVE_MODES,
    apply_inherited_settings,
    build_initial_project_model,
    build_project_list_items,
    clear_legacy_acoustic_markers,
    format_elapsed_autosave_label,
    is_demo_project_target,
    resolve_autosave_mode_info,
    select_backup_entry,
    select_target_autosave_mode,
)
from backend.services.project.project_backup_io_service import (
    create_rotational_backup,
    export_project_to_json_file,
    get_autosave_status,
    import_project_from_json_file,
    list_backups,
    prune_orphan_backups,
    restore_backup,
    update_autosave_config,
)
from backend.services.project.project_conflict_service import (
    ingest_stray_json_projects,
    quarantine_conflict_file,
)
from backend.services.project.project_lifecycle_service import (
    auto_save,
    create_new_project,
    list_projects,
    open_builtin_demo,
    open_project,
    save_project,
)
from backend.services.project.project_pointer_service import (
    find_most_recent_saved_project,
    load_last_project_pointer,
    restore_last_project,
    save_last_project_pointer,
)

__all__ = [
    "AUTOSAVE_MODES",
    "apply_inherited_settings",
    "auto_save",
    "build_initial_project_model",
    "build_project_list_items",
    "clear_legacy_acoustic_markers",
    "create_new_project",
    "create_rotational_backup",
    "export_project_to_json_file",
    "find_most_recent_saved_project",
    "format_elapsed_autosave_label",
    "get_autosave_status",
    "import_project_from_json_file",
    "ingest_stray_json_projects",
    "is_demo_project_target",
    "list_backups",
    "list_projects",
    "load_last_project_pointer",
    "open_builtin_demo",
    "open_project",
    "prune_orphan_backups",
    "quarantine_conflict_file",
    "resolve_autosave_mode_info",
    "restore_backup",
    "restore_last_project",
    "save_last_project_pointer",
    "save_project",
    "select_backup_entry",
    "select_target_autosave_mode",
    "update_autosave_config",
]
