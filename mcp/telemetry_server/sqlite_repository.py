# Role: adapter
from __future__ import annotations

from contextlib import closing
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional
from backend.services.telemetry_models import sanitize_secrets_in_data
from backend.services.telemetry_sqlite_store import TelemetrySqliteStore, resolve_telemetry_db_path


class TelemetrySqliteRepository:
    """Repositório de leitura e auditoria de telemetria sobre banco SQLite em modo somente-leitura e WAL."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.db_path = resolve_telemetry_db_path(self.base_dir)
        self._store: Optional[TelemetrySqliteStore] = None

    def _ensure_store(self) -> TelemetrySqliteStore:
        if self._store is None:
            self._store = TelemetrySqliteStore(self.db_path)
        return self._store

    def _get_connection(self) -> sqlite3.Connection:
        if not self.db_path.exists():
            self._ensure_store()
        uri_path = f"file:{self.db_path.resolve().as_posix()}?mode=ro"
        try:
            conn = sqlite3.connect(uri_path, uri=True, timeout=5.0)
        except sqlite3.OperationalError:
            conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def list_sessions(self, limit: int = 20, only_bugs: bool = False) -> List[Dict[str, Any]]:
        with closing(self._get_connection()) as conn:
            query = "SELECT * FROM telemetry_sessions "
            params: List[Any] = []
            if only_bugs:
                query += "WHERE has_bug_marker = 1 "
            query += "ORDER BY started_at_ms DESC LIMIT ?;"
            params.append(limit)
            rows = conn.execute(query, tuple(params)).fetchall()
            return [sanitize_secrets_in_data(dict(r)) for r in rows]

    def get_latest_session_id(self) -> str:
        with closing(self._get_connection()) as conn:
            row = conn.execute(
                """
                SELECT s.session_id FROM telemetry_sessions s
                WHERE EXISTS (SELECT 1 FROM telemetry_events e WHERE e.session_id = s.session_id)
                ORDER BY s.started_at_ms DESC LIMIT 1;
                """
            ).fetchone()
            if not row:
                row = conn.execute("SELECT session_id FROM telemetry_sessions ORDER BY started_at_ms DESC LIMIT 1;").fetchone()
            return str(row["session_id"]) if row else ""

    def list_bug_snapshots(self, session_id: Optional[str] = None, limit: int = 20) -> List[Dict[str, Any]]:
        sid = session_id or self.get_latest_session_id()
        with closing(self._get_connection()) as conn:
            rows = conn.execute("SELECT * FROM telemetry_bug_snapshots WHERE session_id = ? ORDER BY marker_id DESC LIMIT ?;", (sid, limit)).fetchall()
            if not rows:
                rows = conn.execute("SELECT * FROM telemetry_bug_snapshots ORDER BY marker_id DESC LIMIT ?;", (limit,)).fetchall()
            res: List[Dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                try: d["cartridge_state"] = json.loads(d.pop("cartridge_state_json") or "{}")
                except Exception: pass
                try: d["player_pos"] = json.loads(d.pop("player_pos_json") or "{}")
                except Exception: pass
                res.append(d)
            return sanitize_secrets_in_data(res)

    def get_trace_timeline(self, session_id: Optional[str] = None, trace_id: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        sid = session_id or self.get_latest_session_id()
        with closing(self._get_connection()) as conn:
            if trace_id:
                cur = conn.execute("SELECT * FROM telemetry_events WHERE session_id = ? AND trace_id = ? ORDER BY seq ASC LIMIT ?;", (sid, trace_id, limit))
            else:
                cur = conn.execute("SELECT * FROM telemetry_events WHERE session_id = ? ORDER BY seq DESC LIMIT ?;", (sid, limit))
            rows = cur.fetchall()
            res = [dict(r) for r in (reversed(rows) if not trace_id else rows)]
            for r in res:
                try: r["payload"] = json.loads(r.get("payload") or "{}")
                except Exception: pass
            return sanitize_secrets_in_data(res)

    def query_events(
        self, session_id: Optional[str] = None, category: Optional[str] = None,
        source: Optional[str] = None, context: Optional[str] = None,
        text_query: Optional[str] = None, limit: int = 100,
    ) -> List[Dict[str, Any]]:
        sid = session_id or self.get_latest_session_id()
        clauses = ["session_id = ?"]
        params: List[Any] = [sid]
        if category: clauses.append("category = ?"); params.append(category)
        if source: clauses.append("source = ?"); params.append(source)
        if context: clauses.append("context = ?"); params.append(context)
        if text_query: clauses.append("payload LIKE ?"); params.append(f"%{text_query}%")
        query = f"SELECT * FROM telemetry_events WHERE {' AND '.join(clauses)} ORDER BY seq DESC LIMIT ?;"
        params.append(limit)
        with closing(self._get_connection()) as conn:
            rows = conn.execute(query, tuple(params)).fetchall()
            res = [dict(r) for r in rows]
            for r in res:
                try: r["payload"] = json.loads(r.get("payload") or "{}")
                except Exception: pass
            return sanitize_secrets_in_data(res)

    def reconstruct_bug_marker(self, session_id: Optional[str] = None, marker_id: Optional[Any] = None) -> Dict[str, Any]:
        sid = session_id or self.get_latest_session_id()
        with closing(self._get_connection()) as conn:
            if marker_id is not None:
                row = conn.execute("SELECT * FROM telemetry_bug_snapshots WHERE marker_id = ? LIMIT 1;", (marker_id,)).fetchone()
            else:
                row = conn.execute("SELECT * FROM telemetry_bug_snapshots WHERE session_id = ? ORDER BY marker_id DESC LIMIT 1;", (sid,)).fetchone()
            if not row:
                return {"ok": False, "found": False, "error": "Nenhum marcador de bug encontrado"}
            snap_dict = dict(row)
            try: snap_dict["cartridge_state"] = json.loads(snap_dict.pop("cartridge_state_json") or "{}")
            except Exception: pass
            try: snap_dict["player_pos"] = json.loads(snap_dict.pop("player_pos_json") or "{}")
            except Exception: pass
            target_sid = snap_dict.get("session_id") or sid
            cur_seq = snap_dict.get("seq_ref")
            if cur_seq:
                tail_cur = conn.execute("SELECT * FROM telemetry_events WHERE session_id = ? AND seq <= ? ORDER BY seq DESC LIMIT 15;", (target_sid, cur_seq))
            else:
                tail_cur = conn.execute("SELECT * FROM telemetry_events WHERE session_id = ? ORDER BY seq DESC LIMIT 15;", (target_sid,))
            tail_events = [dict(r) for r in reversed(tail_cur.fetchall())]
            for e in tail_events:
                try: e["payload"] = json.loads(e.get("payload") or "{}")
                except Exception: pass

            project_context: Optional[Dict[str, Any]] = None
            db_file = self.base_dir / "data" / "echosphere.db"
            if db_file.exists():
                try:
                    uri = f"file:{db_file.resolve().as_posix()}?mode=ro"
                    with closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as p_conn:
                        p_conn.row_factory = sqlite3.Row
                        proj_id = snap_dict.get("cartridge_state", {}).get("id") or ""
                        if proj_id:
                            p_row = p_conn.execute("SELECT id, slug, title, scene_count, line_count, modified_at FROM projects WHERE id = ?", (proj_id,)).fetchone()
                        else:
                            p_row = p_conn.execute("SELECT id, slug, title, scene_count, line_count, modified_at FROM projects ORDER BY modified_at DESC LIMIT 1").fetchone()
                        if p_row:
                            project_context = dict(p_row)
                except Exception:
                    pass

            return sanitize_secrets_in_data({
                "ok": True, "found": True, "marker": snap_dict,
                "recent_events_tail": tail_events, "project_context": project_context,
            })

    def get_perf_samples(self, session_id: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        sid = session_id or self.get_latest_session_id()
        with closing(self._get_connection()) as conn:
            cur = conn.execute("SELECT * FROM telemetry_perf_samples WHERE session_id = ? ORDER BY sample_id DESC LIMIT ?;", (sid, limit))
            return [dict(r) for r in cur.fetchall()]

    def inspect_project_and_saves_readonly(self) -> Dict[str, Any]:
        db_file = self.base_dir / "data" / "echosphere.db"
        last_proj_data: Dict[str, Any] = {}
        projects_summary: List[Dict[str, Any]] = []
        snapshots_summary = {"undo_count": 0, "redo_count": 0, "backup_count": 0}
        eleven_cache_count = 0
        stray_json = self.base_dir / "data" / "elevenlabs_config.json"
        has_stray_leak = False
        if stray_json.exists():
            try:
                s_cfg = json.loads(stray_json.read_text(encoding="utf-8"))
                has_stray_leak = bool(s_cfg.get("api_key")) and not bool(s_cfg.get("dpapi_encrypted_key"))
            except Exception:
                pass
        vault_status = {"configured": False, "uses_dpapi": False, "has_plaintext_leak": has_stray_leak}

        if db_file.exists():
            try:
                uri = f"file:{db_file.resolve().as_posix()}?mode=ro"
                with closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as conn:
                    conn.row_factory = sqlite3.Row
                    cfg_row = conn.execute("SELECT config_value_json FROM app_config WHERE config_key = 'last_project'").fetchone()
                    if cfg_row and cfg_row[0]:
                        try: last_proj_data = json.loads(cfg_row[0])
                        except Exception: pass

                    vault_row = conn.execute("SELECT config_value_json FROM app_config WHERE config_key = 'elevenlabs_config'").fetchone()
                    if vault_row and vault_row[0]:
                        try:
                            v_cfg = json.loads(vault_row[0])
                            enc_val = str(v_cfg.get("dpapi_encrypted_key") or "").strip()
                            has_dpapi = enc_val.startswith("dpapi:v1:") or enc_val.startswith("b64:")
                            has_plain = bool(v_cfg.get("api_key")) or (bool(enc_val) and not has_dpapi)
                            vault_status = {"configured": True, "uses_dpapi": has_dpapi, "has_plaintext_leak": has_plain or has_stray_leak}
                        except Exception: pass

                    for r in conn.execute("SELECT id, slug, title, scene_count, line_count, modified_at FROM projects ORDER BY modified_at DESC"):
                        projects_summary.append(dict(r))

                    for r in conn.execute("SELECT kind, COUNT(*) as cnt FROM project_snapshots GROUP BY kind"):
                        k = str(r["kind"]).lower()
                        if "undo" in k: snapshots_summary["undo_count"] = r["cnt"]
                        elif "redo" in k: snapshots_summary["redo_count"] = r["cnt"]
                        elif "backup" in k: snapshots_summary["backup_count"] = r["cnt"]

                    c_row = conn.execute("SELECT COUNT(*) FROM elevenlabs_cache_meta").fetchone()
                    eleven_cache_count = c_row[0] if c_row else 0
            except Exception:
                pass

        if not projects_summary and not db_file.exists():
            projects_dir = self.base_dir / "projects"
            if projects_dir.exists():
                for p in sorted(projects_dir.glob("*.echo.json")):
                    try:
                        stat = p.stat()
                        projects_summary.append({"filename": p.name, "size_bytes": stat.st_size, "modified_time": int(stat.st_mtime)})
                    except Exception: pass

        return sanitize_secrets_in_data({
            "storage_engine": "SQLITE_WAL",
            "last_project": last_proj_data,
            "projects": projects_summary,
            "snapshots_summary": snapshots_summary,
            "elevenlabs_cache_count": eleven_cache_count,
            "vault_status": vault_status,
        })

    def record_mcp_audit(
        self, session_id: str, trace_id: str, tool_name: str,
        request_data: Dict[str, Any], response_data: Dict[str, Any],
        latency_ms: float, status: str = "OK",
    ) -> None:
        store = self._ensure_store()
        store.record_mcp_command(
            session_id=session_id, tool_name=tool_name, request_data=request_data,
            response_data=response_data, latency_ms=latency_ms, status=status, trace_id=trace_id,
        )
