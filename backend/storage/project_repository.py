# Role: adapter
"""Repositório relacional de projetos (`projects`, `project_cast`, `acts`, `scenes`, `dialogue_lines`, `scene_events`)."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from backend.models.project import ProjectModel
from backend.storage.project_serializer import (
    deserialize_project_from_rows,
    serialize_project_to_rows,
    slugify_project_title,
)
from backend.storage.sqlite_connection import SqliteConnectionManager


class SqliteProjectRepository:
    """Persiste e consulta projetos nas 6 tabelas relacionais de `data/echosphere.db`."""

    def __init__(self, conn_mgr: SqliteConnectionManager) -> None:
        self.conn_mgr = conn_mgr

    def allocate_unique_slug(self, desired_slug: str, exclude_project_id: Optional[str] = None) -> str:
        base_slug = slugify_project_title(desired_slug)
        candidate = base_slug
        counter = 2
        with self.conn_mgr.connection() as conn:
            while True:
                row = conn.execute("SELECT id FROM projects WHERE slug = ?", (candidate,)).fetchone()
                if row is None or (exclude_project_id and row["id"] == exclude_project_id):
                    return candidate
                candidate = f"{base_slug}-{counter}"
                counter += 1

    def save_project(
        self,
        project: ProjectModel,
        slug: Optional[str] = None,
        modified_at: Optional[float] = None,
    ) -> str:
        ts = float(modified_at if modified_at is not None else time.time())
        with self.conn_mgr.connection() as conn:
            existing = conn.execute("SELECT id, slug FROM projects WHERE id = ?", (project.id,)).fetchone()
            if slug:
                clean_slug = slug.replace(".echo.json", "").strip()
            elif existing:
                clean_slug = str(existing["slug"])
            else:
                clean_slug = slugify_project_title(project.title)

            conflict = conn.execute(
                "SELECT id FROM projects WHERE slug = ? AND id != ?", (clean_slug, project.id)
            ).fetchone()
            if conflict is not None:
                clean_slug = self._find_free_slug_in_tx(conn, clean_slug, project.id)

            bundles = serialize_project_to_rows(project, clean_slug, ts)
            for tbl in ("project_cast", "scene_events", "dialogue_lines", "scenes", "acts"):
                conn.execute(f"DELETE FROM {tbl} WHERE project_id = ?", (project.id,))

            conn.execute(
                """
                INSERT INTO projects (
                    id, slug, title, sample_rate, target_lufs, cursor_ms,
                    selected_act_id, selected_scene_id, selected_line_id, selected_word_id,
                    selection_start_ms, selection_end_ms, last_generated_speaker,
                    scene_count, line_count, modified_at, settings_json, stems_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    slug=excluded.slug, title=excluded.title, sample_rate=excluded.sample_rate,
                    target_lufs=excluded.target_lufs, cursor_ms=excluded.cursor_ms,
                    selected_act_id=excluded.selected_act_id, selected_scene_id=excluded.selected_scene_id,
                    selected_line_id=excluded.selected_line_id, selected_word_id=excluded.selected_word_id,
                    selection_start_ms=excluded.selection_start_ms, selection_end_ms=excluded.selection_end_ms,
                    last_generated_speaker=excluded.last_generated_speaker, scene_count=excluded.scene_count,
                    line_count=excluded.line_count, modified_at=excluded.modified_at,
                    settings_json=excluded.settings_json, stems_json=excluded.stems_json
                """,
                bundles["project"],
            )
            conn.executemany(
                """
                INSERT INTO project_cast (
                    project_id, speaker_key, speaker, voice_id, voice_name, description,
                    stability, similarity_boost, style, spatial_preset, pan, gain_db,
                    fx_chain_json, voice_profile_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                bundles["cast"],
            )
            conn.executemany(
                "INSERT INTO acts (id, project_id, position, title) VALUES (?, ?, ?, ?)",
                bundles["acts"],
            )
            conn.executemany(
                """
                INSERT INTO scenes (
                    id, project_id, act_id, position, title, description, environment_preset, crossfade_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                bundles["scenes"],
            )
            conn.executemany(
                """
                INSERT INTO dialogue_lines (
                    id, project_id, scene_id, position, speaker, text, audio_path,
                    start_ms, end_ms, gain_db, pan, spatial_preset, emotion_cue,
                    stability_override, style_override, generation_source, last_char_cost,
                    cache_hash, is_recorded, take_id, speakers_json, last_generated_speaker,
                    spatial_explicitly_set, fx_explicitly_set, fx_chain_json, voice_tracks_json,
                    active_track_id, is_multi_track, take_mode_explicit, muted, chorus_alignment_mode,
                    custom_gap_ms, timing_explicitly_set, hygiene_mode, editor_notes_json, words_json, acoustic_markers_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                bundles["lines"],
            )
            conn.executemany(
                """
                INSERT INTO scene_events (
                    id, project_id, scene_id, position, name, layer, asset_path,
                    anchor_word_id, end_anchor_word_id, end_line_id,
                    offset_ms, sync_point_ms, duration_ms, gain_db, pan, pan_end, spatial_preset,
                    loop_scene, fade_in_ms, fade_out_ms, muted, entry_mode, pushed_ripple_ms, fx_chain_json, automation_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                bundles["events"],
            )
            return clean_slug

    @staticmethod
    def _find_free_slug_in_tx(conn: Any, desired: str, project_id: str) -> str:
        cand = desired
        idx = 2
        while True:
            row = conn.execute("SELECT id FROM projects WHERE slug = ? AND id != ?", (cand, project_id)).fetchone()
            if row is None:
                return cand
            cand = f"{desired}-{idx}"
            idx += 1

    def list_projects_metadata(self) -> List[Dict[str, Any]]:
        with self.conn_mgr.connection() as conn:
            rows = conn.execute(
                "SELECT id, slug, title, scene_count, line_count, modified_at FROM projects ORDER BY modified_at DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def list_projects(self, active_project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        return [
            {**row, "filename": f"{row['slug']}.echo.json", "is_active": active_project_id == row["id"]}
            for row in self.list_projects_metadata()
        ]

    def get_most_recent_project(self) -> Optional[Tuple[ProjectModel, str, float]]:
        with self.conn_mgr.connection() as conn:
            row = conn.execute(
                "SELECT id, slug, modified_at FROM projects WHERE id != 'proj-echosphere-demo' ORDER BY modified_at DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        loaded = self.load_project_exact(str(row["id"]))
        return (loaded[0], loaded[1], float(row["modified_at"])) if loaded else None

    @staticmethod
    def _clean_exact_key(query: Optional[str]) -> str:
        target = (query or "").strip()
        if not target:
            return ""
        stem = target.replace("\\", "/").split("/")[-1]
        return stem[: -len(".echo.json")].strip() if stem.endswith(".echo.json") else stem.strip()

    def _hydrate_project_row(self, conn: Any, proj_row: Any) -> Tuple[ProjectModel, str]:
        pid, slug = str(proj_row["id"]), str(proj_row["slug"])
        cast_rows = [dict(r) for r in conn.execute("SELECT * FROM project_cast WHERE project_id = ?", (pid,)).fetchall()]
        act_rows = [dict(r) for r in conn.execute("SELECT * FROM acts WHERE project_id = ? ORDER BY position ASC", (pid,)).fetchall()]
        scene_rows = [dict(r) for r in conn.execute("SELECT * FROM scenes WHERE project_id = ? ORDER BY position ASC", (pid,)).fetchall()]
        line_rows = [dict(r) for r in conn.execute("SELECT * FROM dialogue_lines WHERE project_id = ? ORDER BY position ASC", (pid,)).fetchall()]
        event_rows = [dict(r) for r in conn.execute("SELECT * FROM scene_events WHERE project_id = ? ORDER BY position ASC", (pid,)).fetchall()]
        return deserialize_project_from_rows(dict(proj_row), cast_rows, act_rows, scene_rows, line_rows, event_rows), slug

    def project_exists_exact(
        self, query_or_id: Optional[str] = None, slug: Optional[str] = None, *, project_id: Optional[str] = None,
    ) -> bool:
        """Verifica colisão exclusivamente por igualdade exata de `id` e/ou `slug`, sem `LIKE`."""
        clean_slug = self._clean_exact_key(slug)
        if project_id is None and slug is None:
            key = self._clean_exact_key(query_or_id)
            clauses, params = (["id = ?", "slug = ?"], [key, key]) if key else ([], [])
        else:
            clean_id = (project_id if project_id is not None else query_or_id or "").strip()
            clauses = (["id = ?"] if clean_id else []) + (["slug = ?"] if clean_slug else [])
            params = ([clean_id] if clean_id else []) + ([clean_slug] if clean_slug else [])
        if not clauses:
            return False
        with self.conn_mgr.connection() as conn:
            row = conn.execute(f"SELECT 1 FROM projects WHERE {' OR '.join(clauses)} LIMIT 1", tuple(params)).fetchone()
        return row is not None

    def load_project_exact(self, query: str) -> Optional[Tuple[ProjectModel, str]]:
        """Carrega projeto exclusivamente por igualdade exata (`id` ou `slug`), sem fallback `LIKE`."""
        key = self._clean_exact_key(query)
        if not key:
            return None
        with self.conn_mgr.connection() as conn:
            proj_row = conn.execute(
                "SELECT * FROM projects WHERE id = ? OR slug = ? ORDER BY modified_at DESC LIMIT 1", (key, key)
            ).fetchone()
            return self._hydrate_project_row(conn, proj_row) if proj_row is not None else None

    def load_project(self, query: str) -> Optional[Tuple[ProjectModel, str]]:
        """Carrega projeto por correspondência exata (`id`, `slug`, `title`) com fallback `LIKE` controlado."""
        target = (query or "").strip()
        if not target:
            return None
        stem = self._clean_exact_key(target)
        low, slug_cand = stem.lower(), slugify_project_title(stem)
        with self.conn_mgr.connection() as conn:
            proj_row = conn.execute(
                "SELECT * FROM projects WHERE id = ? OR slug = ? OR LOWER(slug) = ? OR slug = ? OR LOWER(title) = ? ORDER BY modified_at DESC LIMIT 1",
                (target, stem, low, slug_cand, target.lower()),
            ).fetchone()
            if proj_row is None:
                proj_row = conn.execute(
                    "SELECT * FROM projects WHERE LOWER(slug) LIKE ? OR LOWER(title) LIKE ? ORDER BY modified_at DESC LIMIT 1",
                    (f"%{low}%", f"%{target.lower()}%"),
                ).fetchone()
            return self._hydrate_project_row(conn, proj_row) if proj_row is not None else None

    def delete_project(self, project_id_or_slug: str) -> bool:
        stem = project_id_or_slug.replace(".echo.json", "").strip()
        with self.conn_mgr.connection() as conn:
            rows = conn.execute("SELECT id, slug FROM projects WHERE id = ? OR slug = ?", (stem, stem)).fetchall()
            ids = {stem, *(str(r["id"]) for r in rows)}
            slugs = {stem, *(str(r["slug"]) for r in rows)}
            p_marks = ",".join("?" for _ in ids)
            s_marks = ",".join("?" for _ in slugs)
            conn.execute(
                f"DELETE FROM project_snapshots WHERE project_id IN ({p_marks}) OR slug IN ({s_marks})",
                (*ids, *slugs),
            )
            cur = conn.execute("DELETE FROM projects WHERE id = ? OR slug = ?", (stem, stem))
            return cur.rowcount > 0
