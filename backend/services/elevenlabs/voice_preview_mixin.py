# Role: adapter
"""Adaptador de pré-escuta a custo zero (CDN cache + fallback formântico) para amostras de voz."""
from __future__ import annotations

import hashlib
import logging
import sys
from pathlib import Path
from typing import Any, Dict

import httpx as _httpx_default
import soundfile as sf

from backend.models.project import ProjectModel

_LOGGER_FALLBACK = logging.getLogger("backend.services.elevenlabs_service")


def _httpx_mod() -> Any:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "httpx", _httpx_default) if mod is not None else _httpx_default


def _logger() -> logging.Logger:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "_LOGGER", _LOGGER_FALLBACK) if mod is not None else _LOGGER_FALLBACK


class VoicePreviewMixin:
    """Reproduz amostras gratuitas de catálogo, criação de voz e comunidade no motor persistente."""

    def _resolve_and_play_cdn_or_offline_preview(
        self,
        voice_id: str,
        preview_url: str,
        sample_phrase: str,
        take_seed: int,
    ) -> tuple[Path, str]:
        cdn_wav = self.preview_cache_dir / f"cdn_preview_{voice_id}.wav"
        offline_wav = self.preview_cache_dir / f"offline_preview_{voice_id}.wav"
        active_wav = cdn_wav
        preview_source = "LOCAL_CDN_CACHE"

        if cdn_wav.exists():
            active_wav = cdn_wav
            preview_source = "LOCAL_CDN_CACHE"
        elif preview_url:
            downloaded = False
            try:
                with _httpx_mod().Client(timeout=8.0) as client:
                    resp = client.get(preview_url)
                    if resp.status_code == 200 and resp.content:
                        stereo = self._decode_audio_bytes_to_stereo(resp.content)
                        sf.write(str(cdn_wav), stereo, self.sr)
                        downloaded = True
                        active_wav = cdn_wav
                        preview_source = "ELEVENLABS_CDN_FREE_PREVIEW"
            except Exception as exc:
                _logger().debug("Falha ao baixar amostra CDN de %s: %s", voice_id, exc)
                downloaded = False

            if not downloaded:
                active_wav = offline_wav
                preview_source = "OFFLINE_FORMANT_PREVIEW"
        else:
            active_wav = offline_wav
            preview_source = "OFFLINE_FORMANT_PREVIEW"

        if active_wav == offline_wav and not offline_wav.exists():
            self._synthesize_expressive_local_take(
                text=sample_phrase,
                voice_id=voice_id,
                emotion_cue="NEUTRO",
                take_seed=take_seed,
                out_wav_path=offline_wav,
            )

        stereo_sig = self.audio_engine._load_wav_cached(str(active_wav))
        if stereo_sig is not None:
            self.audio_engine._play_buffer_nonblocking(stereo_sig * 0.85)
        return active_wav, preview_source

    def preview_voice_sample_zero_cost(
        self,
        project: ProjectModel,
        voice_id: str,
        active_panel: str = "VOICE_EXPLORER",
    ) -> Dict[str, Any]:
        """Toca amostra de voz do catálogo sem consumir créditos TTS."""
        all_voices = self._get_merged_voice_catalog()
        voice = next((v for v in all_voices if v["voice_id"] == voice_id), all_voices[0])
        vid = str(voice["voice_id"])
        vname = str(voice["voice_name"])
        preview_url = str(voice.get("preview_url") or "").strip()
        short_vname = vname.split("(")[0].split("[")[0].strip()

        active_wav_path, preview_source = self._resolve_and_play_cdn_or_offline_preview(
            voice_id=vid,
            preview_url=preview_url,
            sample_phrase=f"Olá, eu sou {short_vname}, pronto para atuar na sua história.",
            take_seed=42,
        )

        spoken = f"Amostra gratuita: {short_vname} (0 créditos)."
        self.telemetry.record_event(
            {
                "category": "ELEVENLABS_VOICE_PREVIEW",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms,
                "is_playing": True,
                "summary": spoken,
                "details": {
                    "voice_id": vid,
                    "voice_name": vname,
                    "preview_source": preview_source,
                    "wav_path": str(active_wav_path),
                    "credits_charged": 0.0,
                },
            }
        )
        return {
            "ok": True,
            "voice_id": vid,
            "voice_name": vname,
            "preview_source": preview_source,
            "credits_charged": 0.0,
            "spoken": spoken,
        }

    def preview_voice_design_sample(
        self,
        project: ProjectModel,
        generated_voice_id: str,
        active_panel: str = "VOICE_DESIGN",
    ) -> Dict[str, Any]:
        """Reproduz variação gerada de Voice Design a custo zero."""
        vid = str(generated_voice_id).strip()
        wav_path = self.preview_cache_dir / f"design_{vid}.wav"
        if not wav_path.exists():
            self._synthesize_expressive_local_take(
                text="Amostra da voz gerada por inteligência artificial.",
                voice_id=vid,
                emotion_cue="NEUTRO",
                take_seed=42,
                out_wav_path=wav_path,
            )

        stereo_sig = self.audio_engine._load_wav_cached(str(wav_path))
        if stereo_sig is not None:
            self.audio_engine._play_buffer_nonblocking(stereo_sig * 0.85)

        spoken = "Ouvindo variação de voz gerada (0 créditos adicionais)."
        self.telemetry.record_event(
            {
                "category": "ELEVENLABS_VOICE_DESIGN_PREVIEW_PLAYED",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms if project else 0,
                "is_playing": True,
                "summary": spoken,
                "details": {
                    "generated_voice_id": vid,
                    "wav_path": str(wav_path),
                    "credits_charged": 0.0,
                },
            }
        )
        return {
            "ok": True,
            "generated_voice_id": vid,
            "credits_charged": 0.0,
            "spoken": spoken,
        }

    def preview_community_voice(
        self,
        project: ProjectModel,
        voice_id: str,
        preview_url: str,
        voice_name: str = "",
        active_panel: str = "COMMUNITY_VOICES",
    ) -> Dict[str, Any]:
        """Baixa e reproduz amostra gratuita da comunidade via CDN ou fallback local."""
        vid = str(voice_id).strip()
        vname = (voice_name or vid).strip()
        purl = (preview_url or "").strip()

        active_wav, _ = self._resolve_and_play_cdn_or_offline_preview(
            voice_id=vid,
            preview_url=purl,
            sample_phrase=f"Amostra da voz {vname} da biblioteca comunitária.",
            take_seed=int(hashlib.md5(vid.encode("utf-8")).hexdigest()[:6], 16),
        )

        spoken = f"Amostra da comunidade: {vname} (0 créditos)."
        self.telemetry.record_event(
            {
                "category": "ELEVENLABS_COMMUNITY_PREVIEW_PLAYED",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms if project else 0,
                "is_playing": True,
                "summary": spoken,
                "details": {
                    "voice_id": vid,
                    "voice_name": vname,
                    "preview_url": purl,
                    "wav_path": str(active_wav),
                    "credits_charged": 0.0,
                },
            }
        )
        return {
            "ok": True,
            "voice_id": vid,
            "voice_name": vname,
            "credits_charged": 0.0,
            "spoken": spoken,
        }
