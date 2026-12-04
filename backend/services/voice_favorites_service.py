# Role: service
"""Serviço dedicado de favoritos locais, adição e remoção de vozes da conta ElevenLabs."""
from __future__ import annotations

import logging
import time
from typing import Any, Dict
import httpx

from backend.models.project import ProjectModel
from backend.services.voice_catalog_policy import can_delete_voice_from_account

_LOGGER = logging.getLogger(__name__)


def load_voice_favorites_state(svc: Any) -> None:
    try:
        raw = svc.kv_repo.get_config("voice_favorites_v1", default={}) or {}
    except Exception:
        raw = {}
    favs = raw.get("favorites")
    if isinstance(favs, dict):
        svc._local_voice_favorites = {
            str(k): int(v) for k, v in favs.items() if k and isinstance(v, (int, float))
        }
    unfav = raw.get("unfavorited")
    if isinstance(unfav, list):
        svc._local_voice_unfavorited = {str(x) for x in unfav if x}
    added = raw.get("added_entries")
    if isinstance(added, dict):
        svc._local_added_voices = {
            str(k): dict(v) for k, v in added.items() if k and isinstance(v, dict)
        }


def save_voice_favorites_state(svc: Any) -> None:
    try:
        svc.kv_repo.set_config(
            "voice_favorites_v1",
            {
                "favorites": svc._local_voice_favorites,
                "unfavorited": sorted(svc._local_voice_unfavorited),
                "added_entries": svc._local_added_voices,
            },
        )
    except Exception as exc:
        _LOGGER.warning("Falha ao persistir favoritos de vozes: %s", exc)


def clear_local_voice_favorites_for_test(svc: Any) -> None:
    svc._local_voice_favorites.clear()
    svc._local_voice_unfavorited.clear()
    svc.VOICE_CATALOG[:] = [
        v for v in svc.VOICE_CATALOG if str(v.get("category", "premade")).lower() == "premade"
    ]
    svc._local_added_voices.clear()
    svc._live_voices_cache.clear()


def delete_voice_from_account(
    svc: Any,
    project: ProjectModel,
    voice_id: str,
    voice_name: str = "",
    active_panel: str = "VOICE_EXPLORER",
) -> Dict[str, Any]:
    vid = str(voice_id or "").strip()
    if not vid:
        return {"ok": False, "removed_from_account": False, "is_favorited": False, "spoken": "ID da voz inválido."}

    all_voices = svc._get_merged_voice_catalog()
    found = next((v for v in all_voices if v.get("voice_id") == vid), None)
    clean_name = (voice_name or (found.get("voice_name") if found else "") or vid).split("(")[0].split("[")[0].strip()
    can_delete = can_delete_voice_from_account(found) if found else True

    api_deleted = False
    if can_delete and svc._api_key and not str(svc._api_key).startswith("mock_"):
        try:
            url = f"{svc.ELEVENLABS_BASE_URL}/voices/{vid}"
            with httpx.Client(timeout=12.0) as client:
                resp = client.delete(url, headers={"xi-api-key": svc._api_key})
                if resp.status_code in (200, 204, 404):
                    api_deleted = resp.status_code in (200, 204)
                else:
                    return {
                        "ok": False, "removed_from_account": False, "api_deleted": False,
                        "spoken": f"Falha ao remover a voz '{clean_name}' da ElevenLabs (HTTP {resp.status_code}).",
                    }
        except Exception as exc:
            _LOGGER.debug("Falha ao remover voz '%s' da API: %s", vid, exc)
            return {
                "ok": False, "removed_from_account": False, "api_deleted": False,
                "spoken": f"Erro de conexão ao remover a voz '{clean_name}' da ElevenLabs.",
            }

    svc._local_voice_favorites.pop(vid, None)
    svc._local_voice_unfavorited.add(vid)
    svc._local_added_voices.pop(vid, None)
    save_voice_favorites_state(svc)

    if can_delete:
        svc.VOICE_CATALOG[:] = [
            v for v in svc.VOICE_CATALOG
            if not (v.get("voice_id") == vid and str(v.get("category", "")).lower() != "premade")
        ]
        svc._live_voices_cache = [v for v in svc._live_voices_cache if v.get("voice_id") != vid]
        spoken = f"Voz '{clean_name}' removida dos favoritos e da sua conta."
    else:
        spoken = f"Voz oficial '{clean_name}' desmarcada dos favoritos."

    svc.telemetry.record_event({
        "category": "ELEVENLABS_VOICE_DELETED",
        "source": "BACKEND",
        "active_panel": active_panel,
        "cursor_ms": project.cursor_ms if project else 0,
        "summary": spoken,
        "details": {
            "voice_id": vid,
            "voice_name": clean_name,
            "removed_from_account": can_delete,
            "api_deleted": api_deleted,
        },
    })
    return {
        "ok": True,
        "voice_id": vid,
        "voice_name": clean_name,
        "removed_from_account": can_delete,
        "is_favorited": False,
        "spoken": spoken,
    }


def toggle_voice_favorite(
    svc: Any,
    project: ProjectModel,
    voice_id: str,
    voice_name: str = "",
    public_owner_id: str = "",
    tab: str = "MY_VOICES",
    active_panel: str = "VOICE_EXPLORER",
) -> Dict[str, Any]:
    vid = str(voice_id or "").strip()
    if not vid:
        return {"ok": False, "is_favorited": False, "spoken": "Nenhuma voz selecionada."}

    all_voices = svc._get_merged_voice_catalog()
    found = next((v for v in all_voices if v.get("voice_id") == vid), None)
    clean_name = (voice_name or (found.get("voice_name") if found else "") or vid).split("(")[0].split("[")[0].strip()
    currently_fav = bool(found.get("is_favorited")) if found else (
        vid in svc._local_voice_favorites and vid not in svc._local_voice_unfavorited
    )

    if not currently_fav:
        p_owner = (public_owner_id or (found.get("public_owner_id") if found else "") or "").strip()
        if not p_owner:
            comm_match = next((c for c in svc.COMMUNITY_VOICE_CATALOG if c.get("voice_id") == vid), None)
            if comm_match:
                p_owner = str(comm_match.get("public_owner_id") or "")
        if (tab.upper() == "COMMUNITY" or not found) and p_owner:
            add_res = svc.add_community_voice_to_account(
                project=project,
                public_owner_id=p_owner,
                voice_id=vid,
                new_name=clean_name,
                target_speaker=None,
                as_layer=False,
                active_panel=active_panel,
            )
            if not add_res.get("ok"):
                return {**add_res, "is_favorited": False, "action": "ERROR"}
            final_vid = str(add_res.get("voice_id") or vid)
            spoken = f"Voz '{clean_name}' favoritada e salva na sua conta."
            svc.telemetry.record_event({
                "category": "ELEVENLABS_VOICE_FAVORITE_TOGGLED",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms if project else 0,
                "summary": spoken,
                "details": {
                    "voice_id": final_vid,
                    "voice_name": clean_name,
                    "is_favorited": True,
                    "action": "ADDED_TO_ACCOUNT",
                    "tab": tab,
                },
            })
            return {
                "ok": True,
                "voice_id": final_vid,
                "voice_name": clean_name,
                "is_favorited": True,
                "action": "ADDED_TO_ACCOUNT",
                "spoken": spoken,
            }

        now_ts = int(time.time())
        svc._local_voice_unfavorited.discard(vid)
        svc._local_voice_favorites[vid] = now_ts
        save_voice_favorites_state(svc)
        spoken = f"Voz '{clean_name}' adicionada aos favoritos."
        svc.telemetry.record_event({
            "category": "ELEVENLABS_VOICE_FAVORITE_TOGGLED",
            "source": "BACKEND",
            "active_panel": active_panel,
            "cursor_ms": project.cursor_ms if project else 0,
            "summary": spoken,
            "details": {
                "voice_id": vid,
                "voice_name": clean_name,
                "is_favorited": True,
                "action": "FAVORITED",
                "saved_at_unix": now_ts,
                "tab": tab,
            },
        })
        return {
            "ok": True,
            "voice_id": vid,
            "voice_name": clean_name,
            "is_favorited": True,
            "action": "FAVORITED",
            "saved_at_unix": now_ts,
            "spoken": spoken,
        }

    del_res = delete_voice_from_account(
        svc, project=project, voice_id=vid, voice_name=clean_name, active_panel=active_panel
    )
    if not del_res.get("ok"):
        return {**del_res, "is_favorited": True, "action": "ERROR"}
    action_code = "REMOVED_FROM_ACCOUNT" if del_res.get("removed_from_account") else "UNFAVORITED"
    svc.telemetry.record_event({
        "category": "ELEVENLABS_VOICE_FAVORITE_TOGGLED", "source": "BACKEND",
        "active_panel": active_panel, "cursor_ms": project.cursor_ms if project else 0,
        "summary": del_res.get("spoken", ""),
        "details": {"voice_id": vid, "voice_name": clean_name, "is_favorited": False, "action": action_code, "tab": tab},
    })
    return {
        "ok": True, "voice_id": vid, "voice_name": clean_name, "is_favorited": False,
        "action": action_code, "removed_from_account": bool(del_res.get("removed_from_account")),
        "spoken": del_res.get("spoken", ""),
    }
