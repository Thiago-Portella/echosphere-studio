# Role: service
"""Mixin de escalação de elenco por personagem e busca/filtragem no catálogo de vozes."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from backend.models.project import PluginInstance, ProjectModel, SpatialPreset, VoiceCastMember
from backend.services.voice_catalog_policy import sort_my_voices


class CatalogSearchMixin:
    """Cicla vozes do elenco e filtra localmente o catálogo mesclado sem custo de créditos."""

    def cycle_speaker_voice(
        self,
        project: ProjectModel,
        speaker: str,
        target_voice_id: Optional[str] = None,
        direction: Optional[int] = None,
        voice_id: Optional[str] = None,
        active_panel: str = "SCRIPT",
    ) -> Dict[str, Any]:
        norm_speaker = speaker.strip().upper()
        current_member = project.voice_cast.get(norm_speaker)
        current_id = current_member.voice_id if current_member else ""

        all_voices = self._get_merged_voice_catalog()
        chosen = all_voices[0]
        chosen_voice_id = voice_id or target_voice_id
        if chosen_voice_id:
            found = next((v for v in all_voices if v["voice_id"] == chosen_voice_id), None)
            if found:
                chosen = found
        else:
            idx = next(
                (i for i, v in enumerate(all_voices) if v["voice_id"] == current_id),
                -1,
            )
            step = 1 if (direction is None or direction >= 0) else -1
            chosen = all_voices[(idx + step) % len(all_voices)]

        spatial_preset = current_member.spatial_preset if current_member else SpatialPreset.CENTER_CLOSE
        pan = current_member.pan if current_member else 0.0
        gain_db = current_member.gain_db if current_member else 0.0
        fx_chain = (
            [PluginInstance.model_validate(p.model_dump()) for p in current_member.fx_chain]
            if current_member
            else []
        )

        new_member = VoiceCastMember(
            speaker=norm_speaker,
            voice_id=chosen["voice_id"],
            voice_name=chosen["voice_name"],
            description=chosen.get("description", ""),
            stability=float(chosen.get("stability", 0.50)),
            similarity_boost=float(chosen.get("similarity_boost", 0.75)),
            style=float(chosen.get("style", 0.35)),
            spatial_preset=spatial_preset,
            pan=pan,
            gain_db=gain_db,
            fx_chain=fx_chain,
        )
        project.voice_cast[norm_speaker] = new_member

        if project.selected_line_id:
            _, active_line = self._find_line_and_scene(project, project.selected_line_id)
            if active_line and active_line.voice_tracks:
                for trk in active_line.voice_tracks:
                    trk_spk = trk.speaker.strip().upper() if trk.speaker else ""
                    if trk_spk == norm_speaker or (
                        not trk_spk and norm_speaker in [s.upper() for s in active_line.speakers]
                    ):
                        trk.voice_id = new_member.voice_id
                        trk.voice_name = new_member.voice_name
                        trk.label = f"Voz ({new_member.voice_name})" if not trk.label.startswith("Camada") else trk.label

        spoken = (
            f"Elenco de {norm_speaker} alterado para: {new_member.voice_name}. "
            f"Pressione G na fala para sintetizar com a nova voz."
        )
        self.telemetry.record_event(
            {
                "category": "ELEVENLABS_CAST_CHANGE",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms,
                "summary": spoken,
                "details": new_member.model_dump(),
            }
        )
        return {
            "ok": True,
            "character_name": norm_speaker,
            "speaker": norm_speaker,
            "voice_id": new_member.voice_id,
            "voice_name": new_member.voice_name,
            "cast_member": new_member.model_dump(),
            "spoken": spoken,
        }

    def search_voice_catalog(
        self,
        project: ProjectModel,
        query: str = "",
        gender: str = "",
        category: str = "",
        age: str = "",
        language: str = "",
        sort_by: str = "recent",
        force_refresh: bool = False,
        active_panel: str = "VOICE_EXPLORER",
    ) -> Dict[str, Any]:
        """Explora, filtra e ordena o catálogo de vozes da ElevenLabs a custo zero de créditos."""
        all_voices = self._get_merged_voice_catalog(force_refresh=force_refresh)
        q = query.strip().lower()
        g = gender.strip().lower()
        c = category.strip().lower()
        a = age.strip().lower()
        lang = language.strip().lower()
        sort_mode = (sort_by or "recent").strip().lower()

        filtered: List[Dict[str, Any]] = []
        for v in all_voices:
            haystack = (
                f"{v.get('voice_name', '')} {v.get('description', '')} "
                f"{v.get('gender', '')} {v.get('age', '')} {v.get('use_case', '')} "
                f"{v.get('accent', '')} {v.get('category', '')}"
            ).lower()
            if q and q not in haystack:
                continue
            if g and g not in str(v.get("gender", "")).lower():
                continue
            if a:
                v_age = str(v.get("age", "")).lower()
                if a in ("adulto", "adulta", "meia-idade", "middle_aged", "middle aged"):
                    if not any(tok in v_age for tok in ("adulto", "adulta", "meia-idade", "middle")):
                        continue
                elif a in ("idoso", "idosa", "maduro", "madura", "old"):
                    if not any(tok in v_age for tok in ("idoso", "idosa", "maduro", "madura", "anci", "old")):
                        continue
                elif a not in v_age:
                    continue
            if lang and lang != "all":
                v_lang = str(v.get("language", "pt, en, es")).lower()
                v_acc = str(v.get("accent", "")).lower()
                if lang not in v_lang and not (lang == "pt" and any(k in v_acc for k in ("brazil", "portug"))):
                    continue
            if c:
                v_cat = str(v.get("category", "")).lower()
                if c == "api_free" and v_cat not in ("generated", "cloned", "premade"):
                    continue
                elif c == "generated" and v_cat not in ("generated", "cloned"):
                    continue
                elif c == "favorites" and not v.get("is_favorited"):
                    continue
                elif c not in ("api_free", "generated", "favorites") and c not in v_cat:
                    continue
            filtered.append(v)

        curated_ids = {it["voice_id"] for it in self.VOICE_CATALOG}
        filtered = sort_my_voices(filtered, sort_by=sort_mode, curated_ids=curated_ids)

        spoken = (
            f"{len(filtered)} vozes encontradas (0 créditos)"
            + (f". Primeira: {filtered[0]['voice_name']}." if filtered else ".")
        )
        self.telemetry.record_event(
            {
                "category": "ELEVENLABS_VOICE_SEARCH",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms,
                "summary": spoken,
                "details": {
                    "query": query,
                    "gender": gender,
                    "category": category,
                    "sort_by": sort_mode,
                    "results_count": len(filtered),
                    "live_api_voices_loaded": len(self._live_voices_cache),
                    "credits_charged": 0.0,
                },
            }
        )
        return {
            "ok": True,
            "query": query,
            "sort_by": sort_mode,
            "count": len(filtered),
            "credits_charged": 0.0,
            "items": filtered,
            "spoken": spoken,
        }
