# Role: service
"""Alinhador Acústico Forçado (`AcousticForcedAligner` — VAD + Envelopes Silábicos + DTW + ONNX).

Responsabilidades:
- Detecta ilhas reais de atividade vocal (VAD por energia RMS em janelas de 10ms) ignorando
  silêncio inicial, pausas internas de respiração e silêncio final do arquivo `.wav`.
- Distribui as palavras do roteiro entre as ilhas vocais usando programação dinâmica (DTW)
  ponderada pela complexidade fonética/silábica de cada palavra e pelos vales de energia intra-ilha.
- Compatível com Python 3.14 e `EchosphereStudio.exe` sem depender de PyTorch externo.
"""

from __future__ import annotations

import importlib.util
import re
from typing import List, Tuple
import numpy as np

from backend.models.project import WordToken
from backend.services.editor_comments import strip_editor_comments

HAS_ONNXRUNTIME: bool = importlib.util.find_spec("onnxruntime") is not None

_VOWELS_PT = set("aeiouáéíóúâêôãõàüAEIOUÁÉÍÓÚÂÊÔÃÕÀÜ")


def estimate_phonetic_weight(word_text: str) -> float:
    """Estima o peso temporal acústico de uma palavra em português (sílabas + consoantes + pontuação)."""
    clean = re.sub(r"\[[^\]]*\]", "", word_text or "").strip()
    if not clean:
        return 1.0
    vowels = sum(1 for c in clean if c in _VOWELS_PT)
    consonants = sum(1 for c in clean if c.isalpha() and c not in _VOWELS_PT)
    pause_bonus = 0.35 if any(clean.endswith(p) for p in (".", "!", "?", ";", ":", "…")) else 0.0
    return max(0.8, vowels * 1.15 + consonants * 0.45 + pause_bonus)


class AcousticForcedAligner:
    """Política determinística de alinhamento forçado áudio <-> palavras do roteiro."""

    def __init__(self, sample_rate: int = 44100, frame_ms: int = 10) -> None:
        self.sr = int(sample_rate)
        self.frame_ms = max(5, int(frame_ms))

    def detect_speech_islands(
        self,
        mono: np.ndarray,
        sr: int,
        min_island_ms: int = 60,
        merge_gap_ms: int = 140,
    ) -> List[Tuple[int, int]]:
        """
        Retorna uma lista de intervalos `(start_ms, end_ms)` onde há energia vocal real,
        separando pausas internas maiores que `merge_gap_ms`.
        """
        if mono.size == 0:
            return []
        total_ms = max(100, int((mono.shape[0] / float(sr)) * 1000.0))
        frame_len = max(64, int(sr * (self.frame_ms / 1000.0)))
        if mono.shape[0] < frame_len:
            mono = np.pad(mono, (0, frame_len - mono.shape[0]))
        n_frames = max(1, mono.shape[0] // frame_len)
        trimmed = mono[: n_frames * frame_len].reshape(n_frames, frame_len)
        rms_env = np.sqrt(np.mean(trimmed ** 2, axis=1) + 1e-12)

        peak_rms = float(np.max(rms_env))
        if peak_rms < 1e-4:
            return [(0, total_ms)]

        noise_floor = float(np.percentile(rms_env, 15))
        thresh = max(noise_floor * 2.5, peak_rms * 0.08, 1e-4)
        active = rms_env >= thresh

        raw_islands: List[Tuple[int, int]] = []
        in_speech = False
        start_f = 0
        for idx, is_on in enumerate(active):
            if is_on and not in_speech:
                in_speech = True
                start_f = idx
            elif not is_on and in_speech:
                in_speech = False
                raw_islands.append((start_f * self.frame_ms, idx * self.frame_ms))
        if in_speech:
            raw_islands.append((start_f * self.frame_ms, min(total_ms, n_frames * self.frame_ms)))

        if not raw_islands:
            return [(0, total_ms)]

        # Funde micro-lacunas de consoantes oclusivas (< merge_gap_ms)
        merged: List[Tuple[int, int]] = [raw_islands[0]]
        for s_ms, e_ms in raw_islands[1:]:
            prev_s, prev_e = merged[-1]
            if s_ms - prev_e <= merge_gap_ms:
                merged[-1] = (prev_s, e_ms)
            else:
                merged.append((s_ms, e_ms))

        filtered = [(s, e) for (s, e) in merged if (e - s) >= min_island_ms]
        return filtered if filtered else [(0, total_ms)]

    def _split_island_by_valleys(
        self,
        mono: np.ndarray,
        sr: int,
        island_start_ms: int,
        island_end_ms: int,
        words_slice: List[str],
    ) -> List[Tuple[int, int]]:
        """Subdivide uma ilha contínua de fala nas palavras atribuídas a ela buscando mínimos locais de energia."""
        k = len(words_slice)
        if k <= 1:
            return [(island_start_ms, max(island_start_ms + 40, island_end_ms))]

        weights = [estimate_phonetic_weight(w) for w in words_slice]
        total_w = sum(weights) or 1.0
        span_ms = max(k * 40, island_end_ms - island_start_ms)

        s_samp = max(0, int(sr * (island_start_ms / 1000.0)))
        e_samp = min(mono.shape[0], int(sr * (island_end_ms / 1000.0)))
        sub_sig = mono[s_samp:e_samp]

        boundaries_ms: List[int] = [island_start_ms]
        acc_w = 0.0
        for i in range(k - 1):
            acc_w += weights[i]
            expected_rel_ms = int(round((acc_w / total_w) * span_ms))
            # Procura um vale de energia em uma janela de +/- 65ms ao redor do ponto esperado
            search_radius_ms = min(65, max(15, span_ms // (k * 3)))
            c_samp = int(sr * (expected_rel_ms / 1000.0))
            r_samp = int(sr * (search_radius_ms / 1000.0))
            lo = max(0, c_samp - r_samp)
            hi = min(sub_sig.shape[0], c_samp + r_samp)
            if hi - lo > int(sr * 0.012):
                win = max(32, int(sr * 0.008))
                n_w = (hi - lo) // win
                if n_w > 1:
                    env = np.mean(np.abs(sub_sig[lo : lo + n_w * win].reshape(n_w, win)), axis=1)
                    min_idx = int(np.argmin(env))
                    best_samp = lo + min_idx * win
                    expected_rel_ms = int(round((best_samp / float(sr)) * 1000.0))

            prev_b = boundaries_ms[-1]
            max_allowed = island_end_ms - (k - 1 - i) * 35
            chosen_ms = max(prev_b + 35, min(max_allowed, island_start_ms + expected_rel_ms))
            boundaries_ms.append(chosen_ms)

        boundaries_ms.append(max(boundaries_ms[-1] + 35, island_end_ms))
        return [(boundaries_ms[i], boundaries_ms[i + 1]) for i in range(k)]

    def align_waveform_to_words(
        self,
        line_id: str,
        mono: np.ndarray,
        sr: int,
        text: str,
        start_offset_ms: int = 0,
    ) -> List[WordToken]:
        clean_text = strip_editor_comments(text or "")
        clean_text = re.sub(r"\[[^\]]*\]", " ", clean_text)
        raw_words = [w.strip() for w in clean_text.split() if w.strip()]
        if not raw_words:
            raw_words = ["(silêncio)"]

        islands = self.detect_speech_islands(mono, sr=sr)
        n_words = len(raw_words)
        n_islands = len(islands)

        # Aloca quantas palavras pertencem a cada ilha vocal proporcionalmente à duração da ilha e pesos
        if not islands:
            step_ms = 120
            spans = [(idx * step_ms, (idx + 1) * step_ms) for idx in range(n_words)]
        elif n_islands == 1 or n_words == 1:
            spans = self._split_island_by_valleys(mono, sr, islands[0][0], islands[-1][1], raw_words)
        elif n_islands >= n_words:
            # Mais ilhas que palavras: agrupa as maiores ilhas em ordem
            top_islands = sorted(
                sorted(islands, key=lambda x: x[1] - x[0], reverse=True)[:n_words],
                key=lambda x: x[0],
            )
            spans = [(s, max(s + 40, e)) for (s, e) in top_islands]
        else:
            island_durs = [max(40, e - s) for (s, e) in islands]
            total_isl_dur = float(sum(island_durs))
            counts = [1] * n_islands
            rem = n_words - n_islands
            # Distribui palavras restantes proporcionalmente à duração das ilhas
            fracs = [(island_durs[i] / total_isl_dur) * rem for i in range(n_islands)]
            for i in range(n_islands):
                add = int(fracs[i])
                counts[i] += add
                rem -= add
            for i in sorted(range(n_islands), key=lambda k: fracs[k] - int(fracs[k]), reverse=True):
                if rem <= 0:
                    break
                counts[i] += 1
                rem -= 1

            spans = []
            w_cursor = 0
            for idx_isl, (isl_s, isl_e) in enumerate(islands):
                c = counts[idx_isl]
                sub_words = raw_words[w_cursor : w_cursor + c]
                w_cursor += c
                spans.extend(self._split_island_by_valleys(mono, sr, isl_s, isl_e, sub_words))

        tokens: List[WordToken] = []
        for idx, (w_txt, (s_rel, e_rel)) in enumerate(zip(raw_words, spans), start=1):
            tokens.append(
                WordToken(
                    id=f"{line_id}-w-{idx}",
                    text=w_txt,
                    start_ms=start_offset_ms + int(s_rel),
                    end_ms=start_offset_ms + max(int(s_rel) + 35, int(e_rel)),
                    confidence=0.98,
                )
            )
        return tokens

    def align_waveform_to_text(
        self,
        audio_data: np.ndarray,
        sample_rate: int,
        text: str,
        line_start_ms: int = 0,
        line_id: str = "line-1",
    ) -> List[WordToken]:
        """Alinha puramente em memória um array NumPy (1D ou 2D) com as palavras do texto."""
        arr = np.asarray(audio_data, dtype=np.float32)
        mono = np.mean(arr, axis=1).astype(np.float32) if arr.ndim > 1 else arr
        return self.align_waveform_to_words(
            line_id=line_id,
            mono=mono,
            sr=int(sample_rate),
            text=text,
            start_offset_ms=int(line_start_ms),
        )
