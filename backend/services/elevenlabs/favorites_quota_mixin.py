# Role: service
"""Mixin de favoritos, remoção de vozes da conta e consulta de saldo/cota ElevenLabs."""
from __future__ import annotations

import logging
import sys
from typing import Any, Dict, Optional

import httpx as _httpx_default

from backend.models.project import ProjectModel
from backend.services import voice_favorites_service as vfav_svc

_LOGGER_FALLBACK = logging.getLogger("backend.services.elevenlabs_service")


def _httpx_mod() -> Any:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "httpx", _httpx_default) if mod is not None else _httpx_default


def _logger() -> logging.Logger:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "_LOGGER", _LOGGER_FALLBACK) if mod is not None else _LOGGER_FALLBACK


class FavoritesQuotaMixin:
    """Coordena remoção/favoritagem de vozes e consulta ao vivo de créditos de assinatura."""

    def delete_voice_from_account(
        self,
        project: ProjectModel,
        voice_id: str,
        voice_name: str = "",
        active_panel: str = "VOICE_EXPLORER",
    ) -> Dict[str, Any]:
        return vfav_svc.delete_voice_from_account(
            self,
            project=project,
            voice_id=voice_id,
            voice_name=voice_name,
            active_panel=active_panel,
        )

    def toggle_voice_favorite(
        self,
        project: ProjectModel,
        voice_id: str,
        voice_name: str = "",
        public_owner_id: str = "",
        tab: str = "MY_VOICES",
        active_panel: str = "VOICE_EXPLORER",
    ) -> Dict[str, Any]:
        return vfav_svc.toggle_voice_favorite(
            self,
            project=project,
            voice_id=voice_id,
            voice_name=voice_name,
            public_owner_id=public_owner_id,
            tab=tab,
            active_panel=active_panel,
        )

    def get_subscription_and_cost_status(
        self,
        project: ProjectModel,
        line_id: Optional[str] = None,
        active_panel: str = "SCRIPT",
        fetch_live: bool = True,
    ) -> Dict[str, Any]:
        target_line_id = line_id or project.selected_line_id
        scene, line = self._find_line_and_scene(project, target_line_id)
        mode_info = self.MODEL_MAP.get(project.settings.elevenlabs_quality_mode, self.MODEL_MAP["DRAFT_FLASH"])
        mult = float(mode_info["credit_multiplier"])

        line_chars = len(line.text) if line else 0
        line_credits = round(line_chars * mult, 1)
        scene_chars = sum(len(ln.text) for ln in scene.lines) if scene else 0
        scene_credits = round(scene_chars * mult, 1)

        has_key = bool(self._api_key)
        cached_sub = getattr(self, "_cached_subscription_info", None)
        if has_key and isinstance(cached_sub, dict):
            sub_info = dict(cached_sub)
        elif has_key:
            sub_info = {
                "tier": "Chave Configurada (saldo online indisponível no momento)",
                "character_count": int(self._session_credits_used),
                "character_limit": 10000,
                "remaining_credits": max(0, 10000 - int(self._session_credits_used)),
                "live_from_api": False,
            }
        else:
            sub_info = {
                "tier": "Modo Simulação Local (Sem Chave API)",
                "character_count": int(self._session_credits_used),
                "character_limit": 10000,
                "remaining_credits": max(0, 10000 - int(self._session_credits_used)),
                "live_from_api": False,
            }

        if has_key and fetch_live:
            try:
                with _httpx_mod().Client(timeout=2.5) as client:
                    resp = client.get(
                        f"{self.ELEVENLABS_BASE_URL}/user/subscription",
                        headers={"xi-api-key": self._api_key},
                    )
                    if resp.status_code == 200:
                        body = resp.json()
                        used = int(body.get("character_count", 0))
                        limit = int(body.get("character_limit", 10000))
                        sub_info = {
                            "tier": str(body.get("tier", "starter")).capitalize(),
                            "character_count": used,
                            "character_limit": limit,
                            "remaining_credits": max(0, limit - used),
                            "live_from_api": True,
                        }
                        self._cached_subscription_info = dict(sub_info)
            except Exception as exc:
                _logger().debug("Falha ao consultar assinatura ElevenLabs ao vivo: %s", exc)

        spoken = (
            f"Saldo ElevenLabs ({sub_info['tier']}): {sub_info['remaining_credits']} de {sub_info['character_limit']} créditos disponíveis. "
            f"{mode_info['label']}. "
            f"Fala atual: {line_chars} caracteres ({line_credits} créditos). "
            f"Cena inteira: {scene_chars} caracteres ({scene_credits} créditos). "
            f"Sessão atual economizou {self._session_cache_hits} chamadas via Cache SHA-256."
        )

        result = {
            "ok": True,
            "api_key_configured": self.has_api_key(),
            "masked_key": self._masked_key(),
            "quality_mode": project.settings.elevenlabs_quality_mode,
            "model_id": mode_info["model_id"],
            "credit_multiplier": mult,
            "subscription": sub_info,
            "current_line_chars": line_chars,
            "current_line_estimated_credits": line_credits,
            "current_scene_chars": scene_chars,
            "current_scene_estimated_credits": scene_credits,
            "session_credits_used": round(self._session_credits_used, 1),
            "session_cache_hits": self._session_cache_hits,
            "session_api_calls": self._session_api_calls,
            "voice_catalog": self.VOICE_CATALOG,
            "spoken": spoken,
        }

        self.telemetry.record_event(
            {
                "category": "ELEVENLABS_QUOTA_CHECK",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms,
                "summary": spoken,
                "details": result,
            }
        )
        return result
