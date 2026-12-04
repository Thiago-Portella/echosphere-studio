# Role: policy
"""Políticas puras de DSP para emenda de palavras, cruzamento por zero, earcons e monitoração."""

from fractions import Fraction
import math
from typing import Any, List, Optional, Sequence, Tuple
import numpy as np
from scipy import signal

from backend.engine.dsp.zero_crossing_policy import (
    find_nearest_zero_crossing_for_sr,
    sanitize_sample_rate,
)
from backend.engine.true_peak_limiter_policy import coerce_stereo_f32
from backend.models.project import WordToken


def ensure_finite_stereo_f32(audio: np.ndarray) -> np.ndarray:
    """Coage qualquer buffer (1D, mono, estéreo, vazio, com NaN/±Inf) para `(N, 2)` float32 finito."""
    stereo, _, _ = coerce_stereo_f32(audio)
    return np.ascontiguousarray(stereo, dtype=np.float32)


def _finite_float(val: float, default: float) -> float:
    if val is None or isinstance(val, bool):
        return default
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def bounded_sample_rate(sr: int, default: int = 44100) -> int:
    """Normaliza a taxa de amostragem garantindo faixa segura `[8000, 384000]` Hz."""
    return max(8000, min(384000, sanitize_sample_rate(sr, default=default)))


_bounded_sample_rate = bounded_sample_rate


def sanitize_sample_index(val: float, max_index: int = 0, default: int = 0) -> int:
    """Converte índice de amostra para inteiro finito seguro, tratando NaN e ±Inf."""
    hi = max(0, int(max_index))
    fallback = max(0, min(hi, int(default)))
    if val is None or isinstance(val, bool):
        return fallback
    try:
        num = float(val)
    except (TypeError, ValueError):
        return fallback
    if math.isnan(num):
        return fallback
    if math.isinf(num):
        return hi if num > 0.0 else 0
    return max(0, min(hi, int(round(num))))


def apply_fade_edges_stereo(buf: np.ndarray, fade_ms: float, sr: int) -> np.ndarray:
    """Aplica micro fade-in/fade-out cosseno nas bordas de um sinal estéreo finito."""
    out = ensure_finite_stereo_f32(buf).copy()
    n = out.shape[0]
    safe_sr = bounded_sample_rate(sr)
    safe_fade_ms = min(60000.0, max(0.0, _finite_float(fade_ms, 0.0)))
    f = min(n // 4, max(4, int(safe_sr * safe_fade_ms / 1000.0))) if safe_fade_ms > 0.0 else 0
    if f <= 0 or n == 0:
        return out
    ramp = (0.5 * (1.0 - np.cos(np.pi * np.linspace(0.0, 1.0, f, dtype=np.float32))))[:, None]
    out[:f] *= ramp
    out[-f:] *= ramp[::-1]
    return np.ascontiguousarray(np.nan_to_num(out, copy=False, nan=0.0, posinf=1.0, neginf=-1.0), dtype=np.float32)


def find_quiet_zero_crossing(
    buf: np.ndarray,
    target_samp: int,
    sr: int,
    search_ms: float = 15.0,
) -> int:
    """Localiza o cruzamento por zero mais silencioso próximo ao sample alvo."""
    stereo = ensure_finite_stereo_f32(buf)
    n = stereo.shape[0]
    if n <= 2:
        return 0
    safe_sr = bounded_sample_rate(sr)
    safe_target = sanitize_sample_index(target_samp, max_index=n - 1, default=0)
    safe_search_ms = min(60000.0, max(0.1, _finite_float(search_ms, 15.0)))
    radius = max(1, int(safe_sr * (safe_search_ms / 1000.0)))
    a = max(0, min(n - 1, safe_target - radius))
    b = max(a + 1, min(n, safe_target + radius))
    mono = 0.5 * (stereo[a:b, 0] + stereo[a:b, 1])
    win = max(16, int(safe_sr * 0.008))
    if mono.shape[0] > win * 2:
        energy = np.convolve(mono * mono, np.ones(win, dtype=np.float32) / win, mode="valid")
        cand = a + int(np.argmin(energy)) + win // 2
    else:
        cand = safe_target
    return max(0, min(n, find_nearest_zero_crossing_for_sr(stereo, cand, safe_sr, search_window_ms=8)))


def resample_for_stream(buf: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """Reamostra buffer estéreo finito da taxa do projeto para a taxa do stream de saída."""
    stereo = ensure_finite_stereo_f32(buf)
    safe_src = bounded_sample_rate(src_sr)
    safe_dst = bounded_sample_rate(dst_sr, default=safe_src)
    if safe_dst == safe_src or stereo.shape[0] == 0:
        return stereo.copy()
    g = math.gcd(safe_dst, safe_src)
    up, down = safe_dst // g, safe_src // g
    if max(up, down) > 2048:
        frac = Fraction(safe_dst, safe_src).limit_denominator(1024)
        up, down = max(1, frac.numerator), max(1, frac.denominator)
    if up == down:
        return stereo.copy()
    resampled = signal.resample_poly(stereo, up, down, axis=0)
    clean = np.nan_to_num(resampled, copy=False, nan=0.0, posinf=1.0, neginf=-1.0)
    return np.ascontiguousarray(clean, dtype=np.float32)


def build_split_monitor_buf(buf: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    """Constrói sinal de monitoração dividida com microatraso de fase de 3ms no canal direito."""
    _ = dst_sr
    stereo = ensure_finite_stereo_f32(buf)
    mon_buf = stereo.copy()
    safe_src = bounded_sample_rate(src_sr)
    delay_samples = int(safe_src * 0.003)
    if delay_samples > 0 and mon_buf.shape[0] > delay_samples:
        mon_buf[:delay_samples, 1] = 0.0
        mon_buf[delay_samples:, 1] = stereo[:-delay_samples, 1]
    return np.ascontiguousarray(mon_buf, dtype=np.float32)


def synthesize_earcon(kind: str, sr: int) -> np.ndarray:
    """Gera micro-sinais acústicos de 30ms ('marker', 'boundary' ou 'clipping')."""
    safe_sr = bounded_sample_rate(sr)
    n = max(1, int(safe_sr * 0.03))
    t = np.linspace(0, 0.03, n, endpoint=False)
    freq = 880.0 if kind == "marker" else (440.0 if kind == "boundary" else 1320.0)
    sig = (0.18 * np.sin(2 * np.pi * freq * t) * np.exp(-t * 60.0)).astype(np.float32)
    return np.ascontiguousarray(np.column_stack([sig, sig]), dtype=np.float32)


def synth_fallback_tone(
    sr: int,
    dur_sec: float = 1.0,
    freq_hz: float = 220.0,
    amp: float = 0.25,
) -> np.ndarray:
    """Sintetiza tom senoidal estéreo de contingência para falas sem WAV em disco."""
    safe_sr = bounded_sample_rate(sr)
    safe_dur = min(300.0, max(0.01, _finite_float(dur_sec, 1.0)))
    safe_freq = min(float(safe_sr) * 0.45, max(1.0, _finite_float(freq_hz, 220.0)))
    safe_amp = max(0.0, min(1.0, _finite_float(amp, 0.25)))
    n_samples = max(1, int(safe_sr * safe_dur))
    t = np.linspace(0.0, safe_dur, n_samples, endpoint=False, dtype=np.float32)
    sig = np.nan_to_num(safe_amp * np.sin(2.0 * np.pi * safe_freq * t), copy=False, nan=0.0, posinf=1.0, neginf=-1.0).astype(np.float32)
    return np.ascontiguousarray(np.column_stack([sig, sig]), dtype=np.float32)


def splice_word_cut_waveform(
    data: np.ndarray,
    cut_start_s: int,
    cut_end_s: int,
    sr: int,
    crossfade_ms: float = 12.0,
) -> Tuple[np.ndarray, int, int]:
    """Recorta trecho `[cut_start_s, cut_end_s]` com Zero-Crossing e micro-crossfade linear."""
    stereo = ensure_finite_stereo_f32(data)
    safe_sr = bounded_sample_rate(sr)
    safe_xf_ms = min(60000.0, max(0.0, _finite_float(crossfade_ms, 12.0)))
    w_orig_len = stereo.shape[0]
    if w_orig_len == 0:
        spliced = np.zeros((int(safe_sr * 0.1), 2), dtype=np.float32)
        return spliced, 50, max(50, int((spliced.shape[0] / float(safe_sr)) * 1000.0))
    safe_cut_s = sanitize_sample_index(cut_start_s, max_index=w_orig_len, default=0)
    safe_cut_e = sanitize_sample_index(cut_end_s, max_index=w_orig_len, default=safe_cut_s)
    zc_s = 0 if safe_cut_s <= 0 else max(0, min(w_orig_len, find_nearest_zero_crossing_for_sr(stereo, safe_cut_s, safe_sr, search_window_ms=15)))
    zc_e = w_orig_len if safe_cut_e >= w_orig_len else max(zc_s, min(w_orig_len, find_nearest_zero_crossing_for_sr(stereo, safe_cut_e, safe_sr, search_window_ms=15)))
    xfade_l = max(8, int(safe_sr * (safe_xf_ms / 1000.0)))
    p_cut, post_c = stereo[:zc_s], stereo[zc_e:]
    if p_cut.shape[0] >= xfade_l and post_c.shape[0] >= xfade_l:
        f_out = np.linspace(1.0, 0.0, xfade_l, dtype=np.float32)[:, None]
        f_in = np.linspace(0.0, 1.0, xfade_l, dtype=np.float32)[:, None]
        spliced = np.vstack([p_cut[:-xfade_l], p_cut[-xfade_l:] * f_out + post_c[:xfade_l] * f_in, post_c[xfade_l:]])
    elif p_cut.shape[0] > 0 and post_c.shape[0] > 0:
        m_l = min(p_cut.shape[0], post_c.shape[0])
        f_out = np.linspace(1.0, 0.0, m_l, dtype=np.float32)[:, None]
        f_in = np.linspace(0.0, 1.0, m_l, dtype=np.float32)[:, None]
        spliced = np.vstack([p_cut[:-m_l], p_cut[-m_l:] * f_out + post_c[:m_l] * f_in, post_c[m_l:]])
    elif p_cut.shape[0] > 0:
        spliced = p_cut.copy()
        m_l = min(xfade_l, spliced.shape[0])
        if m_l > 0:
            spliced[-m_l:] *= np.linspace(1.0, 0.0, m_l, dtype=np.float32)[:, None]
    elif post_c.shape[0] > 0:
        spliced = post_c.copy()
        m_l = min(xfade_l, spliced.shape[0])
        if m_l > 0:
            spliced[:m_l] *= np.linspace(0.0, 1.0, m_l, dtype=np.float32)[:, None]
    else:
        spliced = np.zeros((max(1, int(safe_sr * 0.01)), 2), dtype=np.float32)
    clean_spliced = np.ascontiguousarray(np.nan_to_num(spliced, copy=False, nan=0.0, posinf=1.0, neginf=-1.0), dtype=np.float32)
    orig_dur_ms = max(50, int((w_orig_len / float(safe_sr)) * 1000.0))
    new_dur_ms = max(50, int((clean_spliced.shape[0] / float(safe_sr)) * 1000.0))
    return clean_spliced, orig_dur_ms, new_dur_ms


def finite_ms(val: Any, default: float = 0.0) -> float:
    """Converte valor arbitrário para milissegundo finito limitado a `[-86400000, 86400000]`."""
    return max(-86400000.0, min(86400000.0, _finite_float(val, default)))


def ms_int(val: Any, default: int = 0) -> int:
    """Converte valor arbitrário para inteiro finito em milissegundos."""
    return int(round(finite_ms(val, float(default))))


def signed_idx(val: Any, default: int) -> int:
    """Converte índice com sinal tratando nulo, booleano, NaN e ±Inf."""
    if val is None or isinstance(val, bool):
        return default
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    if math.isnan(num):
        return default
    return (10**9 if num > 0 else -(10**9)) if math.isinf(num) else int(round(max(-1e9, min(1e9, num))))


def sanitize_word_tokens(tokens: Optional[Sequence[Any]], fallback_ms: int = 0) -> List[WordToken]:
    """Cria cópias higienizadas de tokens de palavras sem mutar a sequência recebida."""
    if not tokens:
        return []
    fb, cleaned = max(0, ms_int(fallback_ms, 0)), []
    for idx, w in enumerate(tokens):
        s_ms = max(0, ms_int(getattr(w, "start_ms", None), fb))
        e_ms = max(s_ms, ms_int(getattr(w, "end_ms", None), s_ms))
        raw_txt, raw_id = getattr(w, "text", None), getattr(w, "id", None)
        txt, wid = ("" if raw_txt is None else str(raw_txt)), (str(raw_id) if raw_id not in (None, "") else f"w_{idx}")
        if hasattr(w, "model_copy"):
            cleaned.append(w.model_copy(update={"id": wid, "text": txt, "start_ms": s_ms, "end_ms": e_ms}))
        else:
            cleaned.append(WordToken.model_construct(id=wid, text=txt, start_ms=s_ms, end_ms=e_ms, confidence=_finite_float(getattr(w, "confidence", 1.0), 1.0), deleted=bool(getattr(w, "deleted", False))))
    return cleaned
