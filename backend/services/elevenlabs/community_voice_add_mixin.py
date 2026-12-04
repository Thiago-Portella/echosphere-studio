# Role: service
"""Mixin de adição de vozes compartilhadas da comunidade à conta e elenco."""
from __future__ import annotations

import logging
import sys
import time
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


class CommunityVoiceAddMixin:
    """Adiciona vozes compartilhadas à conta do usuário e vincula a falas ou personagens."""

    def add_community_voice_to_account(
        self,
        project: ProjectModel,
        public_owner_id: str,
        voice_id: str,
        new_name: str,
        target_speaker: Optional[str] = None,
        as_layer: bool = False,
        active_panel: str = "COMMUNITY_VOICES",
    ) -> Dict[str, Any]:
        """Adiciona voz da comunidade à conta e opcionalmente escala personagem ou camada."""
        vid = str(voice_id).strip()
        p_owner = str(public_owner_id).strip()
        name_clean = (new_name or "").strip() or f"Voz {vid}"
        added_voice_id = vid
        is_live = False

        if as_layer:
            if not project or not project.selected_line_id:
                return {
                    "ok": False,
                    "spoken": "Nenhuma fala selecionada para anexar camada de voz.",
                    "project": project.model_dump() if project else None,
                }
            if hasattr(self, "_find_line_and_scene"):
                scene_check, line_check = self._find_line_and_scene(project, project.selected_line_id)
                if not scene_check or not line_check:
                    return {
                        "ok": False,
                        "spoken": "Fala não encontrada no roteiro.",
                        "project": project.model_dump(),
                    }

        has_real_key = bool(self._api_key and not str(self._api_key).startswith("mock_"))
        if has_real_key:
            try:
                url = f"{self.ELEVENLABS_BASE_URL}/voices/add/{p_owner}/{vid}"
                payload = {"new_name": name_clean}
                headers = {
                    "xi-api-key": self._api_key,
                    "Content-Type": "application/json",
                }
                with _httpx_mod().Client(timeout=15.0) as client:
                    resp = client.post(url, json=payload, headers=headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        added_voice_id = data.get("voice_id") or added_voice_id
                        is_live = True
                    elif resp.status_code == 400 and "voice_limit_reached" in resp.text:
                        spoken = (
                            f"Limite de vozes da sua conta ElevenLabs atingido. "
                            f"Remova uma voz não utilizada antes de adicionar '{name_clean}'."
                        )
                        return {"ok": False, "spoken": spoken, "error": "voice_limit_reached"}
                    else:
                        spoken = (
                            f"Falha ao adicionar a voz '{name_clean}' da comunidade "
                            f"na ElevenLabs (HTTP {resp.status_code})."
                        )
                        return {"ok": False, "spoken": spoken, "error": f"http_{resp.status_code}"}
            except Exception as exc:
                _logger().debug("Falha ao adicionar voz da comunidade na API: %s", exc)
                spoken = f"Erro de conexão ao adicionar a voz '{name_clean}' da comunidade na ElevenLabs."
                return {"ok": False, "spoken": spoken, "error": str(exc) or "network_error"}

        now_ts = int(time.time())
        self._live_voices_cache.clear()
        self._local_voice_unfavorited.discard(added_voice_id)
        self._local_voice_unfavorited.discard(vid)
        self._local_voice_favorites[added_voice_id] = now_ts

        comm_match = next((c for c in self.COMMUNITY_VOICE_CATALOG if c.get("voice_id") == vid), None)
        gender_pt = (
            "Feminino"
            if (comm_match and comm_match.get("gender") == "female")
            else ("Masculino" if (comm_match and comm_match.get("gender") == "male") else "Indefinido")
        )
        age_pt = self.AGE_TRANSLATIONS.get(str(comm_match.get("age", "")).lower(), "Adulto") if comm_match else "Adulto"
        desc_text = (
            str(comm_match.get("description") or f"Voz da comunidade: {name_clean}")
            if comm_match
            else f"Voz da comunidade: {name_clean}"
        )

        new_entry = {
            "voice_id": added_voice_id,
            "voice_name": name_clean,
            "description": desc_text,
            "category": "community",
            "gender": gender_pt,
            "age": age_pt,
            "accent": "Padrão",
            "use_case": "Personagens e Animação",
            "preview_url": str(comm_match.get("preview_url") or "") if comm_match else "",
            "stability": 0.50,
            "similarity_boost": 0.75,
            "style": 0.40,
            "pitch_hz": 125.0,
            "created_at_unix": now_ts,
            "favorited_at_unix": now_ts,
            "saved_at_unix": now_ts,
            "is_favorited": True,
            "public_owner_id": p_owner,
        }
        self._local_added_voices[added_voice_id] = dict(new_entry)
        self._save_voice_favorites_state()

        if self.VOICE_CATALOG is getattr(type(self), "VOICE_CATALOG", None):
            self.VOICE_CATALOG = [dict(v) for v in self.VOICE_CATALOG]
        existing_entry = next((v for v in self.VOICE_CATALOG if v["voice_id"] == added_voice_id), None)
        if existing_entry:
            existing_entry["voice_name"] = name_clean
            existing_entry["description"] = desc_text
            existing_entry["created_at_unix"] = now_ts
            existing_entry["favorited_at_unix"] = now_ts
        else:
            self.VOICE_CATALOG.append(new_entry)

        spoken = f"Voz '{name_clean}' adicionada à sua conta com sucesso."
        if as_layer:
            if not project or not project.selected_line_id:
                return {
                    "ok": False,
                    "voice_id": added_voice_id,
                    "voice_name": name_clean,
                    "target_speaker": target_speaker,
                    "is_favorited": True,
                    "saved_at_unix": now_ts,
                    "spoken": "Nenhuma fala selecionada para anexar camada de voz.",
                    "project": project.model_dump() if project else None,
                }
            layer_res = self.append_voice_layer(
                project=project,
                line_id=project.selected_line_id,
                voice_id=added_voice_id,
                voice_name=name_clean,
                speaker=target_speaker,
                active_panel=active_panel,
            )
            if isinstance(layer_res, dict) and not layer_res.get("ok", True):
                return {
                    "ok": False,
                    "voice_id": added_voice_id,
                    "voice_name": name_clean,
                    "target_speaker": target_speaker,
                    "is_favorited": True,
                    "saved_at_unix": now_ts,
                    "spoken": layer_res.get("spoken") or "Falha ao anexar camada de voz na fala.",
                    "project": project.model_dump() if project else None,
                }
            layer_target = target_speaker or "atual"
            spoken += f" Adicionada como nova camada na fala de {layer_target}."
        elif target_speaker:
            self.cycle_speaker_voice(
                project=project,
                speaker=target_speaker,
                target_voice_id=added_voice_id,
                active_panel=active_panel,
            )
            spoken += f" Vinculada ao personagem {target_speaker}."

        self.telemetry.record_event(
            {
                "category": "SHARED_VOICE_ADDED",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms if project else 0,
                "summary": spoken,
                "details": {
                    "public_owner_id": p_owner,
                    "voice_id": added_voice_id,
                    "voice_name": name_clean,
                    "target_speaker": target_speaker,
                    "as_layer": as_layer,
                    "is_live": is_live,
                    "saved_at_unix": now_ts,
                },
            }
        )

        return {
            "ok": True,
            "voice_id": added_voice_id,
            "voice_name": name_clean,
            "target_speaker": target_speaker,
            "is_favorited": True,
            "saved_at_unix": now_ts,
            "spoken": spoken,
            "project": project.model_dump() if project else None,
        }

    add_shared_voice = add_community_voice_to_account
