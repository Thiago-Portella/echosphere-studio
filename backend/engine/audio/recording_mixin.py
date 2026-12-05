# Role: adapter
"""Mixin adaptador para gravação por microfone, overdub e monitoração de fala."""

import logging
import time
from typing import Any, Dict, List, Optional, Tuple
import uuid
import numpy as np
import soundfile as sf

from backend.engine.audio.facade_lookup import get_sounddevice, has_sounddevice
from backend.engine.scene_bus_render_service import process_voice_unit_signal
from backend.models.project import DialogueLine, ProjectModel, StemLayer, VoiceTrack

_logger = logging.getLogger(__name__)


def _normalize_captured_frames(frames: List[np.ndarray]) -> np.ndarray:
    norm_frames: List[np.ndarray] = []
    for f in frames:
        arr = np.asarray(f, dtype=np.float32)
        if arr.ndim == 1:
            arr = np.column_stack([arr, arr])
        elif arr.shape[1] == 1:
            arr = np.column_stack([arr[:, 0], arr[:, 0]])
        else:
            arr = arr[:, :2]
        norm_frames.append(arr)
    return np.concatenate(norm_frames, axis=0).astype(np.float32)


class AudioRecordingMixin:
    """Gerencia pré-composição de monitoração e captura de microfone/overdub via PortAudio."""

    def precompose_line_monitoring_buffer(
        self, project: ProjectModel, line: DialogueLine, apply_voice_bus_fx: bool = True,
    ) -> np.ndarray:
        """Pré-compõe faixas de voz ativas da fala em buffer estéreo float32 respeitando voice_cast."""
        tracks_to_render = [t for t in line.voice_tracks if t.enabled] if getattr(line, "voice_tracks", None) else []
        if getattr(line, "take_mode", "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE") and tracks_to_render:
            active_id = getattr(line, "active_track_id", None)
            tracks_to_render = [t for t in tracks_to_render if t.id == active_id][:1] or tracks_to_render[:1]
        if not tracks_to_render and line.audio_path:
            res_u = process_voice_unit_signal(self, project, line, None, 0, 1, apply_hygiene=False)
            composite = res_u[0] if res_u is not None else np.zeros((0, 2), dtype=np.float32)
            if composite.shape[0] <= 0:
                return composite
            if apply_voice_bus_fx and StemLayer.VOICES in project.stems and project.stems[StemLayer.VOICES].fx_chain:
                composite, _ = self.vst_host.process_chain_with_auto_gain(composite, project.stems[StemLayer.VOICES].fx_chain)
            return np.clip(np.nan_to_num(composite, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98).astype(np.float32)

        max_track_samples = 0
        track_buffers: List[Tuple[np.ndarray, int]] = []
        for trk_idx, track in enumerate(tracks_to_render):
            res_u = process_voice_unit_signal(self, project, line, track, trk_idx, len(tracks_to_render), apply_hygiene=False)
            if res_u is not None:
                t_sig, _, _ = res_u
                offset_ms = getattr(track, "time_offset_ms", getattr(track, "offset_ms", 0)) or 0
                offset_samp = max(0, int(self.sr * (offset_ms / 1000.0)))
                max_track_samples = max(max_track_samples, offset_samp + t_sig.shape[0])
                track_buffers.append((t_sig, offset_samp))

        if max_track_samples <= 0:
            return np.zeros((0, 2), dtype=np.float32)
        composite = np.zeros((max_track_samples, 2), dtype=np.float32)
        for t_sig, offset_samp in track_buffers:
            n_c = min(max_track_samples - offset_samp, t_sig.shape[0])
            if n_c > 0:
                composite[offset_samp : offset_samp + n_c] += t_sig[:n_c]
        composite = np.clip(np.nan_to_num(composite, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98)
        if apply_voice_bus_fx and StemLayer.VOICES in project.stems and project.stems[StemLayer.VOICES].fx_chain:
            composite, _ = self.vst_host.process_chain_with_auto_gain(composite, project.stems[StemLayer.VOICES].fx_chain)
        return np.clip(np.nan_to_num(composite, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98).astype(np.float32)

    def start_recording(
        self, project: ProjectModel, line_id: Optional[str] = None, scene_id: Optional[str] = None,
        is_overdub: bool = False, monitor_existing: bool = True, as_layer: bool = False,
        label: Optional[str] = None, speaker: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Inicia gravação de microfone via `sd.InputStream` e opcionalmente monitora overdub."""
        _ = scene_id
        scene, line = self.find_line_by_id(project, line_id or project.selected_line_id)
        if line is None and project.acts and project.acts[0].scenes and project.acts[0].scenes[0].lines:
            scene, line = project.acts[0].scenes[0], project.acts[0].scenes[0].lines[0]
        if line is None:
            return {"ok": False, "spoken": "Nenhuma fala encontrada para gravação."}

        monitor_buf = np.zeros((0, 2), dtype=np.float32)
        if is_overdub and monitor_existing:
            monitor_buf = self.precompose_line_monitoring_buffer(project, line)
            self._last_overdub_monitor_buffer = monitor_buf

        rec_stream: Optional[Any] = None
        with self._recording_lock:
            if self.is_recording:
                return {"ok": False, "is_recording": True, "spoken": "Uma gravação já está em andamento."}
            self._recording_frames = []
            self.is_recording, self.is_overdub, self.monitor_existing = True, is_overdub, monitor_existing
            self.recording_as_layer, self.recording_label = as_layer, label
            self.recording_speaker, self.recording_line_id = speaker or line.speaker, line.id
            self.recording_scene_id, self._recording_start_time = (scene.id if scene else "scene-1"), time.time()
            if has_sounddevice() and not getattr(self, "_headless_test_stream_disabled", False):
                sd_mod = get_sounddevice()
                try:
                    def _rec_callback(indata: np.ndarray, frames: int, _time: Any, _status: Any) -> None:
                        _ = (frames, _time, _status)
                        with self._recording_lock:
                            if self.is_recording:
                                self._recording_frames.append(indata.copy())
                    in_dev = self.query_audio_devices().get("default_input", 0)
                    rec_stream = sd_mod.InputStream(samplerate=self.sr, channels=1, dtype="float32", device=in_dev, callback=_rec_callback)
                    self._recording_stream = rec_stream
                except Exception as exc:
                    _logger.debug("Falha ao abrir InputStream de gravação: %s", exc)
                    self._recording_stream = rec_stream = None
        # Inicia o stream fora de _recording_lock para evitar deadlock com _rec_callback.
        if rec_stream is not None:
            try:
                rec_stream.start()
            except Exception as exc:
                _logger.debug("Falha ao iniciar InputStream de gravação: %s", exc)
                with self._recording_lock:
                    if self._recording_stream is rec_stream:
                        self._recording_stream = None
                try:
                    rec_stream.close()
                except Exception as close_exc:
                    _logger.debug("Falha ao fechar InputStream após erro em start(): %s", close_exc)

        project.is_recording, project.recording_line_id = True, line.id
        if is_overdub and monitor_existing and monitor_buf.shape[0] > 0:
            self._play_buffer_nonblocking(monitor_buf)
        action_label = "Gravando overdub" if is_overdub else "Gravando"
        return {
            "ok": True, "is_recording": True, "is_overdub": is_overdub, "monitor_existing": monitor_existing,
            "as_layer": as_layer, "line_id": line.id,
            "spoken": f"{action_label} na fala de {line.speaker}..." if is_overdub else f"Gravando linha de {line.speaker}...",
        }

    def generate_recording_fallback(self, dur_sec: float, is_overdub: bool = False) -> Tuple[np.ndarray, np.ndarray]:
        """Gera tom sintético com envelope suave para fallback de gravação em modo headless."""
        safe_dur = max(0.2, float(dur_sec))
        n_samp = max(int(self.sr * 0.2), int(self.sr * safe_dur))
        t = np.linspace(0, safe_dur, n_samp, endpoint=False, dtype=np.float32)
        env = (np.clip(np.sin(np.pi * np.linspace(0, 1, n_samp, dtype=np.float32)), 0.0, 1.0)) ** 0.5
        f_fund = 240.0 if is_overdub else 180.0
        sig = (0.35 * np.sin(2 * np.pi * f_fund * t) + 0.15 * np.sin(2 * np.pi * (f_fund * 2) * t)) * env
        sig = np.nan_to_num(sig, copy=False, nan=0.0, posinf=0.98, neginf=-0.98)
        return env, np.clip(np.column_stack([sig, sig]), -0.98, 0.98).astype(np.float32)

    def stop_recording(
        self, project: ProjectModel, whisper_service: Any, as_layer: Optional[bool] = None, label: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Finaliza gravação/overdub, salva WAV, alinha palavras via Whisper e anexa `VoiceTrack`."""
        with self._recording_lock:
            if not self.is_recording:
                return {"ok": False, "is_recording": False, "spoken": "Nenhuma gravação em andamento."}
            self.is_recording = False
            rec_stream = self._recording_stream
            self._recording_stream = None
            target_line_id = self.recording_line_id or project.selected_line_id
            is_overdub = getattr(self, "is_overdub", False)
            effective_as_layer = as_layer if as_layer is not None else getattr(self, "recording_as_layer", False)
            effective_label = label or getattr(self, "recording_label", None)
            speaker, start_time = getattr(self, "recording_speaker", None), self._recording_start_time
            self.recording_line_id = self.recording_scene_id = self.recording_label = self.recording_speaker = None
            self.is_overdub = self.recording_as_layer = False

        # Encerra o stream fora do lock para evitar deadlock com callback PortAudio em andamento.
        if rec_stream is not None:
            try:
                rec_stream.stop(); rec_stream.close()
            except Exception as exc:
                _logger.debug("Falha ao fechar InputStream de gravação: %s", exc)

        with self._recording_lock:
            frames = list(self._recording_frames)
            self._recording_frames.clear()

        # Cancela o streamer fora de _pb_lock para manter ordem de trava consistente com stop_playback().
        if is_overdub:
            self._streamer.cancel()
        with self._pb_lock:
            if is_overdub:
                self._pb_buffer = self._pb_abs_start_ms = None
                self._pb_queue.clear()
                self._pb_played_samples = self._pb_stream_gen = self._pb_pos = 0
                self._pb_loop = False
            self._monitor_buffer, self._monitor_pos = None, 0
            mon_q = getattr(self, "_monitor_queue", None)
            if mon_q is not None:
                mon_q.clear()

        project.is_recording, project.recording_line_id = False, None
        _, line = self.find_line_by_id(project, target_line_id)
        if frames:
            audio_stereo = _normalize_captured_frames(frames)
        else:
            line_dur = float(line.end_ms - line.start_ms) / 1000.0 if line else 1.5
            _, audio_stereo = self.generate_recording_fallback(max(1.2, line_dur if is_overdub else (time.time() - start_time)), is_overdub=is_overdub)

        audio_dir = self.base_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        track_id = f"track-mic-{uuid.uuid4().hex[:6]}"
        wav_path = audio_dir / f"take_{target_line_id}_{track_id}_{int(time.time() * 1000)}.wav"
        sf.write(str(wav_path), audio_stereo, self.sr, subtype="PCM_16")
        self._wav_ram_cache[str(wav_path)] = audio_stereo
        rec_dur_ms = max(200, int((audio_stereo.shape[0] / float(self.sr)) * 1000.0))

        if line is not None:
            aligned = whisper_service.transcribe_or_align_audio(
                audio_path=str(wav_path), fallback_text=line.text,
                speaker=speaker or line.speaker, start_ms=line.start_ms, line_id=line.id,
            )
            track_words = self._build_words_preserving_anchors(project=project, line=line, aligned_words=aligned.words, line_start_ms=line.start_ms)
            track_speaker = speaker or line.speaker
            track_label = effective_label or (
                f"Overdub {len(line.voice_tracks) + 1} ({track_speaker})" if (is_overdub or effective_as_layer)
                else f"Take Mic {len(line.voice_tracks) + 1} ({track_speaker})"
            )
            preset_val = line.spatial_preset.value if hasattr(line.spatial_preset, "value") else str(line.spatial_preset)
            new_track = VoiceTrack(
                id=track_id, voice_id=None, voice_name=None, speaker=track_speaker, audio_file_path=str(wav_path),
                cache_hash=None, source_type="mic", label=track_label, enabled=True, volume=1.0, pan=0.0,
                spatial_preset=preset_val, time_offset_ms=0, duration_ms=rec_dur_ms, words=track_words,
            )
            line.add_voice_track(new_track, as_active=(not effective_as_layer), as_layer=effective_as_layer)
            line.generation_source, line.is_recorded, line.take_id = "MIC_RECORDING", True, track_id
            current_dur_ms = line.end_ms - line.start_ms
            if effective_as_layer:
                max_active_dur = max((t.duration_ms for t in line.get_enabled_tracks()), default=rec_dur_ms)
                if max_active_dur > current_dur_ms:
                    line.end_ms = line.start_ms + max_active_dur
                    self._ripple_subsequent_lines(project, line.id, max_active_dur - current_dur_ms)
            else:
                line.end_ms = line.start_ms + rec_dur_ms
                if rec_dur_ms > current_dur_ms:
                    self._ripple_subsequent_lines(project, line.id, rec_dur_ms - current_dur_ms)
            line.acoustic_markers = []

        self.invalidate_mix_cache()
        spoken_label = "Gravação finalizada (Overdub)" if is_overdub else "Gravação finalizada"
        return {
            "ok": True, "is_recording": False, "is_overdub": is_overdub, "line_id": target_line_id,
            "track_id": track_id, "audio_path": str(wav_path), "duration_ms": rec_dur_ms,
            "words": [w.model_dump() for w in line.words] if line else [],
            "is_multi_track": line.is_multi_track if line else False, "as_layer": effective_as_layer,
            "spoken": f"{spoken_label}. Áudio alinhado à timeline.",
        }
