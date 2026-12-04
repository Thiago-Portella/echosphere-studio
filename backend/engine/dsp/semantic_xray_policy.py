# Role: policy
"""Política pura de orquestração do Raio-X Semântico e detecção impulsiva/transientes."""

from __future__ import annotations

import math
from typing import List, Tuple
import numpy as np

from backend.engine.dsp.semantic_xray_frames_policy import detect_clipping_pauses_and_breaths
from backend.engine.dsp.zero_crossing_policy import sanitize_sample_rate
from backend.engine.true_peak_limiter_policy import coerce_stereo_f32
from backend.models.project import AcousticEventType, AcousticMarker


def _detect_mouth_clicks(
    mono: np.ndarray,
    sr: int,
    line_id: str,
    line_offset_ms: int,
    breath_intervals: List[Tuple[int, int]],
) -> Tuple[List[AcousticMarker], List[int]]:
    safe_sr = sanitize_sample_rate(sr)
    markers: List[AcousticMarker] = []
    total_samples = mono.shape[0]
    click_win_ms = 8
    click_samples = max(32, int(safe_sr * (click_win_ms / 1000.0)))
    click_hop = click_samples // 2
    n_click_frames = max(1, total_samples // click_hop)

    last_click_ms = -100
    click_times: List[int] = []

    for c_idx in range(n_click_frames - 1):
        cs_idx = c_idx * click_hop
        ce_idx = min(total_samples, cs_idx + click_samples)
        c_frame = mono[cs_idx:ce_idx]
        if c_frame.size < 16:
            continue

        c_rms = float(np.sqrt(np.mean(c_frame ** 2))) + 1e-6
        c_peak = float(np.max(np.abs(c_frame)))
        c_peak_db = 20.0 * math.log10(max(c_peak, 1e-6))
        crest_factor = c_peak / c_rms

        var = float(np.var(c_frame)) + 1e-9
        m4 = float(np.mean((c_frame - np.mean(c_frame)) ** 4))
        kurtosis = m4 / (var ** 2)

        t_ms = line_offset_ms + int((cs_idx / float(safe_sr)) * 1000.0)
        if any(bs <= t_ms <= be for bs, be in breath_intervals):
            continue

        if (
            -40.0 <= c_peak_db < -0.3
            and (crest_factor >= 4.0 or kurtosis >= 5.8)
            and (t_ms - last_click_ms >= 40)
        ):
            last_click_ms = t_ms
            click_times.append(t_ms)
            markers.append(
                AcousticMarker(
                    id=f"xray-click-{line_id}-{t_ms}",
                    event_type=AcousticEventType.MOUTH_CLICK,
                    label=f"Clique de boca ({c_peak_db:.1f} dBFS)",
                    start_ms=t_ms,
                    end_ms=t_ms + 25,
                    peak_db=round(c_peak_db, 1),
                    line_id=line_id,
                )
            )
    return markers, click_times


def _detect_transients(
    mono: np.ndarray,
    sr: int,
    line_id: str,
    line_offset_ms: int,
    click_times: List[int],
) -> List[AcousticMarker]:
    safe_sr = sanitize_sample_rate(sr)
    markers: List[AcousticMarker] = []
    total_samples = mono.shape[0]
    trans_win_ms = 15
    trans_hop = max(16, int(safe_sr * (trans_win_ms / 1000.0)))
    n_trans_frames = max(1, total_samples // trans_hop)

    prev_energy_db = -96.0
    last_trans_ms = -150

    for t_idx in range(n_trans_frames):
        ts_idx = t_idx * trans_hop
        te_idx = min(total_samples, (t_idx + 1) * trans_hop)
        t_frame = mono[ts_idx:te_idx]
        if t_frame.size < 16:
            continue

        t_rms = float(np.sqrt(np.mean(t_frame ** 2))) + 1e-6
        t_peak = float(np.max(np.abs(t_frame)))
        curr_energy_db = 20.0 * math.log10(t_rms)
        t_peak_db = 20.0 * math.log10(max(t_peak, 1e-6))
        onset_ms = line_offset_ms + int((ts_idx / float(safe_sr)) * 1000.0)

        delta_db = curr_energy_db - prev_energy_db
        prev_energy_db = curr_energy_db

        is_near_click = any(abs(onset_ms - ct) < 30 for ct in click_times)
        if (
            delta_db >= 11.0
            and curr_energy_db >= -28.0
            and t_peak_db < -0.3
            and not is_near_click
            and (onset_ms - last_trans_ms >= 80)
        ):
            last_trans_ms = onset_ms
            markers.append(
                AcousticMarker(
                    id=f"xray-transient-{line_id}-{onset_ms}",
                    event_type=AcousticEventType.TRANSIENT,
                    label=f"Transiente/Ataque ({t_peak_db:.1f} dBFS)",
                    start_ms=onset_ms,
                    end_ms=onset_ms + 40,
                    peak_db=round(t_peak_db, 1),
                    line_id=line_id,
                )
            )
    return markers


def analyze_semantic_xray_for_sr(
    audio: np.ndarray,
    line_id: str,
    sr: int,
    line_offset_ms: int = 0,
) -> List[AcousticMarker]:
    """Gera marcadores navegáveis (clipping, pausas, respirações, cliques e transientes)."""
    markers: List[AcousticMarker] = []
    if audio is None or np.asarray(audio).size == 0:
        return markers

    stereo, _, _ = coerce_stereo_f32(audio)
    mono = (0.5 * (stereo[:, 0] + stereo[:, 1])).astype(np.float32)
    if mono.shape[0] < 64:
        return markers

    safe_sr = sanitize_sample_rate(sr)
    markers.extend(detect_clipping_pauses_and_breaths(mono, safe_sr, line_id, line_offset_ms))
    breath_intervals = [(m.start_ms, m.end_ms) for m in markers if m.event_type == AcousticEventType.BREATH]
    click_markers, click_times = _detect_mouth_clicks(mono, safe_sr, line_id, line_offset_ms, breath_intervals)
    markers.extend(click_markers)
    markers.extend(_detect_transients(mono, safe_sr, line_id, line_offset_ms, click_times))
    markers.sort(key=lambda m: (m.start_ms, m.end_ms))
    return markers
