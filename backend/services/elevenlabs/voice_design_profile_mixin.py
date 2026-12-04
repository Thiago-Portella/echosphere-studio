# Role: service
"""Mixin do Construtor de Perfil de Voz (wrappers de política e atualização de elenco)."""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from backend.models.project import ProjectModel, VoiceCastMember
from backend.services.elevenlabs.voice_design_sanitize_policy import normalize_and_sanitize_voice_design_prompt
from backend.services.elevenlabs.voice_profile_prompt_policy import (
    build_voice_profile_prompt,
    ensure_voice_design_sample_text,
    translate_profile_term,
)


class VoiceDesignProfileMixin:
    """Fornece wrappers de política de perfil vocal e atualização estruturada de elenco."""

    def _ensure_voice_design_sample_text(self, raw_text: str) -> str:
        return ensure_voice_design_sample_text(raw_text)

    @classmethod
    def _translate_profile_term(cls, raw: str, mapping: Dict[str, str]) -> str:
        return translate_profile_term(raw, mapping)

    def build_voice_profile_prompt(
        self,
        parsed_json: Dict[str, Any],
        fallback_gender: Optional[str] = None,
        fallback_age: Optional[str] = None,
        include_negatives: bool = True,
        lang: str = "en",
    ) -> Tuple[str, str, str]:
        return build_voice_profile_prompt(
            parsed_json,
            fallback_gender=fallback_gender,
            fallback_age=fallback_age,
            include_negatives=include_negatives,
            lang=lang,
        )

    def _normalize_and_sanitize_voice_design_prompt(
        self,
        prompt: str,
        gender: Optional[str] = None,
        age: Optional[str] = None,
        accent: Optional[str] = None,
    ) -> Tuple[str, str, bool]:
        return normalize_and_sanitize_voice_design_prompt(
            prompt,
            gender=gender,
            age=age,
            accent=accent,
        )

    def update_speaker_voice_profile(
        self,
        project: ProjectModel,
        speaker: str,
        profile: Dict[str, Any],
        active_panel: str = "VOICE_EXPLORER",
    ) -> Dict[str, Any]:
        """Salva o Perfil de Voz (14 atributos) no elenco e gera o prompt sanitizado."""
        raw_spk = (speaker or "NARRADOR").strip()
        norm_spk = raw_spk.upper()
        cast = project.voice_cast.get(norm_spk)
        if not cast:
            found_key = next((k for k in project.voice_cast if k.upper() == norm_spk), None)
            if found_key:
                cast = project.voice_cast[found_key]
            else:
                default_v = self.VOICE_CATALOG[0]
                cast = VoiceCastMember(
                    speaker=norm_spk,
                    voice_id=default_v["voice_id"],
                    voice_name=default_v["voice_name"],
                    description=default_v.get("description", ""),
                    stability=float(default_v.get("stability", 0.50)),
                    similarity_boost=float(default_v.get("similarity_boost", 0.75)),
                    style=float(default_v.get("style", 0.35)),
                )
                project.voice_cast[norm_spk] = cast

        allowed_keys = (
            "idade", "tipo_voz_classif", "idioma_nativo",
            "textura", "clareza", "ritmo", "entonacao", "negativas",
            "emocoes", "autoridade", "arquetipo",
            "contexto_uso", "ouvinte",
            "observacoes",
        )
        clean_profile: Dict[str, Any] = {}
        if isinstance(profile, dict):
            for k in allowed_keys:
                if k in profile and profile[k] is not None:
                    val = profile[k]
                    if isinstance(val, str) and not val.strip():
                        continue
                    if isinstance(val, list) and not val:
                        continue
                    clean_profile[k] = val

        cast.voice_profile = clean_profile
        raw_prompt, inferred_gender, inferred_age = self.build_voice_profile_prompt(clean_profile)
        sanitized_prompt, _, was_sanitized = self._normalize_and_sanitize_voice_design_prompt(
            raw_prompt,
            gender=inferred_gender,
            age=inferred_age,
        )

        spoken = (
            f"Perfil de voz de {norm_spk} aplicado ao Prompt de Voice Design ({len(clean_profile)} atributos preenchidos). "
            "Pressione Enter ou G para gerar os 3 takes de amostra."
        )
        self.telemetry.record_event(
            {
                "category": "VOICE_PROFILE_UPDATED",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms if project else 0,
                "summary": spoken,
                "details": {
                    "speaker": norm_spk,
                    "field_count": len(clean_profile),
                    "profile_keys": list(clean_profile.keys()),
                    "prompt": sanitized_prompt,
                    "inferred_gender": inferred_gender,
                    "inferred_age": inferred_age,
                    "was_sanitized": was_sanitized,
                },
            }
        )
        return {
            "ok": True,
            "speaker": norm_spk,
            "voice_profile": clean_profile,
            "prompt": sanitized_prompt,
            "inferred_gender": inferred_gender,
            "inferred_age": inferred_age,
            "spoken": spoken,
        }
