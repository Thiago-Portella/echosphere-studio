# Role: service
"""Mixin de adaptação de prompts e geração de efeitos sonoros (API ElevenLabs + fallback procedural)."""
from __future__ import annotations

import hashlib
import io
import logging
import re
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Union

import httpx as _httpx_default
import numpy as np
from scipy import signal
import soundfile as sf

from backend.services.elevenlabs.sfx_synthesis_policy import (
    adapt_sfx_prompt_to_english,
    generate_procedural_sfx,
    strip_accents,
)

_LOGGER_FALLBACK = logging.getLogger("backend.services.elevenlabs_service")


def _httpx_mod() -> Any:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "httpx", _httpx_default) if mod is not None else _httpx_default


def _logger() -> logging.Logger:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "_LOGGER", _LOGGER_FALLBACK) if mod is not None else _LOGGER_FALLBACK


class SfxGenerationMixin:
    """Fornece tradução acústica PT->EN e geração de efeitos sonoros com cache imutável."""

    def adapt_sfx_prompt_to_english(self, prompt: str) -> str:
        """Adapta e traduz o prompt de efeito sonoro de Português para Inglês acústico de estúdio."""
        return adapt_sfx_prompt_to_english(prompt)

    def _generate_procedural_sfx(
        self,
        prompt_en: str,
        duration_sec: float = 3.0,
        loop: bool = False,
    ) -> np.ndarray:
        """Síntese procedural autêntica de efeitos sonoros em float32 para fallback offline ou testes."""
        return generate_procedural_sfx(prompt_en, duration_sec=duration_sec, loop=loop, sr=self.sr)

    def generate_sound_effect(
        self,
        prompt: str,
        duration_seconds: Optional[float] = None,
        prompt_influence: float = 0.3,
        loop: bool = False,
        output_library_folder: Optional[Union[Path, str]] = None,
        sfx_librarian: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """Gera efeito sonoro via ElevenLabs Sound Effects com cache SHA-256 e fallback procedural."""
        dur_sec = max(0.5, min(22.0, float(duration_seconds))) if duration_seconds is not None else None
        prompt_en = self.adapt_sfx_prompt_to_english(prompt)

        cache_key = f"sfx|{prompt_en}|{dur_sec}|{prompt_influence}|{loop}"
        cache_hash = hashlib.sha256(cache_key.encode("utf-8")).hexdigest()[:32]
        cached_wav = self.sfx_cache_dir / f"{cache_hash}.wav"

        audio_stereo: Optional[np.ndarray] = None
        is_cache_hit = False

        if cached_wav.exists():
            try:
                audio_stereo, _ = sf.read(str(cached_wav), dtype="float32", always_2d=True)
                is_cache_hit = True
                self._session_cache_hits += 1
            except Exception as exc:
                _logger().debug("Falha ao ler cache SFX %s: %s", cached_wav, exc)
                audio_stereo = None

        if audio_stereo is None:
            sfx_api_err = ""
            if self._api_key and not self._api_key.startswith("mock_"):
                url = f"{self.ELEVENLABS_BASE_URL}/sound-effects"
                headers = {
                    "xi-api-key": self._api_key,
                    "Content-Type": "application/json",
                }
                body: Dict[str, Any] = {
                    "text": prompt_en,
                    "prompt_influence": float(prompt_influence),
                }
                if dur_sec is not None:
                    body["duration_seconds"] = dur_sec
                if loop:
                    body["loop"] = True
                try:
                    with _httpx_mod().Client(timeout=30.0) as client:
                        resp = client.post(url, json=body, headers=headers)
                        if resp.status_code == 200:
                            data_bytes = resp.content
                            audio_stereo, sr_api = sf.read(io.BytesIO(data_bytes), dtype="float32", always_2d=True)
                            if audio_stereo.shape[1] == 1:
                                audio_stereo = np.repeat(audio_stereo, 2, axis=1)
                            elif audio_stereo.shape[1] > 2:
                                audio_stereo = audio_stereo[:, :2]
                            if sr_api and sr_api != self.sr:
                                audio_stereo = signal.resample_poly(
                                    audio_stereo, int(self.sr), int(sr_api), axis=0
                                ).astype(np.float32)
                            self._session_api_calls += 1
                        else:
                            sfx_api_err = f"HTTP_{resp.status_code}:{resp.text[:220]}"
                except Exception as exc:
                    sfx_api_err = str(exc)
                    audio_stereo = None

            if audio_stereo is None:
                if not self._is_test_runtime():
                    err_msg = self._format_api_error_message("efeito sonoro", sfx_api_err or "sem chave configurada")
                    return {
                        "ok": False,
                        "prompt_pt": prompt,
                        "prompt_en": prompt_en,
                        "spoken": err_msg,
                    }
                audio_stereo = self._generate_procedural_sfx(prompt_en, duration_sec=dur_sec or 3.0, loop=loop)

            sf.write(str(cached_wav), audio_stereo, self.sr, format="WAV", subtype="PCM_24")

        dur_ms = int((audio_stereo.shape[0] / float(self.sr)) * 1000.0)

        if output_library_folder:
            target_dir = Path(output_library_folder).resolve() / "Gerados_ElevenLabs"
        else:
            target_dir = self.base_dir / "assets" / "sfx_library" / "Gerados_ElevenLabs"

        target_dir.mkdir(parents=True, exist_ok=True)
        norm_slug = strip_accents(prompt.strip()[:24].lower())
        norm_slug = re.sub(r"[^a-z0-9_-]+", "_", norm_slug).strip("_") or "sfx"
        final_file = target_dir / f"{norm_slug}_{cache_hash[:8]}.wav"

        if not final_file.exists():
            sf.write(str(final_file), audio_stereo, self.sr, format="WAV", subtype="PCM_24")

        asset_meta = None
        if sfx_librarian is not None:
            try:
                asset_meta = sfx_librarian.inspect_audio_file(final_file, root_folder=target_dir.parent)
            except Exception as exc:
                if getattr(self, "telemetry", None):
                    self.telemetry.record_event(
                        {
                            "category": "ANOMALY",
                            "source": "BACKEND",
                            "active_panel": "SCRIPT",
                            "summary": f"Falha ao inspecionar SFX gerado em memória: {exc}",
                            "details": {
                                "file_path": str(final_file),
                                "prompt": prompt,
                                "error": str(exc),
                                "error_type": type(exc).__name__,
                            },
                        }
                    )

        return {
            "ok": True,
            "file_path": str(final_file),
            "cache_hash": cache_hash,
            "cached": is_cache_hit,
            "prompt_pt": prompt,
            "prompt_en": prompt_en,
            "duration_ms": dur_ms,
            "asset_meta": asset_meta,
            "spoken": f"Efeito sonoro gerado com sucesso: '{prompt}' ({dur_ms / 1000.0:.1f}s).",
        }
