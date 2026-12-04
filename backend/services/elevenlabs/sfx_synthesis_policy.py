# Role: policy
"""Políticas puras de normalização, tradução PT->EN e síntese procedural de efeitos sonoros."""
from __future__ import annotations

import re
import unicodedata

import numpy as np
from scipy import signal

from backend.services.elevenlabs.sfx_catalog_data import SFX_PHRASE_MAP, SFX_WORD_MAP


def strip_accents(text: str) -> str:
    """Remove diacríticos Unicode preservando caracteres base."""
    if not text:
        return ""
    norm = unicodedata.normalize("NFKD", text)
    return "".join(c for c in norm if not unicodedata.combining(c))


def adapt_sfx_prompt_to_english(prompt: str) -> str:
    """Adapta e traduz o prompt de efeito sonoro de Português para Inglês acústico de estúdio."""
    if not prompt or not prompt.strip():
        return "cinematic sound effect"
    text = strip_accents(prompt.strip().lower())

    for pt_phr, en_phr in SFX_PHRASE_MAP:
        if pt_phr in text:
            text = text.replace(pt_phr, en_phr)

    tokens = text.split()
    translated = []
    for t in tokens:
        clean_t = re.sub(r"[^a-z0-9_-]", "", t)
        if clean_t in SFX_WORD_MAP:
            translated.append(SFX_WORD_MAP[clean_t])
        else:
            translated.append(t)
    res = " ".join(translated)
    return re.sub(r"\s+", " ", res).strip()


def generate_procedural_sfx(
    prompt_en: str,
    duration_sec: float = 3.0,
    loop: bool = False,
    sr: int = 44100,
) -> np.ndarray:
    """Síntese procedural autêntica de efeitos sonoros em float32 para fallback offline ou testes."""
    del loop
    dur = max(0.5, min(22.0, float(duration_sec or 3.0)))
    n_samples = int(sr * dur)
    t = np.linspace(0, dur, n_samples, endpoint=False, dtype=np.float32)
    p = prompt_en.lower()

    if any(k in p for k in ("rain", "water", "stream", "river", "ocean", "wave")):
        white = np.random.randn(n_samples).astype(np.float32)
        sos = signal.butter(3, [200.0, 4500.0], btype="bandpass", fs=sr, output="sos")
        filtered = signal.sosfilt(sos, white)
        lfo = 0.8 + 0.2 * np.sin(2 * np.pi * 0.3 * t)
        sig = filtered * lfo * 0.35
    elif any(k in p for k in ("thunder", "explosion", "boom", "blast")):
        white = np.random.randn(n_samples).astype(np.float32)
        sos = signal.butter(4, [30.0, 350.0], btype="bandpass", fs=sr, output="sos")
        rumble = signal.sosfilt(sos, white)
        env = np.exp(-t * 1.8).astype(np.float32)
        impact = np.sin(2 * np.pi * 60.0 * np.exp(-t * 6.0) * t) * np.exp(-t * 8.0)
        sig = (rumble * env * 1.5 + impact * 0.6).astype(np.float32)
    elif any(k in p for k in ("footstep", "walk", "step", "running")):
        sig = np.zeros(n_samples, dtype=np.float32)
        step_interval = 0.55
        n_steps = max(1, int(dur / step_interval))
        for i in range(n_steps):
            s_idx = int(sr * (i * step_interval))
            thud_len = min(int(sr * 0.18), n_samples - s_idx)
            if thud_len > 0:
                t_step = np.linspace(0, 0.18, thud_len, endpoint=False)
                click = np.random.randn(thud_len) * np.exp(-t_step * 60.0)
                body = np.sin(2 * np.pi * 120.0 * t_step) * np.exp(-t_step * 25.0)
                sig[s_idx : s_idx + thud_len] += (click * 0.3 + body * 0.5).astype(np.float32)
    elif any(k in p for k in ("door", "creak", "slam", "gate")):
        sig = np.zeros(n_samples, dtype=np.float32)
        fm_len = min(int(sr * min(1.2, dur * 0.7)), n_samples)
        t_fm = np.linspace(0, 1.2, fm_len, endpoint=False)
        mod = np.sin(2 * np.pi * 18.0 * t_fm) * 150.0
        carrier = np.sin(2 * np.pi * (450.0 + mod) * t_fm) * np.exp(-t_fm * 2.0)
        sig[:fm_len] += carrier.astype(np.float32) * 0.3
        if dur > 1.0 and n_samples > int(sr * 1.0):
            slam_idx = int(sr * 0.9)
            slam_len = min(int(sr * 0.4), n_samples - slam_idx)
            t_slam = np.linspace(0, 0.4, slam_len, endpoint=False)
            slam = (np.random.randn(slam_len) * 0.5 + np.sin(2 * np.pi * 80 * t_slam) * 0.6) * np.exp(-t_slam * 15.0)
            sig[slam_idx : slam_idx + slam_len] += slam.astype(np.float32) * 0.6
    elif any(k in p for k in ("wind", "howl", "ambience", "breeze", "air")):
        white = np.random.randn(n_samples).astype(np.float32)
        sos = signal.butter(2, [150.0, 1800.0], btype="bandpass", fs=sr, output="sos")
        sig = signal.sosfilt(sos, white) * (0.4 + 0.3 * np.sin(2 * np.pi * 0.25 * t))
    else:
        white = np.random.randn(n_samples).astype(np.float32)
        sos = signal.butter(2, [300.0, 3000.0], btype="bandpass", fs=sr, output="sos")
        filtered = signal.sosfilt(sos, white)
        env = np.exp(-t * 2.5).astype(np.float32)
        sig = filtered * env * 0.6

    sig_l = sig
    sig_r = np.roll(sig, max(1, int(sr * 0.0005)))
    stereo = np.column_stack([sig_l, sig_r]).astype(np.float32)
    max_val = np.max(np.abs(stereo))
    if max_val > 0.95:
        stereo *= 0.95 / max_val
    return stereo
