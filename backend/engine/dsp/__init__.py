# Role: policy
"""Submódulos puros de análise DSP, Raio-X semântico, LUFS e sondas de mixagem."""

from __future__ import annotations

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

__all__ = [
    "analyze_semantic_xray_for_sr",
    "apply_eq_band_solo_for_sr",
    "apply_true_peak_limiter_for_sr",
    "detect_sync_point_ms",
    "find_nearest_zero_crossing_for_sr",
    "get_k_weighting_filters_for_sr",
    "measure_integrated_lufs_for_sr",
    "measure_mix_health_for_sr",
    "measure_true_peak_for_sr",
    "normalize_lufs_for_sr",
    "sanitize_finite_audio",
    "sanitize_sample_rate",
    "synthesize_gain_reduction_probe_for_sr",
]
