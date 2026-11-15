# Role: policy
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
from scipy import signal

from backend.models.project import AcousticEventType, AcousticMarker


class DspAnalyzer:
    """
    Raio-X Semântico e Sonificador de Medidores:
    - Detecta automaticamente respirações, pausas longas, cliques de boca, clipping e transientes.
    - Encontra Zero-Crossing para cortes sem estalo (pop/click).
    - Mede LUFS aproximado, True Peak e mascaramento espectral entre Voz e Música/SFX.
    - Sintetiza sonda de compressão (Gain Reduction Probe) e Solo de Banda de EQ.
    """

    def __init__(self, sample_rate: int = 44100) -> None:
        self.sr = sample_rate

    @staticmethod
    def _finite(audio: np.ndarray, dtype: Any = np.float32) -> np.ndarray:
        return np.nan_to_num(np.asarray(audio, dtype=dtype), nan=0.0, posinf=1.0, neginf=-1.0)

    def find_nearest_zero_crossing(self, audio: np.ndarray, target_sample: int, search_window_ms: int = 15) -> int:
        if audio.size == 0:
            return 0
        mono = self._finite(audio[:, 0] if audio.ndim > 1 else audio)
        n = mono.shape[0]
        target_sample = max(0, min(n - 1, target_sample))
        radius = max(1, int(self.sr * search_window_ms / 1000.0))
        start = max(0, target_sample - radius)
        end = min(n - 1, target_sample + radius)
        segment = mono[start : end + 1]
        if segment.size < 2:
            return target_sample

        # Procura troca de sinal ou ponto mais próximo de zero
        signs = np.sign(segment)
        zero_crossings = np.where(np.diff(signs) != 0)[0]
        if zero_crossings.size > 0:
            candidates = start + zero_crossings
            best_idx = int(candidates[np.argmin(np.abs(candidates - target_sample))])
            return best_idx

        return int(start + np.argmin(np.abs(segment)))

    def detect_sync_point_ms(self, audio: np.ndarray, sr: int = 44100) -> Tuple[int, float, float]:
        """
        Detecta o milissegundo exato do pico de impacto principal (Sync Point) de um Efeito Sonoro,
        além do Peak dBFS e RMS dBFS.
        """
        if audio.size == 0:
            return 0, -96.0, -96.0

        clean = self._finite(audio)
        mono = np.mean(clean, axis=1) if clean.ndim > 1 else clean
        abs_sig = np.abs(mono)
        peak_idx = int(np.argmax(abs_sig))
        peak_val = float(abs_sig[peak_idx])
        rms_val = float(np.sqrt(np.mean(mono ** 2)))

        peak_db = 20.0 * math.log10(max(peak_val, 1e-6))
        rms_db = 20.0 * math.log10(max(rms_val, 1e-6))
        sync_point_ms = int((peak_idx / float(sr)) * 1000.0)
        return sync_point_ms, round(peak_db, 2), round(rms_db, 2)

    def analyze_semantic_xray(
        self,
        audio: np.ndarray,
        line_id: str,
        line_offset_ms: int = 0,
    ) -> List[AcousticMarker]:
        """
        Analisa um arquivo/buffer de voz ou instrumento e gera marcadores navegáveis por teclado
        substituindo a necessidade de enxergar a forma de onda:
        - CLIPPING: Picos >= -0.3 dBFS.
        - LONG_PAUSE: Silêncio prolongado (RMS < -42 dBFS por >= 400ms).
        - BREATH: Fricção em 2.5kHz-7kHz com razão de energia e RMS compatível com respiração humana.
        - MOUTH_CLICK: Impulso de curtíssimo intervalo com alto fator de crista / curtose.
        - TRANSIENT: Ataque acústico abrupto com alta variação de fluxo espectral / energia.
        """
        markers: List[AcousticMarker] = []
        if audio.size == 0:
            return markers

        clean = self._finite(audio)
        mono = np.mean(clean, axis=1).astype(np.float32) if clean.ndim > 1 else clean
        total_samples = mono.shape[0]
        if total_samples < 64:
            return markers

        # --- 1. Filtros para Detecção de Respiração (2.5k - 7kHz vs Graves < 1kHz) ---
        nyq = self.sr * 0.5
        high_fric = min(nyq * 0.9, 7000.0)
        low_fric = min(high_fric - 300.0, 2500.0)
        low_voice = min(nyq * 0.9, 1000.0)

        sos_fric = signal.butter(2, [low_fric, high_fric], btype="bandpass", fs=self.sr, output="sos")
        sos_low = signal.butter(2, low_voice, btype="lowpass", fs=self.sr, output="sos")

        fric_sig = signal.sosfilt(sos_fric, mono)
        low_sig = signal.sosfilt(sos_low, mono)

        # --- 2. Análise em Frames de 30ms para Clipping, Pausa Longa e Respiração ---
        win_ms = 30
        hop_samples = max(1, int(self.sr * (win_ms / 1000.0)))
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
            frame_start_ms = line_offset_ms + int((s_idx / float(self.sr)) * 1000.0)
            frame_end_ms = line_offset_ms + int((e_idx / float(self.sr)) * 1000.0)

            # 2.1 Clipping (Pico >= -0.3 dBFS)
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

            # 2.2 Pausa longa (RMS < -42 dBFS por >= 400ms)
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

            # 2.3 Detecção de Respiração (BREATH):
            # Energia na faixa de fricção (2.5k - 7kHz) proeminente frente aos graves (< 1kHz),
            # nível dinâmico de respiração (-48 dBFS <= RMS <= -16 dBFS) e ausência de clipping.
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

        # Esvazia pausas e respirações que chegam até o final do áudio
        if pause_run_start is not None:
            p_end = line_offset_ms + int((total_samples / float(self.sr)) * 1000.0)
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
            b_end = line_offset_ms + int((total_samples / float(self.sr)) * 1000.0)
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

        # --- 3. Detecção de Cliques de Boca (MOUTH_CLICK: Janela curta de 8ms, Alto Fator de Crista/Curtose) ---
        click_win_ms = 8
        click_samples = max(32, int(self.sr * (click_win_ms / 1000.0)))
        click_hop = click_samples // 2
        n_click_frames = max(1, total_samples // click_hop)

        last_click_ms = -100
        click_times: List[int] = []

        # Coleta intervalos de respiração para evitar falso-positivo em sopro contínuo
        breath_intervals = [
            (m.start_ms, m.end_ms) for m in markers if m.event_type == AcousticEventType.BREATH
        ]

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

            # Curtose amostral
            var = float(np.var(c_frame)) + 1e-9
            m4 = float(np.mean((c_frame - np.mean(c_frame)) ** 4))
            kurtosis = m4 / (var ** 2)

            t_ms = line_offset_ms + int((cs_idx / float(self.sr)) * 1000.0)

            in_breath = any(bs <= t_ms <= be for bs, be in breath_intervals)
            if in_breath:
                continue

            # Clique de boca audível e impulsivo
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

        # --- 4. Detecção de Transientes (TRANSIENT: Onset com Salto Brusco de Energia/Fluxo) ---
        trans_win_ms = 15
        trans_hop = max(16, int(self.sr * (trans_win_ms / 1000.0)))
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
            onset_ms = line_offset_ms + int((ts_idx / float(self.sr)) * 1000.0)

            delta_db = curr_energy_db - prev_energy_db
            prev_energy_db = curr_energy_db

            # Salto abrupto de energia (>= 11.0 dB) indicando ataque/transiente não-clipping e não-click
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

        # Ordena marcadores cronologicamente
        markers.sort(key=lambda m: (m.start_ms, m.end_ms))
        return markers

    def get_k_weighting_filters(self, fs: Optional[int] = None) -> Tuple[Tuple[np.ndarray, np.ndarray], Tuple[np.ndarray, np.ndarray]]:
        """
        Retorna os coeficientes dos filtros ponderados K (ITU-R BS.1770-4) para qualquer sample rate:
        - Estágio 1: Pré-filtro (High-Shelf) simulando o efeito acústico da cabeça humana (~1.68 kHz).
        - Estágio 2: Filtro RLB (Passa-Alta Butterworth de 2ª ordem a ~38 Hz).
        """
        sr = float(fs or self.sr)
        # Estágio 1: High shelf pré-filtro
        b_d = np.array([1.53512485958697, -2.69169618940638, 1.19839281085285], dtype=np.float64)
        a_d = np.array([1.0, -1.69065929318241, 0.73248077421585], dtype=np.float64)
        K = 2.0 * 48000.0
        num_s0 = b_d[0] + b_d[1] + b_d[2]
        num_s1 = 2.0 * (b_d[0] - b_d[2]) / K
        num_s2 = (b_d[0] - b_d[1] + b_d[2]) / (K**2)
        den_s0 = a_d[0] + a_d[1] + a_d[2]
        den_s1 = 2.0 * (a_d[0] - a_d[2]) / K
        den_s2 = (a_d[0] - a_d[1] + a_d[2]) / (K**2)
        Kt = 2.0 * sr
        b_s = np.array([num_s0 + num_s1 * Kt + num_s2 * (Kt**2), 2.0 * num_s0 - 2.0 * num_s2 * (Kt**2), num_s0 - num_s1 * Kt + num_s2 * (Kt**2)])
        a_s = np.array([den_s0 + den_s1 * Kt + den_s2 * (Kt**2), 2.0 * den_s0 - 2.0 * den_s2 * (Kt**2), den_s0 - den_s1 * Kt + den_s2 * (Kt**2)])
        b_s /= a_s[0]
        a_s /= a_s[0]

        # Estágio 2: Filtro RLB passa-alta
        b_d2 = np.array([1.0, -2.0, 1.0], dtype=np.float64)
        a_d2 = np.array([1.0, -1.99004745483398, 0.99007225036621], dtype=np.float64)
        num2_s0 = b_d2[0] + b_d2[1] + b_d2[2]
        num2_s1 = 2.0 * (b_d2[0] - b_d2[2]) / K
        num2_s2 = (b_d2[0] - b_d2[1] + b_d2[2]) / (K**2)
        den2_s0 = a_d2[0] + a_d2[1] + a_d2[2]
        den2_s1 = 2.0 * (a_d2[0] - a_d2[2]) / K
        den2_s2 = (a_d2[0] - a_d2[1] + a_d2[2]) / (K**2)
        b_hp = np.array([num2_s0 + num2_s1 * Kt + num2_s2 * (Kt**2), 2.0 * num2_s0 - 2.0 * num2_s2 * (Kt**2), num2_s0 - num2_s1 * Kt + num2_s2 * (Kt**2)])
        a_hp = np.array([den2_s0 + den2_s1 * Kt + den2_s2 * (Kt**2), 2.0 * den2_s0 - 2.0 * den2_s2 * (Kt**2), den2_s0 - den2_s1 * Kt + den2_s2 * (Kt**2)])
        b_hp /= a_hp[0]
        a_hp /= a_hp[0]
        return (b_s, a_s), (b_hp, a_hp)

    def measure_integrated_lufs(self, audio: np.ndarray, fs: Optional[int] = None) -> float:
        """
        Mede a Sonoridade Integrada Oficial segundo a norma ITU-R BS.1770-4:
        - Filtragem em 2 estágios (High-Shelf + RLB).
        - Janelamento retangular em blocos de 400ms com sobreposição de 75% (passo de 100ms).
        - Gating absoluto em -70.0 LKFS.
        - Gating relativo em -10.0 LU abaixo da média dos blocos acima do limiar absoluto.
        """
        sr = fs or self.sr
        if audio is None or audio.size == 0:
            return -70.0
        data = self._finite(audio, dtype=np.float64)
        if data.ndim == 1:
            data = data[:, np.newaxis]
        n_ch = data.shape[1]
        (b_s, a_s), (b_hp, a_hp) = self.get_k_weighting_filters(sr)
        filtered = np.zeros_like(data)
        for ch in range(n_ch):
            y = signal.lfilter(b_s, a_s, data[:, ch])
            filtered[:, ch] = signal.lfilter(b_hp, a_hp, y)

        block_size = int(round(0.400 * sr))
        step_size = int(round(0.100 * sr))
        n_samples = filtered.shape[0]
        if n_samples < block_size:
            pad = np.zeros((block_size - n_samples, n_ch), dtype=np.float64)
            filtered = np.vstack([filtered, pad])
            n_samples = block_size

        n_blocks = 1 + (n_samples - block_size) // step_size
        weights = [1.0, 1.0] if n_ch == 2 else [1.0] * n_ch
        block_powers = np.zeros(n_blocks, dtype=np.float64)
        for j in range(n_blocks):
            start = j * step_size
            block = filtered[start : start + block_size, :]
            p = 0.0
            for ch in range(n_ch):
                p += weights[ch] * np.mean(block[:, ch] ** 2)
            block_powers[j] = p

        block_l = -0.691 + 10.0 * np.log10(np.maximum(block_powers, 1e-12))
        idx_abs = np.where(block_l > -70.0)[0]
        if len(idx_abs) == 0:
            return -70.0

        mean_p_abs = float(np.mean(block_powers[idx_abs]))
        gamma_rel = -0.691 + 10.0 * np.log10(max(mean_p_abs, 1e-12)) - 10.0

        idx_rel = np.where((block_l > -70.0) & (block_l > gamma_rel))[0]
        if len(idx_rel) == 0:
            return -70.0

        mean_p_rel = float(np.mean(block_powers[idx_rel]))
        lufs = -0.691 + 10.0 * np.log10(max(mean_p_rel, 1e-12))
        return float(round(lufs, 1))

    def measure_true_peak(self, audio: np.ndarray, fs: Optional[int] = None) -> Tuple[float, float]:
        """Mede o Pico Real (True Peak) ITU-R BS.1770-4 com sobreamostragem 4x em blocos."""
        if audio is None or audio.size == 0:
            return 0.0, -96.0
        data = self._finite(audio)
        n = data.shape[0]
        peak_lin = 0.0
        step, pad = 65536, 64
        for i in range(0, n, step):
            s0, s1 = max(0, i - pad), min(n, i + step + pad)
            ov = signal.resample_poly(data[s0:s1], 4, 1, axis=0)
            c0 = (i - s0) * 4
            c1 = c0 + min(step, n - i) * 4
            blk_max = float(np.max(np.abs(ov[c0:c1]))) if c1 > c0 else 0.0
            if blk_max > peak_lin:
                peak_lin = blk_max
        return peak_lin, float(round(20.0 * math.log10(max(peak_lin, 1e-6)), 2))

    def apply_true_peak_limiter(self, audio: np.ndarray, ceiling_dbtp: float = -1.0, fs: Optional[int] = None) -> np.ndarray:
        """
        Limiter de Pico Real com lookahead e envelope dinâmico (ataque 1ms, release 50ms)
        garantindo matematicamente que o sinal não ultrapasse o teto ceiling_dbtp.
        """
        sr = fs or self.sr
        if audio is None or audio.size == 0:
            return audio
        data = self._finite(audio)
        ceiling_lin = float(10.0 ** (ceiling_dbtp / 20.0))
        _, peak_dbtp = self.measure_true_peak(data, sr)
        if peak_dbtp <= ceiling_dbtp:
            return data

        oversampled = signal.resample_poly(data, 4, 1, axis=0)
        abs_over = np.max(np.abs(oversampled), axis=-1) if oversampled.ndim > 1 else np.abs(oversampled)
        target_gain = np.ones_like(abs_over)
        over_mask = abs_over > ceiling_lin
        target_gain[over_mask] = ceiling_lin / np.maximum(abs_over[over_mask], 1e-6)

        fs4 = sr * 4
        alpha_att = float(np.exp(-1.0 / (fs4 * 0.001)))
        alpha_rel = float(np.exp(-1.0 / (fs4 * 0.050)))
        smoothed = np.ones_like(target_gain)
        curr = 1.0
        for i in range(len(target_gain)):
            tg = target_gain[i]
            if tg < curr:
                curr = alpha_att * curr + (1.0 - alpha_att) * tg
            else:
                curr = alpha_rel * curr + (1.0 - alpha_rel) * tg
            smoothed[i] = curr

        gain_orig = smoothed[::4][:data.shape[0]]
        if len(gain_orig) < data.shape[0]:
            gain_orig = np.pad(gain_orig, (0, data.shape[0] - len(gain_orig)), mode="edge")
        if data.ndim > 1:
            gain_orig = gain_orig[:, np.newaxis]

        limited = data * gain_orig
        cur_tp_lin, _ = self.measure_true_peak(limited, sr)
        if cur_tp_lin > ceiling_lin:
            limited = limited * (ceiling_lin / (cur_tp_lin + 1e-7))
        return limited.astype(np.float32)

    def normalize_lufs(
        self, audio: np.ndarray, target_lufs: float = -16.0, ceiling_dbtp: float = -1.0, fs: Optional[int] = None
    ) -> Tuple[np.ndarray, float, float]:
        """Aplica ganho de normalização para o preset LUFS e limita via True-Peak Limiter."""
        sr = fs or self.sr
        if audio is None or audio.size == 0:
            return audio, 0.0, -70.0
        data = self._finite(audio)
        if target_lufs is None or target_lufs >= 0.0:
            limited = self.apply_true_peak_limiter(data, ceiling_dbtp, sr)
            final_lufs = self.measure_integrated_lufs(limited, sr)
            return limited, 0.0, final_lufs

        current_lufs = self.measure_integrated_lufs(data, sr)
        if current_lufs <= -69.5 or not np.isfinite(current_lufs):
            return data.copy(), 0.0, current_lufs
        gain_db = float(target_lufs - current_lufs)
        gain_lin = float(10.0 ** (gain_db / 20.0))
        amplified = data * gain_lin
        limited = self.apply_true_peak_limiter(amplified, ceiling_dbtp, sr)
        final_lufs = self.measure_integrated_lufs(limited, sr)
        return limited, round(gain_db, 2), final_lufs

    def measure_mix_health(
        self,
        voice_bus: np.ndarray,
        bg_bus: np.ndarray,
    ) -> Dict[str, Any]:
        """
        Gera o Resumo Falado de Mixagem (Tecla M / Resumo de Saúde):
        - LUFS Integrado oficial ITU-R BS.1770-4
        - True Peak dBTP com sobreamostragem 4x sinc
        - Índice de Mascaramento Vocal (300 Hz - 3.5 kHz)
        """
        voice_bus, bg_bus = self._finite(voice_bus), self._finite(bg_bus)
        master = voice_bus + bg_bus
        if master.size == 0:
            return {
                "integrated_lufs": -70.0,
                "true_peak_db": -70.0,
                "headroom_db": 70.0,
                "voice_masking_percent": 0.0,
                "status_spoken": "Silêncio total na mixagem.",
            }

        lufs = self.measure_integrated_lufs(master, self.sr)
        _, peak_db = self.measure_true_peak(master, self.sr)
        headroom_db = round(-peak_db, 1)

        # Mede energia na faixa da fala (300 Hz - 3500 Hz) entre voz e fundo
        sos = signal.butter(2, [300.0, 3500.0], btype="bandpass", fs=self.sr, output="sos")
        v_mono = np.mean(voice_bus, axis=1) if voice_bus.ndim > 1 else voice_bus
        b_mono = np.mean(bg_bus, axis=1) if bg_bus.ndim > 1 else bg_bus

        v_mid_rms = float(np.sqrt(np.mean(signal.sosfilt(sos, v_mono) ** 2))) + 1e-6
        b_mid_rms = float(np.sqrt(np.mean(signal.sosfilt(sos, b_mono) ** 2)))

        masking_ratio = min(100.0, round((b_mid_rms / (v_mid_rms + b_mid_rms)) * 100.0, 1))
        clip_warning = "Atenção: risco de distorção no pico!" if peak_db > -0.5 else "Margem de pico segura."
        mask_warning = (
            f"Atenção: Música e efeitos ocupam {masking_ratio:.0f}% da faixa de frequência da voz."
            if masking_ratio > 38.0
            else f"Clareza vocal excelente (mascaramento de apenas {masking_ratio:.0f}%)."
        )

        spoken = (
            f"Resumo de Mixagem: Volume integrado em {lufs} LUFS. "
            f"Pico máximo em {peak_db} dBTP ({clip_warning}) "
            f"{mask_warning}"
        )
        return {
            "integrated_lufs": lufs,
            "true_peak_db": peak_db,
            "headroom_db": headroom_db,
            "voice_masking_percent": masking_ratio,
            "status_spoken": spoken,
        }

    def synthesize_gain_reduction_probe(self, gain_reduction_db_curve: np.ndarray, duration_ms: int = 600) -> np.ndarray:
        """
        Sonifica a atuação do compressor: gera um tom senoidal suave onde a frequência e amplitude
        refletem o quanto o compressor está segurando o áudio em tempo real.
        """
        n = int(self.sr * (duration_ms / 1000.0))
        t = np.linspace(0, duration_ms / 1000.0, n, endpoint=False)
        avg_gr = float(np.mean(np.abs(gain_reduction_db_curve))) if gain_reduction_db_curve.size > 0 else 3.0
        freq = max(180.0, 520.0 - avg_gr * 25.0)
        tone = 0.25 * np.sin(2 * np.pi * freq * t) * np.exp(-t * 2.5)
        return np.column_stack([tone, tone]).astype(np.float32)

    def apply_eq_band_solo(self, audio: np.ndarray, center_hz: float, q: float = 3.0) -> np.ndarray:
        """
        Varredura de Ressonância: Isola apenas a faixa de frequência selecionada no Equalizador
        para que o usuário cego ouça exatamente o que está cortando ou aumentando.
        """
        if audio is None or audio.size == 0:
            return audio
        data = self._finite(audio)
        center_hz = max(40.0, min(self.sr * 0.45, center_hz))
        bw = max(20.0, center_hz / max(0.5, q))
        low, high = max(20.0, center_hz - bw / 2.0), min(self.sr * 0.48, center_hz + bw / 2.0)
        sos = signal.butter(2, [low, high], btype="bandpass", fs=self.sr, output="sos")
        if data.ndim > 1:
            return np.column_stack([signal.sosfilt(sos, data[:, 0]), signal.sosfilt(sos, data[:, 1])]).astype(np.float32)
        return signal.sosfilt(sos, data).astype(np.float32)


_default_analyzer = DspAnalyzer()


def get_k_weighting_filters(fs: Optional[int] = None):
    return _default_analyzer.get_k_weighting_filters(fs)


def measure_integrated_lufs(audio: np.ndarray, fs: Optional[int] = None) -> float:
    return _default_analyzer.measure_integrated_lufs(audio, fs)


def measure_true_peak(audio: np.ndarray, fs: Optional[int] = None) -> Tuple[float, float]:
    return _default_analyzer.measure_true_peak(audio, fs)


def apply_true_peak_limiter(audio: np.ndarray, fs: Optional[int] = None, ceiling_dbtp: float = -1.0) -> np.ndarray:
    return _default_analyzer.apply_true_peak_limiter(audio, ceiling_dbtp=ceiling_dbtp, fs=fs)


def normalize_lufs(
    audio: np.ndarray, target_lufs: Optional[float] = -16.0, ceiling_dbtp: float = -1.0, fs: Optional[int] = None
) -> Tuple[np.ndarray, float, float]:
    return _default_analyzer.normalize_lufs(audio, target_lufs=target_lufs, ceiling_dbtp=ceiling_dbtp, fs=fs)


def measure_mix_health(voice_bus: np.ndarray, bg_bus: np.ndarray) -> Dict[str, Any]:
    return _default_analyzer.measure_mix_health(voice_bus, bg_bus)

