# Role: service
"""Exportações públicas do pacote modularizado `backend.services.elevenlabs`."""
from __future__ import annotations

from backend.services.elevenlabs.cache_hydration_mixin import CacheHydrationMixin
from backend.services.elevenlabs.catalog_merge_mixin import CatalogMergeMixin
from backend.services.elevenlabs.catalog_search_mixin import CatalogSearchMixin
from backend.services.elevenlabs.community_catalog_data import (
    COMMUNITY_VOICE_CATALOG,
    DEFAULT_VOICE_DESIGN_SAMPLE_TEXT,
    EMOTION_PRESETS,
)
from backend.services.elevenlabs.community_voice_add_mixin import CommunityVoiceAddMixin
from backend.services.elevenlabs.community_voices_mixin import CommunityVoicesMixin
from backend.services.elevenlabs.config_auth_mixin import ConfigAuthMixin
from backend.services.elevenlabs.dialogue_gen_commit_mixin import DialogueGenCommitMixin
from backend.services.elevenlabs.favorites_quota_mixin import FavoritesQuotaMixin
from backend.services.elevenlabs.line_text_edit_mixin import LineTextEditMixin
from backend.services.elevenlabs.local_synth_and_line_ops_mixin import LocalSynthAndLineOpsMixin
from backend.services.elevenlabs.profile_lexicon_audience import (
    PT_TO_EN_LISTENER,
    PT_TO_EN_NEGATIVE,
)
from backend.services.elevenlabs.profile_lexicon_basic import (
    PT_TO_EN_EMOTION,
    PT_TO_EN_INTONATION,
    PT_TO_EN_LANGUAGE,
    PT_TO_EN_RHYTHM,
    PT_TO_EN_TEXTURE,
)
from backend.services.elevenlabs.profile_lexicon_persona import (
    PT_TO_EN_ARCHETYPE,
    PT_TO_EN_CONTEXT,
)
from backend.services.elevenlabs.segment_regen_mixin import SegmentRegenMixin
from backend.services.elevenlabs.sfx_catalog_data import SFX_PHRASE_MAP, SFX_WORD_MAP
from backend.services.elevenlabs.sfx_generation_mixin import SfxGenerationMixin
from backend.services.elevenlabs.sfx_synthesis_policy import strip_accents
from backend.services.elevenlabs.tts_client_alignment_mixin import TtsClientAlignmentMixin
from backend.services.elevenlabs.voice_catalog_data import (
    AGE_TRANSLATIONS,
    ELEVENLABS_BASE_URL,
    MODEL_MAP,
    USE_CASE_TRANSLATIONS,
    VOICE_CATALOG,
)
from backend.services.elevenlabs.voice_design_previews_mixin import VoiceDesignPreviewsMixin
from backend.services.elevenlabs.voice_design_profile_mixin import VoiceDesignProfileMixin
from backend.services.elevenlabs.voice_design_save_mixin import VoiceDesignSaveMixin
from backend.services.elevenlabs.voice_layer_mixin import VoiceLayerMixin
from backend.services.elevenlabs.voice_preview_mixin import VoicePreviewMixin

__all__ = [
    "AGE_TRANSLATIONS",
    "COMMUNITY_VOICE_CATALOG",
    "DEFAULT_VOICE_DESIGN_SAMPLE_TEXT",
    "ELEVENLABS_BASE_URL",
    "EMOTION_PRESETS",
    "MODEL_MAP",
    "PT_TO_EN_ARCHETYPE",
    "PT_TO_EN_CONTEXT",
    "PT_TO_EN_EMOTION",
    "PT_TO_EN_INTONATION",
    "PT_TO_EN_LANGUAGE",
    "PT_TO_EN_LISTENER",
    "PT_TO_EN_NEGATIVE",
    "PT_TO_EN_RHYTHM",
    "PT_TO_EN_TEXTURE",
    "SFX_PHRASE_MAP",
    "SFX_WORD_MAP",
    "USE_CASE_TRANSLATIONS",
    "VOICE_CATALOG",
    "CacheHydrationMixin",
    "CatalogMergeMixin",
    "CatalogSearchMixin",
    "CommunityVoiceAddMixin",
    "CommunityVoicesMixin",
    "ConfigAuthMixin",
    "DialogueGenCommitMixin",
    "FavoritesQuotaMixin",
    "LineTextEditMixin",
    "LocalSynthAndLineOpsMixin",
    "SegmentRegenMixin",
    "SfxGenerationMixin",
    "TtsClientAlignmentMixin",
    "VoiceDesignPreviewsMixin",
    "VoiceDesignProfileMixin",
    "VoiceDesignSaveMixin",
    "VoiceLayerMixin",
    "VoicePreviewMixin",
    "strip_accents",
]
