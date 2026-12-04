# Role: service
"""Mixin de criação permanente de voz desenhada na conta ElevenLabs e catálogo local."""
from __future__ import annotations

import logging
import shutil
import sys
import uuid
from typing import Any, Dict, Optional

import httpx as _httpx_default

from backend.models.project import ProjectModel

_LOGGER_FALLBACK = logging.getLogger("backend.services.elevenlabs_service")


def _httpx_mod() -> Any:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "httpx", _httpx_default) if mod is not None else _httpx_default


def _logger() -> logging.Logger:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "_LOGGER", _LOGGER_FALLBACK) if mod is not None else _LOGGER_FALLBACK


class VoiceDesignSaveMixin:
    """Salva voz desenhada na conta ElevenLabs (ou localmente) e atualiza catálogo/elenco."""

    def create_designed_voice(
        self,
        project: ProjectModel,
        generated_voice_id: str,
        voice_name: str,
        voice_description: str = "",
        target_speaker: Optional[str] = None,
        active_panel: str = "VOICE_DESIGN",
    ) -> Dict[str, Any]:
        """Salva a voz desenhada na conta ElevenLabs (ou localmente em modo offline) e atualiza o catálogo."""
        name_clean = (voice_name or "").strip()
        if not name_clean:
            return {"ok": False, "spoken": "O nome da voz não pode estar vazio."}

        raw_desc = (voice_description or "").strip() or f"Voz desenhada para {name_clean}"
        desc_clean, _, _ = self._normalize_and_sanitize_voice_design_prompt(raw_desc)
        g_vid = str(generated_voice_id).strip()
        final_voice_id = f"des_perm_{uuid.uuid4().hex[:10]}"
        is_live = False

        has_real_key = bool(self._api_key and not str(self._api_key).startswith("mock_"))
        if has_real_key:
            try:
                url = f"{self.ELEVENLABS_BASE_URL}/text-to-voice"
                payload = {
                    "voice_name": name_clean,
                    "voice_description": desc_clean,
                    "generated_voice_id": g_vid,
                }
                headers = {
                    "xi-api-key": self._api_key,
                    "Content-Type": "application/json",
                }
                with _httpx_mod().Client(timeout=15.0) as client:
                    resp = client.post(url, json=payload, headers=headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        final_voice_id = data.get("voice_id") or final_voice_id
                        is_live = True
                    elif resp.status_code == 400 and "voice_limit_reached" in resp.text:
                        spoken = f"Limite de vozes da conta ElevenLabs atingido. Não foi possível salvar '{name_clean}'."
                        return {"ok": False, "spoken": spoken, "error": "voice_limit_reached"}
                    else:
                        spoken = (
                            f"Falha ao salvar a voz '{name_clean}' na ElevenLabs "
                            f"(HTTP {resp.status_code})."
                        )
                        return {"ok": False, "spoken": spoken, "error": f"http_{resp.status_code}"}
            except Exception as exc:
                _logger().debug("Falha ao criar voz desenhada na API: %s", exc)
                spoken = f"Erro de conexão ao salvar a voz '{name_clean}' na ElevenLabs."
                return {"ok": False, "spoken": spoken, "error": str(exc) or "network_error"}

        self._live_voices_cache.clear()

        src_preview = self.preview_cache_dir / f"design_{g_vid}.wav"
        dst_preview = self.preview_cache_dir / f"cdn_preview_{final_voice_id}.wav"
        if src_preview.exists() and not dst_preview.exists():
            try:
                shutil.copyfile(src_preview, dst_preview)
            except Exception as exc:
                _logger().debug("Falha ao copiar preview de voz desenhada: %s", exc)

        new_catalog_entry = {
            "voice_id": final_voice_id,
            "voice_name": name_clean,
            "description": desc_clean,
            "category": "generated",
            "gender": "Indefinido",
            "age": "Adulto",
            "accent": "Padrão",
            "use_case": "Personagens e Animação",
            "preview_url": "",
            "stability": 0.50,
            "similarity_boost": 0.75,
            "style": 0.50,
            "pitch_hz": 120.0,
        }
        if self.VOICE_CATALOG is getattr(type(self), "VOICE_CATALOG", None):
            self.VOICE_CATALOG = [dict(v) for v in self.VOICE_CATALOG]
        existing_entry = next((v for v in self.VOICE_CATALOG if v["voice_id"] == final_voice_id), None)
        if existing_entry:
            existing_entry["voice_name"] = name_clean
            existing_entry["description"] = desc_clean
        else:
            self.VOICE_CATALOG.append(new_catalog_entry)

        spoken = f"Voz '{name_clean}' criada com sucesso e adicionada à sua conta."
        if target_speaker:
            self.cycle_speaker_voice(
                project,
                speaker=target_speaker,
                target_voice_id=final_voice_id,
                active_panel=active_panel,
            )
            spoken += f" Personagem {target_speaker} escalado com a nova voz."

        self.telemetry.record_event(
            {
                "category": "VOICE_DESIGN_SAVED",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms if project else 0,
                "summary": spoken,
                "details": {
                    "generated_voice_id": g_vid,
                    "voice_id": final_voice_id,
                    "voice_name": name_clean,
                    "target_speaker": target_speaker,
                    "is_live": is_live,
                },
            }
        )

        return {
            "ok": True,
            "voice_id": final_voice_id,
            "voice_name": name_clean,
            "target_speaker": target_speaker,
            "spoken": spoken,
            "project": project.model_dump() if project else None,
        }
