# Role: adapter
"""Adaptador HTTP `/with-timestamps`, decodificação estéreo e alinhamento de palavras."""
from __future__ import annotations

import base64
import io
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx as _httpx_default
import numpy as np
import soundfile as sf

from backend.services.editor_comments import strip_editor_comments
from backend.services.elevenlabs_context_policy import (
    prepare_elevenlabs_v4_context,
    restore_original_initial_in_words,
)


def _httpx_mod() -> Any:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "httpx", _httpx_default) if mod is not None else _httpx_default


class TtsClientAlignmentMixin:
    """Executa chamadas TTS `/with-timestamps`, decodifica MP3/WAV e converte alinhamentos."""

    def _call_elevenlabs_with_timestamps(
        self,
        voice_id: str,
        model_id: str,
        text: str,
        previous_text: Optional[str],
        next_text: Optional[str],
        stability: float,
        similarity_boost: float,
        style: float,
        seed: Optional[int],
        out_wav_path: Path,
    ) -> Tuple[bool, int, List[Tuple[str, int, int]], str]:
        """Chama POST /v1/text-to-speech/{voice_id}/with-timestamps e decodifica áudio/alinhamento."""
        url = f"{self.ELEVENLABS_BASE_URL}/text-to-speech/{voice_id}/with-timestamps?output_format=mp3_44100_128"
        # Comentários do editor (`// ...`) nunca são enviados à API e falas sem tag recebem fronteira fechada.
        original_clean_text = strip_editor_comments(text)
        payload_text, safe_prev, safe_next, restored_initial = prepare_elevenlabs_v4_context(
            text=original_clean_text,
            previous_text=previous_text,
            next_text=next_text,
        )
        payload: Dict[str, Any] = {
            "text": payload_text,
            "model_id": model_id,
            "voice_settings": {
                "stability": round(float(stability), 2),
                "similarity_boost": round(float(similarity_boost), 2),
                "style": round(float(style), 2),
                "use_speaker_boost": True,
            },
        }
        if safe_prev:
            payload["previous_text"] = safe_prev[:500]
        if safe_next:
            payload["next_text"] = safe_next[:500]
        if seed is not None:
            payload["seed"] = int(seed)

        try:
            with _httpx_mod().Client(timeout=20.0) as client:
                resp = client.post(
                    url,
                    headers={
                        "xi-api-key": self._api_key,
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
                if resp.status_code != 200:
                    return False, 0, [], f"HTTP_{resp.status_code}:{resp.text[:200]}"

                data = resp.json()
                audio_b64 = data.get("audio_base64", "")
                if not audio_b64:
                    return False, 0, [], "EMPTY_AUDIO_BASE64"

                raw_bytes = base64.b64decode(audio_b64)
                stereo_sig = self._decode_audio_bytes_to_stereo(raw_bytes)
                sf.write(str(out_wav_path), stereo_sig, self.sr)
                dur_ms = int((stereo_sig.shape[0] / float(self.sr)) * 1000.0)

                alignment = data.get("alignment") or data.get("normalized_alignment") or {}
                word_timings = self._convert_char_alignment_to_words(payload_text, alignment, dur_ms)
                word_timings = restore_original_initial_in_words(
                    word_timings,
                    original_clean_text,
                    restored_initial,
                )
                return True, dur_ms, word_timings, ""
        except Exception as exc:
            return False, 0, [], f"EXC:{type(exc).__name__}:{str(exc)[:120]}"

    def _decode_audio_bytes_to_stereo(self, raw_bytes: bytes) -> np.ndarray:
        """Decodifica MP3/WAV/FLAC para estéreo float32 em `self.sr` sem aceitar payload inválido."""
        if not raw_bytes:
            raise ValueError("Payload de áudio vazio recebido da API.")
        try:
            with io.BytesIO(raw_bytes) as bio:
                sig, file_sr = sf.read(bio, dtype="float32", always_2d=True)
                if sig.shape[1] == 1:
                    sig = np.column_stack([sig[:, 0], sig[:, 0]])
                else:
                    sig = sig[:, :2]
                if file_sr > 0 and file_sr != self.sr and sig.shape[0] > 1:
                    new_len = max(1, int(round(sig.shape[0] * (float(self.sr) / float(file_sr)))))
                    x_old = np.linspace(0.0, 1.0, sig.shape[0])
                    x_new = np.linspace(0.0, 1.0, new_len)
                    left = np.interp(x_new, x_old, sig[:, 0])
                    right = np.interp(x_new, x_old, sig[:, 1])
                    sig = np.column_stack([left, right])
                return sig.astype(np.float32)
        except Exception as exc:
            raise ValueError(f"Payload de áudio inválido ou corrompido ({len(raw_bytes)}B): {exc}") from exc

    def _convert_char_alignment_to_words(
        self,
        text: str,
        alignment: Dict[str, Any],
        total_dur_ms: int,
    ) -> List[Tuple[str, int, int]]:
        chars: List[str] = alignment.get("characters") or []
        starts: List[float] = alignment.get("character_start_times_seconds") or []
        ends: List[float] = alignment.get("character_end_times_seconds") or []

        if not chars or len(chars) != len(starts) or len(chars) != len(ends):
            return self._estimate_word_timings_proportional(text, total_dur_ms)

        words: List[Tuple[str, int, int]] = []
        curr_chars: List[str] = []
        w_start_ms: Optional[int] = None
        w_end_ms: int = 0
        # Audio Tags v4 (`[sad]`, `[short pause]`) não devem virar WordTokens no roteiro.
        tag_depth = 0

        def _flush() -> None:
            nonlocal curr_chars, w_start_ms
            if curr_chars and w_start_ms is not None:
                words.append(("".join(curr_chars), w_start_ms, max(w_start_ms + 80, w_end_ms)))
            curr_chars = []
            w_start_ms = None

        for ch, s_sec, e_sec in zip(chars, starts, ends):
            if ch == "[":
                _flush()
                tag_depth += 1
                continue
            if ch == "]" and tag_depth > 0:
                tag_depth -= 1
                continue
            if tag_depth > 0:
                continue
            if ch.isspace():
                _flush()
            else:
                if w_start_ms is None:
                    w_start_ms = int(float(s_sec) * 1000.0)
                w_end_ms = int(float(e_sec) * 1000.0)
                curr_chars.append(ch)

        _flush()
        return words if words else self._estimate_word_timings_proportional(text, total_dur_ms)

    def _estimate_word_timings_proportional(
        self,
        text: str,
        total_dur_ms: int,
    ) -> List[Tuple[str, int, int]]:
        raw_words = re.sub(r"\[[^\]]*\]", " ", text).split()
        if not raw_words:
            raw_words = ["..."]
        weights = [max(2, len(w)) for w in raw_words]
        total_w = sum(weights)
        curr_ms = 0
        result: List[Tuple[str, int, int]] = []
        for idx, (w, weight) in enumerate(zip(raw_words, weights)):
            dur = int((weight / float(total_w)) * (total_dur_ms - 120))
            dur = max(140, dur)
            end_ms = (
                min(total_dur_ms, curr_ms + dur)
                if idx < len(raw_words) - 1
                else max(curr_ms + 140, total_dur_ms - 60)
            )
            result.append((w, curr_ms, end_ms))
            curr_ms = end_ms
        return result
