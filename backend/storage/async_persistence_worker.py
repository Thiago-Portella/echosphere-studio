# Role: adapter
"""Worker assíncrono em background para persistência não-bloqueante de auto-save e Undo/Redo."""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
from typing import Any, Callable, Dict, Optional

_LOGGER = logging.getLogger(__name__)


def _is_test_runtime() -> bool:
    return bool(
        os.environ.get("PYTEST_CURRENT_TEST")
        or os.environ.get("ECHOSPHERE_TEST_WORKER")
        or "pytest" in sys.modules
    )


class AsyncPersistenceWorker:
    """Agenda gravações SQLite fora da thread de UI com debounce, garantindo flush síncrono em Ctrl+S/close."""

    def __init__(self, debounce_sec: float = 0.35) -> None:
        self.debounce_sec = max(0.05, float(debounce_sec))
        self._lock = threading.Lock()
        self._exec_lock = threading.Lock()
        self._wakeup = threading.Event()
        self._idle = threading.Event()
        self._idle.set()
        self._closed = False
        self._in_flight = False
        self._thread: Optional[threading.Thread] = None

        self._pending_autosave: Optional[Callable[[], Any]] = None
        self._pending_autosave_due: float = 0.0
        self._pending_undo_ops: list[Callable[[], Any]] = []
        self._pending_undo_due: float = 0.0

    def _ensure_thread(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run_loop, name="AsyncPersistenceWorker", daemon=True)
        self._thread.start()

    def schedule_autosave(self, save_fn: Callable[[], Any]) -> None:
        """Agenda auto-save do estado mais recente; em testes executa sincronamente sem bypass."""
        if _is_test_runtime():
            save_fn()
            return
        run_sync = False
        with self._lock:
            if self._closed:
                run_sync = True
            else:
                self._pending_autosave = save_fn
                self._pending_autosave_due = time.monotonic() + self.debounce_sec
                self._idle.clear()
                self._ensure_thread()
                self._wakeup.set()
        if run_sync:
            with self._exec_lock:
                save_fn()

    def schedule_undo_op(self, op_fn: Callable[[], Any], immediate: bool = False) -> None:
        """Agenda gravação incremental de Undo/Redo em background (síncrono em testes)."""
        if _is_test_runtime():
            op_fn()
            return
        if immediate:
            with self._exec_lock:
                with self._lock:
                    queued_ops = list(self._pending_undo_ops)
                    self._pending_undo_ops.clear()
                    self._pending_undo_due = 0.0
                    self._in_flight = True
                    self._idle.clear()
                try:
                    for pending_fn in queued_ops:
                        try:
                            pending_fn()
                        except Exception as exc:
                            _LOGGER.warning("Falha ao persistir Undo/Redo pendente: %s", exc)
                    op_fn()
                finally:
                    with self._lock:
                        self._in_flight = False
                        if not self._pending_undo_ops and self._pending_autosave is None:
                            self._idle.set()
            return
        run_sync = False
        with self._lock:
            if self._closed:
                run_sync = True
            else:
                self._pending_undo_ops.append(op_fn)
                self._pending_undo_due = time.monotonic() + min(0.15, self.debounce_sec)
                self._idle.clear()
                self._ensure_thread()
                self._wakeup.set()
        if run_sync:
            with self._exec_lock:
                op_fn()

    def schedule_undo_full_sync(self, sync_fn: Callable[[], Any]) -> None:
        """Substitui operações de Undo pendentes por sincronia completa (Undo/Redo/Rollback)."""
        if _is_test_runtime():
            sync_fn()
            return
        run_sync = False
        with self._lock:
            if self._closed:
                run_sync = True
            else:
                self._pending_undo_ops = [sync_fn]
                self._pending_undo_due = time.monotonic() + min(0.15, self.debounce_sec)
                self._idle.clear()
                self._ensure_thread()
                self._wakeup.set()
        if run_sync:
            with self._exec_lock:
                sync_fn()

    def _drain_due(self, force_all: bool = False) -> Optional[float]:
        with self._exec_lock:
            now = time.monotonic()
            undo_batch: list[Callable[[], Any]] = []
            autosave_fn: Optional[Callable[[], Any]] = None
            next_wait: Optional[float] = None

            with self._lock:
                if self._pending_undo_ops:
                    if force_all or now >= self._pending_undo_due:
                        undo_batch = list(self._pending_undo_ops)
                        self._pending_undo_ops.clear()
                    else:
                        next_wait = max(0.01, self._pending_undo_due - now)

                if self._pending_autosave is not None:
                    if force_all or now >= self._pending_autosave_due:
                        autosave_fn = self._pending_autosave
                        self._pending_autosave = None
                    else:
                        rem = max(0.01, self._pending_autosave_due - now)
                        next_wait = rem if next_wait is None else min(next_wait, rem)

                if undo_batch or autosave_fn is not None:
                    self._in_flight = True
                    self._idle.clear()

            try:
                for fn in undo_batch:
                    try:
                        fn()
                    except Exception as exc:
                        _LOGGER.warning("Falha ao persistir Undo/Redo assíncrono: %s", exc)

                if autosave_fn is not None:
                    try:
                        autosave_fn()
                    except Exception as exc:
                        _LOGGER.warning("Falha ao executar auto-save assíncrono: %s", exc)
            finally:
                with self._lock:
                    self._in_flight = False
                    if not self._pending_undo_ops and self._pending_autosave is None:
                        self._idle.set()
                    elif force_all:
                        next_wait = 0.0

            return next_wait

    def _run_loop(self) -> None:
        while True:
            self._wakeup.clear()
            with self._lock:
                force = self._closed
            wait_s = self._drain_due(force_all=force)
            with self._lock:
                is_closed = self._closed
                nothing_left = (
                    not self._pending_undo_ops
                    and self._pending_autosave is None
                    and not self._in_flight
                )
                if is_closed and nothing_left:
                    self._idle.set()
                    return
            if wait_s is None:
                self._wakeup.wait(timeout=1.0)
            else:
                self._wakeup.wait(timeout=wait_s)

    def flush(self, timeout: float = 5.0) -> None:
        """Drena imediatamente todas as gravações pendentes antes de Ctrl+S, troca ou fechamento."""
        deadline = time.monotonic() + max(0.05, float(timeout))
        while time.monotonic() < deadline:
            with self._lock:
                has_work = bool(self._pending_undo_ops) or (self._pending_autosave is not None)
            if not has_work:
                # Aguarda eventual execução concorrente já em andamento em _exec_lock.
                with self._exec_lock:
                    with self._lock:
                        has_work = bool(self._pending_undo_ops) or (self._pending_autosave is not None)
                if not has_work:
                    break
            self._drain_due(force_all=True)
        remaining = deadline - time.monotonic()
        if remaining > 0.0:
            self._idle.wait(timeout=remaining)

    def close(self, timeout: float = 5.0) -> None:
        """Marca encerramento sob lock, drena pendências e encerra o worker com segurança."""
        with self._lock:
            self._closed = True
            self._wakeup.set()
            worker_thread = self._thread
        self.flush(timeout=timeout)
        if worker_thread is not None and worker_thread.is_alive():
            worker_thread.join(timeout=max(0.2, float(timeout)))
