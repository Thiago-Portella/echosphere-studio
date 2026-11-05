from __future__ import annotations

import math
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import soundfile as sf
from scipy import signal

from backend.engine.dsp_analyzer import DspAnalyzer
from backend.engine.spatial_painter import SpatialPainter
from backend.engine.vst_host import VstHostEngine
from backend.models.project import (
    AcousticEventType,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemLayer,
    VoiceTrack,
    WordToken,
)

try:
    import sounddevice as sd  # type: ignore

    HAS_SOUNDDEVICE = True
except Exception:
    HAS_SOUNDDEVICE = False


class AudioEngine:
    """
    Motor de Áudio Elástico (Ripple + Pin-to-Word + Audition-in-Place + Micro-Loop Zero-Crossing):
    - Mantém a sincronia semântica: cada efeito sonoro ancorado em 'anchor_word_id' tem seu tempo
      calculado dinamicamente como: word.start_ms - event.sync_point_ms + event.offset_ms.
    - Quando uma palavra ou trecho de fala é cortado, recalcula todos os tempos subsequentes
      (Ripple Edit) movendo efeitos e músicas automaticamente junto com a história!
    """

    MIN_GAIN_DB: float = -60.0
    MAX_GAIN_DB: float = 24.0

    def __init__(self, base_dir: Path, sample_rate: int = 44100) -> None:
        self.base_dir = base_dir
        self.sr = sample_rate
        self.dsp = DspAnalyzer(sample_rate=sample_rate)
        self.painter = SpatialPainter(sample_rate=sample_rate)
        self.vst_host = VstHostEngine(sample_rate=sample_rate)
        self.exports_dir = base_dir / "exports"
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        # Cache em RAM para resposta em < 2ms (Zero Disk I/O durante teclas!)
        self._wav_ram_cache: Dict[str, np.ndarray] = {}
        self._cached_mix_master: Optional[np.ndarray] = None
        self._cached_voice_bus: Optional[np.ndarray] = None
        self._cached_bg_bus: Optional[np.ndarray] = None
        self._cached_report: Optional[Dict[str, Any]] = None
        self._mix_dirty: bool = True
        # Motor de streaming PortAudio único e contínuo (latência < 0.1ms e thread-safe!)
        self._pb_lock = threading.Lock()
        self._pb_buffer: Optional[np.ndarray] = None
        self._pb_pos: int = 0
        # Posição absoluta (ms na linha do tempo) do sample 0 do buffer atual; None = áudio fora da timeline
        self._pb_abs_start_ms: Optional[int] = None
        self._pb_loop: bool = False
        self._pb_context: Optional[Dict[str, Any]] = None
        self._stream: Optional[Any] = None
        # Split-Monitoring multi-bus (Monitoração secundária independente)
        self.split_monitoring_enabled: bool = False
        self.main_output_device_id: Optional[int] = None
        self.monitor_output_device_id: Optional[int] = None
        self._monitor_stream: Optional[Any] = None
        self._monitor_buffer: Optional[np.ndarray] = None
        self._monitor_pos: int = 0
        # Estado de gravação de microfone (sd.InputStream) e overdub
        self.is_recording: bool = False
        self.is_overdub: bool = False
        self.monitor_existing: bool = True
        self.recording_as_layer: bool = False
        self.recording_label: Optional[str] = None
        self.recording_speaker: Optional[str] = None
        self.recording_line_id: Optional[str] = None
        self.recording_scene_id: Optional[str] = None
        self._recording_stream: Optional[Any] = None
        self._recording_frames: List[np.ndarray] = []
        self._recording_lock = threading.Lock()
        self._recording_start_time: float = 0.0
        self._last_overdub_monitor_buffer: Optional[np.ndarray] = None
        self._init_persistent_stream()

    def _init_persistent_stream(self) -> None:
        if not HAS_SOUNDDEVICE:
            return
        # Fechar streams anteriores de forma segura
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._monitor_stream is not None:
            try:
                self._monitor_stream.stop()
                self._monitor_stream.close()
            except Exception:
                pass
            self._monitor_stream = None

        try:
            def _callback(outdata: np.ndarray, frames: int, _time: Any, _status: Any) -> None:
                with self._pb_lock:
                    if self._pb_buffer is None:
                        outdata.fill(0.0)
                        return
                    buf_len = self._pb_buffer.shape[0]
                    if self._pb_loop and buf_len > 0:
                        # Loop contínuo: envolve a posição no início do buffer sem encerrar a reprodução
                        written = 0
                        while written < frames:
                            if self._pb_pos >= buf_len:
                                self._pb_pos = 0
                            n = min(frames - written, buf_len - self._pb_pos)
                            outdata[written : written + n] = self._pb_buffer[self._pb_pos : self._pb_pos + n]
                            written += n
                            self._pb_pos += n
                        return
                    rem = buf_len - self._pb_pos
                    if rem <= 0:
                        self._pb_buffer = None
                        self._pb_abs_start_ms = None
                        outdata.fill(0.0)
                        return
                    n = min(frames, rem)
                    outdata[:n] = self._pb_buffer[self._pb_pos : self._pb_pos + n]
                    if n < frames:
                        outdata[n:].fill(0.0)
                    self._pb_pos += n

            stream_kwargs: Dict[str, Any] = {
                "samplerate": self.sr,
                "channels": 2,
                "dtype": "float32",
                "blocksize": 512,
                "callback": _callback,
            }
            if self.main_output_device_id is not None:
                stream_kwargs["device"] = self.main_output_device_id

            self._stream = sd.OutputStream(**stream_kwargs)
            self._stream.start()
        except Exception:
            self._stream = None

        # Inicializa stream secundário para monitoração (Split-Monitoring) se habilitado e configurado
        if (
            self.split_monitoring_enabled
            and self.monitor_output_device_id is not None
            and self.monitor_output_device_id != self.main_output_device_id
        ):
            try:
                def _monitor_callback(outdata: np.ndarray, frames: int, _time: Any, _status: Any) -> None:
                    with self._pb_lock:
                        if self._monitor_buffer is None:
                            outdata.fill(0.0)
                            return
                        rem = self._monitor_buffer.shape[0] - self._monitor_pos
                        if rem <= 0 and self._pb_loop and self._monitor_buffer.shape[0] > 0:
                            self._monitor_pos = 0
                            rem = self._monitor_buffer.shape[0]
                        if rem <= 0:
                            self._monitor_buffer = None
                            outdata.fill(0.0)
                            return
                        n = min(frames, rem)
                        outdata[:n] = self._monitor_buffer[self._monitor_pos : self._monitor_pos + n]
                        if n < frames:
                            outdata[n:].fill(0.0)
                        self._monitor_pos += n

                self._monitor_stream = sd.OutputStream(
                    device=self.monitor_output_device_id,
                    samplerate=self.sr,
                    channels=2,
                    dtype="float32",
                    blocksize=512,
                    callback=_monitor_callback,
                )
                self._monitor_stream.start()
            except Exception:
                self._monitor_stream = None

    def query_audio_devices(self) -> Dict[str, Any]:
        """
        Enumera os dispositivos de áudio físicos e virtuais do sistema via PortAudio (sounddevice).
        """
        devices: List[Dict[str, Any]] = []
        default_output = 0
        default_input = 0
        if HAS_SOUNDDEVICE:
            try:
                devs = sd.query_devices()
                default_dev = sd.default.device
                if isinstance(default_dev, (list, tuple)) and len(default_dev) >= 2:
                    default_input = (
                        int(default_dev[0])
                        if default_dev[0] is not None and default_dev[0] >= 0
                        else 0
                    )
                    default_output = (
                        int(default_dev[1])
                        if default_dev[1] is not None and default_dev[1] >= 0
                        else 0
                    )

                if isinstance(devs, dict):
                    dev_list = [devs]
                elif isinstance(devs, list):
                    dev_list = devs
                else:
                    dev_list = list(devs)

                for idx, d in enumerate(dev_list):
                    try:
                        devices.append(
                            {
                                "id": idx,
                                "name": str(d.get("name", f"Dispositivo {idx}")),
                                "host_api": str(d.get("hostapi", "")),
                                "max_output_channels": int(d.get("max_output_channels", 0)),
                                "max_input_channels": int(d.get("max_input_channels", 0)),
                            }
                        )
                    except Exception:
                        continue
            except Exception:
                pass

        if not devices:
            devices = [
                {
                    "id": 0,
                    "name": "Padrão do Sistema",
                    "host_api": "Default",
                    "max_output_channels": 2,
                    "max_input_channels": 2,
                },
                {
                    "id": 1,
                    "name": "Fones de Ouvido / Monitor Secundário",
                    "host_api": "Default",
                    "max_output_channels": 2,
                    "max_input_channels": 0,
                },
            ]

        return {
            "devices": devices,
            "default_output": default_output,
            "default_input": default_input,
        }

    def set_split_monitoring(
        self,
        enabled: bool,
        main_device_id: Optional[int] = None,
        monitor_device_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Configura o Split-Monitoring (barramento duplo) e re-inicializa os streams seletivamente.
        """
        self.split_monitoring_enabled = enabled
        if main_device_id is not None:
            self.main_output_device_id = main_device_id
        if monitor_device_id is not None:
            self.monitor_output_device_id = monitor_device_id
        self._init_persistent_stream()
        return {
            "status": "ok",
            "split_monitoring_enabled": self.split_monitoring_enabled,
            "main_device_id": self.main_output_device_id,
            "monitor_device_id": self.monitor_output_device_id,
        }

    def close(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        if self._monitor_stream is not None:
            try:
                self._monitor_stream.stop()
                self._monitor_stream.close()
            except Exception:
                pass
            self._monitor_stream = None
        if self._recording_stream is not None:
            try:
                self._recording_stream.stop()
                self._recording_stream.close()
            except Exception:
                pass
            self._recording_stream = None

    def invalidate_mix_cache(self) -> None:
        self._mix_dirty = True

    def _load_wav_cached(self, path_str: str) -> Optional[np.ndarray]:
        if not path_str:
            return None
        if path_str in self._wav_ram_cache:
            return self._wav_ram_cache[path_str]
        p = Path(path_str)
        if not p.is_absolute():
            p = self.base_dir / p
        if not p.exists():
            mirror = self.base_dir / "assets" / "elevenlabs_cache" / "takes" / p.name
            if mirror.exists():
                try:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    import shutil
                    shutil.copy2(str(mirror), str(p))
                except Exception:
                    p = mirror
            else:
                return None
        try:
            sig, file_sr = sf.read(str(p), dtype="float32", always_2d=True)
            if sig.shape[1] == 1:
                stereo = np.column_stack([sig[:, 0], sig[:, 0]]).astype(np.float32)
            else:
                stereo = sig[:, :2].astype(np.float32)
            if int(file_sr) != int(self.sr) and stereo.shape[0] > 0:
                old_len = stereo.shape[0]
                new_len = max(1, int(old_len * (float(self.sr) / float(file_sr))))
                x_old = np.linspace(0.0, 1.0, old_len, dtype=np.float32)
                x_new = np.linspace(0.0, 1.0, new_len, dtype=np.float32)
                stereo = np.column_stack(
                    [
                        np.interp(x_new, x_old, stereo[:, 0]),
                        np.interp(x_new, x_old, stereo[:, 1]),
                    ]
                ).astype(np.float32)
            self._wav_ram_cache[path_str] = stereo
            return stereo
        except Exception:
            return None

    def find_word_by_id(self, project: ProjectModel, word_id: Optional[str]) -> Tuple[Optional[Scene], Optional[DialogueLine], Optional[WordToken]]:
        if not word_id:
            return None, None, None
        for act in project.acts:
            for scene in act.scenes:
                for line in scene.lines:
                    for word in line.words:
                        if word.id == word_id:
                            return scene, line, word
        return None, None, None

    def find_line_by_id(self, project: ProjectModel, line_id: Optional[str]) -> Tuple[Optional[Scene], Optional[DialogueLine]]:
        if not line_id:
            return None, None
        for act in project.acts:
            for scene in act.scenes:
                for line in scene.lines:
                    if line.id == line_id:
                        return scene, line
        return None, None

    def _shift_line_and_following_by_ms(
        self,
        project: ProjectModel,
        target_line_id: str,
        delta_ms: int,
    ) -> None:
        """
        Desloca temporalmente `target_line_id` e todas as falas subsequentes na história por `delta_ms`
        (positivo para abrir espaço/pré-roll antes da fala, negativo para recuar ao remover o pré-roll).
        """
        if delta_ms == 0:
            return
        seen_target = False
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id == target_line_id:
                        seen_target = True
                    if seen_target:
                        old_dur = max(200, ln.end_ms - ln.start_ms)
                        ln.start_ms = max(0, ln.start_ms + delta_ms)
                        ln.end_ms = ln.start_ms + old_dur
                        seen_tokens: set[int] = set()
                        for w in getattr(ln, "words", []) or []:
                            if id(w) not in seen_tokens:
                                w_dur = max(40, w.end_ms - w.start_ms)
                                w.start_ms = max(ln.start_ms, w.start_ms + delta_ms)
                                w.end_ms = w.start_ms + w_dur
                                seen_tokens.add(id(w))
                        for trk in getattr(ln, "voice_tracks", []) or []:
                            for tw in getattr(trk, "words", []) or []:
                                if id(tw) not in seen_tokens:
                                    tw_dur = max(40, tw.end_ms - tw.start_ms)
                                    tw.start_ms = max(ln.start_ms, tw.start_ms + delta_ms)
                                    tw.end_ms = tw.start_ms + tw_dur
                                    seen_tokens.add(id(tw))
                            for uw in getattr(trk, "unaligned_words", []) or []:
                                if id(uw) not in seen_tokens:
                                    uw_dur = max(40, uw.end_ms - uw.start_ms)
                                    uw.start_ms = max(ln.start_ms, uw.start_ms + delta_ms)
                                    uw.end_ms = uw.start_ms + uw_dur
                                    seen_tokens.add(id(uw))
                        for mk in getattr(ln, "acoustic_markers", []) or []:
                            mk_dur = max(20, mk.end_ms - mk.start_ms)
                            mk.start_ms = max(ln.start_ms, mk.start_ms + delta_ms)
                            mk.end_ms = mk.start_ms + mk_dur

    def _sync_line_durations_and_prevent_overlap(self, project: ProjectModel) -> None:
        """
        Garante que a janela [start_ms, end_ms] de cada fala reflita a duração real do seu arquivo WAV
        em disco/cache, que nenhuma fala atropele a fala anterior na linha do tempo e que janelas de
        antecedência (pré-roll de música/ambiência/SFX) sejam preservadas.
        """
        prev_end_ms = 0
        is_first_global_line = True
        for act in project.acts:
            for scene in act.scenes:
                scene_events = getattr(scene, "scene_events", []) or []
                for l_idx, line in enumerate(scene.lines):
                    line_word_ids = {w.id for w in line.words}
                    max_preroll_any_ms = 0
                    max_preroll_ripple_ms = 0
                    for ev in scene_events:
                        if getattr(ev, "muted", False):
                            continue
                        off = int(getattr(ev, "offset_ms", 0) or 0)
                        if off >= 0:
                            continue
                        is_on_line = (ev.anchor_word_id in line_word_ids) or (
                            ev.anchor_word_id is None and l_idx == 0
                        )
                        if is_on_line:
                            pre_ms = abs(off)
                            if pre_ms > max_preroll_any_ms:
                                max_preroll_any_ms = pre_ms
                            if str(getattr(ev, "entry_mode", "RIPPLE")).upper() != "OVERLAP":
                                if pre_ms > max_preroll_ripple_ms:
                                    max_preroll_ripple_ms = pre_ms

                    # 1. Evita sobreposição com a fala anterior e preserva pré-roll (lead-in),
                    # respeitando pausa/sobreposição dramática explícita (timing_explicitly_set / custom_gap_ms).
                    shift_ms = 0
                    if is_first_global_line:
                        if getattr(line, "timing_explicitly_set", False) and getattr(line, "custom_gap_ms", None) is not None:
                            target_start = max(0, int(line.custom_gap_ms or 0))
                            shift_ms = target_start - line.start_ms
                        elif max_preroll_any_ms > 0 and line.start_ms < max_preroll_any_ms:
                            shift_ms = max_preroll_any_ms - line.start_ms
                    else:
                        if getattr(line, "timing_explicitly_set", False) and getattr(line, "custom_gap_ms", None) is not None:
                            target_start = max(0, prev_end_ms + int(line.custom_gap_ms or 0))
                            shift_ms = target_start - line.start_ms
                        else:
                            min_gap = max(250, max_preroll_ripple_ms)
                            target_gap = max(300, max_preroll_ripple_ms)
                            if prev_end_ms > 0 and line.start_ms < prev_end_ms + min_gap:
                                shift_ms = (prev_end_ms + target_gap) - line.start_ms

                    if shift_ms != 0:
                        line.start_ms = max(0, line.start_ms + shift_ms)
                        line.end_ms = max(line.start_ms + 200, line.end_ms + shift_ms)
                        seen_tokens: set[int] = set()
                        for w in line.words:
                            if id(w) not in seen_tokens:
                                w.start_ms = max(0, w.start_ms + shift_ms)
                                w.end_ms = max(w.start_ms + 40, w.end_ms + shift_ms)
                                seen_tokens.add(id(w))
                        for trk in getattr(line, "voice_tracks", []) or []:
                            for tw in getattr(trk, "words", []) or []:
                                if id(tw) not in seen_tokens:
                                    tw.start_ms = max(0, tw.start_ms + shift_ms)
                                    tw.end_ms = max(tw.start_ms + 40, tw.end_ms + shift_ms)
                                    seen_tokens.add(id(tw))
                        for m in line.acoustic_markers:
                            m.start_ms = max(0, m.start_ms + shift_ms)
                            m.end_ms = max(m.start_ms + 20, m.end_ms + shift_ms)

                    is_first_global_line = False

                    # 2. Sincroniza end_ms com a duração real do áudio da fala
                    raw_v = self._load_wav_cached(line.audio_path or "")
                    max_track_samples = raw_v.shape[0] if (raw_v is not None and raw_v.shape[0] > 0) else 0
                    for trk in getattr(line, "voice_tracks", []) or []:
                        if trk.enabled:
                            t_wav = self._load_wav_cached(trk.audio_file_path or getattr(trk, "audio_path", None) or "")
                            if t_wav is not None and t_wav.shape[0] > max_track_samples:
                                max_track_samples = t_wav.shape[0]
                        tw_list = getattr(trk, "words", None) or []
                        if tw_list:
                            t_off = int(getattr(trk, "time_offset_ms", 0) or 0)
                            t_base = line.start_ms + t_off
                            first_rel_ref = max(0, min(500, (line.words[0].start_ms - line.start_ms) if line.words else 80))
                            if tw_list[0].start_ms < t_base or (tw_list[0].start_ms - t_base) > 1200:
                                fix_shift = (t_base + first_rel_ref) - tw_list[0].start_ms
                                for tw in tw_list:
                                    tw.start_ms = max(t_base, tw.start_ms + fix_shift)
                                    tw.end_ms = max(tw.start_ms + 40, tw.end_ms + fix_shift)
                    if max_track_samples > 0:
                        real_dur_ms = max(200, int((max_track_samples / float(self.sr)) * 1000.0))
                        line.end_ms = line.start_ms + real_dur_ms
                        if line.words:
                            max_w_end = max(w.end_ms for w in line.words)
                            min_w_start = min(w.start_ms for w in line.words)
                            # Se os tokens de palavra ultrapassarem o fim da fala ou estiverem desalinhados, reescala proporcionalmente
                            if max_w_end > line.end_ms or min_w_start < line.start_ms:
                                old_span = max(100, max_w_end - min_w_start)
                                usable_dur = max(150, real_dur_ms - 80)
                                for w in line.words:
                                    rel_s = max(0, w.start_ms - min_w_start)
                                    rel_e = max(rel_s + 50, w.end_ms - min_w_start)
                                    new_s = line.start_ms + int((rel_s / float(old_span)) * usable_dur)
                                    new_e = line.start_ms + int((rel_e / float(old_span)) * usable_dur)
                                    w.start_ms = min(line.end_ms - 40, max(line.start_ms, new_s))
                                    w.end_ms = min(line.end_ms, max(w.start_ms + 40, new_e))

                    prev_end_ms = line.end_ms

    def resolve_event_timeline_window(self, project: ProjectModel, event: AnchoredEvent) -> Tuple[int, int]:
        """
        Calcula o início e fim real em milissegundos de um evento ancorado:
        - Se tiver anchor_word_id:
          - Para SFX pontual com offset_ms == 0, alinha o Sync Point (pico de impacto) no início da palavra.
          - Para AMBIENCE/MUSIC ou quando há offset_ms explícito (ex.: antecedência -3000ms), inicia em word.start_ms + offset_ms.
          - Se loop_scene=True (padrão de AMBIENCE e MUSIC), estende até o fim da cena atual (+ crossfade).
        """
        if event.anchor_word_id:
            sc, _, word = self.find_word_by_id(project, event.anchor_word_id)
            if word:
                eff_sync = (
                    event.sync_point_ms
                    if (event.layer == StemLayer.SFX and int(event.offset_ms or 0) == 0)
                    else 0
                )
                start_ms = max(0, word.start_ms - eff_sync + int(event.offset_ms or 0))
                if event.loop_scene and sc and sc.lines:
                    scene_end = sc.lines[-1].end_ms
                    for act in project.acts:
                        for idx, s_item in enumerate(act.scenes):
                            if s_item.id == sc.id and idx + 1 < len(act.scenes):
                                scene_end += getattr(sc, "crossfade_ms", 1200)
                    dur = max(event.duration_ms, scene_end - start_ms)
                    return start_ms, start_ms + dur
                return start_ms, start_ms + event.duration_ms

        # Caso seja ambiência/música ancorada na cena inteira
        for act in project.acts:
            for idx, scene in enumerate(act.scenes):
                if scene.id == event.scene_id and scene.lines:
                    scene_start = scene.lines[0].start_ms + int(event.offset_ms or 0)
                    scene_end = scene.lines[-1].end_ms
                    # Se houver uma próxima cena, estende a duração pela janela de crossfade da cena
                    if idx + 1 < len(act.scenes):
                        scene_end += getattr(scene, "crossfade_ms", 1200)
                    eff_start = max(0, scene_start)
                    dur = max(event.duration_ms, scene_end - eff_start) if event.loop_scene else event.duration_ms
                    return eff_start, eff_start + dur

        return max(0, event.offset_ms), max(0, event.offset_ms) + event.duration_ms

    def delete_word_or_selection_with_ripple(
        self,
        project: ProjectModel,
        word_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Corta a palavra ou seleção de intervalo com corte cirúrgico da forma de onda (.wav)
        no cruzamento por zero (Zero-Crossing) com micro-crossfade de 5ms e aplica o Efeito Ripple:
        todas as palavras e falas posteriores recuam no tempo, e efeitos sonoros ancorados
        acompanham a história em sincronia exata!
        """
        sel_start = getattr(project, "selection_start_ms", None)
        sel_end = getattr(project, "selection_end_ms", None)
        has_range = sel_start is not None and sel_end is not None and sel_end > sel_start

        if has_range:
            cut_start_ms = int(sel_start)  # type: ignore
            cut_end_ms = int(sel_end)      # type: ignore
            target_scene = None
            target_line = None
            for act in project.acts:
                for sc in act.scenes:
                    for ln in sc.lines:
                        if not (ln.end_ms < cut_start_ms or ln.start_ms > cut_end_ms):
                            target_line = ln
                            target_scene = sc
                            break
                    if target_line:
                        break
                if target_line:
                    break
            if not target_line:
                target_scene, target_line = self.find_line_by_id(project, project.selected_line_id)
            line = target_line
            scene = target_scene
            word = None
            is_selection_cut = True
            removed_text = f"intervalo de {cut_start_ms}ms a {cut_end_ms}ms"
        else:
            target_id = word_id or project.selected_word_id
            scene, line, word = self.find_word_by_id(project, target_id)
            if not line or not word:
                return {"ok": False, "spoken": "Nenhuma palavra ou seleção válida para corte."}
            cut_start_ms = word.start_ms
            cut_end_ms = word.end_ms
            removed_text = word.text
            is_selection_cut = False

        if not line:
            return {"ok": False, "spoken": "Nenhuma fala encontrada para corte."}

        # 1. Carrega ou cria áudio da fala para corte genuíno na forma de onda
        # Suporta fatiamento simultâneo de todas as faixas ativas (VoiceTracks)
        audio_dir = self.base_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        timestamp_ms = int(time.time() * 1000)

        def _splice_waveform(raw_w: np.ndarray, rel_s_ms: int, rel_e_ms: int) -> Tuple[np.ndarray, int, int]:
            w_orig_len = raw_w.shape[0]
            target_s_samp = int(self.sr * (rel_s_ms / 1000.0))
            target_e_samp = int(self.sr * (rel_e_ms / 1000.0))

            zc_s = self.dsp.find_nearest_zero_crossing(raw_w, target_s_samp, search_window_ms=15)
            zc_e = self.dsp.find_nearest_zero_crossing(raw_w, target_e_samp, search_window_ms=15)
            zc_s = max(0, min(w_orig_len, zc_s))
            zc_e = max(zc_s, min(w_orig_len, zc_e))

            xfade_l = max(8, int(self.sr * 0.005))
            p_cut = raw_w[:zc_s]
            post_c = raw_w[zc_e:]

            if p_cut.shape[0] >= xfade_l and post_c.shape[0] >= xfade_l:
                f_out = np.linspace(1.0, 0.0, xfade_l, dtype=np.float32)[:, None]
                f_in = np.linspace(0.0, 1.0, xfade_l, dtype=np.float32)[:, None]
                p_head = p_cut[:-xfade_l]
                p_tail = p_cut[-xfade_l:]
                post_h = post_c[:xfade_l]
                post_t = post_c[xfade_l:]
                cross = p_tail * f_out + post_h * f_in
                spliced_w = np.vstack([p_head, cross, post_t])
            elif p_cut.shape[0] > 0 and post_c.shape[0] > 0:
                m_l = min(p_cut.shape[0], post_c.shape[0])
                f_out = np.linspace(1.0, 0.0, m_l, dtype=np.float32)[:, None]
                f_in = np.linspace(0.0, 1.0, m_l, dtype=np.float32)[:, None]
                cross = p_cut[-m_l:] * f_out + post_c[:m_l] * f_in
                spliced_w = np.vstack([p_cut[:-m_l], cross, post_c[m_l:]])
            elif p_cut.shape[0] > 0:
                spliced_w = p_cut.copy()
                m_l = min(xfade_l, spliced_w.shape[0])
                if m_l > 0:
                    spliced_w[-m_l:] *= np.linspace(1.0, 0.0, m_l, dtype=np.float32)[:, None]
            elif post_c.shape[0] > 0:
                spliced_w = post_c.copy()
                m_l = min(xfade_l, spliced_w.shape[0])
                if m_l > 0:
                    spliced_w[:m_l] *= np.linspace(0.0, 1.0, m_l, dtype=np.float32)[:, None]
            else:
                spliced_w = np.zeros((int(self.sr * 0.1), 2), dtype=np.float32)

            orig_d_ms = max(50, int((w_orig_len / float(self.sr)) * 1000.0))
            new_d_ms = max(50, int((spliced_w.shape[0] / float(self.sr)) * 1000.0))
            return spliced_w, orig_d_ms, new_d_ms

        active_tracks = (
            [t for t in line.voice_tracks if t.enabled]
            if getattr(line, "voice_tracks", None)
            else []
        )
        if not active_tracks and getattr(line, "voice_tracks", None):
            active_tracks = [line.get_active_track() or line.voice_tracks[0]]

        if active_tracks:
            primary_dest_path = None
            primary_orig_dur_ms = max(50, line.end_ms - line.start_ms)
            primary_new_dur_ms = 50

            for track in active_tracks:
                track_path = track.audio_file_path or getattr(track, "audio_path", None)
                raw_t = None
                if track_path:
                    raw_t = self._load_wav_cached(track_path)
                    if raw_t is None and Path(track_path).exists():
                        try:
                            sig, _ = sf.read(track_path, dtype="float32", always_2d=True)
                            raw_t = sig[:, :2].astype(np.float32)
                            self._wav_ram_cache[track_path] = raw_t
                        except Exception:
                            raw_t = None
                if raw_t is None:
                    line_span_ms = max(200, line.end_ms - line.start_ms)
                    dur_samples = int(self.sr * (line_span_ms / 1000.0))
                    t = np.linspace(0, line_span_ms / 1000.0, dur_samples, endpoint=False, dtype=np.float32)
                    sig = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
                    raw_t = np.column_stack([sig, sig])

                t_orig_len = raw_t.shape[0]
                t_offset_ms = getattr(track, "time_offset_ms", 0) or getattr(track, "offset_ms", 0) or 0
                rel_start_ms = max(0, cut_start_ms - (line.start_ms + t_offset_ms))
                t_dur_ms = int((t_orig_len / float(self.sr)) * 1000.0)
                rel_end_ms = min(t_dur_ms, max(rel_start_ms + 10, cut_end_ms - (line.start_ms + t_offset_ms)))

                spliced_t, orig_d, new_d = _splice_waveform(raw_t, rel_start_ms, rel_end_ms)
                dest_track_path = audio_dir / f"take_{line.id}_{track.id}_{timestamp_ms}.wav"
                try:
                    sf.write(str(dest_track_path), spliced_t, self.sr)
                    if getattr(project, "id", "") not in ("demo", "proj-echosphere-demo"):
                        mirror_dir = self.base_dir / "assets" / "elevenlabs_cache" / "takes"
                        mirror_dir.mkdir(parents=True, exist_ok=True)
                        sf.write(str(mirror_dir / dest_track_path.name), spliced_t, self.sr)
                except Exception:
                    pass
                self._wav_ram_cache[str(dest_track_path)] = spliced_t
                track.audio_file_path = str(dest_track_path)
                track.audio_path = str(dest_track_path)
                track.cache_hash = None
                track.duration_ms = new_d

                is_primary_or_active = (track.id == line.active_track_id) or (track == active_tracks[0])
                if is_primary_or_active and primary_dest_path is None:
                    primary_dest_path = dest_track_path
                    primary_orig_dur_ms = orig_d
                    primary_new_dur_ms = new_d

            line.audio_path = str(primary_dest_path)
            line.cache_hash = None
            cut_duration_ms = max(20, primary_orig_dur_ms - primary_new_dur_ms)
            line.end_ms = line.start_ms + primary_new_dur_ms
        else:
            raw_audio = None
            if line.audio_path:
                raw_audio = self._load_wav_cached(line.audio_path)
                if raw_audio is None and Path(line.audio_path).exists():
                    try:
                        sig, _ = sf.read(line.audio_path, dtype="float32", always_2d=True)
                        raw_audio = sig[:, :2].astype(np.float32)
                        self._wav_ram_cache[line.audio_path] = raw_audio
                    except Exception:
                        raw_audio = None
            if raw_audio is None:
                line_span_ms = max(200, line.end_ms - line.start_ms)
                dur_samples = int(self.sr * (line_span_ms / 1000.0))
                t = np.linspace(0, line_span_ms / 1000.0, dur_samples, endpoint=False, dtype=np.float32)
                sig = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
                raw_audio = np.column_stack([sig, sig])
            orig_len_samp = raw_audio.shape[0]
            rel_start_ms = max(0, cut_start_ms - line.start_ms)
            rel_end_ms = min(int((orig_len_samp / float(self.sr)) * 1000.0), max(rel_start_ms + 10, cut_end_ms - line.start_ms))
            spliced_audio, orig_dur_ms, new_dur_ms = _splice_waveform(raw_audio, rel_start_ms, rel_end_ms)
            dest_path = audio_dir / f"take_{line.id}_{timestamp_ms}.wav"
            try:
                sf.write(str(dest_path), spliced_audio, self.sr)
            except Exception:
                pass
            self._wav_ram_cache[str(dest_path)] = spliced_audio
            line.audio_path = str(dest_path)
            line.cache_hash = None
            cut_duration_ms = max(20, orig_dur_ms - new_dur_ms)
            line.end_ms = line.start_ms + new_dur_ms

        # 2. Atualiza ou remove palavras e reconstrói texto
        deleted_word_ids = set()
        if is_selection_cut:
            kept_words: List[WordToken] = []
            for w in line.words:
                # Palavra totalmente contida dentro do intervalo de corte -> remove
                if w.start_ms >= cut_start_ms and w.end_ms <= cut_end_ms:
                    deleted_word_ids.add(w.id)
                    continue
                # Se o corte intercepta a palavra:
                if w.start_ms < cut_start_ms < w.end_ms:
                    if w.end_ms <= cut_end_ms:
                        # Cortou a cauda da palavra: grampeia fim no início do corte
                        w.end_ms = max(w.start_ms + 40, cut_start_ms)
                    else:
                        # Corte estritamente dentro da palavra: encurta a duração
                        w.end_ms = max(w.start_ms + 40, w.end_ms - cut_duration_ms)
                elif cut_start_ms <= w.start_ms < cut_end_ms:
                    # Cortou a cabeça da palavra: novo início no início do corte e fim recuado
                    w.start_ms = cut_start_ms
                    w.end_ms = max(w.start_ms + 40, w.end_ms - cut_duration_ms)
                elif w.start_ms >= cut_end_ms:
                    # Palavra completamente posterior ao corte: desloca para trás
                    w.start_ms = max(line.start_ms, w.start_ms - cut_duration_ms)
                    w.end_ms = max(w.start_ms + 40, w.end_ms - cut_duration_ms)
                # Garante que os limites sejam estritamente válidos e caibam na linha
                w.start_ms = max(line.start_ms, min(line.end_ms, w.start_ms))
                w.end_ms = max(w.start_ms + 40, min(line.end_ms, w.end_ms))
                if w.end_ms > w.start_ms:
                    kept_words.append(w)
            # Monotonicidade entre palavras consecutivas
            for i in range(len(kept_words) - 1):
                if kept_words[i].end_ms > kept_words[i + 1].start_ms:
                    kept_words[i].end_ms = max(kept_words[i].start_ms + 20, kept_words[i + 1].start_ms)
            line.words = kept_words
        elif word:
            deleted_word_ids.add(word.id)
            line.words = [w for w in line.words if w.id != word.id]
            for w in line.words:
                if w.start_ms > cut_start_ms:
                    w.start_ms = max(line.start_ms, w.start_ms - cut_duration_ms)
                    w.end_ms = max(w.start_ms + 40, w.end_ms - cut_duration_ms)
        line.text = " ".join(w.text for w in line.words)

        # Atualiza as palavras em todas as faixas ativas também
        for track in getattr(line, "voice_tracks", []):
            if track.words:
                track.words = list(line.words)

        # 3. Preserva âncoras de efeitos sonoros em scene.events ou scene.scene_events
        all_scene_events = []
        if scene:
            if hasattr(scene, "events") and scene.events:
                all_scene_events.extend(scene.events)
            if hasattr(scene, "scene_events") and scene.scene_events:
                all_scene_events.extend(scene.scene_events)

        if deleted_word_ids and all_scene_events:
            surviving_words = [w for w in line.words if w.id not in deleted_word_ids]
            for ev in all_scene_events:
                if ev.anchor_word_id in deleted_word_ids:
                    if surviving_words:
                        best_w = min(surviving_words, key=lambda sw: abs(sw.start_ms - cut_start_ms))
                        ev.anchor_word_id = best_w.id
                    else:
                        ev.anchor_word_id = None

        # 4. Desloca falas e palavras subsequentes em toda a história (Ripple Automático)
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id != line.id:
                        if ln.start_ms > cut_start_ms:
                            ln.start_ms = max(0, ln.start_ms - cut_duration_ms)
                        if ln.end_ms > cut_start_ms:
                            ln.end_ms = max(ln.start_ms + 50, ln.end_ms - cut_duration_ms)
                        seen_tokens: set[int] = set()
                        for w in ln.words:
                            if id(w) not in seen_tokens and w.start_ms > cut_start_ms:
                                w.start_ms = max(0, w.start_ms - cut_duration_ms)
                                w.end_ms = max(w.start_ms + 40, w.end_ms - cut_duration_ms)
                                seen_tokens.add(id(w))
                        for trk in getattr(ln, "voice_tracks", []) or []:
                            for tw in getattr(trk, "words", []) or []:
                                if id(tw) not in seen_tokens and tw.start_ms > cut_start_ms:
                                    tw.start_ms = max(0, tw.start_ms - cut_duration_ms)
                                    tw.end_ms = max(tw.start_ms + 40, tw.end_ms - cut_duration_ms)
                                    seen_tokens.add(id(tw))

        # 5. Limpa limites de seleção após o corte
        project.selection_start_ms = None
        project.selection_end_ms = None

        # 6. Seleciona próxima palavra na fala
        if line.words:
            project.selected_word_id = line.words[0].id
            project.cursor_ms = line.words[0].start_ms

        self.invalidate_mix_cache()

        if is_selection_cut:
            spoken = (
                f"Seleção de intervalo cortada no cruzamento por zero com micro-crossfade de 5ms. "
                f"Ripple aplicado: história recuou {cut_duration_ms} milissegundos em sincronia."
            )
        else:
            spoken = (
                f"Palavra '{removed_text}' cortada com Zero-Crossing e micro-crossfade de 5ms. "
                f"Ripple aplicado: história e efeitos ancorados recuaram {cut_duration_ms} milissegundos em sincronia."
            )

        return {
            "ok": True,
            "removed_word": removed_text,
            "ripple_shift_ms": cut_duration_ms,
            "line_id": line.id,
            "line_end_ms": line.end_ms,
            "spoken": spoken,
        }

    def batch_cleanup(
        self,
        project: ProjectModel,
        action: str = "attenuate_breaths",
        attenuation_db: float = -12.0,
        max_pause_ms: float = 400.0,
        line_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Limpeza de Voz em Lote (Pilar 3 do PRD):
        - attenuate_breaths: Atenua respirações detectadas pelo valor em dB especificado
          (ex: -12 dB) com micro-crossfade suave de 10ms nas extremidades para evitar estalo.
        - shorten_pauses: Encurta pausas longas (> max_pause_ms, ex: 0.4s) recortando o excesso
          de silêncio no cruzamento por zero com micro-crossfade e aplicando efeito ripple na timeline.
        Em todos os casos, o novo áudio é salvo em assets/audio/take_<id>_<timestamp>.wav com
        line.cache_hash = None para preservar a imutabilidade do cache da ElevenLabs.
        """
        target_lines: List[Tuple[Scene, DialogueLine]] = []
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if line_id is None or ln.id == line_id:
                        target_lines.append((sc, ln))

        if not target_lines:
            return {
                "ok": False,
                "status": "error",
                "modified_count": 0,
                "spoken": "Nenhuma fala encontrada para limpeza em lote.",
                "project": project.model_dump(),
            }

        act_key = (action or "").lower().strip()
        is_breath_act = "breath" in act_key or "respira" in act_key
        is_pause_act = "pause" in act_key or "pausa" in act_key or "silenc" in act_key

        modified_count = 0
        audio_dir = self.base_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        timestamp_base = int(time.time() * 1000)

        for sc, ln in target_lines:
            if not ln.audio_path:
                continue

            raw_sig = self._load_wav_cached(ln.audio_path)
            if raw_sig is None and Path(ln.audio_path).exists():
                try:
                    sig, _ = sf.read(ln.audio_path, dtype="float32", always_2d=True)
                    raw_sig = sig[:, :2].astype(np.float32)
                    self._wav_ram_cache[ln.audio_path] = raw_sig
                except Exception:
                    raw_sig = None

            if raw_sig is None or raw_sig.shape[0] < 64:
                continue

            audio = raw_sig.copy()
            line_modified = False

            if is_breath_act:
                # 1. Atenuação de Respirações (-12dB com 10ms micro-crossfade)
                # Garante marcadores atualizados para a fala
                markers = self.dsp.analyze_semantic_xray(audio, ln.id, line_offset_ms=0)
                breath_markers = [m for m in markers if m.event_type == AcousticEventType.BREATH]
                if not breath_markers and ln.acoustic_markers:
                    for am in ln.acoustic_markers:
                        if am.event_type == AcousticEventType.BREATH:
                            # Converte tempo de timeline para relativo ao arquivo de áudio da fala
                            rel_s = max(0, am.start_ms - ln.start_ms)
                            rel_e = min(int((audio.shape[0] / float(self.sr)) * 1000.0), am.end_ms - ln.start_ms)
                            if rel_e > rel_s:
                                breath_markers.append(am.model_copy(update={"start_ms": rel_s, "end_ms": rel_e}))

                if breath_markers:
                    gain_lin = 10.0 ** (attenuation_db / 20.0)
                    fade_len = max(8, int(self.sr * 0.010))  # 10ms

                    for bm in breath_markers:
                        s_samp = max(0, min(audio.shape[0] - 1, int(self.sr * (bm.start_ms / 1000.0))))
                        e_samp = max(s_samp + 1, min(audio.shape[0], int(self.sr * (bm.end_ms / 1000.0))))
                        dur_samp = e_samp - s_samp
                        if dur_samp < 4:
                            continue

                        f_in = min(fade_len, dur_samp // 2)
                        f_out = min(fade_len, dur_samp // 2)

                        if f_in > 0:
                            ramp_down = np.linspace(1.0, gain_lin, f_in, dtype=np.float32)[:, None]
                            audio[s_samp : s_samp + f_in] *= ramp_down
                        if s_samp + f_in < e_samp - f_out:
                            audio[s_samp + f_in : e_samp - f_out] *= gain_lin
                        if f_out > 0:
                            ramp_up = np.linspace(gain_lin, 1.0, f_out, dtype=np.float32)[:, None]
                            audio[e_samp - f_out : e_samp] *= ramp_up

                        line_modified = True

                    # Atualiza os marcadores acústicos na fala após a atenuação
                    for m in ln.acoustic_markers:
                        if m.event_type == AcousticEventType.BREATH:
                            m.peak_db = round(m.peak_db + attenuation_db, 1)

            elif is_pause_act:
                # 2. Encurtamento de Pausas Longas (> max_pause_ms, ex: 0.4s)
                markers = self.dsp.analyze_semantic_xray(audio, ln.id, line_offset_ms=0)
                pause_markers = [
                    m for m in markers
                    if m.event_type == AcousticEventType.LONG_PAUSE and (m.end_ms - m.start_ms) > max_pause_ms
                ]
                if not pause_markers and ln.acoustic_markers:
                    for am in ln.acoustic_markers:
                        if am.event_type == AcousticEventType.LONG_PAUSE:
                            rel_s = max(0, am.start_ms - ln.start_ms)
                            rel_e = min(int((audio.shape[0] / float(self.sr)) * 1000.0), am.end_ms - ln.start_ms)
                            if (rel_e - rel_s) > max_pause_ms:
                                pause_markers.append(am.model_copy(update={"start_ms": rel_s, "end_ms": rel_e}))

                # Processa do final para o início para não invalidar offsets anteriores
                pause_markers.sort(key=lambda m: m.start_ms, reverse=True)

                total_cut_ms = 0
                for pm in pause_markers:
                    dur_ms = pm.end_ms - pm.start_ms
                    excess_ms = dur_ms - int(max_pause_ms)
                    if excess_ms <= 40:
                        continue

                    cut_s_ms = pm.start_ms + int(max_pause_ms / 2)
                    cut_e_ms = cut_s_ms + excess_ms

                    s_samp = max(0, int(self.sr * (cut_s_ms / 1000.0)))
                    e_samp = min(audio.shape[0], int(self.sr * (cut_e_ms / 1000.0)))

                    s_zc = self.dsp.find_nearest_zero_crossing(audio, s_samp, search_window_ms=10)
                    e_zc = self.dsp.find_nearest_zero_crossing(audio, e_samp, search_window_ms=10)

                    if e_zc > s_zc and e_zc < audio.shape[0]:
                        pre = audio[:s_zc]
                        post = audio[e_zc:]
                        m_len = min(int(self.sr * 0.010), min(pre.shape[0], post.shape[0]))
                        if m_len > 0:
                            xfade_out = np.linspace(1.0, 0.0, m_len, dtype=np.float32)[:, None]
                            xfade_in = np.linspace(0.0, 1.0, m_len, dtype=np.float32)[:, None]
                            spliced = np.vstack([pre[:-m_len], pre[-m_len:] * xfade_out + post[:m_len] * xfade_in, post[m_len:]])
                        else:
                            spliced = np.vstack([pre, post])

                        actual_cut_ms = int(((audio.shape[0] - spliced.shape[0]) / float(self.sr)) * 1000.0)
                        if actual_cut_ms > 0:
                            audio = spliced
                            total_cut_ms += actual_cut_ms
                            line_modified = True

                            # Ripple intra-fala: desloca palavras e marcadores localizados após o corte
                            cut_timeline_ms = ln.start_ms + cut_s_ms
                            for w in ln.words:
                                if w.start_ms >= cut_timeline_ms:
                                    w.start_ms = max(ln.start_ms, w.start_ms - actual_cut_ms)
                                    w.end_ms = max(w.start_ms + 40, w.end_ms - actual_cut_ms)
                            for m in ln.acoustic_markers:
                                if m.start_ms >= cut_timeline_ms:
                                    m.start_ms = max(ln.start_ms, m.start_ms - actual_cut_ms)
                                    m.end_ms = max(m.start_ms + 20, m.end_ms - actual_cut_ms)

                            ln.end_ms = max(ln.start_ms + 100, ln.end_ms - actual_cut_ms)

                            # Ripple nas falas e palavras subsequentes na história
                            for a in project.acts:
                                for s in a.scenes:
                                    for l in s.lines:
                                        if l.id != ln.id and l.start_ms > ln.start_ms:
                                            l.start_ms = max(0, l.start_ms - actual_cut_ms)
                                            l.end_ms = max(l.start_ms + 50, l.end_ms - actual_cut_ms)
                                            seen_tokens: set[int] = set()
                                            for w in l.words:
                                                if id(w) not in seen_tokens:
                                                    w.start_ms = max(0, w.start_ms - actual_cut_ms)
                                                    w.end_ms = max(w.start_ms + 40, w.end_ms - actual_cut_ms)
                                                    seen_tokens.add(id(w))
                                            for trk in getattr(l, "voice_tracks", []) or []:
                                                for tw in getattr(trk, "words", []) or []:
                                                    if id(tw) not in seen_tokens:
                                                        tw.start_ms = max(0, tw.start_ms - actual_cut_ms)
                                                        tw.end_ms = max(tw.start_ms + 40, tw.end_ms - actual_cut_ms)
                                                        seen_tokens.add(id(tw))
                                            for m in l.acoustic_markers:
                                                m.start_ms = max(0, m.start_ms - actual_cut_ms)
                                                m.end_ms = max(m.start_ms + 20, m.end_ms - actual_cut_ms)

            if line_modified:
                # Salva áudio em assets/audio/take_<id>_<timestamp>.wav com line.cache_hash = None
                dest_file = audio_dir / f"take_{ln.id}_{timestamp_base}_{modified_count}.wav"
                sf.write(str(dest_file), audio, self.sr)
                self._wav_ram_cache[str(dest_file)] = audio
                ln.audio_path = str(dest_file)
                ln.cache_hash = None
                modified_count += 1

        self.invalidate_mix_cache()

        if is_breath_act:
            spoken = f"Limpeza em lote: Respirações atenuadas em {attenuation_db} dB com micro-crossfade em {modified_count} falas."
        elif is_pause_act:
            spoken = f"Limpeza em lote: Pausas longas encurtadas para {max_pause_ms / 1000.0:.1f}s com Ripple em {modified_count} falas."
        else:
            spoken = f"Ação de limpeza em lote '{action}' executada ({modified_count} falas processadas)."

        return {
            "status": "ok",
            "ok": True,
            "action": action,
            "modified_count": modified_count,
            "spoken": spoken,
            "project": project.model_dump(),
        }

    def precompose_line_monitoring_buffer(
        self,
        project: ProjectModel,
        line: DialogueLine,
    ) -> np.ndarray:
        """
        Pré-compõe as faixas de voz ativas da fala em um buffer estéreo float32
        para monitoração simultânea (full-duplex) durante o overdub.
        """
        tracks_to_render = (
            [t for t in line.voice_tracks if t.enabled]
            if getattr(line, "voice_tracks", None)
            else []
        )
        if not tracks_to_render and line.audio_path:
            raw_v = self._load_wav_cached(line.audio_path)
            if raw_v is not None and raw_v.shape[0] > 0:
                raw_v = np.nan_to_num(raw_v, copy=False, nan=0.0, posinf=0.98, neginf=-0.98).astype(np.float32)
                return self.painter.apply_spatial_preset(raw_v, line.spatial_preset, line.pan, line.gain_db)
            return np.zeros((0, 2), dtype=np.float32)

        max_track_samples = 0
        track_buffers: List[Tuple[np.ndarray, int]] = []
        for track in tracks_to_render:
            track_audio = track.audio_file_path or getattr(track, "audio_path", None) or ""
            raw_t = self._load_wav_cached(track_audio)
            if raw_t is not None and raw_t.shape[0] > 0:
                raw_t = np.nan_to_num(raw_t, copy=False, nan=0.0, posinf=0.98, neginf=-0.98).astype(np.float32)
                preset = track.spatial_preset or line.spatial_preset
                t_sig = self.painter.apply_spatial_preset(raw_t, preset, track.pan, getattr(track, "gain_db", 0.0))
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

        composite = np.clip(
            np.nan_to_num(composite, copy=False, nan=0.0, posinf=0.98, neginf=-0.98),
            -0.98,
            0.98,
        )

        if StemLayer.VOICES in project.stems and project.stems[StemLayer.VOICES].fx_chain:
            composite, _ = self.vst_host.process_chain_with_auto_gain(
                composite, project.stems[StemLayer.VOICES].fx_chain
            )

        composite = np.clip(
            np.nan_to_num(composite, copy=False, nan=0.0, posinf=0.98, neginf=-0.98),
            -0.98,
            0.98,
        )

        return composite

    def start_recording(
        self,
        project: ProjectModel,
        line_id: Optional[str] = None,
        scene_id: Optional[str] = None,
        is_overdub: bool = False,
        monitor_existing: bool = True,
        as_layer: bool = False,
        label: Optional[str] = None,
        speaker: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Inicia a gravação de áudio pelo microfone via sd.InputStream.
        Se is_overdub=True e monitor_existing=True, inicia simultaneamente a reprodução
        das faixas de voz ativas da fala no stream persistente de saída (sd.OutputStream).
        """
        target_line_id = line_id or project.selected_line_id
        scene, line = self.find_line_by_id(project, target_line_id)
        if line is None and project.acts and project.acts[0].scenes and project.acts[0].scenes[0].lines:
            line = project.acts[0].scenes[0].lines[0]
            scene = project.acts[0].scenes[0]

        if line is None:
            return {"ok": False, "spoken": "Nenhuma fala encontrada para gravação."}

        monitor_buf = np.zeros((0, 2), dtype=np.float32)
        if is_overdub and monitor_existing:
            monitor_buf = self.precompose_line_monitoring_buffer(project, line)
            self._last_overdub_monitor_buffer = monitor_buf

        with self._recording_lock:
            if self.is_recording:
                return {"ok": False, "is_recording": True, "spoken": "Uma gravação já está em andamento."}

            self._recording_frames = []
            self.is_recording = True
            self.is_overdub = is_overdub
            self.monitor_existing = monitor_existing
            self.recording_as_layer = as_layer
            self.recording_label = label
            self.recording_speaker = speaker or line.speaker
            self.recording_line_id = line.id
            self.recording_scene_id = scene.id if scene else "scene-1"
            self._recording_start_time = time.time()

            if HAS_SOUNDDEVICE:
                try:
                    def _rec_callback(indata: np.ndarray, frames: int, _time: Any, _status: Any) -> None:
                        with self._recording_lock:
                            if self.is_recording:
                                self._recording_frames.append(indata.copy())

                    dev_info = self.query_audio_devices()
                    in_dev = dev_info.get("default_input", 0)
                    self._recording_stream = sd.InputStream(
                        samplerate=self.sr,
                        channels=1,
                        dtype="float32",
                        device=in_dev,
                        callback=_rec_callback,
                    )
                    self._recording_stream.start()
                except Exception:
                    self._recording_stream = None

        project.is_recording = True
        project.recording_line_id = line.id

        if is_overdub and monitor_existing and monitor_buf.shape[0] > 0:
            self._play_buffer_nonblocking(monitor_buf)

        action_label = "Gravando overdub" if is_overdub else "Gravando"
        return {
            "ok": True,
            "is_recording": True,
            "is_overdub": is_overdub,
            "monitor_existing": monitor_existing,
            "as_layer": as_layer,
            "line_id": line.id,
            "spoken": f"{action_label} na fala de {line.speaker}..." if is_overdub else f"Gravando linha de {line.speaker}...",
        }

    def generate_recording_fallback(
        self,
        dur_sec: float,
        is_overdub: bool = False,
    ) -> Tuple[np.ndarray, np.ndarray]:
        """
        Gera tom sintético com envelope suave para fallback de gravação em ambientes headless (sem microfone físico),
        garantindo zero NaN/Inf sob aritmética float32 (np.clip contra underflow de sin(pi)).
        Retorna (env, audio_stereo).
        """
        safe_dur = max(0.2, float(dur_sec))
        n_samp = max(int(self.sr * 0.2), int(self.sr * safe_dur))
        t = np.linspace(0, safe_dur, n_samp, endpoint=False, dtype=np.float32)
        env = (np.clip(np.sin(np.pi * np.linspace(0, 1, n_samp, dtype=np.float32)), 0.0, 1.0)) ** 0.5

        # Frequência harmônica diferenciada para overdub (240 Hz / 480 Hz) vs gravação primária (180 Hz / 360 Hz)
        f_fund = 240.0 if is_overdub else 180.0
        sig = (0.35 * np.sin(2 * np.pi * f_fund * t) + 0.15 * np.sin(2 * np.pi * (f_fund * 2) * t)) * env
        sig = np.nan_to_num(sig, copy=False, nan=0.0, posinf=0.98, neginf=-0.98)
        audio_stereo = np.clip(np.column_stack([sig, sig]), -0.98, 0.98).astype(np.float32)
        return env, audio_stereo

    def stop_recording(
        self,
        project: ProjectModel,
        whisper_service: Any,
        as_layer: Optional[bool] = None,
        label: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Finaliza a gravação/overdub de microfone, salva o arquivo WAV em assets/audio/take_{line.id}_{track.id}_{ts}.wav,
        executa alinhamento de palavras com Whisper e anexa como VoiceTrack na fala via add_voice_track.
        """
        with self._recording_lock:
            if not self.is_recording:
                return {"ok": False, "is_recording": False, "spoken": "Nenhuma gravação em andamento."}

            if self._recording_stream is not None:
                try:
                    self._recording_stream.stop()
                    self._recording_stream.close()
                except Exception:
                    pass
                self._recording_stream = None

            frames = list(self._recording_frames)
            self._recording_frames.clear()
            self.is_recording = False
            target_line_id = self.recording_line_id or project.selected_line_id
            is_overdub = getattr(self, "is_overdub", False)
            effective_as_layer = as_layer if as_layer is not None else getattr(self, "recording_as_layer", False)
            effective_label = label or getattr(self, "recording_label", None)
            speaker = getattr(self, "recording_speaker", None)
            start_time = self._recording_start_time
            self.recording_line_id = None
            self.recording_scene_id = None
            self.is_overdub = False
            self.recording_as_layer = False
            self.recording_label = None
            self.recording_speaker = None

        with self._pb_lock:
            if is_overdub:
                self._pb_buffer = None
                self._pb_pos = 0
                self._pb_abs_start_ms = None
                self._pb_loop = False

        project.is_recording = False
        project.recording_line_id = None

        _, line = self.find_line_by_id(project, target_line_id)

        if frames:
            audio_cat = np.concatenate(frames, axis=0)
            if audio_cat.ndim == 1:
                audio_stereo = np.column_stack([audio_cat, audio_cat]).astype(np.float32)
            elif audio_cat.shape[1] == 1:
                audio_stereo = np.column_stack([audio_cat[:, 0], audio_cat[:, 0]]).astype(np.float32)
            else:
                audio_stereo = audio_cat[:, :2].astype(np.float32)
        else:
            line_dur = float(line.end_ms - line.start_ms) / 1000.0 if line else 1.5
            dur_sec = max(1.2, line_dur if is_overdub else (time.time() - start_time))
            _, audio_stereo = self.generate_recording_fallback(dur_sec, is_overdub=is_overdub)

        audio_dir = self.base_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        timestamp_ms = int(time.time() * 1000)
        track_id = f"track-mic-{uuid.uuid4().hex[:6]}"
        wav_path = audio_dir / f"take_{target_line_id}_{track_id}_{timestamp_ms}.wav"
        sf.write(str(wav_path), audio_stereo, self.sr, subtype="PCM_16")
        self._wav_ram_cache[str(wav_path)] = audio_stereo

        rec_dur_ms = max(200, int((audio_stereo.shape[0] / float(self.sr)) * 1000.0))

        if line is not None:
            aligned = whisper_service.transcribe_or_align_audio(
                audio_path=str(wav_path),
                fallback_text=line.text,
                speaker=speaker or line.speaker,
                start_ms=line.start_ms,
                line_id=line.id,
            )
            track_words = self._build_words_preserving_anchors(
                project=project,
                line=line,
                aligned_words=aligned.words,
                line_start_ms=line.start_ms,
            )

            track_speaker = speaker or line.speaker
            if effective_label:
                track_label = effective_label
            elif is_overdub or effective_as_layer:
                track_label = f"Overdub {len(line.voice_tracks) + 1} ({track_speaker})"
            else:
                track_label = f"Take Mic {len(line.voice_tracks) + 1} ({track_speaker})"

            preset_val = (
                line.spatial_preset.value
                if hasattr(line.spatial_preset, "value")
                else str(line.spatial_preset)
            )

            new_track = VoiceTrack(
                id=track_id,
                voice_id=None,
                voice_name=None,
                speaker=track_speaker,
                audio_file_path=str(wav_path),
                cache_hash=None,
                source_type="mic",
                label=track_label,
                enabled=True,
                volume=1.0,
                pan=0.0,
                spatial_preset=preset_val,
                time_offset_ms=0,
                duration_ms=rec_dur_ms,
                words=track_words,
            )

            # line.add_voice_track: as_active=(not as_layer), as_layer=as_layer
            line.add_voice_track(new_track, as_active=(not effective_as_layer), as_layer=effective_as_layer)
            line.generation_source = "MIC_RECORDING"
            line.is_recorded = True
            line.take_id = track_id

            current_dur_ms = line.end_ms - line.start_ms
            if effective_as_layer:
                max_active_dur = max((t.duration_ms for t in line.get_enabled_tracks()), default=rec_dur_ms)
                if max_active_dur > current_dur_ms:
                    delta_ms = max_active_dur - current_dur_ms
                    line.end_ms = line.start_ms + max_active_dur
                    self._ripple_subsequent_lines(project, line.id, delta_ms)
            else:
                line.end_ms = line.start_ms + rec_dur_ms
                if rec_dur_ms > current_dur_ms:
                    delta_ms = rec_dur_ms - current_dur_ms
                    self._ripple_subsequent_lines(project, line.id, delta_ms)

            line.acoustic_markers = []

        self.invalidate_mix_cache()

        spoken_label = "Gravação finalizada (Overdub)" if is_overdub else "Gravação finalizada"
        return {
            "ok": True,
            "is_recording": False,
            "is_overdub": is_overdub,
            "line_id": target_line_id,
            "track_id": track_id,
            "audio_path": str(wav_path),
            "duration_ms": rec_dur_ms,
            "words": [w.model_dump() for w in line.words] if line else [],
            "is_multi_track": line.is_multi_track if line else False,
            "as_layer": effective_as_layer,
            "spoken": f"{spoken_label}. Áudio alinhado à timeline.",
        }

    def import_audio_file(
        self,
        project: ProjectModel,
        whisper_service: Any,
        source_path: str,
        line_id: Optional[str] = None,
        scene_id: Optional[str] = None,
        speaker: Optional[str] = None,
        as_layer: bool = False,
        label: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Importa um arquivo de áudio WAV/MP3 externo, converte para 44.1kHz float32 stereo,
        escreve em assets/audio/import_{line.id}_{track.id}_{ts}.wav, alinha palavras via WhisperService,
        cria VoiceTrack(id=f"track-file-{uuid.uuid4().hex[:6]}", source_type="file", label=label, enabled=True),
        adiciona via line.add_voice_track, atualiza a duração da linha e aplica ripple.
        """
        src = Path(source_path)
        if not src.exists():
            return {"ok": False, "spoken": f"Arquivo de áudio não encontrado: {source_path}"}

        target_line_id = line_id or project.selected_line_id
        scene, line = self.find_line_by_id(project, target_line_id)

        if line is None:
            target_scene = None
            if scene_id:
                for act in project.acts:
                    for sc in act.scenes:
                        if sc.id == scene_id:
                            target_scene = sc
                            break
            if not target_scene and project.acts and project.acts[0].scenes:
                target_scene = project.acts[0].scenes[0]

            if not target_scene:
                return {"ok": False, "spoken": "Nenhuma cena disponível para importar áudio."}

            last_end = max((l.end_ms for l in target_scene.lines), default=0)
            start_ms = last_end + 300 if last_end > 0 else 0
            new_id = f"line-{uuid.uuid4().hex[:6]}"
            line = DialogueLine(
                id=new_id,
                speaker=speaker or "LOCUTOR",
                text="",
                start_ms=start_ms,
                end_ms=start_ms + 3000,
            )
            target_scene.lines.append(line)
            scene = target_scene

        try:
            sig, in_sr = sf.read(str(src), dtype="float32", always_2d=True)
            if sig.ndim == 1:
                stereo = np.column_stack([sig, sig]).astype(np.float32)
            elif sig.shape[1] == 1:
                stereo = np.column_stack([sig[:, 0], sig[:, 0]]).astype(np.float32)
            else:
                stereo = sig[:, :2].astype(np.float32)

            if in_sr != self.sr and in_sr > 0 and stereo.shape[0] > 0:
                target_samples = max(1, int(round(stereo.shape[0] * (float(self.sr) / float(in_sr)))))
                stereo = signal.resample(stereo, target_samples, axis=0).astype(np.float32)

            stereo = np.nan_to_num(stereo, copy=False, nan=0.0, posinf=0.98, neginf=-0.98)
            stereo = np.clip(stereo, -0.98, 0.98).astype(np.float32)
        except Exception as exc:
            return {"ok": False, "spoken": f"Erro ao decodificar áudio {src.name}: {exc}"}

        audio_dir = self.base_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        timestamp_ms = int(time.time() * 1000)
        track_id = f"track-file-{uuid.uuid4().hex[:6]}"
        dest_filename = f"import_{line.id}_{track_id}_{timestamp_ms}.wav"
        dest_path = audio_dir / dest_filename
        sf.write(str(dest_path), stereo, self.sr, subtype="PCM_16")
        self._wav_ram_cache[str(dest_path)] = stereo

        dur_ms = max(200, int((stereo.shape[0] / float(self.sr)) * 1000.0))

        prefer_transcription = not bool(line.text.strip())
        aligned = whisper_service.transcribe_or_align_audio(
            audio_path=str(dest_path),
            fallback_text=line.text,
            speaker=speaker or line.speaker,
            start_ms=line.start_ms,
            line_id=line.id,
            prefer_transcription=prefer_transcription,
        )

        if aligned.text and (not line.text or line.text == "Áudio importado"):
            line.text = aligned.text

        track_words = self._build_words_preserving_anchors(
            project=project,
            line=line,
            aligned_words=aligned.words,
            line_start_ms=line.start_ms,
        )

        track_speaker = speaker or line.speaker
        if label:
            track_label = label
        elif as_layer:
            track_label = f"Camada Importada ({src.name})"
        else:
            track_label = f"Import: {src.name}"

        preset_val = (
            line.spatial_preset.value
            if hasattr(line.spatial_preset, "value")
            else str(line.spatial_preset)
        )

        new_track = VoiceTrack(
            id=track_id,
            voice_id=None,
            voice_name=src.stem,
            speaker=track_speaker,
            audio_file_path=str(dest_path),
            cache_hash=None,
            source_type="file",
            label=track_label,
            enabled=True,
            volume=1.0,
            pan=0.0,
            spatial_preset=preset_val,
            time_offset_ms=0,
            duration_ms=dur_ms,
            words=track_words,
        )

        line.add_voice_track(new_track, as_active=(not as_layer), as_layer=as_layer)
        line.generation_source = "AUDIO_IMPORT"
        if speaker:
            line.speaker = speaker

        current_dur_ms = line.end_ms - line.start_ms
        if as_layer:
            max_active_dur = max((t.duration_ms for t in line.get_enabled_tracks()), default=dur_ms)
            if max_active_dur > current_dur_ms:
                delta_ms = max_active_dur - current_dur_ms
                line.end_ms = line.start_ms + max_active_dur
                self._ripple_subsequent_lines(project, line.id, delta_ms)
        else:
            line.end_ms = line.start_ms + dur_ms
            if dur_ms > current_dur_ms:
                delta_ms = dur_ms - current_dur_ms
                self._ripple_subsequent_lines(project, line.id, delta_ms)

        line.acoustic_markers = []
        self.invalidate_mix_cache()

        spoken = (
            f"Camada de áudio importada com sucesso para a fala de {line.speaker}."
            if as_layer
            else f"Áudio importado com sucesso para a fala de {line.speaker}. Palavras alinhadas."
        )

        return {
            "ok": True,
            "spoken": spoken,
            "line_id": line.id,
            "track_id": track_id,
            "audio_path": str(dest_path),
            "duration_ms": dur_ms,
            "words": [w.model_dump() for w in line.words],
            "is_multi_track": line.is_multi_track,
            "as_layer": as_layer,
            "line": line.model_dump(),
        }

    def _build_words_preserving_anchors(
        self,
        project: ProjectModel,
        line: DialogueLine,
        aligned_words: List[WordToken],
        line_start_ms: int,
    ) -> List[WordToken]:
        """
        Preserva os IDs de palavras que possuem efeitos sonoros (SFX) ancorados (anchor_word_id).
        Se a nova lista de palavras alinhadas casar por índice com uma palavra que
        tem âncora, mantém o ID original para que o SFX continue perfeitamente ancorado.
        """
        anchored_ids = set()
        for act in project.acts:
            for sc in act.scenes:
                for ev in getattr(sc, "scene_events", []):
                    if getattr(ev, "anchor_word_id", None):
                        anchored_ids.add(ev.anchor_word_id)

        old_words = list(line.words or [])
        res_words: List[WordToken] = []

        for idx, new_w in enumerate(aligned_words):
            matched_id = new_w.id
            if idx < len(old_words):
                old_w = old_words[idx]
                if old_w.id in anchored_ids:
                    matched_id = old_w.id
            res_words.append(
                WordToken(
                    id=matched_id,
                    text=new_w.text,
                    start_ms=new_w.start_ms,
                    end_ms=new_w.end_ms,
                )
            )
        return res_words

    def _ripple_subsequent_lines(
        self,
        project: ProjectModel,
        changed_line_id: str,
        delta_ms: int,
    ) -> None:
        """
        Desloca temporalmente todas as falas posteriores a changed_line_id,
        incluindo start_ms/end_ms das falas, palavras de line.words,
        palavras de cada VoiceTrack e marcadores acústicos.
        """
        if delta_ms == 0:
            return
        seen_target = False
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id == changed_line_id:
                        seen_target = True
                        continue
                    if seen_target:
                        ln.start_ms = max(0, ln.start_ms + delta_ms)
                        ln.end_ms = max(ln.start_ms + 200, ln.end_ms + delta_ms)
                        seen_tokens: set[int] = set()
                        for w in getattr(ln, "words", []):
                            if id(w) not in seen_tokens:
                                w.start_ms = max(0, w.start_ms + delta_ms)
                                w.end_ms = max(w.start_ms + 80, w.end_ms + delta_ms)
                                seen_tokens.add(id(w))
                        for trk in getattr(ln, "voice_tracks", []):
                            for tw in getattr(trk, "words", []):
                                if id(tw) not in seen_tokens:
                                    tw.start_ms = max(0, tw.start_ms + delta_ms)
                                    tw.end_ms = max(tw.start_ms + 80, tw.end_ms + delta_ms)
                                    seen_tokens.add(id(tw))
                            for uw in getattr(trk, "unaligned_words", []) or []:
                                if id(uw) not in seen_tokens:
                                    uw.start_ms = max(0, uw.start_ms + delta_ms)
                                    uw.end_ms = max(uw.start_ms + 80, uw.end_ms + delta_ms)
                                    seen_tokens.add(id(uw))
                        for mk in getattr(ln, "acoustic_markers", []):
                            mk.start_ms = max(0, mk.start_ms + delta_ms)
                            mk.end_ms = max(mk.start_ms + 40, mk.end_ms + delta_ms)

    def anchor_sfx_to_word(
        self,
        project: ProjectModel,
        sfx_item: Dict[str, Any],
        word_id: Optional[str] = None,
        layer: StemLayer = StemLayer.SFX,
        spatial_preset: SpatialPreset = SpatialPreset.CENTER_CLOSE,
        gain_db: float = -2.0,
        offset_ms: int = 0,
        entry_mode: str = "RIPPLE",
        loop_scene: Optional[bool] = None,
    ) -> AnchoredEvent:
        target_word_id = word_id or project.selected_word_id
        scene, line, word = self.find_word_by_id(project, target_word_id)
        if line is None and project.selected_line_id:
            scene_ln, line_ln = self.find_line_by_id(project, project.selected_line_id)
            if line_ln is not None:
                scene = scene_ln
                line = line_ln
                if word is None and line.words:
                    word = line.words[0]
        target_scene = scene or (project.acts[0].scenes[0] if project.acts and project.acts[0].scenes else None)
        if line is None and target_scene and target_scene.lines:
            line = target_scene.lines[0]
            if word is None and line.words:
                word = line.words[0]

        norm_mode = "OVERLAP" if str(entry_mode or "RIPPLE").strip().upper() in ("OVERLAP", "SOBREPOR") else "RIPPLE"
        eff_offset_ms = int(offset_ms or 0)
        eff_loop_scene = (
            bool(loop_scene)
            if loop_scene is not None
            else (layer in (StemLayer.AMBIENCE, StemLayer.MUSIC))
        )

        # Se houver antecedência (offset_ms < 0), abre espaço na timeline (modo RIPPLE)
        # ou empurra apenas se ultrapassar 0ms no início da história (modo OVERLAP)
        push_ms = 0
        if eff_offset_ms < 0 and line is not None:
            ref_ms = word.start_ms if word is not None else line.start_ms
            if norm_mode == "RIPPLE":
                push_ms = abs(eff_offset_ms)
            else:
                if ref_ms + eff_offset_ms < 0:
                    push_ms = -(ref_ms + eff_offset_ms)
            if push_ms > 0:
                self._shift_line_and_following_by_ms(project, line.id, push_ms)
                if project.selected_line_id == line.id:
                    project.cursor_ms = word.start_ms if word is not None else line.start_ms

        raw_name = str(sfx_item.get("name", "Efeito Sonoro"))
        if layer == StemLayer.AMBIENCE and not raw_name.lower().startswith(("ambiência:", "ambiencia:", "sfx:")):
            evt_name = f"Ambiência: {raw_name}"
        elif layer == StemLayer.MUSIC and not raw_name.lower().startswith(("música:", "musica:", "trilha:", "sfx:")):
            evt_name = f"Música: {raw_name}"
        elif layer == StemLayer.SFX and not raw_name.lower().startswith("sfx:"):
            evt_name = f"SFX: {raw_name}"
        else:
            evt_name = raw_name

        is_bg_layer = layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)
        new_evt = AnchoredEvent(
            id=f"evt-{uuid.uuid4().hex[:6]}",
            name=evt_name,
            layer=layer,
            asset_path=sfx_item.get("file_path", ""),
            anchor_word_id=word.id if word else None,
            scene_id=target_scene.id if target_scene else "scene-1",
            offset_ms=eff_offset_ms,
            sync_point_ms=0 if (is_bg_layer or eff_offset_ms != 0) else int(sfx_item.get("sync_point_ms", 0)),
            duration_ms=int(sfx_item.get("duration_ms", 1500)),
            gain_db=gain_db,
            spatial_preset=spatial_preset,
            loop_scene=eff_loop_scene,
            fade_in_ms=400 if is_bg_layer else 20,
            fade_out_ms=800 if is_bg_layer else 80,
            entry_mode=norm_mode,
            pushed_ripple_ms=push_ms,
        )
        if target_scene is not None:
            target_scene.scene_events.append(new_evt)
        if layer == StemLayer.MUSIC and StemLayer.MUSIC in project.stems:
            project.stems[StemLayer.MUSIC].ducking.enabled = True
        elif layer == StemLayer.AMBIENCE and StemLayer.AMBIENCE in project.stems:
            project.stems[StemLayer.AMBIENCE].ducking.enabled = True
        self.invalidate_mix_cache()
        return new_evt

    def update_anchored_event(
        self,
        project: ProjectModel,
        event_id: str,
        gain_db: Optional[float] = None,
        delta_gain_db: Optional[float] = None,
        pan: Optional[float] = None,
        delta_pan: Optional[float] = None,
        offset_ms: Optional[int] = None,
        delta_offset_ms: Optional[int] = None,
        entry_mode: Optional[str] = None,
        layer: Optional[StemLayer] = None,
        spatial_preset: Optional[SpatialPreset] = None,
        loop_scene: Optional[bool] = None,
        fade_in_ms: Optional[int] = None,
        fade_out_ms: Optional[int] = None,
        muted: Optional[bool] = None,
        auto_preview: bool = False,
    ) -> Dict[str, Any]:
        """
        Atualiza in-place um AnchoredEvent já ancorado na cena:
        - Suporta ajuste de ganho (dB), pan, antecedência (offset_ms), modo de entrada (RIPPLE/OVERLAP),
          camada (SFX/AMBIENCE/MUSIC), loop, fades e mute.
        - Recalcula e aplica automaticamente o delta de Ripple (`pushed_ripple_ms`) quando `offset_ms`
          ou `entry_mode` mudam!
        - Se `auto_preview=True`, dispara pré-escuta curta no contexto da fala sem bloquear.
        """
        target_scene: Optional[Scene] = None
        target_evt: Optional[AnchoredEvent] = None
        for act in project.acts:
            for sc in act.scenes:
                for ev in getattr(sc, "scene_events", []) or []:
                    if ev.id == event_id:
                        target_scene = sc
                        target_evt = ev
                        break
                if target_evt:
                    break
            if target_evt:
                break

        if not target_evt or not target_scene:
            return {"ok": False, "spoken": "Efeito sonoro ancorado não encontrado."}

        anchor_line: Optional[DialogueLine] = None
        anchor_word: Optional[WordToken] = None
        if target_evt.anchor_word_id:
            _, anchor_line, anchor_word = self.find_word_by_id(project, target_evt.anchor_word_id)
        if anchor_line is None and target_scene.lines:
            anchor_line = target_scene.lines[0]
            anchor_word = anchor_line.words[0] if anchor_line.words else None

        hit_limit: Optional[str] = None
        limit_spoken = ""
        is_volume_change = (gain_db is not None) or (delta_gain_db is not None)

        if gain_db is not None or delta_gain_db is not None:
            raw_g = (
                float(gain_db)
                if gain_db is not None
                else float(getattr(target_evt, "gain_db", 0.0) or 0.0) + float(delta_gain_db or 0.0)
            )
            if raw_g >= self.MAX_GAIN_DB:
                raw_g = self.MAX_GAIN_DB
                hit_limit = "MAX"
                limit_spoken = f"Volume máximo atingido (+{self.MAX_GAIN_DB:.1f} dB)."
            elif raw_g <= self.MIN_GAIN_DB:
                raw_g = self.MIN_GAIN_DB
                hit_limit = "MIN"
                limit_spoken = f"Volume mínimo atingido ({self.MIN_GAIN_DB:.1f} dB)."
            target_evt.gain_db = round(raw_g, 1)

        if pan is not None or delta_pan is not None:
            raw_p = (
                float(pan)
                if pan is not None
                else float(getattr(target_evt, "pan", 0.0) or 0.0) + float(delta_pan or 0.0)
            )
            target_evt.pan = round(max(-1.0, min(1.0, raw_p)), 2)

        if spatial_preset is not None:
            target_evt.spatial_preset = spatial_preset

        if layer is not None:
            target_evt.layer = layer
            if loop_scene is None:
                target_evt.loop_scene = layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)
            raw_clean = target_evt.name
            for pfx in ("SFX: ", "Ambiência: ", "Ambiencia: ", "Música: ", "Musica: ", "Trilha: "):
                if raw_clean.lower().startswith(pfx.lower()):
                    raw_clean = raw_clean[len(pfx):].strip()
                    break
            if layer == StemLayer.AMBIENCE:
                target_evt.name = f"Ambiência: {raw_clean}"
                if StemLayer.AMBIENCE in project.stems:
                    project.stems[StemLayer.AMBIENCE].ducking.enabled = True
            elif layer == StemLayer.MUSIC:
                target_evt.name = f"Música: {raw_clean}"
                if StemLayer.MUSIC in project.stems:
                    project.stems[StemLayer.MUSIC].ducking.enabled = True
            else:
                target_evt.name = f"SFX: {raw_clean}"

        if loop_scene is not None:
            target_evt.loop_scene = bool(loop_scene)
        if fade_in_ms is not None:
            target_evt.fade_in_ms = max(0, int(fade_in_ms))
        if fade_out_ms is not None:
            target_evt.fade_out_ms = max(0, int(fade_out_ms))
        if muted is not None:
            target_evt.muted = bool(muted)

        # Atualização dinâmica de offset_ms / entry_mode com compensação de Ripple (pushed_ripple_ms)
        old_pushed = int(getattr(target_evt, "pushed_ripple_ms", 0) or 0)
        new_offset_ms = int(getattr(target_evt, "offset_ms", 0) or 0)
        if offset_ms is not None:
            new_offset_ms = int(offset_ms)
        elif delta_offset_ms is not None:
            new_offset_ms = new_offset_ms + int(delta_offset_ms)

        new_mode = str(getattr(target_evt, "entry_mode", "RIPPLE") or "RIPPLE").strip().upper()
        if entry_mode is not None:
            new_mode = "OVERLAP" if str(entry_mode).strip().upper() in ("OVERLAP", "SOBREPOR") else "RIPPLE"

        if (offset_ms is not None or delta_offset_ms is not None or entry_mode is not None) and anchor_line is not None:
            # 1. Reverte o ripple antigo primeiro para medir ref_ms limpo
            if old_pushed > 0:
                self._shift_line_and_following_by_ms(project, anchor_line.id, -old_pushed)
            ref_ms = anchor_word.start_ms if anchor_word is not None else anchor_line.start_ms
            new_push = 0
            if new_offset_ms < 0:
                if new_mode == "RIPPLE":
                    new_push = abs(new_offset_ms)
                else:
                    if ref_ms + new_offset_ms < 0:
                        new_push = -(ref_ms + new_offset_ms)
            if new_push > 0:
                self._shift_line_and_following_by_ms(project, anchor_line.id, new_push)
            if project.selected_line_id == anchor_line.id:
                project.cursor_ms = anchor_word.start_ms if anchor_word is not None else anchor_line.start_ms
            target_evt.pushed_ripple_ms = new_push

        target_evt.offset_ms = new_offset_ms
        target_evt.entry_mode = new_mode
        if new_offset_ms != 0 or target_evt.layer in (StemLayer.AMBIENCE, StemLayer.MUSIC):
            target_evt.sync_point_ms = 0

        self.invalidate_mix_cache()

        if auto_preview and not target_evt.muted and target_evt.asset_path:
            cand = {
                "name": target_evt.name,
                "file_path": target_evt.asset_path,
                "sync_point_ms": target_evt.sync_point_ms,
                "duration_ms": target_evt.duration_ms,
            }
            self.render_audition_in_place(
                project=project,
                candidate_sfx=cand,
                word_id=target_evt.anchor_word_id or (anchor_word.id if anchor_word else None),
                offset_ms=target_evt.offset_ms,
                layer=target_evt.layer,
                spatial_preset=target_evt.spatial_preset,
                gain_db=target_evt.gain_db,
            )

        pan_pct = int(round(target_evt.pan * 100))
        pan_str = "Centro" if pan_pct == 0 else (f"{abs(pan_pct)}% Esq" if pan_pct < 0 else f"{pan_pct}% Dir")
        off_sec = target_evt.offset_ms / 1000.0
        off_str = "0.0s (no ponto)" if target_evt.offset_ms == 0 else f"{off_sec:+.1f}s"
        mode_str = "Abrir Espaço (Ripple)" if target_evt.entry_mode == "RIPPLE" else "Sobrepor na fala anterior"
        state_str = "Mudo" if target_evt.muted else "Ativo"
        summary_spoken = (
            limit_spoken
            if (is_volume_change and limit_spoken)
            else (
                f"{target_evt.name} ({target_evt.layer.value}, {state_str}): "
                f"Volume {target_evt.gain_db:+.1f} dB, Pan {pan_str}, Offset {off_str}, Modo {mode_str}."
            )
        )

        return {
            "ok": True,
            "event": target_evt.model_dump(),
            "scene_id": target_scene.id,
            "line_id": anchor_line.id if anchor_line else None,
            "word_id": anchor_word.id if anchor_word else None,
            "hit_limit": hit_limit,
            "limit_spoken": limit_spoken,
            "spoken": summary_spoken,
        }

    def adjust_line_dramatic_pause(
        self,
        project: ProjectModel,
        line_id: Optional[str] = None,
        delta_ms: Optional[int] = None,
        abs_gap_ms: Optional[int] = None,
        line_ids: Optional[List[str]] = None,
        auto_preview: bool = True,
    ) -> Dict[str, Any]:
        """
        Ajusta a pausa dramática (ou sobreposição/interrupção negativa) antes da fala atual (ou falas selecionadas):
        - `Alt+Left` (-100ms) / `Alt+Right` (+100ms) e `Alt+Shift+Left` (-500ms) / `Alt+Shift+Right` (+500ms).
        - Permite gap negativo (interrupção dramática sobre a cauda da fala anterior) até o início da fala anterior
          (jamais cruzando antes de prev_line.start_ms ou 0ms).
        - Marca `line.timing_explicitly_set = True` e `line.custom_gap_ms = new_gap_ms` para que
          `_sync_line_durations_and_prevent_overlap` preserve o timing exato escolhido pelo diretor.
        - Se `auto_preview=True`, toca um micro-preview da transição (últimos 500ms da fala anterior + pausa/sobreposição +
          primeiros 600ms da fala atual) com Silêncio Cirúrgico do NVDA (anuncia apenas ao bater no limite mínimo).
        """
        self._sync_line_durations_and_prevent_overlap(project)

        flat_lines: List[Tuple[Scene, DialogueLine]] = []
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    flat_lines.append((sc, ln))

        if not flat_lines:
            return {"ok": False, "spoken": "Nenhuma fala no roteiro."}

        target_ids: List[str] = []
        if line_ids:
            valid_set = {ln.id for _, ln in flat_lines}
            target_ids = [lid for lid in line_ids if lid in valid_set]
        if not target_ids:
            tid = line_id or project.selected_line_id or flat_lines[0][1].id
            target_ids = [tid]

        hit_limit: Optional[str] = None
        limit_spoken = ""
        first_target_idx = 0
        applied_gap_ms = 0
        applied_shift_ms = 0

        for tid in target_ids:
            idx = next((i for i, (_, ln) in enumerate(flat_lines) if ln.id == tid), None)
            if idx is None:
                continue
            first_target_idx = idx
            sc, ln = flat_lines[idx]
            prev_ln = flat_lines[idx - 1][1] if idx > 0 else None

            if prev_ln is None:
                # Primeira fala da história: pausa inicial antes da fala (mínimo 0ms)
                cur_gap_ms = int(ln.start_ms)
                min_gap_ms = 0
                max_gap_ms = 30000
            else:
                cur_gap_ms = int(ln.start_ms - prev_ln.end_ms)
                # Permite sobreposição negativa até o início da fala anterior (+50ms de margem ou 0ms)
                prev_dur = max(100, prev_ln.end_ms - prev_ln.start_ms)
                min_gap_ms = -prev_dur
                max_gap_ms = 30000

            if abs_gap_ms is not None:
                desired_gap_ms = int(abs_gap_ms)
            else:
                desired_gap_ms = cur_gap_ms + int(delta_ms or 0)

            if desired_gap_ms <= min_gap_ms:
                desired_gap_ms = min_gap_ms
                hit_limit = "MIN"
                if prev_ln is None:
                    limit_spoken = "Início da história atingido (0.0s)."
                else:
                    limit_spoken = f"Limite máximo de sobreposição atingido ({desired_gap_ms / 1000.0:+.2f}s no início da fala anterior)."
            elif desired_gap_ms >= max_gap_ms:
                desired_gap_ms = max_gap_ms
                hit_limit = "MAX"
                limit_spoken = f"Pausa máxima atingida ({desired_gap_ms / 1000.0:+.1f}s)."

            actual_shift_ms = desired_gap_ms - cur_gap_ms
            ln.timing_explicitly_set = True
            ln.custom_gap_ms = desired_gap_ms
            if actual_shift_ms != 0:
                self._shift_line_and_following_by_ms(project, ln.id, actual_shift_ms)
            applied_gap_ms = desired_gap_ms
            applied_shift_ms = actual_shift_ms

        primary_sc, primary_ln = flat_lines[first_target_idx]
        prev_ln = flat_lines[first_target_idx - 1][1] if first_target_idx > 0 else None
        if project.selected_line_id == primary_ln.id:
            project.cursor_ms = primary_ln.start_ms

        self.invalidate_mix_cache()

        # Micro-preview acústico da fronteira entre a fala anterior e a fala atual
        preview_samples = 0
        if auto_preview:
            if prev_ln is not None:
                win_start_ms = max(0, min(prev_ln.start_ms, primary_ln.start_ms), prev_ln.end_ms - 550)
                win_end_ms = max(win_start_ms + 400, min(primary_ln.end_ms, primary_ln.start_ms + 700))
            else:
                win_start_ms = 0
                win_end_ms = max(400, min(primary_ln.end_ms, primary_ln.start_ms + 700))

            total_win_ms = max(300, min(4500, win_end_ms - win_start_ms))
            n_samp = max(64, int(self.sr * (total_win_ms / 1000.0)))
            preview_v = np.zeros((n_samp, 2), dtype=np.float32)

            for cand_ln in ([prev_ln, primary_ln] if prev_ln is not None else [primary_ln]):
                if cand_ln is None:
                    continue
                v_buf = self.precompose_line_monitoring_buffer(project, cand_ln)
                if v_buf.shape[0] == 0:
                    c_dur = max(200, cand_ln.end_ms - cand_ln.start_ms)
                    c_n = max(64, int(self.sr * (c_dur / 1000.0)))
                    t = np.linspace(0, c_n / float(self.sr), c_n, endpoint=False, dtype=np.float32)
                    freq = 190.0 if cand_ln == prev_ln else 240.0
                    sig = (0.20 * np.sin(2 * np.pi * freq * t)).astype(np.float32)
                    v_buf = np.column_stack([sig, sig])
                c_s_ms = cand_ln.start_ms
                c_e_ms = c_s_ms + int((v_buf.shape[0] / float(self.sr)) * 1000.0)
                ov_s_ms = max(win_start_ms, c_s_ms)
                ov_e_ms = min(win_end_ms, c_e_ms)
                if ov_e_ms > ov_s_ms:
                    dst_s = max(0, min(n_samp, int(self.sr * ((ov_s_ms - win_start_ms) / 1000.0))))
                    dst_e = max(dst_s, min(n_samp, int(self.sr * ((ov_e_ms - win_start_ms) / 1000.0))))
                    src_s = max(0, min(v_buf.shape[0], int(self.sr * ((ov_s_ms - c_s_ms) / 1000.0))))
                    n_copy = min(dst_e - dst_s, v_buf.shape[0] - src_s)
                    if n_copy > 0:
                        seg = self._apply_fade_edges_stereo(v_buf[src_s : src_s + n_copy], self.sr, fade_ms=6.0)
                        preview_v[dst_s : dst_s + n_copy] += seg

            bg_slice = self._render_bg_slice_for_window(project, win_start_ms, preview_v)
            preview_mix = np.clip(preview_v + bg_slice, -0.98, 0.98).astype(np.float32)
            preview_samples = int(preview_mix.shape[0])
            self._play_buffer_nonblocking(preview_mix, abs_start_ms=None, loop=False)

        gap_sec = applied_gap_ms / 1000.0
        if applied_gap_ms < 0:
            desc = f"Sobreposição (interrupção): {gap_sec:+.2f}s ({abs(applied_gap_ms)}ms sobre a fala anterior)"
        else:
            desc = f"Pausa antes da fala: {gap_sec:.2f}s ({applied_gap_ms}ms)"

        return {
            "ok": True,
            "line_id": primary_ln.id,
            "line_ids": target_ids,
            "gap_ms": applied_gap_ms,
            "shift_ms": applied_shift_ms,
            "start_ms": primary_ln.start_ms,
            "end_ms": primary_ln.end_ms,
            "hit_limit": hit_limit,
            "limit_spoken": limit_spoken,
            "preview_samples": preview_samples,
            "spoken": limit_spoken if hit_limit else f"{desc} em {primary_ln.speaker}.",
        }

    def inspect_active_moment(self, project: ProjectModel, cursor_ms: Optional[int] = None) -> Dict[str, Any]:
        """
        Tecla 'I' (Inspecionar Momento):
        Resume tudo o que está soando naquele instante nas 4 camadas sem precisar subir/descer pistas.
        """
        t_ms = project.cursor_ms if cursor_ms is None else cursor_ms
        active_items: List[str] = []
        current_scene_title = "Início"
        active_word_text = ""

        for act in project.acts:
            for scene in act.scenes:
                for line in scene.lines:
                    if line.start_ms <= t_ms <= line.end_ms:
                        current_scene_title = scene.title
                        for w in line.words:
                            if w.start_ms <= t_ms <= w.end_ms:
                                active_word_text = w.text
                                break
                        preset_desc = self.painter.PRESET_DESCRIPTIONS.get(line.spatial_preset, "Centro")
                        active_tracks = (
                            [t for t in line.voice_tracks if t.enabled]
                            if getattr(line, "voice_tracks", None)
                            else []
                        )
                        if len(active_tracks) > 1:
                            track_labels = ", ".join(
                                t.label or getattr(t, "name", "") or t.id for t in active_tracks
                            )
                            active_items.append(
                                f"Voz de {line.speaker} [{len(active_tracks)} camadas ativas: {track_labels}] ({preset_desc}, {line.gain_db:+.1f} dB) falando '{active_word_text or line.text[:25]}'"
                            )
                        else:
                            active_items.append(
                                f"Voz de {line.speaker} ({preset_desc}, {line.gain_db:+.1f} dB) falando '{active_word_text or line.text[:25]}'"
                            )

                for evt in scene.scene_events:
                    ev_start, ev_end = self.resolve_event_timeline_window(project, evt)
                    if ev_start <= t_ms <= ev_end and not evt.muted:
                        active_items.append(
                            f"{evt.layer.value}: {evt.name} ({evt.gain_db:+.1f} dB, sincronizado em {ev_start}ms)"
                        )

        if not active_items:
            spoken = f"Inspeção em {t_ms / 1000.0:.1f} segundos: Silêncio neste instante."
        else:
            spoken = f"Inspeção em {t_ms / 1000.0:.1f}s ({current_scene_title}): " + "; ".join(active_items) + "."

        return {
            "cursor_ms": t_ms,
            "scene_title": current_scene_title,
            "active_word": active_word_text,
            "active_elements": active_items,
            "spoken": spoken,
        }

    def render_audition_in_place(
        self,
        project: ProjectModel,
        candidate_sfx: Dict[str, Any],
        word_id: Optional[str] = None,
        offset_ms: int = 0,
        layer: StemLayer = StemLayer.SFX,
        spatial_preset: SpatialPreset = SpatialPreset.CENTER_CLOSE,
        gain_db: float = -2.0,
    ) -> Dict[str, Any]:
        """
        Audition in Place:
        Mistura instantaneamente o contexto da palavra/fala atual com o efeito, ambiência ou música
        candidata (respeitando antecedência `offset_ms` e Auto-Ducking se `AMBIENCE`/`MUSIC`) e toca!
        """
        _, line, word = self.find_word_by_id(project, word_id or project.selected_word_id)
        word_label = word.text if word else "ponto atual"
        eff_offset_ms = int(offset_ms or 0)
        is_bg_layer = layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)
        sync_ms = 0 if (is_bg_layer or eff_offset_ms != 0) else int(candidate_sfx.get("sync_point_ms", 0))

        if eff_offset_ms < 0:
            # Pré-escuta com antecedência (pré-roll antes da fala/palavra):
            # toca a entrada do fundo e em seguida a entrada da voz com Auto-Ducking
            pre_roll_ms = min(abs(eff_offset_ms), 4000)
            total_preview_ms = pre_roll_ms + 2000
            dur_samples = int(self.sr * (total_preview_ms / 1000.0))
            v_bus = np.zeros((dur_samples, 2), dtype=np.float32)
            bg_bus = np.zeros((dur_samples, 2), dtype=np.float32)
            voice_entry_sample = int(self.sr * (pre_roll_ms / 1000.0))

            if line and line.audio_path:
                v_audio = self._load_wav_cached(line.audio_path)
                if v_audio is not None:
                    word_offset_ms = max(0, (word.start_ms if word else 0) - line.start_ms)
                    word_sample_in_line = int(self.sr * (word_offset_ms / 1000.0))
                    v_slice = v_audio[word_sample_in_line:, :2]
                    n_v = min(dur_samples - voice_entry_sample, v_slice.shape[0])
                    if n_v > 0:
                        v_bus[voice_entry_sample : voice_entry_sample + n_v] = v_slice[:n_v] * 0.85

            sfx_path = candidate_sfx.get("file_path", "")
            s_audio = self._load_wav_cached(sfx_path)
            if s_audio is not None and s_audio.shape[0] > 0:
                s_sig = s_audio[:, :2].copy()
                if is_bg_layer and s_sig.shape[0] < dur_samples:
                    reps = (dur_samples // s_sig.shape[0]) + 1
                    s_sig = np.tile(s_sig, (reps, 1))[:dur_samples]
                s_sig = self.painter.apply_spatial_preset(s_sig, spatial_preset, 0.0, gain_db)
                n_s = min(dur_samples, s_sig.shape[0])
                if n_s > 0:
                    bg_bus[:n_s] = s_sig[:n_s]
                if is_bg_layer and layer in project.stems and np.any(v_bus):
                    bg_bus = self.painter.apply_spectral_auto_ducking(
                        bg_bus, v_bus, project.stems[layer].ducking
                    )

            mix = np.clip(v_bus + bg_bus, -0.98, 0.98)
            self._play_buffer_nonblocking(mix)
            pre_sec = abs(eff_offset_ms) / 1000.0
            return {
                "ok": True,
                "word": word_label,
                "sfx_name": candidate_sfx.get("name", ""),
                "sync_point_ms": sync_ms,
                "offset_ms": eff_offset_ms,
                "layer": layer.value,
                "spoken": (
                    f"Pré-escuta no contexto: '{candidate_sfx.get('name')}' ({layer.value}) "
                    f"iniciando {pre_sec:.1f}s antes da palavra '{word_label}'."
                ),
            }

        dur_samples = int(self.sr * 2.2)
        mix = np.zeros((dur_samples, 2), dtype=np.float32)

        anchor_sample = int(self.sr * 0.7)

        # Carrega voz da fala do cache em RAM alinhando a palavra alvo exatamente em 0.7s (anchor_sample)
        if line and line.audio_path:
            v_audio = self._load_wav_cached(line.audio_path)
            if v_audio is not None:
                word_offset_ms = max(0, (word.start_ms if word else 0) - line.start_ms)
                word_sample_in_line = int(self.sr * (word_offset_ms / 1000.0))
                voice_insert_start = max(0, anchor_sample - word_sample_in_line)
                voice_slice_start = max(0, word_sample_in_line - anchor_sample)
                voice_slice_len = min(dur_samples - voice_insert_start, v_audio.shape[0] - voice_slice_start)
                if voice_slice_len > 0:
                    mix[voice_insert_start : voice_insert_start + voice_slice_len] += (
                        v_audio[voice_slice_start : voice_slice_start + voice_slice_len, :2] * 0.8
                    )

        # Carrega candidato SFX do cache em RAM alinhando o pico em 0.7s da janela de pré-escuta
        sfx_path = candidate_sfx.get("file_path", "")
        s_audio = self._load_wav_cached(sfx_path)
        if s_audio is not None:
            sync_sample = int(self.sr * (sync_ms / 1000.0))
            offset_sample = int(self.sr * (eff_offset_ms / 1000.0))
            insert_start = max(0, min(dur_samples, anchor_sample - sync_sample + offset_sample))
            n_copy = min(dur_samples - insert_start, s_audio.shape[0])
            if n_copy > 0:
                mix[insert_start : insert_start + n_copy] += s_audio[:n_copy, :2] * 0.75

        self._play_buffer_nonblocking(mix)
        return {
            "ok": True,
            "word": word_label,
            "sfx_name": candidate_sfx.get("name", ""),
            "sync_point_ms": sync_ms,
            "offset_ms": eff_offset_ms,
            "layer": layer.value,
            "spoken": (
                f"Pré-escuta no contexto: '{candidate_sfx.get('name')}' "
                f"sincronizado pelo pico de impacto ({sync_ms} ms) na palavra '{word_label}'."
            ),
        }

    def preview_cut_boundary_microloop(self, project: ProjectModel, word_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Tecla 'P' (Micro-Loop de Fronteira com Auto Zero-Crossing):
        Toca os 150ms antes e 150ms depois do corte proposto para o usuário conferir se
        a emenda ficou limpa e sem estalo antes de deletar.
        """
        _, line, word = self.find_word_by_id(project, word_id or project.selected_word_id)
        if not line or not word:
            return {"ok": False, "spoken": "Selecione uma palavra para ouvir a fronteira de corte."}

        zero_sample = 0
        if line.audio_path:
            audio = self._load_wav_cached(line.audio_path)
            if audio is not None:
                rel_ms = max(0, word.start_ms - line.start_ms)
                target_sample = int(self.sr * (rel_ms / 1000.0))
                zero_sample = self.dsp.find_nearest_zero_crossing(audio, target_sample)
                window = int(self.sr * 0.15)
                pre = audio[max(0, zero_sample - window) : zero_sample]
                post_end_sample = int(self.sr * (max(0, word.end_ms - line.start_ms) / 1000.0))
                post_zero = self.dsp.find_nearest_zero_crossing(audio, post_end_sample)
                post = audio[post_zero : min(audio.shape[0], post_zero + window)]
                preview_buf = np.vstack([pre, post]) if (pre.size > 0 and post.size > 0) else audio[: window * 2]
                self._play_buffer_nonblocking(preview_buf)

        return {
            "ok": True,
            "word": word.text,
            "zero_crossing_sample": zero_sample,
            "spoken": (
                f"Micro-Loop de Fronteira para '{word.text}': corte alinhado no cruzamento por zero "
                f"(amostra {zero_sample}, zero estalo)."
            ),
        }

    def render_full_mix(self, project: ProjectModel, export_filename: Optional[str] = None) -> Tuple[np.ndarray, np.ndarray, Dict[str, Any]]:
        """
        Renderiza as 4 camadas (Vozes, SFX, Ambiência, Música) aplicando:
        - Cache inteligente em RAM (retorna em < 1ms quando não houve mutação na timeline!)
        - Ancoragem elástica por palavra + Sync Point
        - Pintura Acústica (SpatialPainter)
        - Cadeias de Plugins + Auto-Gain Match
        - Spectral Auto-Ducking da Voz sobre Música e Ambiência
        """
        if (
            not self._mix_dirty
            and not export_filename
            and self._cached_voice_bus is not None
            and self._cached_bg_bus is not None
            and self._cached_report is not None
        ):
            return self._cached_voice_bus, self._cached_bg_bus, self._cached_report

        self._sync_line_durations_and_prevent_overlap(project)

        total_ms = 14000
        for act in project.acts:
            for scene in act.scenes:
                for line in scene.lines:
                    total_ms = max(total_ms, line.end_ms + 1000)

        total_samples = int(self.sr * (total_ms / 1000.0))
        voice_bus = np.zeros((total_samples, 2), dtype=np.float32)
        sfx_bus = np.zeros((total_samples, 2), dtype=np.float32)
        amb_bus = np.zeros((total_samples, 2), dtype=np.float32)
        music_bus = np.zeros((total_samples, 2), dtype=np.float32)

        for act in project.acts:
            for scene in act.scenes:
                # 1. Vozes (via RAM Cache com suporte a 1:N faixas e fallback legado)
                for line in scene.lines:
                    tracks_to_render = (
                        [t for t in line.voice_tracks if t.enabled]
                        if getattr(line, "voice_tracks", None)
                        else []
                    )
                    if not tracks_to_render:
                        raw_v = self._load_wav_cached(line.audio_path or "")
                        if raw_v is not None and raw_v.shape[0] > 0:
                            raw_v = np.nan_to_num(
                                raw_v, copy=False, nan=0.0, posinf=0.98, neginf=-0.98
                            ).astype(np.float32)
                            line_chain = getattr(line, "fx_chain", None) or []
                            if line_chain:
                                res = self.vst_host.process_chain_with_auto_gain(raw_v, line_chain)
                                raw_v = res[0] if isinstance(res, tuple) else res
                            v_sig = self.painter.apply_spatial_preset(
                                raw_v, line.spatial_preset, line.pan, line.gain_db
                            )
                            s_idx = int(self.sr * (line.start_ms / 1000.0))
                            n_copy = min(total_samples - s_idx, v_sig.shape[0])
                            if n_copy > 0 and s_idx >= 0:
                                voice_bus[s_idx : s_idx + n_copy] += v_sig[:n_copy]
                    else:
                        for track in tracks_to_render:
                            track_audio = (
                                track.audio_file_path
                                or getattr(track, "audio_path", None)
                                or ""
                            )
                            raw_t = self._load_wav_cached(track_audio)
                            if raw_t is not None and raw_t.shape[0] > 0:
                                raw_t = np.nan_to_num(
                                    raw_t, copy=False, nan=0.0, posinf=0.98, neginf=-0.98
                                ).astype(np.float32)
                                track_chain = getattr(track, "fx_chain", None) or getattr(line, "fx_chain", None) or []
                                if track_chain:
                                    res = self.vst_host.process_chain_with_auto_gain(raw_t, track_chain)
                                    raw_t = res[0] if isinstance(res, tuple) else res
                                preset = track.spatial_preset or line.spatial_preset
                                gain_db = track.gain_db
                                pan = track.pan
                                t_sig = self.painter.apply_spatial_preset(
                                    raw_t, preset, pan, gain_db
                                )
                                offset_ms = getattr(
                                    track, "time_offset_ms", getattr(track, "offset_ms", 0)
                                )
                                t_start_ms = max(0, line.start_ms + offset_ms)
                                s_idx = int(self.sr * (t_start_ms / 1000.0))
                                n_copy = min(total_samples - s_idx, t_sig.shape[0])
                                if n_copy > 0 and s_idx >= 0:
                                    voice_bus[s_idx : s_idx + n_copy] += t_sig[:n_copy]

                # 2. Eventos Ancorados (SFX, Ambiência, Música via RAM Cache)
                for evt in scene.scene_events:
                    if evt.muted or not evt.asset_path:
                        continue
                    raw_e = self._load_wav_cached(evt.asset_path)
                    if raw_e is not None:
                        e_sig = raw_e.copy()
                        ev_start_ms, ev_end_ms = self.resolve_event_timeline_window(project, evt)
                        target_len = int(self.sr * ((ev_end_ms - ev_start_ms) / 1000.0))
                        if evt.loop_scene and e_sig.shape[0] < target_len and e_sig.shape[0] > 0:
                            repeats = (target_len // e_sig.shape[0]) + 1
                            e_sig = np.tile(e_sig, (repeats, 1))[:target_len]
                        e_sig = self.painter.apply_spatial_preset(e_sig, evt.spatial_preset, evt.pan, evt.gain_db)

                        # 2.1 Envelopes de Fade In e Fade Out no Evento Ancorado (suavização cosseno sem estalo)
                        e_len = e_sig.shape[0]
                        fade_in_len = max(0, int(self.sr * (getattr(evt, "fade_in_ms", 20) / 1000.0)))
                        fade_out_len = max(0, int(self.sr * (getattr(evt, "fade_out_ms", 80) / 1000.0)))
                        if fade_in_len > 0 and e_len > 0:
                            f_in = min(fade_in_len, e_len // 2)
                            in_env = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, f_in, dtype=np.float32)))
                            e_sig[:f_in] *= in_env[:, None]
                        if fade_out_len > 0 and e_len > 0:
                            f_out = min(fade_out_len, e_len // 2)
                            out_env = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, f_out, dtype=np.float32)))
                            e_sig[-f_out:] *= out_env[:, None]

                        # 2.2 Transição de Crossfade de Cena (scene.crossfade_ms) para Ambiência e Trilha
                        scene_xfade_ms = getattr(scene, "crossfade_ms", 1200)
                        if scene_xfade_ms > 0 and evt.layer in (StemLayer.AMBIENCE, StemLayer.MUSIC):
                            cf_len = max(0, int(self.sr * (scene_xfade_ms / 1000.0)))
                            if cf_len > 0 and e_len > cf_len:
                                # Suaviza entrada (fade-in) no início da cena
                                cf_in = min(cf_len, e_len // 3)
                                cf_env_in = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, cf_in, dtype=np.float32)))
                                e_sig[:cf_in] *= cf_env_in[:, None]
                                # Suaviza saída (fade-out) na cauda da cena anterior que cruza para a próxima cena
                                cf_out = min(cf_len, e_len // 3)
                                cf_env_out = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, cf_out, dtype=np.float32)))
                                e_sig[-cf_out:] *= cf_env_out[:, None]

                        s_idx = int(self.sr * (ev_start_ms / 1000.0))
                        n_copy = min(total_samples - s_idx, e_sig.shape[0])
                        if n_copy > 0 and s_idx >= 0:
                            if evt.layer == StemLayer.SFX:
                                sfx_bus[s_idx : s_idx + n_copy] += e_sig[:n_copy]
                            elif evt.layer == StemLayer.AMBIENCE:
                                amb_bus[s_idx : s_idx + n_copy] += e_sig[:n_copy]
                            elif evt.layer == StemLayer.MUSIC:
                                music_bus[s_idx : s_idx + n_copy] += e_sig[:n_copy]

        voice_bus = np.clip(np.nan_to_num(voice_bus, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98)

        # Processa cadeias de plugins VST3/Nativos e Auto-Gain Match em cada camada
        for layer, bus_arr in [
            (StemLayer.VOICES, voice_bus),
            (StemLayer.SFX, sfx_bus),
            (StemLayer.AMBIENCE, amb_bus),
            (StemLayer.MUSIC, music_bus),
        ]:
            if layer in project.stems and project.stems[layer].fx_chain:
                bus_arr, _ = self.vst_host.process_chain_with_auto_gain(
                    bus_arr, project.stems[layer].fx_chain
                )
                if layer == StemLayer.VOICES:
                    voice_bus = bus_arr
                elif layer == StemLayer.SFX:
                    sfx_bus = bus_arr
                elif layer == StemLayer.AMBIENCE:
                    amb_bus = bus_arr
                elif layer == StemLayer.MUSIC:
                    music_bus = bus_arr

        # Aplica Ganho, Pan, Mute e Solo de cada Camada (StemBusConfig: gain_db, pan, muted, solo)
        any_solo = any(bool(getattr(b, "solo", False)) for b in project.stems.values())
        voice_bus_for_ducking = voice_bus.copy()
        for layer, bus in project.stems.items():
            is_silenced = bool(bus.muted) or (any_solo and not bool(getattr(bus, "solo", False)))
            if is_silenced:
                if layer == StemLayer.VOICES:
                    voice_bus *= 0.0
                    if bus.muted:
                        voice_bus_for_ducking *= 0.0
                elif layer == StemLayer.SFX:
                    sfx_bus *= 0.0
                elif layer == StemLayer.AMBIENCE:
                    amb_bus *= 0.0
                elif layer == StemLayer.MUSIC:
                    music_bus *= 0.0
                continue

            gain_lin = 10.0 ** (bus.gain_db / 20.0)
            pan = max(-1.0, min(1.0, bus.pan))
            pan_l = math.cos((pan + 1.0) * math.pi / 4.0)
            pan_r = math.sin((pan + 1.0) * math.pi / 4.0)
            pan_weights = np.array([pan_l, pan_r], dtype=np.float32) * (gain_lin * math.sqrt(2.0))

            if layer == StemLayer.SFX and (bus.gain_db != 0.0 or bus.pan != 0.0):
                sfx_bus *= pan_weights
            elif layer == StemLayer.AMBIENCE and (bus.gain_db != 0.0 or bus.pan != 0.0):
                amb_bus *= pan_weights
            elif layer == StemLayer.MUSIC and (bus.gain_db != 0.0 or bus.pan != 0.0):
                music_bus *= pan_weights
            elif layer == StemLayer.VOICES and (bus.gain_db != 0.0 or bus.pan != 0.0):
                voice_bus *= pan_weights
                voice_bus_for_ducking *= pan_weights

        # Aplica Spectral Auto-Ducking na Ambiência e na Música guiado pela Voz (somente se houver áudio na camada)
        if StemLayer.AMBIENCE in project.stems and np.any(amb_bus):
            amb_bus = self.painter.apply_spectral_auto_ducking(
                amb_bus, voice_bus_for_ducking, project.stems[StemLayer.AMBIENCE].ducking
            )
        if StemLayer.MUSIC in project.stems and np.any(music_bus):
            music_bus = self.painter.apply_spectral_auto_ducking(
                music_bus, voice_bus_for_ducking, project.stems[StemLayer.MUSIC].ducking
            )

        bg_bus = sfx_bus + amb_bus + music_bus
        report = self.dsp.measure_mix_health(voice_bus, bg_bus)
        self._cached_voice_bus = voice_bus
        self._cached_bg_bus = bg_bus
        self._cached_mix_master = np.clip(voice_bus + bg_bus, -0.98, 0.98)
        self._cached_report = report
        self._mix_dirty = False

        if export_filename:
            out_path = self.exports_dir / export_filename
            sf.write(str(out_path), self._cached_mix_master, self.sr)
            report["exported_path"] = str(out_path)

        return voice_bus, bg_bus, report

    def _render_bg_slice_for_window(
        self,
        project: ProjectModel,
        abs_start_ms: int,
        v_slice: np.ndarray,
    ) -> np.ndarray:
        """
        Obtém ou renderiza apenas a fatia de fundo (SFX, Ambiência, Música) correspondente
        à janela de `v_slice` a partir de `abs_start_ms`, evitando renderizar a história inteira
        quando o usuário está ouvindo apenas uma fala isolada (`LINE_ONLY`).
        """
        n_win = v_slice.shape[0]
        if n_win <= 0:
            return np.zeros_like(v_slice)

        abs_start_sample = max(0, int(self.sr * (abs_start_ms / 1000.0)))

        # 1. Se o cache do barramento de fundo já estiver válido, fatia direto em < 0.1ms
        if not self._mix_dirty and self._cached_bg_bus is not None:
            bg_bus = self._cached_bg_bus
            bg_slice = np.zeros_like(v_slice)
            if 0 <= abs_start_sample < bg_bus.shape[0]:
                n_bg = min(n_win, bg_bus.shape[0] - abs_start_sample)
                if n_bg > 0:
                    bg_slice[:n_bg] = bg_bus[abs_start_sample : abs_start_sample + n_bg]
                    fade_len = min(n_bg, int(self.sr * 0.025))
                    if fade_len > 1:
                        bg_slice[n_bg - fade_len : n_bg] *= np.linspace(
                            1.0, 0.0, fade_len, dtype=np.float32
                        )[:, None]
            return bg_slice

        # 2. Caso contrário, verifica se algum evento de cena sobrepõe a janela [abs_start_ms, abs_end_ms]
        abs_end_ms = abs_start_ms + int((n_win / float(self.sr)) * 1000.0) + 50
        overlapping_events: List[Tuple[ Any, Any, int, int ]] = []
        for act in project.acts:
            for scene in act.scenes:
                for evt in scene.scene_events:
                    if evt.muted or not evt.asset_path:
                        continue
                    ev_start_ms, ev_end_ms = self.resolve_event_timeline_window(project, evt)
                    if ev_end_ms > abs_start_ms and ev_start_ms < abs_end_ms:
                        overlapping_events.append((scene, evt, ev_start_ms, ev_end_ms))

        # Sem eventos de cena sobrepostos -> retorna silêncio instantâneo (< 0.02ms)
        if not overlapping_events:
            return np.zeros_like(v_slice)

        sfx_slice = np.zeros((n_win, 2), dtype=np.float32)
        amb_slice = np.zeros((n_win, 2), dtype=np.float32)
        music_slice = np.zeros((n_win, 2), dtype=np.float32)
        win_end_sample = abs_start_sample + n_win

        for scene, evt, ev_start_ms, ev_end_ms in overlapping_events:
            raw_e = self._load_wav_cached(evt.asset_path)
            if raw_e is None or raw_e.shape[0] == 0:
                continue
            e_sig = raw_e.copy()
            target_len = int(self.sr * ((ev_end_ms - ev_start_ms) / 1000.0))
            if evt.loop_scene and e_sig.shape[0] < target_len and e_sig.shape[0] > 0:
                repeats = (target_len // e_sig.shape[0]) + 1
                e_sig = np.tile(e_sig, (repeats, 1))[:target_len]
            e_sig = self.painter.apply_spatial_preset(e_sig, evt.spatial_preset, evt.pan, evt.gain_db)

            e_len = e_sig.shape[0]
            fade_in_len = max(0, int(self.sr * (getattr(evt, "fade_in_ms", 20) / 1000.0)))
            fade_out_len = max(0, int(self.sr * (getattr(evt, "fade_out_ms", 80) / 1000.0)))
            if fade_in_len > 0 and e_len > 0:
                f_in = min(fade_in_len, e_len // 2)
                in_env = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, f_in, dtype=np.float32)))
                e_sig[:f_in] *= in_env[:, None]
            if fade_out_len > 0 and e_len > 0:
                f_out = min(fade_out_len, e_len // 2)
                out_env = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, f_out, dtype=np.float32)))
                e_sig[-f_out:] *= out_env[:, None]

            scene_xfade_ms = getattr(scene, "crossfade_ms", 1200)
            if scene_xfade_ms > 0 and evt.layer in (StemLayer.AMBIENCE, StemLayer.MUSIC):
                cf_len = max(0, int(self.sr * (scene_xfade_ms / 1000.0)))
                if cf_len > 0 and e_len > cf_len:
                    cf_in = min(cf_len, e_len // 3)
                    cf_env_in = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, cf_in, dtype=np.float32)))
                    e_sig[:cf_in] *= cf_env_in[:, None]
                    cf_out = min(cf_len, e_len // 3)
                    cf_env_out = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, cf_out, dtype=np.float32)))
                    e_sig[-cf_out:] *= cf_env_out[:, None]

            ev_s_idx = int(self.sr * (ev_start_ms / 1000.0))
            ev_e_idx = ev_s_idx + e_sig.shape[0]
            ov_start = max(abs_start_sample, ev_s_idx)
            ov_end = min(win_end_sample, ev_e_idx)
            if ov_end > ov_start:
                dst_s = ov_start - abs_start_sample
                dst_e = ov_end - abs_start_sample
                src_s = ov_start - ev_s_idx
                src_e = src_s + (dst_e - dst_s)
                if evt.layer == StemLayer.SFX:
                    sfx_slice[dst_s:dst_e] += e_sig[src_s:src_e]
                elif evt.layer == StemLayer.AMBIENCE:
                    amb_slice[dst_s:dst_e] += e_sig[src_s:src_e]
                elif evt.layer == StemLayer.MUSIC:
                    music_slice[dst_s:dst_e] += e_sig[src_s:src_e]

        for layer, bus_arr in [
            (StemLayer.SFX, sfx_slice),
            (StemLayer.AMBIENCE, amb_slice),
            (StemLayer.MUSIC, music_slice),
        ]:
            if layer in project.stems and project.stems[layer].fx_chain and np.any(bus_arr):
                bus_arr, _ = self.vst_host.process_chain_with_auto_gain(
                    bus_arr, project.stems[layer].fx_chain
                )
                if layer == StemLayer.SFX:
                    sfx_slice = bus_arr
                elif layer == StemLayer.AMBIENCE:
                    amb_slice = bus_arr
                elif layer == StemLayer.MUSIC:
                    music_slice = bus_arr

        any_solo = any(bool(getattr(b, "solo", False)) for b in project.stems.values())
        for layer in (StemLayer.SFX, StemLayer.AMBIENCE, StemLayer.MUSIC):
            if layer not in project.stems:
                continue
            bus = project.stems[layer]
            if bus.muted or (any_solo and not bool(getattr(bus, "solo", False))):
                if layer == StemLayer.SFX:
                    sfx_slice *= 0.0
                elif layer == StemLayer.AMBIENCE:
                    amb_slice *= 0.0
                elif layer == StemLayer.MUSIC:
                    music_slice *= 0.0
                continue
            if bus.gain_db != 0.0 or bus.pan != 0.0:
                gain_lin = 10.0 ** (bus.gain_db / 20.0)
                pan = max(-1.0, min(1.0, bus.pan))
                pan_l = math.cos((pan + 1.0) * math.pi / 4.0)
                pan_r = math.sin((pan + 1.0) * math.pi / 4.0)
                pan_weights = np.array([pan_l, pan_r], dtype=np.float32) * (gain_lin * math.sqrt(2.0))
                if layer == StemLayer.SFX:
                    sfx_slice *= pan_weights
                elif layer == StemLayer.AMBIENCE:
                    amb_slice *= pan_weights
                elif layer == StemLayer.MUSIC:
                    music_slice *= pan_weights

        if StemLayer.AMBIENCE in project.stems and np.any(amb_slice):
            amb_slice = self.painter.apply_spectral_auto_ducking(
                amb_slice, v_slice, project.stems[StemLayer.AMBIENCE].ducking
            )
        if StemLayer.MUSIC in project.stems and np.any(music_slice):
            music_slice = self.painter.apply_spectral_auto_ducking(
                music_slice, v_slice, project.stems[StemLayer.MUSIC].ducking
            )

        bg_slice = sfx_slice + amb_slice + music_slice
        fade_len = min(n_win, int(self.sr * 0.025))
        if fade_len > 1:
            bg_slice[n_win - fade_len : n_win] *= np.linspace(
                1.0, 0.0, fade_len, dtype=np.float32
            )[:, None]
        return bg_slice

    def play_story_from_cursor(
        self,
        project: ProjectModel,
        cursor_ms: Optional[int] = None,
        duration_ms: Optional[int] = None,
        mode: str = "LINE_ONLY",
        line_id: Optional[str] = None,
        word_id: Optional[str] = None,
        loop: bool = False,
        preserve_pos_samples: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Reproduz o áudio considerando sempre o token (palavra) selecionado pelo usuário:
        - mode="LINE_ONLY" (Espaço): reproduz ESTRITAMENTE a fala atual da palavra selecionada até o fim
          da fala atual (isolando o buffer de voz da fala para jamais vazar na fala seguinte, sem
          renderizar as demais falas da história).
        - mode="CONTINUOUS" (Ctrl+Espaço): reproduz da palavra selecionada em diante (atravessando
          a fala atual e todas as falas e cenas seguintes da história).
        """
        self._sync_line_durations_and_prevent_overlap(project)

        # 1. Resolve a fala (DialogueLine) e a palavra (WordToken) alvo
        target_word_id = word_id
        if not target_word_id and project.selected_word_id:
            _, _, sel_w = self.find_word_by_id(project, project.selected_word_id)
            if sel_w and (cursor_ms is None or abs(sel_w.start_ms - cursor_ms) <= 80):
                target_word_id = sel_w.id

        _, line_from_word, word = self.find_word_by_id(project, target_word_id)
        _, line_explicit = self.find_line_by_id(project, line_id or project.selected_line_id)

        if line_id and line_explicit:
            line = line_explicit
            if word and all(w.id != word.id for w in line.words):
                word = line.words[0] if line.words else None
        else:
            line = line_from_word or line_explicit

        # Se cursor_ms foi passado manualmente fora da fala selecionada, localiza a fala correspondente
        if cursor_ms is not None and (
            line is None or not (line.start_ms <= cursor_ms <= line.end_ms)
        ):
            for act in project.acts:
                for sc in act.scenes:
                    for ln in sc.lines:
                        if ln.start_ms <= cursor_ms <= ln.end_ms:
                            line = ln
                            word = next(
                                (w for w in ln.words if w.start_ms <= cursor_ms <= w.end_ms),
                                ln.words[0] if ln.words else None,
                            )
                            break

        if line is None and project.acts and project.acts[0].scenes and project.acts[0].scenes[0].lines:
            line = project.acts[0].scenes[0].lines[0]
            if word is None and line.words:
                word = line.words[0]

        # 2. Calcula o deslocamento relativo ao início da fala (baseado no token atual)
        rel_word_ms = 0
        if line is not None:
            if word is not None and any(w.id == word.id for w in line.words):
                # Se for a primeira palavra da fala, começa do sample 0 da fala para preservar a respiração inicial
                if line.words and line.words[0].id == word.id:
                    rel_word_ms = 0
                    abs_start_ms = line.start_ms
                else:
                    rel_word_ms = max(0, word.start_ms - line.start_ms)
                    abs_start_ms = line.start_ms + rel_word_ms
            elif cursor_ms is not None and line.start_ms <= cursor_ms <= line.end_ms:
                rel_word_ms = max(0, cursor_ms - line.start_ms)
                abs_start_ms = cursor_ms
            else:
                rel_word_ms = 0
                abs_start_ms = line.start_ms
        else:
            abs_start_ms = max(0, cursor_ms if cursor_ms is not None else project.cursor_ms)

        project.cursor_ms = abs_start_ms
        if line is not None:
            project.selected_line_id = line.id
        if word is not None:
            project.selected_word_id = word.id
        project.is_playing = True

        norm_mode = (mode or "LINE_ONLY").upper()

        # 3. Modo LINE_ONLY (Espaço): isola exclusivamente o áudio da fala atual (zero vazamento e sem renderizar o resto do projeto!)
        if norm_mode == "LINE_ONLY" and line is not None:
            tracks_to_render = (
                [t for t in line.voice_tracks if t.enabled]
                if getattr(line, "voice_tracks", None)
                else []
            )
            v_composite: Optional[np.ndarray] = None
            already_sliced_per_track = False
            if tracks_to_render:
                sel_start_idx: Optional[int] = None
                sel_end_idx: Optional[int] = None
                if (
                    len(tracks_to_render) > 1
                    and line.words
                    and (rel_word_ms > 0 or (duration_ms is not None and duration_ms > 0))
                ):
                    if word is not None:
                        sel_start_idx = next(
                            (idx for idx, lw in enumerate(line.words) if lw.id == word.id),
                            None,
                        )
                    if sel_start_idx is None:
                        if rel_word_ms == 0:
                            sel_start_idx = 0
                        else:
                            sel_start_idx = min(
                                range(len(line.words)),
                                key=lambda idx: abs(line.words[idx].start_ms - abs_start_ms),
                            )
                    if duration_ms is not None and duration_ms > 0 and sel_start_idx is not None:
                        target_end_ms = abs_start_ms + duration_ms
                        sel_end_idx = min(
                            range(sel_start_idx, len(line.words)),
                            key=lambda idx: abs(line.words[idx].end_ms - target_end_ms),
                        )
                    already_sliced_per_track = sel_start_idx is not None

                max_track_samples = 0
                track_buffers: List[Tuple[np.ndarray, int]] = []
                for track in tracks_to_render:
                    track_audio = (
                        track.audio_file_path
                        or getattr(track, "audio_path", None)
                        or ""
                    )
                    raw_t = self._load_wav_cached(track_audio)
                    if raw_t is not None and raw_t.shape[0] > 0:
                        raw_t = np.nan_to_num(
                            raw_t, copy=False, nan=0.0, posinf=0.98, neginf=-0.98
                        ).astype(np.float32)
                        track_chain = getattr(track, "fx_chain", None) or getattr(line, "fx_chain", None) or []
                        if track_chain:
                            res = self.vst_host.process_chain_with_auto_gain(raw_t, track_chain)
                            raw_t = res[0] if isinstance(res, tuple) else res
                        preset = track.spatial_preset or line.spatial_preset
                        gain_db = track.gain_db
                        pan = track.pan
                        t_sig = self.painter.apply_spatial_preset(
                            raw_t, preset, pan, gain_db
                        )
                        offset_ms = getattr(
                            track, "time_offset_ms", getattr(track, "offset_ms", 0)
                        )
                        if already_sliced_per_track and sel_start_idx is not None:
                            tw_list = getattr(track, "words", None) or []
                            if len(tw_list) == len(line.words):
                                t_base = line.start_ms + int(offset_ms or 0)
                                if tw_list[0].start_ms < t_base or (tw_list[0].start_ms - t_base) > 1200:
                                    first_rel_ref = max(
                                        0, min(500, (line.words[0].start_ms - line.start_ms) if line.words else 80)
                                    )
                                    t_base = tw_list[0].start_ms - first_rel_ref
                                trk_rel_s_ms = (
                                    0
                                    if sel_start_idx == 0
                                    else max(0, tw_list[sel_start_idx].start_ms - t_base)
                                )
                                trk_s_samp = min(
                                    t_sig.shape[0], max(0, int(self.sr * (trk_rel_s_ms / 1000.0)))
                                )
                                if sel_end_idx is not None:
                                    trk_rel_e_ms = max(
                                        trk_rel_s_ms + 40, tw_list[sel_end_idx].end_ms - t_base
                                    )
                                    trk_e_samp = min(
                                        t_sig.shape[0],
                                        max(trk_s_samp + 1, int(self.sr * (trk_rel_e_ms / 1000.0))),
                                    )
                                    t_sig = t_sig[trk_s_samp:trk_e_samp]
                                else:
                                    t_sig = t_sig[trk_s_samp:]
                            else:
                                trk_s_samp = min(
                                    t_sig.shape[0], max(0, int(self.sr * (rel_word_ms / 1000.0)))
                                )
                                if duration_ms is not None and duration_ms > 0:
                                    max_s = int(self.sr * (duration_ms / 1000.0))
                                    t_sig = t_sig[trk_s_samp : min(t_sig.shape[0], trk_s_samp + max_s)]
                                else:
                                    t_sig = t_sig[trk_s_samp:]
                            offset_samp = 0
                        else:
                            offset_samp = max(0, int(self.sr * (offset_ms / 1000.0)))
                        total_trk_samp = offset_samp + t_sig.shape[0]
                        max_track_samples = max(max_track_samples, total_trk_samp)
                        track_buffers.append((t_sig, offset_samp))

                if max_track_samples > 0:
                    v_composite = np.zeros((max_track_samples, 2), dtype=np.float32)
                    for t_sig, offset_samp in track_buffers:
                        n_c = min(max_track_samples - offset_samp, t_sig.shape[0])
                        if n_c > 0:
                            v_composite[offset_samp : offset_samp + n_c] += t_sig[:n_c]
                    v_composite = np.clip(
                        np.nan_to_num(v_composite, copy=False, nan=0.0, posinf=0.98, neginf=-0.98),
                        -0.98,
                        0.98,
                    )
            elif line.audio_path:
                raw_v = self._load_wav_cached(line.audio_path or "")
                if raw_v is not None and raw_v.shape[0] > 0:
                    raw_v = np.nan_to_num(
                        raw_v, copy=False, nan=0.0, posinf=0.98, neginf=-0.98
                    ).astype(np.float32)
                    line_chain = getattr(line, "fx_chain", None) or []
                    if line_chain:
                        res = self.vst_host.process_chain_with_auto_gain(raw_v, line_chain)
                        raw_v = res[0] if isinstance(res, tuple) else res
                    v_composite = self.painter.apply_spatial_preset(
                        raw_v, line.spatial_preset, line.pan, line.gain_db
                    )

            if v_composite is not None and v_composite.shape[0] > 0:
                v_sig = v_composite
                any_solo = any(bool(getattr(b, "solo", False)) for b in project.stems.values())
                voice_silenced_by_solo = False
                if StemLayer.VOICES in project.stems:
                    v_bus_cfg = project.stems[StemLayer.VOICES]
                    if v_bus_cfg.fx_chain:
                        v_sig, _ = self.vst_host.process_chain_with_auto_gain(
                            v_sig, v_bus_cfg.fx_chain
                        )
                    if v_bus_cfg.muted:
                        v_sig = np.zeros_like(v_sig)
                    elif v_bus_cfg.gain_db != 0.0 or v_bus_cfg.pan != 0.0:
                        gain_lin = 10.0 ** (v_bus_cfg.gain_db / 20.0)
                        pan_v = max(-1.0, min(1.0, v_bus_cfg.pan))
                        pan_l = math.cos((pan_v + 1.0) * math.pi / 4.0)
                        pan_r = math.sin((pan_v + 1.0) * math.pi / 4.0)
                        pan_weights = np.array([pan_l, pan_r], dtype=np.float32) * (gain_lin * math.sqrt(2.0))
                        v_sig = v_sig * pan_weights
                    if any_solo and not bool(getattr(v_bus_cfg, "solo", False)):
                        voice_silenced_by_solo = True
                if already_sliced_per_track:
                    v_slice = v_sig
                else:
                    rel_start_sample = min(v_sig.shape[0], max(0, int(self.sr * (rel_word_ms / 1000.0))))
                    if duration_ms is not None and duration_ms > 0:
                        max_samples = int(self.sr * (duration_ms / 1000.0))
                        v_slice = v_sig[rel_start_sample : min(v_sig.shape[0], rel_start_sample + max_samples)]
                    else:
                        v_slice = v_sig[rel_start_sample:]

                bg_slice = self._render_bg_slice_for_window(project, abs_start_ms, v_slice)
                if voice_silenced_by_solo:
                    v_slice = np.zeros_like(v_slice)
                play_buf = np.clip(v_slice + bg_slice, -0.98, 0.98)
            else:
                voice_bus, bg_bus, _ = self.render_full_mix(project)
                master = np.clip(voice_bus + bg_bus, -0.98, 0.98)
                start_sample = min(master.shape[0], max(0, int(self.sr * (abs_start_ms / 1000.0))))
                line_end_sample = min(master.shape[0], int(self.sr * (line.end_ms / 1000.0)))
                if duration_ms is not None and duration_ms > 0:
                    line_end_sample = min(line_end_sample, start_sample + int(self.sr * (duration_ms / 1000.0)))
                play_buf = master[start_sample : max(start_sample, line_end_sample)]

            played_duration_ms = max(50, int((play_buf.shape[0] / float(self.sr)) * 1000.0))
            if play_buf.shape[0] > 0:
                self._pb_context = {
                    "cursor_ms": abs_start_ms,
                    "duration_ms": duration_ms,
                    "mode": "LINE_ONLY",
                    "line_id": line.id,
                    "word_id": word.id if word else None,
                    "loop": bool(loop),
                }
                self._route_and_play_playback_buffer(
                    play_buf=play_buf,
                    project=project,
                    abs_start_ms=abs_start_ms,
                    played_duration_ms=played_duration_ms,
                    line=line,
                    rel_word_ms=rel_word_ms,
                    is_line_only=True,
                    loop=loop,
                    preserve_pos_samples=preserve_pos_samples,
                )

            return {
                "ok": True,
                "is_playing": True,
                "mode": "LINE_ONLY",
                "line_id": line.id,
                "word_id": word.id if word else None,
                "word_text": word.text if word else "",
                "cursor_ms": abs_start_ms,
                "line_end_ms": line.start_ms + rel_word_ms + played_duration_ms,
                "played_duration_ms": played_duration_ms,
                "loop": bool(loop),
                "spoken": (
                    f"Reproduzindo fala de {line.speaker} a partir de '{word.text}'."
                    if word
                    else f"Reproduzindo fala de {line.speaker}."
                ),
            }

        # 4. Modo CONTINUOUS (Ctrl+Espaço): reproduz do token atual em diante até o fim da história.
        # Quando o cursor está na 1ª palavra da fala (rel_word_ms == 0), inclui automaticamente
        # qualquer antecedência (pré-roll de música/ambiência/SFX com offset_ms < 0) ancorada nesta fala!
        if line is not None and rel_word_ms == 0:
            line_word_ids = {w.id for w in line.words}
            for act in project.acts:
                for sc in act.scenes:
                    if any(ln.id == line.id for ln in sc.lines):
                        is_first_in_sc = bool(sc.lines and sc.lines[0].id == line.id)
                        for evt in getattr(sc, "scene_events", []) or []:
                            if getattr(evt, "muted", False):
                                continue
                            if int(getattr(evt, "offset_ms", 0) or 0) < 0:
                                is_attached = (evt.anchor_word_id in line_word_ids) or (
                                    evt.anchor_word_id is None and is_first_in_sc
                                )
                                if is_attached:
                                    ev_s, _ = self.resolve_event_timeline_window(project, evt)
                                    if ev_s < abs_start_ms:
                                        abs_start_ms = ev_s
                        break

        voice_bus, bg_bus, _ = self.render_full_mix(project)
        master = np.clip(voice_bus + bg_bus, -0.98, 0.98)
        start_sample = min(master.shape[0], max(0, int(self.sr * (abs_start_ms / 1000.0))))
        last_line_end_ms = max(
            (ln.end_ms for act in project.acts for sc in act.scenes for ln in sc.lines),
            default=14000,
        )
        story_end_sample = min(master.shape[0], int(self.sr * ((last_line_end_ms + 350) / 1000.0)))
        if duration_ms is not None and duration_ms > 0:
            end_sample = min(master.shape[0], start_sample + int(self.sr * (duration_ms / 1000.0)))
        else:
            end_sample = max(start_sample, story_end_sample)

        play_buf = master[start_sample:end_sample]
        played_duration_ms = max(50, int((play_buf.shape[0] / float(self.sr)) * 1000.0))
        if play_buf.shape[0] > 0:
            self._pb_context = {
                "cursor_ms": abs_start_ms,
                "duration_ms": duration_ms,
                "mode": "CONTINUOUS",
                "line_id": line.id if line else None,
                "word_id": word.id if word else None,
                "loop": bool(loop),
            }
            self._route_and_play_playback_buffer(
                play_buf=play_buf,
                project=project,
                abs_start_ms=abs_start_ms,
                played_duration_ms=played_duration_ms,
                line=line,
                rel_word_ms=0,
                is_line_only=False,
                loop=loop,
                preserve_pos_samples=preserve_pos_samples,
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
            "spoken": (
                f"Reproduzindo da palavra '{word.text}' em diante."
                if word
                else f"Reproduzindo em {(abs_start_ms / 1000.0):.1f}s em diante."
            ),
        }

    def get_playback_position_ms(self) -> Optional[int]:
        """
        Posição absoluta (ms na linha do tempo) do áudio da história em reprodução,
        ou None se nenhum buffer de timeline estiver ativo (earcons/previews não contam).
        """
        with self._pb_lock:
            return self._compute_position_ms_unlocked()

    def _compute_position_ms_unlocked(self) -> Optional[int]:
        buf = self._pb_buffer
        if buf is None or self._pb_abs_start_ms is None:
            return None
        buf_len = int(buf.shape[0])
        if buf_len <= 0:
            return None
        pos = int(self._pb_pos)
        pos = pos % buf_len if self._pb_loop else min(pos, buf_len)
        return int(self._pb_abs_start_ms + (pos * 1000.0) / float(self.sr))

    def is_timeline_playing(self) -> bool:
        with self._pb_lock:
            return self._pb_buffer is not None and self._pb_abs_start_ms is not None

    def stop_playback(self, project: ProjectModel) -> Dict[str, Any]:
        project.is_playing = False
        with self._pb_lock:
            position_ms = self._compute_position_ms_unlocked()
            self._pb_buffer = None
            self._pb_pos = 0
            self._pb_abs_start_ms = None
            self._pb_loop = False
            self._pb_context = None

        found_line: Optional[DialogueLine] = None
        found_word: Optional[WordToken] = None
        if position_ms is not None:
            project.cursor_ms = int(position_ms)
            found_scene: Optional[Scene] = None
            for act in project.acts:
                for sc in act.scenes:
                    for ln in sc.lines:
                        if ln.start_ms <= position_ms <= ln.end_ms:
                            found_line, found_scene = ln, sc
                            break
                    if found_line:
                        break
                if found_line:
                    break
            if found_line is not None:
                words = [w for w in found_line.words if not w.deleted]
                found_word = next((w for w in words if w.start_ms <= position_ms <= w.end_ms), None)
                if found_word is None:
                    prev_words = [w for w in words if w.start_ms <= position_ms]
                    found_word = prev_words[-1] if prev_words else (words[0] if words else None)
                project.selected_line_id = found_line.id
                if found_scene is not None:
                    project.selected_scene_id = found_scene.id
                if found_word is not None:
                    project.selected_word_id = found_word.id

        return {
            "ok": True,
            "is_playing": False,
            "cursor_ms": project.cursor_ms,
            "line_id": found_line.id if found_line else None,
            "word_id": found_word.id if found_word else None,
            "word_text": found_word.text if found_word else "",
            "spoken": f"Pausado em {(project.cursor_ms / 1000.0):.1f}s.",
        }

    def preview_sfx_isolated(self, candidate_sfx: Dict[str, Any]) -> Dict[str, Any]:
        """
        Toca apenas o efeito sonoro selecionado no Bibliotecário de SFX quando o usuário aperta Espaço (< 1ms via RAM).
        """
        sfx_path = candidate_sfx.get("file_path", "")
        s_audio = self._load_wav_cached(sfx_path)
        if s_audio is not None:
            self._play_buffer_nonblocking(s_audio * 0.85)
        return {
            "ok": True,
            "sfx_name": candidate_sfx.get("name", ""),
            "spoken": f"Ouvindo efeito: {candidate_sfx.get('name', '')}.",
        }

    def synthesize_earcon(self, kind: str = "marker") -> np.ndarray:
        """
        Gera micro-sinais acústicos de 30ms (Earcons):
        - 'marker': 880 Hz (marcador acústico no áudio)
        - 'boundary': 440 Hz (fronteira de corte / loop / seleção)
        - 'clipping': 1320 Hz (alerta de pico / clipping)
        """
        n = int(self.sr * 0.03)
        t = np.linspace(0, 0.03, n, endpoint=False)
        freq = 880.0 if kind == "marker" else (440.0 if kind == "boundary" else 1320.0)
        sig = (0.18 * np.sin(2 * np.pi * freq * t) * np.exp(-t * 60.0)).astype(np.float32)
        return np.column_stack([sig, sig])

    def play_earcon(self, kind: str = "marker") -> np.ndarray:
        """
        Gera e reproduz micro-sinais acústicos de 30ms (Earcons) para substituir falas longas durante a reprodução.
        """
        buf = self.synthesize_earcon(kind)
        self._play_buffer_nonblocking(buf)
        return buf

    def _route_and_play_playback_buffer(
        self,
        play_buf: np.ndarray,
        project: ProjectModel,
        abs_start_ms: int,
        played_duration_ms: int,
        line: Optional[DialogueLine] = None,
        rel_word_ms: int = 0,
        is_line_only: bool = True,
        loop: bool = False,
        preserve_pos_samples: Optional[int] = None,
    ) -> None:
        """
        Fiação acústica limpa: reproduz o áudio da fala/cena sem injetar bipes sintéticos em cima da voz,
        mantendo proteção contra clipping ([-0.99, 0.99]) e roteamento Split-Monitoring.
        """
        if play_buf.shape[0] == 0:
            return

        out_buf = np.clip(play_buf.copy(), -0.99, 0.99)
        if out_buf.ndim == 1:
            out_buf = np.column_stack([out_buf, out_buf])

        # Roteamento Split-Monitoring (Gera canal secundário com offset binaural para monitoração)
        if self.split_monitoring_enabled:
            mon_buf = out_buf.copy()
            delay_samples = int(self.sr * 0.003)
            if mon_buf.shape[0] > delay_samples:
                mon_buf[delay_samples:, 1] = out_buf[:-delay_samples, 1]
            self._play_buffer_nonblocking(
                out_buf,
                monitor_buf=mon_buf,
                abs_start_ms=abs_start_ms,
                loop=loop,
                preserve_pos_samples=preserve_pos_samples,
            )
        else:
            self._play_buffer_nonblocking(
                out_buf,
                abs_start_ms=abs_start_ms,
                loop=loop,
                preserve_pos_samples=preserve_pos_samples,
            )

    def _play_buffer_nonblocking(
        self,
        stereo_buf: np.ndarray,
        monitor_buf: Optional[np.ndarray] = None,
        abs_start_ms: Optional[int] = None,
        loop: bool = False,
        preserve_pos_samples: Optional[int] = None,
    ) -> None:
        """
        Troca o buffer do OutputStream persistente (sem sd.play/sd.stop).
        - abs_start_ms: posição na linha do tempo do sample 0 (None = áudio fora da timeline:
          earcons, previews de SFX, micro-loops...).
        - loop: quando True o callback volta ao início do buffer em vez de encerrar.
        - preserve_pos_samples: quando informado, preserva a posição de reprodução exata em samples
          para hot-swap em tempo real (ex.: ajuste de volume com a fala tocando).
        """
        if stereo_buf.size == 0:
            return
        if self._stream is None or not getattr(self._stream, "active", False):
            self._init_persistent_stream()
        buf_copy = np.ascontiguousarray(
            stereo_buf[:, :2] if stereo_buf.ndim > 1 else np.column_stack([stereo_buf, stereo_buf]),
            dtype=np.float32,
        )
        with self._pb_lock:
            self._pb_buffer = buf_copy
            if preserve_pos_samples is not None and buf_copy.shape[0] > 0:
                self._pb_pos = max(0, min(int(preserve_pos_samples), buf_copy.shape[0] - 1))
            else:
                self._pb_pos = 0
            self._pb_abs_start_ms = int(abs_start_ms) if abs_start_ms is not None else None
            self._pb_loop = bool(loop)

            # Buffer para stream secundário de monitoração (Split-Monitoring)
            if self.split_monitoring_enabled:
                if monitor_buf is not None and monitor_buf.size > 0:
                    self._monitor_buffer = np.ascontiguousarray(
                        monitor_buf[:, :2] if monitor_buf.ndim > 1 else np.column_stack([monitor_buf, monitor_buf]),
                        dtype=np.float32,
                    )
                else:
                    self._monitor_buffer = buf_copy.copy()
                if preserve_pos_samples is not None and self._monitor_buffer.shape[0] > 0:
                    self._monitor_pos = max(0, min(int(preserve_pos_samples), self._monitor_buffer.shape[0] - 1))
                else:
                    self._monitor_pos = 0
            else:
                self._monitor_buffer = None
                self._monitor_pos = 0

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
        """
        Retorno acústico imediato durante ajuste de volume:
        1. Se a timeline estiver em reprodução (Espaço / Ctrl+Espaço): re-renderiza o buffer
           ativo e faz hot-swap preservando o sample exato (self._pb_pos) sem reiniciar a fala.
        2. Se estiver parada: toca um micro-preview (~1.2s) da fala/palavra/seleção atual
           com o novo volume aplicado (sem marcar is_timeline_playing=True).
        """
        self.invalidate_mix_cache()
        with self._pb_lock:
            is_playing = self._pb_buffer is not None and self._pb_abs_start_ms is not None
            cur_pos_samples = int(self._pb_pos) if is_playing else 0
            ctx = dict(self._pb_context) if self._pb_context else None

        if is_playing and ctx is not None:
            res = self.play_story_from_cursor(
                project=project,
                cursor_ms=ctx.get("cursor_ms"),
                duration_ms=ctx.get("duration_ms"),
                mode=ctx.get("mode", "LINE_ONLY"),
                line_id=ctx.get("line_id") or line_id,
                word_id=ctx.get("word_id") or word_id,
                loop=bool(ctx.get("loop", False)),
                preserve_pos_samples=cur_pos_samples,
            )
            return {
                "ok": True,
                "mode": "LIVE_HOT_SWAP",
                "preserved_pos_samples": cur_pos_samples,
                "playback": res,
            }

        # Reprodução parada: renderiza micro-preview curto (~1.2s) da fala/palavra/seleção atual
        target_line_id = line_id or project.selected_line_id
        _, line = self.find_line_by_id(project, target_line_id)
        if line is None and project.acts and project.acts[0].scenes and project.acts[0].scenes[0].lines:
            line = project.acts[0].scenes[0].lines[0]
        if line is None:
            return {"ok": False, "mode": "NONE"}

        words = list(line.words or [])
        start_w: Optional[WordToken] = None
        end_w: Optional[WordToken] = None
        if start_word_id:
            start_w = next((w for w in words if w.id == start_word_id), None)
        if end_word_id:
            end_w = next((w for w in words if w.id == end_word_id), None)
        if start_w is None:
            target_wid = word_id or project.selected_word_id
            start_w = next((w for w in words if w.id == target_wid), None)

        if start_w is not None and words and words[0].id != start_w.id:
            rel_start_ms = max(0, start_w.start_ms - line.start_ms)
        else:
            rel_start_ms = 0

        if start_w is not None and end_w is not None and end_w.end_ms > start_w.start_ms:
            eff_dur_ms = max(250, min(3500, end_w.end_ms - (line.start_ms + rel_start_ms) + 80))
        else:
            eff_dur_ms = max(250, int(preview_duration_ms))

        # Compõe voz da fala com ganho atualizado
        v_full = self.precompose_line_monitoring_buffer(project, line)
        if v_full.shape[0] == 0:
            # Fallback sintético curto se a fala ainda não tiver WAV em disco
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

        # Micro fade-in/out de 8ms para evitar cliques no micro-preview
        if v_slice.shape[0] > 32:
            v_slice = self._apply_fade_edges_stereo(v_slice, self.sr, fade_ms=8.0)

        abs_start = line.start_ms + rel_start_ms
        bg_slice = self._render_bg_slice_for_window(project, abs_start, v_slice)
        preview_buf = np.clip(v_slice + bg_slice, -0.98, 0.98).astype(np.float32)
        self._play_buffer_nonblocking(preview_buf, abs_start_ms=None, loop=False)
        return {
            "ok": True,
            "mode": "MICRO_PREVIEW",
            "line_id": line.id,
            "preview_samples": int(preview_buf.shape[0]),
            "preview_duration_ms": int((preview_buf.shape[0] / float(self.sr)) * 1000.0),
        }

    def apply_word_selection_clip_gain(
        self,
        project: ProjectModel,
        line_id: str,
        start_word_id: str,
        end_word_id: str,
        delta_db: float,
    ) -> Dict[str, Any]:
        """
        Clip Gain cirúrgico em subconjunto de palavras selecionadas dentro de uma fala:
        - Aplica envelope de ganho suave (10 ** (delta_db / 20)) apenas na janela [start_word, end_word],
          com busca de cruzamento por zero (Zero-Crossing 15ms) e rampa cosseno de 10ms nas bordas.
        - Jamais sobrescreve arquivos em assets/elevenlabs_cache/ (Regra 5 de AGENTS.md):
          salva novo arquivo em assets/audio/take_<line_id>_<track_id>_clipgain_<ts>.wav,
          limpa cache_hash = None e atualiza _wav_ram_cache.
        """
        _, line = self.find_line_by_id(project, line_id)
        if not line:
            return {"ok": False, "spoken": "Fala não encontrada para aplicar Clip Gain."}

        words = list(line.words or [])
        if not words:
            return {"ok": False, "spoken": "Fala sem palavras alinhadas para aplicar Clip Gain."}

        idx_map = {w.id: idx for idx, w in enumerate(words)}
        if start_word_id not in idx_map or end_word_id not in idx_map:
            return {"ok": False, "spoken": "Palavras selecionadas não pertencem à fala atual."}

        idx_a, idx_b = idx_map[start_word_id], idx_map[end_word_id]
        if idx_a > idx_b:
            idx_a, idx_b = idx_b, idx_a

        clamped_delta_db = max(self.MIN_GAIN_DB, min(self.MAX_GAIN_DB, float(delta_db)))
        gain_lin = float(10.0 ** (clamped_delta_db / 20.0))

        audio_dir = self.base_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        ts_ms = int(time.time() * 1000)

        def _apply_envelope_to_buffer(raw_sig: np.ndarray, rel_s_ms: int, rel_e_ms: int) -> np.ndarray:
            out = raw_sig.copy()
            n_len = out.shape[0]
            if n_len < 16:
                return out
            s_target = max(0, min(n_len - 1, int(self.sr * (rel_s_ms / 1000.0))))
            e_target = max(s_target + 1, min(n_len, int(self.sr * (rel_e_ms / 1000.0))))
            s_zc = max(0, min(n_len - 1, self.dsp.find_nearest_zero_crossing(out, s_target, search_window_ms=15)))
            e_zc = max(s_zc + 1, min(n_len, self.dsp.find_nearest_zero_crossing(out, e_target, search_window_ms=15)))
            seg_len = e_zc - s_zc
            if seg_len < 4:
                return out

            fade_len = min(max(8, int(self.sr * 0.010)), seg_len // 2)
            if fade_len > 0:
                t_ramp = np.linspace(0.0, np.pi, fade_len, dtype=np.float32)
                cos_01 = 0.5 * (1.0 - np.cos(t_ramp))
                ramp_in = (1.0 + (gain_lin - 1.0) * cos_01)[:, None]
                ramp_out = (gain_lin + (1.0 - gain_lin) * cos_01)[:, None]
                out[s_zc : s_zc + fade_len] *= ramp_in
                if s_zc + fade_len < e_zc - fade_len:
                    out[s_zc + fade_len : e_zc - fade_len] *= gain_lin
                out[e_zc - fade_len : e_zc] *= ramp_out
            else:
                out[s_zc:e_zc] *= gain_lin

            return np.clip(
                np.nan_to_num(out, copy=False, nan=0.0, posinf=0.98, neginf=-0.98),
                -0.98,
                0.98,
            ).astype(np.float32)

        active_tracks = (
            [t for t in line.voice_tracks if t.enabled]
            if getattr(line, "voice_tracks", None)
            else []
        )
        if not active_tracks and getattr(line, "voice_tracks", None):
            active_tracks = [line.get_active_track() or line.voice_tracks[0]]

        cut_start_ms = words[idx_a].start_ms
        cut_end_ms = words[idx_b].end_ms
        modified_tracks = 0

        if active_tracks:
            primary_dest_path: Optional[Path] = None
            for ti, track in enumerate(active_tracks):
                track_path = track.audio_file_path or getattr(track, "audio_path", None) or line.audio_path or ""
                raw_t = self._load_wav_cached(track_path) if track_path else None
                if raw_t is None:
                    line_span_ms = max(200, line.end_ms - line.start_ms)
                    dur_samples = int(self.sr * (line_span_ms / 1000.0))
                    t = np.linspace(0, line_span_ms / 1000.0, dur_samples, endpoint=False, dtype=np.float32)
                    sig = (0.25 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
                    raw_t = np.column_stack([sig, sig])

                tw = getattr(track, "words", None) or []
                t_offset_ms = int(getattr(track, "time_offset_ms", 0) or getattr(track, "offset_ms", 0) or 0)
                t_base = line.start_ms + t_offset_ms
                if len(tw) == len(words):
                    if tw[0].start_ms < t_base or (tw[0].start_ms - t_base) > 1200:
                        first_rel_ref = max(0, min(500, (words[0].start_ms - line.start_ms) if words else 80))
                        t_base = tw[0].start_ms - first_rel_ref
                    rel_s_ms = 0 if idx_a == 0 else max(0, tw[idx_a].start_ms - t_base)
                    t_dur_ms = int((raw_t.shape[0] / float(self.sr)) * 1000.0)
                    rel_e_ms = t_dur_ms if idx_b >= len(words) - 1 else min(t_dur_ms, max(rel_s_ms + 20, tw[idx_b].end_ms - t_base))
                else:
                    rel_s_ms = 0 if idx_a == 0 else max(0, cut_start_ms - t_base)
                    t_dur_ms = int((raw_t.shape[0] / float(self.sr)) * 1000.0)
                    rel_e_ms = t_dur_ms if idx_b >= len(words) - 1 else min(t_dur_ms, max(rel_s_ms + 20, cut_end_ms - t_base))

                processed_t = _apply_envelope_to_buffer(raw_t, rel_s_ms, rel_e_ms)
                dest_track_path = audio_dir / f"take_{line.id}_{track.id}_clipgain_{ts_ms + ti}.wav"
                sf.write(str(dest_track_path), processed_t, self.sr)
                if getattr(project, "id", "") not in ("demo", "proj-echosphere-demo"):
                    mirror_dir = self.base_dir / "assets" / "elevenlabs_cache" / "takes"
                    mirror_dir.mkdir(parents=True, exist_ok=True)
                    sf.write(str(mirror_dir / dest_track_path.name), processed_t, self.sr)
                self._wav_ram_cache[str(dest_track_path)] = processed_t
                track.audio_file_path = str(dest_track_path)
                track.audio_path = str(dest_track_path)
                track.cache_hash = None
                modified_tracks += 1
                if primary_dest_path is None or track.id == line.active_track_id:
                    primary_dest_path = dest_track_path

            if primary_dest_path is not None:
                line.audio_path = str(primary_dest_path)
                line.cache_hash = None
        else:
            raw_v = self._load_wav_cached(line.audio_path or "")
            if raw_v is None:
                line_span_ms = max(200, line.end_ms - line.start_ms)
                dur_samples = int(self.sr * (line_span_ms / 1000.0))
                t = np.linspace(0, line_span_ms / 1000.0, dur_samples, endpoint=False, dtype=np.float32)
                sig = (0.25 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
                raw_v = np.column_stack([sig, sig])
            v_dur_ms = int((raw_v.shape[0] / float(self.sr)) * 1000.0)
            rel_s_ms = 0 if idx_a == 0 else max(0, cut_start_ms - line.start_ms)
            rel_e_ms = v_dur_ms if idx_b >= len(words) - 1 else min(v_dur_ms, max(rel_s_ms + 20, cut_end_ms - line.start_ms))
            processed_v = _apply_envelope_to_buffer(raw_v, rel_s_ms, rel_e_ms)
            dest_path = audio_dir / f"take_{line.id}_clipgain_{ts_ms}.wav"
            sf.write(str(dest_path), processed_v, self.sr)
            self._wav_ram_cache[str(dest_path)] = processed_v
            line.audio_path = str(dest_path)
            line.cache_hash = None
            modified_tracks = 1

        self.invalidate_mix_cache()
        sel_text = " ".join(w.text for w in words[idx_a : idx_b + 1])
        return {
            "ok": True,
            "scope": "WORD_CLIP",
            "line_id": line.id,
            "start_word_id": words[idx_a].id,
            "end_word_id": words[idx_b].id,
            "word_count": idx_b - idx_a + 1,
            "delta_db": clamped_delta_db,
            "modified_tracks": modified_tracks,
            "audio_path": line.audio_path,
            "spoken": f"Clip Gain ({clamped_delta_db:+.1f} dB) aplicado nas palavras '{sel_text}'.",
        }

    # ------------------------------------------------------------------
    # Alinhamento de Coro Multi-Personagem (Técnica 1: Frases | Técnica 3: Sub-blocos curtos)
    # ------------------------------------------------------------------
    def _find_quiet_zero_crossing(self, sig: np.ndarray, min_ms: float, max_ms: float) -> int:
        n = sig.shape[0]
        if n <= 2:
            return 0
        a = max(0, min(n - 1, int(self.sr * min_ms / 1000.0)))
        b = max(a + 1, min(n, int(self.sr * max_ms / 1000.0)))
        mono = 0.5 * (sig[a:b, 0] + sig[a:b, 1]) if sig.ndim > 1 else sig[a:b]
        win = max(16, int(self.sr * 0.008))
        if mono.shape[0] > win * 2:
            energy = np.convolve(mono * mono, np.ones(win, dtype=np.float32) / win, mode="valid")
            best_local = int(np.argmin(energy)) + win // 2
            cand = a + best_local
        else:
            cand = (a + b) // 2
        return max(0, min(n, self.dsp.find_nearest_zero_crossing(sig, cand, search_window_ms=8)))

    @staticmethod
    def _apply_fade_edges_stereo(seg: np.ndarray, sr: int, fade_ms: float = 6.0) -> np.ndarray:
        n = seg.shape[0]
        f = min(n // 4, max(4, int(sr * fade_ms / 1000.0)))
        if f <= 0:
            return seg
        out = seg.copy()
        ramp = np.linspace(0.0, 1.0, f, dtype=np.float32)[:, None]
        out[:f] *= ramp
        out[-f:] *= ramp[::-1]
        return out

    @staticmethod
    def _build_chorus_word_groups(
        words: List[WordToken], idx_a: int, idx_b: int, technique: str
    ) -> List[Tuple[int, int]]:
        punct_Tuple = (",", ".", "!", "?", ";", ":", "…", "—")
        groups: List[Tuple[int, int]] = []
        g_start = idx_a
        max_len = 10 if technique == "PHRASES" else 3
        for k in range(idx_a, idx_b + 1):
            w_txt = (words[k].text or "").rstrip()
            has_punct = w_txt.endswith(punct_Tuple)
            chunk_len = k - g_start + 1
            if k == idx_b or has_punct or chunk_len >= max_len:
                groups.append((g_start, k))
                g_start = k + 1
        # Evita deixar 1 única palavra isolada no fim em SUBBLOCKS se o grupo anterior não fechou por pontuação
        if (
            technique == "SUBBLOCKS"
            and len(groups) >= 2
            and groups[-1][0] == groups[-1][1]
            and not (words[groups[-2][1]].text or "").rstrip().endswith(punct_Tuple)
            and (groups[-2][1] - groups[-2][0] + 1) <= 3
        ):
            prev_a, _ = groups[-2]
            _, last_b = groups[-1]
            groups[-2] = (prev_a, last_b)
            groups.pop()
        return groups

    def align_multi_track_chorus(
        self,
        project: ProjectModel,
        line_id: str,
        technique: Optional[str] = None,
        direction: int = 1,
        start_word_id: Optional[str] = None,
        end_word_id: Optional[str] = None,
        auto_play: bool = False,
    ) -> Dict[str, Any]:
        """
        Alinha fisicamente os timestamps e arquivos de áudio das faixas de uma fala coletiva
        (2 ou mais personagens ativos), alternando entre:
        - PHRASES (Técnica 1: Alinhamento por Frases/Pontuação — ajuste de pausas em zero-crossing)
        - SUBBLOCKS (Técnica 3: Alinhamento por Sub-blocos Curtos de 2 a 3 palavras)
        - ORIGINAL (Restaura os takes originais sem alinhamento de coro)
        Funciona tanto na fala inteira quanto apenas no trecho de palavras selecionado.
        """
        scene, line = self.find_line_by_id(project, line_id)
        if not line:
            return {"ok": False, "spoken": "Fala não encontrada para alinhar."}

        enabled_tracks = [
            t
            for t in (getattr(line, "voice_tracks", None) or [])
            if t.enabled and (t.audio_file_path or getattr(t, "audio_path", None))
        ]
        if len(enabled_tracks) < 2:
            return {
                "ok": False,
                "line_id": line.id,
                "spoken": "Esta fala possui apenas 1 faixa de voz ativa. O alinhamento de coro requer 2 ou mais personagens com voz gerada.",
            }

        words = list(line.words or [])
        if not words:
            return {"ok": False, "line_id": line.id, "spoken": "Fala sem palavras alinhadas."}

        # Resolve intervalo de palavras (seleção vs fala inteira)
        idx_map = {w.id: idx for idx, w in enumerate(words)}
        if start_word_id and end_word_id and start_word_id in idx_map and end_word_id in idx_map:
            idx_a, idx_b = idx_map[start_word_id], idx_map[end_word_id]
            if idx_a > idx_b:
                idx_a, idx_b = idx_b, idx_a
        else:
            idx_a, idx_b = 0, len(words) - 1

        is_full_line = idx_a == 0 and idx_b == len(words) - 1

        # Resolve técnica: se não foi passada explicitamente, alterna entre PHRASES (Técnica 1) e SUBBLOCKS (Técnica 3)
        req_tech = (technique or "").strip().upper()
        if req_tech in ("PHRASES", "SUBBLOCKS", "ORIGINAL"):
            resolved_tech = req_tech
        else:
            curr_mode = (getattr(line, "chorus_alignment_mode", None) or "").upper()
            cycle = ["PHRASES", "SUBBLOCKS"]
            if curr_mode in cycle:
                c_idx = cycle.index(curr_mode)
                resolved_tech = cycle[(c_idx + (1 if direction >= 0 else -1)) % len(cycle)]
            else:
                resolved_tech = "PHRASES"

        audio_dir = self.base_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        old_end_ms = line.end_ms

        # Garante backup das faixas originais antes do primeiro alinhamento
        for trk in enabled_tracks:
            cur_p = trk.audio_file_path or getattr(trk, "audio_path", None) or ""
            if not trk.unaligned_audio_path or not Path(trk.unaligned_audio_path).exists():
                if cur_p and Path(cur_p).exists():
                    trk.unaligned_audio_path = str(cur_p)
                    trk.unaligned_words = [w.model_copy(deep=True) for w in (trk.words or words)]
                    trk.unaligned_duration_ms = int(trk.duration_ms or (line.end_ms - line.start_ms))

        # Modo ORIGINAL: restaura os takes originais não alinhados
        if resolved_tech == "ORIGINAL":
            for trk in enabled_tracks:
                if trk.unaligned_audio_path and Path(trk.unaligned_audio_path).exists():
                    trk.audio_file_path = trk.unaligned_audio_path
                    trk.audio_path = trk.unaligned_audio_path
                    if trk.unaligned_words:
                        t_base = line.start_ms + int(getattr(trk, "time_offset_ms", 0) or 0)
                        u_words = [w.model_copy(deep=True) for w in trk.unaligned_words]
                        first_rel_ref = max(0, min(500, (words[0].start_ms - line.start_ms) if words else 80))
                        if u_words and (u_words[0].start_ms < t_base or (u_words[0].start_ms - t_base) > 1200):
                            shift_u = (t_base + first_rel_ref) - u_words[0].start_ms
                            for uw in u_words:
                                uw.start_ms = max(t_base, uw.start_ms + shift_u)
                                uw.end_ms = max(uw.start_ms + 40, uw.end_ms + shift_u)
                        trk.words = u_words
                    if trk.unaligned_duration_ms > 0:
                        trk.duration_ms = trk.unaligned_duration_ms
            active_trk = line.get_active_track() or enabled_tracks[0]
            if active_trk and active_trk.words:
                line.words = [w.model_copy(deep=True) for w in active_trk.words]
                line.audio_path = active_trk.audio_file_path
            max_dur = max((int(t.duration_ms or 0) for t in enabled_tracks), default=line.end_ms - line.start_ms)
            line.end_ms = max(line.start_ms + 200, line.start_ms + max_dur)
            line.chorus_alignment_mode = None
            delta_line = line.end_ms - old_end_ms
            if delta_line != 0:
                self._ripple_subsequent_lines(project, line.id, delta_line)
            self.invalidate_mix_cache()
            if auto_play:
                self.play_story_from_cursor(
                    project,
                    cursor_ms=line.start_ms,
                    mode="LINE_ONLY",
                    line_id=line.id,
                    word_id=line.words[0].id if line.words else None,
                )
            return {
                "ok": True,
                "line_id": line.id,
                "technique": "ORIGINAL",
                "scope": "FULL_LINE",
                "spoken": f"Alinhamento de coro removido em {line.speaker}: takes originais restaurados.",
            }

        # Carrega áudio fonte e palavras de cada faixa (em fala inteira usa o backup limpo unaligned_*)
        track_raws: List[np.ndarray] = []
        track_words_list: List[List[WordToken]] = []
        valid_tracks: List[VoiceTrack] = []
        for trk in enabled_tracks:
            src_path = (
                trk.unaligned_audio_path
                if (is_full_line and trk.unaligned_audio_path and Path(trk.unaligned_audio_path).exists())
                else (trk.audio_file_path or getattr(trk, "audio_path", None) or "")
            )
            raw_t = self._load_wav_cached(str(src_path))
            if raw_t is None or raw_t.shape[0] == 0:
                continue
            raw_t = np.nan_to_num(np.asarray(raw_t, dtype=np.float32), nan=0.0, posinf=0.98, neginf=-0.98)
            if raw_t.ndim == 1:
                raw_t = np.column_stack([raw_t, raw_t])
            src_w_orig = (
                trk.unaligned_words
                if (is_full_line and trk.unaligned_words and len(trk.unaligned_words) == len(words))
                else (trk.words if (trk.words and len(trk.words) == len(words)) else words)
            )
            src_w = [w.model_copy(deep=True) for w in src_w_orig]
            t_base = line.start_ms + int(getattr(trk, "time_offset_ms", 0) or 0)
            first_rel_ref = max(0, min(500, (words[0].start_ms - line.start_ms) if words else 80))
            if src_w and (src_w[0].start_ms < t_base or (src_w[0].start_ms - t_base) > 1200):
                shift_fix = (t_base + first_rel_ref) - src_w[0].start_ms
                for w in src_w:
                    w.start_ms = max(t_base, w.start_ms + shift_fix)
                    w.end_ms = max(w.start_ms + 40, w.end_ms + shift_fix)
            valid_tracks.append(trk)
            track_raws.append(raw_t)
            track_words_list.append(src_w)

        if len(valid_tracks) < 2:
            return {"ok": False, "line_id": line.id, "spoken": "Não há áudios suficientes nas faixas para alinhar."}

        n_tracks = len(valid_tracks)
        groups = self._build_chorus_word_groups(words, idx_a, idx_b, resolved_tech)
        n_groups = len(groups)
        s0 = line.start_ms

        # Fronteiras de corte antes de idx_a, entre os subgrupos e depois de idx_b em cada faixa
        split_samps = [[0] * (n_groups + 1) for _ in range(n_tracks)]
        for ti in range(n_tracks):
            sig = track_raws[ti]
            tw = track_words_list[ti]
            if idx_a == 0:
                split_samps[ti][0] = 0
            else:
                prev_e_ms = max(0, tw[idx_a - 1].end_ms - s0)
                curr_s_ms = max(0, tw[idx_a].start_ms - s0)
                s_min = max(0.0, min(float(prev_e_ms), float(curr_s_ms) - 100.0))
                s_max = max(s_min + 10.0, float(curr_s_ms) - 10.0)
                split_samps[ti][0] = self._find_quiet_zero_crossing(sig, s_min, s_max)

            if idx_b >= len(words) - 1:
                split_samps[ti][n_groups] = sig.shape[0]
            else:
                prev_e_ms = max(0, tw[idx_b].end_ms - s0)
                curr_s_ms = max(0, tw[idx_b + 1].start_ms - s0)
                s_min = max(0.0, min(float(prev_e_ms), float(curr_s_ms) - 100.0))
                s_max = max(s_min + 10.0, float(curr_s_ms) - 10.0)
                split_samps[ti][n_groups] = self._find_quiet_zero_crossing(sig, s_min, s_max)

            for gi in range(1, n_groups):
                prev_e_ms = max(0, tw[groups[gi - 1][1]].end_ms - s0)
                curr_s_ms = max(0, tw[groups[gi][0]].start_ms - s0)
                s_min = max(0.0, min(float(prev_e_ms), float(curr_s_ms) - 100.0))
                s_max = max(s_min + 10.0, float(curr_s_ms) - 10.0)
                split_samps[ti][gi] = max(
                    split_samps[ti][gi - 1] + 1,
                    min(split_samps[ti][n_groups], self._find_quiet_zero_crossing(sig, s_min, s_max)),
                )

        # Extrai segmentos e calcula ataques fonéticos (onset_samps) de cada grupo
        seg_list: List[List[np.ndarray]] = [[np.zeros((0, 2), dtype=np.float32)] * n_groups for _ in range(n_tracks)]
        onset_samps = [[0] * n_groups for _ in range(n_tracks)]
        for gi, (g_a, _g_b) in enumerate(groups):
            for ti in range(n_tracks):
                sig = track_raws[ti]
                tw = track_words_list[ti]
                sa = split_samps[ti][gi]
                sb = max(sa + 1, split_samps[ti][gi + 1])
                seg = self._apply_fade_edges_stereo(sig[sa:sb, :2], self.sr, fade_ms=6.0)
                seg_list[ti][gi] = seg
                w_start_samp = int(self.sr * max(0, tw[g_a].start_ms - s0) / 1000.0)
                onset_samps[ti][gi] = max(0, min(seg.shape[0] // 2, w_start_samp - sa))

        # Calcula posições sincronizadas de ataque fonético (em samples relativos ao início da fala)
        first_onset_samp = int(
            np.max([split_samps[ti][0] + onset_samps[ti][0] for ti in range(n_tracks)])
        )
        group_onset_positions: List[int] = []
        cursor_onset_samp = first_onset_samp
        for gi in range(n_groups):
            group_onset_positions.append(cursor_onset_samp)
            post_lengths = [seg_list[ti][gi].shape[0] - onset_samps[ti][gi] for ti in range(n_tracks)]
            step_samp = int(np.percentile(post_lengths, 80)) + int(self.sr * 0.045)
            if gi + 1 < n_groups:
                next_max_lead = int(np.max([onset_samps[ti][gi + 1] for ti in range(n_tracks)]))
                cursor_onset_samp += max(step_samp, next_max_lead + int(self.sr * 0.02))

        # Fim comum do bloco alinhado
        aligned_region_end_samp = max(
            group_onset_positions[gi] - onset_samps[ti][gi] + seg_list[ti][gi].shape[0]
            for gi in range(n_groups)
            for ti in range(n_tracks)
        )

        ts_ms = int(time.time() * 1000)
        new_canonical_words = [w.model_copy(deep=True) for w in words]

        # Reconstrói o WAV individual e os WordTokens de cada faixa
        for ti, trk in enumerate(valid_tracks):
            sig = track_raws[ti]
            tw = [w.model_copy(deep=True) for w in track_words_list[ti]]
            pre_sig = sig[: split_samps[ti][0], :2]
            post_sig = sig[split_samps[ti][n_groups] :, :2]
            out_len = max(aligned_region_end_samp, pre_sig.shape[0]) + post_sig.shape[0]
            out_buf = np.zeros((out_len, 2), dtype=np.float32)

            if pre_sig.shape[0] > 0:
                out_buf[: pre_sig.shape[0]] += self._apply_fade_edges_stereo(pre_sig, self.sr, fade_ms=4.0)

            for gi, (g_a, g_b) in enumerate(groups):
                g_onset = group_onset_positions[gi]
                seg = seg_list[ti][gi]
                start_p = max(0, g_onset - onset_samps[ti][gi])
                out_buf[start_p : start_p + seg.shape[0]] += seg

                new_wa_rel_ms = int(round(g_onset * 1000.0 / self.sr))
                orig_wa_rel_ms = max(0, tw[g_a].start_ms - s0)
                shift_g_ms = new_wa_rel_ms - orig_wa_rel_ms
                for w_idx in range(g_a, g_b + 1):
                    tw[w_idx].start_ms = max(s0, tw[w_idx].start_ms + shift_g_ms)
                    tw[w_idx].end_ms = max(tw[w_idx].start_ms + 40, tw[w_idx].end_ms + shift_g_ms)

            if post_sig.shape[0] > 0:
                out_buf[aligned_region_end_samp : aligned_region_end_samp + post_sig.shape[0]] += (
                    self._apply_fade_edges_stereo(post_sig, self.sr, fade_ms=6.0)
                )
                old_post_start_ms = int(round(split_samps[ti][n_groups] * 1000.0 / self.sr))
                new_post_start_ms = int(round(aligned_region_end_samp * 1000.0 / self.sr))
                post_delta_ms = new_post_start_ms - old_post_start_ms
                for w_idx in range(idx_b + 1, len(tw)):
                    tw[w_idx].start_ms = max(s0, tw[w_idx].start_ms + post_delta_ms)
                    tw[w_idx].end_ms = max(tw[w_idx].start_ms + 40, tw[w_idx].end_ms + post_delta_ms)

            # Garante monotonicidade estrita dos tokens da faixa
            prev_e = s0
            for w_tok in tw:
                if w_tok.start_ms < prev_e:
                    w_tok.start_ms = prev_e
                if w_tok.end_ms <= w_tok.start_ms:
                    w_tok.end_ms = w_tok.start_ms + 40
                prev_e = w_tok.end_ms

            out_buf = np.clip(np.nan_to_num(out_buf, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98).astype(
                np.float32
            )
            dest_path = audio_dir / f"take_{line.id}_{trk.id}_aligned_{ts_ms + ti}.wav"
            sf.write(str(dest_path), out_buf, self.sr, subtype="FLOAT")
            if getattr(project, "id", "") not in ("demo", "proj-echosphere-demo"):
                mirror_dir = self.base_dir / "assets" / "elevenlabs_cache" / "takes"
                mirror_dir.mkdir(parents=True, exist_ok=True)
                sf.write(str(mirror_dir / dest_path.name), out_buf, self.sr, subtype="FLOAT")
            self._wav_ram_cache[str(dest_path)] = out_buf

            trk.audio_file_path = str(dest_path)
            trk.audio_path = str(dest_path)
            trk.cache_hash = None
            trk.duration_ms = int(round(out_buf.shape[0] * 1000.0 / self.sr))
            trk.words = tw

        # Atualiza line.words com a média sincronizada dos timestamps das faixas alinhadas
        for w_idx in range(len(new_canonical_words)):
            avg_s = int(round(np.median([t.words[w_idx].start_ms for t in valid_tracks])))
            avg_e = int(round(np.median([t.words[w_idx].end_ms for t in valid_tracks])))
            new_canonical_words[w_idx].start_ms = max(s0, avg_s)
            new_canonical_words[w_idx].end_ms = max(new_canonical_words[w_idx].start_ms + 40, avg_e)

        line.words = new_canonical_words
        active_trk = line.get_active_track() or valid_tracks[0]
        if active_trk:
            line.audio_path = active_trk.audio_file_path
            line.cache_hash = None
        max_dur_ms = max((int(t.duration_ms or 0) for t in valid_tracks), default=line.end_ms - line.start_ms)
        line.end_ms = max(line.start_ms + 200, line.start_ms + max_dur_ms)
        line.chorus_alignment_mode = resolved_tech
        line.generation_source = f"CHORUS_ALIGN_{resolved_tech}"

        delta_line_ms = line.end_ms - old_end_ms
        if delta_line_ms != 0:
            self._ripple_subsequent_lines(project, line.id, delta_line_ms)

        self.invalidate_mix_cache()

        tech_label = (
            "Técnica 1 (Alinhamento por Frases)"
            if resolved_tech == "PHRASES"
            else "Técnica 3 (Sub-blocos curtos de 2 a 3 palavras)"
        )
        scope_label = (
            f'trecho "{words[idx_a].text} ... {words[idx_b].text}" ({idx_b - idx_a + 1} palavras)'
            if not is_full_line
            else f"fala inteira ({len(words)} palavras, {n_groups} blocos)"
        )
        spoken = f"Coro alinhado com {tech_label} no {scope_label} para {n_tracks} vozes."

        play_start_ms = line.start_ms if idx_a == 0 else line.words[idx_a].start_ms
        play_dur_ms = None if is_full_line else max(100, line.words[idx_b].end_ms - play_start_ms)
        if auto_play:
            self.play_story_from_cursor(
                project,
                cursor_ms=play_start_ms,
                duration_ms=play_dur_ms,
                mode="LINE_ONLY",
                line_id=line.id,
                word_id=line.words[idx_a].id,
            )

        return {
            "ok": True,
            "line_id": line.id,
            "technique": resolved_tech,
            "technique_label": tech_label,
            "scope": "FULL_LINE" if is_full_line else "SELECTION",
            "start_word_index": idx_a,
            "end_word_index": idx_b,
            "group_count": n_groups,
            "track_count": n_tracks,
            "play_start_ms": play_start_ms,
            "play_duration_ms": play_dur_ms or (line.end_ms - line.start_ms),
            "spoken": spoken,
        }
