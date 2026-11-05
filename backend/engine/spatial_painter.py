from __future__ import annotations

import math
from typing import Dict
import numpy as np
from scipy import signal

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
        self.sr = sample_rate

    def apply_spatial_preset(
        self,
        audio: np.ndarray,
        preset: SpatialPreset,
        base_pan: float = 0.0,
        base_gain_db: float = 0.0,
    ) -> np.ndarray:
        if audio.size == 0:
            return audio

        stereo = self._ensure_stereo(audio).copy()
        n = stereo.shape[0]
        gain_lin = 10.0 ** (base_gain_db / 20.0)
        stereo *= gain_lin

        if preset == SpatialPreset.CENTER_CLOSE:
            return self._apply_constant_pan(stereo, base_pan)

        if preset == SpatialPreset.LEFT_CLOSE:
            return self._apply_constant_pan(stereo, -0.45)

        if preset == SpatialPreset.RIGHT_CLOSE:
            return self._apply_constant_pan(stereo, 0.45)

        if preset in (SpatialPreset.LEFT_FAR, SpatialPreset.RIGHT_FAR):
            target_pan = -0.65 if preset == SpatialPreset.LEFT_FAR else 0.65
            filtered = self._lowpass(stereo, cutoff_hz=2600.0) * 0.55
            reverb = self._simple_room_reflection(filtered, delay_ms=55, decay=0.35)
            return self._apply_constant_pan(reverb, target_pan)

        if preset == SpatialPreset.OUTSIDE_ROOM:
            muffled = self._lowpass(stereo, cutoff_hz=720.0) * 0.48
            return self._apply_constant_pan(muffled, base_pan)

        if preset == SpatialPreset.CAVE_ECHO:
            echo1 = self._simple_room_reflection(stereo, delay_ms=110, decay=0.45)
            echo2 = self._simple_room_reflection(echo1, delay_ms=230, decay=0.32)
            return self._apply_constant_pan(echo2, base_pan)

        if preset == SpatialPreset.PHONE_RADIO:
            sos = signal.butter(2, [400.0, 3200.0], btype="bandpass", fs=self.sr, output="sos")
            band = np.column_stack([signal.sosfilt(sos, stereo[:, 0]), signal.sosfilt(sos, stereo[:, 1])])
            # Leve saturação característica de alto-falante pequeno
            saturated = np.tanh(band * 1.8) * 0.7
            return self._apply_constant_pan(saturated.astype(np.float32), base_pan)

        if preset in (SpatialPreset.MOVE_LEFT_TO_RIGHT, SpatialPreset.MOVE_RIGHT_TO_LEFT):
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
            return self._apply_constant_pan(blended.astype(np.float32), base_pan)

        return self._apply_constant_pan(stereo, base_pan)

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
        if (
            not profile.enabled
            or background_bus.size == 0
            or voice_bus.size == 0
            or not np.any(background_bus)
        ):
            return background_bus

        n = min(background_bus.shape[0], voice_bus.shape[0])
        bg = self._ensure_stereo(background_bus[:n]).copy()
        v_mono = np.mean(self._ensure_stereo(voice_bus[:n]), axis=1)

        # Envelope de energia da voz em janelas de 25ms (convolução FFT O(N log N) para faixas longas)
        win = max(1, int(self.sr * 0.025))
        abs_v = np.abs(v_mono)
        kernel = np.ones(win, dtype=np.float32) / float(win)
        env = (
            signal.fftconvolve(abs_v, kernel, mode="same").astype(np.float32)
            if n > 4096 and win > 64
            else np.convolve(abs_v, kernel, mode="same").astype(np.float32)
        )
        thresh_lin = 10.0 ** (profile.threshold_db / 20.0)
        voice_active = (env > thresh_lin).astype(np.float32)

        # Suaviza ataque e release
        smooth_win = max(1, int(self.sr * ((profile.attack_ms + profile.release_ms) / 2000.0)))
        smooth_kernel = np.ones(smooth_win, dtype=np.float32) / float(smooth_win)
        duck_raw = (
            signal.fftconvolve(voice_active, smooth_kernel, mode="same")
            if n > 4096 and smooth_win > 64
            else np.convolve(voice_active, smooth_kernel, mode="same")
        )
        duck_curve = np.clip(duck_raw, 0.0, 1.0).astype(np.float32)

        min_gain = 10.0 ** (profile.reduction_db / 20.0)
        gain_envelope = (1.0 - duck_curve * (1.0 - min_gain))[:, None]

        if not profile.spectral_voice_priority:
            return (bg * gain_envelope).astype(np.float32)

        # Ducking Espectral: atenua 100% da redução nos médios da voz (300-3500 Hz) e apenas 45% no resto
        sos_mid = signal.butter(2, [300.0, 3500.0], btype="bandpass", fs=self.sr, output="sos")
        mid_band = np.column_stack([
            signal.sosfilt(sos_mid, bg[:, 0]),
            signal.sosfilt(sos_mid, bg[:, 1]),
        ])
        outer_band = bg - mid_band
        mild_gain_envelope = (1.0 - duck_curve * (1.0 - min_gain) * 0.45)[:, None]
        result = mid_band * gain_envelope + outer_band * mild_gain_envelope
        return result.astype(np.float32)

    def _ensure_stereo(self, audio: np.ndarray) -> np.ndarray:
        if audio.ndim == 1:
            return np.column_stack([audio, audio]).astype(np.float32)
        if audio.shape[1] == 1:
            return np.column_stack([audio[:, 0], audio[:, 0]]).astype(np.float32)
        return audio[:, :2].astype(np.float32)

    def _apply_constant_pan(self, stereo: np.ndarray, pan: float) -> np.ndarray:
        pan = max(-1.0, min(1.0, pan))
        angle = (pan + 1.0) * (math.pi / 4.0)
        left_gain = math.cos(angle)
        right_gain = math.sin(angle)
        out = stereo.copy()
        out[:, 0] *= left_gain
        out[:, 1] *= right_gain
        return out.astype(np.float32)

    def _apply_dynamic_pan(self, stereo: np.ndarray, pan_curve: np.ndarray) -> np.ndarray:
        angles = (np.clip(pan_curve, -1.0, 1.0) + 1.0) * (np.pi / 4.0)
        out = stereo.copy()
        out[:, 0] *= np.cos(angles)
        out[:, 1] *= np.sin(angles)
        return out.astype(np.float32)

    def _lowpass(self, stereo: np.ndarray, cutoff_hz: float) -> np.ndarray:
        sos = signal.butter(2, cutoff_hz, btype="lowpass", fs=self.sr, output="sos")
        return np.column_stack([
            signal.sosfilt(sos, stereo[:, 0]),
            signal.sosfilt(sos, stereo[:, 1]),
        ]).astype(np.float32)

    def _simple_room_reflection(self, stereo: np.ndarray, delay_ms: int, decay: float) -> np.ndarray:
        delay_samples = max(1, int(self.sr * (delay_ms / 1000.0)))
        out = stereo.copy()
        if out.shape[0] > delay_samples:
            out[delay_samples:, 0] += stereo[:-delay_samples, 1] * decay
            out[delay_samples:, 1] += stereo[:-delay_samples, 0] * decay
        return out.astype(np.float32)
