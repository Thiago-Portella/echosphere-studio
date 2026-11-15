# Role: adapter
from __future__ import annotations

from contextlib import closing
import json, os, sqlite3, sys, threading, time
from pathlib import Path
from typing import Any, Dict, List, Optional
from backend.services.telemetry_models import sanitize_secrets_in_data


def _is_test_env() -> bool:
    return bool(os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("ECHOSPHERE_TEST_WORKER") or "pytest" in sys.modules)


def resolve_telemetry_db_path(base_dir: Path) -> Path:
    env_tel = os.environ.get("ECHOSPHERE_TEST_TELEMETRY_DB", "").strip()
    if env_tel:
        from backend.version import resolve_base_dir
        if Path(base_dir).resolve() == resolve_base_dir().resolve():
            return Path(env_tel)
    return Path(base_dir) / "logs" / "telemetry.db"


def _should_mark_ephemeral_by_default(db_path: Path) -> bool:
    if not _is_test_env():
        return False
    norm = db_path.resolve().as_posix().lower()
    root_logs = (Path(__file__).resolve().parent.parent.parent / "logs" / "telemetry.db").resolve().as_posix().lower()
    return norm == root_logs


class TelemetrySqliteStore:
    """Adaptador de persistência relacional SQLite em modo WAL para telemetria MCP."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self) -> None:
        with self._lock, closing(self._get_connection()) as conn, conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS telemetry_sessions (
                    session_id TEXT PRIMARY KEY, cartridge_id TEXT, pillar_mode TEXT,
                    process_role TEXT, started_at_ms INTEGER NOT NULL, ended_at_ms INTEGER,
                    has_bug_marker INTEGER NOT NULL DEFAULT 0, is_ephemeral INTEGER NOT NULL DEFAULT 0,
                    is_pinned INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS telemetry_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                    timestamp_ms INTEGER NOT NULL, sim_tick INTEGER DEFAULT 0, trace_id TEXT,
                    category TEXT NOT NULL, source TEXT NOT NULL, context TEXT,
                    tts_seq_index INTEGER DEFAULT 0, wall_clock_iso TEXT,
                    packet_correlation_id TEXT, payload TEXT NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES telemetry_sessions (session_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS telemetry_perf_samples (
                    sample_id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL,
                    sim_tick INTEGER DEFAULT 0, tick_ms REAL DEFAULT 0.0, max_tick_ms REAL DEFAULT 0.0,
                    p95_tick_ms REAL DEFAULT 0.0, ring1_count INTEGER DEFAULT 0, ring2_count INTEGER DEFAULT 0,
                    ring3_count INTEGER DEFAULT 0, ring4_count INTEGER DEFAULT 0, active_voices INTEGER DEFAULT 0,
                    periodic_tasks INTEGER DEFAULT 0, enet_packets_sec INTEGER DEFAULT 0,
                    slow_queries_count INTEGER DEFAULT 0, active_reverb TEXT DEFAULT 'NONE',
                    ducking_prio TEXT DEFAULT 'P5',
                    FOREIGN KEY (session_id) REFERENCES telemetry_sessions (session_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS telemetry_bug_snapshots (
                    marker_id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, seq_ref INTEGER,
                    note TEXT, last_tts TEXT, last_audio TEXT, cartridge_state_json TEXT, player_pos_json TEXT,
                    FOREIGN KEY (session_id) REFERENCES telemetry_sessions (session_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS telemetry_mcp_commands (
                    cmd_id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, trace_id TEXT,
                    tool_name TEXT NOT NULL, request_json TEXT NOT NULL, response_json TEXT NOT NULL,
                    latency_ms REAL NOT NULL, status TEXT NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES telemetry_sessions (session_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_events_session_trace ON telemetry_events(session_id, trace_id);
                CREATE INDEX IF NOT EXISTS idx_events_session_cat ON telemetry_events(session_id, category);
                CREATE INDEX IF NOT EXISTS idx_perf_session_tick ON telemetry_perf_samples(session_id, sim_tick);
                CREATE INDEX IF NOT EXISTS idx_bugs_session_seq ON telemetry_bug_snapshots(session_id, seq_ref);
                """
            )

    def close(self, session_id: Optional[str] = None) -> None:
        if not self.db_path.exists():
            return
        now_ms = int(time.time() * 1000)
        with self._lock, closing(self._get_connection()) as conn:
            if session_id:
                with conn:
                    conn.execute("UPDATE telemetry_sessions SET ended_at_ms = ? WHERE session_id = ?;", (now_ms, session_id))
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except sqlite3.OperationalError:
                pass

    def ensure_session(
        self, session_id: str, cartridge_id: str = "echosphere-studio",
        pillar_mode: str = "STUDIO_DAW_ACOUSTIC", process_role: str = "DAW_FRONTEND",
        started_at_ms: Optional[int] = None, is_ephemeral: Optional[int] = None, is_pinned: int = 0,
    ) -> str:
        sid = (session_id or "").strip() or "mcp-default-session"
        eph = (1 if _should_mark_ephemeral_by_default(self.db_path) else 0) if is_ephemeral is None else int(is_ephemeral)
        started = started_at_ms or int(time.time() * 1000)
        with self._lock, closing(self._get_connection()) as conn, conn:
            conn.execute(
                """
                INSERT INTO telemetry_sessions (
                    session_id, cartridge_id, pillar_mode, process_role,
                    started_at_ms, has_bug_marker, is_ephemeral, is_pinned
                ) VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    cartridge_id=excluded.cartridge_id, pillar_mode=excluded.pillar_mode,
                    process_role=excluded.process_role;
                """,
                (sid, cartridge_id, pillar_mode, process_role, started, eph, is_pinned),
            )
        return sid

    def insert_event(
        self, session_id: str, timestamp_ms: int, category: str, source: str,
        payload_data: Dict[str, Any], sim_tick: int = 0, trace_id: Optional[str] = None,
        context: Optional[str] = None, tts_seq_index: int = 0, wall_clock_iso: Optional[str] = None,
        packet_correlation_id: Optional[str] = None,
    ) -> int:
        sid = self.ensure_session(session_id)
        payload_str = json.dumps(sanitize_secrets_in_data(payload_data), ensure_ascii=False)
        with self._lock, closing(self._get_connection()) as conn, conn:
            cur = conn.execute(
                """
                INSERT INTO telemetry_events (
                    session_id, timestamp_ms, sim_tick, trace_id, category,
                    source, context, tts_seq_index, wall_clock_iso,
                    packet_correlation_id, payload
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    sid, int(timestamp_ms or 0), int(sim_tick or 0), str(trace_id or ""),
                    str(category or "EVENT"), str(source or "APP"), str(context or "MAIN"),
                    int(tts_seq_index or 0), str(wall_clock_iso or ""),
                    str(packet_correlation_id or ""), payload_str,
                ),
            )
            return int(cur.lastrowid or 0)

    def insert_bug_snapshot(
        self, session_id: str, note: str, seq_ref: Optional[int] = None,
        last_tts: str = "", last_audio: str = "", cartridge_state: Optional[Dict[str, Any]] = None,
        player_pos: Optional[Dict[str, Any]] = None, marker_id: Optional[Any] = None,
    ) -> int:
        sid = self.ensure_session(session_id)
        c_json = json.dumps(sanitize_secrets_in_data(cartridge_state or {}), ensure_ascii=False)
        p_json = json.dumps(sanitize_secrets_in_data(player_pos or {}), ensure_ascii=False)
        with self._lock, closing(self._get_connection()) as conn, conn:
            cur = conn.execute(
                """
                INSERT INTO telemetry_bug_snapshots (
                    session_id, seq_ref, note, last_tts, last_audio,
                    cartridge_state_json, player_pos_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    sid, int(seq_ref or 0), str(note or ""), str(last_tts or ""),
                    str(last_audio or ""), c_json, p_json,
                ),
            )
            conn.execute("UPDATE telemetry_sessions SET has_bug_marker = 1 WHERE session_id = ?;", (sid,))
            return int(cur.lastrowid or 0)

    def insert_perf_sample(self, session_id: str, sample: Dict[str, Any]) -> int:
        sid = self.ensure_session(session_id)
        with self._lock, closing(self._get_connection()) as conn, conn:
            cur = conn.execute(
                """
                INSERT INTO telemetry_perf_samples (
                    session_id, sim_tick, tick_ms, max_tick_ms, p95_tick_ms,
                    ring1_count, ring2_count, ring3_count, ring4_count,
                    active_voices, periodic_tasks, enet_packets_sec,
                    slow_queries_count, active_reverb, ducking_prio
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    sid,
                    int(sample.get("sim_tick", 0)),
                    float(sample.get("tick_ms", 0.0)),
                    float(sample.get("max_tick_ms", 0.0)),
                    float(sample.get("p95_tick_ms", 0.0)),
                    int(sample.get("ring1_count", 0)),
                    int(sample.get("ring2_count", 0)),
                    int(sample.get("ring3_count", 0)),
                    int(sample.get("ring4_count", 0)),
                    int(sample.get("active_voices", 0)),
                    int(sample.get("periodic_tasks", 0)),
                    int(sample.get("enet_packets_sec", 0)),
                    int(sample.get("slow_queries_count", 0)),
                    str(sample.get("active_reverb", "NONE")),
                    str(sample.get("ducking_prio", "P5")),
                ),
            )
            return int(cur.lastrowid or 0)

    def record_mcp_command(
        self, session_id: str, tool_name: str, request_data: Dict[str, Any],
        response_data: Dict[str, Any], latency_ms: float, status: str = "ok",
        trace_id: Optional[str] = None, cmd_id: Optional[Any] = None,
    ) -> int:
        sid = self.ensure_session(session_id)
        req_str = json.dumps(sanitize_secrets_in_data(request_data), ensure_ascii=False)
        res_str = json.dumps(sanitize_secrets_in_data(response_data), ensure_ascii=False)
        with self._lock, closing(self._get_connection()) as conn, conn:
            cur = conn.execute(
                """
                INSERT INTO telemetry_mcp_commands (
                    session_id, trace_id, tool_name,
                    request_json, response_json, latency_ms, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (sid, str(trace_id or ""), str(tool_name or ""), req_str, res_str, float(latency_ms or 0.0), str(status or "OK")),
            )
            return int(cur.lastrowid or 0)

    def enforce_retention(self, max_sessions: int = 100) -> int:
        with self._lock, closing(self._get_connection()) as conn, conn:
            del_eph = conn.execute(
                "DELETE FROM telemetry_sessions WHERE is_ephemeral = 1 AND is_pinned = 0 AND has_bug_marker = 0;"
            ).rowcount
            rows = conn.execute(
                "SELECT session_id FROM telemetry_sessions WHERE has_bug_marker = 0 AND is_pinned = 0 ORDER BY started_at_ms DESC;"
            ).fetchall()
            to_delete = [r[0] for r in rows[max_sessions:]] if len(rows) > max_sessions else []
            if to_delete:
                conn.executemany("DELETE FROM telemetry_sessions WHERE session_id = ?;", [(sid,) for sid in to_delete])
            return int(del_eph or 0) + len(to_delete)
