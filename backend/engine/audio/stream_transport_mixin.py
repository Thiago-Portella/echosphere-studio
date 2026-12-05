# Role: adapter
"""Mixin adaptador para transporte PortAudio persistente, fila de playback e monitoração."""

from collections import deque
import logging
import os
from typing import Any, Dict, Optional
import numpy as np

from backend.engine.audio.facade_lookup import get_sounddevice, has_sounddevice
from backend.engine.audio.waveform_splice_policy import build_split_monitor_buf, resample_for_stream
from backend.engine.scene_bus_render_service import ensure_stereo_f32
from backend.models.project import DialogueLine, ProjectModel, WordToken

_logger = logging.getLogger(__name__)


class AudioTransportMixin:
    """Gerencia OutputStream persistente, fila de chunks, posição na timeline e split-monitoring."""

    def _get_monitor_queue(self) -> deque[np.ndarray]:
        mon_q = getattr(self, "_monitor_queue", None)
        if mon_q is None:
            mon_q = deque()
            self._monitor_queue = mon_q
        return mon_q

    def _query_device_default_sr(self, device_id: Optional[int]) -> Optional[int]:
        if not has_sounddevice(): return None
        sd_mod = get_sounddevice()
        try:
            info = sd_mod.query_devices(device_id, "output") if device_id is not None else sd_mod.query_devices(kind="output")
            if isinstance(info, dict) and info.get("default_samplerate"): return int(round(float(info["default_samplerate"])))
        except Exception as exc:
            _logger.debug("Falha ao consultar sample rate do dispositivo %s: %s", device_id, exc)
        return None

    def _close_stream_attrs(self, attrs: tuple[str, ...]) -> None:
        for attr in attrs:
            st = getattr(self, attr, None)
            if st is not None:
                try:
                    st.stop(); st.close()
                except Exception as exc:
                    _logger.debug("Falha ao encerrar stream %s: %s", attr, exc)
                setattr(self, attr, None)

    def _main_stream_callback(self, outdata: np.ndarray, frames: int, _time: Any, _status: Any) -> None:
        with self._pb_lock:
            if self._pb_buffer is None: outdata.fill(0.0); return
            buf_len, written = self._pb_buffer.shape[0], 0
            if self._pb_loop and self._pb_stream_gen == 0 and buf_len > 0:
                while written < frames:
                    if self._pb_pos >= buf_len: self._pb_pos = 0
                    n = min(frames - written, buf_len - self._pb_pos)
                    outdata[written : written + n] = self._pb_buffer[self._pb_pos : self._pb_pos + n]; written += n; self._pb_pos += n
                return
            while written < frames:
                if self._pb_buffer is None: outdata[written:].fill(0.0); return
                cur_len = self._pb_buffer.shape[0]; rem = cur_len - self._pb_pos
                if rem <= 0:
                    if self._advance_playback_queue_unlocked(cur_len): continue
                    outdata[written:].fill(0.0); return
                n = min(frames - written, rem)
                outdata[written : written + n] = self._pb_buffer[self._pb_pos : self._pb_pos + n]; self._pb_pos += n; written += n

    def _monitor_stream_callback(self, outdata: np.ndarray, frames: int, _time: Any, _status: Any) -> None:
        with self._pb_lock:
            mon_q = self._get_monitor_queue()
            if self._monitor_buffer is None or self._monitor_buffer.shape[0] == 0:
                if mon_q: self._monitor_buffer, self._monitor_pos = mon_q.popleft(), 0
                else: outdata.fill(0.0); return
            written = 0
            while written < frames:
                if self._monitor_buffer is None or self._monitor_buffer.shape[0] == 0: outdata[written:].fill(0.0); return
                rem = self._monitor_buffer.shape[0] - self._monitor_pos
                if rem <= 0:
                    if mon_q: self._monitor_buffer, self._monitor_pos = mon_q.popleft(), 0; continue
                    if self._pb_loop and self._pb_stream_gen == 0 and self._monitor_buffer.shape[0] > 0:
                        self._monitor_pos = 0; rem = self._monitor_buffer.shape[0]
                    else:
                        self._monitor_buffer = None; self._monitor_pos = 0; outdata[written:].fill(0.0); return
                chunk = min(frames - written, rem)
                outdata[written : written + chunk] = self._monitor_buffer[self._monitor_pos : self._monitor_pos + chunk]; self._monitor_pos += chunk; written += chunk

    def _open_output_stream(self, sd_mod: Any, device_id: Optional[int], candidates: list[int], callback: Any) -> tuple[Optional[Any], Optional[int]]:
        for cand_sr in candidates:
            try:
                kwargs: Dict[str, Any] = {"samplerate": cand_sr, "channels": 2, "dtype": "float32", "blocksize": 512, "callback": callback}
                if device_id is not None: kwargs["device"] = device_id
                st = sd_mod.OutputStream(**kwargs); st.start(); return st, int(cand_sr)
            except Exception as exc:
                _logger.debug("Falha ao abrir OutputStream em %s Hz: %s", cand_sr, exc)
        return None, None

    def _init_persistent_stream(self) -> None:
        if not has_sounddevice() or getattr(self, "_headless_test_stream_disabled", False) or os.environ.get("PYTEST_CURRENT_TEST"): return
        sd_mod = get_sounddevice()
        with self._stream_init_lock:
            self._close_stream_attrs(("_stream", "_monitor_stream"))
            dev_sr = self._query_device_default_sr(self.main_output_device_id)
            cands = list(dict.fromkeys(s for s in (self.sr, dev_sr, 48000, 44100) if s and s > 0))
            self._stream, opened_sr = self._open_output_stream(sd_mod, self.main_output_device_id, cands, self._main_stream_callback)
            if self._stream is not None and opened_sr is not None:
                self._stream_sr = opened_sr
                cur_def = sd_mod.default.device
                self._opened_default_out_dev = cur_def[1] if isinstance(cur_def, (list, tuple)) and len(cur_def) > 1 else None
            if self.split_monitoring_enabled and self.monitor_output_device_id is not None and self.monitor_output_device_id != self.main_output_device_id:
                mon_sr = self._query_device_default_sr(self.monitor_output_device_id)
                mon_cands = list(dict.fromkeys(s for s in (self._stream_sr, self.sr, mon_sr, 48000, 44100) if s and s > 0))
                self._monitor_stream, opened_mon_sr = self._open_output_stream(sd_mod, self.monitor_output_device_id, mon_cands, self._monitor_stream_callback)
                self._monitor_stream_sr = opened_mon_sr or self.sr

    def set_split_monitoring(self, enabled: bool, main_device_id: Optional[int] = None, monitor_device_id: Optional[int] = None) -> Dict[str, Any]:
        """Configura o Split-Monitoring (barramento duplo) e re-inicializa os streams seletivamente."""
        self.split_monitoring_enabled = enabled
        if main_device_id is not None: self.main_output_device_id = main_device_id
        if monitor_device_id is not None: self.monitor_output_device_id = monitor_device_id
        self._init_persistent_stream()
        return {"status": "ok", "split_monitoring_enabled": self.split_monitoring_enabled, "main_device_id": self.main_output_device_id, "monitor_device_id": self.monitor_output_device_id}

    def close(self) -> None:
        self._streamer.cancel()
        rec_lock = getattr(self, "_recording_lock", None)
        if rec_lock is not None:
            with rec_lock: self.is_recording, rec_stream, self._recording_stream = False, getattr(self, "_recording_stream", None), None
        else:
            self.is_recording, rec_stream, self._recording_stream = False, getattr(self, "_recording_stream", None), None
        if rec_stream is not None:
            try: rec_stream.stop(); rec_stream.close()
            except Exception as exc: _logger.debug("Falha ao encerrar stream de gravação em close(): %s", exc)
        with self._pb_lock:
            self._pb_buffer = self._monitor_buffer = None; self._pb_queue.clear(); self._get_monitor_queue().clear()
            self._pb_played_samples = self._pb_stream_gen = self._monitor_pos = 0
        with self._stream_init_lock: self._close_stream_attrs(("_stream", "_monitor_stream"))

    def get_playback_position_ms(self) -> Optional[int]:
        """Posição absoluta (ms na linha do tempo) do áudio da história em reprodução."""
        with self._pb_lock: return self._compute_position_ms_unlocked()

    def _advance_playback_queue_unlocked(self, cur_len: int) -> bool:
        if self._pb_queue:
            next_buf, next_start_ms = self._pb_queue.popleft()
            if next_start_ms is not None: self._pb_abs_start_ms, self._pb_played_samples = int(next_start_ms), 0
            else: self._pb_played_samples += cur_len
            self._pb_buffer, self._pb_pos = next_buf, 0; return True
        self._pb_buffer = self._pb_abs_start_ms = None; self._pb_played_samples = 0; return False

    def _compute_position_ms_unlocked(self) -> Optional[int]:
        buf = self._pb_buffer
        if buf is None or self._pb_abs_start_ms is None or int(buf.shape[0]) <= 0: return None
        buf_len = int(buf.shape[0])
        pos = int(self._pb_pos) % buf_len if (self._pb_loop and self._pb_stream_gen == 0) else min(int(self._pb_pos), buf_len)
        return int(self._pb_abs_start_ms + ((int(self._pb_played_samples) + pos) * 1000.0) / float(self._stream_sr or self.sr))

    def is_timeline_playing(self) -> bool:
        with self._pb_lock: return self._pb_buffer is not None and self._pb_abs_start_ms is not None

    def enqueue_playback_chunk(self, gen_id: int, buf: np.ndarray, chunk_start_ms: Optional[int] = None) -> bool:
        """Anexa chunk subsequente ao streaming contínuo caso a geração ainda esteja ativa."""
        if buf is None or buf.size == 0 or not self._streamer.is_active(gen_id): return False
        clean_buf = ensure_stereo_f32(np.clip(buf, -0.99, 0.99))
        chunk_copy, mon_chunk = self._resample_for_stream(clean_buf), None
        if self.split_monitoring_enabled:
            main_sr = int(getattr(self, "_stream_sr", self.sr) or self.sr)
            mon_sr = int(getattr(self, "_monitor_stream_sr", 0) or main_sr or self.sr)
            mon_chunk = resample_for_stream(ensure_stereo_f32(self._build_split_monitor_buf(clean_buf)), self.sr, mon_sr)
        with self._pb_lock:
            if not self._streamer.is_active(gen_id) or self._pb_stream_gen != gen_id or self._pb_buffer is None: return False
            self._pb_queue.append((chunk_copy, int(chunk_start_ms) if chunk_start_ms is not None else None))
            if self.split_monitoring_enabled and mon_chunk is not None: self._get_monitor_queue().append(mon_chunk)
            return True

    def pending_playback_chunks_count(self, gen_id: int) -> int:
        with self._pb_lock: return len(self._pb_queue) if (self._streamer.is_active(gen_id) and self._pb_stream_gen == gen_id) else -1

    def stop_playback(self, project: Optional[ProjectModel] = None) -> Dict[str, Any]:
        if project is not None: project.is_playing = False
        self._streamer.cancel()
        with self._pb_lock:
            position_ms = self._compute_position_ms_unlocked()
            self._pb_buffer = self._pb_abs_start_ms = self._pb_context = self._monitor_buffer = None
            self._pb_queue.clear(); self._get_monitor_queue().clear()
            self._pb_played_samples = self._pb_stream_gen = self._pb_pos = self._monitor_pos = 0; self._pb_loop = False
        found_line, found_word = self._sync_cursor_after_stop(project, position_ms)
        cur_val = project.cursor_ms if project is not None else 0
        return {"ok": True, "is_playing": False, "cursor_ms": cur_val, "line_id": found_line.id if found_line else None, "word_id": found_word.id if found_word else None, "word_text": found_word.text if found_word else "", "spoken": f"Pausado em {(cur_val / 1000.0):.1f}s."}

    def _sync_cursor_after_stop(self, project: Optional[ProjectModel], position_ms: Optional[int]) -> tuple[Optional[DialogueLine], Optional[WordToken]]:
        if position_ms is None or project is None: return None, None
        project.cursor_ms, found_line, found_scene = int(position_ms), None, None
        for act in project.acts:
            for sc in act.scenes:
                found_line = next((ln for ln in sc.lines if ln.start_ms <= position_ms <= ln.end_ms), None)
                if found_line is not None: found_scene = sc; break
            if found_line is not None: break
        if found_line is None: return None, None
        words = [w for w in found_line.words if not w.deleted]
        found_word = next((w for w in words if w.start_ms <= position_ms <= w.end_ms), None) or next((w for w in reversed(words) if w.start_ms <= position_ms), words[0] if words else None)
        project.selected_line_id = found_line.id
        if found_scene is not None: project.selected_scene_id = found_scene.id
        if found_word is not None: project.selected_word_id = found_word.id
        return found_line, found_word

    def _resample_for_stream(self, buf: np.ndarray) -> np.ndarray:
        return resample_for_stream(buf, self.sr, int(getattr(self, "_stream_sr", self.sr) or self.sr))

    def _build_split_monitor_buf(self, out_buf: np.ndarray) -> np.ndarray:
        return build_split_monitor_buf(out_buf, self.sr, int(getattr(self, "_stream_sr", self.sr) or self.sr))

    def _route_and_play_playback_buffer(
        self, play_buf: np.ndarray, project: ProjectModel, abs_start_ms: int, played_duration_ms: int,
        line: Optional[DialogueLine] = None, rel_word_ms: int = 0, is_line_only: bool = True,
        loop: bool = False, preserve_pos_samples: Optional[int] = None, stream_gen: Optional[int] = None,
    ) -> None:
        """Fiação acústica limpa mantendo proteção contra clipping e Split-Monitoring."""
        _ = (project, played_duration_ms, line, rel_word_ms, is_line_only)
        if play_buf.shape[0] == 0: return
        out_buf = ensure_stereo_f32(np.clip(play_buf.copy(), -0.99, 0.99))
        mon_buf = self._build_split_monitor_buf(out_buf) if self.split_monitoring_enabled else None
        self._play_buffer_nonblocking(out_buf, monitor_buf=mon_buf, abs_start_ms=abs_start_ms, loop=loop, preserve_pos_samples=preserve_pos_samples, stream_gen=stream_gen)

    def _play_buffer_nonblocking(
        self, stereo_buf: np.ndarray, monitor_buf: Optional[np.ndarray] = None, abs_start_ms: Optional[int] = None,
        loop: bool = False, preserve_pos_samples: Optional[int] = None, stream_gen: Optional[int] = None,
    ) -> None:
        """Troca o buffer do OutputStream persistente (sem sd.play/sd.stop)."""
        if stereo_buf.size == 0: return
        if stream_gen is None: self._streamer.cancel()
        if has_sounddevice() and not getattr(self, "_headless_test_stream_disabled", False) and self.main_output_device_id is None:
            sd_mod = get_sounddevice()
            cur_def = sd_mod.default.device[1] if isinstance(sd_mod.default.device, (list, tuple)) and len(sd_mod.default.device) > 1 else None
            if cur_def is not None and int(cur_def) >= 0 and getattr(self, "_opened_default_out_dev", cur_def) != cur_def: self._init_persistent_stream()
        if self._stream is None or not getattr(self._stream, "active", False): self._init_persistent_stream()
        buf_copy = self._resample_for_stream(ensure_stereo_f32(stereo_buf))
        main_sr = int(getattr(self, "_stream_sr", self.sr) or self.sr)
        mon_sr = int(getattr(self, "_monitor_stream_sr", 0) or main_sr or self.sr)
        mon_src = ensure_stereo_f32(monitor_buf) if (monitor_buf is not None and monitor_buf.size > 0) else ensure_stereo_f32(stereo_buf)
        mon_copy = resample_for_stream(mon_src, self.sr, mon_sr) if self.split_monitoring_enabled else None
        with self._pb_lock:
            self._pb_queue.clear(); self._get_monitor_queue().clear()
            self._pb_played_samples = 0; self._pb_stream_gen = int(stream_gen or 0); self._pb_buffer = buf_copy
            self._pb_pos = max(0, min(int(preserve_pos_samples), buf_copy.shape[0] - 1)) if (preserve_pos_samples is not None and buf_copy.shape[0] > 0) else 0
            self._pb_abs_start_ms = int(abs_start_ms) if abs_start_ms is not None else None; self._pb_loop = bool(loop)
            if self.split_monitoring_enabled and mon_copy is not None:
                self._monitor_buffer = mon_copy
                mon_pos = int(round(int(preserve_pos_samples) * (mon_sr / float(main_sr)))) if (preserve_pos_samples is not None and main_sr > 0) else 0
                self._monitor_pos = max(0, min(mon_pos, mon_copy.shape[0] - 1)) if (preserve_pos_samples is not None and mon_copy.shape[0] > 0) else 0
            else:
                self._monitor_buffer = None; self._monitor_pos = 0
