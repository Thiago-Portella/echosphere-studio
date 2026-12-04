# Role: policy
"""Política pura de detecção de clipping, pausas longas e respirações no Raio-X."""

from __future__ import annotations

import math
from typing import List
import numpy as np
from scipy import signal

from backend.engine.dsp.zero_crossing_policy import sanitize_sample_rate
from backend.models.project import AcousticEventType, AcousticMarker


def detect_clipping_pauses_and_breaths(
    mono: np.ndarray,
    sr: int,
    line_id: str,
    line_offset_ms: int,
) -> List[AcousticMarker]:
    """Analisa janelas de 30ms para detectar clipping, pausas longas e respirações."""
    safe_sr = sanitize_sample_rate(sr)
    markers: List[AcousticMarker] = []
    total_samples = mono.shape[0]
    nyq = safe_sr * 0.5
    high_fric = min(nyq * 0.9, 7000.0)
    low_fric = max(min(1.0, high_fric * 0.25), min(high_fric * 0.85, min(high_fric - 300.0, 2500.0)))
    low_voice = max(min(1.0, nyq * 0.45), min(nyq * 0.9, 1000.0))

    sos_fric = signal.butter(2, [low_fric, high_fric], btype="bandpass", fs=safe_sr, output="sos")
    sos_low = signal.butter(2, low_voice, btype="lowpass", fs=safe_sr, output="sos")

    fric_sig = signal.sosfilt(sos_fric, mono)
    low_sig = signal.sosfilt(sos_low, mono)

    win_ms = 30
    hop_samples = max(1, int(safe_sr * (win_ms / 1000.0)))
    n_frames = max(1, total_samples // hop_samples)

    pause_run_start: int | None = None
    breath_run_start: int | None = None
    breath_peak_db = -96.0

    for idx in range(n_frames):
        s_idx = idx * hop_samples
        e_idx = min(total_samples, (idx + 1) * hop_samples)
        frame = mono[s_idx:e_idx]
        if frame.size == 0:
            continue

        rms = float(np.sqrt(np.mean(frame ** 2)))
        peak = float(np.max(np.abs(frame)))
        rms_db = 20.0 * math.log10(max(rms, 1e-6))
        peak_db = 20.0 * math.log10(max(peak, 1e-6))
        frame_start_ms = line_offset_ms + int((s_idx / float(safe_sr)) * 1000.0)
        frame_end_ms = line_offset_ms + int((e_idx / float(safe_sr)) * 1000.0)

        if peak_db >= -0.3:
            markers.append(
                AcousticMarker(
                    id=f"xray-clip-{line_id}-{idx}",
                    event_type=AcousticEventType.CLIPPING,
                    label=f"Alerta de Clipping ({peak_db:.1f} dBFS)",
                    start_ms=frame_start_ms,
                    end_ms=frame_end_ms,
                    peak_db=round(peak_db, 1),
                    line_id=line_id,
                )
            )

        if rms_db < -42.0:
            if pause_run_start is None:
                pause_run_start = frame_start_ms
        else:
            if pause_run_start is not None:
                pause_dur = frame_start_ms - pause_run_start
                if pause_dur >= 400:
                    markers.append(
                        AcousticMarker(
                            id=f"xray-pause-{line_id}-{idx}",
                            event_type=AcousticEventType.LONG_PAUSE,
                            label=f"Pausa longa ({pause_dur} ms)",
                            start_ms=pause_run_start,
                            end_ms=frame_start_ms,
                            peak_db=-48.0,
                            line_id=line_id,
                        )
                    )
                pause_run_start = None

        f_frame = fric_sig[s_idx:e_idx]
        l_frame = low_sig[s_idx:e_idx]
        f_energy = float(np.mean(f_frame ** 2)) + 1e-9
        l_energy = float(np.mean(l_frame ** 2)) + 1e-9
        fric_ratio = f_energy / (f_energy + l_energy)

        is_breath_frame = (
            -48.0 <= rms_db <= -16.0
            and fric_ratio >= 0.40
            and peak_db < -6.0
        )

        if is_breath_frame:
            if breath_run_start is None:
                breath_run_start = frame_start_ms
                breath_peak_db = peak_db
            else:
                breath_peak_db = max(breath_peak_db, peak_db)
        else:
            if breath_run_start is not None:
                b_dur = frame_start_ms - breath_run_start
                if 90 <= b_dur <= 1100:
                    markers.append(
                        AcousticMarker(
                            id=f"xray-breath-{line_id}-{breath_run_start}",
                            event_type=AcousticEventType.BREATH,
                            label=f"Respiração detectada ({b_dur} ms)",
                            start_ms=breath_run_start,
                            end_ms=frame_start_ms,
                            peak_db=round(breath_peak_db, 1),
                            line_id=line_id,
                        )
                    )
                breath_run_start = None

    if pause_run_start is not None:
        p_end = line_offset_ms + int((total_samples / float(safe_sr)) * 1000.0)
        pause_dur = p_end - pause_run_start
        if pause_dur >= 400:
            markers.append(
                AcousticMarker(
                    id=f"xray-pause-{line_id}-end",
                    event_type=AcousticEventType.LONG_PAUSE,
                    label=f"Pausa longa ({pause_dur} ms)",
                    start_ms=pause_run_start,
                    end_ms=p_end,
                    peak_db=-48.0,
                    line_id=line_id,
                )
            )

    if breath_run_start is not None:
        b_end = line_offset_ms + int((total_samples / float(safe_sr)) * 1000.0)
        b_dur = b_end - breath_run_start
        if 90 <= b_dur <= 1100:
            markers.append(
                AcousticMarker(
                    id=f"xray-breath-{line_id}-end",
                    event_type=AcousticEventType.BREATH,
                    label=f"Respiração detectada ({b_dur} ms)",
                    start_ms=breath_run_start,
                    end_ms=b_end,
                    peak_db=round(breath_peak_db, 1),
                    line_id=line_id,
                )
            )

    return markers
