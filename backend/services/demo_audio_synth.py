# Role: adapter
from __future__ import annotations

from pathlib import Path
from typing import Dict

import numpy as np
import soundfile as sf


_SFX_CATALOG_SPECS = {
    "porta_madeira_pesada": ("creak_impact", 1.5, 0.32),
    "trovao_forte_impacto": ("thunder", 2.4, 0.18),
    "passos_correndo_floresta": ("footsteps", 1.8, 0.15),
    "fogo_lareira_crepitando": ("fire", 2.5, 0.10),
    "espada_metal_desembainhar": ("sword", 1.1, 0.22),
    "vento_uivante_caverna": ("wind", 3.5, 0.50),
    "copo_vidro_brinde_taverna": ("glass", 0.9, 0.12),
    "sino_igreja_distante": ("bell", 2.8, 0.08),
    "ambiente_chuva_forte": ("rain_loop", 4.0, 0.05),
    "musica_suspense_cordas": ("music_pad", 5.0, 0.40),
}

_DIALOGUE_AUDIO_SPECS = {
    "line1": (135.0, 3.1, 10),
    "line2": (105.0, 2.7, 8),
    "line3": (150.0, 3.0, 11),
    "line4": (135.0, 3.1, 9),
}


def _synthesize_sfx_waveform(
    kind: str,
    dur_s: float,
    peak_pos_s: float,
    sample_rate: int,
    rng: np.random.Generator,
) -> np.ndarray:
    """Sintetiza a forma de onda mono para um item específico do acervo SFX."""
    n = int(sample_rate * dur_s)
    t = np.linspace(0, dur_s, n, endpoint=False)
    sig = np.zeros(n, dtype=np.float32)

    if kind == "creak_impact":
        creak = 0.25 * np.sin(2 * np.pi * (140 + 45 * np.sin(2 * np.pi * 6 * t)) * t)
        impact_env = np.exp(-np.maximum(0, t - peak_pos_s) * 18.0) * (t >= peak_pos_s)
        thud = 0.85 * np.sin(2 * np.pi * 68 * t) * impact_env
        sig = (creak * np.exp(-t * 1.8) + thud).astype(np.float32)
    elif kind == "thunder":
        noise = rng.normal(0, 0.35, n).astype(np.float32)
        env = np.exp(-np.maximum(0, t - peak_pos_s) * 2.2) * (t >= peak_pos_s * 0.5)
        boom = (
            0.8
            * np.sin(2 * np.pi * 52 * t)
            * np.exp(-np.maximum(0, t - peak_pos_s) * 5.0)
            * (t >= peak_pos_s)
        )
        sig = (noise * env + boom).astype(np.float32)
    elif kind == "footsteps":
        for step_t in [0.15, 0.50, 0.85, 1.20, 1.50]:
            mask = (t >= step_t) & (t < step_t + 0.18)
            local_t = t[mask] - step_t
            burst = (
                0.65 * np.sin(2 * np.pi * 95 * local_t)
                + 0.3 * rng.normal(0, 1, local_t.size)
            ) * np.exp(-local_t * 25.0)
            sig[mask] += burst.astype(np.float32)
    elif kind == "fire":
        base = rng.normal(0, 0.08, n).astype(np.float32)
        for crack_t in rng.uniform(0.05, dur_s - 0.05, 25):
            idx = int(crack_t * sample_rate)
            span = min(400, n - idx)
            base[idx : idx + span] += 0.45 * np.exp(-np.linspace(0, 8, span))
        sig = base
    elif kind == "sword":
        env = np.exp(-np.maximum(0, t - peak_pos_s) * 6.0) * (t >= peak_pos_s * 0.5)
        sig = (0.5 * np.sin(2 * np.pi * 1850 * t) + 0.35 * np.sin(2 * np.pi * 2920 * t)) * env
    elif kind == "wind":
        mod = 0.5 + 0.5 * np.sin(2 * np.pi * 0.4 * t)
        sig = (rng.normal(0, 0.2, n) * mod + 0.15 * np.sin(2 * np.pi * 220 * t) * mod).astype(
            np.float32
        )
    elif kind == "glass":
        env = np.exp(-np.maximum(0, t - peak_pos_s) * 9.0) * (t >= peak_pos_s)
        sig = (0.6 * np.sin(2 * np.pi * 2400 * t) + 0.3 * np.sin(2 * np.pi * 3650 * t)) * env
    elif kind == "bell":
        env = np.exp(-np.maximum(0, t - peak_pos_s) * 1.6) * (t >= peak_pos_s)
        sig = (
            0.6 * np.sin(2 * np.pi * 440 * t)
            + 0.3 * np.sin(2 * np.pi * 880 * t)
            + 0.15 * np.sin(2 * np.pi * 1320 * t)
        ) * env
    elif kind == "rain_loop":
        sig = rng.normal(0, 0.15, n).astype(np.float32)
    elif kind == "music_pad":
        freqs = [110.0, 130.81, 164.81, 196.0]
        chord = sum(0.18 * np.sin(2 * np.pi * f * t) for f in freqs)
        env = np.minimum(1.0, t / 0.5) * np.minimum(1.0, (dur_s - t) / 0.5)
        sig = (chord * env).astype(np.float32)

    peak = float(np.max(np.abs(sig))) or 1.0
    return (sig / peak * 0.85).astype(np.float32)


def generate_demo_sfx_catalog(sfx_dir: Path, sample_rate: int) -> Dict[str, Path]:
    """Gera em disco o acervo de arquivos WAV de SFX da história demonstrativa."""
    paths: Dict[str, Path] = {}
    rng = np.random.default_rng(42)

    for name, (kind, dur_s, peak_pos_s) in _SFX_CATALOG_SPECS.items():
        path = sfx_dir / f"{name}.wav"
        paths[name] = path
        if path.exists():
            continue

        sig = _synthesize_sfx_waveform(kind, dur_s, peak_pos_s, sample_rate, rng)
        stereo = np.column_stack([sig, sig])
        sf.write(str(path), stereo, sample_rate)

    return paths


def generate_demo_dialogue_audio(demo_dir: Path, sample_rate: int) -> Dict[str, Path]:
    """Gera arquivos WAV com formantes sintéticas simulando sílabas das falas demo."""
    paths: Dict[str, Path] = {}
    for key, (f0, dur_s, syllables) in _DIALOGUE_AUDIO_SPECS.items():
        path = demo_dir / f"{key}.wav"
        paths[key] = path
        if path.exists():
            continue

        n = int(sample_rate * dur_s)
        t = np.linspace(0, dur_s, n, endpoint=False)
        carrier = (
            0.55 * np.sin(2 * np.pi * f0 * t)
            + 0.30 * np.sin(2 * np.pi * (f0 * 2.0) * t)
            + 0.15 * np.sin(2 * np.pi * (f0 * 3.0) * t)
        )
        syllable_mod = np.abs(np.sin(np.pi * syllables * t / dur_s)) ** 1.4
        sig = (carrier * syllable_mod * 0.6).astype(np.float32)
        mid = n // 2
        sig[mid : min(n, mid + int(0.25 * sample_rate))] *= 0.02
        stereo = np.column_stack([sig, sig])
        sf.write(str(path), stereo, sample_rate)

    return paths
