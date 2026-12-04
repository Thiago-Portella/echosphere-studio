# Role: policy
"""Fachada de compatibilidade para análise DSP, Raio-X semântico, LUFS e sondas."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from backend.engine.dsp.loudness_lufs_policy import (
    apply_true_peak_limiter_for_sr,
    get_k_weighting_filters_for_sr,
    measure_integrated_lufs_for_sr,
    measure_true_peak_for_sr,
    normalize_lufs_for_sr,
)
from backend.engine.dsp.mix_health_probes_policy import (
    apply_eq_band_solo_for_sr,
    measure_mix_health_for_sr,
    synthesize_gain_reduction_probe_for_sr,
)
from backend.engine.dsp.semantic_xray_policy import analyze_semantic_xray_for_sr
from backend.engine.dsp.zero_crossing_policy import (
    detect_sync_point_ms,
    find_nearest_zero_crossing_for_sr,
    sanitize_finite_audio,
    sanitize_sample_rate,
)
from backend.engine.true_peak_limiter_policy import (
    apply_true_peak_limiter_blockwise,
    coerce_stereo_f32,
    measure_true_peak_blockwise,
)
from backend.models.project import AcousticEventType, AcousticMarker


class DspAnalyzer:
    """
    Raio-X Semântico e Sonificador de Medidores:
    - Detecta automaticamente respirações, pausas longas, cliques de boca, clipping e transientes.
    - Encontra Zero-Crossing para cortes sem estalo (pop/click).
    - Mede LUFS aproximado, True Peak e mascaramento espectral entre Voz e Música/SFX.
    - Sintetiza sonda de compressão (Gain Reduction Probe) e Solo de Banda de EQ.
    """

    def __init__(self, sample_rate: int = 44100) -> None:
        self.sr = sanitize_sample_rate(sample_rate)

    @staticmethod
    def _finite(audio: np.ndarray, dtype: Any = np.float32) -> np.ndarray:
        return sanitize_finite_audio(audio, dtype=dtype)

    def find_nearest_zero_crossing(
        self, audio: np.ndarray, target_sample: int, search_window_ms: int = 15
    ) -> int:
        return find_nearest_zero_crossing_for_sr(
            audio, target_sample, self.sr, search_window_ms=search_window_ms
        )

    def detect_sync_point_ms(self, audio: np.ndarray, sr: int = 44100) -> Tuple[int, float, float]:
        return detect_sync_point_ms(audio, sr=sr)

    def analyze_semantic_xray(
        self,
        audio: np.ndarray,
        line_id: str,
        line_offset_ms: int = 0,
    ) -> List[AcousticMarker]:
        return analyze_semantic_xray_for_sr(
            audio, line_id=line_id, sr=self.sr, line_offset_ms=line_offset_ms
        )

    def get_k_weighting_filters(
        self, fs: Optional[int] = None
    ) -> Tuple[Tuple[np.ndarray, np.ndarray], Tuple[np.ndarray, np.ndarray]]:
        return get_k_weighting_filters_for_sr(self.sr, fs=fs)

    def measure_integrated_lufs(self, audio: np.ndarray, fs: Optional[int] = None) -> float:
        return measure_integrated_lufs_for_sr(audio, self.sr, fs=fs)

    def measure_true_peak(self, audio: np.ndarray, fs: Optional[int] = None) -> Tuple[float, float]:
        return measure_true_peak_for_sr(audio, self.sr, fs=fs)

    def apply_true_peak_limiter(
        self, audio: np.ndarray, ceiling_dbtp: float = -1.0, fs: Optional[int] = None
    ) -> np.ndarray:
        return apply_true_peak_limiter_for_sr(
            audio, self.sr, ceiling_dbtp=ceiling_dbtp, fs=fs
        )

    def normalize_lufs(
        self,
        audio: np.ndarray,
        target_lufs: Optional[float] = -16.0,
        ceiling_dbtp: float = -1.0,
        fs: Optional[int] = None,
    ) -> Tuple[np.ndarray, float, float]:
        return normalize_lufs_for_sr(
            audio, self.sr, target_lufs=target_lufs, ceiling_dbtp=ceiling_dbtp, fs=fs
        )

    def measure_mix_health(
        self,
        voice_bus: np.ndarray,
        bg_bus: np.ndarray,
    ) -> Dict[str, Any]:
        return measure_mix_health_for_sr(voice_bus, bg_bus, self.sr)

    def synthesize_gain_reduction_probe(
        self, gain_reduction_db_curve: np.ndarray, duration_ms: int = 600
    ) -> np.ndarray:
        return synthesize_gain_reduction_probe_for_sr(
            gain_reduction_db_curve, self.sr, duration_ms=duration_ms
        )

    def apply_eq_band_solo(
        self, audio: np.ndarray, center_hz: float, q: float = 3.0
    ) -> np.ndarray:
        return apply_eq_band_solo_for_sr(audio, center_hz, self.sr, q=q)


_default_analyzer = DspAnalyzer()


def get_k_weighting_filters(fs: Optional[int] = None):
    return _default_analyzer.get_k_weighting_filters(fs)


def measure_integrated_lufs(audio: np.ndarray, fs: Optional[int] = None) -> float:
    return _default_analyzer.measure_integrated_lufs(audio, fs)


def measure_true_peak(audio: np.ndarray, fs: Optional[int] = None) -> Tuple[float, float]:
    return _default_analyzer.measure_true_peak(audio, fs)


def apply_true_peak_limiter(
    audio: np.ndarray, fs: Optional[int] = None, ceiling_dbtp: float = -1.0
) -> np.ndarray:
    return _default_analyzer.apply_true_peak_limiter(audio, ceiling_dbtp=ceiling_dbtp, fs=fs)


def normalize_lufs(
    audio: np.ndarray,
    target_lufs: Optional[float] = -16.0,
    ceiling_dbtp: float = -1.0,
    fs: Optional[int] = None,
) -> Tuple[np.ndarray, float, float]:
    return _default_analyzer.normalize_lufs(
        audio, target_lufs=target_lufs, ceiling_dbtp=ceiling_dbtp, fs=fs
    )


def measure_mix_health(voice_bus: np.ndarray, bg_bus: np.ndarray) -> Dict[str, Any]:
    return _default_analyzer.measure_mix_health(voice_bus, bg_bus)


__all__ = [
    "AcousticEventType",
    "AcousticMarker",
    "DspAnalyzer",
    "_default_analyzer",
    "apply_true_peak_limiter",
    "apply_true_peak_limiter_blockwise",
    "coerce_stereo_f32",
    "get_k_weighting_filters",
    "measure_integrated_lufs",
    "measure_mix_health",
    "measure_true_peak",
    "measure_true_peak_blockwise",
    "normalize_lufs",
]
