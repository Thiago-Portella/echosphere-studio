# Role: service
from __future__ import annotations

from fractions import Fraction
import json
import math
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import soundfile as sf
from scipy import signal

from backend.engine.biquad_envelope_dsp import apply_dynamic_pan_trajectory
from backend.engine.chorus_alignment_policy import (
    find_phrase_valley_cut_sample,
    warp_phrase_by_internal_subblocks,
    wsola_time_scale_stereo,
)
from backend.engine.chorus_grouping_policy import (
    build_chorus_word_groups,
    detect_segment_acoustic_onset_samp,
    has_clear_acoustic_valley_across_tracks,
)
from backend.engine.dialogue_hygiene_policy import apply_realtime_dialogue_hygiene, resolve_effective_hygiene_mode
from backend.engine.dsp_analyzer import DspAnalyzer
from backend.engine.elastic_automation_policy import apply_elastic_automation_to_signal, resolve_event_keyframes_ms
from backend.engine.loop_crossfade_policy import render_seamless_loop, resolve_same_layer_auto_crossfade_end_ms
from backend.engine.lru_wav_cache import LruWavCache
from backend.engine.mix_anomaly_inspector_policy import apply_master_bus_stage
from backend.engine.room_tone_policy import extract_room_tone_footprint, generate_room_tone_fill, should_apply_room_tone
from backend.engine.scene_bus_render_service import (
    compute_event_head_clip_ms,
    compute_stem_pan_weights,
    ensure_stereo_f32,
    process_voice_unit_signal,
    render_scene_event_audio,
    render_single_scene_buses,
    resolve_hierarchical_voice_params,
)
from backend.engine.scene_convolution_policy import (
    apply_distance_air_absorption,
    apply_scene_ir_convolution,
    build_synthetic_scene_ir,
    compute_distance_acoustic_send,
    resolve_chain_distance_pct,
)
from backend.engine.scene_mix_cache import SceneMixCache
from backend.engine.sfx_surgical_dsp_policy import apply_surgical_sfx_transform, build_sfx_sidechain_duck_envelope
from backend.engine.spatial_painter import SpatialPainter
from backend.engine.spatial_stack_policy import (
    filter_cast_chain_for_line,
    resolve_chorus_track_pan,
    resolve_effective_spatial_preset,
)
from backend.engine.vst_host import VstHostEngine
from backend.models.project import (
    AcousticEventType, AnchoredEvent, DialogueLine, ProjectModel, Scene, SpatialPreset, StemLayer, VoiceTrack, WordToken,
)

try:
    import sounddevice as sd

    HAS_SOUNDDEVICE = True
except Exception:
    HAS_SOUNDDEVICE = False


class AudioEngine:
    """Motor de Áudio Elástico com Ripple, Pin-to-Word, Higiene Vocal e Automação por Palavra."""

    MIN_GAIN_DB: float = -60.0
    MAX_GAIN_DB: float = 24.0

    def __init__(self, base_dir: Path, sample_rate: int = 44100) -> None:
        self.base_dir, self.sr = base_dir, sample_rate
        self.dsp = DspAnalyzer(sample_rate=sample_rate)
        self.painter = SpatialPainter(sample_rate=sample_rate)
        self.vst_host = VstHostEngine(sample_rate=sample_rate)
        self.exports_dir = base_dir / "exports"
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        self._wav_ram_cache = LruWavCache(target_sr=sample_rate)
        self._scene_mix_cache = SceneMixCache()
        self._cached_mix_master = self._cached_voice_bus = self._cached_bg_bus = self._cached_report = None
        self._mix_dirty: bool = True
        self._cached_mix_project_id: Optional[str] = None
        self._pb_lock = threading.Lock()
        self._stream_init_lock = threading.RLock()
        self._render_lock = threading.RLock()
        self._stream_sr: int = int(sample_rate)
        self._pb_buffer: Optional[np.ndarray] = None
        self._pb_pos: int = 0
        self._pb_abs_start_ms: Optional[int] = None
        self._pb_loop: bool = False
        self._pb_context: Optional[Dict[str, Any]] = None
        self._stream: Optional[Any] = None
        self.split_monitoring_enabled: bool = False
        self.main_output_device_id: Optional[int] = None
        self.monitor_output_device_id: Optional[int] = None
        self._monitor_stream = self._monitor_buffer = None
        self._monitor_pos: int = 0
        self.is_recording = self.is_overdub = False
        self.monitor_existing = True
        self.recording_as_layer = False
        self.recording_label = self.recording_speaker = self.recording_line_id = self.recording_scene_id = None
        self._recording_stream = None
        self._recording_frames: List[np.ndarray] = []
        self._recording_lock = threading.Lock()
        self._recording_start_time: float = 0.0
        self._last_overdub_monitor_buffer: Optional[np.ndarray] = None
        self._init_persistent_stream()

    def _query_device_default_sr(self, device_id: Optional[int]) -> Optional[int]:
        if not HAS_SOUNDDEVICE:
            return None
        try:
            info = sd.query_devices(device_id, "output") if device_id is not None else sd.query_devices(kind="output")
            if isinstance(info, dict) and info.get("default_samplerate"):
                return int(round(float(info["default_samplerate"])))
        except Exception as _exc:
            _ = _exc
        return None

    def _init_persistent_stream(self) -> None:
        if not HAS_SOUNDDEVICE or getattr(self, "_headless_test_stream_disabled", False) or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        with self._stream_init_lock:
            for s_attr in ("_stream", "_monitor_stream"):
                st = getattr(self, s_attr, None)
                if st is not None:
                    try:
                        st.stop(); st.close()
                    except Exception as _exc:
                        _ = _exc
                    setattr(self, s_attr, None)

            def _callback(outdata: np.ndarray, frames: int, _time: Any, _status: Any) -> None:
                with self._pb_lock:
                    if self._pb_buffer is None:
                        outdata.fill(0.0)
                        return
                    buf_len = self._pb_buffer.shape[0]
                    if self._pb_loop and buf_len > 0:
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

            dev_sr = self._query_device_default_sr(self.main_output_device_id)
            sr_candidates = list(dict.fromkeys(s for s in (self.sr, dev_sr, 48000, 44100) if s and s > 0))
            for cand_sr in sr_candidates:
                try:
                    stream_kwargs: Dict[str, Any] = {
                        "samplerate": cand_sr, "channels": 2, "dtype": "float32", "blocksize": 512, "callback": _callback,
                    }
                    if self.main_output_device_id is not None:
                        stream_kwargs["device"] = self.main_output_device_id
                    self._stream = sd.OutputStream(**stream_kwargs)
                    self._stream.start()
                    self._stream_sr = int(cand_sr)
                    cur_def = sd.default.device
                    self._opened_default_out_dev = cur_def[1] if isinstance(cur_def, (list, tuple)) and len(cur_def) > 1 else None
                    break
                except Exception:
                    self._stream = None

            if (
                self.split_monitoring_enabled
                and self.monitor_output_device_id is not None
                and self.monitor_output_device_id != self.main_output_device_id
            ):
                def _monitor_callback(outdata: np.ndarray, frames: int, _time: Any, _status: Any) -> None:
                    with self._pb_lock:
                        if self._monitor_buffer is None or self._monitor_buffer.shape[0] == 0:
                            outdata.fill(0.0)
                            return
                        written = 0
                        while written < frames:
                            rem = self._monitor_buffer.shape[0] - self._monitor_pos
                            if rem <= 0:
                                if self._pb_loop and self._monitor_buffer.shape[0] > 0:
                                    self._monitor_pos = 0
                                    rem = self._monitor_buffer.shape[0]
                                else:
                                    self._monitor_buffer = None
                                    self._monitor_pos = 0
                                    outdata[written:].fill(0.0)
                                    return
                            chunk = min(frames - written, rem)
                            outdata[written : written + chunk] = self._monitor_buffer[self._monitor_pos : self._monitor_pos + chunk]
                            self._monitor_pos += chunk
                            written += chunk

                mon_sr = self._query_device_default_sr(self.monitor_output_device_id)
                mon_cands = list(dict.fromkeys(s for s in (self._stream_sr, self.sr, mon_sr, 48000, 44100) if s and s > 0))
                for cand_sr in mon_cands:
                    try:
                        self._monitor_stream = sd.OutputStream(
                            device=self.monitor_output_device_id, samplerate=cand_sr, channels=2,
                            dtype="float32", blocksize=512, callback=_monitor_callback,
                        )
                        self._monitor_stream.start()
                        break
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
                    except Exception as _exc:
                        _ = _exc; continue
            except Exception as _exc:
                _ = _exc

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

        output_devices: List[Dict[str, Any]] = []
        raw_outputs = [
            d
            for d in devices
            if int(d.get("max_output_channels", 0)) > 0
            and not str(d.get("name", "")).strip().startswith("@System")
            and "mapeador de som" not in str(d.get("name", "")).lower()
            and "driver de som prim" not in str(d.get("name", "")).lower()
            and "sound mapper" not in str(d.get("name", "")).lower()
            and "primary sound driver" not in str(d.get("name", "")).lower()
        ]
        # Prefere nomes completos (WASAPI / DirectSound) sobre nomes truncados em 31 caracteres do MME
        sorted_candidates = sorted(
            raw_outputs,
            key=lambda x: (-len(str(x.get("name", "")).strip()), int(x.get("id", 0))),
        )
        seen_names: List[str] = []
        for cand in sorted_candidates:
            nm = " ".join(str(cand.get("name", "")).split()).strip()
            if not nm:
                continue
            nm_low = nm.lower()
            # Ignora se já vimos o mesmo nome completo ou se este for apenas prefixo truncado (MME 31 chars) de um já visto
            if any(
                existing == nm_low or (len(nm_low) >= 28 and existing.startswith(nm_low))
                for existing in seen_names
            ):
                continue
            seen_names.append(nm_low)
            output_devices.append({**cand, "name": nm})

        output_devices.sort(key=lambda x: int(x.get("id", 0)))
        if not output_devices:
            output_devices = [d for d in devices if int(d.get("max_output_channels", 0)) > 0] or list(devices)

        return {
            "devices": devices,
            "output_devices": output_devices,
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
        with self._stream_init_lock:
            for attr in ("_stream", "_monitor_stream", "_recording_stream"):
                st = getattr(self, attr, None)
                if st is not None:
                    try:
                        st.stop(); st.close()
                    except Exception as _exc:
                        _ = _exc
                    setattr(self, attr, None)

    def invalidate_mix_cache(self) -> None:
        self._mix_dirty = True; self._scene_mix_cache.clear()

    def _load_wav_cached(self, path_str: str) -> Optional[np.ndarray]:
        if not path_str:
            return None
        cached = self._wav_ram_cache.get(path_str)
        if cached is not None:
            return ensure_stereo_f32(cached)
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
        canonical_key = str(p.resolve())
        cached = self._wav_ram_cache.get(canonical_key)
        if cached is not None:
            return ensure_stereo_f32(cached)
        stereo = self._wav_ram_cache.load(canonical_key)
        return ensure_stereo_f32(stereo) if stereo is not None else None

    def _invalidate_wav_cache(self, path_str: Optional[str]) -> None:
        if not path_str:
            return
        try:
            p = Path(path_str)
            if not p.is_absolute():
                p = self.base_dir / p
            resolved = str(p.resolve())
            self._wav_ram_cache.pop(resolved, None)
            self._wav_ram_cache.pop(path_str, None)
        except Exception:
            self._wav_ram_cache.pop(path_str, None)

    def find_word_by_id(self, project: ProjectModel, word_id: Optional[str]) -> Tuple[Optional[Scene], Optional[DialogueLine], Optional[WordToken]]:
        if not word_id:
            return None, None, None
        for act in project.acts:
            for scene in act.scenes:
                for line in scene.lines:
                    for word in line.words:
                        if word.id == word_id: return scene, line, word
        return None, None, None

    def find_line_by_id(self, project: ProjectModel, line_id: Optional[str]) -> Tuple[Optional[Scene], Optional[DialogueLine]]:
        if not line_id:
            return None, None
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id == line_id: return sc, ln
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
                            for uw in getattr(trk, "unaligned_words", []) or []:
                                if id(uw) not in seen_tokens:
                                    uw.start_ms = max(0, uw.start_ms + shift_ms)
                                    uw.end_ms = max(uw.start_ms + 40, uw.end_ms + shift_ms)
                                    seen_tokens.add(id(uw))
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
                        for w_collection in (getattr(trk, "words", None) or [], getattr(trk, "unaligned_words", None) or []):
                            if w_collection:
                                t_off = int(getattr(trk, "time_offset_ms", 0) or 0)
                                t_base = line.start_ms + t_off
                                first_rel_ref = max(0, min(500, (line.words[0].start_ms - line.start_ms) if line.words else 80))
                                if w_collection[0].start_ms < t_base or (w_collection[0].start_ms - t_base) > 1200:
                                    fix_shift = (t_base + first_rel_ref) - w_collection[0].start_ms
                                    for tw in w_collection:
                                        tw.start_ms = max(t_base, tw.start_ms + fix_shift)
                                        tw.end_ms = max(tw.start_ms + 40, tw.end_ms + fix_shift)
                    if max_track_samples > 0:
                        real_dur_ms = max(200, int((max_track_samples / float(self.sr)) * 1000.0))
                        line.end_ms = line.start_ms + real_dur_ms
                        if line.words:
                            max_w_end = max(w.end_ms for w in line.words)
                            min_w_start = min(w.start_ms for w in line.words)
                            # Se apenas a última palavra passar levemente de line.end_ms (<= 300ms), faz clamp sem destruir o offset inicial
                            if min_w_start >= line.start_ms and max_w_end <= line.end_ms + 300:
                                for w in line.words:
                                    w.start_ms = min(line.end_ms - 40, max(line.start_ms, w.start_ms))
                                    w.end_ms = min(line.end_ms, max(w.start_ms + 40, w.end_ms))
                            elif max_w_end > line.end_ms or min_w_start < line.start_ms:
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

    def _resolve_event_raw_start_ms(self, project: ProjectModel, event: AnchoredEvent) -> Tuple[Optional[Scene], int]:
        if event.anchor_word_id:
            sc, _, word = self.find_word_by_id(project, event.anchor_word_id)
            if word:
                eff_sync = event.sync_point_ms if (event.layer == StemLayer.SFX and int(event.offset_ms or 0) == 0) else 0
                return sc, max(0, word.start_ms - eff_sync + int(event.offset_ms or 0))
        for act in project.acts:
            for sc in act.scenes:
                if sc.id == event.scene_id or (not event.scene_id and any(ev.id == event.id for ev in (getattr(sc, "scene_events", None) or []))):
                    base = sc.lines[0].start_ms if sc.lines else 0
                    return sc, max(0, base + int(event.offset_ms or 0))
        return None, max(0, int(event.offset_ms or 0))

    def resolve_event_timeline_window(self, project: ProjectModel, event: AnchoredEvent) -> Tuple[int, int]:
        """Calcula início e fim real em ms de um evento ancorado (com intro/outro, saída ou crossfade)."""
        end_target = getattr(event, "end_anchor_word_id", None)
        end_line_target = getattr(event, "end_line_id", None)
        eff_end = None
        if end_target:
            _, end_line, end_word = self.find_word_by_id(project, end_target)
            if end_word:
                eff_end = end_word.end_ms
            elif end_line:
                eff_end = end_line.end_ms
            else:
                _, end_line = self.find_line_by_id(project, end_target)
                if end_line:
                    eff_end = end_line.end_ms
        if eff_end is None and end_line_target:
            _, end_line = self.find_line_by_id(project, end_line_target)
            if end_line:
                eff_end = end_line.end_ms

        sc, raw_start_ms = self._resolve_event_raw_start_ms(project, event)
        is_bg = event.layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)
        intro_pre = max(0, int(getattr(sc, "intro_preroll_ms", 0) or 0)) if (sc is not None and is_bg) else 0
        outro_post = max(0, int(getattr(sc, "outro_postroll_ms", 0) or 0)) if (sc is not None and is_bg) else 0
        start_ms = max(0, raw_start_ms - intro_pre)

        if eff_end is not None:
            return start_ms, max(start_ms + 10, eff_end + outro_post)

        if event.loop_scene and sc is not None and is_bg:
            win_rows = [
                (ev.id, ev.layer.value, self._resolve_event_raw_start_ms(project, ev)[1], 1 if ev.muted else 0, getattr(ev, "end_anchor_word_id", None), str(getattr(ev, "entry_mode", "RIPPLE")))
                for ev in (getattr(sc, "scene_events", None) or [])
                if ev.id == event.id or getattr(ev, "anchor_word_id", None)
            ]
            auto_end = resolve_same_layer_auto_crossfade_end_ms(win_rows, event.id, getattr(sc, "crossfade_ms", 1200))
            if auto_end is not None:
                return start_ms, max(start_ms + 10, auto_end + outro_post)

        if event.loop_scene and sc and sc.lines:
            scene_end = sc.lines[-1].end_ms
            for act in project.acts:
                for idx, s_item in enumerate(act.scenes):
                    if s_item.id == sc.id and idx + 1 < len(act.scenes):
                        scene_end += getattr(sc, "crossfade_ms", 1200)
            return start_ms, max(start_ms + event.duration_ms, scene_end + outro_post)

        return start_ms, start_ms + int(event.duration_ms) + outro_post

    def _update_tokens_for_cut(
        self,
        words: List[WordToken],
        cut_s_ms: int,
        cut_e_ms: int,
        cut_dur_ms: int,
        line_start_ms: int,
        line_end_ms: int,
        shift_before_ms: int = 0,
        is_sel: bool = True,
        target_wid: Optional[str] = None,
        deleted_ids: Optional[set] = None,
        clone_ids: Optional[set[int]] = None,
    ) -> List[WordToken]:
        kept: List[WordToken] = []
        if not is_sel and target_wid:
            for orig_w in words:
                if orig_w.id == target_wid:
                    if deleted_ids is not None:
                        deleted_ids.add(orig_w.id)
                    continue
                w = orig_w.model_copy() if (clone_ids and id(orig_w) in clone_ids) else orig_w
                if w.start_ms > cut_s_ms:
                    w.start_ms = max(line_start_ms, w.start_ms - cut_dur_ms - shift_before_ms)
                    w.end_ms = max(w.start_ms + 40, w.end_ms - cut_dur_ms - shift_before_ms)
                else:
                    w.start_ms = max(line_start_ms, w.start_ms - shift_before_ms)
                    w.end_ms = max(w.start_ms + 40, w.end_ms - shift_before_ms)
                kept.append(w)
            return kept
        for orig_w in words:
            if orig_w.start_ms >= cut_s_ms and orig_w.end_ms <= cut_e_ms:
                if deleted_ids is not None:
                    deleted_ids.add(orig_w.id)
                continue
            w = orig_w.model_copy() if (clone_ids and id(orig_w) in clone_ids) else orig_w
            if w.start_ms < cut_s_ms < w.end_ms:
                w.end_ms = max(w.start_ms + 40, cut_s_ms) if w.end_ms <= cut_e_ms else max(w.start_ms + 40, w.end_ms - cut_dur_ms)
            elif cut_s_ms <= w.start_ms < cut_e_ms:
                w.start_ms = cut_s_ms
                w.end_ms = max(w.start_ms + 40, w.end_ms - cut_dur_ms)
            elif w.start_ms >= cut_e_ms:
                w.start_ms = max(0, w.start_ms - cut_dur_ms)
                w.end_ms = max(w.start_ms + 40, w.end_ms - cut_dur_ms)
            w.start_ms = max(line_start_ms, min(line_end_ms, w.start_ms - shift_before_ms))
            w.end_ms = max(w.start_ms + 40, min(line_end_ms, w.end_ms - shift_before_ms))
            if w.end_ms > w.start_ms:
                kept.append(w)
        for i in range(len(kept) - 1):
            if kept[i].end_ms > kept[i + 1].start_ms:
                kept[i].end_ms = max(kept[i].start_ms + 20, kept[i + 1].start_ms)
        return kept

    def delete_word_or_selection_with_ripple(
        self,
        project: ProjectModel,
        word_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Corta palavra ou seleção com Zero-Crossing, micro-crossfade de 5ms e Ripple multi-fala/multi-faixa."""
        sel_start = getattr(project, "selection_start_ms", None)
        sel_end = getattr(project, "selection_end_ms", None)
        has_range = sel_start is not None and sel_end is not None and sel_end > sel_start

        if has_range:
            cut_start_ms, cut_end_ms = int(sel_start), int(sel_end)
            intersecting = [
                (sc, ln) for act in project.acts for sc in act.scenes for ln in sc.lines
                if not (ln.end_ms <= cut_start_ms or ln.start_ms >= cut_end_ms)
            ]
            if not intersecting:
                target_scene, target_line = self.find_line_by_id(project, project.selected_line_id)
                if target_line:
                    intersecting = [(target_scene, target_line)]
            if not intersecting:
                return {"ok": False, "spoken": "Nenhuma fala encontrada para corte."}
            scene, line = intersecting[0]
            word = None
            is_selection_cut = True
            removed_text = f"intervalo de {cut_start_ms}ms a {cut_end_ms}ms"
        else:
            target_id = word_id or project.selected_word_id
            scene, line, word = self.find_word_by_id(project, target_id)
            if not line or not word:
                return {"ok": False, "spoken": "Nenhuma palavra ou seleção válida para corte."}
            intersecting = [(scene, line)]
            cut_start_ms, cut_end_ms = word.start_ms, word.end_ms
            removed_text = word.text
            is_selection_cut = False

        if not line:
            return {"ok": False, "spoken": "Nenhuma fala encontrada para corte."}

        audio_dir = self.base_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        timestamp_ms = int(time.time() * 1000)

        def _splice_waveform(raw_w: np.ndarray, rel_s_ms: int, rel_e_ms: int) -> Tuple[np.ndarray, int, int]:
            w_orig_len = raw_w.shape[0]
            zc_s = max(0, min(w_orig_len, self.dsp.find_nearest_zero_crossing(raw_w, int(self.sr * (rel_s_ms / 1000.0)), search_window_ms=15)))
            zc_e = max(zc_s, min(w_orig_len, self.dsp.find_nearest_zero_crossing(raw_w, int(self.sr * (rel_e_ms / 1000.0)), search_window_ms=15)))
            xfade_l = max(8, int(self.sr * 0.005))
            p_cut, post_c = raw_w[:zc_s], raw_w[zc_e:]
            if p_cut.shape[0] >= xfade_l and post_c.shape[0] >= xfade_l:
                f_out = np.linspace(1.0, 0.0, xfade_l, dtype=np.float32)[:, None]
                f_in = np.linspace(0.0, 1.0, xfade_l, dtype=np.float32)[:, None]
                spliced_w = np.vstack([p_cut[:-xfade_l], p_cut[-xfade_l:] * f_out + post_c[:xfade_l] * f_in, post_c[xfade_l:]])
            elif p_cut.shape[0] > 0 and post_c.shape[0] > 0:
                m_l = min(p_cut.shape[0], post_c.shape[0])
                f_out = np.linspace(1.0, 0.0, m_l, dtype=np.float32)[:, None]
                f_in = np.linspace(0.0, 1.0, m_l, dtype=np.float32)[:, None]
                spliced_w = np.vstack([p_cut[:-m_l], p_cut[-m_l:] * f_out + post_c[:m_l] * f_in, post_c[m_l:]])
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
            return spliced_w, max(50, int((w_orig_len / float(self.sr)) * 1000.0)), max(50, int((spliced_w.shape[0] / float(self.sr)) * 1000.0))

        def _synth_fallback(ln_obj: DialogueLine) -> np.ndarray:
            span = max(200, ln_obj.end_ms - ln_obj.start_ms)
            t = np.linspace(0, span / 1000.0, int(self.sr * (span / 1000.0)), endpoint=False, dtype=np.float32)
            s = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
            return np.column_stack([s, s])

        deleted_word_ids: set[str] = set()
        total_ripple_ms = 0
        touched_scenes: List[Tuple[Scene, int]] = []

        for ln_idx, (sc_i, ln_i) in enumerate(intersecting):
            orig_s_ms, orig_e_ms = int(ln_i.start_ms), int(ln_i.end_ms)
            local_s_ms = max(orig_s_ms, cut_start_ms)
            local_e_ms = min(orig_e_ms, cut_end_ms)
            if local_e_ms <= local_s_ms:
                local_s_ms, local_e_ms = cut_start_ms, cut_end_ms
            shift_before = total_ripple_ms if ln_idx > 0 else 0
            line_word_ids = {id(lw) for lw in ln_i.words}
            word_idx_in_line = next((wi for wi, lw in enumerate(ln_i.words) if word is not None and lw.id == word.id), None)

            active_tracks = [t for t in ln_i.voice_tracks if t.enabled] if getattr(ln_i, "voice_tracks", None) else []
            if not active_tracks and getattr(ln_i, "voice_tracks", None):
                active_tracks = [ln_i.get_active_track() or ln_i.voice_tracks[0]]

            if active_tracks:
                primary_dest_path, primary_orig_dur_ms, primary_new_dur_ms = None, max(50, orig_e_ms - orig_s_ms), 50
                for ti, track in enumerate(active_tracks):
                    track_path = track.audio_file_path or getattr(track, "audio_path", None)
                    raw_t = self._load_wav_cached(track_path) if track_path else None
                    if raw_t is None:
                        raw_t = _synth_fallback(ln_i)
                    t_dur_ms = int((raw_t.shape[0] / float(self.sr)) * 1000.0)
                    t_offset_ms = getattr(track, "time_offset_ms", 0) or getattr(track, "offset_ms", 0) or 0
                    tw_list = getattr(track, "words", None) or []
                    t_cut_s_ms, t_cut_e_ms = local_s_ms, local_e_ms
                    t_wid: Optional[str] = word.id if (word and ln_idx == 0) else None
                    if not is_selection_cut and word_idx_in_line is not None and len(tw_list) == len(ln_i.words):
                        tw_match = tw_list[word_idx_in_line]
                        t_cut_s_ms, t_cut_e_ms, t_wid = tw_match.start_ms, tw_match.end_ms, tw_match.id
                    rel_start_ms = max(0, t_cut_s_ms - (orig_s_ms + t_offset_ms))
                    if rel_start_ms >= t_dur_ms:
                        new_d = max(50, t_dur_ms)
                        orig_d = new_d
                        track_cut_ms = 0
                        if shift_before > 0 and tw_list:
                            track.words = self._update_tokens_for_cut(
                                tw_list, t_cut_s_ms, t_cut_e_ms, 0, max(0, orig_s_ms - shift_before),
                                max(0, orig_s_ms - shift_before) + new_d, shift_before, is_selection_cut, t_wid,
                                clone_ids=line_word_ids,
                            )
                    else:
                        rel_end_ms = min(t_dur_ms, max(rel_start_ms + 10, t_cut_e_ms - (orig_s_ms + t_offset_ms)))
                        spliced_t, orig_d, new_d = _splice_waveform(raw_t, rel_start_ms, rel_end_ms)
                        dest_track_path = audio_dir / f"take_{ln_i.id}_{track.id}_{timestamp_ms + ln_idx * 10 + ti}.wav"
                        try:
                            sf.write(str(dest_track_path), spliced_t, self.sr)
                        except Exception as _exc:
                            _ = _exc
                        self._wav_ram_cache[str(dest_track_path)] = spliced_t
                        track.audio_file_path = str(dest_track_path)
                        track.audio_path = str(dest_track_path)
                        track.cache_hash = None
                        track.duration_ms = new_d
                        track_cut_ms = max(0, orig_d - new_d)
                        if tw_list:
                            new_ln_s = max(0, orig_s_ms - shift_before)
                            track.words = self._update_tokens_for_cut(
                                tw_list, t_cut_s_ms, t_cut_e_ms, track_cut_ms, new_ln_s, new_ln_s + new_d,
                                shift_before, is_selection_cut, t_wid, clone_ids=line_word_ids,
                            )
                    is_primary = (track.id == ln_i.active_track_id) or (track == active_tracks[0])
                    if is_primary and primary_dest_path is None:
                        primary_dest_path = track.audio_file_path
                        primary_orig_dur_ms, primary_new_dur_ms = orig_d, new_d
                ln_i.audio_path = str(primary_dest_path)
                ln_i.cache_hash = None
                line_cut_ms = max(20, primary_orig_dur_ms - primary_new_dur_ms)
                ln_i.start_ms = max(0, orig_s_ms - shift_before)
                ln_i.end_ms = ln_i.start_ms + primary_new_dur_ms
            else:
                raw_audio = self._load_wav_cached(ln_i.audio_path) if ln_i.audio_path else None
                if raw_audio is None:
                    raw_audio = _synth_fallback(ln_i)
                rel_start_ms = max(0, local_s_ms - orig_s_ms)
                rel_end_ms = min(int((raw_audio.shape[0] / float(self.sr)) * 1000.0), max(rel_start_ms + 10, local_e_ms - orig_s_ms))
                spliced_audio, orig_dur_ms, new_dur_ms = _splice_waveform(raw_audio, rel_start_ms, rel_end_ms)
                dest_path = audio_dir / f"take_{ln_i.id}_{timestamp_ms + ln_idx}.wav"
                try:
                    sf.write(str(dest_path), spliced_audio, self.sr)
                except Exception as _exc:
                    _ = _exc
                self._wav_ram_cache[str(dest_path)] = spliced_audio
                ln_i.audio_path = str(dest_path)
                ln_i.cache_hash = None
                line_cut_ms = max(20, orig_dur_ms - new_dur_ms)
                ln_i.start_ms = max(0, orig_s_ms - shift_before)
                ln_i.end_ms = ln_i.start_ms + new_dur_ms

            ln_i.words = self._update_tokens_for_cut(
                ln_i.words, local_s_ms, local_e_ms, line_cut_ms, ln_i.start_ms, ln_i.end_ms,
                shift_before, is_selection_cut, word.id if (word and ln_idx == 0) else None, deleted_word_ids,
            )
            ln_i.text = " ".join(w.text for w in ln_i.words)
            if not getattr(ln_i, "voice_tracks", None):
                pass
            else:
                for track in ln_i.voice_tracks:
                    if track.words and track not in active_tracks:
                        track.words = self._update_tokens_for_cut(
                            track.words, local_s_ms, local_e_ms, line_cut_ms, ln_i.start_ms, ln_i.end_ms,
                            shift_before, is_selection_cut, word.id if (word and ln_idx == 0) else None,
                            clone_ids=line_word_ids,
                        )
            total_ripple_ms += line_cut_ms
            if sc_i is not None and not any(s.id == sc_i.id for s, _ in touched_scenes):
                touched_scenes.append((sc_i, local_s_ms))

        # 3. Preserva âncoras de efeitos sonoros nas cenas afetadas
        for sc_ev, ref_s_ms in touched_scenes:
            all_evts = list(getattr(sc_ev, "events", None) or []) + list(getattr(sc_ev, "scene_events", None) or [])
            if deleted_word_ids and all_evts:
                surviving = [w for _, ln_s in intersecting for w in ln_s.words if w.id not in deleted_word_ids]
                for ev in all_evts:
                    if ev.anchor_word_id in deleted_word_ids:
                        ev.anchor_word_id = min(surviving, key=lambda sw: abs(sw.start_ms - ref_s_ms)).id if surviving else None
                    if getattr(ev, "end_anchor_word_id", None) in deleted_word_ids:
                        ev.end_anchor_word_id = min(surviving, key=lambda sw: abs(sw.end_ms - cut_end_ms)).id if surviving else None

        # 4. Desloca falas e palavras subsequentes em toda a história (Ripple Automático)
        touched_ids = {ln.id for _, ln in intersecting}
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id not in touched_ids:
                        if ln.start_ms > cut_start_ms:
                            ln.start_ms = max(0, ln.start_ms - total_ripple_ms)
                        if ln.end_ms > cut_start_ms:
                            ln.end_ms = max(ln.start_ms + 50, ln.end_ms - total_ripple_ms)
                        seen_tokens: set[int] = set()
                        for w in ln.words:
                            if id(w) not in seen_tokens and w.start_ms > cut_start_ms:
                                w.start_ms = max(0, w.start_ms - total_ripple_ms)
                                w.end_ms = max(w.start_ms + 40, w.end_ms - total_ripple_ms)
                                seen_tokens.add(id(w))
                        for trk in getattr(ln, "voice_tracks", []) or []:
                            for tw in getattr(trk, "words", []) or []:
                                if id(tw) not in seen_tokens and tw.start_ms > cut_start_ms:
                                    tw.start_ms = max(0, tw.start_ms - total_ripple_ms)
                                    tw.end_ms = max(tw.start_ms + 40, tw.end_ms - total_ripple_ms)
                                    seen_tokens.add(id(tw))
        cut_duration_ms = total_ripple_ms

        project.selection_start_ms = None
        project.selection_end_ms = None
        if line.words:
            project.selected_word_id = line.words[0].id
            project.cursor_ms = line.words[0].start_ms

        self.invalidate_mix_cache()
        spoken = (
            f"Seleção de intervalo cortada no cruzamento por zero com micro-crossfade de 5ms. "
            f"Ripple aplicado: história recuou {cut_duration_ms} milissegundos em sincronia."
            if is_selection_cut
            else f"Palavra '{removed_text}' cortada com Zero-Crossing e micro-crossfade de 5ms. "
                 f"Ripple aplicado: história e efeitos ancorados recuaram {cut_duration_ms} milissegundos em sincronia."
        )
        return {
            "ok": True, "removed_word": removed_text, "ripple_shift_ms": cut_duration_ms,
            "line_id": line.id, "line_end_ms": line.end_ms, "spoken": spoken,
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
            tracks = [t for t in ln.voice_tracks if t.enabled] if getattr(ln, "voice_tracks", None) else []
            if getattr(ln, "take_mode", "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE") and getattr(ln, "voice_tracks", None):
                tracks = [ln.get_active_track() or ln.voice_tracks[0]]
            elif not tracks and getattr(ln, "voice_tracks", None):
                tracks = [ln.get_active_track() or ln.voice_tracks[0]]

            units: List[Tuple[Optional[VoiceTrack], str, bool]] = []
            for ti, trk in enumerate(tracks):
                t_path = trk.audio_file_path or getattr(trk, "audio_path", None) or ln.audio_path or ""
                is_prim = (trk.id == getattr(ln, "active_track_id", None)) or (ti == 0 and not any(x.id == getattr(ln, "active_track_id", None) for x in tracks))
                if t_path:
                    units.append((trk, t_path, is_prim))
            if not units and ln.audio_path:
                units.append((None, ln.audio_path, True))

            any_line_modified = False
            for trk, src_path, is_primary in units:
                raw_sig = self._load_wav_cached(src_path)
                if raw_sig is None or raw_sig.shape[0] < 64:
                    continue
                audio = raw_sig.copy()
                unit_modified = False

                if is_breath_act:
                    markers = self.dsp.analyze_semantic_xray(audio, ln.id, line_offset_ms=0)
                    breath_markers = [m for m in markers if m.event_type == AcousticEventType.BREATH]
                    if not breath_markers and ln.acoustic_markers:
                        for am in ln.acoustic_markers:
                            if am.event_type == AcousticEventType.BREATH:
                                rel_s = max(0, am.start_ms - ln.start_ms)
                                rel_e = min(int((audio.shape[0] / float(self.sr)) * 1000.0), am.end_ms - ln.start_ms)
                                if rel_e > rel_s:
                                    breath_markers.append(am.model_copy(update={"start_ms": rel_s, "end_ms": rel_e}))
                    if breath_markers:
                        gain_lin = 10.0 ** (attenuation_db / 20.0)
                        fade_len = max(8, int(self.sr * 0.010))
                        for bm in breath_markers:
                            s_samp = max(0, min(audio.shape[0] - 1, int(self.sr * (bm.start_ms / 1000.0))))
                            e_samp = max(s_samp + 1, min(audio.shape[0], int(self.sr * (bm.end_ms / 1000.0))))
                            dur_samp = e_samp - s_samp
                            if dur_samp < 4:
                                continue
                            f_in, f_out = min(fade_len, dur_samp // 2), min(fade_len, dur_samp // 2)
                            if f_in > 0:
                                audio[s_samp : s_samp + f_in] *= np.linspace(1.0, gain_lin, f_in, dtype=np.float32)[:, None]
                            if s_samp + f_in < e_samp - f_out:
                                audio[s_samp + f_in : e_samp - f_out] *= gain_lin
                            if f_out > 0:
                                audio[e_samp - f_out : e_samp] *= np.linspace(gain_lin, 1.0, f_out, dtype=np.float32)[:, None]
                            unit_modified = True
                        if is_primary:
                            for m in ln.acoustic_markers:
                                if m.event_type == AcousticEventType.BREATH:
                                    m.peak_db = round(m.peak_db + attenuation_db, 1)

                elif is_pause_act:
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
                    pause_markers.sort(key=lambda m: m.start_ms, reverse=True)
                    for pm in pause_markers:
                        excess_ms = (pm.end_ms - pm.start_ms) - int(max_pause_ms)
                        if excess_ms <= 40:
                            continue
                        cut_s_ms = pm.start_ms + int(max_pause_ms / 2)
                        cut_e_ms = cut_s_ms + excess_ms
                        s_zc = self.dsp.find_nearest_zero_crossing(audio, max(0, int(self.sr * (cut_s_ms / 1000.0))), search_window_ms=10)
                        e_zc = self.dsp.find_nearest_zero_crossing(audio, min(audio.shape[0], int(self.sr * (cut_e_ms / 1000.0))), search_window_ms=10)
                        if e_zc > s_zc and e_zc < audio.shape[0]:
                            pre, post = audio[:s_zc], audio[e_zc:]
                            m_len = min(int(self.sr * 0.010), min(pre.shape[0], post.shape[0]))
                            if m_len > 0:
                                xf_out = np.linspace(1.0, 0.0, m_len, dtype=np.float32)[:, None]
                                xf_in = np.linspace(0.0, 1.0, m_len, dtype=np.float32)[:, None]
                                spliced = np.vstack([pre[:-m_len], pre[-m_len:] * xf_out + post[:m_len] * xf_in, post[m_len:]])
                            else:
                                spliced = np.vstack([pre, post])
                            actual_cut_ms = int(((audio.shape[0] - spliced.shape[0]) / float(self.sr)) * 1000.0)
                            if actual_cut_ms > 0:
                                audio = spliced
                                unit_modified = True
                                cut_timeline_ms = ln.start_ms + cut_s_ms
                                if trk is not None and getattr(trk, "words", None):
                                    for tw in trk.words:
                                        if tw.start_ms >= cut_timeline_ms:
                                            tw.start_ms = max(ln.start_ms, tw.start_ms - actual_cut_ms)
                                            tw.end_ms = max(tw.start_ms + 40, tw.end_ms - actual_cut_ms)
                                if is_primary:
                                    seen_intra: set[int] = {id(tw) for tw in (getattr(trk, "words", None) or [])} if trk else set()
                                    for w in ln.words:
                                        if id(w) not in seen_intra and w.start_ms >= cut_timeline_ms:
                                            w.start_ms = max(ln.start_ms, w.start_ms - actual_cut_ms)
                                            w.end_ms = max(w.start_ms + 40, w.end_ms - actual_cut_ms)
                                    for m in ln.acoustic_markers:
                                        if m.start_ms >= cut_timeline_ms:
                                            m.start_ms = max(ln.start_ms, m.start_ms - actual_cut_ms)
                                            m.end_ms = max(m.start_ms + 20, m.end_ms - actual_cut_ms)
                                    ln.end_ms = max(ln.start_ms + 100, ln.end_ms - actual_cut_ms)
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
                                                    for o_trk in getattr(l, "voice_tracks", []) or []:
                                                        for tw in getattr(o_trk, "words", []) or []:
                                                            if id(tw) not in seen_tokens:
                                                                tw.start_ms = max(0, tw.start_ms - actual_cut_ms)
                                                                tw.end_ms = max(tw.start_ms + 40, tw.end_ms - actual_cut_ms)
                                                                seen_tokens.add(id(tw))
                                                    for m in l.acoustic_markers:
                                                        m.start_ms = max(0, m.start_ms - actual_cut_ms)
                                                        m.end_ms = max(m.start_ms + 20, m.end_ms - actual_cut_ms)

                if unit_modified:
                    suffix = f"_{trk.id}" if trk is not None else ""
                    dest_file = audio_dir / f"take_{ln.id}{suffix}_{timestamp_base}_{modified_count}.wav"
                    sf.write(str(dest_file), audio, self.sr)
                    self._wav_ram_cache[str(dest_file)] = audio
                    if trk is not None:
                        trk.audio_file_path = str(dest_file)
                        trk.audio_path = str(dest_file)
                        trk.cache_hash = None
                        trk.duration_ms = max(50, int((audio.shape[0] / float(self.sr)) * 1000.0))
                    if is_primary:
                        ln.audio_path = str(dest_file)
                        ln.cache_hash = None
                    any_line_modified = True
            if any_line_modified:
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

    def _apply_line_hygiene(self, project: ProjectModel, line: DialogueLine, audio: np.ndarray, words: List[WordToken], speaker: str) -> np.ndarray:
        spk_k = (speaker or line.speaker or "").strip().upper()
        cast_prof = project.voice_cast[spk_k].voice_profile if spk_k in project.voice_cast else None
        eff_mode = resolve_effective_hygiene_mode(
            getattr(line, "hygiene_mode", "INHERIT"),
            cast_prof,
            getattr(project.settings, "default_hygiene_mode", "SMOOTH"),
        )
        auto_rt = bool(getattr(project.settings, "auto_room_tone_enabled", True))
        return apply_realtime_dialogue_hygiene(audio, self.sr, words, line.start_ms, eff_mode, auto_room_tone=auto_rt)

    def _apply_event_elastic_automation(self, project: ProjectModel, evt: AnchoredEvent, sig: np.ndarray, ev_start_ms: int, ev_end_ms: int) -> np.ndarray:
        if not getattr(evt, "automation_keyframes", None):
            return sig
        w_map = {w.id: int(w.start_ms) for a in project.acts for s in a.scenes for ln in s.lines for w in (ln.words or [])}
        l_map = {ln.id: int(ln.start_ms) for a in project.acts for s in a.scenes for ln in s.lines}
        resolved = resolve_event_keyframes_ms(evt, w_map, l_map, ev_start_ms, ev_end_ms)
        return apply_elastic_automation_to_signal(sig, self.sr, evt.gain_db, evt.pan, getattr(evt, "pan_end", None), resolved)

    def precompose_line_monitoring_buffer(
        self,
        project: ProjectModel,
        line: DialogueLine,
    ) -> np.ndarray:
        """Pré-compõe faixas de voz ativas da fala em buffer estéreo float32 respeitando voice_cast."""
        tracks_to_render = [t for t in line.voice_tracks if t.enabled] if getattr(line, "voice_tracks", None) else []
        if getattr(line, "take_mode", "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE") and tracks_to_render:
            active_id = getattr(line, "active_track_id", None)
            tracks_to_render = [t for t in tracks_to_render if t.id == active_id][:1] or tracks_to_render[:1]
        if not tracks_to_render and line.audio_path:
            res_u = process_voice_unit_signal(self, project, line, None, 0, 1, apply_hygiene=False)
            return res_u[0] if res_u is not None else np.zeros((0, 2), dtype=np.float32)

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
        if StemLayer.VOICES in project.stems and project.stems[StemLayer.VOICES].fx_chain:
            composite, _ = self.vst_host.process_chain_with_auto_gain(composite, project.stems[StemLayer.VOICES].fx_chain)
        return np.clip(np.nan_to_num(composite, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98).astype(np.float32)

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

            if HAS_SOUNDDEVICE and not getattr(self, "_headless_test_stream_disabled", False):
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
                except Exception as _exc:
                    _ = _exc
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
            self._monitor_buffer = None
            self._monitor_pos = 0

        project.is_recording = False
        project.recording_line_id = None

        _, line = self.find_line_by_id(project, target_line_id)

        if frames:
            norm_frames = []
            for f in frames:
                arr = np.asarray(f, dtype=np.float32)
                if arr.ndim == 1:
                    arr = np.column_stack([arr, arr])
                elif arr.shape[1] == 1:
                    arr = np.column_stack([arr[:, 0], arr[:, 0]])
                else:
                    arr = arr[:, :2]
                norm_frames.append(arr)
            audio_stereo = np.concatenate(norm_frames, axis=0).astype(np.float32)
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
            stereo = ensure_stereo_f32(sig)
            if in_sr != self.sr and in_sr > 0 and stereo.shape[0] > 0:
                g = math.gcd(int(self.sr), int(in_sr))
                up, down = int(self.sr) // g, int(in_sr) // g
                if max(up, down) > 2048:
                    frac = Fraction(int(self.sr), int(in_sr)).limit_denominator(1024)
                    up, down = frac.numerator, frac.denominator
                if up != down:
                    stereo = signal.resample_poly(stereo, up, down, axis=0).astype(np.float32)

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
                    if getattr(ev, "end_anchor_word_id", None):
                        anchored_ids.add(ev.end_anchor_word_id)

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
        pan_end: Optional[float] = None,
        delta_pan_end: Optional[float] = None,
        offset_ms: Optional[int] = None,
        delta_offset_ms: Optional[int] = None,
        entry_mode: Optional[str] = None,
        layer: Optional[StemLayer] = None,
        spatial_preset: Optional[SpatialPreset] = None,
        loop_scene: Optional[bool] = None,
        fade_in_ms: Optional[int] = None,
        fade_out_ms: Optional[int] = None,
        muted: Optional[bool] = None,
        end_anchor_word_id: Optional[str] = None,
        clear_end_anchor: bool = False,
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
            raw_p = float(pan) if pan is not None else float(getattr(target_evt, "pan", 0.0) or 0.0) + float(delta_pan or 0.0)
            target_evt.pan = round(max(-1.0, min(1.0, raw_p)), 2)
        if pan_end is not None or delta_pan_end is not None:
            base_pe = getattr(target_evt, "pan_end", None)
            if base_pe is None:
                base_pe = float(getattr(target_evt, "pan", 0.0) or 0.0)
            raw_pe = float(pan_end) if pan_end is not None else float(base_pe) + float(delta_pan_end or 0.0)
            target_evt.pan_end = round(max(-1.0, min(1.0, raw_pe)), 2)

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
        if clear_end_anchor:
            target_evt.end_anchor_word_id = None
            target_evt.end_line_id = None
        elif end_anchor_word_id is not None:
            target_evt.end_anchor_word_id = end_anchor_word_id
            _, eline, _ = self.find_word_by_id(project, end_anchor_word_id)
            if not eline:
                _, eline = self.find_line_by_id(project, end_anchor_word_id)
            if eline:
                target_evt.end_line_id = eline.id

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
                pan=target_evt.pan,
                pan_end=getattr(target_evt, "pan_end", None),
                loop_scene=target_evt.loop_scene,
                fx_chain=target_evt.fx_chain,
                event=target_evt,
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
        pan: float = 0.0,
        loop_scene: Optional[bool] = None,
        fx_chain: Optional[List[PluginInstance]] = None,
        pan_end: Optional[float] = None,
        event: Optional[AnchoredEvent] = None,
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

        v_audio: Optional[np.ndarray] = None
        if line is not None:
            has_enabled_tracks = any(t.enabled for t in (getattr(line, "voice_tracks", None) or []))
            if has_enabled_tracks:
                comp_v = self.precompose_line_monitoring_buffer(project, line)
                if comp_v.shape[0] > 0:
                    v_audio = comp_v
            if v_audio is None and line.audio_path:
                v_audio = self._load_wav_cached(line.audio_path)

        if eff_offset_ms < 0:
            # Pré-escuta com antecedência (pré-roll antes da fala/palavra):
            # toca a entrada do fundo e em seguida a entrada da voz com Auto-Ducking
            pre_roll_ms = min(abs(eff_offset_ms), 4000)
            total_preview_ms = pre_roll_ms + 2000
            dur_samples = int(self.sr * (total_preview_ms / 1000.0))
            v_bus = np.zeros((dur_samples, 2), dtype=np.float32)
            bg_bus = np.zeros((dur_samples, 2), dtype=np.float32)
            voice_entry_sample = int(self.sr * (pre_roll_ms / 1000.0))

            if line and v_audio is not None:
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
                use_loop = bool(is_bg_layer if loop_scene is None else loop_scene)
                if use_loop and s_sig.shape[0] < dur_samples:
                    s_sig = render_seamless_loop(s_sig, dur_samples, sample_rate=self.sr, crossfade_ms=200)
                if fx_chain:
                    res_fx = self.vst_host.process_chain_with_auto_gain(s_sig, fx_chain)
                    s_sig = res_fx[0] if isinstance(res_fx, tuple) else res_fx
                s_sig = self.painter.apply_spatial_preset(
                    s_sig, spatial_preset, float(pan or 0.0), gain_db, pan_end=pan_end
                )
                if event is not None and getattr(event, "automation_keyframes", None):
                    sig_dur_ms = int((s_sig.shape[0] / float(self.sr)) * 1000.0)
                    s_sig = self._apply_event_elastic_automation(project, event, s_sig, 0, sig_dur_ms)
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
        if line and v_audio is not None:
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
        if s_audio is not None and s_audio.shape[0] > 0:
            sync_sample = int(self.sr * (sync_ms / 1000.0))
            offset_sample = int(self.sr * (eff_offset_ms / 1000.0))
            insert_start = max(0, min(dur_samples, anchor_sample - sync_sample + offset_sample))
            s_sig = s_audio[:, :2].copy()
            use_loop = bool(is_bg_layer if loop_scene is None else loop_scene)
            avail = max(0, dur_samples - insert_start)
            if use_loop and avail > 0 and s_sig.shape[0] < avail:
                s_sig = render_seamless_loop(s_sig, avail, sample_rate=self.sr, crossfade_ms=200)
            if fx_chain:
                res_fx = self.vst_host.process_chain_with_auto_gain(s_sig, fx_chain)
                s_sig = res_fx[0] if isinstance(res_fx, tuple) else res_fx
            s_sig = self.painter.apply_spatial_preset(
                s_sig, spatial_preset, float(pan or 0.0), gain_db, pan_end=pan_end
            )
            if event is not None and getattr(event, "automation_keyframes", None):
                sig_dur_ms = int((s_sig.shape[0] / float(self.sr)) * 1000.0)
                s_sig = self._apply_event_elastic_automation(project, event, s_sig, 0, sig_dur_ms)
            n_copy = min(avail, s_sig.shape[0])
            if n_copy > 0:
                mix[insert_start : insert_start + n_copy] += s_sig[:n_copy, :2]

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
        Toca em loop os 150ms antes e 150ms depois do corte com micro-crossfade de 5ms.
        """
        _, line, word = self.find_word_by_id(project, word_id or project.selected_word_id)
        if not line or not word:
            return {"ok": False, "spoken": "Selecione uma palavra para ouvir a fronteira de corte."}

        zero_sample = 0
        if line.audio_path:
            audio = self._load_wav_cached(line.audio_path)
            if audio is not None and audio.shape[0] > 0:
                rel_ms = max(0, word.start_ms - line.start_ms)
                target_sample = int(self.sr * (rel_ms / 1000.0))
                zero_sample = self.dsp.find_nearest_zero_crossing(audio, target_sample)
                window = int(self.sr * 0.15)
                pre = audio[max(0, zero_sample - window) : zero_sample]
                post_end_sample = int(self.sr * (max(0, word.end_ms - line.start_ms) / 1000.0))
                post_zero = self.dsp.find_nearest_zero_crossing(audio, post_end_sample)
                post = audio[post_zero : min(audio.shape[0], post_zero + window)]
                if pre.shape[0] > 0 and post.shape[0] > 0:
                    xfade_l = max(8, int(self.sr * 0.005))
                    if pre.shape[0] >= xfade_l and post.shape[0] >= xfade_l:
                        f_out = np.linspace(1.0, 0.0, xfade_l, dtype=np.float32)[:, None]
                        f_in = np.linspace(0.0, 1.0, xfade_l, dtype=np.float32)[:, None]
                        preview_buf = np.vstack([pre[:-xfade_l], pre[-xfade_l:] * f_out + post[:xfade_l] * f_in, post[xfade_l:]])
                    else:
                        m_l = min(pre.shape[0], post.shape[0])
                        f_out = np.linspace(1.0, 0.0, m_l, dtype=np.float32)[:, None]
                        f_in = np.linspace(0.0, 1.0, m_l, dtype=np.float32)[:, None]
                        preview_buf = np.vstack([pre[:-m_l], pre[-m_l:] * f_out + post[:m_l] * f_in, post[m_l:]])
                else:
                    preview_buf = audio[: window * 2]
                if preview_buf.shape[0] > 32:
                    preview_buf = self._apply_fade_edges_stereo(preview_buf, self.sr, fade_ms=2.0)
                self._play_buffer_nonblocking(preview_buf, abs_start_ms=None, loop=True)

        return {
            "ok": True,
            "word": word.text,
            "zero_crossing_sample": zero_sample,
            "loop": True,
            "crossfade_ms": 5,
            "spoken": (
                f"Micro-Loop de Fronteira para '{word.text}': corte alinhado no cruzamento por zero "
                f"(amostra {zero_sample}, zero estalo)."
            ),
        }

    def _apply_project_master_stage(self, project: ProjectModel, mix_buf: np.ndarray) -> np.ndarray:
        out = mix_buf
        if getattr(project, "master_fx_chain", None):
            res_m = self.vst_host.process_chain_with_auto_gain(out, project.master_fx_chain)
            out = res_m[0] if isinstance(res_m, tuple) else res_m
        raw_g = getattr(project.settings, "master_gain_db", None)
        raw_c = getattr(project.settings, "master_ceiling_dbtp", None)
        return apply_master_bus_stage(
            out,
            gain_db=0.0 if raw_g is None else float(raw_g),
            ceiling_dbtp=-1.0 if raw_c is None else float(raw_c),
            mono_check=bool(getattr(project.settings, "master_mono_check", False)),
        )

    def _apply_stems_and_ducking(
        self,
        project: ProjectModel,
        voice_bus: np.ndarray,
        sfx_bus: np.ndarray,
        amb_bus: np.ndarray,
        music_bus: np.ndarray,
        sfx_sidechain_bus: np.ndarray,
        max_sidechain_duck_db: float,
    ) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        for layer, bus_arr in [(StemLayer.VOICES, voice_bus), (StemLayer.SFX, sfx_bus), (StemLayer.AMBIENCE, amb_bus), (StemLayer.MUSIC, music_bus)]:
            if layer in project.stems and project.stems[layer].fx_chain:
                bus_arr, _ = self.vst_host.process_chain_with_auto_gain(bus_arr, project.stems[layer].fx_chain)
                if layer == StemLayer.VOICES: voice_bus = bus_arr
                elif layer == StemLayer.SFX: sfx_bus = bus_arr
                elif layer == StemLayer.AMBIENCE: amb_bus = bus_arr
                elif layer == StemLayer.MUSIC: music_bus = bus_arr

        any_solo = any(bool(getattr(b, "solo", False)) for b in project.stems.values())
        voice_bus_for_ducking = voice_bus.copy()
        for layer, bus in project.stems.items():
            if bool(bus.muted) or (any_solo and not bool(getattr(bus, "solo", False))):
                if layer == StemLayer.VOICES:
                    voice_bus *= 0.0
                    if bus.muted: voice_bus_for_ducking *= 0.0
                elif layer == StemLayer.SFX: sfx_bus *= 0.0
                elif layer == StemLayer.AMBIENCE: amb_bus *= 0.0
                elif layer == StemLayer.MUSIC: music_bus *= 0.0
                continue
            if bus.gain_db != 0.0 or bus.pan != 0.0:
                pan_weights = compute_stem_pan_weights(bus.gain_db, bus.pan)
                if layer == StemLayer.SFX: sfx_bus *= pan_weights
                elif layer == StemLayer.AMBIENCE: amb_bus *= pan_weights
                elif layer == StemLayer.MUSIC: music_bus *= pan_weights
                elif layer == StemLayer.VOICES:
                    voice_bus *= pan_weights
                    voice_bus_for_ducking *= pan_weights

        if StemLayer.AMBIENCE in project.stems and np.any(amb_bus):
            amb_bus = self.painter.apply_spectral_auto_ducking(amb_bus, voice_bus_for_ducking, project.stems[StemLayer.AMBIENCE].ducking)
        if StemLayer.MUSIC in project.stems and np.any(music_bus):
            music_bus = self.painter.apply_spectral_auto_ducking(music_bus, voice_bus_for_ducking, project.stems[StemLayer.MUSIC].ducking)
        if max_sidechain_duck_db < -0.1 and np.any(sfx_sidechain_bus):
            sc_env = build_sfx_sidechain_duck_envelope(sfx_sidechain_bus, self.sr, max_sidechain_duck_db)
            amb_bus *= sc_env; music_bus *= sc_env

        voice_bus = np.clip(np.nan_to_num(voice_bus, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98)
        bg_bus = np.clip(np.nan_to_num(sfx_bus + amb_bus + music_bus, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98)
        return voice_bus, bg_bus, sfx_bus, amb_bus, music_bus

    def render_isolated_scene_master(self, project: ProjectModel, scene: Scene, s_samp: int, e_samp: int) -> np.ndarray:
        """Renderiza apenas uma cena isolada em `[s_samp, e_samp]` sem vazamento de cenas vizinhas."""
        win_len = max(0, int(e_samp) - int(s_samp))
        if win_len <= 0:
            return np.zeros((0, 2), dtype=np.float32)
        with self._render_lock:
            sc_sig = self._scene_mix_cache.compute_scene_signature(project, scene)
            entry = self._scene_mix_cache.get_entry(scene.id, sc_sig)
            if entry is None:
                est_end = max(int(e_samp), int(self.sr * 20))
                entry = render_single_scene_buses(self, project, scene, est_end + self.sr * 5, sc_sig)
                self._scene_mix_cache.put(
                    scene.id, sc_sig, entry.voice_bus, entry.sfx_bus, entry.amb_bus, entry.music_bus,
                    start_sample=entry.start_sample, sfx_sidechain_bus=entry.sfx_sidechain_bus,
                    max_sidechain_duck_db=entry.max_sidechain_duck_db,
                )
        v_buf = np.zeros((win_len, 2), dtype=np.float32)
        s_buf = np.zeros((win_len, 2), dtype=np.float32)
        a_buf = np.zeros((win_len, 2), dtype=np.float32)
        m_buf = np.zeros((win_len, 2), dtype=np.float32)
        sc_buf = np.zeros((win_len, 2), dtype=np.float32)
        ov_s = max(int(s_samp), int(entry.start_sample))
        ov_e = min(int(e_samp), int(entry.start_sample) + int(entry.voice_bus.shape[0]))
        if ov_e > ov_s:
            d0, d1 = ov_s - int(s_samp), ov_e - int(s_samp)
            r0, r1 = ov_s - int(entry.start_sample), ov_e - int(entry.start_sample)
            v_buf[d0:d1] += entry.voice_bus[r0:r1]
            s_buf[d0:d1] += entry.sfx_bus[r0:r1]
            a_buf[d0:d1] += entry.amb_bus[r0:r1]
            m_buf[d0:d1] += entry.music_bus[r0:r1]
            if entry.sfx_sidechain_bus is not None and entry.sfx_sidechain_bus.shape[0] >= r1:
                sc_buf[d0:d1] += entry.sfx_sidechain_bus[r0:r1]
        v_buf, bg_buf, _, _, _ = self._apply_stems_and_ducking(
            project, v_buf, s_buf, a_buf, m_buf, sc_buf, entry.max_sidechain_duck_db
        )
        return self._apply_project_master_stage(project, v_buf + bg_buf)

    def render_isolated_character_bus(
        self,
        project: ProjectModel,
        char_name: str,
        lines_for_subs: List[DialogueLine],
        target_scenes: List[Scene],
        t_start_ms: int,
        win_samples: int,
    ) -> np.ndarray:
        """Renderiza o barramento isolado de um personagem com higiene, distância, voice_cast e convolução IR."""
        char_buf = np.zeros((max(0, int(win_samples)), 2), dtype=np.float32)
        if char_buf.shape[0] <= 0:
            return char_buf
        line_scene_map = {ln.id: sc for sc in target_scenes for ln in sc.lines}
        char_rev_by_scene: Dict[str, np.ndarray] = {}

        def _place(buf: np.ndarray, sig: np.ndarray, abs_ms: int) -> None:
            sig_st = ensure_stereo_f32(sig)
            if abs_ms < t_start_ms:
                cut_s = int(self.sr * ((t_start_ms - abs_ms) / 1000.0))
                sig_st = sig_st[cut_s:] if cut_s < sig_st.shape[0] else np.zeros((0, 2), dtype=np.float32)
                rel_s = 0
            else:
                rel_s = max(0, int(self.sr * ((abs_ms - t_start_ms) / 1000.0)))
            n_c = min(buf.shape[0] - rel_s, sig_st.shape[0])
            if n_c > 0 and rel_s < buf.shape[0]:
                buf[rel_s : rel_s + n_c] += sig_st[:n_c]

        for line in lines_for_subs:
            if getattr(line, "muted", False):
                continue
            sc_ln = line_scene_map.get(line.id)
            sc_rev_wet = 18.0 if (sc_ln is None or getattr(sc_ln, "reverb_wet_pct", None) is None) else float(sc_ln.reverb_wet_pct)
            is_dry_b = sc_ln is not None and str(getattr(sc_ln, "environment_preset", "")).lower().startswith(("estúdio seco", "estudio seco"))
            tracks = [t for t in (getattr(line, "voice_tracks", None) or []) if t.enabled]
            if getattr(line, "take_mode", "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE") and tracks:
                matched = [t for t in tracks if t.id == getattr(line, "active_track_id", None)]
                tracks = matched[:1] if matched else tracks[:1]
            units = (
                [(trk, ti, len(tracks)) for ti, trk in enumerate(tracks) if (getattr(trk, "speaker", None) or line.speaker or "").strip().upper() == char_name]
                if tracks
                else ([(None, 0, 1)] if (line.speaker or "").strip().upper() == char_name else [])
            )
            for trk, ti, n_trks in units:
                res_u = process_voice_unit_signal(self, project, line, trk, ti, n_trks, apply_hygiene=True)
                if res_u is None:
                    continue
                sig, d_pct, abs_s_samp = res_u
                abs_ms = int(round((abs_s_samp / float(self.sr)) * 1000.0))
                _place(char_buf, sig, abs_ms)
                if sc_ln is not None:
                    _, wet_s, _ = compute_distance_acoustic_send(d_pct, sc_rev_wet)
                    wet_s = min(wet_s, 0.04) if is_dry_b else wet_s
                    if wet_s > 1e-4:
                        rev_b = char_rev_by_scene.setdefault(sc_ln.id, np.zeros_like(char_buf))
                        _place(rev_b, sig * float(wet_s), abs_ms)

        for sc_id_r, send_b in char_rev_by_scene.items():
            sc_obj = next((s for s in target_scenes if s.id == sc_id_r), None)
            pk_s = float(np.max(np.abs(send_b))) if send_b.size else 0.0
            if sc_obj is not None and pk_s > 1e-7:
                c_ir = self._load_wav_cached(getattr(sc_obj, "custom_ir_path", None) or "") if getattr(sc_obj, "custom_ir_path", None) else build_synthetic_scene_ir(sc_obj.environment_preset, self.sr)
                raw_sp = getattr(sc_obj, "spillover_tail_ms", None)
                tail_s = max(0, int(self.sr * ((800 if raw_sp is None else int(raw_sp)) / 1000.0)))
                k_sc = max(1.0, pk_s * 8.0)
                conv = apply_scene_ir_convolution(send_b / k_sc, c_ir, 1.0, sample_rate=self.sr, tail_samples=tail_s)
                n_w = min(char_buf.shape[0], conv.shape[0])
                char_buf[:n_w] += (conv[:n_w] - (send_b[:n_w] / k_sc)) * k_sc
        return np.clip(np.nan_to_num(char_buf, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98).astype(np.float32)

    def render_full_mix(self, project: ProjectModel, export_filename: Optional[str] = None) -> Tuple[np.ndarray, np.ndarray, Dict[str, Any]]:
        """Renderiza as 4 camadas com cache local LRU por cena, envio IR individual e Auto-Ducking."""
        with self._render_lock:
            if (
                not self._mix_dirty
                and not export_filename
                and self._cached_mix_project_id == getattr(project, "id", None)
                and self._cached_voice_bus is not None
                and self._cached_bg_bus is not None
                and self._cached_report is not None
            ):
                return self._cached_voice_bus.copy(), self._cached_bg_bus.copy(), dict(self._cached_report)
            self._cached_mix_project_id = getattr(project, "id", None)

            self._sync_line_durations_and_prevent_overlap(project)

            total_ms = 14000
            for act in project.acts:
                for scene in act.scenes:
                    raw_spill = getattr(scene, "spillover_tail_ms", None)
                    spill_ms = 800 if raw_spill is None else int(raw_spill)
                    extra_sc = spill_ms + int(getattr(scene, "outro_postroll_ms", 0) or 0)
                    for line in scene.lines:
                        total_ms = max(total_ms, line.end_ms + 1000 + extra_sc)
                    for evt in getattr(scene, "scene_events", []) or []:
                        if not evt.muted and evt.asset_path:
                            _, ev_end_ms = self.resolve_event_timeline_window(project, evt)
                            total_ms = max(total_ms, ev_end_ms + 500)

            total_samples = int(self.sr * (total_ms / 1000.0))
            voice_bus = np.zeros((total_samples, 2), dtype=np.float32)
            sfx_bus = np.zeros((total_samples, 2), dtype=np.float32)
            sfx_sidechain_bus = np.zeros((total_samples, 2), dtype=np.float32)
            amb_bus = np.zeros((total_samples, 2), dtype=np.float32)
            music_bus = np.zeros((total_samples, 2), dtype=np.float32)
            max_sidechain_duck_db = 0.0

            for act in project.acts:
                for scene in act.scenes:
                    sc_sig = self._scene_mix_cache.compute_scene_signature(project, scene)
                    entry = self._scene_mix_cache.get_entry(scene.id, sc_sig)
                    if entry is None:
                        entry = render_single_scene_buses(self, project, scene, total_samples, sc_sig)
                        self._scene_mix_cache.put(
                            scene.id, sc_sig, entry.voice_bus, entry.sfx_bus, entry.amb_bus, entry.music_bus,
                            start_sample=entry.start_sample, sfx_sidechain_bus=entry.sfx_sidechain_bus,
                            max_sidechain_duck_db=entry.max_sidechain_duck_db,
                        )
                    s0 = int(entry.start_sample)
                    n_put = min(total_samples - s0, entry.voice_bus.shape[0]) if 0 <= s0 < total_samples else 0
                    if n_put > 0:
                        voice_bus[s0 : s0 + n_put] += entry.voice_bus[:n_put]
                        sfx_bus[s0 : s0 + n_put] += entry.sfx_bus[:n_put]
                        amb_bus[s0 : s0 + n_put] += entry.amb_bus[:n_put]
                        music_bus[s0 : s0 + n_put] += entry.music_bus[:n_put]
                        if entry.sfx_sidechain_bus is not None and entry.sfx_sidechain_bus.shape[0] >= n_put:
                            sfx_sidechain_bus[s0 : s0 + n_put] += entry.sfx_sidechain_bus[:n_put]
                    if entry.max_sidechain_duck_db < -0.1:
                        max_sidechain_duck_db = min(max_sidechain_duck_db, entry.max_sidechain_duck_db)

            voice_bus = np.clip(np.nan_to_num(voice_bus, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98)
            voice_bus, bg_bus, sfx_bus, amb_bus, music_bus = self._apply_stems_and_ducking(
                project, voice_bus, sfx_bus, amb_bus, music_bus, sfx_sidechain_bus, max_sidechain_duck_db
            )
            master_mix = self._apply_project_master_stage(project, voice_bus + bg_bus)

            report = self.dsp.measure_mix_health(voice_bus, bg_bus)
            self._cached_voice_bus = voice_bus
            self._cached_bg_bus = bg_bus
            self._cached_sfx_bus = sfx_bus
            self._cached_amb_bus = amb_bus
            self._cached_music_bus = music_bus
            self._cached_mix_master = master_mix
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
        """Renderiza apenas a fatia de fundo correspondente à janela de `v_slice` a partir de `abs_start_ms`."""
        n_win = v_slice.shape[0]
        if n_win <= 0:
            return np.zeros_like(v_slice)
        abs_start_sample = max(0, int(self.sr * (abs_start_ms / 1000.0)))

        if not self._mix_dirty and self._cached_bg_bus is not None:
            bg_bus = self._cached_bg_bus
            bg_slice = np.zeros_like(v_slice)
            if 0 <= abs_start_sample < bg_bus.shape[0]:
                n_bg = min(n_win, bg_bus.shape[0] - abs_start_sample)
                if n_bg > 0:
                    bg_slice[:n_bg] = bg_bus[abs_start_sample : abs_start_sample + n_bg]
                    fade_len = min(n_bg, int(self.sr * 0.025))
                    if fade_len > 1:
                        bg_slice[n_bg - fade_len : n_bg] *= np.linspace(1.0, 0.0, fade_len, dtype=np.float32)[:, None]
            return bg_slice

        abs_end_ms = abs_start_ms + int((n_win / float(self.sr)) * 1000.0) + 50
        overlapping_events: List[Tuple[Any, Any, int, int]] = []
        for act in project.acts:
            for scene in act.scenes:
                for evt in scene.scene_events:
                    if evt.muted or not evt.asset_path:
                        continue
                    ev_start_ms, ev_end_ms = self.resolve_event_timeline_window(project, evt)
                    if ev_end_ms > abs_start_ms and ev_start_ms < abs_end_ms:
                        overlapping_events.append((scene, evt, ev_start_ms, ev_end_ms))
        if not overlapping_events:
            return np.zeros_like(v_slice)

        sfx_slice = np.zeros((n_win, 2), dtype=np.float32)
        amb_slice = np.zeros((n_win, 2), dtype=np.float32)
        music_slice = np.zeros((n_win, 2), dtype=np.float32)
        win_end_sample = abs_start_sample + n_win
        layer_map = {StemLayer.SFX: sfx_slice, StemLayer.AMBIENCE: amb_slice, StemLayer.MUSIC: music_slice}

        for scene, evt, ev_start_ms, ev_end_ms in overlapping_events:
            e_sig = render_scene_event_audio(self, project, scene, evt, ev_start_ms, ev_end_ms)
            if e_sig is None or e_sig.shape[0] == 0:
                continue
            ev_s_idx = int(self.sr * (ev_start_ms / 1000.0))
            ov_start = max(abs_start_sample, ev_s_idx)
            ov_end = min(win_end_sample, ev_s_idx + e_sig.shape[0])
            if ov_end > ov_start and evt.layer in layer_map:
                dst_s, dst_e = ov_start - abs_start_sample, ov_end - abs_start_sample
                src_s = ov_start - ev_s_idx
                layer_map[evt.layer][dst_s:dst_e] += e_sig[src_s : src_s + (dst_e - dst_s)]

        for layer, bus_arr in [(StemLayer.SFX, sfx_slice), (StemLayer.AMBIENCE, amb_slice), (StemLayer.MUSIC, music_slice)]:
            if layer in project.stems and project.stems[layer].fx_chain and np.any(bus_arr):
                bus_arr, _ = self.vst_host.process_chain_with_auto_gain(bus_arr, project.stems[layer].fx_chain)
                if layer == StemLayer.SFX: sfx_slice = bus_arr
                elif layer == StemLayer.AMBIENCE: amb_slice = bus_arr
                elif layer == StemLayer.MUSIC: music_slice = bus_arr

        any_solo = any(bool(getattr(b, "solo", False)) for b in project.stems.values())
        for layer in (StemLayer.SFX, StemLayer.AMBIENCE, StemLayer.MUSIC):
            if layer not in project.stems:
                continue
            bus = project.stems[layer]
            if bus.muted or (any_solo and not bool(getattr(bus, "solo", False))):
                if layer == StemLayer.SFX: sfx_slice *= 0.0
                elif layer == StemLayer.AMBIENCE: amb_slice *= 0.0
                elif layer == StemLayer.MUSIC: music_slice *= 0.0
                continue
            if bus.gain_db != 0.0 or bus.pan != 0.0:
                pan_weights = compute_stem_pan_weights(bus.gain_db, bus.pan)
                if layer == StemLayer.SFX: sfx_slice *= pan_weights
                elif layer == StemLayer.AMBIENCE: amb_slice *= pan_weights
                elif layer == StemLayer.MUSIC: music_slice *= pan_weights

        if StemLayer.AMBIENCE in project.stems and np.any(amb_slice):
            amb_slice = self.painter.apply_spectral_auto_ducking(amb_slice, v_slice, project.stems[StemLayer.AMBIENCE].ducking)
        if StemLayer.MUSIC in project.stems and np.any(music_slice):
            music_slice = self.painter.apply_spectral_auto_ducking(music_slice, v_slice, project.stems[StemLayer.MUSIC].ducking)
        min_sc_win = min((float(getattr(ev, "sidechain_duck_db", 0.0) or 0.0) for _, ev, _, _ in overlapping_events if ev.layer == StemLayer.SFX), default=0.0)
        if min_sc_win < -0.1 and np.any(sfx_slice):
            sc_env_w = build_sfx_sidechain_duck_envelope(sfx_slice, self.sr, min_sc_win)
            amb_slice *= sc_env_w; music_slice *= sc_env_w

        bg_slice = sfx_slice + amb_slice + music_slice
        fade_len = min(n_win, int(self.sr * 0.025))
        if fade_len > 1:
            bg_slice[n_win - fade_len : n_win] *= np.linspace(1.0, 0.0, fade_len, dtype=np.float32)[:, None]
        return bg_slice

    def _render_fast_window(self, project: ProjectModel, start_ms: int, dur_ms: int) -> np.ndarray:
        end_ms = start_ms + dur_ms
        n_win = max(64, int(self.sr * (dur_ms / 1000.0)))
        v_win = np.zeros((n_win, 2), dtype=np.float32)
        s0 = int(self.sr * (start_ms / 1000.0))
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if getattr(ln, "muted", False) or ln.end_ms <= start_ms or ln.start_ms >= end_ms:
                        continue
                    v_sig = self.precompose_line_monitoring_buffer(project, ln)
                    if v_sig.shape[0] == 0:
                        continue
                    ls = int(self.sr * (ln.start_ms / 1000.0))
                    ov_s, ov_e = max(s0, ls), min(s0 + n_win, ls + v_sig.shape[0])
                    if ov_e > ov_s:
                        v_win[ov_s - s0 : ov_e - s0] += v_sig[ov_s - ls : ov_e - ls]
        if StemLayer.VOICES in project.stems:
            vb = project.stems[StemLayer.VOICES]
            if vb.fx_chain and np.any(v_win):
                r_v = self.vst_host.process_chain_with_auto_gain(v_win, vb.fx_chain)
                v_win = r_v[0] if isinstance(r_v, tuple) else r_v
            if vb.muted:
                v_win *= 0.0
            elif vb.gain_db != 0.0 or vb.pan != 0.0:
                v_win *= compute_stem_pan_weights(vb.gain_db, vb.pan)
        bg_win = self._render_bg_slice_for_window(project, start_ms, v_win)
        if any(bool(getattr(b, "solo", False)) for b in project.stems.values()) and not bool(getattr(project.stems.get(StemLayer.VOICES), "solo", False)):
            v_win *= 0.0
        return self._apply_project_master_stage(project, v_win + bg_win)

    def play_story_from_cursor(self, project: ProjectModel, cursor_ms: Optional[int] = None, duration_ms: Optional[int] = None, mode: str = "LINE_ONLY", line_id: Optional[str] = None, word_id: Optional[str] = None, loop: bool = False, preserve_pos_samples: Optional[int] = None) -> Dict[str, Any]:
        """Reproduz o áudio considerando o token selecionado nos modos isolado ou contínuo."""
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
            if getattr(line, "take_mode", "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE"):
                active_tk = line.get_active_track() if hasattr(line, "get_active_track") else None
                tracks_to_render = [active_tk] if active_tk is not None else []
            else:
                tracks_to_render = [t for t in line.voice_tracks if t.enabled] if getattr(line, "voice_tracks", None) else []
            v_composite: Optional[np.ndarray] = None
            already_sliced_per_track = False
            if tracks_to_render:
                sel_start_idx: Optional[int] = None
                sel_end_idx: Optional[int] = None
                if len(tracks_to_render) > 1 and line.words and (rel_word_ms > 0 or (duration_ms is not None and duration_ms > 0)):
                    if word is not None:
                        sel_start_idx = next((idx for idx, lw in enumerate(line.words) if lw.id == word.id), None)
                    if sel_start_idx is None:
                        sel_start_idx = 0 if rel_word_ms == 0 else min(range(len(line.words)), key=lambda idx: abs(line.words[idx].start_ms - abs_start_ms))
                    if duration_ms is not None and duration_ms > 0 and sel_start_idx is not None:
                        target_end_ms = abs_start_ms + duration_ms
                        sel_end_idx = min(range(sel_start_idx, len(line.words)), key=lambda idx: abs(line.words[idx].end_ms - target_end_ms))
                    already_sliced_per_track = sel_start_idx is not None

                max_track_samples = 0
                track_buffers: List[Tuple[np.ndarray, int]] = []
                for trk_idx, track in enumerate(tracks_to_render):
                    res_t = process_voice_unit_signal(self, project, line, track, trk_idx, len(tracks_to_render), apply_hygiene=False)
                    if res_t is not None:
                        t_sig, _, _ = res_t
                        offset_ms = getattr(track, "time_offset_ms", getattr(track, "offset_ms", 0))
                        if already_sliced_per_track and sel_start_idx is not None:
                            tw_list = getattr(track, "words", None) or []
                            if len(tw_list) == len(line.words):
                                t_base = line.start_ms + int(offset_ms or 0)
                                if tw_list[0].start_ms < t_base or (tw_list[0].start_ms - t_base) > 1200:
                                    first_rel_ref = max(0, min(500, (line.words[0].start_ms - line.start_ms) if line.words else 80))
                                    t_base = tw_list[0].start_ms - first_rel_ref
                                trk_rel_s_ms = 0 if sel_start_idx == 0 else max(0, tw_list[sel_start_idx].start_ms - t_base)
                                trk_s_samp = min(t_sig.shape[0], max(0, int(self.sr * (trk_rel_s_ms / 1000.0))))
                                if sel_end_idx is not None:
                                    trk_rel_e_ms = max(trk_rel_s_ms + 40, tw_list[sel_end_idx].end_ms - t_base)
                                    trk_e_samp = min(t_sig.shape[0], max(trk_s_samp + 1, int(self.sr * (trk_rel_e_ms / 1000.0))))
                                    t_sig = t_sig[trk_s_samp:trk_e_samp]
                                else:
                                    t_sig = t_sig[trk_s_samp:]
                            else:
                                trk_s_samp = min(t_sig.shape[0], max(0, int(self.sr * (rel_word_ms / 1000.0))))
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
                    v_composite = np.clip(np.nan_to_num(v_composite, copy=False, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98)
            elif line.audio_path:
                res_v = process_voice_unit_signal(self, project, line, None, 0, 1, apply_hygiene=False)
                if res_v is not None:
                    v_composite = res_v[0]

            no_voice = v_composite is None or v_composite.shape[0] == 0
            if not no_voice:
                v_sig = v_composite
                any_solo = any(bool(getattr(b, "solo", False)) for b in project.stems.values())
                voice_silenced_by_solo = False
                if StemLayer.VOICES in project.stems:
                    v_bus_cfg = project.stems[StemLayer.VOICES]
                    if v_bus_cfg.fx_chain:
                        v_sig, _ = self.vst_host.process_chain_with_auto_gain(v_sig, v_bus_cfg.fx_chain)
                    if v_bus_cfg.muted:
                        v_sig = np.zeros_like(v_sig)
                    elif v_bus_cfg.gain_db != 0.0 or v_bus_cfg.pan != 0.0:
                        v_sig = v_sig * compute_stem_pan_weights(v_bus_cfg.gain_db, v_bus_cfg.pan)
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

                bg_start_ms = abs_start_ms
                v_for_bg = v_slice
                lead_samples = 0
                if rel_word_ms == 0 and duration_ms is None and line.words:
                    first_wid = line.words[0].id
                    min_sfx_start_ms = abs_start_ms
                    for act in project.acts:
                        for sc in act.scenes:
                            if any(ln.id == line.id for ln in sc.lines):
                                for evt in getattr(sc, "scene_events", []) or []:
                                    if (
                                        not getattr(evt, "muted", False)
                                        and evt.layer == StemLayer.SFX
                                        and int(getattr(evt, "offset_ms", 0) or 0) == 0
                                        and int(getattr(evt, "sync_point_ms", 0) or 0) > 0
                                        and evt.anchor_word_id == first_wid
                                    ):
                                        ev_s, _ = self.resolve_event_timeline_window(project, evt)
                                        if ev_s < min_sfx_start_ms:
                                            min_sfx_start_ms = ev_s
                                break
                    lead_ms = min(1500, max(0, abs_start_ms - min_sfx_start_ms))
                    if lead_ms > 0:
                        lead_samples = int(self.sr * (lead_ms / 1000.0))
                        if lead_samples > 0:
                            bg_start_ms = abs_start_ms - lead_ms
                            v_for_bg = np.vstack([np.zeros((lead_samples, 2), dtype=np.float32), v_slice])

                bg_slice = self._render_bg_slice_for_window(project, bg_start_ms, v_for_bg)
                if voice_silenced_by_solo:
                    v_slice = np.zeros_like(v_slice)
                v_padded = np.vstack([np.zeros((lead_samples, 2), dtype=np.float32), v_slice]) if lead_samples > 0 else v_slice
                play_buf = self._apply_project_master_stage(project, v_padded + bg_slice)
                has_bg_audio = True
            else:
                voice_bus, bg_bus, _ = self.render_full_mix(project)
                master = self._apply_project_master_stage(project, voice_bus + bg_bus)
                start_sample = min(master.shape[0], max(0, int(self.sr * (abs_start_ms / 1000.0))))
                line_end_sample = min(master.shape[0], int(self.sr * (line.end_ms / 1000.0)))
                if duration_ms is not None and duration_ms > 0:
                    line_end_sample = min(line_end_sample, start_sample + int(self.sr * (duration_ms / 1000.0)))
                play_buf = master[start_sample : max(start_sample, line_end_sample)]
                has_bg_audio = bool(play_buf.shape[0] > 0 and float(np.max(np.abs(play_buf))) > 1e-6)

            played_duration_ms = max(50, int((play_buf.shape[0] / float(self.sr)) * 1000.0))
            if play_buf.shape[0] > 0:
                self._pb_context = {"cursor_ms": abs_start_ms, "duration_ms": duration_ms, "mode": "LINE_ONLY", "line_id": line.id, "word_id": word.id if word else None, "loop": bool(loop)}
                self._route_and_play_playback_buffer(play_buf=play_buf, project=project, abs_start_ms=abs_start_ms, played_duration_ms=played_duration_ms, line=line, rel_word_ms=rel_word_ms, is_line_only=True, loop=loop, preserve_pos_samples=preserve_pos_samples)

            unvoiced_msg = f"Fala de {line.speaker} ainda sem áudio gerado. Pressione G para sintetizar a voz." if no_voice else ""
            return {"ok": True, "is_playing": True, "no_audio_generated": bool(no_voice), "has_background_audio": bool(has_bg_audio), "unvoiced_spoken": unvoiced_msg, "mode": "LINE_ONLY", "line_id": line.id, "word_id": word.id if word else None, "word_text": word.text if word else "", "cursor_ms": abs_start_ms, "line_end_ms": line.start_ms + rel_word_ms + played_duration_ms, "played_duration_ms": played_duration_ms, "loop": bool(loop), "spoken": (f"Reproduzindo fala de {line.speaker} a partir de '{word.text}'." if word else f"Reproduzindo fala de {line.speaker}.")}

        # 4. Modo CONTINUOUS (Ctrl+Espaço)
        preroll_hit = False
        if line is not None and rel_word_ms == 0:
            line_word_ids = {w.id for w in line.words}
            for act in project.acts:
                for sc in act.scenes:
                    if any(ln.id == line.id for ln in sc.lines):
                        is_first_in_sc = bool(sc.lines and sc.lines[0].id == line.id)
                        for evt in getattr(sc, "scene_events", []) or []:
                            if not getattr(evt, "muted", False):
                                has_preroll_off = int(getattr(evt, "offset_ms", 0) or 0) < 0
                                has_scene_pre = is_first_in_sc and evt.layer in (StemLayer.AMBIENCE, StemLayer.MUSIC) and int(getattr(sc, "intro_preroll_ms", 0) or 0) > 0
                                if (has_preroll_off or has_scene_pre) and ((evt.anchor_word_id in line_word_ids) or (evt.anchor_word_id is None and is_first_in_sc) or has_scene_pre):
                                    ev_s, _ = self.resolve_event_timeline_window(project, evt)
                                    if ev_s < abs_start_ms:
                                        abs_start_ms = ev_s; preroll_hit = True
                        break
        if not preroll_hit:
            cont_pre = int(getattr(project.settings, "continuous_preroll_ms", 0) or 0)
            if cont_pre > 0 and cursor_ms is not None and duration_ms is None:
                abs_start_ms = max(0, abs_start_ms - min(5000, cont_pre))

        last_line_end_ms = max((ln.end_ms for act in project.acts for sc in act.scenes for ln in sc.lines), default=14000)
        rem_story_ms = max(50, (last_line_end_ms + 350) - abs_start_ms)
        if (self._mix_dirty or self._cached_mix_master is None) and duration_ms is None and rem_story_ms > 18000 and not getattr(self, "_headless_test_stream_disabled", False):
            play_buf = self._render_fast_window(project, abs_start_ms, 15000)
            played_duration_ms = rem_story_ms
            self._pb_context = {"cursor_ms": abs_start_ms, "duration_ms": duration_ms, "mode": "CONTINUOUS", "line_id": line.id if line else None, "word_id": word.id if word else None, "loop": bool(loop)}
            self._route_and_play_playback_buffer(play_buf=play_buf, project=project, abs_start_ms=abs_start_ms, played_duration_ms=played_duration_ms, line=line, rel_word_ms=0, is_line_only=False, loop=loop, preserve_pos_samples=preserve_pos_samples)
            proj_snapshot = project.model_copy(deep=True)
            def _bg_swap(target_abs: int = abs_start_ms, proj_snap: ProjectModel = proj_snapshot) -> None:
                try:
                    with self._render_lock:
                        vb, bgb, _ = self.render_full_mix(proj_snap)
                        mst = self._apply_project_master_stage(proj_snap, vb + bgb)
                    ss = min(mst.shape[0], max(0, int(self.sr * (target_abs / 1000.0))))
                    se = max(ss, min(mst.shape[0], int(self.sr * ((last_line_end_ms + 350) / 1000.0))))
                    full_buf = self._resample_for_stream(np.ascontiguousarray(np.clip(mst[ss:se], -0.99, 0.99), dtype=np.float32))
                    mon_full = self._build_split_monitor_buf(full_buf) if self.split_monitoring_enabled else None
                    if full_buf.shape[0] > 0:
                        with self._pb_lock:
                            if self._pb_buffer is not None and self._pb_abs_start_ms == target_abs and self._pb_context and self._pb_context.get("mode") == "CONTINUOUS":
                                self._pb_buffer = full_buf
                                if self.split_monitoring_enabled and mon_full is not None:
                                    self._monitor_buffer = mon_full
                except Exception as exc:
                    import logging
                    logging.getLogger(__name__).debug("Falha no hot-swap contínuo em segundo plano: %s", exc)
            threading.Thread(target=_bg_swap, daemon=True).start()
            return {"ok": True, "is_playing": True, "mode": "CONTINUOUS", "line_id": line.id if line else None, "word_id": word.id if word else None, "word_text": word.text if word else "", "cursor_ms": abs_start_ms, "played_duration_ms": played_duration_ms, "loop": bool(loop), "spoken": (f"Reproduzindo da palavra '{word.text}' em diante." if word else f"Reproduzindo em {(abs_start_ms / 1000.0):.1f}s em diante.")}

        voice_bus, bg_bus, _ = self.render_full_mix(project)
        master = self._apply_project_master_stage(project, voice_bus + bg_bus)
        start_sample = min(master.shape[0], max(0, int(self.sr * (abs_start_ms / 1000.0))))
        story_end_sample = min(master.shape[0], int(self.sr * ((last_line_end_ms + 350) / 1000.0)))
        end_sample = min(master.shape[0], start_sample + int(self.sr * (duration_ms / 1000.0))) if (duration_ms is not None and duration_ms > 0) else max(start_sample, story_end_sample)
        play_buf = master[start_sample:end_sample]
        played_duration_ms = max(50, int((play_buf.shape[0] / float(self.sr)) * 1000.0))
        if play_buf.shape[0] > 0:
            self._pb_context = {"cursor_ms": abs_start_ms, "duration_ms": duration_ms, "mode": "CONTINUOUS", "line_id": line.id if line else None, "word_id": word.id if word else None, "loop": bool(loop)}
            self._route_and_play_playback_buffer(play_buf=play_buf, project=project, abs_start_ms=abs_start_ms, played_duration_ms=played_duration_ms, line=line, rel_word_ms=0, is_line_only=False, loop=loop, preserve_pos_samples=preserve_pos_samples)
        return {"ok": True, "is_playing": True, "mode": "CONTINUOUS", "line_id": line.id if line else None, "word_id": word.id if word else None, "word_text": word.text if word else "", "cursor_ms": abs_start_ms, "played_duration_ms": played_duration_ms, "loop": bool(loop), "spoken": (f"Reproduzindo da palavra '{word.text}' em diante." if word else f"Reproduzindo em {(abs_start_ms / 1000.0):.1f}s em diante.")}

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
        return int(self._pb_abs_start_ms + (pos * 1000.0) / float(self._stream_sr or self.sr))

    def is_timeline_playing(self) -> bool:
        with self._pb_lock:
            return self._pb_buffer is not None and self._pb_abs_start_ms is not None

    def stop_playback(self, project: Optional[ProjectModel] = None) -> Dict[str, Any]:
        if project is not None:
            project.is_playing = False
        with self._pb_lock:
            position_ms = self._compute_position_ms_unlocked()
            self._pb_buffer = None
            self._pb_pos = 0
            self._pb_abs_start_ms = None
            self._pb_loop = False
            self._pb_context = None
            self._monitor_buffer = None
            self._monitor_pos = 0

        found_line: Optional[DialogueLine] = None
        found_word: Optional[WordToken] = None
        if position_ms is not None and project is not None:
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

        cur_val = project.cursor_ms if project is not None else 0
        return {
            "ok": True,
            "is_playing": False,
            "cursor_ms": cur_val,
            "line_id": found_line.id if found_line else None,
            "word_id": found_word.id if found_word else None,
            "word_text": found_word.text if found_word else "",
            "spoken": f"Pausado em {(cur_val / 1000.0):.1f}s.",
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

    def _resample_for_stream(self, buf: np.ndarray) -> np.ndarray:
        target_sr = int(getattr(self, "_stream_sr", self.sr) or self.sr)
        if target_sr == self.sr or buf.size == 0:
            return buf
        g = math.gcd(target_sr, self.sr)
        up, down = target_sr // g, self.sr // g
        if max(up, down) > 2048:
            frac = Fraction(target_sr, self.sr).limit_denominator(1024)
            up, down = frac.numerator, frac.denominator
        if up == down:
            return buf
        return np.ascontiguousarray(signal.resample_poly(buf, up, down, axis=0), dtype=np.float32)

    def _build_split_monitor_buf(self, out_buf: np.ndarray) -> np.ndarray:
        mon_buf = out_buf.copy()
        sr_eff = int(getattr(self, "_stream_sr", self.sr) or self.sr)
        delay_samples = int(sr_eff * 0.003)
        if delay_samples > 0 and mon_buf.shape[0] > delay_samples:
            mon_buf[:delay_samples, 1] = 0.0
            mon_buf[delay_samples:, 1] = out_buf[:-delay_samples, 1]
        return mon_buf

    def _route_and_play_playback_buffer(self, play_buf: np.ndarray, project: ProjectModel, abs_start_ms: int, played_duration_ms: int, line: Optional[DialogueLine] = None, rel_word_ms: int = 0, is_line_only: bool = True, loop: bool = False, preserve_pos_samples: Optional[int] = None) -> None:
        """Fiação acústica limpa mantendo proteção contra clipping e Split-Monitoring."""
        if play_buf.shape[0] == 0:
            return

        out_buf = ensure_stereo_f32(np.clip(play_buf.copy(), -0.99, 0.99))
        if self.split_monitoring_enabled:
            mon_buf = self._build_split_monitor_buf(out_buf)
            self._play_buffer_nonblocking(
                out_buf, monitor_buf=mon_buf, abs_start_ms=abs_start_ms,
                loop=loop, preserve_pos_samples=preserve_pos_samples,
            )
        else:
            self._play_buffer_nonblocking(
                out_buf, abs_start_ms=abs_start_ms, loop=loop, preserve_pos_samples=preserve_pos_samples,
            )

    def _play_buffer_nonblocking(
        self,
        stereo_buf: np.ndarray,
        monitor_buf: Optional[np.ndarray] = None,
        abs_start_ms: Optional[int] = None,
        loop: bool = False,
        preserve_pos_samples: Optional[int] = None,
    ) -> None:
        """Troca o buffer do OutputStream persistente (sem sd.play/sd.stop)."""
        if stereo_buf.size == 0:
            return
        if HAS_SOUNDDEVICE and not getattr(self, "_headless_test_stream_disabled", False) and self.main_output_device_id is None:
            cur_def = sd.default.device[1] if isinstance(sd.default.device, (list, tuple)) and len(sd.default.device) > 1 else None
            if cur_def is not None and int(cur_def) >= 0 and getattr(self, "_opened_default_out_dev", cur_def) != cur_def:
                self._init_persistent_stream()
        if self._stream is None or not getattr(self._stream, "active", False):
            self._init_persistent_stream()
        buf_copy = self._resample_for_stream(ensure_stereo_f32(stereo_buf))
        mon_copy = None
        if self.split_monitoring_enabled:
            if monitor_buf is not None and monitor_buf.size > 0:
                mon_copy = self._resample_for_stream(ensure_stereo_f32(monitor_buf))
            else:
                mon_copy = buf_copy.copy()
        with self._pb_lock:
            self._pb_buffer = buf_copy
            self._pb_pos = max(0, min(int(preserve_pos_samples), buf_copy.shape[0] - 1)) if (preserve_pos_samples is not None and buf_copy.shape[0] > 0) else 0
            self._pb_abs_start_ms = int(abs_start_ms) if abs_start_ms is not None else None
            self._pb_loop = bool(loop)

            if self.split_monitoring_enabled and mon_copy is not None:
                self._monitor_buffer = mon_copy
                self._monitor_pos = max(0, min(int(preserve_pos_samples), mon_copy.shape[0] - 1)) if (preserve_pos_samples is not None and mon_copy.shape[0] > 0) else 0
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
            same_line = line_id is None or ctx.get("line_id") == line_id
            if same_line:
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
            # O cursor já mudou para outra fala: limpa a reprodução anterior sem puxar a seleção para trás
            with self._pb_lock:
                self._pb_buffer = None
                self._pb_pos = 0
                self._pb_abs_start_ms = None
                self._pb_loop = False
                self._pb_context = None
                self._monitor_buffer = None
                self._monitor_pos = 0
            project.is_playing = False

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
        preview_buf = self._apply_project_master_stage(project, v_slice + bg_slice)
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
    def _apply_fade_edges_stereo(seg: np.ndarray, sr: int, fade_ms: float = 12.0) -> np.ndarray:
        n = seg.shape[0]
        f = min(n // 4, max(4, int(sr * fade_ms / 1000.0)))
        if f <= 0:
            return seg
        out = seg.copy()
        ramp = (0.5 * (1.0 - np.cos(np.pi * np.linspace(0.0, 1.0, f, dtype=np.float32))))[:, None]
        out[:f] *= ramp
        out[-f:] *= ramp[::-1]
        return out

    def _detect_segment_acoustic_onset_samp(self, seg: np.ndarray, expected_samp: int, max_search_ms: float = 220.0) -> int:
        return detect_segment_acoustic_onset_samp(seg, self.sr, expected_samp, max_search_ms=max_search_ms)

    def _calibrate_track_words_from_cache_and_audio(
        self,
        src_path: str,
        sig: np.ndarray,
        src_w: List[WordToken],
        t_base: int,
    ) -> List[WordToken]:
        out_w = [w.model_copy(deep=True) for w in src_w]
        if not out_w:
            return out_w
        p_obj = Path(src_path) if src_path else None
        is_offline_synth = bool(p_obj and p_obj.name.startswith("offline_"))
        has_valid_meta_json = False
        # Se for um take neural do cache ElevenLabs com metadado .json intacto, restaura os tempos relativos originais
        if p_obj and not is_offline_synth:
            meta_json = p_obj.with_suffix(".json")
            if meta_json.exists():
                try:
                    meta = json.loads(meta_json.read_text(encoding="utf-8"))
                    m_words = meta.get("words") or []
                    if len(m_words) == len(out_w):
                        dur_wav_ms = max(200, int(round(sig.shape[0] * 1000.0 / self.sr)))
                        for idx, mw in enumerate(m_words):
                            rs = max(0, min(dur_wav_ms - 40, int(mw.get("rel_start_ms", 0))))
                            re_ms = max(rs + 40, min(dur_wav_ms, int(mw.get("rel_end_ms", rs + 80))))
                            out_w[idx].start_ms = t_base + rs
                            out_w[idx].end_ms = t_base + re_ms
                        has_valid_meta_json = True
                except Exception as _exc:
                    _ = _exc
        # Corrige atraso de timestamp da 1ª palavra causado por tags iniciais ([warm, ...]) sem esmagar a duração em respiração prévia
        if not is_offline_synth and sig.shape[0] > int(self.sr * 0.12):
            w0_rel_s = max(0, out_w[0].start_ms - t_base)
            w0_rel_e = max(w0_rel_s + 60, out_w[0].end_ms - t_base)
            search_limit_ms = max(450.0, float(w0_rel_e))
            first_onset_samp = self._detect_segment_acoustic_onset_samp(sig, int(self.sr * w0_rel_s / 1000.0), max_search_ms=search_limit_ms)
            first_voice_ms = int(round(first_onset_samp * 1000.0 / self.sr))
            if has_valid_meta_json:
                # Quando o JSON da ElevenLabs existe, só antecipa/atrasa o início da 1ª palavra se a energia real da palavra divergir, preservando rel_end_ms
                if first_voice_ms > w0_rel_s + 60 and first_voice_ms < w0_rel_e - 50:
                    out_w[0].start_ms = t_base + first_voice_ms
                elif first_voice_ms < w0_rel_s - 40 and (w0_rel_s - first_voice_ms) <= 350:
                    out_w[0].start_ms = t_base + first_voice_ms
            elif abs(w0_rel_s - first_voice_ms) > 25:
                orig_dur = max(120, w0_rel_e - w0_rel_s)
                out_w[0].start_ms = t_base + first_voice_ms
                if len(out_w) >= 2:
                    w1_rel_s = max(first_voice_ms + 120, out_w[1].start_ms - t_base)
                    out_w[0].end_ms = t_base + min(w1_rel_s - 20, first_voice_ms + orig_dur)
                else:
                    out_w[0].end_ms = max(out_w[0].start_ms + 120, out_w[0].end_ms)
        return out_w

    def _has_clear_acoustic_valley_across_tracks(
        self,
        track_raws: List[np.ndarray],
        track_words_list: List[List[WordToken]],
        s0: int,
        w_idx: int,
    ) -> bool:
        return has_clear_acoustic_valley_across_tracks(self.sr, track_raws, track_words_list, s0, w_idx)

    @classmethod
    def _build_chorus_word_groups(
        cls,
        words: List[WordToken],
        idx_a: int,
        idx_b: int,
        technique: str,
        track_raws: Optional[List[np.ndarray]] = None,
        track_words_list: Optional[List[List[WordToken]]] = None,
        s0: int = 0,
        engine_self: Optional["AudioEngine"] = None,
    ) -> List[Tuple[int, int]]:
        sr = int(getattr(engine_self, "sr", 44100) or 44100)
        return build_chorus_word_groups(
            words, idx_a, idx_b, technique, sr=sr,
            track_raws=track_raws, track_words_list=track_words_list, s0=s0,
        )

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
                    raw_u = self._load_wav_cached(str(trk.unaligned_audio_path))
                    if trk.unaligned_words:
                        t_base = line.start_ms + int(getattr(trk, "time_offset_ms", 0) or 0)
                        u_words = [w.model_copy(deep=True) for w in trk.unaligned_words]
                        first_rel_ref = max(0, min(500, (words[0].start_ms - line.start_ms) if words else 80))
                        if u_words and (u_words[0].start_ms < t_base or (u_words[0].start_ms - t_base) > 1200):
                            shift_u = (t_base + first_rel_ref) - u_words[0].start_ms
                            for uw in u_words:
                                uw.start_ms = max(t_base, uw.start_ms + shift_u)
                                uw.end_ms = max(uw.start_ms + 40, uw.end_ms + shift_u)
                        if raw_u is not None and raw_u.shape[0] > 0:
                            u_words = self._calibrate_track_words_from_cache_and_audio(
                                str(trk.unaligned_audio_path), raw_u, u_words, t_base
                            )
                            trk.unaligned_words = [w.model_copy(deep=True) for w in u_words]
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

        # Carrega sempre o áudio fonte e palavras do backup limpo unaligned_* quando disponível
        track_raws: List[np.ndarray] = []
        track_words_list: List[List[WordToken]] = []
        track_is_offline: List[bool] = []
        valid_tracks: List[VoiceTrack] = []
        for trk in enabled_tracks:
            src_path = (
                trk.unaligned_audio_path
                if (trk.unaligned_audio_path and Path(trk.unaligned_audio_path).exists())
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
                if (trk.unaligned_words and len(trk.unaligned_words) == len(words))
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
            src_w = self._calibrate_track_words_from_cache_and_audio(str(src_path), raw_t, src_w, t_base)
            trk.unaligned_words = [w.model_copy(deep=True) for w in src_w]
            valid_tracks.append(trk)
            track_raws.append(raw_t)
            track_words_list.append(src_w)
            track_is_offline.append(Path(str(src_path)).name.startswith("offline_"))

        if len(valid_tracks) < 2:
            return {"ok": False, "line_id": line.id, "spoken": "Não há áudios suficientes nas faixas para alinhar."}

        n_tracks = len(valid_tracks)
        s0 = line.start_ms
        groups = self._build_chorus_word_groups(
            words,
            idx_a,
            idx_b,
            resolved_tech,
            track_raws=track_raws,
            track_words_list=track_words_list,
            s0=s0,
            engine_self=self,
        )
        n_groups = len(groups)
        macro_phrases = (
            list(groups)
            if resolved_tech == "PHRASES"
            else self._build_chorus_word_groups(
                words,
                idx_a,
                idx_b,
                "PHRASES",
                track_raws=track_raws,
                track_words_list=track_words_list,
                s0=s0,
                engine_self=self,
            )
        )
        n_macros = len(macro_phrases)
        punct_Tuple = (",", ".", "!", "?", ";", ":", "…", "—")

        # Cortes físicos existem SOMENTE antes de idx_a, entre macro-frases (pontuação/pausa) e após idx_b
        split_samps = [[0] * (n_macros + 1) for _ in range(n_tracks)]
        lead_breath_segs: List[Optional[np.ndarray]] = [None] * n_tracks
        lead_breath_onsets: List[int] = [0] * n_tracks
        for ti in range(n_tracks):
            sig = track_raws[ti]
            tw = track_words_list[ti]
            if idx_a == 0:
                w0_s_ms = max(0.0, float(tw[0].start_ms - s0))
                w0_e_ms = max(w0_s_ms + 80.0, float(tw[0].end_ms - s0))
                mono_t = 0.5 * (sig[:, 0] + sig[:, 1]) if sig.ndim > 1 else sig
                win_b = max(16, int(self.sr * 0.012))
                if mono_t.shape[0] > win_b and w0_s_ms > 180.0:
                    env_t = np.sqrt(np.convolve(mono_t * mono_t, np.ones(win_b, dtype=np.float32) / win_b, mode="valid"))
                    search_lim = min(env_t.size, int(self.sr * (max(450.0, w0_e_ms) / 1000.0)))
                    pk_t = float(np.max(env_t[:search_lim])) if search_lim > 0 else 0.0
                    th_v = max(0.035, min(0.075, pk_t * 0.24))
                    sust_v = max(1, int(self.sr * 0.035))
                    vowel_s = int(self.sr * (w0_s_ms / 1000.0))
                    for c_idx in np.where(env_t[:search_lim] >= th_v)[0]:
                        if float(np.mean(env_t[int(c_idx) : min(env_t.size, int(c_idx) + sust_v)])) >= th_v * 0.85:
                            vowel_s = int(c_idx)
                            break
                    word_cut = min(env_t.size - 1, max(0, vowel_s))
                    while word_cut > 0 and env_t[word_cut] > 0.0032:
                        word_cut -= 1
                    pre_lim = max(0, word_cut - int(self.sr * 0.015))
                    b_cands = np.where(env_t[:pre_lim] >= 0.0030)[0] if pre_lim > 0 else np.array([], dtype=int)
                    if b_cands.size > 0 and word_cut > int(self.sr * 0.16):
                        b_s = max(0, int(b_cands[0]) - int(self.sr * 0.025))
                        b_e = min(word_cut, int(b_cands[-1]) + int(self.sr * 0.030))
                        zc_cut = self.dsp.find_nearest_zero_crossing(sig, word_cut, search_window_ms=12)
                        zc_bs = self.dsp.find_nearest_zero_crossing(sig, b_s, search_window_ms=12)
                        zc_be = min(zc_cut, self.dsp.find_nearest_zero_crossing(sig, b_e, search_window_ms=12))
                        if zc_be > zc_bs + int(self.sr * 0.06):
                            lead_breath_segs[ti] = self._apply_fade_edges_stereo(sig[zc_bs:zc_be, :2], self.sr, fade_ms=12.0)
                            lead_breath_onsets[ti] = max(0, int(b_cands[0]) - zc_bs)
                            split_samps[ti][0] = zc_cut
                        else:
                            split_samps[ti][0] = zc_cut
                    elif w0_s_ms > 240.0:
                        split_samps[ti][0] = self._find_quiet_zero_crossing(
                            sig, max(0.0, w0_s_ms - 180.0), max(20.0, w0_s_ms - 40.0)
                        )
                    else:
                        split_samps[ti][0] = 0
                else:
                    split_samps[ti][0] = 0
            else:
                split_samps[ti][0] = find_phrase_valley_cut_sample(
                    sig, self.sr, tw[idx_a - 1].start_ms - s0, tw[idx_a - 1].end_ms - s0,
                    tw[idx_a].start_ms - s0, tw[idx_a].end_ms - s0,
                )

            if idx_b >= len(words) - 1:
                split_samps[ti][n_macros] = sig.shape[0]
            else:
                split_samps[ti][n_macros] = find_phrase_valley_cut_sample(
                    sig, self.sr, tw[idx_b].start_ms - s0, tw[idx_b].end_ms - s0,
                    tw[idx_b + 1].start_ms - s0, tw[idx_b + 1].end_ms - s0,
                )

            for mi in range(1, n_macros):
                p_idx = macro_phrases[mi - 1][1]
                n_idx = macro_phrases[mi][0]
                cut_s = find_phrase_valley_cut_sample(
                    sig, self.sr, tw[p_idx].start_ms - s0, tw[p_idx].end_ms - s0,
                    tw[n_idx].start_ms - s0, tw[n_idx].end_ms - s0,
                )
                split_samps[ti][mi] = max(split_samps[ti][mi - 1] + 1, min(split_samps[ti][n_macros], cut_s))

        # Extrai cada macro-frase contínua e aplica WSOLA sem cortes internos (em frases ou sub-blocos)
        seg_list: List[List[np.ndarray]] = [[np.zeros((0, 2), dtype=np.float32)] * n_macros for _ in range(n_tracks)]
        onset_samps = [[0] * n_macros for _ in range(n_tracks)]
        macro_word_rel_spans: List[List[List[Tuple[int, int]]]] = [[[] for _ in range(n_macros)] for _ in range(n_tracks)]

        for mi, (m_a, m_b) in enumerate(macro_phrases):
            raw_segs: List[np.ndarray] = []
            for ti in range(n_tracks):
                sig = track_raws[ti]
                tw = track_words_list[ti]
                sa = split_samps[ti][mi]
                sb = max(sa + 1, split_samps[ti][mi + 1])
                raw_seg = sig[sa:sb, :2].copy()
                raw_segs.append(raw_seg)
                w_start_samp = int(self.sr * max(0, tw[m_a].start_ms - s0) / 1000.0)
                expected_rel = max(0, min(raw_seg.shape[0] // 2, w_start_samp - sa))
                if not track_is_offline[ti]:
                    ac_rel = self._detect_segment_acoustic_onset_samp(raw_seg, expected_rel, max_search_ms=180.0)
                    onset_samps[ti][mi] = max(0, min(raw_seg.shape[0] // 2, ac_rel))
                else:
                    onset_samps[ti][mi] = expected_rel

            sub_groups = [g for g in groups if g[0] >= m_a and g[1] <= m_b]
            if not sub_groups:
                sub_groups = [(m_a, m_b)]

            if resolved_tech == "PHRASES" or len(sub_groups) <= 1:
                post_lens = [max(1, raw_segs[ti].shape[0] - onset_samps[ti][mi]) for ti in range(n_tracks)]
                target_post_len = int(round(float(np.median(post_lens))))
                for ti in range(n_tracks):
                    sa = split_samps[ti][mi]
                    on_s = onset_samps[ti][mi]
                    lead_part = raw_segs[ti][:on_s]
                    body_part = raw_segs[ti][on_s:]
                    tw = track_words_list[ti]
                    orig_body_len = max(1, body_part.shape[0])
                    if not track_is_offline[ti] and orig_body_len >= int(self.sr * 0.14):
                        warped_body = wsola_time_scale_stereo(
                            body_part, self.sr, target_post_len, min_ratio=0.80, max_ratio=1.24
                        )
                    else:
                        warped_body = body_part
                    scale_r = float(warped_body.shape[0]) / float(orig_body_len)
                    full_seg = np.vstack([lead_part, warped_body]) if lead_part.shape[0] > 0 else warped_body
                    seg_list[ti][mi] = self._apply_fade_edges_stereo(full_seg, self.sr, fade_ms=8.0)
                    # Mapeia posições relativas ao ataque on_s após o ajuste WSOLA
                    w_spans: List[Tuple[int, int]] = []
                    w0_ref_samp = max(0, min(on_s, int(self.sr * max(0, tw[m_a].start_ms - s0) / 1000.0) - sa))
                    body_end_rel_ms = int(round(full_seg.shape[0] * 1000.0 / self.sr))
                    for w_idx in range(m_a, m_b + 1):
                        ws_samp = int(self.sr * max(0, tw[w_idx].start_ms - s0) / 1000.0) - sa
                        we_samp = int(self.sr * max(0, tw[w_idx].end_ms - s0) / 1000.0) - sa
                        ws_rel = 0 if w_idx == m_a else max(0, ws_samp - on_s)
                        we_rel = max(ws_rel + 1, we_samp - on_s)
                        ws_new_ms = int(round((on_s + ws_rel * scale_r) * 1000.0 / self.sr))
                        we_new_ms = min(body_end_rel_ms, int(round((on_s + we_rel * scale_r) * 1000.0 / self.sr)))
                        if w_idx == m_a and w0_ref_samp == on_s:
                            ws_new_ms = int(round(on_s * 1000.0 / self.sr))
                        w_spans.append((ws_new_ms, max(ws_new_ms + 35, we_new_ms)))
                    macro_word_rel_spans[ti][mi] = w_spans
            else:
                # SUBBLOCKS: WSOLA contínuo guiado pelas âncoras exatas dos sub-blocos internos (zero cortes/buracos)
                track_anchors: List[List[int]] = []
                for ti in range(n_tracks):
                    sa = split_samps[ti][mi]
                    on_s = onset_samps[ti][mi]
                    body_len = max(1, raw_segs[ti].shape[0] - on_s)
                    tw = track_words_list[ti]
                    anc = [0]
                    for s_i in range(1, len(sub_groups)):
                        sub_first_w = sub_groups[s_i][0]
                        w_samp = int(self.sr * max(0, tw[sub_first_w].start_ms - s0) / 1000.0) - sa
                        rel_b = max(anc[-1] + int(self.sr * 0.04), min(body_len - int(self.sr * 0.04), w_samp - on_s))
                        anc.append(rel_b)
                    anc.append(body_len)
                    track_anchors.append(anc)

                target_anchors: List[int] = [0]
                for s_i in range(len(sub_groups)):
                    sub_durs = [max(1, track_anchors[ti][s_i + 1] - track_anchors[ti][s_i]) for ti in range(n_tracks)]
                    target_anchors.append(target_anchors[-1] + int(round(float(np.median(sub_durs)))))

                for ti in range(n_tracks):
                    sa = split_samps[ti][mi]
                    on_s = onset_samps[ti][mi]
                    lead_part = raw_segs[ti][:on_s]
                    body_part = raw_segs[ti][on_s:]
                    tw = track_words_list[ti]
                    if not track_is_offline[ti] and body_part.shape[0] >= int(self.sr * 0.14):
                        warped_body, reached = warp_phrase_by_internal_subblocks(
                            body_part, self.sr, track_anchors[ti], target_anchors, max_ratio_dev=0.35
                        )
                    else:
                        warped_body, reached = body_part, list(track_anchors[ti])
                    full_seg = np.vstack([lead_part, warped_body]) if lead_part.shape[0] > 0 else warped_body
                    seg_list[ti][mi] = self._apply_fade_edges_stereo(full_seg, self.sr, fade_ms=8.0)

                    in_pts = np.asarray(track_anchors[ti], dtype=np.float64)
                    out_pts = np.asarray(reached, dtype=np.float64)
                    body_end_rel_ms = int(round(full_seg.shape[0] * 1000.0 / self.sr))
                    w_spans = []
                    for w_idx in range(m_a, m_b + 1):
                        ws_raw = (int(self.sr * max(0, tw[w_idx].start_ms - s0) / 1000.0) - sa) - on_s
                        we_raw = (int(self.sr * max(0, tw[w_idx].end_ms - s0) / 1000.0) - sa) - on_s
                        ws_in = 0.0 if w_idx == m_a else max(0.0, float(ws_raw))
                        we_in = max(ws_in + 10.0, float(we_raw))
                        ws_out = float(np.interp(ws_in, in_pts, out_pts))
                        we_out = float(np.interp(we_in, in_pts, out_pts))
                        ws_new_ms = int(round((on_s + ws_out) * 1000.0 / self.sr))
                        we_new_ms = min(body_end_rel_ms, int(round((on_s + we_out) * 1000.0 / self.sr)))
                        w_spans.append((ws_new_ms, max(ws_new_ms + 35, we_new_ms)))
                    macro_word_rel_spans[ti][mi] = w_spans

        # Calcula posições sincronizadas de ataque (respiração inicial + macro-frases)
        breath_target_onset_samp = 0
        has_lead_breath = idx_a == 0 and any(b is not None and b.shape[0] > 0 for b in lead_breath_segs)
        if has_lead_breath:
            breath_target_onset_samp = int(self.sr * 0.035) + int(
                np.max([lead_breath_onsets[ti] for ti in range(n_tracks) if lead_breath_segs[ti] is not None])
            )
            breath_block_end_samp = max(
                breath_target_onset_samp - lead_breath_onsets[ti] + lead_breath_segs[ti].shape[0]
                for ti in range(n_tracks)
                if lead_breath_segs[ti] is not None
            )
            first_onset_samp = (
                breath_block_end_samp
                + int(self.sr * 0.045)
                + int(np.max([onset_samps[ti][0] for ti in range(n_tracks)]))
            )
        elif idx_a == 0:
            first_onset_samp = int(np.max([onset_samps[ti][0] for ti in range(n_tracks)]))
        else:
            first_onset_samp = int(np.max([split_samps[ti][0] + onset_samps[ti][0] for ti in range(n_tracks)]))

        macro_onset_positions: List[int] = []
        cursor_onset_samp = first_onset_samp
        for mi in range(n_macros):
            macro_onset_positions.append(cursor_onset_samp)
            post_lengths = [seg_list[ti][mi].shape[0] - onset_samps[ti][mi] for ti in range(n_tracks)]
            if mi + 1 < n_macros:
                raw_gaps_ms = [
                    max(0.0, float(track_words_list[ti][macro_phrases[mi + 1][0]].start_ms - track_words_list[ti][macro_phrases[mi][1]].end_ms))
                    for ti in range(n_tracks)
                ]
                med_gap_ms = float(np.median(raw_gaps_ms)) if raw_gaps_ms else 90.0
                pause_samp = int(self.sr * max(70.0, min(320.0, med_gap_ms)) / 1000.0)
                next_max_lead = int(np.max([onset_samps[ti][mi + 1] for ti in range(n_tracks)]))
                min_no_overlap_step = int(np.max(post_lengths)) + next_max_lead + int(self.sr * 0.008)
                cursor_onset_samp += max(min_no_overlap_step, int(np.max(post_lengths)) + pause_samp)

        aligned_region_end_samp = max(
            macro_onset_positions[mi] - onset_samps[ti][mi] + seg_list[ti][mi].shape[0]
            for mi in range(n_macros)
            for ti in range(n_tracks)
        )

        ts_ms = int(time.time() * 1000)
        new_canonical_words = [w.model_copy(deep=True) for w in words]

        # Reconstrói o WAV individual e os WordTokens de cada faixa
        for ti, trk in enumerate(valid_tracks):
            sig = track_raws[ti]
            tw = [w.model_copy(deep=True) for w in track_words_list[ti]]
            pre_sig = sig[: split_samps[ti][0], :2] if idx_a > 0 else np.zeros((0, 2), dtype=np.float32)
            post_sig = sig[split_samps[ti][n_macros] :, :2]
            out_len = max(aligned_region_end_samp, pre_sig.shape[0]) + post_sig.shape[0]
            out_buf = np.zeros((out_len, 2), dtype=np.float32)

            if pre_sig.shape[0] > 0:
                out_buf[: pre_sig.shape[0]] += self._apply_fade_edges_stereo(pre_sig, self.sr, fade_ms=4.0)
            elif has_lead_breath and lead_breath_segs[ti] is not None:
                b_seg = lead_breath_segs[ti]
                b_pos = max(0, breath_target_onset_samp - lead_breath_onsets[ti])
                if b_pos + b_seg.shape[0] <= out_buf.shape[0]:
                    out_buf[b_pos : b_pos + b_seg.shape[0]] += b_seg

            for mi, (m_a, m_b) in enumerate(macro_phrases):
                g_onset = macro_onset_positions[mi]
                seg = seg_list[ti][mi]
                start_p = max(0, g_onset - onset_samps[ti][mi])
                out_buf[start_p : start_p + seg.shape[0]] += seg
                seg_start_ms = int(round(start_p * 1000.0 / self.sr))
                for offset_k, w_idx in enumerate(range(m_a, m_b + 1)):
                    rel_s_ms, rel_e_ms = macro_word_rel_spans[ti][mi][offset_k]
                    tw[w_idx].start_ms = max(s0, s0 + seg_start_ms + rel_s_ms)
                    tw[w_idx].end_ms = max(tw[w_idx].start_ms + 35, s0 + seg_start_ms + rel_e_ms)

            if post_sig.shape[0] > 0:
                out_buf[aligned_region_end_samp : aligned_region_end_samp + post_sig.shape[0]] += (
                    self._apply_fade_edges_stereo(post_sig, self.sr, fade_ms=6.0)
                )
                old_post_start_ms = int(round(split_samps[ti][n_macros] * 1000.0 / self.sr))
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
            mirror_dir = self.base_dir / "assets" / "elevenlabs_cache" / "takes"
            mirror_dir.mkdir(parents=True, exist_ok=True)
            sf.write(str(mirror_dir / dest_path.name), out_buf, self.sr, subtype="FLOAT")
            self._wav_ram_cache[str(dest_path)] = out_buf

            trk.audio_file_path = str(dest_path)
            trk.audio_path = str(dest_path)
            trk.cache_hash = None
            trk.duration_ms = int(round(out_buf.shape[0] * 1000.0 / self.sr))
            trk.words = tw

        # Atualiza line.words com os tempos sincronizados das faixas alinhadas (usando max no end_ms para não cortar a voz mais longa em seleções)
        for w_idx in range(len(new_canonical_words)):
            avg_s = int(round(np.min([t.words[w_idx].start_ms for t in valid_tracks])))
            max_e = int(round(np.max([t.words[w_idx].end_ms for t in valid_tracks])))
            if w_idx + 1 < len(new_canonical_words):
                next_min_s = int(round(np.min([t.words[w_idx + 1].start_ms for t in valid_tracks])))
                if max_e > next_min_s and next_min_s > avg_s + 40:
                    max_e = next_min_s
            new_canonical_words[w_idx].start_ms = max(s0, avg_s)
            new_canonical_words[w_idx].end_ms = max(new_canonical_words[w_idx].start_ms + 40, max_e)

        line.words = new_canonical_words
        if not is_full_line and getattr(project, "selection_start_ms", None) is not None and getattr(project, "selection_end_ms", None) is not None:
            project.selection_start_ms = line.start_ms if idx_a == 0 else line.words[idx_a].start_ms
            project.selection_end_ms = line.words[idx_b].end_ms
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
