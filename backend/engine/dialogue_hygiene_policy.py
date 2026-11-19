# Role: policy
"""Política pura de Higiene Acústica Híbrida de Diálogo (`dialogue_hygiene_policy.py`)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import numpy as np

from backend.engine.room_tone_policy import extract_room_tone_footprint, generate_room_tone_fill
from backend.engine.true_peak_limiter_policy import coerce_stereo_f32

HYGIENE_MODES: Tuple[Tuple[str, str, float, str], ...] = (
    ("INHERIT", "Herdar do Personagem/Projeto", -12.0, "Usa a configuração padrão do personagem ou do projeto"),
    ("NATURAL", "Natural (-6 dB nas respirações + Room Tone)", -6.0, "Preserva organicidade reduzindo respirações em -6 dB"),
    ("SMOOTH", "Suave (-12 dB nas respirações + Room Tone)", -12.0, "Padrão comercial equilibrado para podcasts e audiolivros"),
    ("CLEAN", "Limpo (-24 dB + De-Click + Room Tone)", -24.0, "Limpeza cirúrgica com atenuação profunda e redução de cliques"),
    ("OFF", "Cru / Desligado (0 dB, áudio original)", 0.0, "Mantém 100% intactas respirações e dinâmica original (ex.: cena ofegante)"),
)

_ATTENUATION_DB_BY_MODE: Dict[str, float] = {m[0]: m[2] for m in HYGIENE_MODES}


def normalize_hygiene_mode(mode: Optional[str]) -> str:
    """Normaliza aliases em português/inglês para um dos 5 modos canônicos."""
    raw = str(mode or "INHERIT").strip().upper()
    aliases = {
        "HERDAR": "INHERIT",
        "INHERIT": "INHERIT",
        "PADRAO": "INHERIT",
        "NATURAL": "NATURAL",
        "SUAVE": "SMOOTH",
        "SMOOTH": "SMOOTH",
        "LIMPO": "CLEAN",
        "LIMPA": "CLEAN",
        "CLEAN": "CLEAN",
        "CIRURGICO": "CLEAN",
        "CRU": "OFF",
        "CRUA": "OFF",
        "DESLIGADO": "OFF",
        "OFF": "OFF",
    }
    return aliases.get(raw, "INHERIT")


def describe_hygiene_mode(mode: Optional[str]) -> str:
    norm = normalize_hygiene_mode(mode)
    for code, label, _, _ in HYGIENE_MODES:
        if code == norm:
            return label
    return "Suave (-12 dB)"


def resolve_effective_hygiene_mode(
    line_mode: Optional[str],
    cast_profile: Optional[Dict[str, Any]] = None,
    project_default: Optional[str] = "SMOOTH",
) -> str:
    """Resolve herança estrita: Fala -> Personagem -> Padrão do Projeto."""
    lm = normalize_hygiene_mode(line_mode)
    if lm != "INHERIT":
        return lm
    if isinstance(cast_profile, dict) and cast_profile.get("breath_hygiene_mode"):
        cm = normalize_hygiene_mode(str(cast_profile.get("breath_hygiene_mode")))
        if cm != "INHERIT":
            return cm
    pm = normalize_hygiene_mode(project_default)
    return "SMOOTH" if pm == "INHERIT" else pm


def _build_speech_mask(
    n_samples: int,
    sr: int,
    words: Optional[List[Any]],
    line_start_ms: int,
) -> np.ndarray:
    """Marca com True os intervalos de fala ativa (núcleo vocálico das palavras)."""
    mask = np.zeros(n_samples, dtype=bool)
    if not words:
        return mask
    pad = max(16, int(sr * 0.015))
    for w in words:
        ws = int((getattr(w, "start_ms", 0) if not isinstance(w, dict) else w.get("start_ms", 0)) or 0) - int(line_start_ms)
        we = int((getattr(w, "end_ms", 0) if not isinstance(w, dict) else w.get("end_ms", 0)) or 0) - int(line_start_ms)
        if we <= ws:
            continue
        s0 = max(0, int(sr * (ws / 1000.0)) - pad)
        s1 = min(n_samples, int(sr * (we / 1000.0)) + pad)
        if s1 > s0:
            mask[s0:s1] = True
    return mask


def _smooth_declick(audio: np.ndarray) -> np.ndarray:
    """Suaviza saltos instantâneos de boca (clicks > 0.25 em 1 amostra) sem alterar duração."""
    if audio.shape[0] < 8:
        return audio
    out = audio.copy()
    diff = np.abs(np.diff(out, axis=0))
    peaks = np.max(diff, axis=1) > 0.28
    idxs = np.flatnonzero(peaks)
    for idx in idxs:
        i0 = max(1, idx)
        i1 = min(out.shape[0] - 2, idx + 2)
        out[i0 : i1 + 1] = 0.5 * (out[i0 - 1] + out[i1 + 1])
    return out


def apply_realtime_dialogue_hygiene(
    audio: np.ndarray,
    sr: int,
    words: Optional[List[Any]],
    line_start_ms: int,
    mode: str,
    auto_room_tone: bool = True,
) -> np.ndarray:
    """
    Aplica higiene não-destrutiva mantendo 100% intacta a contagem de amostras:
    - Atenua regiões inter-palavras e pré-fala que contêm respirações (-6/-12/-24 dB) com rampa cosseno 10ms.
    - No modo CLEAN, aplica de-click suave.
    - Preenche lacunas de silêncio digital absoluto (`< 1e-5`) com Room Tone contínuo extraído do take.
    """
    if audio is None or np.asarray(audio).size == 0:
        return audio
    eff_mode = normalize_hygiene_mode(mode)
    stereo, _, _ = coerce_stereo_f32(audio)
    if stereo.shape[0] == 0:
        return stereo
    if eff_mode == "OFF":
        return np.clip(stereo, -0.98, 0.98).astype(np.float32)

    n = stereo.shape[0]
    out = stereo.copy()
    if eff_mode == "CLEAN":
        out = _smooth_declick(out)

    att_db = _ATTENUATION_DB_BY_MODE.get(eff_mode, -12.0)
    speech_mask = _build_speech_mask(n, sr, words, line_start_ms)

    # Identifica regiões fora dos núcleos de fala com energia respiratória apreciável (1e-4 < rms < 0.20)
    if att_db < 0.0 and np.any(speech_mask):
        gain_curve = np.ones(n, dtype=np.float32)
        att_lin = float(10.0 ** (att_db / 20.0))
        non_speech = ~speech_mask
        win = max(64, int(sr * 0.040))
        for s0 in range(0, n, win):
            s1 = min(n, s0 + win)
            if not np.all(non_speech[s0:s1]):
                continue
            chunk = out[s0:s1]
            rms = float(np.sqrt(np.mean(chunk * chunk)))
            if 1e-4 < rms < 0.25:
                gain_curve[s0:s1] = att_lin

        ramp_n = max(8, min(n // 4, int(sr * 0.012)))
        kernel = np.ones(ramp_n, dtype=np.float32) / float(ramp_n)
        smooth_gain = np.convolve(gain_curve, kernel, mode="same").astype(np.float32)
        out *= smooth_gain[:, None]

    # Costura de Room Tone contínuo sobre vácuos digitais agrupados (zero tremor de 33 Hz)
    if auto_room_tone and n > 256:
        win_rt = max(128, int(sr * 0.030))
        footprint = extract_room_tone_footprint(stereo, sr=sr, window_ms=100)
        fp_peak = float(np.max(np.abs(footprint))) if footprint.size else 0.0
        if footprint.shape[0] < win_rt or fp_peak <= 2e-5:
            fp_n = max(win_rt * 4, int(sr * 0.120))
            t_fp = np.arange(fp_n, dtype=np.float32) / float(sr)
            bed = (2.2e-4 * np.sin(2.0 * np.pi * 90.0 * t_fp) + 1.1e-4 * np.sin(2.0 * np.pi * 180.0 * t_fp)).astype(np.float32)
            footprint = np.column_stack([bed, bed]).astype(np.float32)

        silent_runs: List[Tuple[int, int]] = []
        run_start: Optional[int] = None
        for s0 in range(0, n, win_rt):
            s1 = min(n, s0 + win_rt)
            is_void = float(np.max(np.abs(out[s0:s1]))) < 1e-5
            if is_void and run_start is None:
                run_start = s0
            elif not is_void and run_start is not None:
                silent_runs.append((run_start, s0))
                run_start = None
        if run_start is not None:
            silent_runs.append((run_start, n))

        for g0, g1 in silent_runs:
            gap_len = g1 - g0
            if gap_len > 0:
                fill = generate_room_tone_fill(footprint, gap_len, sr=sr) * 0.65
                out[g0:g1] += fill[:gap_len]

    return np.clip(np.nan_to_num(out, nan=0.0, posinf=0.98, neginf=-0.98), -0.98, 0.98).astype(np.float32)
