# Role: adapter
"""Gerenciador de conexões e DDL do banco SQLite `data/echosphere.db` em modo WAL."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import sqlite3
import threading
from typing import Iterator

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY, slug TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
    sample_rate INTEGER NOT NULL DEFAULT 44100, target_lufs REAL NOT NULL DEFAULT -16.0,
    cursor_ms INTEGER NOT NULL DEFAULT 0, selected_act_id TEXT DEFAULT 'act-1',
    selected_scene_id TEXT DEFAULT 'scene-1', selected_line_id TEXT DEFAULT 'line-1',
    selected_word_id TEXT DEFAULT 'line-1-w-1', selection_start_ms INTEGER,
    selection_end_ms INTEGER, last_generated_speaker TEXT,
    scene_count INTEGER NOT NULL DEFAULT 1, line_count INTEGER NOT NULL DEFAULT 1,
    modified_at REAL NOT NULL, settings_json TEXT NOT NULL, stems_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_projects_modified_at ON projects(modified_at DESC);
CREATE INDEX IF NOT EXISTS idx_projects_slug ON projects(slug);

CREATE TABLE IF NOT EXISTS project_cast (
    project_id TEXT NOT NULL, speaker_key TEXT NOT NULL, speaker TEXT NOT NULL,
    voice_id TEXT NOT NULL, voice_name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
    stability REAL NOT NULL DEFAULT 0.5, similarity_boost REAL NOT NULL DEFAULT 0.75,
    style REAL NOT NULL DEFAULT 0.35, spatial_preset TEXT NOT NULL DEFAULT 'CENTER_CLOSE',
    pan REAL NOT NULL DEFAULT 0.0, gain_db REAL NOT NULL DEFAULT 0.0,
    fx_chain_json TEXT NOT NULL DEFAULT '[]', voice_profile_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (project_id, speaker_key),
    FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS acts (
    id TEXT NOT NULL, project_id TEXT NOT NULL, position INTEGER NOT NULL, title TEXT NOT NULL,
    PRIMARY KEY (project_id, id), FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS scenes (
    id TEXT NOT NULL, project_id TEXT NOT NULL, act_id TEXT NOT NULL,
    position INTEGER NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
    environment_preset TEXT NOT NULL DEFAULT 'Quarto Neutro', crossfade_ms INTEGER NOT NULL DEFAULT 1200,
    PRIMARY KEY (project_id, id), FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_scenes_project_act ON scenes(project_id, act_id, position);

CREATE TABLE IF NOT EXISTS dialogue_lines (
    id TEXT NOT NULL, project_id TEXT NOT NULL, scene_id TEXT NOT NULL, position INTEGER NOT NULL,
    speaker TEXT NOT NULL,
    text TEXT NOT NULL,
    audio_path TEXT,
    start_ms INTEGER NOT NULL DEFAULT 0,
    end_ms INTEGER NOT NULL DEFAULT 2500,
    gain_db REAL NOT NULL DEFAULT 0.0,
    pan REAL NOT NULL DEFAULT 0.0,
    spatial_preset TEXT NOT NULL DEFAULT 'CENTER_CLOSE',
    emotion_cue TEXT NOT NULL DEFAULT 'NEUTRO',
    stability_override REAL,
    style_override REAL,
    generation_source TEXT NOT NULL DEFAULT 'DEMO_SYNTH',
    last_char_cost INTEGER NOT NULL DEFAULT 0,
    cache_hash TEXT,
    is_recorded INTEGER NOT NULL DEFAULT 0,
    take_id TEXT,
    speakers_json TEXT NOT NULL DEFAULT '[]',
    last_generated_speaker TEXT,
    spatial_explicitly_set INTEGER NOT NULL DEFAULT 0,
    fx_explicitly_set INTEGER NOT NULL DEFAULT 0,
    fx_chain_json TEXT NOT NULL DEFAULT '[]',
    voice_tracks_json TEXT NOT NULL DEFAULT '[]',
    active_track_id TEXT,
    is_multi_track INTEGER NOT NULL DEFAULT 0,
    take_mode_explicit TEXT,
    muted INTEGER NOT NULL DEFAULT 0,
    chorus_alignment_mode TEXT,
    custom_gap_ms INTEGER,
    timing_explicitly_set INTEGER NOT NULL DEFAULT 0, hygiene_mode TEXT NOT NULL DEFAULT 'INHERIT',
    editor_notes_json TEXT NOT NULL DEFAULT '[]', words_json TEXT NOT NULL DEFAULT '[]',
    acoustic_markers_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (project_id, id), FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_lines_project_scene ON dialogue_lines(project_id, scene_id, position);
CREATE TABLE IF NOT EXISTS scene_events (
    id TEXT NOT NULL, project_id TEXT NOT NULL, scene_id TEXT NOT NULL, position INTEGER NOT NULL,
    name TEXT NOT NULL, layer TEXT NOT NULL DEFAULT 'SFX', asset_path TEXT NOT NULL,
    anchor_word_id TEXT, end_anchor_word_id TEXT, end_line_id TEXT,
    offset_ms INTEGER NOT NULL DEFAULT 0, sync_point_ms INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 1500, gain_db REAL NOT NULL DEFAULT 0.0,
    pan REAL NOT NULL DEFAULT 0.0, pan_end REAL, spatial_preset TEXT NOT NULL DEFAULT 'CENTER_CLOSE',
    loop_scene INTEGER NOT NULL DEFAULT 0, fade_in_ms INTEGER NOT NULL DEFAULT 20,
    fade_out_ms INTEGER NOT NULL DEFAULT 80, muted INTEGER NOT NULL DEFAULT 0,
    entry_mode TEXT NOT NULL DEFAULT 'RIPPLE', pushed_ripple_ms INTEGER NOT NULL DEFAULT 0,
    fx_chain_json TEXT NOT NULL DEFAULT '[]', automation_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (project_id, id), FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_events_project_scene ON scene_events(project_id, scene_id, position);

CREATE TABLE IF NOT EXISTS project_snapshots (
    snapshot_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    slug TEXT NOT NULL,
    kind TEXT NOT NULL,
    seq_order INTEGER NOT NULL DEFAULT 0,
    label TEXT NOT NULL DEFAULT '',
    structural_hash TEXT NOT NULL DEFAULT '',
    scene_count INTEGER NOT NULL DEFAULT 1,
    line_count INTEGER NOT NULL DEFAULT 1,
    created_at_ms INTEGER NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_snapshots_proj_kind ON project_snapshots(project_id, kind, seq_order DESC);
CREATE INDEX IF NOT EXISTS idx_snapshots_slug_kind ON project_snapshots(slug, kind, created_at_ms DESC);

CREATE TABLE IF NOT EXISTS elevenlabs_cache_meta (
    cache_key TEXT PRIMARY KEY,
    cache_hash TEXT NOT NULL,
    is_offline INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL DEFAULT 'LINE',
    speaker TEXT NOT NULL DEFAULT '',
    voice_id TEXT NOT NULL DEFAULT '',
    voice_name TEXT NOT NULL DEFAULT '',
    model_id TEXT NOT NULL DEFAULT '',
    emotion_cue TEXT NOT NULL DEFAULT 'NEUTRO',
    norm_text TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    words_json TEXT NOT NULL DEFAULT '[]',
    updated_at REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_eleven_cache_norm_text ON elevenlabs_cache_meta(is_offline, norm_text, updated_at DESC);

CREATE TABLE IF NOT EXISTS fx_chain_presets (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    plugins_json TEXT NOT NULL DEFAULT '[]',
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS ui_drafts (
    draft_key TEXT PRIMARY KEY,
    draft_value TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS app_config (
    config_key TEXT PRIMARY KEY,
    config_value_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""


class SqliteConnectionManager:
    """Gerencia conexões thread-safe ao banco SQLite `data/echosphere.db` em modo WAL."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        self.ensure_schema()

    def ensure_schema(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock:
            conn = self._open_raw_connection()
            try:
                conn.executescript(SCHEMA_SQL)
                existing_ev = {str(r["name"]) for r in conn.execute("PRAGMA table_info(scene_events)").fetchall()}
                for col_name, col_def in (
                    ("end_anchor_word_id", "end_anchor_word_id TEXT"),
                    ("end_line_id", "end_line_id TEXT"),
                    ("pan_end", "pan_end REAL"),
                    ("automation_json", "automation_json TEXT NOT NULL DEFAULT '[]'"),
                ):
                    if col_name not in existing_ev:
                        conn.execute(f"ALTER TABLE scene_events ADD COLUMN {col_def};")
                existing_ln = {str(r["name"]) for r in conn.execute("PRAGMA table_info(dialogue_lines)").fetchall()}
                for col_name, col_def in (
                    ("take_mode_explicit", "take_mode_explicit TEXT"),
                    ("muted", "muted INTEGER NOT NULL DEFAULT 0"),
                    ("hygiene_mode", "hygiene_mode TEXT NOT NULL DEFAULT 'INHERIT'"),
                ):
                    if col_name not in existing_ln:
                        conn.execute(f"ALTER TABLE dialogue_lines ADD COLUMN {col_def};")
                self._migrate_nullable_selection_cols(conn)
                conn.commit()
            finally:
                conn.close()

    @staticmethod
    def _migrate_nullable_selection_cols(conn: sqlite3.Connection) -> None:
        info = conn.execute("PRAGMA table_info(projects)").fetchall()
        if not any(r["name"].startswith("selected_") and r["notnull"] for r in info):
            return
        conn.execute("PRAGMA foreign_keys=OFF;")
        conn.execute(
            """
            CREATE TABLE projects_v2 (
                id TEXT PRIMARY KEY, slug TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
                sample_rate INTEGER NOT NULL DEFAULT 44100, target_lufs REAL NOT NULL DEFAULT -16.0,
                cursor_ms INTEGER NOT NULL DEFAULT 0, selected_act_id TEXT DEFAULT 'act-1',
                selected_scene_id TEXT DEFAULT 'scene-1', selected_line_id TEXT DEFAULT 'line-1',
                selected_word_id TEXT DEFAULT 'line-1-w-1', selection_start_ms INTEGER,
                selection_end_ms INTEGER, last_generated_speaker TEXT,
                scene_count INTEGER NOT NULL DEFAULT 1, line_count INTEGER NOT NULL DEFAULT 1,
                modified_at REAL NOT NULL, settings_json TEXT NOT NULL, stems_json TEXT NOT NULL
            );
            """
        )
        target_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(projects_v2)").fetchall()}
        common_cols = [str(r["name"]) for r in info if str(r["name"]) in target_cols]
        col_list = ", ".join(f'"{c}"' for c in common_cols)
        conn.execute(f"INSERT INTO projects_v2 ({col_list}) SELECT {col_list} FROM projects;")
        conn.executescript(
            """
            DROP TABLE projects;
            ALTER TABLE projects_v2 RENAME TO projects;
            CREATE INDEX IF NOT EXISTS idx_projects_modified_at ON projects(modified_at DESC);
            CREATE INDEX IF NOT EXISTS idx_projects_slug ON projects(slug);
            """
        )
        conn.execute("PRAGMA foreign_keys=ON;")

    def _open_raw_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=20.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=15000;")
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._open_raw_connection()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
