# Role: service
"""Mixin de busca na Biblioteca Pública da Comunidade ElevenLabs (Shared Voice Library)."""
from __future__ import annotations

import logging
import sys
from typing import Any, Dict, List

import httpx as _httpx_default

from backend.models.project import ProjectModel
from backend.services.elevenlabs.community_filter_policy import (
    USE_CASE_MAP,
    apply_community_favorite_flags,
    filter_curated_community_voices,
    parse_community_query,
)
from backend.services.voice_catalog_policy import sort_community_voices

_LOGGER_FALLBACK = logging.getLogger("backend.services.elevenlabs_service")


def _httpx_mod() -> Any:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "httpx", _httpx_default) if mod is not None else _httpx_default


def _logger() -> logging.Logger:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "_LOGGER", _LOGGER_FALLBACK) if mod is not None else _LOGGER_FALLBACK


class CommunityVoicesMixin:
    """Consulta vozes compartilhadas na comunidade (API /v1/shared-voices ou catálogo offline)."""

    def search_community_voices(
        self,
        project: ProjectModel,
        search: str = "",
        page: int = 0,
        page_size: int = 30,
        gender: str = "",
        age: str = "",
        accent: str = "",
        language: str = "",
        category: str = "",
        sort_by: str = "recent",
        active_panel: str = "COMMUNITY_VOICES",
    ) -> Dict[str, Any]:
        """Busca vozes na Shared Voice Library (API GET /v1/shared-voices ou catálogo curado offline)."""
        criteria = parse_community_query(
            search=search,
            gender=gender,
            age=age,
            accent=accent,
            language=language,
            category=category,
            sort_by=sort_by,
        )

        live_items: List[Dict[str, Any]] = []
        is_live = False
        total_count = 0
        has_more = False

        if self._api_key:
            try:
                params: Dict[str, Any] = {
                    "page": max(0, page),
                    "page_size": min(max(page_size, 1), 100),
                    "sort": criteria.api_sort,
                }
                if criteria.search_clean and not criteria.is_pure_profile_query:
                    params["search"] = criteria.search_clean
                if criteria.inferred_api_gender:
                    params["gender"] = criteria.inferred_api_gender
                if criteria.inferred_api_age:
                    params["age"] = criteria.inferred_api_age
                if accent:
                    params["accent"] = accent
                if language and criteria.norm_language != "all":
                    params["language"] = language
                elif not language:
                    params["language"] = "pt"
                if criteria.norm_category in USE_CASE_MAP:
                    params["use_cases"] = USE_CASE_MAP[criteria.norm_category]
                elif category:
                    params["category"] = category

                headers = {"xi-api-key": self._api_key}
                url = f"{self.ELEVENLABS_BASE_URL}/shared-voices"
                with _httpx_mod().Client(timeout=10.0) as client:
                    resp = client.get(url, params=params, headers=headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        raw_voices = data.get("voices", [])
                        if not raw_voices and criteria.search_clean:
                            if (criteria.inferred_api_age or criteria.inferred_api_gender) and "search" in params:
                                params_profile = dict(params)
                                params_profile.pop("search", None)
                                resp_p = client.get(url, params=params_profile, headers=headers)
                                if resp_p.status_code == 200:
                                    data = resp_p.json()
                                    raw_voices = data.get("voices", [])
                            if not raw_voices and not language and params.get("language") == "pt":
                                params_global = dict(params)
                                params_global.pop("language", None)
                                resp_g = client.get(url, params=params_global, headers=headers)
                                if resp_g.status_code == 200:
                                    data = resp_g.json()
                                    raw_voices = data.get("voices", [])
                        total_count = int(data.get("total_count", len(raw_voices)))
                        has_more = bool(data.get("has_more", False))
                        for v in raw_voices:
                            live_items.append(
                                {
                                    "public_owner_id": v.get("public_owner_id", ""),
                                    "voice_id": str(v.get("voice_id") or ""),
                                    "name": v.get("name", ""),
                                    "description": v.get("description", ""),
                                    "preview_url": v.get("preview_url", ""),
                                    "category": v.get("category", "community"),
                                    "gender": v.get("gender", ""),
                                    "age": v.get("age", ""),
                                    "accent": v.get("accent", ""),
                                    "language": v.get("language", ""),
                                    "use_case": v.get("use_case", ""),
                                    "cloned_by_count": int(v.get("cloned_by_count") or 0),
                                    "date_unix": int(v.get("date_unix") or 0),
                                    "usage_character_count_7d": int(v.get("usage_character_count_7d") or 0),
                                    "is_added_by_user": bool(v.get("is_added_by_user")),
                                    "is_bookmarked": bool(v.get("is_bookmarked")),
                                }
                            )
                        is_live = True
            except Exception as exc:
                _logger().debug("Falha ao buscar biblioteca comunitaria ao vivo: %s", exc)
                is_live = False
                live_items = []

        if not is_live:
            live_items, total_count, has_more = filter_curated_community_voices(
                self.COMMUNITY_VOICE_CATALOG, criteria, page, page_size
            )
        else:
            live_items = sort_community_voices(live_items, sort_by=criteria.sort_mode)

        account_ids = {
            str(v.get("voice_id") or "")
            for v in self._get_merged_voice_catalog()
            if v.get("is_favorited")
        }
        apply_community_favorite_flags(
            live_items,
            account_favorited_ids=account_ids,
            local_favorites=self._local_voice_favorites,
            local_unfavorited=self._local_voice_unfavorited,
        )

        spoken = (
            f"{len(live_items)} vozes encontradas na comunidade para '{criteria.search_clean}'."
            if criteria.search_clean
            else f"{len(live_items)} vozes disponíveis na comunidade."
        )
        self.telemetry.record_event(
            {
                "category": "SHARED_VOICE_SEARCHED",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms if project else 0,
                "summary": spoken,
                "details": {
                    "search": criteria.search_clean,
                    "sort_by": criteria.sort_mode,
                    "results_count": len(live_items),
                    "total_count": total_count,
                    "page": page,
                    "is_live": is_live,
                },
            }
        )

        return {
            "ok": True,
            "items": live_items,
            "sort_by": criteria.sort_mode,
            "total_count": total_count,
            "has_more": has_more,
            "page": page,
            "spoken": spoken,
            "is_live": is_live,
        }

    search_shared_voices = search_community_voices
