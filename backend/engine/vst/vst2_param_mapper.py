# Role: policy
"""Política pura de mapeamento e normalização de parâmetros para plugins VST2."""

from __future__ import annotations

import math
from typing import Dict, List

from backend.models.project import PluginParameter


def log_norm(val: float, lo: float, hi: float) -> float:
    """Normaliza valor em escala logarítmica para o intervalo [0.0, 1.0]."""
    v = max(lo, min(hi, float(val)))
    return math.log10(v / lo) / math.log10(hi / lo)


def lin_norm(val: float, lo: float, hi: float) -> float:
    """Normaliza valor em escala linear para o intervalo [0.0, 1.0]."""
    return max(0.0, min(1.0, (float(val) - lo) / max(1e-9, hi - lo)))


def _gclip_norm(pm: Dict[str, float]) -> List[float]:
    clip_pct = 100.0 * (10.0 ** (min(0.0, float(pm.get("clip_ceiling_db", -1.5))) / 20.0))
    return [
        lin_norm(pm.get("boost_db", 2.0), 0.0, 12.0),
        lin_norm(clip_pct, 0.0, 100.0),
        lin_norm(pm.get("softness", 50.0), 0.0, 100.0),
        0.0,
    ]


def _ggate_norm(pm: Dict[str, float]) -> List[float]:
    th = max(-100.0, min(-1.0, float(pm.get("threshold_db", -40.0))))
    return [
        max(0.0, min(1.0, 1.0 - 0.5 * math.log10(-th))),
        lin_norm(pm.get("release_ms", 85.0), 10.0, 500.0),
        lin_norm(pm.get("attack_ms", 5.0), 0.0, 30.0),
    ]


def _gmulti_norm(pm: Dict[str, float]) -> List[float]:
    w = lin_norm(pm.get("stereo_width_pct", 115.0), 0.0, 200.0)
    return [
        0.5, 0.2, 0.55, 0.4,
        lin_norm(pm.get("low_comp_db", -16.0), -50.0, 0.0), 0.2, 0.3, 0.5, 0.0, 0.25, 0.0,
        lin_norm(pm.get("mid_comp_db", -18.0), -50.0, 0.0), 0.2, 0.1, 0.2, w, 0.25, 0.0,
        lin_norm(pm.get("high_comp_db", -18.0), -50.0, 0.0), 0.25, 0.05, 0.1, w, 0.25, 0.0, 1.0,
    ]


def _gtri_norm(pm: Dict[str, float]) -> List[float]:
    d = lin_norm(pm.get("depth_ms", 15.0), 1.0, 40.0) * 0.4
    f = log_norm(pm.get("rate_hz", 0.9), 0.1, 10.0)
    lvl = lin_norm(pm.get("wet_mix", 40.0), 0.0, 100.0) * 0.65
    return [0.0, 0.37, d, f, 0.0, lvl, 0.33, 0.51, d, f, 0.5, lvl, 0.49, 0.80, d, f, 1.0, lvl, 1.0]


def map_params_to_vst2_norm(
    key: str,
    p: Dict[str, float],
    raw_params: List[PluginParameter],
) -> List[float]:
    """Converte parâmetros semânticos em vetor normalizado [0..1] para a ponte VST2."""
    table: Dict[str, List[float]] = {
        "gband": [0.5, log_norm(p.get("low_cut_hz", 350.0), 20.0, 20000.0), log_norm(p.get("high_cut_hz", 3200.0), 20.0, 20000.0), 0.0],
        "ghi": [0.5, log_norm(p.get("cutoff_hz", 100.0), 20.0, 20000.0), lin_norm(max(1.0, p.get("resonance_q", 1.2)), 1.0, 6.0) * 0.4],
        "glow": [0.5, log_norm(p.get("cutoff_hz", 850.0), 20.0, 20000.0), lin_norm(max(1.0, p.get("resonance_q", 1.0)), 1.0, 5.0) * 0.4],
        "gchorus": [lin_norm(p.get("depth_ms", 12.0), 1.0, 35.0) * 0.4, log_norm(p.get("rate_hz", 1.2), 0.1, 10.0), 0.5, lin_norm(p.get("mix", 35.0), 0.0, 100.0)],
        "gclip": _gclip_norm(p),
        "gcomp": [0.5, 0.5, lin_norm(p.get("attack_ms", 10.0), 0.0, 100.0) * 0.4, lin_norm(p.get("release_ms", 100.0), 10.0, 1000.0) * 0.5, lin_norm(p.get("threshold_db", -18.0), -36.0, 0.0), lin_norm(p.get("ratio", 3.5), 1.0, 15.0), 1.0, 0.5, 1.0, lin_norm(p.get("makeup_db", 2.0), -12.0, 12.0)],
        "gcomp2": [0.5, 0.0, 1.0, 0.0, lin_norm(abs(p.get("threshold_db", -16.0)), 0.0, 40.0), lin_norm(p.get("ratio", 2.5), 1.0, 15.0), lin_norm(p.get("smoothness", 60.0), 0.0, 100.0), 0.5],
        "gdelay": [lin_norm(p.get("delay_ms", 240.0), 1.0, 2000.0), lin_norm(p.get("feedback_pct", 35.0), 0.0, 100.0) * 0.85, max(0.05, lin_norm(p.get("wet_mix", 25.0), 0.0, 100.0)), 1.0],
        "gduckdly": [lin_norm(p.get("delay_ms", 300.0), 1.0, 2000.0), 0.7, 0.1, 0.1, lin_norm(abs(p.get("duck_amount_db", -14.0)), 0.0, 36.0), lin_norm(p.get("wet_mix", 32.0), 0.0, 100.0), 1.0, 1.0],
        "gform": [lin_norm(p.get("formant_shift_st", -3.0), -12.0, 12.0), lin_norm(p.get("pitch_shift_st", -2.0), -12.0, 12.0), 0.0, 0.15, 0.9, 0.0],
        "ggate": _ggate_norm(p),
        "ggrain": [lin_norm(p.get("density_pct", 70.0), 10.0, 100.0), lin_norm(p.get("grain_size_ms", 45.0), 10.0, 200.0), 0.2, 0.5, lin_norm(p.get("pitch_scatter", 15.0), 0.0, 100.0) * 0.5, 0.21, 0.1, 0.0, lin_norm(p.get("wet_mix", 45.0), 0.0, 100.0)],
        "gmax": [lin_norm(p.get("drive_db", 3.0), 0.0, 24.0), lin_norm(p.get("ceiling_db", -0.5), -6.0, 0.0), lin_norm(p.get("release_ms", 60.0), 10.0, 500.0)],
        "gmonobass": [log_norm(p.get("crossover_hz", 140.0), 20.0, 2000.0), 0.0],
        "gmulti": _gmulti_norm(p),
        "gpitchgate": [0.2, 0.8, 0.0, 0.0, 0.3, 0.1],
        "grect": [1.0 - lin_norm(p.get("wet_mix", 45.0), 0.0, 100.0) * 0.35, lin_norm(p.get("rectify_amount", 65.0), 0.0, 100.0) * lin_norm(p.get("wet_mix", 45.0), 0.0, 100.0) * 0.65],
        "grevdly": [lin_norm(p.get("grain_ms", 220.0), 5.0, 1000.0), 1.0, lin_norm(p.get("wet_mix", 35.0), 0.0, 100.0), 1.0],
        "gsatmax": [lin_norm(p.get("warmth_pct", 55.0), 0.0, 100.0), lin_norm(p.get("drive_db", 4.0), 0.0, 24.0), lin_norm(p.get("ceiling_db", -0.8), -6.0, 0.0), 0.25],
        "gsnap": [0.2, 0.7, 0.2, lin_norm(p.get("snap_speed_pct", 90.0), 0.0, 100.0), 0.5, lin_norm(p.get("wet_mix", 75.0), 0.0, 100.0)],
        "gspace": [0.5, 0.5, 0.5, lin_norm(p.get("room_size_pct", 55.0), 5.0, 100.0), lin_norm(p.get("decay_s", 1.8), 0.2, 6.0) * 0.6, 1.0, 1.0, 1.0, 0.3, 0.7, 0.75, 0.75, lin_norm(100.0 - p.get("damping_pct", 50.0), 0.0, 100.0) * 0.75, lin_norm(p.get("wet_mix", 25.0), 0.0, 100.0), 1.0],
        "gstereo": [0.5, 0.4, 0.0, lin_norm(p.get("width_pct", 140.0), 0.0, 200.0), lin_norm(p.get("width_pct", 140.0), 0.0, 200.0)],
        "gtrichorus": _gtri_norm(p),
    }
    return table.get(key) or [(pm.value - pm.min_value) / max(1e-6, pm.max_value - pm.min_value) for pm in raw_params]
