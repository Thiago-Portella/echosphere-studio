# Role: value
"""Constantes padrão imutáveis do Catálogo de Vozes e Voice Design."""

from __future__ import annotations

from typing import Any, Dict, List

DESIGN_GENDER_OPTIONS: List[Dict[str, str]] = [
    {"id": "", "label": "Qualquer Gênero"},
    {"id": "male", "label": "Masculino"},
    {"id": "female", "label": "Feminino"},
]

DESIGN_AGE_OPTIONS: List[Dict[str, str]] = [
    {"id": "", "label": "Qualquer Idade"},
    {"id": "young", "label": "Jovem"},
    {"id": "middle_aged", "label": "Adulto"},
    {"id": "old", "label": "Ancião / Idoso"},
]

DEFAULT_COMMUNITY_VOICES: List[Dict[str, Any]] = [
    {
        "voice_id": "comm-1-eldrin",
        "name": "Eldrin, o Guardião Arcano",
        "public_owner_id": "pub-owner-101",
        "category": "characters",
        "gender": "Masculino",
        "age": "Ancião",
        "accent": "Português Neutro",
        "language": "pt",
        "use_case": "Fantasia Épica",
        "description": "Voz mística, grave e solene, com ressonância profunda de mago ancestral.",
        "preview_url": "https://cdn.elevenlabs.io/previews/eldrin.mp3",
    },
    {
        "voice_id": "comm-2-valeria",
        "name": "Valeria, Feiticeira da Floresta",
        "public_owner_id": "pub-owner-102",
        "category": "characters",
        "gender": "Feminino",
        "age": "Adulto",
        "accent": "Português Claro",
        "language": "pt",
        "use_case": "Mistério & Magia",
        "description": "Voz sussurrada e envolvente, tom penetrante e timbre aveludado.",
        "preview_url": "https://cdn.elevenlabs.io/previews/valeria.mp3",
    },
    {
        "voice_id": "comm-3-kaelen",
        "name": "Kaelen, Guerreiro Viking",
        "public_owner_id": "pub-owner-103",
        "category": "characters",
        "gender": "Masculino",
        "age": "Adulto",
        "accent": "Nórdico Rouco",
        "language": "pt",
        "use_case": "Aventura & Batalha",
        "description": "Voz rústica, áspera e autoritária de líder guerreiro veterano.",
        "preview_url": "https://cdn.elevenlabs.io/previews/kaelen.mp3",
    },
    {
        "voice_id": "comm-4-sylvia",
        "name": "Sylvia, Narradora Dramática",
        "public_owner_id": "pub-owner-104",
        "category": "narrative",
        "gender": "Feminino",
        "age": "Adulto",
        "accent": "Português Nobre",
        "language": "pt",
        "use_case": "Audiolivro & Suspense",
        "description": "Voz elegante, cadenciada e expressiva, ideal para narração de audio-dramas.",
        "preview_url": "https://cdn.elevenlabs.io/previews/sylvia.mp3",
    },
    {
        "voice_id": "comm-5-marcus",
        "name": "Marcus, Voz do Infinito",
        "public_owner_id": "pub-owner-105",
        "category": "conversational",
        "gender": "Masculino",
        "age": "Jovem",
        "accent": "Urbano Moderno",
        "language": "pt",
        "use_case": "Ficção Científica",
        "description": "Voz limpa, direta e tecnológica com excelente articulação de termos.",
        "preview_url": "https://cdn.elevenlabs.io/previews/marcus.mp3",
    },
]

DEFAULT_DESIGN_SAMPLE_TEXT = (
    "Alô? Posto Central, na escuta? Aqui é a Torre Sete, câmbio. "
    "As luzes do horizonte começaram a piscar sobre a floresta silenciosa, "
    "e precisamos confirmar se a equipe chegou em segurança."
)
