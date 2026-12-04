# Role: service
"""Mixin de consulta e fusão do catálogo ao vivo (GET /v1/voices) com o catálogo curado."""
from __future__ import annotations

import logging
import sys
from typing import Any, Dict, List

import httpx as _httpx_default

from backend.services.voice_catalog_policy import (
    can_delete_voice_from_account,
    extract_voice_saved_timestamp,
    is_voice_favorited,
)

_LOGGER_FALLBACK = logging.getLogger("backend.services.elevenlabs_service")


def _httpx_mod() -> Any:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "httpx", _httpx_default) if mod is not None else _httpx_default


def _logger() -> logging.Logger:
    mod = sys.modules.get("backend.services.elevenlabs_service")
    return getattr(mod, "_LOGGER", _LOGGER_FALLBACK) if mod is not None else _LOGGER_FALLBACK


class CatalogMergeMixin:
    """Combina vozes da conta ElevenLabs com catálogo curado sem consumir créditos TTS."""

    def _infer_gender_from_text(self, gender_raw: str, name_raw: str, desc_raw: str) -> str:
        g = gender_raw.strip().lower()
        if "fem" in g:
            return "Feminino"
        if "mal" in g:
            return "Masculino"
        combined = f"{name_raw} {desc_raw}".lower()
        if any(w in combined for w in ("mulher", "female", "woman", "feminina", "transfeminine", "maternal", "actress")):
            return "Feminino"
        if any(w in combined for w in ("homem", "male", "man ", "baritone", "tenor", "masculina", "mario", "manel")):
            return "Masculino"
        return "Neutro"

    def _get_merged_voice_catalog(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """
        Retorna o catálogo combinando as vozes da conta ElevenLabs (GET /v1/voices, 0 créditos)
        com o catálogo curado, priorizando vozes liberadas na API ('generated'/'cloned' e 'premade').
        """
        if self._api_key and (force_refresh or not self._live_voices_cache):
            try:
                with _httpx_mod().Client(timeout=6.0) as client:
                    resp = client.get(
                        f"{self.ELEVENLABS_BASE_URL}/voices",
                        headers={"xi-api-key": self._api_key},
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        raw_voices = data.get("voices") or []
                        parsed: List[Dict[str, Any]] = []
                        for v in raw_voices:
                            vid = str(v.get("voice_id", ""))
                            if not vid:
                                continue
                            labels = v.get("labels") or {}
                            name_raw = str(v.get("name", "Voz ElevenLabs")).strip()
                            cat_raw = str(v.get("category", "premade")).strip().lower()
                            # Vozes de celebridades ('famous') são exclusivas do Reader App e bloqueiam a API com 401.
                            if cat_raw == "famous" or "®" in name_raw or "™" in name_raw:
                                continue
                            raw_desc = str(labels.get("description") or v.get("description") or "").strip()
                            gender = self._infer_gender_from_text(
                                str(labels.get("gender", "")), name_raw, raw_desc
                            )
                            age_key = str(labels.get("age", "")).strip().lower()
                            age_pt = self.AGE_TRANSLATIONS.get(age_key, "Adulto")
                            accent_raw = str(labels.get("accent", "Padrão")).strip()
                            accent_pt = accent_raw.replace("_", " ").capitalize() if accent_raw else "Padrão"
                            use_key = str(labels.get("use_case") or labels.get("use case") or "").strip().lower()
                            use_case_pt = self.USE_CASE_TRANSLATIONS.get(
                                use_key,
                                "Voz Autoral do Usuário" if cat_raw in ("generated", "cloned") else "Narração e Diálogo",
                            )

                            clean_desc = raw_desc
                            if clean_desc.lower().startswith(name_raw.lower()):
                                clean_desc = clean_desc[len(name_raw):].lstrip(" -–—:")
                            if len(clean_desc) > 150:
                                clean_desc = clean_desc[:147].rstrip() + "..."
                            if not clean_desc:
                                clean_desc = f"Timbre {gender.lower()} para {use_case_pt.lower()}"

                            if cat_raw in ("generated", "cloned"):
                                display_name = f"{name_raw} (Minha Voz — Liberada na API)"
                            elif cat_raw == "premade":
                                display_name = f"{name_raw} (Voz Oficial)"
                            else:
                                display_name = f"{name_raw} [Biblioteca Pro]"

                            pitch_guess = 185.0 if gender == "Feminino" else 110.0
                            lang_tokens = [str(labels.get("language") or "").strip().lower()]
                            for vl in (v.get("verified_languages") or []):
                                if isinstance(vl, dict) and vl.get("language"):
                                    lang_tokens.append(str(vl.get("language")).strip().lower())
                            voice_langs = ", ".join(sorted({t for t in lang_tokens if t})) or "pt, en, es"
                            sharing_dict = v.get("sharing") if isinstance(v.get("sharing"), dict) else None
                            public_owner_id = str(sharing_dict.get("public_owner_id") or "") if sharing_dict else ""
                            parsed.append(
                                {
                                    "voice_id": vid,
                                    "voice_name": display_name,
                                    "description": clean_desc,
                                    "category": cat_raw,
                                    "gender": gender,
                                    "age": age_pt,
                                    "accent": accent_pt,
                                    "language": voice_langs,
                                    "use_case": use_case_pt,
                                    "preview_url": str(v.get("preview_url") or ""),
                                    "stability": 0.50,
                                    "similarity_boost": 0.78,
                                    "style": 0.40,
                                    "pitch_hz": pitch_guess,
                                    "created_at_unix": int(v.get("created_at_unix") or 0),
                                    "favorited_at_unix": int(v.get("favorited_at_unix") or 0),
                                    "is_bookmarked": bool(v.get("is_bookmarked")),
                                    "is_owner": bool(v.get("is_owner")),
                                    "sharing": sharing_dict,
                                    "public_owner_id": public_owner_id,
                                }
                            )
                        if parsed:
                            self._live_voices_cache = parsed
            except Exception as exc:
                _logger().debug("Falha ao buscar catalogo ao vivo de vozes: %s", exc)

        curated_by_id: Dict[str, Dict[str, Any]] = {
            item["voice_id"]: dict(item) for item in self.VOICE_CATALOG
        }
        for local_vid, local_entry in self._local_added_voices.items():
            if local_vid not in curated_by_id:
                curated_by_id[local_vid] = dict(local_entry)

        user_generated: List[Dict[str, Any]] = []
        premade_other: List[Dict[str, Any]] = []
        professional_lib: List[Dict[str, Any]] = []

        for live_item in self._live_voices_cache:
            vid = live_item["voice_id"]
            cat = live_item.get("category", "premade")
            if vid in curated_by_id:
                if live_item.get("preview_url"):
                    curated_by_id[vid]["preview_url"] = live_item["preview_url"]
                for k_meta in (
                    "created_at_unix",
                    "favorited_at_unix",
                    "is_bookmarked",
                    "is_owner",
                    "sharing",
                    "public_owner_id",
                ):
                    if live_item.get(k_meta):
                        curated_by_id[vid][k_meta] = live_item[k_meta]
            elif cat in ("generated", "cloned"):
                user_generated.append(dict(live_item))
            elif cat == "premade":
                premade_other.append(dict(live_item))
            else:
                professional_lib.append(dict(live_item))

        merged = user_generated + list(curated_by_id.values()) + premade_other + professional_lib
        for entry in merged:
            entry["saved_at_unix"] = extract_voice_saved_timestamp(entry, self._local_voice_favorites)
            entry["is_favorited"] = is_voice_favorited(
                entry, self._local_voice_favorites, self._local_voice_unfavorited
            )
            entry["can_delete_from_account"] = can_delete_voice_from_account(entry)
        return merged
