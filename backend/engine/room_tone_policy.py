# Role: policy
"""Política de Extração e Preenchimento de Room Tone Contínuo (`room_tone_policy.py`).

Evita buracos de silêncio digital absoluto (`0.0`) ao cortar palavras ou abrir pausas dramáticas
em gravações humanas (`mic` / `file`), preservando `0.0` em vozes sintéticas da ElevenLabs.
"""

from __future__ import annotations

from typing import Any
import numpy as np

from backend.engine.true_peak_limiter_policy import coerce_stereo_f32


def should_apply_room_tone(line: Any, auto_room_tone_enabled: bool = True) -> bool:
    """Retorna True somente se Room Tone automático estiver ativo e a fala vier de microfone/arquivo."""
    if not auto_room_tone_enabled or line is None:
        return False
    gen_source = str(getattr(line, "generation_source", "") or "").upper()
    if gen_source in ("MIC_RECORDING", "IMPORTED_FILE", "FILE", "AUDIO_IMPORT"):
        return True
    if bool(getattr(line, "is_recorded", False)):
        return True
    tracks = getattr(line, "voice_tracks", None) or []
    for t in tracks:
        st = str(getattr(t, "source_type", "")).lower()
        if getattr(t, "enabled", True) and (st in ("mic", "file", "imported") or "import" in st):
            return True
    return False


def extract_room_tone_footprint(audio: np.ndarray, sr: int = 44100, window_ms: int = 120) -> np.ndarray:
    """
    Localiza a janela de menor energia RMS não-nula (piso de sala real) dentro de um take gravado.
    Se o take for curto ou 100% digitalmente mudo, gera um piso térmico ultra-suave (-64 dBFS).
    """
    if audio is None or np.asarray(audio).size == 0:
        return np.zeros((0, 2), dtype=np.float32)
    stereo, _, _ = coerce_stereo_f32(audio)
    n = stereo.shape[0]
    if n == 0:
        return np.zeros((0, 2), dtype=np.float32)

    sr_safe = max(8000, int(sr if sr else 44100))
    win_len = max(256, int(sr_safe * (window_ms / 1000.0)))
    if n < win_len * 2:
        # Áudio curto demais: usa a cauda mais silenciosa com atenuação segura
        base = stereo[-min(n, win_len) :].copy() * 0.05
        return np.nan_to_num(base, nan=0.0, posinf=0.98, neginf=-0.98).astype(np.float32)

    hop = max(128, win_len // 2)
    best_slice = None
    best_rms = float("inf")
    fallback_slice = None
    fallback_rms = float("inf")

    q = max(16, win_len // 4)
    for start in range(0, n - win_len + 1, hop):
        chunk = stereo[start : start + win_len]
        rms = float(np.sqrt(np.mean(chunk ** 2)))
        if rms <= 1e-6:
            continue
        if rms < fallback_rms:
            fallback_rms = rms
            fallback_slice = chunk
        # Exige continuidade nos 4 sub-trechos para nunca selecionar fronteira meio-muda com zeros digitais
        sub_rms = [float(np.sqrt(np.mean(chunk[k * q : (k + 1) * q] ** 2))) for k in range(4)]
        if min(sub_rms) > 1e-6 and rms < best_rms:
            best_rms = rms
            best_slice = chunk

    if best_slice is None or best_rms > 0.05:
        # Se o ator falou sem parar ou não houve janela contínua de silêncio, atenua para piso de -56 dBFS
        cand = best_slice if best_slice is not None else (fallback_slice if fallback_slice is not None else stereo[:win_len])
        cur_rms = float(np.sqrt(np.mean(cand ** 2))) + 1e-7
        scale = min(0.02, 0.0015 / cur_rms)
        return (cand * scale).astype(np.float32)

    return best_slice.copy().astype(np.float32)


def generate_room_tone_fill(
    footprint: np.ndarray,
    target_samples: int,
    sr: int = 44100,
) -> np.ndarray:
    """Sintetiza um preenchimento contínuo de Room Tone em loop com crossfade cosseno sem costura."""
    if target_samples <= 0:
        return np.zeros((0, 2), dtype=np.float32)
    if footprint is None or np.asarray(footprint).size == 0:
        return np.zeros((target_samples, 2), dtype=np.float32)

    fp, _, _ = coerce_stereo_f32(footprint)
    fp_len = fp.shape[0]
    if fp_len == 0:
        return np.zeros((target_samples, 2), dtype=np.float32)
    if fp_len >= target_samples:
        out = fp[:target_samples].copy()
    else:
        xfade = max(16, min(fp_len // 4, int(sr * 0.015)))
        step = max(1, fp_len - xfade)
        out = np.zeros((target_samples + fp_len, 2), dtype=np.float32)
        fade_in = (0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, xfade, dtype=np.float32))))[:, None]
        fade_out = 1.0 - fade_in

        pos = 0
        idx = 0
        while pos < target_samples:
            tile = fp if (idx % 2 == 0) else fp[::-1]
            if pos == 0:
                out[:fp_len] = tile
                pos += step
            else:
                out[pos : pos + xfade] = out[pos : pos + xfade] * fade_out + tile[:xfade] * fade_in
                rem = fp_len - xfade
                out[pos + xfade : pos + xfade + rem] = tile[xfade:]
                pos += step
            idx += 1
        out = out[:target_samples]

    # Suaviza extremidades de entrada/saída (5ms) para zero-crossing limpo nas emendas
    edge = min(target_samples // 4, max(8, int(sr * 0.005)))
    if edge > 1:
        ramp = (0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, edge, dtype=np.float32))))[:, None]
        out[:edge] *= ramp
        out[-edge:] *= ramp[::-1]
    return out.astype(np.float32)
