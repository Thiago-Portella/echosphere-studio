# Role: port
"""Fachada pública da camada de persistência SQLite do Echosphere Studio (`data/echosphere.db`)."""

from backend.storage.app_kv_repository import SqliteAppKvRepository
from backend.storage.json_to_sqlite_migrator import JsonToSqliteMigrator
from backend.storage.project_repository import SqliteProjectRepository
from backend.storage.project_serializer import (
    compute_structural_hash,
    deserialize_project_from_rows,
    serialize_project_to_rows,
    slugify_project_title,
)
from backend.storage.snapshot_repository import SqliteSnapshotRepository
from backend.storage.sqlite_connection import SqliteConnectionManager

__all__ = [
    "SqliteConnectionManager",
    "SqliteProjectRepository",
    "SqliteSnapshotRepository",
    "SqliteAppKvRepository",
    "JsonToSqliteMigrator",
    "compute_structural_hash",
    "serialize_project_to_rows",
    "deserialize_project_from_rows",
    "slugify_project_title",
]
