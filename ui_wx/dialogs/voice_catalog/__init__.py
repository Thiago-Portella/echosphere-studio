# Role: value
"""Pacote modular do Catálogo de Vozes, Biblioteca da Comunidade e Voice Design."""

from __future__ import annotations

from ui_wx.dialogs.voice_catalog.catalog_defaults import (
    DEFAULT_COMMUNITY_VOICES,
    DEFAULT_DESIGN_SAMPLE_TEXT,
    DESIGN_AGE_OPTIONS,
    DESIGN_GENDER_OPTIONS,
)
from ui_wx.dialogs.voice_catalog.voice_label_policy import (
    _format_age_pt,
    _format_gender_pt,
    _format_origin_short_pt,
    ensure_min_design_sample_length,
)

__all__ = [
    "DEFAULT_COMMUNITY_VOICES",
    "DEFAULT_DESIGN_SAMPLE_TEXT",
    "DESIGN_AGE_OPTIONS",
    "DESIGN_GENDER_OPTIONS",
    "_format_age_pt",
    "_format_gender_pt",
    "_format_origin_short_pt",
    "ensure_min_design_sample_length",
]
