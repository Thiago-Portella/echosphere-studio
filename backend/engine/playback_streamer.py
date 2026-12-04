# Role: service
"""Serviço de transmissão contínua progressiva em janelas curtas cancelável por geração."""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, Optional
import numpy as np

from backend.models.project import DialogueLine, ProjectModel, WordToken


class PlaybackWindowStreamer:
    """Renderiza janela inicial curta e alimenta blocos subsequentes em background sem travar a UI."""

    def __init__(
        self,
        initial_chunk_ms: int = 2500,
        next_chunk_ms: int = 4000,
        max_queued_chunks: int = 3,
    ) -> None:
        self.initial_chunk_ms = max(400, int(initial_chunk_ms))
        self.next_chunk_ms = max(1000, int(next_chunk_ms))
        self.max_queued_chunks = max(1, int(max_queued_chunks))
        self._gen_lock = threading.Lock()
        self._generation: int = 0
        self._worker: Optional[threading.Thread] = None

    @property
    def generation(self) -> int:
        with self._gen_lock:
            return self._generation

    def cancel(self) -> int:
        """Invalida imediatamente qualquer geração de streaming anterior."""
        with self._gen_lock:
            self._generation += 1
            return self._generation

    def is_active(self, gen_id: int) -> bool:
        with self._gen_lock:
            return self._generation == gen_id

    def start_continuous(
        self,
        engine: Any,
        project: ProjectModel,
        abs_start_ms: int,
        end_ms: int,
        line: Optional[DialogueLine] = None,
        word: Optional[WordToken] = None,
        loop: bool = False,
        preserve_pos_samples: Optional[int] = None,
        enable_background: bool = True,
    ) -> Dict[str, Any]:
        """Inicia reprodução contínua a partir de `abs_start_ms` em janela imediata e streaming progressivo."""
        gen_id = self.cancel()
        total_ms = max(50, int(end_ms) - int(abs_start_ms))
        first_dur_ms = min(total_ms, self.initial_chunk_ms)

        first_buf = engine._render_fast_window(project, abs_start_ms, first_dur_ms, realtime_master=True)
        if not self.is_active(gen_id):
            return self._build_response(abs_start_ms, total_ms, line, word, loop)

        engine._pb_context = {
            "cursor_ms": abs_start_ms,
            "duration_ms": None,
            "mode": "CONTINUOUS",
            "line_id": line.id if line else None,
            "word_id": word.id if word else None,
            "loop": bool(loop),
        }
        next_ms = int(abs_start_ms) + first_dur_ms
        need_bg = enable_background and not bool(getattr(engine, "_headless_test_stream_disabled", False)) and self.is_active(gen_id)
        has_more_timeline = next_ms < int(end_ms)
        use_worker = need_bg and has_more_timeline
        eff_gen = gen_id if has_more_timeline else 0
        if first_buf.shape[0] > 0:
            engine._route_and_play_playback_buffer(
                play_buf=first_buf,
                project=project,
                abs_start_ms=abs_start_ms,
                played_duration_ms=total_ms,
                line=line,
                rel_word_ms=0,
                is_line_only=False,
                loop=loop,
                preserve_pos_samples=preserve_pos_samples,
                stream_gen=eff_gen,
            )

        if use_worker and self.is_active(gen_id):
            proj_snapshot = project.model_copy(deep=True)
            loop_origin_ms = int(abs_start_ms)
            worker_start = loop_origin_ms if (next_ms >= int(end_ms) and loop) else next_ms
            t = threading.Thread(
                target=self._stream_worker,
                args=(engine, proj_snapshot, gen_id, worker_start, int(end_ms), bool(loop), loop_origin_ms),
                name=f"PlaybackStreamer-{gen_id}",
                daemon=True,
            )
            self._worker = t
            t.start()

        return self._build_response(abs_start_ms, total_ms, line, word, loop)

    def _stream_worker(
        self,
        engine: Any,
        proj_snap: ProjectModel,
        gen_id: int,
        start_ms: int,
        end_ms: int,
        loop: bool,
        loop_origin_ms: int = 0,
    ) -> None:
        cur_ms = int(start_ms)
        origin_ms = max(0, int(loop_origin_ms))
        while self.is_active(gen_id) and cur_ms < end_ms:
            if not self._wait_for_queue_slot(engine, gen_id):
                return
            chunk_dur = min(self.next_chunk_ms, end_ms - cur_ms)
            if chunk_dur <= 0:
                break
            buf = engine._render_fast_window(proj_snap, cur_ms, chunk_dur, realtime_master=True)
            if not self.is_active(gen_id):
                return
            if buf.shape[0] > 0:
                accepted = engine.enqueue_playback_chunk(gen_id, buf, chunk_start_ms=cur_ms)
                if not accepted:
                    return
            cur_ms += chunk_dur
            if loop and cur_ms >= end_ms:
                cur_ms = origin_ms

    def _wait_for_queue_slot(self, engine: Any, gen_id: int) -> bool:
        while self.is_active(gen_id):
            q_len = engine.pending_playback_chunks_count(gen_id)
            if q_len < 0:
                return False
            if q_len < self.max_queued_chunks:
                return True
            time.sleep(0.05)
        return False

    @staticmethod
    def _build_response(
        abs_start_ms: int,
        played_duration_ms: int,
        line: Optional[DialogueLine],
        word: Optional[WordToken],
        loop: bool,
    ) -> Dict[str, Any]:
        spoken = (
            f"Reproduzindo da palavra '{word.text}' em diante."
            if word
            else f"Reproduzindo em {(abs_start_ms / 1000.0):.1f}s em diante."
        )
        return {
            "ok": True,
            "is_playing": True,
            "mode": "CONTINUOUS",
            "line_id": line.id if line else None,
            "word_id": word.id if word else None,
            "word_text": word.text if word else "",
            "cursor_ms": abs_start_ms,
            "played_duration_ms": played_duration_ms,
            "loop": bool(loop),
            "spoken": spoken,
        }
