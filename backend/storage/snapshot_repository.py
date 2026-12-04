# Role: adapter
"""Repositório SQLite para pontos de restauração rotativos e pilhas de Undo/Redo (`project_snapshots`)."""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional, Tuple

from backend.models.project import ProjectModel
from backend.storage.project_serializer import compute_structural_hash, slugify_project_title
from backend.storage.sqlite_connection import SqliteConnectionManager


class SqliteSnapshotRepository:
    """Gerencia backups rotativos (`BACKUP`) e pilhas de `Undo/Redo` (`UNDO`/`REDO`) em `project_snapshots`."""

    def __init__(self, conn_mgr: SqliteConnectionManager) -> None:
        self.conn_mgr = conn_mgr
        self._seq_counter = 0

    def create_rotational_backup(
        self,
        project: ProjectModel,
        slug: str,
        reason: str = "AUTO_SAVE",
        max_keep: int = 10,
        created_at_ms: Optional[int] = None,
        backup_id: Optional[str] = None,
    ) -> Optional[str]:
        clean_slug = slug.replace(".echo.json", "").strip() or slugify_project_title(project.title)
        struct_hash = compute_structural_hash(project)

        with self.conn_mgr.connection() as conn:
            if reason != "MANUAL_SAVE" and backup_id is None:
                last_row = conn.execute(
                    """
                    SELECT structural_hash FROM project_snapshots
                    WHERE project_id = ? AND kind = 'BACKUP'
                    ORDER BY created_at_ms DESC, seq_order DESC LIMIT 1
                    """,
                    (project.id,),
                ).fetchone()
                if last_row and str(last_row["structural_hash"]) == struct_hash:
                    return None

            self._seq_counter += 1
            now_ts = int(created_at_ms if created_at_ms is not None else time.time() * 1000)
            snap_id = backup_id or f"bkp-{now_ts}-{self._seq_counter:04d}"
            scene_count = sum(len(a.scenes) for a in project.acts)
            line_count = sum(len(sc.lines) for a in project.acts for sc in a.scenes)

            conn.execute(
                """
                INSERT OR REPLACE INTO project_snapshots (
                    snapshot_id, project_id, slug, kind, seq_order, label,
                    structural_hash, scene_count, line_count, created_at_ms, payload_json
                ) VALUES (?, ?, ?, 'BACKUP', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snap_id, project.id, clean_slug, self._seq_counter, reason,
                    struct_hash, scene_count, line_count, now_ts, project.model_dump_json(),
                ),
            )
            keep_limit = max(1, min(50, int(max_keep or 10)))
            rows = conn.execute(
                "SELECT snapshot_id FROM project_snapshots WHERE project_id = ? AND kind = 'BACKUP' ORDER BY created_at_ms DESC, seq_order DESC, snapshot_id DESC",
                (project.id,),
            ).fetchall()
            for old_row in rows[keep_limit:]:
                conn.execute("DELETE FROM project_snapshots WHERE snapshot_id = ?", (old_row["snapshot_id"],))
            return snap_id

    def list_backups(self, project_id: str, slug: str) -> List[Dict[str, Any]]:
        clean_slug = slug.replace(".echo.json", "").strip()
        with self.conn_mgr.connection() as conn:
            rows = conn.execute(
                """
                SELECT snapshot_id, project_id, slug, label, scene_count, line_count, created_at_ms
                FROM project_snapshots
                WHERE (slug = ? OR project_id = ?) AND kind = 'BACKUP'
                ORDER BY created_at_ms DESC, snapshot_id DESC
                """,
                (clean_slug, project_id),
            ).fetchall()
        return [
            {
                "backup_id": str(r["snapshot_id"]),
                "filename": f"{r['snapshot_id']}.echo.json",
                "project_id": str(r["project_id"]),
                "slug": str(r["slug"]),
                "created_at_ms": int(r["created_at_ms"]),
                "reason": str(r["label"] or "AUTO_SAVE"),
                "scene_count": int(r["scene_count"]),
                "line_count": int(r["line_count"]),
            }
            for r in rows
        ]

    def load_backup_model(self, snapshot_id: str) -> Optional[ProjectModel]:
        clean_id = snapshot_id.replace(".echo.json", "").strip()
        with self.conn_mgr.connection() as conn:
            row = conn.execute(
                "SELECT payload_json FROM project_snapshots WHERE snapshot_id = ? AND kind = 'BACKUP'",
                (clean_id,),
            ).fetchone()
        if row is None:
            return None
        raw = json.loads(row["payload_json"])
        proj_dict = raw.get("project", raw) if isinstance(raw, dict) else raw
        return ProjectModel.model_validate(proj_dict)

    def prune_orphan_backups(self, valid_slugs: set[str], valid_project_ids: Optional[set[str]] = None) -> None:
        with self.conn_mgr.connection() as conn:
            rows = conn.execute(
                "SELECT snapshot_id, slug, project_id FROM project_snapshots WHERE kind = 'BACKUP'"
            ).fetchall()
            for r in rows:
                slug_val = str(r["slug"])
                pid_val = str(r["project_id"])
                is_orphan_slug = slug_val not in valid_slugs
                is_orphan_pid = (pid_val not in valid_project_ids) if valid_project_ids is not None else is_orphan_slug
                if is_orphan_slug and is_orphan_pid:
                    conn.execute("DELETE FROM project_snapshots WHERE snapshot_id = ?", (r["snapshot_id"],))

    def save_undo_redo_stacks(
        self,
        project_id: str,
        undo_stack: List[Dict[str, Any]],
        redo_stack: List[Dict[str, Any]],
        slug: str = "",
        max_depth: int = 50,
    ) -> None:
        if not project_id or project_id == "proj-echosphere-demo":
            return
        clean_slug = slug.replace(".echo.json", "").strip() or project_id
        now_ms = int(time.time() * 1000)

        with self.conn_mgr.connection() as conn:
            conn.execute("DELETE FROM project_snapshots WHERE project_id = ? AND kind IN ('UNDO', 'REDO')", (project_id,))
            rows: List[Tuple[Any, ...]] = []
            for kind_name, stack in (("UNDO", undo_stack[-max_depth:]), ("REDO", redo_stack[-max_depth:])):
                for idx, entry in enumerate(stack):
                    rows.append((
                        f"{kind_name.lower()}-{project_id}-{idx:04d}", project_id, clean_slug,
                        kind_name, idx, str(entry.get("label", "Alteração")), "", 1, 1,
                        now_ms + idx, json.dumps(entry.get("snapshot", {}), ensure_ascii=False),
                    ))
            if rows:
                conn.executemany(
                    """
                    INSERT INTO project_snapshots (
                        snapshot_id, project_id, slug, kind, seq_order, label,
                        structural_hash, scene_count, line_count, created_at_ms, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )

    def load_undo_redo_stacks(self, project_id: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        if not project_id or project_id == "proj-echosphere-demo":
            return [], []
        with self.conn_mgr.connection() as conn:
            u_rows = conn.execute(
                "SELECT label, payload_json FROM project_snapshots WHERE project_id = ? AND kind = 'UNDO' ORDER BY seq_order ASC",
                (project_id,),
            ).fetchall()
            r_rows = conn.execute(
                "SELECT label, payload_json FROM project_snapshots WHERE project_id = ? AND kind = 'REDO' ORDER BY seq_order ASC",
                (project_id,),
            ).fetchall()
        undo_stack = [{"label": str(r["label"]), "snapshot": json.loads(r["payload_json"])} for r in u_rows]
        redo_stack = [{"label": str(r["label"]), "snapshot": json.loads(r["payload_json"])} for r in r_rows]
        return undo_stack, redo_stack

    def append_undo_entry(
        self,
        project_id: str,
        slug: str,
        label: str,
        snapshot: Dict[str, Any],
        max_depth: int = 50,
    ) -> None:
        """Insere apenas 1 entrada incremental de UNDO, limpa REDO e poda acima de `max_depth`."""
        if not project_id or project_id == "proj-echosphere-demo":
            return
        clean_slug = slug.replace(".echo.json", "").strip() or project_id
        now_ms = int(time.time() * 1000)
        payload_str = json.dumps(snapshot or {}, ensure_ascii=False)
        with self.conn_mgr.connection() as conn:
            conn.execute("DELETE FROM project_snapshots WHERE project_id = ? AND kind = 'REDO'", (project_id,))
            row_max = conn.execute(
                "SELECT COALESCE(MAX(seq_order), -1) AS m_seq FROM project_snapshots WHERE project_id = ? AND kind = 'UNDO'",
                (project_id,),
            ).fetchone()
            next_seq = int(row_max["m_seq"] if row_max is not None else -1) + 1
            snap_id = f"undo-{project_id}-{next_seq:08d}"
            conn.execute(
                """
                INSERT OR REPLACE INTO project_snapshots (
                    snapshot_id, project_id, slug, kind, seq_order, label,
                    structural_hash, scene_count, line_count, created_at_ms, payload_json
                ) VALUES (?, ?, ?, 'UNDO', ?, ?, '', 1, 1, ?, ?)
                """,
                (snap_id, project_id, clean_slug, next_seq, str(label or "Alteração"), now_ms, payload_str),
            )
            excess = conn.execute(
                "SELECT snapshot_id FROM project_snapshots WHERE project_id = ? AND kind = 'UNDO' ORDER BY seq_order DESC LIMIT -1 OFFSET ?",
                (project_id, max(1, int(max_depth))),
            ).fetchall()
            if excess:
                conn.executemany(
                    "DELETE FROM project_snapshots WHERE snapshot_id = ?",
                    [(r["snapshot_id"],) for r in excess],
                )

    def update_latest_undo_label(self, project_id: str, label: str) -> None:
        """Atualiza apenas o rótulo da entrada mais recente de UNDO após coalescência."""
        if not project_id or project_id == "proj-echosphere-demo":
            return
        with self.conn_mgr.connection() as conn:
            row = conn.execute(
                "SELECT snapshot_id FROM project_snapshots WHERE project_id = ? AND kind = 'UNDO' ORDER BY seq_order DESC LIMIT 1",
                (project_id,),
            ).fetchone()
            if row is not None:
                conn.execute(
                    "UPDATE project_snapshots SET label = ? WHERE snapshot_id = ?",
                    (str(label or "Alteração"), row["snapshot_id"]),
                )
