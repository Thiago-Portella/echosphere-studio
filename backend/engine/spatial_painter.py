# Role: policy
from __future__ import annotations

import math
from typing import Dict, Optional
import numpy as np
from scipy import signal

from backend.engine.biquad_envelope_dsp import apply_dynamic_pan_trajectory
from backend.engine.true_peak_limiter_policy import coerce_stereo_f32
from backend.models.project import DuckingProfile, SpatialPreset


class SpatialPainter:
    """
    Motor de Pintura Acústica e Auto-Ducking Espectral sem Mouse.
    Traduz comandos semânticos ("Esquerda Longe", "Fora do Quarto", "Mover Esquerda -> Direita")
    em curvas de Pan, atenuação de alta frequência (absorção do ar), ganho de distância e Reverb,
    além de aplicar Spectral Auto-Ducking na Música/Ambiência quando há voz presente.
    """

    PRESET_DESCRIPTIONS: Dict[SpatialPreset, str] = {
        SpatialPreset.CENTER_CLOSE: "Centro Perto (Foco seco e presente)",
        SpatialPreset.LEFT_CLOSE: "Esquerda Perto (45% à esquerda)",
        SpatialPreset.RIGHT_CLOSE: "Direita Perto (45% à direita)",
        SpatialPreset.LEFT_FAR: "Esquerda Longe (65% à esquerda, filtro de distância e sala)",
        SpatialPreset.RIGHT_FAR: "Direita Longe (65% à direita, filtro de distância e sala)",
        SpatialPreset.OUTSIDE_ROOM: "Fora do Quarto / Atrás da Porta (Abafado em 750 Hz)",
        SpatialPreset.CAVE_ECHO: "Caverna Profunda (Reflexões longas de pedra)",
        SpatialPreset.PHONE_RADIO: "Voz de Telefone / Rádio Antigo (400 Hz a 3.2 kHz)",
        SpatialPreset.MOVE_LEFT_TO_RIGHT: "Movimento Automático: Da Esquerda para a Direita",
        SpatialPreset.MOVE_RIGHT_TO_LEFT: "Movimento Automático: Da Direita para a Esquerda",
        SpatialPreset.MOVE_FAR_TO_CLOSE: "Movimento Automático: Aproximando-se (Longe -> Perto)",
        SpatialPreset.MOVE_CLOSE_TO_FAR: "Movimento Automático: Afastando-se (Perto -> Longe)",
    }

    def __init__(self, sample_rate: int = 44100) -> None:
        raw_sr = float(sample_rate) if sample_rate is not None else 44100.0
        self.sr = max(100, int(round(raw_sr))) if math.isfinite(raw_sr) and raw_sr > 0 else 44100

    def _safe_bandpass(self, low_hz: float, high_hz: float) -> list[float]:
        nyq_lim = max(20.0, float(self.sr) * 0.48)
        hi = max(15.0, min(nyq_lim, float(high_hz)))
        lo = max(10.0, min(hi * 0.85, float(low_hz)))
        return [lo, hi]

    def apply_spatial_preset(
        self,
        audio: np.ndarray,
        preset: SpatialPreset,
        base_pan: float = 0.0,
        base_gain_db: float = 0.0,
        pan: Optional[float] = None,
        gain_db: Optional[float] = None,
        pan_end: Optional[float] = None,
        skip_pan: bool = False,
    ) -> np.ndarray:
        if audio is None or np.asarray(audio).size == 0:
            return audio

        eff_pan = float(pan if pan is not None else base_pan)
        if not math.isfinite(eff_pan):
            eff_pan = 0.0
        eff_gain = float(gain_db if gain_db is not None else base_gain_db)
        if not math.isfinite(eff_gain):
            eff_gain = 0.0
        if pan_end is not None and not math.isfinite(float(pan_end)):
            pan_end = None
        stereo = self._ensure_stereo(audio).copy()
        n = stereo.shape[0]
        gain_lin = 10.0 ** (eff_gain / 20.0)
        stereo *= gain_lin

        def _finish_pan(sig: np.ndarray, default_pan: float) -> np.ndarray:
            if skip_pan:
                return sig
            if pan_end is not None and abs(float(pan_end) - default_pan) > 1e-4:
                return apply_dynamic_pan_trajectory(sig, pan_start=default_pan, pan_end=pan_end, gain_db=0.0)
            return self._apply_constant_pan(sig, default_pan)

        if preset == SpatialPreset.CENTER_CLOSE:
            return _finish_pan(stereo, eff_pan)

        if preset == SpatialPreset.LEFT_CLOSE:
            return _finish_pan(stereo, -0.45 if abs(eff_pan) < 1e-4 else eff_pan)

        if preset == SpatialPreset.RIGHT_CLOSE:
            return _finish_pan(stereo, 0.45 if abs(eff_pan) < 1e-4 else eff_pan)

        if preset in (SpatialPreset.LEFT_FAR, SpatialPreset.RIGHT_FAR):
            target_pan = -0.65 if preset == SpatialPreset.LEFT_FAR else 0.65
            filtered = self._lowpass(stereo, cutoff_hz=2600.0) * 0.55
            reverb = self._simple_room_reflection(filtered, delay_ms=55, decay=0.35)
            return _finish_pan(reverb, target_pan)

        if preset == SpatialPreset.OUTSIDE_ROOM:
            muffled = self._lowpass(stereo, cutoff_hz=720.0) * 0.48
            return _finish_pan(muffled, eff_pan)

        if preset == SpatialPreset.CAVE_ECHO:
            echo1 = self._simple_room_reflection(stereo, delay_ms=110, decay=0.45)
            echo2 = self._simple_room_reflection(echo1, delay_ms=230, decay=0.32)
            return _finish_pan(echo2, eff_pan)

        if preset == SpatialPreset.PHONE_RADIO:
            sos = signal.butter(2, self._safe_bandpass(400.0, 3200.0), btype="bandpass", fs=self.sr, output="sos")
            band = np.column_stack([signal.sosfilt(sos, stereo[:, 0]), signal.sosfilt(sos, stereo[:, 1])])
            saturated = np.tanh(band * 1.8) * 0.7
            return _finish_pan(saturated.astype(np.float32), eff_pan)

        if preset in (SpatialPreset.MOVE_LEFT_TO_RIGHT, SpatialPreset.MOVE_RIGHT_TO_LEFT):
            if skip_pan:
                return stereo
            pan_curve = np.linspace(-0.85, 0.85, n, dtype=np.float32)
            if preset == SpatialPreset.MOVE_RIGHT_TO_LEFT:
                pan_curve = pan_curve[::-1]
            return self._apply_dynamic_pan(stereo, pan_curve)

        if preset in (SpatialPreset.MOVE_FAR_TO_CLOSE, SpatialPreset.MOVE_CLOSE_TO_FAR):
            muffled = self._lowpass(stereo, cutoff_hz=1200.0) * 0.30
            alpha = np.linspace(0.0, 1.0, n, dtype=np.float32)[:, None]
            if preset == SpatialPreset.MOVE_CLOSE_TO_FAR:
                alpha = 1.0 - alpha
            blended = muffled * (1.0 - alpha) + stereo * alpha
            return _finish_pan(blended.astype(np.float32), eff_pan)

        return _finish_pan(stereo, eff_pan)

    def apply_spectral_auto_ducking(
        self,
        background_bus: np.ndarray,
        voice_bus: np.ndarray,
        profile: DuckingProfile,
    ) -> np.ndarray:
        """
        Auto-Ducking Inteligente:
        Quando a pista de Voz ultrapassa o limiar, abre espaço automaticamente na Música/Ambiência.
        Se 'spectral_voice_priority' estiver ativo, atenua com mais força a faixa de 300 Hz a 3.5 kHz
        preservando o grave e o ar da trilha musical!
        """
        if background_bus is None or np.asarray(background_bus).size == 0:
            return background_bus
        clean_bg = self._ensure_stereo(background_bus)
        bg_len = clean_bg.shape[0]
        if not profile.enabled or voice_bus is None or np.asarray(voice_bus).size == 0 or not np.any(clean_bg):
            return clean_bg

        v_stereo = self._ensure_stereo(voice_bus)
        n_v = min(bg_len, v_stereo.shape[0])
        if n_v == 0:
            return clean_bg

        # Cauda de release pós-voz para retornar suavemente a ganho 1.0 sem truncar clean_bg[n_v:]
        rel_samples = max(1, int(self.sr * (max(10.0, float(profile.release_ms)) / 1000.0)))
        n_eff = min(bg_len, n_v + rel_samples * 3)
        bg_slice = clean_bg[:n_eff]

        # Detecta energia via max(abs) estéreo (imune a cancelamento de antifase L=-R)
        v_abs = np.zeros(n_eff, dtype=np.float32)
        v_abs[:n_v] = np.max(np.abs(v_stereo[:n_v]), axis=1)

        # Detector de energia causal com janela curta de 20ms (sem vazamento futuro > 15ms)
        det_win = max(1, int(self.sr * 0.020))
        det_kernel = np.ones(det_win, dtype=np.float32) / float(det_win)
        env = (
            signal.fftconvolve(v_abs, det_kernel, mode="full")[:n_eff].astype(np.float32)
            if n_eff > 4096 and det_win > 64
            else np.convolve(v_abs, det_kernel, mode="full")[:n_eff].astype(np.float32)
        )
        thresh_lin = 10.0 ** (float(profile.threshold_db) / 20.0)
        voice_active = (env > thresh_lin).astype(np.float64)

        # Suavização causal assimétrica ataque/release em blocos de 1ms (O(N/44) sem lookahead > 15ms)
        hop = max(1, int(self.sr * 0.001))
        n_hops = (n_eff + hop - 1) // hop
        pad_n = n_hops * hop - n_eff
        v_blk = np.max(
            np.pad(voice_active, (0, pad_n), mode="constant").reshape(n_hops, hop), axis=1
        )
        hop_sr = float(self.sr) / float(hop)
        alpha_att = math.exp(-1.0 / max(1.0, hop_sr * max(0.001, float(profile.attack_ms) / 1000.0)))
        alpha_rel = math.exp(-1.0 / max(1.0, hop_sr * max(0.005, float(profile.release_ms) / 1000.0)))
        duck_hops = np.empty(n_hops, dtype=np.float64)
        curr_d = 0.0
        for h_i in range(n_hops):
            tgt = float(v_blk[h_i])
            a = alpha_att if tgt > curr_d else alpha_rel
            curr_d = a * curr_d + (1.0 - a) * tgt
            duck_hops[h_i] = curr_d
        duck_curve = np.clip(
            np.interp(np.arange(n_eff, dtype=np.float64), np.arange(n_hops, dtype=np.float64) * hop, duck_hops),
            0.0,
            1.0,
        ).astype(np.float32)

        min_gain = 10.0 ** (float(profile.reduction_db) / 20.0)
        gain_envelope = (1.0 - duck_curve * (1.0 - min_gain))[:, None]

        out = clean_bg.copy()
        if not profile.spectral_voice_priority:
            out[:n_eff] = (bg_slice * gain_envelope).astype(np.float32)
            return out

        sos_mid = signal.butter(2, self._safe_bandpass(300.0, 3500.0), btype="bandpass", fs=self.sr, output="sos")
        mid_band = np.column_stack([
            signal.sosfilt(sos_mid, bg_slice[:, 0]),
            signal.sosfilt(sos_mid, bg_slice[:, 1]),
        ])
        outer_band = bg_slice - mid_band
        mild_gain_envelope = (1.0 - duck_curve * (1.0 - min_gain) * 0.45)[:, None]
        out[:n_eff] = (mid_band * gain_envelope + outer_band * mild_gain_envelope).astype(np.float32)
        return out

    @staticmethod
    def _finite(audio: np.ndarray) -> np.ndarray:
        return np.nan_to_num(np.asarray(audio, dtype=np.float32), nan=0.0, posinf=1.0, neginf=-1.0)

    def _ensure_stereo(self, audio: np.ndarray) -> np.ndarray:
        stereo, _, _ = coerce_stereo_f32(audio)
        return stereo

    def _apply_constant_pan(self, stereo: np.ndarray, pan: float) -> np.ndarray:
        angle = (max(-1.0, min(1.0, pan)) + 1.0) * (math.pi / 4.0)
        out = stereo.copy()
        out[:, 0] *= math.cos(angle); out[:, 1] *= math.sin(angle)
        return out.astype(np.float32)

    def _apply_dynamic_pan(self, stereo: np.ndarray, pan_curve: np.ndarray) -> np.ndarray:
        angles = (np.clip(pan_curve, -1.0, 1.0) + 1.0) * (np.pi / 4.0)
        out = stereo.copy()
        out[:, 0] *= np.cos(angles); out[:, 1] *= np.sin(angles)
        return out.astype(np.float32)

    def _lowpass(self, stereo: np.ndarray, cutoff_hz: float) -> np.ndarray:
        safe_cut = max(10.0, min(float(self.sr) * 0.48, float(cutoff_hz)))
        sos = signal.butter(2, safe_cut, btype="lowpass", fs=self.sr, output="sos")
        return np.column_stack([signal.sosfilt(sos, stereo[:, 0]), signal.sosfilt(sos, stereo[:, 1])]).astype(np.float32)

    def _simple_room_reflection(self, stereo: np.ndarray, delay_ms: int, decay: float) -> np.ndarray:
        delay_samples = max(1, int(self.sr * (delay_ms / 1000.0)))
        out = stereo.copy()
        if out.shape[0] > delay_samples:
            out[delay_samples:, 0] += stereo[:-delay_samples, 1] * decay
            out[delay_samples:, 1] += stereo[:-delay_samples, 0] * decay
        return out.astype(np.float32)
