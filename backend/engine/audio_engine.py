# Role: service
"""Fachada fina do Motor de Áudio Elástico compondo os mixins e políticas de backend/engine/audio/."""

from __future__ import annotations

from collections import deque
from pathlib import Path
import threading
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
import soundfile as sf

from backend.engine.audio import (
    AnchoredEventsMixin,
    AudioImportMixin,
    AudioRecordingMixin,
    AudioTransportMixin,
    AuditionRenderMixin,
    BatchCleanupMixin,
    ChorusAlignMixin,
    DeviceRegistryMixin,
    DramaticPauseMixin,
    MixRenderMixin,
    PlaybackRefreshMixin,
    PlaybackStoryMixin,
    TimelineSyncMixin,
    WavCacheMixin,
    WindowRenderMixin,
    WordCutMixin,
)
from backend.engine.audio.waveform_splice_policy import bounded_sample_rate
from backend.engine.dsp_analyzer import DspAnalyzer
from backend.engine.event_window_slice_policy import extract_event_raw_window
from backend.engine.lru_wav_cache import LruWavCache
from backend.engine.playback_streamer import PlaybackWindowStreamer
from backend.engine.scene_mix_cache import SceneMixCache
from backend.engine.spatial_painter import SpatialPainter
from backend.engine.vst_host import VstHostEngine

try:
    import sounddevice as sd

    HAS_SOUNDDEVICE = True
except Exception as _exc:
    _ = _exc
    sd = None
    HAS_SOUNDDEVICE = False

MIN_GAIN_DB: float = -60.0
MAX_GAIN_DB: float = 24.0


class AudioEngine(
    AudioTransportMixin,
    DeviceRegistryMixin,
    WavCacheMixin,
    TimelineSyncMixin,
    WordCutMixin,
    BatchCleanupMixin,
    AudioRecordingMixin,
    AudioImportMixin,
    DramaticPauseMixin,
    AnchoredEventsMixin,
    AuditionRenderMixin,
    WindowRenderMixin,
    MixRenderMixin,
    PlaybackStoryMixin,
    PlaybackRefreshMixin,
    ChorusAlignMixin,
):
    """Motor de Áudio Elástico com Ripple, Pin-to-Word, Higiene Vocal e Automação por Palavra."""

    MIN_GAIN_DB: float = MIN_GAIN_DB
    MAX_GAIN_DB: float = MAX_GAIN_DB

    def __init__(self, base_dir: Path, sample_rate: int = 44100) -> None:
        safe_sr = bounded_sample_rate(sample_rate)
        self.base_dir, self.sr = base_dir, safe_sr
        self.dsp = DspAnalyzer(sample_rate=safe_sr)
        self.painter = SpatialPainter(sample_rate=safe_sr)
        self.vst_host = VstHostEngine(sample_rate=safe_sr)
        self.exports_dir = base_dir / "exports"
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        self._wav_ram_cache = LruWavCache(target_sr=safe_sr)
        self._scene_mix_cache = SceneMixCache()
        self._streamer = PlaybackWindowStreamer()
        self._cached_mix_master = self._cached_voice_bus = self._cached_bg_bus = self._cached_report = None
        self._cached_sfx_bus = self._cached_amb_bus = self._cached_music_bus = None
        self._mix_dirty: bool = True
        self._cached_mix_project_id: Optional[str] = None
        self._pb_lock = threading.Lock()
        self._stream_init_lock = threading.RLock()
        self._render_lock = threading.RLock()
        self._stream_sr: int = safe_sr
        self._pb_buffer: Optional[np.ndarray] = None
        self._pb_queue: deque[Tuple[np.ndarray, Optional[int]]] = deque()
        self._pb_pos: int = 0
        self._pb_played_samples: int = 0
        self._pb_stream_gen: int = 0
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


__all__ = [
    "AudioEngine",
    "DspAnalyzer",
    "HAS_SOUNDDEVICE",
    "LruWavCache",
    "MAX_GAIN_DB",
    "MIN_GAIN_DB",
    "PlaybackWindowStreamer",
    "SceneMixCache",
    "SpatialPainter",
    "VstHostEngine",
    "extract_event_raw_window",
    "np",
    "sd",
    "sf",
]
