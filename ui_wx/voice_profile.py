# Role: policy
"""Construtor de Perfil de Voz (Voice Profile Builder) e Gerador de Prompt em Inglês para ElevenLabs Voice Design."""

from __future__ import annotations

from ui_wx.voice_profile_parts.profile_state_policy import (
    build_default_voice_profile,
    build_voice_profile_summary,
    compute_voice_profile_progress,
    count_answered_in_section,
    generate_voice_profile_json,
    normalize_nfkd,
    normalize_voice_profile,
)
from ui_wx.voice_profile_parts.prompt_builder_policy import (
    _translate_term,
    build_natural_prompt_from_voice_profile,
    describe_authority,
    describe_clarity,
)
from ui_wx.voice_profile_parts.prompt_translation_maps import (
    PT_TO_EN_LANGUAGE,
    PT_TO_EN_RHYTHM,
    PT_TO_EN_TEXTURE,
)
from ui_wx.voice_profile_parts.sections_catalog import VOICE_PROFILE_SECTIONS

__all__ = [
    "PT_TO_EN_LANGUAGE",
    "PT_TO_EN_RHYTHM",
    "PT_TO_EN_TEXTURE",
    "VOICE_PROFILE_SECTIONS",
    "_translate_term",
    "build_default_voice_profile",
    "build_natural_prompt_from_voice_profile",
    "build_voice_profile_summary",
    "compute_voice_profile_progress",
    "count_answered_in_section",
    "describe_authority",
    "describe_clarity",
    "generate_voice_profile_json",
    "normalize_nfkd",
    "normalize_voice_profile",
]
