# Role: adapter
from __future__ import annotations

from contextlib import closing
import json, logging, sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from backend.services.telemetry_models import sanitize_secrets_in_data
from backend.services.telemetry_sqlite_store import TelemetrySqliteStore, resolve_telemetry_db_path

_LOGGER = logging.getLogger(__name__)


def _safe_json_loads(raw: Any, label: str) -> Dict[str, Any]:
    try:
        parsed = json.loads(raw or "{}")
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        _LOGGER.warning("JSON inválido ao decodificar %s: %s", label, exc)
        return {}


def _decode_bug_row(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    d["cartridge_state"] = _safe_json_loads(d.pop("cartridge_state_json", None), "cartridge_state_json")
    d["player_pos"] = _safe_json_loads(d.pop("player_pos_json", None), "player_pos_json")
    return d


def _decode_event_rows(rows: List[sqlite3.Row]) -> List[Dict[str, Any]]:
    res = [dict(r) for r in rows]
    for r in res:
        r["payload"] = _safe_json_loads(r.get("payload"), "telemetry_events.payload")
    return res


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

    def close(self) -> None:
        if self._store is not None:
            try:
                self._store.close()
            finally:
                self._store = None

    def __enter__(self) -> "TelemetrySqliteRepository":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    @staticmethod
    def _build_readonly_uri(db_file: Path) -> str:
        resolved = db_file.resolve()
        has_sidecar = Path(f"{resolved}-wal").exists() or Path(f"{resolved}-shm").exists()
        # Sem escritor WAL ativo, immutable=1 evita deixar sidecars -wal/-shm órfãos após close().
        return f"{resolved.as_uri()}?mode=ro" if has_sidecar else f"{resolved.as_uri()}?mode=ro&immutable=1"

    def _get_connection(self) -> Optional[sqlite3.Connection]:
        if not self.db_path.exists():
            return None
        conn = sqlite3.connect(self._build_readonly_uri(self.db_path), uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _query_rows(self, query: str, params: Tuple[Any, ...] = (), label: str = "consulta") -> List[sqlite3.Row]:
        conn = self._get_connection()
        if conn is None:
            return []
        try:
            with closing(conn):
                return conn.execute(query, params).fetchall()
        except sqlite3.OperationalError as exc:
            _LOGGER.warning("Falha em %s (%s): %s", label, self.db_path, exc)
            return []

    def list_sessions(self, limit: int = 20, only_bugs: bool = False) -> List[Dict[str, Any]]:
        query = "SELECT * FROM telemetry_sessions " + ("WHERE has_bug_marker = 1 " if only_bugs else "") + "ORDER BY started_at_ms DESC LIMIT ?;"
        return [sanitize_secrets_in_data(dict(r)) for r in self._query_rows(query, (limit,), "list_sessions")]

    def get_latest_session_id(self) -> str:
        rows = self._query_rows("SELECT s.session_id FROM telemetry_sessions s WHERE EXISTS (SELECT 1 FROM telemetry_events e WHERE e.session_id = s.session_id) ORDER BY s.started_at_ms DESC LIMIT 1;", label="get_latest_session_id")
        if not rows:
            rows = self._query_rows("SELECT session_id FROM telemetry_sessions ORDER BY started_at_ms DESC LIMIT 1;", label="get_latest_session_id_fallback")
        return str(rows[0]["session_id"]) if rows else ""

    def list_bug_snapshots(self, session_id: Optional[str] = None, limit: int = 20) -> List[Dict[str, Any]]:
        if not self.db_path.exists():
            return []
        sid = session_id or self.get_latest_session_id()
        rows = self._query_rows("SELECT * FROM telemetry_bug_snapshots WHERE session_id = ? ORDER BY marker_id DESC LIMIT ?;", (sid, limit), "list_bug_snapshots") or self._query_rows("SELECT * FROM telemetry_bug_snapshots ORDER BY marker_id DESC LIMIT ?;", (limit,), "list_bug_snapshots_global")
        res: List[Dict[str, Any]] = []
        for r in rows:
            d = _decode_bug_row(r)
            marker_sid = str(d.get("session_id") or "")
            is_other = bool(sid and marker_sid and marker_sid != sid)
            d["from_other_session"], d["requested_session_id"] = is_other, sid
            if is_other:
                d["cross_session_warning"] = f"Marcador recuperado de outra sessão ('{marker_sid}'), pois a sessão '{sid}' não possui marcadores."
            res.append(d)
        return sanitize_secrets_in_data(res)

    def get_trace_timeline(self, session_id: Optional[str] = None, trace_id: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        if not self.db_path.exists():
            return []
        sid = session_id or self.get_latest_session_id()
        rows = self._query_rows("SELECT * FROM telemetry_events WHERE session_id = ? AND trace_id = ? ORDER BY seq ASC LIMIT ?;", (sid, trace_id, limit), "get_trace_timeline") if trace_id else list(reversed(self._query_rows("SELECT * FROM telemetry_events WHERE session_id = ? ORDER BY seq DESC LIMIT ?;", (sid, limit), "get_trace_timeline")))
        return sanitize_secrets_in_data(_decode_event_rows(rows))

    def query_events(self, session_id: Optional[str] = None, category: Optional[str] = None, source: Optional[str] = None, context: Optional[str] = None, text_query: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        if not self.db_path.exists():
            return []
        sid = session_id or self.get_latest_session_id()
        clauses, params = ["session_id = ?"], [sid]
        if category: clauses.append("category = ?"); params.append(category)
        if source: clauses.append("source = ?"); params.append(source)
        if context: clauses.append("context = ?"); params.append(context)
        if text_query: clauses.append("payload LIKE ?"); params.append(f"%{text_query}%")
        rows = self._query_rows(f"SELECT * FROM telemetry_events WHERE {' AND '.join(clauses)} ORDER BY seq DESC LIMIT ?;", tuple(params + [limit]), "query_events")
        return sanitize_secrets_in_data(_decode_event_rows(rows))

    def reconstruct_bug_marker(self, session_id: Optional[str] = None, marker_id: Optional[Any] = None) -> Dict[str, Any]:
        conn = self._get_connection()
        if conn is None:
            return {"ok": False, "found": False, "error": "Banco de telemetria ausente"}
        sid = session_id or self.get_latest_session_id()
        try:
            with closing(conn):
                if marker_id is not None:
                    row = conn.execute("SELECT * FROM telemetry_bug_snapshots WHERE marker_id = ? LIMIT 1;", (marker_id,)).fetchone()
                else:
                    row = conn.execute("SELECT * FROM telemetry_bug_snapshots WHERE session_id = ? ORDER BY marker_id DESC LIMIT 1;", (sid,)).fetchone()
                if not row:
                    other_row = conn.execute("SELECT COUNT(*) FROM telemetry_bug_snapshots;").fetchone()
                    other_cnt = int(other_row[0]) if other_row else 0
                    return {"ok": False, "found": False, "error": "Nenhum marcador de bug encontrado", "other_sessions_markers_count": other_cnt}
                snap_dict = _decode_bug_row(row)
                target_sid = str(snap_dict.get("session_id") or sid or "")
                cur_seq = snap_dict.get("seq_ref")
                tail_sql = "SELECT * FROM telemetry_events WHERE session_id = ? " + ("AND seq <= ? " if cur_seq else "") + "ORDER BY seq DESC LIMIT 15;"
                tail_params: Tuple[Any, ...] = (target_sid, cur_seq) if cur_seq else (target_sid,)
                tail_events = _decode_event_rows(list(reversed(conn.execute(tail_sql, tail_params).fetchall())))
                project_context = self._read_project_context(snap_dict.get("cartridge_state", {}).get("id") or "")
                is_other = bool(sid and target_sid and target_sid != sid)
                res: Dict[str, Any] = {
                    "ok": True, "found": True, "marker": snap_dict,
                    "recent_events_tail": tail_events, "project_context": project_context,
                    "from_other_session": is_other, "requested_session_id": sid, "marker_session_id": target_sid,
                }
                if is_other:
                    res["cross_session_warning"] = f"Marcador {snap_dict.get('marker_id')} pertence à sessão '{target_sid}', diferente da sessão solicitada '{sid}'."
                return sanitize_secrets_in_data(res)
        except sqlite3.OperationalError as exc:
            _LOGGER.warning("Falha ao reconstruir bug marker em %s: %s", self.db_path, exc)
            return {"ok": False, "found": False, "error": f"Falha ao ler banco de telemetria: {exc}"}

    def _read_project_context(self, proj_id: str) -> Optional[Dict[str, Any]]:
        db_file = self.base_dir / "data" / "echosphere.db"
        if not db_file.exists():
            return None
        try:
            with closing(sqlite3.connect(self._build_readonly_uri(db_file), uri=True, timeout=5.0)) as p_conn:
                p_conn.row_factory = sqlite3.Row
                sql = "SELECT id, slug, title, scene_count, line_count, modified_at FROM projects " + ("WHERE id = ?" if proj_id else "ORDER BY modified_at DESC LIMIT 1")
                p_row = p_conn.execute(sql, (proj_id,) if proj_id else ()).fetchone()
                return dict(p_row) if p_row else None
        except (sqlite3.Error, OSError) as exc:
            _LOGGER.warning("Falha ao consultar contexto de projeto em %s: %s", db_file, exc)
            return None

    def get_perf_samples(self, session_id: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        if not self.db_path.exists():
            return []
        sid = session_id or self.get_latest_session_id()
        return [dict(r) for r in self._query_rows("SELECT * FROM telemetry_perf_samples WHERE session_id = ? ORDER BY sample_id DESC LIMIT ?;", (sid, limit), "get_perf_samples")]

    def inspect_project_and_saves_readonly(self) -> Dict[str, Any]:
        db_file = self.base_dir / "data" / "echosphere.db"
        last_proj_data: Dict[str, Any] = {}
        projects_summary: List[Dict[str, Any]] = []
        snapshots_summary = {"undo_count": 0, "redo_count": 0, "backup_count": 0}
        eleven_cache_count, inspect_error = 0, None
        stray_json = self.base_dir / "data" / "elevenlabs_config.json"
        has_stray_leak = False
        if stray_json.exists():
            try:
                s_cfg = json.loads(stray_json.read_text(encoding="utf-8"))
                has_stray_leak = bool(s_cfg.get("api_key")) and not bool(s_cfg.get("dpapi_encrypted_key"))
            except (OSError, ValueError) as exc:
                _LOGGER.warning("Falha ao ler %s: %s", stray_json, exc)
        vault_status = {"configured": False, "uses_dpapi": False, "has_plaintext_leak": has_stray_leak}

        if db_file.exists():
            try:
                with closing(sqlite3.connect(self._build_readonly_uri(db_file), uri=True, timeout=5.0)) as conn:
                    conn.row_factory = sqlite3.Row
                    cfg_row = conn.execute("SELECT config_value_json FROM app_config WHERE config_key = 'last_project'").fetchone()
                    if cfg_row and cfg_row[0]:
                        last_proj_data = _safe_json_loads(cfg_row[0], "app_config.last_project")
                    vault_row = conn.execute("SELECT config_value_json FROM app_config WHERE config_key = 'elevenlabs_config'").fetchone()
                    if vault_row and vault_row[0]:
                        v_cfg = _safe_json_loads(vault_row[0], "app_config.elevenlabs_config")
                        enc_val = str(v_cfg.get("dpapi_encrypted_key") or "").strip()
                        has_dpapi = enc_val.startswith("dpapi:v1:") or enc_val.startswith("b64:")
                        has_plain = bool(v_cfg.get("api_key")) or (bool(enc_val) and not has_dpapi)
                        vault_status = {"configured": True, "uses_dpapi": has_dpapi, "has_plaintext_leak": has_plain or has_stray_leak}
                    projects_summary = [dict(r) for r in conn.execute("SELECT id, slug, title, scene_count, line_count, modified_at FROM projects ORDER BY modified_at DESC")]
                    for r in conn.execute("SELECT kind, COUNT(*) as cnt FROM project_snapshots GROUP BY kind"):
                        k = str(r["kind"]).lower()
                        for key in ("undo", "redo", "backup"):
                            if key in k:
                                snapshots_summary[f"{key}_count"] = r["cnt"]
                    c_row = conn.execute("SELECT COUNT(*) FROM elevenlabs_cache_meta").fetchone()
                    eleven_cache_count = c_row[0] if c_row else 0
            except (sqlite3.Error, OSError) as exc:
                inspect_error = str(exc)
                _LOGGER.warning("Falha ao inspecionar %s em modo somente-leitura: %s", db_file, exc)

        if not projects_summary and not db_file.exists() and (self.base_dir / "projects").exists():
            for p in sorted((self.base_dir / "projects").glob("*.echo.json")):
                try:
                    stat = p.stat()
                    projects_summary.append({"filename": p.name, "size_bytes": stat.st_size, "modified_time": int(stat.st_mtime)})
                except OSError as exc:
                    _LOGGER.warning("Falha ao ler metadados de %s: %s", p, exc)

        out: Dict[str, Any] = {"storage_engine": "SQLITE_WAL", "last_project": last_proj_data, "projects": projects_summary, "snapshots_summary": snapshots_summary, "elevenlabs_cache_count": eleven_cache_count, "vault_status": vault_status}
        if inspect_error:
            out["inspect_error"] = inspect_error
        return sanitize_secrets_in_data(out)

    def record_mcp_audit(self, session_id: str, trace_id: str, tool_name: str, request_data: Dict[str, Any], response_data: Dict[str, Any], latency_ms: float, status: str = "OK") -> None:
        self._ensure_store().record_mcp_command(
            session_id=session_id, tool_name=tool_name, request_data=request_data,
            response_data=response_data, latency_ms=latency_ms, status=status, trace_id=trace_id,
        )
