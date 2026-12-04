# Role: service
"""Mixin de serviço para atualização em tempo real e micro-preview após ajuste de parâmetro."""

from __future__ import annotations

from typing import Any, Dict, Optional
import numpy as np

from backend.engine.audio.playback_cursor_policy import resolve_preview_refresh_window
from backend.models.project import ProjectModel


class PlaybackRefreshMixin:
    """Atualiza reprodução contínua via hot-swap ou toca micro-preview ao ajustar parâmetros."""

    def refresh_active_playback_or_preview(
        self,
        project: ProjectModel,
        line_id: Optional[str] = None,
        word_id: Optional[str] = None,
        track_id: Optional[str] = None,
        preview_duration_ms: int = 1200,
        start_word_id: Optional[str] = None,
        end_word_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Re-renderiza hot-swap se a timeline estiver tocando ou reproduz micro-preview curto."""
        _ = track_id
        self.invalidate_mix_cache()
        with self._pb_lock:
            is_playing = self._pb_buffer is not None and self._pb_abs_start_ms is not None
            cur_pos_samples = int(self._pb_pos) if is_playing else 0
            cur_pos_ms = self._compute_position_ms_unlocked() if is_playing else None
            ctx = dict(self._pb_context) if self._pb_context else None

        if is_playing and ctx is not None:
            if line_id is None or ctx.get("line_id") == line_id:
                ctx_mode = ctx.get("mode", "LINE_ONLY")
                if ctx_mode == "CONTINUOUS" and cur_pos_ms is not None:
                    # Usa a posição real sob _stream_sr e _pb_played_samples na timeline.
                    hot_cursor_ms = cur_pos_ms
                    hot_preserve_samples = 0
                else:
                    hot_cursor_ms = ctx.get("cursor_ms")
                    hot_preserve_samples = cur_pos_samples
                res = self.play_story_from_cursor(
                    project=project,
                    cursor_ms=hot_cursor_ms,
                    duration_ms=ctx.get("duration_ms"),
                    mode=ctx_mode,
                    line_id=ctx.get("line_id") or line_id,
                    word_id=ctx.get("word_id") or word_id,
                    loop=bool(ctx.get("loop", False)),
                    preserve_pos_samples=hot_preserve_samples,
                )
                return {
                    "ok": True,
                    "mode": "LIVE_HOT_SWAP",
                    "preserved_pos_samples": hot_preserve_samples,
                    "playback": res,
                }
            if hasattr(self, "_streamer") and self._streamer is not None:
                self._streamer.cancel()
            with self._pb_lock:
                self._pb_buffer = None
                self._pb_pos = 0
                self._pb_queue.clear()
                mon_q = getattr(self, "_monitor_queue", None)
                if mon_q is not None:
                    mon_q.clear()
                self._pb_played_samples = 0
                self._pb_stream_gen = 0
                self._pb_abs_start_ms = None
                self._pb_loop = False
                self._pb_context = None
                self._monitor_buffer = None
                self._monitor_pos = 0
            project.is_playing = False

        line, rel_start_ms, eff_dur_ms = resolve_preview_refresh_window(
            project, line_id, word_id, preview_duration_ms, start_word_id, end_word_id
        )
        if line is None:
            return {"ok": False, "mode": "NONE"}

        v_full = self.precompose_line_monitoring_buffer(project, line)
        if v_full.shape[0] == 0:
            n_s = max(64, int(self.sr * (min(eff_dur_ms, max(300, line.end_ms - line.start_ms)) / 1000.0)))
            t = np.linspace(0, n_s / float(self.sr), n_s, endpoint=False, dtype=np.float32)
            gain_lin = float(10.0 ** (float(getattr(line, "gain_db", 0.0) or 0.0) / 20.0))
            sig = np.clip(0.22 * gain_lin * np.sin(2 * np.pi * 220.0 * t), -0.98, 0.98).astype(np.float32)
            v_slice = np.column_stack([sig, sig])
        else:
            s_samp = min(max(0, v_full.shape[0] - 1), max(0, int(self.sr * (rel_start_ms / 1000.0))))
            max_s = max(64, int(self.sr * (eff_dur_ms / 1000.0)))
            v_slice = v_full[s_samp : min(v_full.shape[0], s_samp + max_s)].copy()
            if v_slice.shape[0] < min(max_s, v_full.shape[0]) and s_samp > 0:
                v_slice = v_full[max(0, v_full.shape[0] - max_s) :].copy()

        if v_slice.shape[0] > 32:
            v_slice = self._apply_fade_edges_stereo(v_slice, self.sr, fade_ms=8.0)

        abs_start = line.start_ms + rel_start_ms
        bg_slice = self._render_bg_slice_for_window(project, abs_start, v_slice)
        preview_buf = self._apply_project_master_stage(project, v_slice + bg_slice)
        self._play_buffer_nonblocking(preview_buf, abs_start_ms=None, loop=False)
        return {
            "ok": True,
            "mode": "MICRO_PREVIEW",
            "line_id": line.id,
            "preview_samples": int(preview_buf.shape[0]),
            "preview_duration_ms": int((preview_buf.shape[0] / float(self.sr)) * 1000.0),
        }
