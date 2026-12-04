# Role: value
"""Catálogo consolidado das 5 seções do Construtor de Perfil de Voz."""

from __future__ import annotations

from typing import Any, Dict, List

from ui_wx.voice_profile_parts.personality_options import ARCHETYPE_OPTIONS, EMOTION_OPTIONS
from ui_wx.voice_profile_parts.section_sound_technique import SECTION_SOM_TECNICA
from ui_wx.voice_profile_parts.sections_identity_context import (
    SECTION_CONTEXTO,
    SECTION_EXTRAS,
    SECTION_IDENTIDADE,
)


SECTION_PERSONALIDADE: Dict[str, Any] = {
    "id": "personalidade",
    "title": "Personalidade e Expressão",
    "icon": "3",
    "fields": [
        {
            "id": "emocoes",
            "type": "checkbox",
            "label": "Emoções e Sensações",
            "help": "O que esta voz transmite e provoca no ouvinte.",
            "multi": True,
            "grid": True,
            "options": EMOTION_OPTIONS,
        },
        {
            "id": "autoridade",
            "type": "slider",
            "label": "Autoridade e Confiança",
            "min": 0,
            "max": 100,
            "defaultValue": 55,
            "leftLabel": "Insegura / submissa",
            "rightLabel": "Plena autoridade e confiança",
        },
        {
            "id": "arquetipo",
            "type": "checkbox",
            "label": "Arquétipo / persona",
            "help": "Qual persona ou profissional esta voz evoca?",
            "multi": True,
            "grid": True,
            "options": ARCHETYPE_OPTIONS,
        },
    ],
}

VOICE_PROFILE_SECTIONS: List[Dict[str, Any]] = [
    SECTION_IDENTIDADE,
    SECTION_SOM_TECNICA,
    SECTION_PERSONALIDADE,
    SECTION_CONTEXTO,
    SECTION_EXTRAS,
]
