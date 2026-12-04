# Role: service
"""Fachada fina de compatibilidade para o motor modularizado da ElevenLabs."""
from __future__ import annotations

import logging
import httpx

from backend.services.elevenlabs import (
    AGE_TRANSLATIONS,
    COMMUNITY_VOICE_CATALOG,
    DEFAULT_VOICE_DESIGN_SAMPLE_TEXT,
    ELEVENLABS_BASE_URL,
    EMOTION_PRESETS,
    MODEL_MAP,
    PT_TO_EN_ARCHETYPE,
    PT_TO_EN_CONTEXT,
    PT_TO_EN_EMOTION,
    PT_TO_EN_INTONATION,
    PT_TO_EN_LANGUAGE,
    PT_TO_EN_LISTENER,
    PT_TO_EN_NEGATIVE,
    PT_TO_EN_RHYTHM,
    PT_TO_EN_TEXTURE,
    SFX_PHRASE_MAP,
    SFX_WORD_MAP,
    USE_CASE_TRANSLATIONS,
    VOICE_CATALOG,
    CacheHydrationMixin,
    CatalogMergeMixin,
    CatalogSearchMixin,
    CommunityVoiceAddMixin,
    CommunityVoicesMixin,
    ConfigAuthMixin,
    DialogueGenCommitMixin,
    FavoritesQuotaMixin,
    LineTextEditMixin,
    LocalSynthAndLineOpsMixin,
    SegmentRegenMixin,
    SfxGenerationMixin,
    TtsClientAlignmentMixin,
    VoiceDesignPreviewsMixin,
    VoiceDesignProfileMixin,
    VoiceDesignSaveMixin,
    VoiceLayerMixin,
    VoicePreviewMixin,
    strip_accents,
)

_LOGGER = logging.getLogger(__name__)
_strip_accents = strip_accents


class ElevenLabsDialogueService(
    ConfigAuthMixin,
    SfxGenerationMixin,
    CatalogMergeMixin,
    CatalogSearchMixin,
    VoicePreviewMixin,
    VoiceDesignProfileMixin,
    VoiceDesignPreviewsMixin,
    VoiceDesignSaveMixin,
    CommunityVoicesMixin,
    CommunityVoiceAddMixin,
    FavoritesQuotaMixin,
    LineTextEditMixin,
    DialogueGenCommitMixin,
    VoiceLayerMixin,
    SegmentRegenMixin,
    CacheHydrationMixin,
    TtsClientAlignmentMixin,
    LocalSynthAndLineOpsMixin,
):
    """Motor de Integração e Economia Financeira ElevenLabs para o Echosphere Studio."""

    ELEVENLABS_BASE_URL = ELEVENLABS_BASE_URL
    MODEL_MAP = MODEL_MAP
    VOICE_CATALOG = VOICE_CATALOG
    AGE_TRANSLATIONS = AGE_TRANSLATIONS
    USE_CASE_TRANSLATIONS = USE_CASE_TRANSLATIONS
    EMOTION_PRESETS = EMOTION_PRESETS
    COMMUNITY_VOICE_CATALOG = COMMUNITY_VOICE_CATALOG
    DEFAULT_VOICE_DESIGN_SAMPLE_TEXT = DEFAULT_VOICE_DESIGN_SAMPLE_TEXT
    SFX_PHRASE_MAP = SFX_PHRASE_MAP
    SFX_WORD_MAP = SFX_WORD_MAP
    _PT_TO_EN_LANGUAGE = PT_TO_EN_LANGUAGE
    _PT_TO_EN_TEXTURE = PT_TO_EN_TEXTURE
    _PT_TO_EN_RHYTHM = PT_TO_EN_RHYTHM
    _PT_TO_EN_INTONATION = PT_TO_EN_INTONATION
    _PT_TO_EN_EMOTION = PT_TO_EN_EMOTION
    _PT_TO_EN_ARCHETYPE = PT_TO_EN_ARCHETYPE
    _PT_TO_EN_CONTEXT = PT_TO_EN_CONTEXT
    _PT_TO_EN_LISTENER = PT_TO_EN_LISTENER
    _PT_TO_EN_NEGATIVE = PT_TO_EN_NEGATIVE


__all__ = [
    "AGE_TRANSLATIONS",
    "COMMUNITY_VOICE_CATALOG",
    "DEFAULT_VOICE_DESIGN_SAMPLE_TEXT",
    "ELEVENLABS_BASE_URL",
    "EMOTION_PRESETS",
    "ElevenLabsDialogueService",
    "MODEL_MAP",
    "SFX_PHRASE_MAP",
    "SFX_WORD_MAP",
    "USE_CASE_TRANSLATIONS",
    "VOICE_CATALOG",
    "_LOGGER",
    "_strip_accents",
    "httpx",
]
