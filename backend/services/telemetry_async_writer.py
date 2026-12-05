# Role: adapter
"""Escritor SQLite persistente e assíncrono para gravação não-bloqueante da Caixa-Preta."""

from __future__ import annotations

from contextlib import closing
import logging
import queue
import sqlite3
import threading
from pathlib import Path
from typing import Any, Callable, Optional

_LOGGER = logging.getLogger(__name__)


class TelemetryAsyncWriter:
    """Mantém conexão SQLite WAL persistente e fila assíncrona em lote fora da thread de UI."""

    def __init__(
        self,
        db_path: Path,
        is_test_fn: Callable[[], bool],
        conn_lock: Optional[threading.RLock] = None,
    ) -> None:
        self.db_path = Path(db_path)
        self._is_test_fn = is_test_fn
        self._conn_lock = conn_lock if conn_lock is not None else threading.RLock()
        self._conn: Optional[sqlite3.Connection] = None
        self._known_sessions: set[str] = set()
        self._queue: queue.Queue[Any] = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._closed = False

    def _open_connection(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def get_connection(self) -> sqlite3.Connection:
        with self._conn_lock:
            if self._closed:
                # Após close(), nunca reatribui self._conn; retorna conexão efêmera ao chamador.
                return self._open_connection()
            if self._conn is None:
                self._conn = self._open_connection()
            return self._conn

    def _run_ephemeral_ops(self, ops: list[Callable[[sqlite3.Connection], Any]]) -> None:
        with closing(self._open_connection()) as tmp_conn:
            try:
                with tmp_conn:
                    for fn in ops:
                        fn(tmp_conn)
            except Exception as exc:
                _LOGGER.warning("Falha no lote efêmero pós-close; aplicando fallback individual: %s", exc)
                for fn in ops:
                    try:
                        with tmp_conn:
                            fn(tmp_conn)
                    except Exception as item_exc:
                        _LOGGER.warning("Operação individual de telemetria descartada: %s", item_exc)
            try:
                tmp_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except sqlite3.OperationalError as exc:
                _LOGGER.debug("Checkpoint WAL adiado em escrita pós-fechamento: %s", exc)

    def mark_session_known(self, session_id: str) -> bool:
        """Retorna True se a sessão já foi garantida anteriormente no banco."""
        with self._conn_lock:
            if session_id in self._known_sessions:
                return True
            self._known_sessions.add(session_id)
            return False

    def forget_sessions(self) -> None:
        with self._conn_lock:
            self._known_sessions.clear()

    def _ensure_worker(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run_worker, name="TelemetryAsyncWriter", daemon=True)
        self._thread.start()

    def enqueue_write(self, op_fn: Callable[[sqlite3.Connection], Any]) -> None:
        """Enfileira escrita em segundo plano no app desktop ou executa na hora em runtime de teste."""
        if self._is_test_fn():
            with self._conn_lock:
                if self._closed:
                    self._run_ephemeral_ops([op_fn])
                    return
                conn = self.get_connection()
                with conn:
                    op_fn(conn)
            return
        with self._conn_lock:
            if self._closed:
                # Conexão efêmera evita vazar self._conn ou travar sidecar -wal após close().
                self._run_ephemeral_ops([op_fn])
                return
            self._ensure_worker()
            self._queue.put(op_fn)

    def _drain_batch(self, first_item: Any) -> bool:
        items = [first_item]
        stop_after = False
        while len(items) < 64:
            try:
                nxt = self._queue.get_nowait()
                items.append(nxt)
            except queue.Empty:
                break

        ops = []
        flush_evts = []
        for it in items:
            if it is None:
                stop_after = True
            elif isinstance(it, threading.Event):
                flush_evts.append(it)
            else:
                ops.append(it)

        if ops:
            with self._conn_lock:
                if self._closed:
                    # Worker atrasado após timeout de close() usa conexão efêmera sem reabrir self._conn.
                    self._run_ephemeral_ops(ops)
                else:
                    try:
                        conn = self.get_connection()
                        with conn:
                            for fn in ops:
                                fn(conn)
                    except Exception as exc:
                        _LOGGER.warning("Falha no lote assíncrono de telemetria SQLite; aplicando fallback individual: %s", exc)
                        if self._closed:
                            self._run_ephemeral_ops(ops)
                        else:
                            conn = self.get_connection()
                            for fn in ops:
                                try:
                                    with conn:
                                        fn(conn)
                                except Exception as item_exc:
                                    _LOGGER.warning("Operação individual de telemetria descartada: %s", item_exc)

        for _ in items:
            self._queue.task_done()
        for ev in flush_evts:
            ev.set()
        return stop_after

    def _run_worker(self) -> None:
        while True:
            item = self._queue.get()
            if self._drain_batch(item):
                return

    def flush(self, timeout: float = 3.0) -> None:
        """Drena todos os eventos enfileirados antes de consultas ou fechamento."""
        if self._is_test_fn():
            return
        with self._conn_lock:
            if self._thread is None or not self._thread.is_alive():
                return
            done_evt = threading.Event()
            self._queue.put(done_evt)
        done_evt.wait(timeout=max(0.1, float(timeout)))

    def close(self, session_id: Optional[str] = None, ended_at_ms: int = 0) -> None:
        """Marca encerramento atomicamente, drena fila, faz wal_checkpoint(TRUNCATE) e fecha conexão."""
        with self._conn_lock:
            self._closed = True
            t = self._thread
            if t is not None and t.is_alive():
                self._queue.put(None)
        if t is not None and t.is_alive():
            t.join(timeout=3.0)

        with self._conn_lock:
            existing_conn = self._conn
            self._conn = None
            if existing_conn is not None:
                try:
                    if self.db_path.exists():
                        if session_id and ended_at_ms > 0:
                            with existing_conn:
                                existing_conn.execute(
                                    "UPDATE telemetry_sessions SET ended_at_ms = ? WHERE session_id = ?;",
                                    (int(ended_at_ms), session_id),
                                )
                        try:
                            existing_conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                        except sqlite3.OperationalError as exc:
                            _LOGGER.debug("Checkpoint WAL adiado no fechamento de telemetria: %s", exc)
                finally:
                    try:
                        existing_conn.close()
                    except Exception as exc:
                        _LOGGER.debug("Erro ao fechar conexão persistente de telemetria: %s", exc)
            elif self.db_path.exists():
                def _finalize_close(conn: sqlite3.Connection) -> None:
                    if session_id and ended_at_ms > 0:
                        conn.execute(
                            "UPDATE telemetry_sessions SET ended_at_ms = ? WHERE session_id = ?;",
                            (int(ended_at_ms), session_id),
                        )

                self._run_ephemeral_ops([_finalize_close])
            self._known_sessions.clear()

    def __del__(self) -> None:
        conn = getattr(self, "_conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception as exc:
                _LOGGER.debug("Erro ao encerrar conexão persistente no coletor: %s", exc)
            self._conn = None
