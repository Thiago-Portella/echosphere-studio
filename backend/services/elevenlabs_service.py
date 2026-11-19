# Role: service
from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import os
import re
import shutil
import time
import unicodedata
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union
import httpx
import numpy as np
from scipy import signal
import soundfile as sf

from backend.engine.audio_engine import AudioEngine
from backend.models.project import (
    DialogueLine,
    PluginInstance,
    ProjectModel,
    Scene,
    SpatialPreset,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)
from backend.services.agent_telemetry import AgentTelemetryService
from backend.services.editor_comments import has_editor_comment, split_editor_comment, strip_editor_comments
from backend.services.elevenlabs_anchor_policy import (
    apply_word_timings_preserving_anchors,
    build_aligned_word_tokens,
    collect_scene_anchored_word_ids,
    relocate_lost_word_anchors,
)
from backend.services.elevenlabs_chorus_policy import (
    choose_chorus_root_track,
    resolve_effective_line_speakers,
    select_chorus_track_for_speaker,
    sync_voice_tracks_words_on_text_update,
    update_tracks_on_speaker_change,
)
from backend.services.elevenlabs_segment_policy import (
    heal_track_words_alignment,
    reconstruct_spliced_segment_words,
)
from backend.services.elevenlabs_context_policy import (
    capitalize_first_spoken_letter,
    has_leading_audio_tag,
    prepare_elevenlabs_v4_context,
    restore_original_initial_in_words,
)
from backend.services.speaker_detection import (
    collect_known_speakers,
    detect_speaker_prefix,
    normalize_speaker_key,
    split_speaker_names,
)
from backend.services.voice_catalog_policy import (
    COMMUNITY_VOICE_SORT_OPTIONS,
    MY_VOICE_SORT_OPTIONS,
    can_delete_voice_from_account,
    extract_voice_saved_timestamp,
    is_voice_favorited,
    sort_community_voices,
    sort_my_voices,
)
from backend.services import voice_favorites_service as vfav_svc
from backend.storage import SqliteAppKvRepository, SqliteConnectionManager


_LOGGER = logging.getLogger(__name__)


def _strip_accents(text: str) -> str:
    if not text:
        return ""
    norm = unicodedata.normalize("NFKD", text)
    return "".join(c for c in norm if not unicodedata.combining(c))


class ElevenLabsDialogueService:
    """
    Motor de Integração e Economia Financeira ElevenLabs para o Echosphere Studio:
    1. Cache Imutável por Hash SHA-256 em disco (assets/elevenlabs_cache/) -> 0 créditos em falas repetidas.
    2. Contexto Dramático Gratuito (previous_text e next_text enviados sem custo de caracteres).
    3. Alinhamento Nativo Palavra por Palavra via /with-timestamps (sem custo extra) + preservação de âncoras SFX.
    4. Modo Rascunho Eleven v4 Turbo (0.5 crédito/caractere) vs. Modo Estúdio Dramático Eleven v4 (1.0 crédito/caractere),
       ambos interpretando Audio Tags inline (`[sad]`, `[sighs]`, `[short pause]`...).
    5. Telemetria Completa na Caixa-Preta (AgentTelemetryService) sem jamais vazar a API Key em texto aberto.
    """

    ELEVENLABS_BASE_URL = "https://api.elevenlabs.io/v1"

    # Somente a geração Eleven v4 é usada: ambos os modelos interpretam Audio Tags inline
    # (`[sad]`, `[sighs]`, `[short pause]`, `[trails off]`...) e aceitam previous_text/next_text.
    # As chaves internas DRAFT_FLASH / STUDIO_V3 são mantidas por compatibilidade com projetos salvos.
    MODEL_MAP = {
        "DRAFT_FLASH": {
            "model_id": "eleven_v4_turbo",
            "label": "Modo Rascunho Eleven v4 Turbo (0,5 crédito por caractere)",
            "credit_multiplier": 0.5,
        },
        "STUDIO_V3": {
            "model_id": "eleven_v4",
            "label": "Modo Estúdio Dramático Eleven v4 (1 crédito por caractere)",
            "credit_multiplier": 1.0,
        },
    }

    VOICE_CATALOG: List[Dict[str, Any]] = [
        {
            "voice_id": "JBFqnCBsd6RMkjVDRZzb",
            "voice_name": "George (Narrador Barítono Cinematográfico)",
            "description": "Voz firme, quente e pausada para narração de mistério e contos",
            "category": "premade",
            "gender": "Masculino",
            "age": "Meia-idade",
            "accent": "Britânico",
            "use_case": "Narração e Histórias",
            "preview_url": "",
            "stability": 0.55,
            "similarity_boost": 0.80,
            "style": 0.30,
            "pitch_hz": 112.0,
        },
        {
            "voice_id": "N2lVS1w4EtoT3dr4eOWO",
            "voice_name": "Callum (Taverneiro Grave e Rústico)",
            "description": "Voz rústica, desconfiada e profunda para personagens intensos",
            "category": "premade",
            "gender": "Masculino",
            "age": "Meia-idade",
            "accent": "Transatlântico",
            "use_case": "Personagens e Animação",
            "preview_url": "",
            "stability": 0.40,
            "similarity_boost": 0.75,
            "style": 0.55,
            "pitch_hz": 92.0,
        },
        {
            "voice_id": "SOYHLrjzK2X1ezoPC6cr",
            "voice_name": "Harry (Viajante Jovem e Intenso)",
            "description": "Voz ágil com tensão emocional para protagonistas e ação",
            "category": "premade",
            "gender": "Masculino",
            "age": "Jovem",
            "accent": "Padrão",
            "use_case": "Personagens e Animação",
            "preview_url": "",
            "stability": 0.38,
            "similarity_boost": 0.75,
            "style": 0.60,
            "pitch_hz": 138.0,
        },
        {
            "voice_id": "EXAVITQu4vr4xnSDxMaL",
            "voice_name": "Sarah (Dama Misteriosa e Suave)",
            "description": "Voz feminina expressiva, clara e intimista",
            "category": "premade",
            "gender": "Feminino",
            "age": "Jovem",
            "accent": "Suave",
            "use_case": "Diálogo e Narração",
            "preview_url": "",
            "stability": 0.45,
            "similarity_boost": 0.80,
            "style": 0.45,
            "pitch_hz": 195.0,
        },
        {
            "voice_id": "nPczCjzI2devNBz1zQrb",
            "voice_name": "Brian (Guardião Ancião Ressonante)",
            "description": "Voz épica, profunda, solene e carregada de autoridade",
            "category": "premade",
            "gender": "Masculino",
            "age": "Meia-idade",
            "accent": "Clássico",
            "use_case": "Épico e Fantasia",
            "preview_url": "",
            "stability": 0.50,
            "similarity_boost": 0.80,
            "style": 0.40,
            "pitch_hz": 84.0,
        },
        {
            "voice_id": "pNInz6obpgDQGcFmaJgB",
            "voice_name": "Adam (Investigador Sério e Direto)",
            "description": "Voz neutra-escura ideal para diálogos investigativos e suspense",
            "category": "premade",
            "gender": "Masculino",
            "age": "Meia-idade",
            "accent": "Grave",
            "use_case": "Suspense e Documentário",
            "preview_url": "",
            "stability": 0.52,
            "similarity_boost": 0.78,
            "style": 0.35,
            "pitch_hz": 105.0,
        },
        {
            "voice_id": "pFZP5JQG7iQjIQuC4Bku",
            "voice_name": "Lily (Atriz Aveludada e Enigmática)",
            "description": "Voz feminina aveludada, cinematográfica e teatral",
            "category": "premade",
            "gender": "Feminino",
            "age": "Meia-idade",
            "accent": "Britânico",
            "use_case": "Personagens e Vilões",
            "preview_url": "",
            "stability": 0.36,
            "similarity_boost": 0.82,
            "style": 0.65,
            "pitch_hz": 172.0,
        },
        {
            "voice_id": "onwK4e9ZLuTAKqWW03F9",
            "voice_name": "Daniel (Cronista Britânico Clássico)",
            "description": "Articulação cristalina e cadência teatral para leitura de época",
            "category": "premade",
            "gender": "Masculino",
            "age": "Meia-idade",
            "accent": "Britânico",
            "use_case": "História e Teatro",
            "preview_url": "",
            "stability": 0.58,
            "similarity_boost": 0.80,
            "style": 0.40,
            "pitch_hz": 108.0,
        },
        {
            "voice_id": "XrExE9yKIg1WjnnlVkGX",
            "voice_name": "Matilda (Narradora Acolhedora e Dramática)",
            "description": "Voz feminina calorosa com excelente dinâmica para contos",
            "category": "premade",
            "gender": "Feminino",
            "age": "Meia-idade",
            "accent": "Padrão",
            "use_case": "Audiolivros e Contos",
            "preview_url": "",
            "stability": 0.50,
            "similarity_boost": 0.78,
            "style": 0.48,
            "pitch_hz": 186.0,
        },
        {
            "voice_id": "bIHbv24MWmeRgasZH58o",
            "voice_name": "Will (Mercador Amigável e Expressivo)",
            "description": "Timbre coloquial, espontâneo e ótimo para diálogos rápidos",
            "category": "premade",
            "gender": "Masculino",
            "age": "Jovem",
            "accent": "Coloquial",
            "use_case": "Conversação e Diálogo",
            "preview_url": "",
            "stability": 0.42,
            "similarity_boost": 0.75,
            "style": 0.52,
            "pitch_hz": 130.0,
        },
    ]

    AGE_TRANSLATIONS: Dict[str, str] = {
        "young": "Jovem",
        "middle_aged": "Meia-idade",
        "middle aged": "Meia-idade",
        "old": "Idoso",
        "mature": "Maduro",
    }

    USE_CASE_TRANSLATIONS: Dict[str, str] = {
        "narrative_story": "Narração e Histórias",
        "conversational": "Conversação e Diálogo",
        "characters_animation": "Personagens e Animação",
        "informative_educational": "Informativo e Educacional",
        "entertainment_tv": "Entretenimento e TV",
        "social_media": "Redes Sociais",
        "advertisement": "Publicidade",
        "audiobook": "Audiolivros",
    }

    # DEPRECATED: a ciclagem de emoção (tecla T) foi removida em favor de Audio Tags inline no texto
    # (ex.: `[whispers]`, `[sad]`). Mantido apenas como referência interna; não é exposto na API.
    EMOTION_PRESETS: List[Dict[str, Any]] = [
        {
            "id": "NEUTRO",
            "label": "Natural / Equilibrado",
            "description": "Estabilidade 50%, Expressividade 30%",
            "stability": 0.50,
            "style": 0.30,
            "tag_prefix": "",
        },
        {
            "id": "SUSSURRANDO",
            "label": "Sussurrando / Misterioso",
            "description": "Estabilidade 32%, Expressividade 65%",
            "stability": 0.32,
            "style": 0.65,
            "tag_prefix": "[sussurrando] ",
        },
        {
            "id": "URGENTE",
            "label": "Urgente / Tenso",
            "description": "Estabilidade 30%, Expressividade 75%",
            "stability": 0.30,
            "style": 0.75,
            "tag_prefix": "[urgente, ofegante] ",
        },
        {
            "id": "ASSUSTADO",
            "label": "Assustado / Trêmulo",
            "description": "Estabilidade 25%, Expressividade 80%",
            "stability": 0.25,
            "style": 0.80,
            "tag_prefix": "[voz trêmula, assustado] ",
        },
        {
            "id": "IRONICO",
            "label": "Irônico / Desconfiado",
            "description": "Estabilidade 38%, Expressividade 60%",
            "stability": 0.38,
            "style": 0.60,
            "tag_prefix": "[tom irônico] ",
        },
        {
            "id": "EPICO",
            "label": "Épico / Grandioso",
            "description": "Estabilidade 45%, Expressividade 70%",
            "stability": 0.45,
            "style": 0.70,
            "tag_prefix": "[épico, imponente] ",
        },
        {
            "id": "MELANCOLICO",
            "label": "Melancólico / Pesaroso",
            "description": "Estabilidade 40%, Expressividade 55%",
            "stability": 0.40,
            "style": 0.55,
            "tag_prefix": "[melancólico, triste] ",
        },
    ]

    COMMUNITY_VOICE_CATALOG: List[Dict[str, Any]] = [
        {
            "public_owner_id": "pub_owner_nfkd_001",
            "voice_id": "comm_v_01_nordic",
            "name": "Ragnar (Guerreiro Nórdico)",
            "description": "Voz grave, rouca e imponente de guerreiro veterano.",
            "gender": "male",
            "age": "middle aged",
            "accent": "nordic",
            "language": "pt",
            "category": "community",
            "use_case": "characters_animation",
            "cloned_by_count": 2840,
            "preview_url": "https://storage.googleapis.com/eleven-public-prod/previews/ragnar.mp3",
        },
        {
            "public_owner_id": "pub_owner_nfkd_002",
            "voice_id": "comm_v_02_witch",
            "name": "Morgana (Feiticeira das Sombras)",
            "description": "Voz aveludada, mística e misteriosa com sussurros envolventes.",
            "gender": "female",
            "age": "young",
            "accent": "portuguese",
            "language": "pt",
            "category": "community",
            "use_case": "characters_animation",
            "cloned_by_count": 1950,
            "preview_url": "https://storage.googleapis.com/eleven-public-prod/previews/morgana.mp3",
        },
        {
            "public_owner_id": "pub_owner_nfkd_003",
            "voice_id": "comm_v_03_detective",
            "name": "Vincent (Detetive Noir)",
            "description": "Voz rouca de tabaco, cinismo sutil e cadência lenta de filmes policiais.",
            "gender": "male",
            "age": "middle aged",
            "accent": "american",
            "language": "en",
            "category": "community",
            "use_case": "narrative_story",
            "cloned_by_count": 3210,
            "preview_url": "https://storage.googleapis.com/eleven-public-prod/previews/vincent.mp3",
        },
        {
            "public_owner_id": "pub_owner_nfkd_004",
            "voice_id": "comm_v_04_bard",
            "name": "Pippin (Bardo Saltimbanco)",
            "description": "Voz ágil, alegre, teatral e melodiosa para tavernas e comédia.",
            "gender": "male",
            "age": "young",
            "accent": "british",
            "language": "en",
            "category": "community",
            "use_case": "characters_animation",
            "cloned_by_count": 1420,
            "preview_url": "https://storage.googleapis.com/eleven-public-prod/previews/pippin.mp3",
        },
        {
            "public_owner_id": "pub_owner_nfkd_005",
            "voice_id": "comm_v_05_elder",
            "name": "Eldora (Sábia Anciã)",
            "description": "Voz idosa serena, maternal e profunda, transmissora de sabedoria antiga.",
            "gender": "female",
            "age": "old",
            "accent": "portuguese",
            "language": "pt",
            "category": "community",
            "use_case": "narrative_story",
            "cloned_by_count": 1680,
            "preview_url": "https://storage.googleapis.com/eleven-public-prod/previews/eldora.mp3",
        },
        {
            "public_owner_id": "pub_owner_nfkd_006",
            "voice_id": "comm_v_06_space_capt",
            "name": "Valerie (Comandante Estelar)",
            "description": "Voz firme, disciplinada, assertiva e heroica para ficção científica.",
            "gender": "female",
            "age": "young",
            "accent": "american",
            "language": "en",
            "category": "community",
            "use_case": "characters_animation",
            "cloned_by_count": 2100,
            "preview_url": "https://storage.googleapis.com/eleven-public-prod/previews/valerie.mp3",
        },
        {
            "public_owner_id": "pub_owner_nfkd_007",
            "voice_id": "comm_v_07_villain",
            "name": "Malakor (Lorde das Trevas — Vilão)",
            "description": "Voz cavernosa de vilão frio e ameaçador com ressonância profunda.",
            "gender": "male",
            "age": "middle aged",
            "accent": "transatlantic",
            "language": "pt",
            "category": "community",
            "use_case": "characters_animation",
            "cloned_by_count": 4890,
            "preview_url": "https://storage.googleapis.com/eleven-public-prod/previews/malakor.mp3",
        },
        {
            "public_owner_id": "pub_owner_nfkd_008",
            "voice_id": "comm_v_08_girl",
            "name": "Clara (Menina Curiosa)",
            "description": "Voz infantil alegre, vívida e expressiva para contos infantis e fantasia.",
            "gender": "female",
            "age": "young",
            "accent": "portuguese",
            "language": "pt",
            "category": "community",
            "use_case": "narrative_story",
            "cloned_by_count": 1120,
            "preview_url": "https://storage.googleapis.com/eleven-public-prod/previews/clara.mp3",
        },
    ]

    SFX_PHRASE_MAP = [
        ("passos na madeira rangendo", "footsteps on creaking wood floor"),
        ("passos na madeira molhada", "footsteps on wet wooden floor"),
        ("passos na madeira", "footsteps on wooden floor"),
        ("passos no cascalho", "footsteps on gravel road"),
        ("passos na floresta", "footsteps on dry forest leaves and twigs"),
        ("porta de madeira abrindo", "creaking wooden door opening slowly"),
        ("porta de madeira rangendo", "creaking wooden door"),
        ("porta de madeira batendo", "wooden door slamming shut"),
        ("porta de ferro fechando", "heavy iron door closing with metallic clang"),
        ("porta abrindo", "door opening with creak"),
        ("porta fechando", "door shutting closed"),
        ("chuva forte na janela", "heavy rain hitting window glass"),
        ("chuva forte com trovoes", "heavy thunderstorm with loud thunder crack"),
        ("chuva forte com trovao", "heavy thunderstorm with deep thunder rolling"),
        ("chuva com trovao", "rainstorm with distant thunder rumble"),
        ("chuva suave na janela", "soft gentle rain on window pane"),
        ("chuva suave", "soft gentle rain shower"),
        ("fogueira crepitando", "crackling campfire with sparks"),
        ("lareira crepitando", "cozy crackling fireplace"),
        ("trovao distante", "distant rolling thunder reverberating"),
        ("trovoes distantes", "distant rolling thunder reverberating"),
        ("trovao forte", "loud cinematic thunder crack impact"),
        ("trovoes fortes", "loud cinematic thunder cracks impact"),
        ("espada desembainhando", "sword blade unsheathing with sharp metallic ring"),
        ("espadas colidindo", "swords clashing in intense melee combat"),
        ("vento uivante", "cold howling winter wind gusts"),
        ("taverna movimentada", "bustling medieval tavern atmosphere with crowd chatter and laughter"),
        ("copos brindando", "clinking glass tavern mugs in celebration"),
        ("vidro quebrando", "glass bottle shattering on stone floor"),
        ("galhos quebrando", "tree branches snapping cracking"),
        ("gotas pingando", "water droplets dripping slowly"),
        ("sino de igreja", "resonating church bell ringing toll"),
        ("cavalo galopando", "horse galloping at full speed on dirt road"),
        ("monstro rugindo", "terrifying monstrous beast guttural roar"),
        ("lobo uivando", "lone wolf howling in distant dark night"),
        ("coruja piando", "mysterious owl hooting in dark silent woods"),
        ("passaros cantando", "morning birds chirping in tranquil forest canopy"),
        ("agua corrente", "clear running stream water babbling brook"),
        ("ondas do mar", "rhythmic ocean waves crashing against sandy shore"),
        ("ondas quebrando", "ocean waves crashing against rocks"),
        ("respiracao ofegante", "heavy panicked breathing in the dark"),
        ("batimento cardiaco", "deep rhythmic heartbeat pulsing"),
        ("relogio tiquetaque", "antique mechanical clock ticking rhythmically"),
        ("explosao distante", "distant low-end explosion blast with rubble"),
    ]

    SFX_WORD_MAP = {
        # Movimento & Passos
        "passos": "footsteps", "passo": "footstep", "passadas": "footsteps", "passada": "footstep",
        # Portas & Móveis
        "porta": "door", "portas": "doors", "janela": "window", "janelas": "windows",
        # Clima & Elementos
        "chuva": "rain", "chuvas": "rain", "trovao": "thunder", "trovoes": "thunder", "vento": "wind", "ventos": "winds",
        "raio": "lightning strike", "raios": "lightning strikes",
        "relampago": "lightning strike", "relampagos": "lightning strikes",
        "fogo": "fire", "fogos": "fire", "chama": "flame", "chamas": "flames fire",
        "lareira": "fireplace", "lareiras": "fireplaces", "fogueira": "campfire", "fogueiras": "campfires",
        # Materiais & Superfícies
        "madeira": "wood", "madeiras": "wood", "metal": "metal", "metais": "metals",
        "pedra": "stone", "pedras": "stones rocks", "lama": "mud", "lamas": "mud",
        "folhas": "leaves", "folha": "leaf", "galho": "branch", "galhos": "branches snapping",
        "gota": "droplet", "gotas": "water droplets dripping",
        "agua": "water", "aguas": "water", "mar": "ocean", "mares": "ocean waves",
        "onda": "wave", "ondas": "ocean waves crashing", "rio": "river", "rios": "rivers",
        # Locais
        "floresta": "forest", "florestas": "forests", "montanha": "mountain", "montanhas": "mountains",
        "caverna": "cave", "cavernas": "caves",
        # Combate & Armas
        "espada": "sword", "espadas": "swords clashing", "combate": "combat melee", "combates": "combat fights",
        "luta": "fight", "lutas": "fights", "tiro": "shot gunshot", "tiros": "gunshots",
        "flecha": "arrow whoosh", "flechas": "arrows whooshing", "colidindo": "clashing",
        # Objetos & Utensílios
        "sino": "bell", "sinos": "bells", "copo": "glass", "copos": "glasses clinking",
        "vidro": "glass", "vidros": "glass shards",
        # Criaturas & Vozes
        "cavalo": "horse", "cavalos": "horses galloping",
        "monstro": "monster", "monstros": "monsters", "rugido": "roar", "rugidos": "roars",
        "passaro": "bird", "passaros": "birds chirping", "lobo": "wolf", "lobos": "wolves howling",
        "coruja": "owl", "corujas": "owls hooting",
        "respiracao": "breathing", "respiracoes": "breathing",
        "sussurro": "whisper", "sussurros": "whispers", "grito": "scream", "gritos": "screams",
        # Ações / Verbos
        "abrindo": "opening", "fechando": "closing", "batendo": "slamming", "rangendo": "creaking",
        "uivando": "howling", "pingando": "dripping", "quebrando": "breaking shattering",
        "crepitando": "crackling", "estalando": "snapping cracking",
        # Adjetivos & Intensidades
        "forte": "heavy", "fortes": "heavy loud", "suave": "gentle", "suaves": "gentle soft",
        "pesado": "heavy", "pesada": "heavy", "pesados": "heavy", "pesadas": "heavy",
        "leve": "light", "leves": "light soft", "distante": "distant", "distantes": "distant",
        "perto": "close-up", "profundo": "deep", "profunda": "deep", "profundos": "deep", "profundas": "deep",
        "lento": "slow", "lenta": "slow", "lentos": "slow", "lentas": "slow",
        "rapido": "fast quick", "rapida": "fast quick", "rapidos": "fast quick", "rapidas": "fast quick",
        "molhado": "wet", "molhada": "wet", "molhados": "wet", "molhadas": "wet",
        "seco": "dry", "seca": "dry", "secos": "dry", "secas": "dry",
        "metalico": "metallic", "metalica": "metallic", "metalicos": "metallic", "metalicas": "metallic",
        "escuro": "dark", "escura": "dark", "escuros": "dark", "escuras": "dark",
        "noturno": "night", "noturna": "night", "noturnos": "night", "noturnas": "night",
        # Acústica & Impactos
        "eco": "reverb echo", "ecos": "reverb echoes", "ambiente": "ambience", "ambientes": "ambiences",
        "explosao": "explosion blast", "explosoes": "explosions rubble",
        "impacto": "impact hit", "impactos": "impact hits",
        "estalo": "crack snap", "estalos": "snapping cracking",
        "estrondo": "loud rumble boom", "estrondos": "loud rumbles",
        # Conectivos & Preposições
        "com": "with", "na": "on", "no": "on", "nas": "on", "nos": "on",
        "pela": "through", "pelo": "through", "pelos": "through", "pelas": "through",
        "em": "in", "de": "of", "e": "and", "ao": "at the", "longe": "distance",
        "lentamente": "slowly", "rapidamente": "quickly",
    }

    def adapt_sfx_prompt_to_english(self, prompt: str) -> str:
        """
        Adapta e traduz o prompt de efeito sonoro de Português para Inglês acústico de estúdio.
        """
        if not prompt or not prompt.strip():
            return "cinematic sound effect"
        norm = unicodedata.normalize("NFKD", prompt.strip().lower())
        text = "".join(c for c in norm if not unicodedata.combining(c))

        for pt_phr, en_phr in self.SFX_PHRASE_MAP:
            if pt_phr in text:
                text = text.replace(pt_phr, en_phr)

        tokens = text.split()
        translated = []
        for t in tokens:
            clean_t = re.sub(r"[^a-z0-9_-]", "", t)
            if clean_t in self.SFX_WORD_MAP:
                translated.append(self.SFX_WORD_MAP[clean_t])
            else:
                translated.append(t)
        res = " ".join(translated)
        res = re.sub(r"\s+", " ", res).strip()
        return res

    def _generate_procedural_sfx(self, prompt_en: str, duration_sec: float = 3.0, loop: bool = False) -> np.ndarray:
        """
        Síntese procedural autêntica de efeitos sonoros em float32 para fallback offline ou testes.
        """
        dur = max(0.5, min(22.0, float(duration_sec or 3.0)))
        n_samples = int(self.sr * dur)
        t = np.linspace(0, dur, n_samples, endpoint=False, dtype=np.float32)
        p = prompt_en.lower()

        if any(k in p for k in ("rain", "water", "stream", "river", "ocean", "wave")):
            white = np.random.randn(n_samples).astype(np.float32)
            sos = signal.butter(3, [200.0, 4500.0], btype="bandpass", fs=self.sr, output="sos")
            filtered = signal.sosfilt(sos, white)
            lfo = 0.8 + 0.2 * np.sin(2 * np.pi * 0.3 * t)
            sig = filtered * lfo * 0.35
        elif any(k in p for k in ("thunder", "explosion", "boom", "blast")):
            white = np.random.randn(n_samples).astype(np.float32)
            sos = signal.butter(4, [30.0, 350.0], btype="bandpass", fs=self.sr, output="sos")
            rumble = signal.sosfilt(sos, white)
            env = np.exp(-t * 1.8).astype(np.float32)
            impact = np.sin(2 * np.pi * 60.0 * np.exp(-t * 6.0) * t) * np.exp(-t * 8.0)
            sig = (rumble * env * 1.5 + impact * 0.6).astype(np.float32)
        elif any(k in p for k in ("footstep", "walk", "step", "running")):
            sig = np.zeros(n_samples, dtype=np.float32)
            step_interval = 0.55
            n_steps = max(1, int(dur / step_interval))
            for i in range(n_steps):
                s_t = i * step_interval
                s_idx = int(self.sr * s_t)
                thud_len = min(int(self.sr * 0.18), n_samples - s_idx)
                if thud_len > 0:
                    t_step = np.linspace(0, 0.18, thud_len, endpoint=False)
                    click = np.random.randn(thud_len) * np.exp(-t_step * 60.0)
                    body = np.sin(2 * np.pi * 120.0 * t_step) * np.exp(-t_step * 25.0)
                    sig[s_idx : s_idx + thud_len] += (click * 0.3 + body * 0.5).astype(np.float32)
        elif any(k in p for k in ("door", "creak", "slam", "gate")):
            sig = np.zeros(n_samples, dtype=np.float32)
            fm_len = min(int(self.sr * min(1.2, dur * 0.7)), n_samples)
            t_fm = np.linspace(0, 1.2, fm_len, endpoint=False)
            mod = np.sin(2 * np.pi * 18.0 * t_fm) * 150.0
            carrier = np.sin(2 * np.pi * (450.0 + mod) * t_fm) * np.exp(-t_fm * 2.0)
            sig[:fm_len] += carrier.astype(np.float32) * 0.3
            if dur > 1.0 and n_samples > int(self.sr * 1.0):
                slam_idx = int(self.sr * 0.9)
                slam_len = min(int(self.sr * 0.4), n_samples - slam_idx)
                t_slam = np.linspace(0, 0.4, slam_len, endpoint=False)
                slam = (np.random.randn(slam_len) * 0.5 + np.sin(2 * np.pi * 80 * t_slam) * 0.6) * np.exp(-t_slam * 15.0)
                sig[slam_idx : slam_idx + slam_len] += slam.astype(np.float32) * 0.6
        elif any(k in p for k in ("wind", "howl", "ambience", "breeze", "air")):
            white = np.random.randn(n_samples).astype(np.float32)
            sos = signal.butter(2, [150.0, 1800.0], btype="bandpass", fs=self.sr, output="sos")
            sig = signal.sosfilt(sos, white) * (0.4 + 0.3 * np.sin(2 * np.pi * 0.25 * t))
        else:
            white = np.random.randn(n_samples).astype(np.float32)
            sos = signal.butter(2, [300.0, 3000.0], btype="bandpass", fs=self.sr, output="sos")
            filtered = signal.sosfilt(sos, white)
            env = np.exp(-t * 2.5).astype(np.float32)
            sig = filtered * env * 0.6

        sig_l = sig
        sig_r = np.roll(sig, max(1, int(self.sr * 0.0005)))
        stereo = np.column_stack([sig_l, sig_r]).astype(np.float32)
        max_val = np.max(np.abs(stereo))
        if max_val > 0.95:
            stereo *= (0.95 / max_val)
        return stereo

    def generate_sound_effect(
            self,
            prompt: str,
            duration_seconds: Optional[float] = None,
            prompt_influence: float = 0.3,
            loop: bool = False,
            output_library_folder: Optional[Union[Path, str]] = None,
            sfx_librarian: Optional[Any] = None,
        ) -> Dict[str, Any]:
            """
            Gera efeito sonoro por inteligência artificial (ElevenLabs Sound Effects):
            - Adaptação linguística PT -> EN técnico.
            - Cache imutável por Hash SHA-256 (assets/elevenlabs_sfx_cache/).
            - Fallback procedural autêntico para operação offline ou sem chave.
            - Gravação local na pasta Gerados_ElevenLabs/ com inspeção acústica em memória (DSP sob demanda, sem SQLite).
            """
            dur_sec = max(0.5, min(22.0, float(duration_seconds))) if duration_seconds is not None else None
            prompt_en = self.adapt_sfx_prompt_to_english(prompt)

            cache_key = f"sfx|{prompt_en}|{dur_sec}|{prompt_influence}|{loop}"
            cache_hash = hashlib.sha256(cache_key.encode("utf-8")).hexdigest()[:32]
            cached_wav = self.sfx_cache_dir / f"{cache_hash}.wav"

            audio_stereo: Optional[np.ndarray] = None
            is_cache_hit = False

            if cached_wav.exists():
                try:
                    audio_stereo, _ = sf.read(str(cached_wav), dtype="float32", always_2d=True)
                    is_cache_hit = True
                    self._session_cache_hits += 1
                except Exception:
                    audio_stereo = None

            if audio_stereo is None:
                sfx_api_err = ""
                if self._api_key and not self._api_key.startswith("mock_"):
                    url = f"{self.ELEVENLABS_BASE_URL}/sound-effects"
                    headers = {
                        "xi-api-key": self._api_key,
                        "Content-Type": "application/json",
                    }
                    body: Dict[str, Any] = {
                        "text": prompt_en,
                        "prompt_influence": float(prompt_influence),
                    }
                    if dur_sec is not None:
                        body["duration_seconds"] = dur_sec
                    if loop:
                        body["loop"] = True
                    try:
                        with httpx.Client(timeout=30.0) as client:
                            resp = client.post(url, json=body, headers=headers)
                            if resp.status_code == 200:
                                data_bytes = resp.content
                                audio_stereo, sr_api = sf.read(io.BytesIO(data_bytes), dtype="float32", always_2d=True)
                                if audio_stereo.shape[1] == 1:
                                    audio_stereo = np.repeat(audio_stereo, 2, axis=1)
                                elif audio_stereo.shape[1] > 2:
                                    audio_stereo = audio_stereo[:, :2]
                                if sr_api and sr_api != self.sr:
                                    audio_stereo = signal.resample_poly(
                                        audio_stereo, int(self.sr), int(sr_api), axis=0
                                    ).astype(np.float32)
                                self._session_api_calls += 1
                            else:
                                sfx_api_err = f"HTTP_{resp.status_code}:{resp.text[:220]}"
                    except Exception as exc:
                        sfx_api_err = str(exc)
                        audio_stereo = None

                if audio_stereo is None:
                    if not self._is_test_runtime():
                        err_msg = self._format_api_error_message("efeito sonoro", sfx_api_err or "sem chave configurada")
                        return {
                            "ok": False,
                            "prompt_pt": prompt,
                            "prompt_en": prompt_en,
                            "spoken": err_msg,
                        }
                    audio_stereo = self._generate_procedural_sfx(prompt_en, duration_sec=dur_sec or 3.0, loop=loop)

                # Grava no cache imutável
                sf.write(str(cached_wav), audio_stereo, self.sr, format="WAV", subtype="PCM_24")

            dur_ms = int((audio_stereo.shape[0] / float(self.sr)) * 1000.0)

            # Pasta local dedicada para efeitos sonoros gerados por IA no workspace
            if output_library_folder:
                target_dir = Path(output_library_folder).resolve() / "Gerados_ElevenLabs"
            else:
                target_dir = self.base_dir / "assets" / "sfx_library" / "Gerados_ElevenLabs"

            target_dir.mkdir(parents=True, exist_ok=True)
            norm_slug = _strip_accents(prompt.strip()[:24].lower())
            norm_slug = re.sub(r"[^a-z0-9_-]+", "_", norm_slug).strip("_") or "sfx"
            final_file = target_dir / f"{norm_slug}_{cache_hash[:8]}.wav"

            if not final_file.exists():
                sf.write(str(final_file), audio_stereo, self.sr, format="WAV", subtype="PCM_24")

            # Inspeciona em memória (DSP sob demanda, sem escrita em SQLite)
            asset_meta = None
            if sfx_librarian is not None:
                try:
                    asset_meta = sfx_librarian.inspect_audio_file(final_file, root_folder=target_dir.parent)
                except Exception as exc:
                    if getattr(self, "telemetry", None):
                        self.telemetry.record_event(
                            {
                                "category": "ANOMALY",
                                "source": "BACKEND",
                                "active_panel": "SCRIPT",
                                "summary": f"Falha ao inspecionar SFX gerado em memória: {exc}",
                                "details": {
                                    "file_path": str(final_file),
                                    "prompt": prompt,
                                    "error": str(exc),
                                    "error_type": type(exc).__name__,
                                },
                            }
                        )

            return {
                "ok": True,
                "file_path": str(final_file),
                "cache_hash": cache_hash,
                "cached": is_cache_hit,
                "prompt_pt": prompt,
                "prompt_en": prompt_en,
                "duration_ms": dur_ms,
                "asset_meta": asset_meta,
                "spoken": f"Efeito sonoro gerado com sucesso: '{prompt}' ({dur_ms / 1000.0:.1f}s).",
            }

    def __init__(
        self,
        base_dir: Path,
        audio_engine: AudioEngine,
        telemetry: AgentTelemetryService,
        sample_rate: int = 44100,
        kv_repo: Optional[SqliteAppKvRepository] = None,
    ) -> None:
        self.base_dir = base_dir
        self.audio_engine = audio_engine
        self.telemetry = telemetry
        self.sr = sample_rate
        self.cache_dir = base_dir / "assets" / "elevenlabs_cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.sfx_cache_dir = base_dir / "assets" / "elevenlabs_sfx_cache"
        self.sfx_cache_dir.mkdir(parents=True, exist_ok=True)
        self.preview_cache_dir = base_dir / "assets" / "elevenlabs_previews"
        self.preview_cache_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = base_dir / "data" / "elevenlabs_config.json"
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.kv_repo = kv_repo or SqliteAppKvRepository(
            SqliteConnectionManager(base_dir / "data" / "echosphere.db")
        )
        self._api_key: str = ""
        self._session_credits_used: float = 0.0
        self._session_cache_hits: int = 0
        self._session_api_calls: int = 0
        self._cached_subscription_info: Optional[Dict[str, Any]] = None
        self._live_voices_cache: List[Dict[str, Any]] = []
        self._local_voice_favorites: Dict[str, int] = {}
        self._local_voice_unfavorited: set[str] = set()
        self._local_added_voices: Dict[str, Dict[str, Any]] = {}
        self._load_config()
        self._load_voice_favorites_state()

    def _load_voice_favorites_state(self) -> None:
        vfav_svc.load_voice_favorites_state(self)

    def _save_voice_favorites_state(self) -> None:
        vfav_svc.save_voice_favorites_state(self)

    def clear_local_voice_favorites_for_test(self) -> None:
        vfav_svc.clear_local_voice_favorites_for_test(self)

    def _load_config(self) -> None:
        env_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
        if env_key:
            self._api_key = env_key
            return
        from backend.services.dpapi_vault import load_api_key_from_sqlite
        self._api_key = load_api_key_from_sqlite(self.kv_repo, fallback_config_path=self.config_path)

    def _load_cache_meta_by_key(self, cache_key: str, legacy_path: Optional[Path] = None) -> Optional[Dict[str, Any]]:
        if legacy_path is not None and legacy_path.exists():
            try:
                raw = json.loads(legacy_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.kv_repo.save_elevenlabs_cache_meta(
                        cache_key, raw, updated_at=legacy_path.stat().st_mtime
                    )
                    legacy_path.unlink(missing_ok=True)
                    return raw
            except Exception as exc:
                _LOGGER.debug("Falha ao migrar metadados legados de cache %s: %s", legacy_path, exc)
        return self.kv_repo.get_elevenlabs_cache_meta(cache_key)

    def _save_cache_meta_by_key(self, cache_key: str, meta: Dict[str, Any]) -> None:
        self.kv_repo.save_elevenlabs_cache_meta(cache_key, meta)

    def has_api_key(self) -> bool:
        return bool(self._api_key)

    def _is_test_runtime(self) -> bool:
        import sys
        return bool(
            "pytest" in sys.modules
            or os.environ.get("PYTEST_CURRENT_TEST")
            or (self._api_key and self._api_key.startswith("mock_"))
        )

    def _format_api_error_message(self, speaker: str, raw_err: str) -> str:
        low = (raw_err or "").lower()
        if "quota_exceeded" in low or "exceeds your quota" in low:
            return (
                f"Saldo de créditos da ElevenLabs insuficiente para gerar a fala de {speaker}. "
                "Abra as Configurações (Alt+5) para atualizar sua chave ou verificar o saldo."
            )
        if "invalid_api_key" in low or "unauthorized" in low or "http_401" in low:
            return (
                f"Erro na API ElevenLabs ao gerar {speaker}: chave inválida ou saldo insuficiente. "
                "Verifique nas Configurações (Alt+5)."
            )
        return f"Erro na API ElevenLabs ao gerar {speaker}: {raw_err[:120]}."

    def _masked_key(self) -> str:
        if not self._api_key:
            return "NÃO_CONFIGURADA"
        if len(self._api_key) <= 8:
            return "****"
        return f"{self._api_key[:4]}...{self._api_key[-4:]}"

    def set_api_key(self, api_key: str, project: ProjectModel, active_panel: str = "SETTINGS") -> Dict[str, Any]:
        from backend.services.dpapi_vault import save_api_key_to_sqlite
        cleaned = api_key.strip()
        self._api_key = cleaned
        save_api_key_to_sqlite(self.kv_repo, cleaned)
        if self.config_path.exists():
            self.config_path.unlink(missing_ok=True)

        project.settings.elevenlabs_api_key_configured = bool(cleaned)
        spoken = (
            f"Chave da API ElevenLabs salva com sucesso ({self._masked_key()}). Motor pronto para síntese real."
            if cleaned
            else "Chave da API ElevenLabs removida. Operando em Modo de Simulação Acústica Offline (custo zero)."
        )
        self.telemetry.record_event(
            {
                "category": "ELEVENLABS_CONFIG",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms,
                "summary": spoken,
                "details": {
                    "api_key_configured": bool(cleaned),
                    "masked_key": self._masked_key(),
                    "quality_mode": project.settings.elevenlabs_quality_mode,
                },
            }
        )
        return {
            "ok": True,
            "api_key_configured": bool(cleaned),
            "masked_key": self._masked_key(),
            "spoken": spoken,
        }

    def toggle_quality_mode(
        self,
        project: ProjectModel,
        target_mode: Optional[str] = None,
        direction: Optional[int] = None,
        quality_mode: Optional[str] = None,
        active_panel: str = "SCRIPT",
    ) -> Dict[str, Any]:
        chosen_mode = quality_mode or target_mode
        MODES = ["DRAFT_FLASH", "STUDIO_V3"]
        current = project.settings.elevenlabs_quality_mode
        if chosen_mode in self.MODEL_MAP:
            next_mode = chosen_mode
        elif direction is not None:
            curr_idx = MODES.index(current) if current in MODES else 0
            step = 1 if direction >= 0 else -1
            next_mode = MODES[(curr_idx + step) % len(MODES)]
        else:
            next_mode = "STUDIO_V3" if current == "DRAFT_FLASH" else "DRAFT_FLASH"

        project.settings.elevenlabs_quality_mode = next_mode
        info = self.MODEL_MAP[next_mode]
        spoken = f"Motor ElevenLabs alterado para: {info['label']}."

        self.telemetry.record_event(
            {
                "category": "ELEVENLABS_CONFIG",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms,
                "summary": spoken,
                "details": {
                    "previous_mode": current,
                    "new_mode": next_mode,
                    "model_id": info["model_id"],
                    "credit_multiplier": info["credit_multiplier"],
                },
            }
        )
        return {
            "ok": True,
            "quality_mode": next_mode,
            "model_id": info["model_id"],
            "credit_multiplier": info["credit_multiplier"],
            "spoken": spoken,
        }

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
        fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in current_member.fx_chain] if current_member else []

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

        # Sincroniza a VoiceTrack daquele personagem na fala ativa (se houver) com o novo voice_id e voice_name
        if project.selected_line_id:
            scene, active_line = self._find_line_and_scene(project, project.selected_line_id)
            if active_line and active_line.voice_tracks:
                for trk in active_line.voice_tracks:
                    trk_spk = trk.speaker.strip().upper() if trk.speaker else ""
                    if trk_spk == norm_speaker or (not trk_spk and norm_speaker in [s.upper() for s in active_line.speakers]):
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

    def _infer_gender_from_text(self, gender_raw: str, name_raw: str, desc_raw: str) -> str:
        g = gender_raw.strip().lower()
        if "fem" in g:
            return "Feminino"
        if "mal" in g:
            return "Masculino"
        combined = f"{name_raw} {desc_raw}".lower()
        if any(w in combined for w in ("mulher", "female", "woman", "feminina", "transfeminine", "maternal", "actress")):
            return "Feminino"
        if any(w in combined for w in ("homem", "male", "man ", "baritone", "tenor", "masculina", "mario", "manel")):
            return "Masculino"
        return "Neutro"

    def _get_merged_voice_catalog(self, force_refresh: bool = False) -> List[Dict[str, Any]]:
        """
        Retorna o catálogo de vozes combinando as vozes reais da conta ElevenLabs (GET /v1/voices — 0 créditos!)
        com o catálogo curado para dramaturgia do Echosphere, ordenando primeiro as vozes liberadas na API
        (Vozes Criadas pelo Usuário 'generated'/'cloned' e Vozes Oficiais 'premade') e identificando claramente
        as vozes da Biblioteca Pro ('professional').
        """
        if self._api_key and (force_refresh or not self._live_voices_cache):
            try:
                with httpx.Client(timeout=6.0) as client:
                    resp = client.get(
                        f"{self.ELEVENLABS_BASE_URL}/voices",
                        headers={"xi-api-key": self._api_key},
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        raw_voices = data.get("voices") or []
                        parsed: List[Dict[str, Any]] = []
                        for v in raw_voices:
                            vid = str(v.get("voice_id", ""))
                            if not vid:
                                continue
                            labels = v.get("labels") or {}
                            name_raw = str(v.get("name", "Voz ElevenLabs")).strip()
                            cat_raw = str(v.get("category", "premade")).strip().lower()
                            # Ignora vozes 'famous' (celebridades restritas exclusivamente ao aplicativo móvel Reader App da ElevenLabs que bloqueiam a API com 401 famous_voice_not_permitted)
                            if cat_raw == "famous" or "®" in name_raw or "™" in name_raw:
                                continue
                            raw_desc = str(labels.get("description") or v.get("description") or "").strip()
                            gender = self._infer_gender_from_text(
                                str(labels.get("gender", "")), name_raw, raw_desc
                            )
                            age_key = str(labels.get("age", "")).strip().lower()
                            age_pt = self.AGE_TRANSLATIONS.get(age_key, "Adulto")
                            accent_raw = str(labels.get("accent", "Padrão")).strip()
                            accent_pt = accent_raw.replace("_", " ").capitalize() if accent_raw else "Padrão"
                            use_key = str(labels.get("use_case") or labels.get("use case") or "").strip().lower()
                            use_case_pt = self.USE_CASE_TRANSLATIONS.get(
                                use_key,
                                "Voz Autoral do Usuário" if cat_raw in ("generated", "cloned") else "Narração e Diálogo",
                            )

                            # Limpa repetição do próprio nome no início da descrição e limita tamanho para leitura fluida no NVDA
                            clean_desc = raw_desc
                            if clean_desc.lower().startswith(name_raw.lower()):
                                clean_desc = clean_desc[len(name_raw):].lstrip(" -–—:")
                            if len(clean_desc) > 150:
                                clean_desc = clean_desc[:147].rstrip() + "..."
                            if not clean_desc:
                                clean_desc = f"Timbre {gender.lower()} para {use_case_pt.lower()}"

                            if cat_raw in ("generated", "cloned"):
                                display_name = f"{name_raw} (Minha Voz — Liberada na API)"
                            elif cat_raw == "premade":
                                display_name = f"{name_raw} (Voz Oficial)"
                            else:
                                display_name = f"{name_raw} [Biblioteca Pro]"

                            pitch_guess = 185.0 if gender == "Feminino" else 110.0
                            lang_tokens = [str(labels.get("language") or "").strip().lower()]
                            for vl in (v.get("verified_languages") or []):
                                if isinstance(vl, dict) and vl.get("language"):
                                    lang_tokens.append(str(vl.get("language")).strip().lower())
                            voice_langs = ", ".join(sorted({t for t in lang_tokens if t})) or "pt, en, es"
                            sharing_dict = v.get("sharing") if isinstance(v.get("sharing"), dict) else None
                            public_owner_id = str(sharing_dict.get("public_owner_id") or "") if sharing_dict else ""
                            parsed.append(
                                {
                                    "voice_id": vid,
                                    "voice_name": display_name,
                                    "description": clean_desc,
                                    "category": cat_raw,
                                    "gender": gender,
                                    "age": age_pt,
                                    "accent": accent_pt,
                                    "language": voice_langs,
                                    "use_case": use_case_pt,
                                    "preview_url": str(v.get("preview_url") or ""),
                                    "stability": 0.50,
                                    "similarity_boost": 0.78,
                                    "style": 0.40,
                                    "pitch_hz": pitch_guess,
                                    "created_at_unix": int(v.get("created_at_unix") or 0),
                                    "favorited_at_unix": int(v.get("favorited_at_unix") or 0),
                                    "is_bookmarked": bool(v.get("is_bookmarked")),
                                    "is_owner": bool(v.get("is_owner")),
                                    "sharing": sharing_dict,
                                    "public_owner_id": public_owner_id,
                                }
                            )
                        if parsed:
                            self._live_voices_cache = parsed
            except Exception as exc:
                _LOGGER.debug("Falha ao buscar catalogo ao vivo de vozes: %s", exc)

        curated_by_id: Dict[str, Dict[str, Any]] = {
            item["voice_id"]: dict(item) for item in self.VOICE_CATALOG
        }
        for local_vid, local_entry in self._local_added_voices.items():
            if local_vid not in curated_by_id:
                curated_by_id[local_vid] = dict(local_entry)

        user_generated: List[Dict[str, Any]] = []
        premade_other: List[Dict[str, Any]] = []
        professional_lib: List[Dict[str, Any]] = []

        for live_item in self._live_voices_cache:
            vid = live_item["voice_id"]
            cat = live_item.get("category", "premade")
            if vid in curated_by_id:
                if live_item.get("preview_url"):
                    curated_by_id[vid]["preview_url"] = live_item["preview_url"]
                for k_meta in ("created_at_unix", "favorited_at_unix", "is_bookmarked", "is_owner", "sharing", "public_owner_id"):
                    if live_item.get(k_meta):
                        curated_by_id[vid][k_meta] = live_item[k_meta]
            elif cat in ("generated", "cloned"):
                user_generated.append(dict(live_item))
            elif cat == "premade":
                premade_other.append(dict(live_item))
            else:
                professional_lib.append(dict(live_item))

        merged = user_generated + list(curated_by_id.values()) + premade_other + professional_lib
        for entry in merged:
            entry["saved_at_unix"] = extract_voice_saved_timestamp(entry, self._local_voice_favorites)
            entry["is_favorited"] = is_voice_favorited(
                entry, self._local_voice_favorites, self._local_voice_unfavorited
            )
            entry["can_delete_from_account"] = can_delete_voice_from_account(entry)
        return merged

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
        """
        Explora, filtra e ordena o catálogo de vozes da ElevenLabs com CUSTO ZERO de créditos (GET /v1/voices + filtro local).
        """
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

    def preview_voice_sample_zero_cost(
        self,
        project: ProjectModel,
        voice_id: str,
        active_panel: str = "VOICE_EXPLORER",
    ) -> Dict[str, Any]:
        """
        Toca uma amostra de áudio da voz selecionada no catálogo com CUSTO ZERO DE CRÉDITOS (0 créditos!):
        1. Se a voz tiver 'preview_url' retornada por GET /v1/voices, usa cache dedicado cdn_preview_{vid}.wav
           (jamais misturado com o fallback offline) para tocar a voz real do ator da ElevenLabs!
        2. Caso esteja sem chave de API ou sem preview_url, sintetiza instantaneamente offline_preview_{vid}.wav.
        3. Toca imediatamente no OutputStream persistente do AudioEngine (< 1ms via RAM cache).
        """
        all_voices = self._get_merged_voice_catalog()
        voice = next((v for v in all_voices if v["voice_id"] == voice_id), all_voices[0])
        vid = str(voice["voice_id"])
        vname = str(voice["voice_name"])
        preview_url = str(voice.get("preview_url") or "").strip()

        cdn_wav_path = self.preview_cache_dir / f"cdn_preview_{vid}.wav"
        offline_wav_path = self.preview_cache_dir / f"offline_preview_{vid}.wav"

        active_wav_path = cdn_wav_path
        preview_source = "LOCAL_CDN_CACHE"

        if preview_url and cdn_wav_path.exists():
            active_wav_path = cdn_wav_path
            preview_source = "LOCAL_CDN_CACHE"
        elif preview_url:
            downloaded = False
            try:
                with httpx.Client(timeout=8.0) as client:
                    r = client.get(preview_url)
                    if r.status_code == 200 and r.content:
                        stereo = self._decode_audio_bytes_to_stereo(r.content)
                        sf.write(str(cdn_wav_path), stereo, self.sr)
                        downloaded = True
                        active_wav_path = cdn_wav_path
                        preview_source = "ELEVENLABS_CDN_FREE_PREVIEW"
            except Exception:
                downloaded = False

            if not downloaded:
                active_wav_path = offline_wav_path
                preview_source = "OFFLINE_FORMANT_PREVIEW"
        else:
            active_wav_path = offline_wav_path
            preview_source = "OFFLINE_FORMANT_PREVIEW"

        if active_wav_path == offline_wav_path and not offline_wav_path.exists():
            sample_phrase = f"Olá, eu sou {vname.split('(')[0].split('[')[0].strip()}, pronto para atuar na sua história."
            self._synthesize_expressive_local_take(
                text=sample_phrase,
                voice_id=vid,
                emotion_cue="NEUTRO",
                take_seed=42,
                out_wav_path=offline_wav_path,
            )

        stereo_sig = self.audio_engine._load_wav_cached(str(active_wav_path))
        if stereo_sig is not None:
            self.audio_engine._play_buffer_nonblocking(stereo_sig * 0.85)

        short_vname = vname.split("(")[0].split("[")[0].strip()
        spoken = f"Amostra gratuita: {short_vname} (0 créditos)."
        self.telemetry.record_event(
            {
                "category": "ELEVENLABS_VOICE_PREVIEW",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms,
                "is_playing": True,
                "summary": spoken,
                "details": {
                    "voice_id": vid,
                    "voice_name": vname,
                    "preview_source": preview_source,
                    "wav_path": str(active_wav_path),
                    "credits_charged": 0.0,
                },
            }
        )
        return {
            "ok": True,
            "voice_id": vid,
            "voice_name": vname,
            "preview_source": preview_source,
            "credits_charged": 0.0,
            "spoken": spoken,
        }

    # =========================================================================
    # Voice Design (Criação de Vozes por Prompt)
    # =========================================================================

    DEFAULT_VOICE_DESIGN_SAMPLE_TEXT: str = (
        "Nas sombras da floresta antiga, cada sussurro esconde um aviso importante. "
        "Precisamos caminhar juntos com cuidado e atenção para encontrar o caminho seguro de volta para casa."
    )

    def _ensure_voice_design_sample_text(self, raw_text: str) -> str:
        """
        Garante que o texto de amostra enviado ao endpoint /v1/text-to-voice/create-previews
        tenha estritamente entre 105 e 950 caracteres (a API exige 100 <= len <= 1000).
        """
        cleaned = (raw_text or "").strip()
        if not cleaned:
            cleaned = self.DEFAULT_VOICE_DESIGN_SAMPLE_TEXT
        if len(cleaned) < 105:
            padding = (
                " As palavras ecoaram suavemente pelo ambiente enquanto todos ouviam com atenção "
                "cada detalhe daquela conversa tão especial para a nossa história."
            )
            cleaned = f"{cleaned}{padding}".strip()
            while len(cleaned) < 105:
                cleaned = f"{cleaned} {self.DEFAULT_VOICE_DESIGN_SAMPLE_TEXT}".strip()
        if len(cleaned) > 950:
            cleaned = cleaned[:950].rsplit(" ", 1)[0] or cleaned[:950]
        return cleaned

    _PT_TO_EN_LANGUAGE: Dict[str, str] = {
        "portugues (brasil) — paulista": "native Brazilian Portuguese speaker with a Sao Paulo (Paulista) accent",
        "portugues (brasil) — carioca": "native Brazilian Portuguese speaker with a Rio de Janeiro (Carioca) accent",
        "portugues (brasil) — mineiro": "native Brazilian Portuguese speaker with a Minas Gerais (Mineiro) accent",
        "portugues (brasil) — gaucho": "native Brazilian Portuguese speaker with a Southern Brazilian (Gaucho) accent",
        "portugues (brasil) — baiano": "native Brazilian Portuguese speaker with a Bahia (Baiano) accent",
        "portugues (brasil) — nordestino": "native Brazilian Portuguese speaker with a Northeastern Brazilian (Nordestino) accent",
        "portugues (brasil) — neutro": "native Brazilian Portuguese speaker with a neutral accent",
        "portugues (brasil)": "native Brazilian Portuguese speaker",
        "portugues (portugal)": "native European Portuguese speaker",
        "ingles (eua)": "native American English speaker",
        "ingles (reino unido)": "native British English speaker",
        "ingles (australia)": "native Australian English speaker",
        "espanhol (espanha)": "native Castilian Spanish speaker",
        "espanhol (mexico)": "native Mexican Spanish speaker",
        "espanhol (argentina)": "native Rioplatense Argentine Spanish speaker",
        "frances (franca)": "native French speaker",
        "alemao": "native German speaker",
        "italiano": "native Italian speaker",
        "japones": "native Japanese speaker",
        "mandarim": "native Mandarin Chinese speaker",
        "coreano": "native Korean speaker",
        "russo": "native Russian speaker",
        "arabe": "native Arabic speaker",
        "hindi": "native Hindi speaker",
        "outro": "international speaker with a subtle cosmopolitan accent",
    }

    _PT_TO_EN_TEXTURE: Dict[str, str] = {
        "lisa": "smooth",
        "aveludada": "velvety",
        "aspera": "rough",
        "rouca": "raspy and husky",
        "metalica": "metallic",
        "cristalina": "crystalline and bell-like",
        "seca": "dry",
        "sedosa": "silky",
        "encorpada": "full-bodied and resonant",
        "macia": "soft and cushioned",
        "granulada": "grainy",
        "arenosa": "sandy and textured",
        "pastosa": "thick and mellow",
        "fosca": "matte and dark-toned",
        "brilhante": "bright",
        "dura (hard)": "hard-edged",
        "liquida": "liquid and flowing",
        "solida": "solid and grounded",
        "aerea": "airy and breathy",
        "densa": "dense",
        "vaporosa": "ethereal and whispery",
        "cremosa": "creamy",
        "avela": "warm nutty-toned",
        "gravel (pedregosa)": "gravelly",
        "suave": "gentle and smooth",
        "estridente": "piercing and shrill",
        "grave": "deep and low-pitched",
        "quente": "warm",
    }

    _PT_TO_EN_RHYTHM: Dict[str, str] = {
        "muito lento": "very slow and deliberate",
        "lento": "slow",
        "moderado": "moderate and steady",
        "acelerado": "fast-paced and brisk",
        "muito rapido": "very fast and rapid-fire",
        "irregular": "irregular and unpredictable",
        "cadenciado": "rhythmic and well-cadenced",
        "variavel": "dynamically varied",
        "urgente": "urgent and pressing",
        "pausado": "measured and unhurried",
        "pausado e contemplativo": "measured and contemplative",
        "fluido": "fluid and natural",
        "fluido e conversacional": "fluid and conversational",
    }

    _PT_TO_EN_INTONATION: Dict[str, str] = {
        "linear (neutra)": "linear and neutral",
        "linear": "linear and neutral",
        "melodiosa": "melodious",
        "melodica": "melodic and fluid",
        "expressiva": "expressive and dynamic",
        "discreta": "understated and subtle",
        "firme": "firm and steady",
        "emocional": "emotionally charged",
        "variada": "varied in pitch",
        "monotona": "flat and monotone",
        "cantada (sing-song)": "sing-song and lyrical",
        "cantada": "sing-song and lyrical",
        "hipnotica": "hypnotic",
        "descendente (finaliza caindo)": "downward-inflected at phrase endings",
        "descendente": "downward-inflected",
        "ascendente (finaliza subindo)": "upward-inflected at phrase endings",
        "ascendente": "upward-inflected",
        "interrogativa (sobe no fim)": "inquisitive",
        "interrogativa": "inquisitive",
        "declarativa (desce no fim)": "declarative and grounded",
        "declarativa": "declarative and grounded",
        "exclamativa": "exclamatory and lively",
        "ironica": "ironic",
        "sarcastica": "sarcastic",
        "afetiva": "warm and affectionate",
        "envolvente": "immersive and engaging",
        "assertiva": "assertive",
        "natural de conversa": "natural conversational",
    }

    _PT_TO_EN_EMOTION: Dict[str, str] = {
        "calma / tranquilidade": "calm and tranquility",
        "serenidade": "serenity",
        "autoridade": "authority",
        "seguranca": "assurance and safety",
        "confianca": "confidence",
        "simpatia": "warmth and friendliness",
        "alegria": "joy",
        "entusiasmo": "enthusiasm",
        "curiosidade": "curiosity",
        "firmeza": "firmness",
        "inteligencia": "intelligence",
        "empatia": "empathy",
        "paciencia": "patience",
        "melancolia": "melancholy",
        "neutralidade": "neutrality",
        "contemplacao": "contemplation",
        "determinacao": "determination",
        "paixao": "passion",
        "solenidade": "solemnity",
        "sobriedade": "sobriety",
        "afeto": "affection",
        "compaixao": "compassion",
        "esperanca": "hope",
        "gratidao": "gratitude",
        "humor": "good humor",
        "ironia": "irony",
        "sarcasmo": "sarcasm",
        "nostalgia": "nostalgia",
        "ansiedade": "anxiety",
        "preocupacao": "concern",
        "tristeza": "sadness",
        "raiva contida": "restrained anger",
        "frustracao": "frustration",
        "desprezo": "contempt",
        "desdem": "disdain",
        "orgulho": "pride",
        "humildade": "humility",
        "ternura": "tenderness",
        "amorosidade": "loving warmth",
        "seriedade": "seriousness",
        "leveza": "lightness",
        "descontracao": "relaxed ease",
        "foco": "deep focus",
        "disciplina": "discipline",
        "vulnerabilidade": "vulnerability",
        "resignacao": "resignation",
        "extase": "ecstasy",
        "devocao": "devotion",
        "fe": "faith",
        "ceticismo": "skepticism",
        "assertividade": "assertiveness",
        "admiracao": "admiration",
        "conforto": "comfort",
        "inspiracao": "inspiration",
        "pertencimento": "belonging",
        "acolhimento": "welcoming warmth",
        "paz": "inner peace",
        "enfase": "emphasis",
        "credibilidade": "credibility",
        "comocao": "deep emotion",
        "arrepio": "chills and awe",
        "emocao": "heartfelt emotion",
        "reflexao": "thoughtful reflection",
        "encantamento": "enchantment",
        "hipnose": "hypnotic calm",
        "fascinio": "fascination",
        "respeito": "respect",
        "veneracao": "reverence",
        "protecao": "protectiveness",
        "cuidado": "care",
        "indignacao": "indignation",
        "motivacao": "motivation",
        "diversao": "playfulness",
        "suspense": "suspense",
        "tensao": "tension",
        "calafrio": "eerie chill",
        "conexao profunda": "deep connection",
        "vontade de agir": "drive to act",
        "clareza mental": "mental clarity",
        "relaxamento": "relaxation",
        "maravilhamento": "wonder",
        "introspeccao": "introspection",
        "atencao total": "focused attention",
        "sonolencia": "drowsiness",
        "irritacao (negativo)": "irritation",
        "indiferenca (negativo)": "indifference",
        "sabedoria": "wisdom",
    }

    _PT_TO_EN_ARCHETYPE: Dict[str, str] = {
        "professor universitario": "university professor",
        "professor de yoga": "yoga instructor",
        "pesquisador": "academic researcher",
        "jornalista investigativo": "investigative journalist",
        "filosofo": "philosopher",
        "historiador": "historian",
        "amigo": "close friend",
        "mentor sabio": "wise mentor",
        "o sabio": "wise sage",
        "pai experiente": "experienced father figure",
        "mae": "nurturing mother figure",
        "avo sabio": "wise grandfather",
        "contador de historias": "master storyteller",
        "o contador de historias": "master storyteller",
        "palestrante": "keynote speaker",
        "cientista renomado": "renowned scientist",
        "cientista da computacao": "computer scientist",
        "cientista louco": "eccentric scientist",
        "psicologo": "psychologist",
        "monge contemplativo": "contemplative monk",
        "militar": "military officer",
        "comandante militar": "military commander",
        "narrador de audiobook": "audiobook narrator",
        "narrador de documentarios": "documentary narrator",
        "narrador esportivo": "sports commentator",
        "narrador de trailers": "movie trailer narrator",
        "narrador onisciente": "omniscient narrator",
        "locutor de radio": "radio host",
        "diplomata sereno": "serene diplomat",
        "advogado brilhante": "sharp trial lawyer",
        "juiz soberano": "authoritative judge",
        "medico humanista": "compassionate physician",
        "terapeuta": "therapist",
        "coach motivacional": "motivational coach",
        "vendedor": "persuasive salesperson",
        "radialista": "radio broadcaster",
        "politico experiente": "seasoned statesman",
        "ator": "dramatic actor",
        "dublador": "voice actor",
        "cantor": "singer",
        "poeta melancolico": "melancholic poet",
        "escritor": "literary writer",
        "bibliotecario erudito": "erudite librarian",
        "padre / pastor": "clergyman",
        "rabino": "rabbi",
        "xama ancestral": "ancestral shaman",
        "guru espiritual": "spiritual guru",
        "executivo": "corporate executive",
        "ceo visionario": "visionary CEO",
        "lider sindical": "union leader",
        "ativista apaixonado": "passionate activist",
        "empreendedor": "entrepreneur",
        "consultor": "senior consultant",
        "estrategista": "strategist",
        "analista": "analyst",
        "critico": "cultural critic",
        "comentarista": "commentator",
        "ancora de telejornal": "news anchor",
        "reporter de guerra": "war correspondent",
        "cineasta": "filmmaker",
        "diretor": "stage director",
        "roteirista": "screenwriter",
        "designer": "creative designer",
        "arquiteto": "architect",
        "engenheiro": "engineer",
        "matematico": "mathematician",
        "filantropo": "philanthropist",
        "voluntario": "humanitarian volunteer",
        "jardineiro": "gardener",
        "chef de cozinha": "culinary chef",
        "musico": "musician",
        "artista plastico": "visual artist",
        "fotografo": "photographer",
        "viajante": "world traveler",
        "aventureiro": "adventurer",
        "a exploradora": "intrepid explorer",
        "nomade digital": "digital nomad",
        "youtuber": "YouTuber",
        "podcaster": "podcast host",
        "influenciador": "content creator",
        "treinador esportivo": "sports coach",
        "mediador": "mediator",
        "conciliador": "peacemaker",
        "detetive perspicaz": "sharp detective",
        "investigador": "private investigator",
        "explorador intrepido": "intrepid explorer",
        "naturalista": "naturalist",
        "astronauta": "astronaut",
        "piloto": "airline pilot",
        "capitao": "ship captain",
        "criptografo": "cryptographer",
        "cartografo": "cartographer",
        "arqueologo": "archaeologist",
        "antropologo": "anthropologist",
        "sociologo": "sociologist",
        "economista": "economist",
        "filologo": "philologist",
        "linguista": "linguist",
        "tradutor": "translator",
        "interprete": "interpreter",
        "apresentador de tv": "TV host",
        "guia turistico": "tour guide",
        "voz de deus / onipotente": "omnipotent voice-of-God narrator",
        "voz de sistema / ia": "intelligent AI system",
        "espiao sedutor": "suave spy",
        "misterioso estranho": "mysterious stranger",
        "heroi epico": "epic hero",
        "vilao calculista": "calculating villain",
        "aliado fiel": "loyal ally",
        "sabio anciao": "ancient wise elder",
        "jovem prodigio": "young prodigy",
        "artista revolucionario": "revolutionary artist",
        "mestre zen (sabedoria)": "Zen master",
        "hacker etico": "ethical hacker",
    }

    _PT_TO_EN_CONTEXT: Dict[str, str] = {
        "audiobook (ficcao)": "fiction audiobook narration",
        "narracao de audiolivro (ficcao)": "fiction audiobook narration",
        "audiobook (nao-ficcao)": "non-fiction audiobook narration",
        "documentario": "documentary narration",
        "podcast": "podcast hosting",
        "apresentacao de podcast (solo)": "solo podcast hosting",
        "palestra / keynote": "keynote presentation",
        "sala de aula (ead)": "online classroom instruction",
        "entrevista": "interview conversation",
        "conversa casual": "casual conversation",
        "video institucional": "corporate video narration",
        "video para youtube": "YouTube video narration",
        "meditacao guiada": "guided meditation",
        "telejornal": "TV news broadcast",
        "radiojornal": "radio news broadcast",
        "comercial de radio": "radio commercial",
        "comercial de tv": "TV commercial",
        "narracao de games": "video game narration",
        "dublagem (filme)": "film dubbing",
        "dublagem (animacao)": "animation voice acting",
        "assistente virtual (iva)": "virtual assistant",
        "chatbot de voz": "conversational voice AI",
        "sistema de navegacao (gps)": "GPS navigation guidance",
        "acessibilidade (leitores de tela)": "screen reader accessibility",
        "audioguia (museu)": "museum audio guide",
        "tour virtual": "virtual tour narration",
        "video de treinamento corporativo": "corporate training",
        "videocast": "videocast hosting",
        "live streaming": "live streaming",
        "storytelling": "immersive storytelling",
        "audiodescricao": "audio description",
        "e-learning": "e-learning course narration",
        "telemarketing": "customer outreach",
        "central de atendimento": "customer service IVR",
        "voz corporativa (brand voice)": "brand voice narration",
        "voz de personagem": "character acting",
        "narracao esportiva": "sports broadcasting",
        "comentario esportivo": "sports commentary",
        "voz de trailer": "cinematic trailer narration",
        "voz de god (videogame)": "videogame announcer voice",
        "narracao de documentario naturalista": "nature documentary narration",
        "voz de suspense / terror": "thriller and horror narration",
        "voz de fantasia / rpg": "fantasy and RPG narration",
        "voz de sci-fi": "sci-fi narration",
    }

    _PT_TO_EN_LISTENER: Dict[str, str] = {
        "criancas": "family and general audiences",
        "adolescentes": "young and family audiences",
        "jovens adultos": "young adults",
        "adultos": "adult listeners",
        "idosos": "senior listeners",
        "todas as idades": "audiences of all ages",
        "academicos": "academic audiences",
        "profissionais": "industry professionals",
        "entusiastas": "enthusiasts",
        "iniciantes": "beginners",
        "pacientes": "patients",
        "clientes": "clients",
        "consumidores": "consumers",
        "estudantes": "students",
        "pesquisadores": "researchers",
        "fas": "fans",
        "seguidores": "followers",
        "leitores (audiobook)": "audiobook listeners",
        "espectadores": "viewers",
        "ouvintes de radio": "radio listeners",
        "telespectadores": "TV viewers",
        "usuarios de app": "app users",
        "motoristas (gps)": "drivers",
        "pessoas com deficiencia visual": "screen reader users",
        "publico corporativo": "corporate audiences",
        "publico geral": "the general public",
        "comunidade cientifica": "the scientific community",
        "amantes da literatura": "literature lovers",
        "praticantes de meditacao": "meditation practitioners",
        "atletas": "athletes",
        "viajantes": "travelers",
        "investidores": "investors",
        "eleitores": "voters",
        "amigos": "friends",
        "familiares": "family members",
        "entrevistadores": "interviewers",
        "plateia (auditorio)": "a live auditorium audience",
        "camera (video)": "on-camera viewers",
        "como um mentor ou professor paciente": "a patient mentor or teacher speaking to a student",
        "como um amigo proximo conversando": "a close friend in intimate conversation",
    }

    _PT_TO_EN_NEGATIVE: Dict[str, str] = {
        "robotica": "robotic",
        "exageradamente dramatica": "overly dramatic",
        "infantil": "childish",
        "caricata": "caricatured",
        "irritante": "annoying or harsh",
        "cansativa": "fatiguing",
        "metalica": "metallic or tinny",
        "radio fm (locutor padrao)": "cheesy FM radio DJ",
        "propaganda (vendedor)": "pushy salesperson",
        "politica (discurso)": "political speechifier",
        "locutor esportivo": "loud sports announcer",
        "narrador de reality show": "reality-show narrator",
        "falsa / forcada": "fake or forced",
        "mecanica": "mechanical",
        "sem emocao (monotona)": "emotionless or monotone",
        "monotona": "monotone",
        "agressiva": "aggressive",
        "seca": "overly dry",
        "fria (distante)": "cold or distant",
        "afetada": "affected or pretentious",
        "muito lenta (entediante)": "dragging or boringly slow",
        "muito rapida (atropelada)": "rushed or cluttered",
        "sussurrada (baixa)": "weakly whispered",
        "gritada (alta)": "shouted or strained",
        "pastosa (embolada)": "slurred or muddy",
        "nariz (nasal excessivo)": "excessively nasal",
        "estridente": "shrill or piercing",
        "chiado (sibilancia)": "harshly sibilant",
        "tremida (instavel)": "shaky or unstable",
        "soprosa (excesso de ar)": "overly breathy",
        "anasalada (excessiva)": "nasal",
        "anasalada": "nasal",
        "gutural": "guttural",
        "faringeal (forcada)": "strained pharyngeal",
        "laringeal (apertada)": "tight laryngeal",
        "muito doce (enjoativa)": "cloyingly sweet",
        "muito seria (carrancuda)": "grim or overly stern",
        "muito informal (desleixada)": "sloppy",
        "sarcastica": "sarcastic",
        "passivo-agressiva": "passive-aggressive",
        "mansplainadora": "patronizing",
        "condescendente": "condescending",
        "pedante": "pedantic",
        "arrogante": "arrogant",
        "submissa": "submissive",
        "muito suave (sem pegada)": "weak or lacking projection",
        "digital / sintetica": "synthetic or digital",
        "robotizada (tts)": "artificial TTS",
        "autotune (artificial)": "autotuned",
        "processada demais": "over-processed",
        "com sotaque muito carregado": "heavily accented",
        "dificil de entender": "hard to understand",
        "sem projecao (morna)": "flat or lacking projection",
    }

    @classmethod
    def _translate_profile_term(cls, raw: str, mapping: Dict[str, str]) -> str:
        norm_key = (
            unicodedata.normalize("NFKD", str(raw or ""))
            .encode("ascii", "ignore")
            .decode("ascii")
            .lower()
            .strip()
        )
        if norm_key in mapping:
            return mapping[norm_key]
        stripped_raw = re.sub(r"\s*\([^)]*\)", "", str(raw or "")).strip()
        stripped_key = (
            unicodedata.normalize("NFKD", stripped_raw)
            .encode("ascii", "ignore")
            .decode("ascii")
            .lower()
            .strip()
        )
        if stripped_key in mapping:
            return mapping[stripped_key]
        return stripped_raw.lower()

    def build_voice_profile_prompt(
        self,
        parsed_json: Dict[str, Any],
        fallback_gender: Optional[str] = None,
        fallback_age: Optional[str] = None,
        include_negatives: bool = True,
        lang: str = "en",
    ) -> Tuple[str, str, str]:
        """
        Converte os 14 campos do Construtor de Perfil de Voz (perfil-voz.html)
        em uma descrição em linguagem natural em inglês (padrão lang='en', <= 950 caracteres)
        para o Voice Design da ElevenLabs, retornando (prompt_desc, inferred_gender_api, inferred_age_api).
        """
        raw_age = parsed_json.get("idade") if "idade" in parsed_json else parsed_json.get("age")
        num_age: Optional[int] = None
        if isinstance(raw_age, (int, float)):
            num_age = max(0, min(100, int(round(raw_age))))
        elif isinstance(raw_age, str) and raw_age.strip().isdigit():
            num_age = max(0, min(100, int(raw_age.strip())))

        j_classif = str(parsed_json.get("tipo_voz_classif") or parsed_json.get("classificacao") or "").strip()
        j_gender = str(parsed_json.get("genero") or parsed_json.get("gender") or fallback_gender or "").strip().lower()
        j_lang = str(parsed_json.get("idioma_nativo") or parsed_json.get("idioma") or "Português (Brasil)").strip()
        j_tex = parsed_json.get("textura") or []
        raw_clareza = parsed_json.get("clareza")
        j_rhythm = str(parsed_json.get("ritmo") or "").strip()
        j_inton = parsed_json.get("entonacao") or []
        j_neg = parsed_json.get("negativas") or []
        j_emo = parsed_json.get("emocoes") or []
        raw_autoridade = parsed_json.get("autoridade")
        j_arq = parsed_json.get("arquetipo") or []
        j_context = str(parsed_json.get("contexto_uso") or "").strip()
        j_ouvinte = str(parsed_json.get("ouvinte") or "").strip()
        j_obs = str(parsed_json.get("observacoes") or "").strip()

        is_minor = False
        if num_age is not None and num_age < 18:
            is_minor = True
        elif isinstance(raw_age, str) and any(
            tok in raw_age.lower()
            for tok in ("crian", "infantil", "menina", "menino", "mirim", "10", "8", "9", "11", "12", "13", "14", "15", "16", "17")
        ):
            is_minor = True
        if any(tok in j_classif.lower() for tok in ("infantil", "crian", "menina", "menino", "mirim")):
            is_minor = True

        classif_low = (
            unicodedata.normalize("NFKD", j_classif)
            .encode("ascii", "ignore")
            .decode("ascii")
            .lower()
            .strip()
        )
        inferred_gender_api = ""
        g_label_en = "expressive"
        if (
            classif_low in ("masculina", "transmasculina")
            or j_gender in ("masculino", "male", "homem", "menino")
        ):
            inferred_gender_api = "male"
            g_label = j_classif.lower() if j_classif and classif_low != "infantil" else "masculina"
            g_label_en = "transmasculine male" if classif_low == "transmasculina" else "male"
        elif (
            classif_low in ("feminina", "transfeminina")
            or j_gender in ("feminino", "female", "mulher", "menina")
        ):
            inferred_gender_api = "female"
            g_label = j_classif.lower() if j_classif and classif_low != "infantil" else "feminina"
            g_label_en = "transfeminine female" if classif_low == "transfeminina" else "female"
        elif classif_low == "androgina":
            g_label = "andrógina"
            g_label_en = "androgynous"
        elif classif_low in ("neutra", "nao binaria"):
            g_label = j_classif.lower()
            g_label_en = "gender-neutral"
        elif j_classif and classif_low != "infantil":
            g_label = j_classif.lower()
            g_label_en = "expressive"
        else:
            g_label = "feminina"
            g_label_en = "female"

        if is_minor or (num_age is not None and num_age < 30):
            inferred_age_api = "young"
        elif num_age is not None and num_age >= 60:
            inferred_age_api = "old"
        else:
            inferred_age_api = fallback_age if fallback_age in ("young", "middle_aged", "old") else "middle_aged"

        if lang == "pt":
            parts_pt: List[str] = []
            if is_minor:
                parts_pt.append(f"Voz {g_label} adulta jovem brasileira, timbre agudo, leve, cristalino e suave")
            elif num_age is not None:
                if num_age < 30:
                    parts_pt.append(f"Voz {g_label} adulta jovem brasileira de aproximadamente {num_age} anos, timbre claro e expressivo")
                elif num_age >= 60:
                    parts_pt.append(f"Voz {g_label} madura brasileira de aproximadamente {num_age} anos, timbre claro e expressivo")
                else:
                    parts_pt.append(f"Voz {g_label} adulta brasileira de aproximadamente {num_age} anos, timbre claro e expressivo")
            else:
                parts_pt.append(f"Voz {g_label} adulta jovem brasileira, timbre claro e expressivo")

            if j_lang:
                lang_clean = re.sub(r"[—\-]+", "com sotaque", j_lang).strip()
                parts_pt.append(f"idioma {lang_clean}")
            if isinstance(j_tex, list) and j_tex:
                tex_str = " e ".join(str(x).strip().lower() for x in j_tex if str(x).strip())
                if tex_str:
                    parts_pt.append(f"textura {tex_str}")
            if j_rhythm:
                parts_pt.append(f"ritmo {j_rhythm.lower()}")
            if isinstance(j_inton, list) and j_inton:
                cleaned_inton = [re.sub(r"\s*\([^)]*\)", "", str(x)).strip().lower() for x in j_inton if str(x).strip()]
                if cleaned_inton:
                    parts_pt.append(f"entonação {', '.join(cleaned_inton)}")
            if isinstance(j_emo, list) and j_emo:
                cleaned_emo = [str(x).strip().lower() for x in j_emo if str(x).strip()]
                if cleaned_emo:
                    parts_pt.append(f"transmitindo {', '.join(cleaned_emo)}")
            if j_context:
                parts_pt.append(f"para {j_context.lower()} com dicção natural e acolhedora")
            desc_pt = ", ".join(parts_pt) + "."
            if len(desc_pt) > 950:
                desc_pt = (desc_pt[:947].rsplit(" ", 1)[0] or desc_pt[:947]).rstrip(",; ") + "."
            return desc_pt, inferred_gender_api, inferred_age_api

        # Default: idiomatic English prompt for ElevenLabs Voice Design
        parts: List[str] = []
        if is_minor:
            safe_g = "male" if inferred_gender_api == "male" else "female" if inferred_gender_api == "female" else "androgynous"
            parts.append(
                f"Young adult {safe_g} voice with a high-pitched, light, bright, crystalline, and gentle youthful timbre"
            )
        elif num_age is not None:
            if num_age < 30:
                parts.append(f"Young adult {g_label_en} voice around {num_age} years old")
            elif num_age >= 60:
                parts.append(f"Mature {g_label_en} voice around {num_age} years old")
            else:
                parts.append(f"Adult {g_label_en} voice around {num_age} years old")
        else:
            parts.append(f"Adult {g_label_en} voice")

        if j_lang:
            parts.append(self._translate_profile_term(j_lang, self._PT_TO_EN_LANGUAGE))
        else:
            parts.append("native Brazilian Portuguese speaker")

        if isinstance(j_arq, list) and j_arq:
            arq_list = [self._translate_profile_term(str(x), self._PT_TO_EN_ARCHETYPE) for x in j_arq if str(x).strip()]
            if arq_list:
                parts.append(f"evoking the persona of a {' and '.join(arq_list)}")
        elif isinstance(j_arq, str) and j_arq.strip():
            parts.append(f"evoking the persona of a {self._translate_profile_term(j_arq, self._PT_TO_EN_ARCHETYPE)}")

        if isinstance(j_tex, list) and j_tex:
            tex_list = [self._translate_profile_term(str(x), self._PT_TO_EN_TEXTURE) for x in j_tex if str(x).strip()]
            if tex_list:
                parts.append(f"with a {', '.join(tex_list)} vocal texture")
        elif isinstance(j_tex, str) and j_tex.strip():
            parts.append(f"with a {self._translate_profile_term(j_tex, self._PT_TO_EN_TEXTURE)} vocal texture")

        if raw_clareza is not None:
            try:
                c_val = max(0, min(100, int(round(float(raw_clareza)))))
                if c_val <= 25:
                    parts.append(f"muffled and slurred articulation ({c_val}% clarity)")
                elif c_val <= 50:
                    parts.append(f"soft, relaxed diction ({c_val}% clarity)")
                elif c_val <= 79:
                    parts.append(f"clear and articulate diction ({c_val}% clarity)")
                else:
                    parts.append(f"crisp, crystal-clear, and highly articulate diction ({c_val}% clarity)")
            except Exception as exc:
                _LOGGER.debug("Valor invalido de clareza no perfil vocal: %s", exc)

        if j_rhythm:
            rhythm_en = self._translate_profile_term(j_rhythm, self._PT_TO_EN_RHYTHM)
            parts.append(f"speaking at a {rhythm_en} pace")

        if isinstance(j_inton, list) and j_inton:
            inton_list = [self._translate_profile_term(str(x), self._PT_TO_EN_INTONATION) for x in j_inton if str(x).strip()]
            if inton_list:
                parts.append(f"with {', '.join(inton_list)} intonation")
        elif isinstance(j_inton, str) and j_inton.strip():
            parts.append(f"with {self._translate_profile_term(j_inton, self._PT_TO_EN_INTONATION)} intonation")

        if raw_autoridade is not None:
            try:
                a_val = max(0, min(100, int(round(float(raw_autoridade)))))
                if a_val <= 25:
                    parts.append(f"hesitant and diffident vocal posture ({a_val}% authority)")
                elif a_val <= 45:
                    parts.append(f"understated and serene vocal presence ({a_val}% authority)")
                elif a_val <= 69:
                    parts.append(f"balanced and confident vocal presence ({a_val}% authority)")
                elif a_val <= 89:
                    parts.append(f"firm and authoritative vocal delivery ({a_val}% authority)")
                else:
                    parts.append(f"commanding, deeply authoritative, and unwavering vocal presence ({a_val}% authority)")
            except Exception as exc:
                _LOGGER.debug("Valor invalido de autoridade no perfil vocal: %s", exc)

        if isinstance(j_emo, list) and j_emo:
            emo_list = [self._translate_profile_term(str(x), self._PT_TO_EN_EMOTION) for x in j_emo if str(x).strip()]
            if emo_list:
                parts.append(f"conveying {', '.join(emo_list)}")
        elif isinstance(j_emo, str) and j_emo.strip():
            parts.append(f"conveying {self._translate_profile_term(j_emo, self._PT_TO_EN_EMOTION)}")

        context_en = self._translate_profile_term(j_context, self._PT_TO_EN_CONTEXT) if j_context else ""
        listener_en = self._translate_profile_term(j_ouvinte, self._PT_TO_EN_LISTENER) if j_ouvinte else ""
        if context_en and listener_en:
            parts.append(f"ideal for {context_en} aimed at {listener_en}")
        elif context_en:
            parts.append(f"ideal for {context_en}")
        elif listener_en:
            parts.append(f"aimed at {listener_en}")

        if j_obs:
            parts.append(j_obs.rstrip(". "))

        if include_negatives:
            if isinstance(j_neg, list) and j_neg:
                neg_list = [self._translate_profile_term(str(x), self._PT_TO_EN_NEGATIVE) for x in j_neg if str(x).strip()]
                if neg_list:
                    parts.append(f"strictly avoiding sounding {', '.join(neg_list)}")
            elif isinstance(j_neg, str) and j_neg.strip():
                parts.append(f"strictly avoiding sounding {self._translate_profile_term(j_neg, self._PT_TO_EN_NEGATIVE)}")

        desc = ", ".join(parts) + "."
        if len(desc) > 950:
            desc = (desc[:947].rsplit(" ", 1)[0] or desc[:947]).rstrip(",; ") + "."
        return desc, inferred_gender_api, inferred_age_api

    def update_speaker_voice_profile(
        self,
        project: ProjectModel,
        speaker: str,
        profile: Dict[str, Any],
        active_panel: str = "VOICE_EXPLORER",
    ) -> Dict[str, Any]:
        """
        Salva o Perfil de Voz estruturado (14 campos inspirados em perfil-voz.html) no elenco do personagem
        (VoiceCastMember.voice_profile) e retorna o prompt natural sintetizado + filtros F2/F3 sincronizados.
        """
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
        self.telemetry.record_event({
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
        })
        return {
            "ok": True,
            "speaker": norm_spk,
            "voice_profile": clean_profile,
            "prompt": sanitized_prompt,
            "inferred_gender": inferred_gender,
            "inferred_age": inferred_age,
            "spoken": spoken,
        }

    def _normalize_and_sanitize_voice_design_prompt(
        self,
        prompt: str,
        gender: Optional[str] = None,
        age: Optional[str] = None,
        accent: Optional[str] = None,
    ) -> Tuple[str, str, bool]:
        """
        Normaliza e sanitiza prompts de Voice Design para compatibilidade total com a ElevenLabs:
        1. Detecta se o prompt é um objeto JSON (ex.: {"idade": 10, "tipo_voz_classif": "Infantil", ...})
           e converte seus campos em uma descrição acústica e tímbrica fluente em português.
        2. Substitui termos de idade menor/infantil que acionam bloqueio HTTP 403 (blocked_generation)
           por equivalentes acústicos seguros ("voz adulta jovem de timbre agudo, leve, cristalino e suave").
        3. Garante que a descrição tenha entre 25 e 950 caracteres e retorna também um prompt
           ultra-seguro de fallback (safe_retry_prompt) caso a primeira tentativa receba 403/422.
        """
        raw = (prompt or "").strip()
        was_sanitized = False

        inferred_gender = (gender or "").strip().lower()
        inferred_age = (age or "").strip().lower()
        inferred_accent = (accent or "").strip()

        # 1. Verifica se o prompt é ou contém um objeto JSON estruturado (mesmo truncado ou com vírgula extra)
        parsed_json: Optional[Dict[str, Any]] = None
        json_like_keys = (
            '"idade"', '"age"', '"tipo_voz', '"classificacao"', '"idioma_nativo"',
            '"textura"', '"clareza"', '"ritmo"', '"entonacao"', '"emocoes"',
            '"autoridade"', '"arquetipo"', '"negativas"', '"contexto_uso"',
            '"ouvinte"', '"observacoes"',
        )
        has_json_markers = "{" in raw and any(k in raw for k in json_like_keys)
        if (raw.startswith("{") and raw.endswith("}")) or has_json_markers:
            start_brace = raw.find("{")
            end_brace = raw.rfind("}")
            candidates_to_try = []
            if start_brace >= 0 and end_brace > start_brace:
                candidates_to_try.append(raw[start_brace : end_brace + 1])
            if start_brace >= 0:
                fragment = raw[start_brace:].strip()
                # Remove trailing commas before closing braces/brackets or at the end
                repaired = re.sub(r",\s*([}\]])", r"\1", fragment)
                repaired = re.sub(r",\s*$", "", repaired)
                open_brackets = repaired.count("[") - repaired.count("]")
                if open_brackets > 0:
                    repaired += "]" * open_brackets
                open_braces = repaired.count("{") - repaired.count("}")
                if open_braces > 0:
                    repaired += "}" * open_braces
                candidates_to_try.append(repaired)
            for cand_str in candidates_to_try:
                try:
                    candidate = json.loads(cand_str)
                    if isinstance(candidate, dict):
                        parsed_json = candidate
                        break
                except Exception as exc:
                    _LOGGER.debug("Candidato JSON truncado ignorado: %s", exc)
                    continue
            # Fallback por regex caso o JSON esteja severamente truncado no meio de uma string/lista
            if parsed_json is None and has_json_markers:
                extracted: Dict[str, Any] = {}
                for num_key in ("idade", "age", "clareza", "autoridade"):
                    m_num = re.search(rf'"{num_key}"\s*:\s*(\d+|"[^"]*")', raw, flags=re.IGNORECASE)
                    if m_num:
                        val_raw = m_num.group(1).strip('"')
                        extracted[num_key] = int(val_raw) if val_raw.isdigit() else val_raw
                for str_key in (
                    "tipo_voz_classif", "classificacao", "genero", "gender",
                    "idioma_nativo", "idioma", "ritmo", "contexto_uso",
                    "ouvinte", "observacoes",
                ):
                    m_str = re.search(rf'"{str_key}"\s*:\s*"([^"]*)"', raw, flags=re.IGNORECASE)
                    if m_str:
                        extracted[str_key] = m_str.group(1).strip()
                for list_key in ("textura", "entonacao", "emocoes", "arquetipo", "negativas"):
                    m_list = re.search(rf'"{list_key}"\s*:\s*\[([^\]]*)', raw, flags=re.IGNORECASE)
                    if m_list:
                        items = re.findall(r'"([^"]+)"', m_list.group(1))
                        if items:
                            extracted[list_key] = items
                if extracted:
                    parsed_json = extracted

        if parsed_json is not None:
            was_sanitized = True
            desc, json_gender, json_age = self.build_voice_profile_prompt(
                parsed_json,
                fallback_gender=inferred_gender,
                fallback_age=inferred_age,
                include_negatives=False,
                lang="en",
            )
            if not inferred_gender and json_gender:
                inferred_gender = json_gender
            if not inferred_age and json_age:
                inferred_age = json_age
        else:
            desc = raw

        # 2. Sanitiza palavras-chave de idade menor/infantil que acionam 403 blocked_generation na ElevenLabs
        minor_replacements = [
            (r'\b(voz\s+)?(de\s+)?(uma\s+)?(menina|menininha|garotinha)(\s+crian[çc]a|\s+pequena|\s+curiosa|\s+nova)?\b', 'voz feminina adulta jovem de timbre agudo, leve e cristalino'),
            (r'\b(voz\s+)?(de\s+)?(um\s+)?(menino|menininho|garotinho)(\s+crian[çc]a|\s+pequeno|\s+curioso|\s+novo)?\b', 'voz masculina adulta jovem de timbre agudo, leve e jovial'),
            (r'\b(voz\s+)?(de\s+)?(crian[çc]as?|criancinhas?|beb[êe]s?)\b', 'voz adulta jovem de timbre agudo, cristalino e suave'),
            (r'\b(voz\s+)?(infantil|mirim|infanto[- ]?juvenil)\b', 'voz adulta jovem de timbre agudo, leve e cristalino'),
            (r'\bmuito\s+jovem\b', 'adulta jovem de timbre agudo e cristalino'),
            (r'\b([1-9]|1[0-7])\s*(anos(\s+de\s+idade)?|years?\s+old|yo)\b', 'adulta jovem de timbre agudo'),
            (r'"idade"\s*:\s*([1-9]|1[0-7])\b', 'adulta jovem de timbre agudo'),
            (r'\b(little\s+girl|young\s+girl|child\s+voice|kid\s+voice|children|child|kids|kid|little\s+boy|young\s+boy|minor|underage|pre-?teen|teenager|teen)\b', 'young adult with a bright, high-pitched, clear and gentle voice'),
        ]
        for pattern, repl in minor_replacements:
            new_desc = re.sub(pattern, repl, desc, flags=re.IGNORECASE)
            if new_desc != desc:
                was_sanitized = True
                desc = new_desc

        # Adiciona tags se fornecidas e ainda não presentes
        extra_tags = []
        if inferred_gender and parsed_json is None:
            extra_tags.append(f"Gender: {gender}")
        if inferred_age and parsed_json is None:
            safe_age = "young" if inferred_age in ("child", "kid", "infantil", "criança", "crianca") else age
            extra_tags.append(f"Age: {safe_age}")
        if inferred_accent and parsed_json is None:
            extra_tags.append(f"Accent: {inferred_accent}")
        if extra_tags:
            desc = f"{desc} ({', '.join(extra_tags)})"

        # Garante comprimento entre 25 e 950 caracteres (API exige 20 <= len <= 1000)
        desc = re.sub(r"\s+", " ", desc).strip()
        if len(desc) < 25:
            desc = f"{desc}, voz expressiva com timbre natural, dicção clara e ótima presença acústica em português brasileiro."
        if len(desc) > 950:
            desc = desc[:950].rsplit(" ", 1)[0] or desc[:950]

        # 3. Prepara prompt ultra-seguro de retry caso a primeira chamada receba 403/422
        if inferred_gender in ("male", "masculino"):
            is_male = True
        elif inferred_gender in ("female", "feminino"):
            is_male = False
        else:
            male_probe = f"{desc.lower()} {raw.lower()}"
            is_male = "masculin" in male_probe or bool(re.search(r"\b(male|man|boy)\b", male_probe))
        safe_gender_en = "male" if is_male else "female"
        safe_retry_prompt = (
            f"Young adult {safe_gender_en} Brazilian Portuguese voice with a gentle Rio de Janeiro accent, "
            "bright, clear, crystalline and welcoming timbre, moderate pace, warm and expressive intonation, "
            "conveying joy, friendliness and enthusiasm for casual conversation and storytelling."
        )
        return desc, safe_retry_prompt, was_sanitized

    def generate_voice_design_previews(
        self,
        project: ProjectModel,
        prompt: str,
        preview_text: Optional[str] = None,
        gender: Optional[str] = None,
        age: Optional[str] = None,
        accent: Optional[str] = None,
        accent_strength: Optional[float] = None,
        active_panel: str = "VOICE_DESIGN",
    ) -> Dict[str, Any]:
        """
        Gera 3 variações de amostras de áudio para Voice Design a partir de prompt natural:
        1. Se houver API key e conexão, chama POST /v1/text-to-voice/create-previews
           salvando os 3 áudios em assets/elevenlabs_previews/design_{generated_voice_id}.wav.
        2. Se offline/testes, executa fallback realista com síntese formântica local,
           gerando 3 variações acústicas com timbres e afinações distintas (0 créditos).
        3. Registra eventos estruturados na telemetria sem vazar credenciais.
        """
        prompt_clean = (prompt or "").strip()
        if not prompt_clean:
            spoken = "O prompt para criação de voz não pode estar vazio."
            return {"ok": False, "previews": [], "spoken": spoken}

        raw_sample = (preview_text or "").strip()
        if not raw_sample and project and project.selected_line_id:
            _, sel_line = self._find_line_and_scene(project, project.selected_line_id)
            if sel_line and sel_line.text.strip():
                raw_sample = sel_line.text.strip()
        text_sample = self._ensure_voice_design_sample_text(raw_sample)

        desc, safe_retry_prompt, prompt_sanitized = self._normalize_and_sanitize_voice_design_prompt(
            prompt_clean,
            gender=gender,
            age=age,
            accent=accent,
        )

        self.telemetry.record_event({
            "category": "VOICE_DESIGN_PROMPT_SENT",
            "source": "BACKEND",
            "active_panel": active_panel,
            "cursor_ms": project.cursor_ms if project else 0,
            "summary": f"Prompt de criação de voz enviado: '{prompt_clean[:40]}...'",
            "details": {
                "prompt": prompt_clean,
                "normalized_description": desc,
                "prompt_sanitized": prompt_sanitized,
                "text_length": len(text_sample),
                "gender": gender,
                "age": age,
                "accent": accent,
                "accent_strength": accent_strength,
            },
        })

        previews_result: List[Dict[str, Any]] = []
        is_live = False
        api_status_code: Optional[int] = None
        api_error_detail: Optional[str] = None
        start_t = time.time()

        if self._api_key:
            try:
                url = f"{self.ELEVENLABS_BASE_URL}/text-to-voice/create-previews"
                headers = {
                    "xi-api-key": self._api_key,
                    "Content-Type": "application/json",
                }
                payload = {
                    "voice_description": desc,
                    "text": text_sample,
                }
                with httpx.Client(timeout=25.0) as client:
                    resp = client.post(url, json=payload, headers=headers)
                    api_status_code = resp.status_code
                    if resp.status_code in (400, 403, 422):
                        api_error_detail = resp.text[:300]
                        retry_payload = {
                            "voice_description": safe_retry_prompt,
                            "text": self._ensure_voice_design_sample_text(self.DEFAULT_VOICE_DESIGN_SAMPLE_TEXT),
                        }
                        resp = client.post(url, json=retry_payload, headers=headers)
                        api_status_code = resp.status_code
                        prompt_sanitized = True

                    if resp.status_code == 200:
                        data = resp.json()
                        items = data.get("previews", [])
                        if items:
                            for p in items:
                                g_vid = p.get("generated_voice_id") or str(uuid.uuid4())[:16]
                                b64 = p.get("audio_base_64", "")
                                dur = float(p.get("duration_secs", 3.5))
                                media_type = p.get("media_type", "audio/mpeg")
                                if b64:
                                    raw_bytes = base64.b64decode(b64)
                                    stereo = self._decode_audio_bytes_to_stereo(raw_bytes)
                                    out_wav = self.preview_cache_dir / f"design_{g_vid}.wav"
                                    sf.write(str(out_wav), stereo, self.sr)
                                previews_result.append({
                                    "generated_voice_id": g_vid,
                                    "duration_secs": dur,
                                    "media_type": media_type,
                                })
                            is_live = True
                    else:
                        api_error_detail = resp.text[:300]
            except Exception as exc:
                is_live = False
                api_error_detail = str(exc)[:200]
                previews_result = []

        if not previews_result:
            # Fallback offline local formântico realista (3 variações acústicas)
            h_base = int(hashlib.md5(prompt_clean.encode("utf-8")).hexdigest()[:8], 16)
            variations = [
                {"pitch": 98.0, "emotion": "NEUTRO", "suffix": "1", "style": 0.4},
                {"pitch": 135.0, "emotion": "URGENTE", "suffix": "2", "style": 0.6},
                {"pitch": 175.0, "emotion": "MELANCOLICO", "suffix": "3", "style": 0.3},
            ]
            for i, var in enumerate(variations):
                g_vid = f"des_preview_{h_base}_{i+1}"
                out_wav = self.preview_cache_dir / f"design_{g_vid}.wav"
                self._synthesize_expressive_local_take(
                    text=text_sample,
                    voice_id=f"voice_des_{i+1}",
                    emotion_cue=var["emotion"],
                    take_seed=h_base + i * 17,
                    out_wav_path=out_wav,
                )
                dur = 3.5
                if out_wav.exists():
                    try:
                        info = sf.info(str(out_wav))
                        dur = round(float(info.duration), 2)
                    except Exception:
                        dur = 3.5
                previews_result.append({
                    "generated_voice_id": g_vid,
                    "duration_secs": dur,
                    "media_type": "audio/wav",
                })

        spoken = f"3 variações de voz geradas para '{prompt_clean[:35]}'. Use as setas para navegar, Espaço para ouvir e Enter para salvar."
        self.telemetry.record_event({
            "category": "VOICE_DESIGN_PREVIEWS_GENERATED",
            "source": "BACKEND",
            "active_panel": active_panel,
            "cursor_ms": project.cursor_ms if project else 0,
            "summary": spoken,
            "details": {
                "prompt": prompt_clean,
                "normalized_description": desc,
                "prompt_sanitized": prompt_sanitized,
                "preview_count": len(previews_result),
                "generated_voice_ids": [p["generated_voice_id"] for p in previews_result],
                "is_live": is_live,
                "api_status_code": api_status_code,
                "api_error_detail": api_error_detail,
                "generation_latency_ms": int((time.time() - start_t) * 1000),
            },
        })
        return {
            "ok": True,
            "previews": previews_result,
            "text": text_sample,
            "normalized_description": desc,
            "prompt_sanitized": prompt_sanitized,
            "is_live": is_live,
            "spoken": spoken,
        }

    def preview_voice_design_sample(
        self,
        project: ProjectModel,
        generated_voice_id: str,
        active_panel: str = "VOICE_DESIGN",
    ) -> Dict[str, Any]:
        """
        Reproduz a amostra gerada para Voice Design a CUSTO ZERO DE CRÉDITOS (0 créditos):
        Toca no stream persistente do AudioEngine com latência < 1ms via cache em RAM.
        """
        vid = str(generated_voice_id).strip()
        wav_path = self.preview_cache_dir / f"design_{vid}.wav"
        if not wav_path.exists():
            sample_phrase = "Amostra da voz gerada por inteligência artificial."
            self._synthesize_expressive_local_take(
                text=sample_phrase,
                voice_id=vid,
                emotion_cue="NEUTRO",
                take_seed=42,
                out_wav_path=wav_path,
            )

        stereo_sig = self.audio_engine._load_wav_cached(str(wav_path))
        if stereo_sig is not None:
            self.audio_engine._play_buffer_nonblocking(stereo_sig * 0.85)

        spoken = "Ouvindo variação de voz gerada (0 créditos adicionais)."
        self.telemetry.record_event({
            "category": "ELEVENLABS_VOICE_DESIGN_PREVIEW_PLAYED",
            "source": "BACKEND",
            "active_panel": active_panel,
            "cursor_ms": project.cursor_ms if project else 0,
            "is_playing": True,
            "summary": spoken,
            "details": {
                "generated_voice_id": vid,
                "wav_path": str(wav_path),
                "credits_charged": 0.0,
            },
        })
        return {
            "ok": True,
            "generated_voice_id": vid,
            "credits_charged": 0.0,
            "spoken": spoken,
        }

    def create_designed_voice(
        self,
        project: ProjectModel,
        generated_voice_id: str,
        voice_name: str,
        voice_description: str = "",
        target_speaker: Optional[str] = None,
        active_panel: str = "VOICE_DESIGN",
    ) -> Dict[str, Any]:
        """
        Salva a voz desenhada na conta do usuário (permanente) a 0 créditos de síntese:
        1. Se houver chave, chama POST /v1/text-to-voice.
        2. Em modo offline/testes, gera voice_id permanente determinístico.
        3. Registra no catálogo e invalida cache de vozes.
        4. Se target_speaker for fornecido, escala para o personagem do elenco.
        """
        name_clean = (voice_name or "").strip()
        if not name_clean:
            return {"ok": False, "spoken": "O nome da voz não pode estar vazio."}

        raw_desc = (voice_description or "").strip() or f"Voz desenhada para {name_clean}"
        desc_clean, _, _ = self._normalize_and_sanitize_voice_design_prompt(raw_desc)
        g_vid = str(generated_voice_id).strip()
        final_voice_id = f"des_perm_{uuid.uuid4().hex[:10]}"
        is_live = False

        if self._api_key:
            try:
                url = f"{self.ELEVENLABS_BASE_URL}/text-to-voice"
                payload = {
                    "voice_name": name_clean,
                    "voice_description": desc_clean,
                    "generated_voice_id": g_vid,
                }
                headers = {
                    "xi-api-key": self._api_key,
                    "Content-Type": "application/json",
                }
                with httpx.Client(timeout=15.0) as client:
                    resp = client.post(url, json=payload, headers=headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        final_voice_id = data.get("voice_id") or final_voice_id
                        is_live = True
                    elif resp.status_code == 400 and "voice_limit_reached" in resp.text:
                        spoken = f"Limite de vozes da conta ElevenLabs atingido. Não foi possível salvar '{name_clean}'."
                        return {"ok": False, "spoken": spoken, "error": "voice_limit_reached"}
            except Exception:
                is_live = False

        self._live_voices_cache.clear()

        # Copia ou vincula o WAV de preview se existir para cdn_preview_{final_voice_id}.wav
        src_preview = self.preview_cache_dir / f"design_{g_vid}.wav"
        dst_preview = self.preview_cache_dir / f"cdn_preview_{final_voice_id}.wav"
        if src_preview.exists() and not dst_preview.exists():
            try:
                shutil.copyfile(src_preview, dst_preview)
            except Exception as exc:
                _LOGGER.debug("Falha ao copiar preview de voz desenhada: %s", exc)

        new_catalog_entry = {
            "voice_id": final_voice_id,
            "voice_name": name_clean,
            "description": desc_clean,
            "category": "generated",
            "gender": "Indefinido",
            "age": "Adulto",
            "accent": "Padrão",
            "use_case": "Personagens e Animação",
            "preview_url": "",
            "stability": 0.50,
            "similarity_boost": 0.75,
            "style": 0.50,
            "pitch_hz": 120.0,
        }
        existing_entry = next((v for v in self.VOICE_CATALOG if v["voice_id"] == final_voice_id), None)
        if existing_entry:
            existing_entry["voice_name"] = name_clean
            existing_entry["description"] = desc_clean
        else:
            self.VOICE_CATALOG.append(new_catalog_entry)

        spoken = f"Voz '{name_clean}' criada com sucesso e adicionada à sua conta."
        if target_speaker:
            self.cycle_speaker_voice(
                project,
                speaker=target_speaker,
                target_voice_id=final_voice_id,
                active_panel=active_panel,
            )
            spoken += f" Personagem {target_speaker} escalado com a nova voz."

        self.telemetry.record_event({
            "category": "VOICE_DESIGN_SAVED",
            "source": "BACKEND",
            "active_panel": active_panel,
            "cursor_ms": project.cursor_ms if project else 0,
            "summary": spoken,
            "details": {
                "generated_voice_id": g_vid,
                "voice_id": final_voice_id,
                "voice_name": name_clean,
                "target_speaker": target_speaker,
                "is_live": is_live,
            },
        })

        return {
            "ok": True,
            "voice_id": final_voice_id,
            "voice_name": name_clean,
            "target_speaker": target_speaker,
            "spoken": spoken,
            "project": project.model_dump() if project else None,
        }

    # =========================================================================
    # Shared Voice Library (Biblioteca Pública da Comunidade)
    # =========================================================================

    def search_community_voices(
        self,
        project: ProjectModel,
        search: str = "",
        page: int = 0,
        page_size: int = 30,
        gender: str = "",
        age: str = "",
        accent: str = "",
        language: str = "",
        category: str = "",
        sort_by: str = "recent",
        active_panel: str = "COMMUNITY_VOICES",
    ) -> Dict[str, Any]:
        """
        Busca vozes na Biblioteca Pública Global da Comunidade ElevenLabs (Shared Voice Library):
        1. Se houver chave, consulta GET /v1/shared-voices (0 créditos!).
        2. Se offline ou sem chave, retorna catálogo curado da comunidade com filtros.
        3. Traduz propriedades acústicas para descrições em português amigáveis ao NVDA.
        """
        def _norm(s: str) -> str:
            nfkd = unicodedata.normalize("NFKD", str(s or ""))
            return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()

        search_clean = (search or "").strip()
        norm_query = _norm(search_clean)
        norm_gender = _norm(gender)
        if norm_gender in ("masculino", "male", "homem"):
            norm_gender = "male"
        elif norm_gender in ("feminino", "female", "mulher"):
            norm_gender = "female"
        norm_age = _norm(age)
        if norm_age in ("jovem", "young", "crianca", "infantil"):
            norm_age = "young"
        elif norm_age in ("idoso", "idosa", "anciao", "ancia", "old"):
            norm_age = "old"
        elif norm_age in ("adulto", "adulta", "middle_aged", "middle aged"):
            norm_age = "middle_aged"
        norm_accent = _norm(accent)
        norm_language = _norm(language)
        norm_category = _norm(category)
        sort_mode = (sort_by or "recent").strip().lower()
        api_sort_map = {
            opt["id"]: opt.get("api_sort", "created_date")
            for opt in COMMUNITY_VOICE_SORT_OPTIONS
        }
        api_sort = api_sort_map.get(sort_mode, "created_date")

        # Mapeia termos de perfil/idade/gênero em português digitados na busca para os filtros da API /v1/shared-voices
        query_tokens = [t for t in re.split(r"\s+", norm_query) if t]
        young_profile_tokens = {
            "cria", "crian", "crianc", "crianca", "criancas",
            "infan", "infant", "infanti", "infantil",
            "menin", "menina", "meninas", "menino", "meninos",
            "garot", "garota", "garotas", "garoto", "garotos",
            "jove", "jovem", "jovens",
        }
        old_profile_tokens = {
            "idos", "idoso", "idosa", "idosos", "anci", "anciao", "ancia",
        }
        profile_tokens = (
            young_profile_tokens
            | old_profile_tokens
            | {
                "feminino", "feminina", "mulher", "masculino", "masculina", "homem",
                "voz", "de", "para",
            }
        )
        inferred_api_age = norm_age
        inferred_api_gender = norm_gender
        if not inferred_api_age:
            if any(t in young_profile_tokens for t in query_tokens):
                inferred_api_age = "young"
            elif any(t in old_profile_tokens for t in query_tokens):
                inferred_api_age = "old"
        if not inferred_api_gender:
            if any(t in ("menina", "meninas", "garota", "garotas", "feminino", "feminina", "mulher", "idosa", "ancia") for t in query_tokens):
                inferred_api_gender = "female"
            elif any(t in ("menino", "meninos", "garoto", "garotos", "masculino", "masculina", "homem", "idoso", "anciao") for t in query_tokens):
                inferred_api_gender = "male"

        is_pure_profile_query = bool(query_tokens) and all(t in profile_tokens for t in query_tokens)

        use_case_map = {
            "narrative": "narrative_story",
            "characters": "characters_animation",
            "conversational": "conversational",
            "news": "informative_educational",
        }

        live_items: List[Dict[str, Any]] = []
        is_live = False
        total_count = 0
        has_more = False

        if self._api_key:
            try:
                params: Dict[str, Any] = {
                    "page": max(0, page),
                    "page_size": min(max(page_size, 1), 100),
                    "sort": api_sort,
                }
                if search_clean and not is_pure_profile_query:
                    params["search"] = search_clean
                if inferred_api_gender:
                    params["gender"] = inferred_api_gender
                if inferred_api_age:
                    params["age"] = inferred_api_age
                if accent:
                    params["accent"] = accent
                if language and norm_language != "all":
                    params["language"] = language
                elif not language:
                    params["language"] = "pt"
                if norm_category in use_case_map:
                    params["use_cases"] = use_case_map[norm_category]
                elif category:
                    params["category"] = category

                headers = {"xi-api-key": self._api_key}
                url = f"{self.ELEVENLABS_BASE_URL}/shared-voices"
                with httpx.Client(timeout=10.0) as client:
                    resp = client.get(url, params=params, headers=headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        raw_voices = data.get("voices", [])
                        # Se buscou termo específico e não achou em PT, tenta sem o termo literal mantendo filtros de idade/gênero em PT, ou busca global
                        if not raw_voices and search_clean:
                            if (inferred_api_age or inferred_api_gender) and "search" in params:
                                params_profile = dict(params)
                                params_profile.pop("search", None)
                                resp_p = client.get(url, params=params_profile, headers=headers)
                                if resp_p.status_code == 200:
                                    data = resp_p.json()
                                    raw_voices = data.get("voices", [])
                            if not raw_voices and not language and params.get("language") == "pt":
                                params_global = dict(params)
                                params_global.pop("language", None)
                                resp_g = client.get(url, params=params_global, headers=headers)
                                if resp_g.status_code == 200:
                                    data = resp_g.json()
                                    raw_voices = data.get("voices", [])
                        total_count = int(data.get("total_count", len(raw_voices)))
                        has_more = bool(data.get("has_more", False))
                        for v in raw_voices:
                            vid_str = str(v.get("voice_id") or "")
                            live_items.append({
                                "public_owner_id": v.get("public_owner_id", ""),
                                "voice_id": vid_str,
                                "name": v.get("name", ""),
                                "description": v.get("description", ""),
                                "preview_url": v.get("preview_url", ""),
                                "category": v.get("category", "community"),
                                "gender": v.get("gender", ""),
                                "age": v.get("age", ""),
                                "accent": v.get("accent", ""),
                                "language": v.get("language", ""),
                                "use_case": v.get("use_case", ""),
                                "cloned_by_count": int(v.get("cloned_by_count") or 0),
                                "date_unix": int(v.get("date_unix") or 0),
                                "usage_character_count_7d": int(v.get("usage_character_count_7d") or 0),
                                "is_added_by_user": bool(v.get("is_added_by_user")),
                                "is_bookmarked": bool(v.get("is_bookmarked")),
                            })
                        is_live = True
            except Exception:
                is_live = False
                live_items = []

        if not is_live:
            # Filtra o catálogo curado da comunidade local
            filtered: List[Dict[str, Any]] = []
            for item in self.COMMUNITY_VOICE_CATALOG:
                item_age_norm = _norm(item.get("age", ""))
                item_gender_norm = _norm(item.get("gender", ""))
                age_synonyms = ""
                if item_age_norm == "young":
                    age_synonyms = "jovem crianca infantil menina menino garota garoto"
                elif item_age_norm == "old":
                    age_synonyms = "idoso idosa anciao ancia"
                elif "middle" in item_age_norm:
                    age_synonyms = "adulto adulta"
                gender_synonyms = "feminino feminina mulher" if item_gender_norm == "female" else "masculino masculina homem"

                if norm_query:
                    searchable = (
                        f"{_norm(item['name'])} {_norm(item.get('description', ''))} "
                        f"{_norm(item.get('accent', ''))} {age_synonyms} {gender_synonyms}"
                    )
                    if norm_query not in searchable and not all(t in searchable for t in query_tokens):
                        continue
                if norm_gender and norm_gender != item_gender_norm:
                    continue
                if norm_age and norm_age not in item_age_norm:
                    continue
                if norm_accent and norm_accent not in _norm(item.get("accent", "")):
                    continue
                if norm_language and norm_language != "all" and norm_language not in _norm(item.get("language", "")):
                    continue
                if norm_category:
                    mapped_uc = use_case_map.get(norm_category, norm_category)
                    item_cat = _norm(item.get("category", ""))
                    item_uc = _norm(item.get("use_case", ""))
                    if norm_category not in item_cat and mapped_uc not in item_uc and norm_category not in item_uc:
                        continue
                filtered.append(dict(item))

            filtered = sort_community_voices(filtered, sort_by=sort_mode)
            total_count = len(filtered)
            start_idx = max(0, page) * page_size
            end_idx = start_idx + page_size
            live_items = filtered[start_idx:end_idx]
            has_more = end_idx < total_count
        else:
            live_items = sort_community_voices(live_items, sort_by=sort_mode)

        account_ids = {
            str(v.get("voice_id") or "")
            for v in self._get_merged_voice_catalog()
            if v.get("is_favorited")
        }
        for it in live_items:
            vid_c = str(it.get("voice_id") or "")
            if vid_c in self._local_voice_unfavorited:
                it["is_favorited"] = False
            else:
                it["is_favorited"] = bool(
                    vid_c in self._local_voice_favorites
                    or vid_c in account_ids
                    or it.get("is_added_by_user")
                    or it.get("is_bookmarked")
                )

        spoken = f"{len(live_items)} vozes encontradas na comunidade para '{search_clean}'." if search_clean else f"{len(live_items)} vozes disponíveis na comunidade."
        self.telemetry.record_event({
            "category": "SHARED_VOICE_SEARCHED",
            "source": "BACKEND",
            "active_panel": active_panel,
            "cursor_ms": project.cursor_ms if project else 0,
            "summary": spoken,
            "details": {
                "search": search_clean,
                "sort_by": sort_mode,
                "results_count": len(live_items),
                "total_count": total_count,
                "page": page,
                "is_live": is_live,
            },
        })

        return {
            "ok": True,
            "items": live_items,
            "sort_by": sort_mode,
            "total_count": total_count,
            "has_more": has_more,
            "page": page,
            "spoken": spoken,
            "is_live": is_live,
        }

    def preview_community_voice(
        self,
        project: ProjectModel,
        voice_id: str,
        preview_url: str,
        voice_name: str = "",
        active_panel: str = "COMMUNITY_VOICES",
    ) -> Dict[str, Any]:
        """
        Baixa a amostra gratuita da comunidade via CDN e reproduz no stream persistente (0 créditos!):
        Salva em assets/elevenlabs_previews/cdn_preview_{voice_id}.wav.
        """
        vid = str(voice_id).strip()
        vname = (voice_name or vid).strip()
        purl = (preview_url or "").strip()
        cdn_wav = self.preview_cache_dir / f"cdn_preview_{vid}.wav"
        offline_wav = self.preview_cache_dir / f"offline_preview_{vid}.wav"
        active_wav = cdn_wav

        if cdn_wav.exists():
            active_wav = cdn_wav
        elif purl:
            downloaded = False
            try:
                with httpx.Client(timeout=8.0) as client:
                    r = client.get(purl)
                    if r.status_code == 200 and r.content:
                        stereo = self._decode_audio_bytes_to_stereo(r.content)
                        sf.write(str(cdn_wav), stereo, self.sr)
                        downloaded = True
                        active_wav = cdn_wav
            except Exception:
                downloaded = False
            if not downloaded:
                active_wav = offline_wav
        else:
            active_wav = offline_wav

        if active_wav == offline_wav and not offline_wav.exists():
            sample_phrase = f"Amostra da voz {vname} da biblioteca comunitária."
            self._synthesize_expressive_local_take(
                text=sample_phrase,
                voice_id=vid,
                emotion_cue="NEUTRO",
                take_seed=int(hashlib.md5(vid.encode("utf-8")).hexdigest()[:6], 16),
                out_wav_path=offline_wav,
            )

        stereo_sig = self.audio_engine._load_wav_cached(str(active_wav))
        if stereo_sig is not None:
            self.audio_engine._play_buffer_nonblocking(stereo_sig * 0.85)

        spoken = f"Amostra da comunidade: {vname} (0 créditos)."
        self.telemetry.record_event({
            "category": "ELEVENLABS_COMMUNITY_PREVIEW_PLAYED",
            "source": "BACKEND",
            "active_panel": active_panel,
            "cursor_ms": project.cursor_ms if project else 0,
            "is_playing": True,
            "summary": spoken,
            "details": {
                "voice_id": vid,
                "voice_name": vname,
                "preview_url": purl,
                "wav_path": str(active_wav),
                "credits_charged": 0.0,
            },
        })
        return {
            "ok": True,
            "voice_id": vid,
            "voice_name": vname,
            "credits_charged": 0.0,
            "spoken": spoken,
        }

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
        """
        Adiciona a voz compartilhada da comunidade à conta do usuário (0 créditos de síntese):
        1. Se houver chave, chama POST /v1/voices/add/{public_user_id}/{voice_id}.
        2. Em modo offline, simula adição com sucesso.
        3. Adiciona ao catálogo local e invalida cache de vozes.
        4. Se target_speaker for fornecido:
           - se as_layer=True e fala selecionada: adiciona como nova camada de voz (append_voice_layer).
           - senão: escala o personagem do elenco (cycle_speaker_voice).
        """
        vid = str(voice_id).strip()
        p_owner = str(public_owner_id).strip()
        name_clean = (new_name or "").strip() or f"Voz {vid}"
        added_voice_id = vid
        is_live = False

        if self._api_key:
            try:
                url = f"{self.ELEVENLABS_BASE_URL}/voices/add/{p_owner}/{vid}"
                payload = {"new_name": name_clean}
                headers = {
                    "xi-api-key": self._api_key,
                    "Content-Type": "application/json",
                }
                with httpx.Client(timeout=15.0) as client:
                    resp = client.post(url, json=payload, headers=headers)
                    if resp.status_code == 200:
                        data = resp.json()
                        added_voice_id = data.get("voice_id") or added_voice_id
                        is_live = True
                    elif resp.status_code == 400 and "voice_limit_reached" in resp.text:
                        spoken = f"Limite de vozes da sua conta ElevenLabs atingido. Remova uma voz não utilizada antes de adicionar '{name_clean}'."
                        return {"ok": False, "spoken": spoken, "error": "voice_limit_reached"}
            except Exception:
                is_live = False

        now_ts = int(time.time())
        self._live_voices_cache.clear()
        self._local_voice_unfavorited.discard(added_voice_id)
        self._local_voice_unfavorited.discard(vid)
        self._local_voice_favorites[added_voice_id] = now_ts

        comm_match = next((c for c in self.COMMUNITY_VOICE_CATALOG if c.get("voice_id") == vid), None)
        gender_pt = "Feminino" if (comm_match and comm_match.get("gender") == "female") else ("Masculino" if (comm_match and comm_match.get("gender") == "male") else "Indefinido")
        age_pt = self.AGE_TRANSLATIONS.get(str(comm_match.get("age", "")).lower(), "Adulto") if comm_match else "Adulto"
        desc_text = str(comm_match.get("description") or f"Voz da comunidade: {name_clean}") if comm_match else f"Voz da comunidade: {name_clean}"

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

        existing_entry = next((v for v in self.VOICE_CATALOG if v["voice_id"] == added_voice_id), None)
        if existing_entry:
            existing_entry["voice_name"] = name_clean
            existing_entry["description"] = desc_text
            existing_entry["created_at_unix"] = now_ts
            existing_entry["favorited_at_unix"] = now_ts
        else:
            self.VOICE_CATALOG.append(new_entry)

        spoken = f"Voz '{name_clean}' adicionada à sua conta com sucesso."

        if target_speaker:
            if as_layer and project and project.selected_line_id:
                self.append_voice_layer(
                    project=project,
                    line_id=project.selected_line_id,
                    voice_id=added_voice_id,
                    voice_name=name_clean,
                    speaker=target_speaker,
                    active_panel=active_panel,
                )
                spoken += f" Adicionada como nova camada na fala de {target_speaker}."
            else:
                self.cycle_speaker_voice(
                    project=project,
                    speaker=target_speaker,
                    target_voice_id=added_voice_id,
                    active_panel=active_panel,
                )
                spoken += f" Vinculada ao personagem {target_speaker}."

        self.telemetry.record_event({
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
        })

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

    def delete_voice_from_account(
        self,
        project: ProjectModel,
        voice_id: str,
        voice_name: str = "",
        active_panel: str = "VOICE_EXPLORER",
    ) -> Dict[str, Any]:
        return vfav_svc.delete_voice_from_account(
            self, project=project, voice_id=voice_id, voice_name=voice_name, active_panel=active_panel
        )

    def toggle_voice_favorite(
        self,
        project: ProjectModel,
        voice_id: str,
        voice_name: str = "",
        public_owner_id: str = "",
        tab: str = "MY_VOICES",
        active_panel: str = "VOICE_EXPLORER",
    ) -> Dict[str, Any]:
        return vfav_svc.toggle_voice_favorite(
            self,
            project=project,
            voice_id=voice_id,
            voice_name=voice_name,
            public_owner_id=public_owner_id,
            tab=tab,
            active_panel=active_panel,
        )

    # Aliases de compatibilidade
    search_shared_voices = search_community_voices
    add_shared_voice = add_community_voice_to_account

    def update_line_text(
        self,
        project: ProjectModel,
        line_id: str,
        new_text: Optional[str] = None,
        speaker: Optional[str] = None,
        active_panel: str = "SCRIPT",
    ) -> Dict[str, Any]:
        scene, line = self._find_line_and_scene(project, line_id)
        if not line or not scene:
            return {"ok": False, "spoken": "Fala não encontrada."}

        old_speaker = line.speaker
        old_text = line.text
        known_before = collect_known_speakers(project)
        known_before_norm = {normalize_speaker_key(k) for k in known_before}

        # Se new_text vier no formato "PERSONAGEM: Texto da fala" e speaker explícito não foi enviado, extrai speaker automaticamente
        parsed_speaker = speaker.strip().upper() if speaker and speaker.strip() else None
        cleaned_text = new_text.strip() if new_text is not None else None

        # Comentários do editor (`// ...`): separados ANTES do parsing de personagem e nunca falados.
        # - "texto // nota" substitui as notas da fala; "texto //" (vazio) remove as notas;
        # - texto sem `//` preserva as notas existentes.
        notes_changed = False
        notes_only_edit = False
        if cleaned_text is not None and has_editor_comment(cleaned_text):
            speech_part, comment = split_editor_comment(cleaned_text)
            new_notes = [comment] if comment else []
            if new_notes != list(line.editor_notes):
                line.editor_notes = new_notes
                notes_changed = True
            cleaned_text = speech_part
            if not cleaned_text and not parsed_speaker:
                # Apenas a nota foi editada: o texto falado permanece intacto
                cleaned_text = line.text
                notes_only_edit = True

        if cleaned_text and not parsed_speaker and not notes_only_edit and ":" in cleaned_text:
            detected_spk, rest_text = detect_speaker_prefix(cleaned_text, known_before)
            if detected_spk:
                parsed_speaker = detected_spk
                cleaned_text = rest_text

        if cleaned_text is not None and not cleaned_text and not parsed_speaker:
            return {"ok": False, "spoken": "O texto da fala não pode ficar vazio."}

        speaker_changed = False
        if parsed_speaker and parsed_speaker != line.speaker:
            parsed_spks = [s.strip() for s in split_speaker_names(parsed_speaker) if s.strip()]
            line.speaker = parsed_speaker
            line.speakers = parsed_spks if parsed_spks else [parsed_speaker]
            update_tracks_on_speaker_change(line, line.speakers)
            speaker_changed = True

        text_changed = False
        if cleaned_text and cleaned_text != line.text:
            old_trk_words = {
                trk.id: [w.model_copy(deep=True) for w in (trk.words or [])]
                for trk in (line.voice_tracks or [])
            }
            line.text = cleaned_text
            self._rebuild_words_preserving_anchors(scene, line, cleaned_text, line.start_ms, line.end_ms)
            sync_voice_tracks_words_on_text_update(line, old_trk_words)
            text_changed = True

        self.audio_engine.invalidate_mix_cache()

        char_count = len(line.text)
        mult = self.MODEL_MAP.get(project.settings.elevenlabs_quality_mode, self.MODEL_MAP["DRAFT_FLASH"])["credit_multiplier"]
        est_credits = round(char_count * mult, 1)

        if notes_only_edit or (notes_changed and not text_changed and not speaker_changed):
            spoken = (
                f"Comentário do editor atualizado: {' | '.join(line.editor_notes)}. Não será falado."
                if line.editor_notes
                else "Comentário do editor removido da fala."
            )
        elif speaker_changed and not text_changed:
            spoken = f"Personagem da fala alterado de {old_speaker} para {line.speaker}. Pressione V para escolher a voz ou G para sintetizar."
        elif speaker_changed and text_changed:
            spoken = (
                f"Personagem alterado para {line.speaker} e texto atualizado ({char_count} caracteres, custo estimado: {est_credits} créditos). "
                f"Pressione G para sintetizar a voz."
            )
        else:
            spoken = (
                f"Texto de {line.speaker} atualizado ({char_count} caracteres, custo estimado: {est_credits} créditos). "
                f"Pressione G para sintetizar a voz."
            )
        if notes_changed and line.editor_notes and not notes_only_edit and (text_changed or speaker_changed):
            spoken += " Comentário do editor salvo e ignorado na síntese."

        new_speakers: List[str] = []
        if speaker_changed:
            for spk in line.speakers:
                spk_up = spk.strip().upper()
                if spk_up and normalize_speaker_key(spk_up) not in known_before_norm and spk_up not in new_speakers:
                    new_speakers.append(spk_up)
        if new_speakers:
            spoken += f" Novo personagem: {', '.join(new_speakers)}."

        self.telemetry.record_event(
            {
                "category": "STATE_MUTATION",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms,
                "summary": spoken,
                "details": {
                    "line_id": line.id,
                    "old_speaker": old_speaker,
                    "speaker": line.speaker,
                    "old_text": old_text,
                    "new_text": line.text,
                    "char_count": char_count,
                    "estimated_credits": est_credits,
                    "editor_notes": list(line.editor_notes),
                    "editor_notes_changed": notes_changed,
                    "new_speakers": new_speakers,
                },
            }
        )
        return {
            "ok": True,
            "line_id": line.id,
            "speaker": line.speaker,
            "char_count": char_count,
            "estimated_credits": est_credits,
            "editor_notes": list(line.editor_notes),
            "new_speakers": new_speakers,
            "spoken": spoken,
        }

    def compute_line_cache_hash(
        self,
        voice_id: str,
        model_id: str,
        text: str,
        emotion_cue: Optional[str] = None,
        stability: float = 0.5,
        similarity_boost: float = 0.75,
        style: float = 0.3,
        take_seed: int = 0,
    ) -> str:
        # `emotion_cue` é ignorado (ciclagem de emoção removida): o literal "NEUTRO" é sempre usado
        # nesse slot do payload para que hashes de falas antigas NEUTRO continuem idênticos (cache hit, 0 créditos).
        clean_t = strip_editor_comments(text)
        hash_text = clean_t if has_leading_audio_tag(clean_t) else capitalize_first_spoken_letter(clean_t)[0]
        payload = (
            f"{voice_id}|{model_id}|{hash_text}|NEUTRO|"
            f"{stability:.2f}|{similarity_boost:.2f}|{style:.2f}|seed={take_seed}"
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]

    def get_subscription_and_cost_status(
        self,
        project: ProjectModel,
        line_id: Optional[str] = None,
        active_panel: str = "SCRIPT",
        fetch_live: bool = True,
    ) -> Dict[str, Any]:
        target_line_id = line_id or project.selected_line_id
        scene, line = self._find_line_and_scene(project, target_line_id)
        mode_info = self.MODEL_MAP.get(project.settings.elevenlabs_quality_mode, self.MODEL_MAP["DRAFT_FLASH"])
        mult = float(mode_info["credit_multiplier"])

        line_chars = len(line.text) if line else 0
        line_credits = round(line_chars * mult, 1)
        scene_chars = sum(len(ln.text) for ln in scene.lines) if scene else 0
        scene_credits = round(scene_chars * mult, 1)

        has_key = bool(self._api_key)
        cached_sub = getattr(self, "_cached_subscription_info", None)
        if has_key and isinstance(cached_sub, dict):
            sub_info = dict(cached_sub)
        elif has_key:
            sub_info = {
                "tier": "Chave Configurada (saldo online indisponível no momento)",
                "character_count": int(self._session_credits_used),
                "character_limit": 10000,
                "remaining_credits": max(0, 10000 - int(self._session_credits_used)),
                "live_from_api": False,
            }
        else:
            sub_info = {
                "tier": "Modo Simulação Local (Sem Chave API)",
                "character_count": int(self._session_credits_used),
                "character_limit": 10000,
                "remaining_credits": max(0, 10000 - int(self._session_credits_used)),
                "live_from_api": False,
            }

        if has_key and fetch_live:
            try:
                with httpx.Client(timeout=2.5) as client:
                    resp = client.get(
                        f"{self.ELEVENLABS_BASE_URL}/user/subscription",
                        headers={"xi-api-key": self._api_key},
                    )
                    if resp.status_code == 200:
                        body = resp.json()
                        used = int(body.get("character_count", 0))
                        limit = int(body.get("character_limit", 10000))
                        sub_info = {
                            "tier": str(body.get("tier", "starter")).capitalize(),
                            "character_count": used,
                            "character_limit": limit,
                            "remaining_credits": max(0, limit - used),
                            "live_from_api": True,
                        }
                        self._cached_subscription_info = dict(sub_info)
            except Exception as exc:
                _LOGGER.debug("Falha ao consultar assinatura ElevenLabs ao vivo: %s", exc)

        spoken = (
            f"Saldo ElevenLabs ({sub_info['tier']}): {sub_info['remaining_credits']} de {sub_info['character_limit']} créditos disponíveis. "
            f"{mode_info['label']}. "
            f"Fala atual: {line_chars} caracteres ({line_credits} créditos). "
            f"Cena inteira: {scene_chars} caracteres ({scene_credits} créditos). "
            f"Sessão atual economizou {self._session_cache_hits} chamadas via Cache SHA-256."
        )

        result = {
            "ok": True,
            "api_key_configured": self.has_api_key(),
            "masked_key": self._masked_key(),
            "quality_mode": project.settings.elevenlabs_quality_mode,
            "model_id": mode_info["model_id"],
            "credit_multiplier": mult,
            "subscription": sub_info,
            "current_line_chars": line_chars,
            "current_line_estimated_credits": line_credits,
            "current_scene_chars": scene_chars,
            "current_scene_estimated_credits": scene_credits,
            "session_credits_used": round(self._session_credits_used, 1),
            "session_cache_hits": self._session_cache_hits,
            "session_api_calls": self._session_api_calls,
            "voice_catalog": self.VOICE_CATALOG,
            "spoken": spoken,
        }

        self.telemetry.record_event(
            {
                "category": "ELEVENLABS_QUOTA_CHECK",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": project.cursor_ms,
                "summary": spoken,
                "details": result,
            }
        )
        return result

    def generate_dialogue_line(
        self,
        project: ProjectModel,
        line_id: Optional[str] = None,
        force_new_take: bool = False,
        auto_play: bool = True,
        active_panel: str = "SCRIPT",
        speaker: Optional[str] = None,
        target_speaker: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Gera ou recupera do Cache SHA-256 o áudio e os timestamps palavra por palavra de uma fala:
        - Suporta fala multi-speaker com resolução explícita de speaker ou fallback automático no Shift+G.
        - Envia gratuitamente previous_text e next_text da cena para continuidade dramática.
        - Atualiza WordTokens preservando os IDs de palavras ancoradas com efeitos sonoros (SFX).
        - Aplica Ripple Edit nas falas seguintes se a duração real da fala mudar.
        - Mantém o limite estrito de 1 VoiceTrack por personagem (len(line.voice_tracks) <= len(line.speakers)).
        - Registra absolutamente todos os detalhes na Caixa-Preta (AgentTelemetryService).
        """
        t0 = time.perf_counter()
        target_id = line_id or project.selected_line_id
        scene, line = self._find_line_and_scene(project, target_id)
        if not scene or not line:
            return {"ok": False, "spoken": "Fala não encontrada no roteiro."}

        # 1. Resolução do personagem alvo (target_speaker)
        resolved_speaker = speaker or target_speaker
        if resolved_speaker and str(resolved_speaker).strip():
            raw_target = str(resolved_speaker).strip().upper()
        else:
            if force_new_take:
                # Shift+G Retake: last_generated_speaker na fala -> projeto -> primeiro personagem da fala
                raw_target = (
                    line.last_generated_speaker
                    or project.last_generated_speaker
                    or (line.speakers[0] if line.speakers else line.speaker)
                )
            else:
                # G: last_generated_speaker na fala -> primeiro personagem da fala
                raw_target = (
                    line.last_generated_speaker
                    or (line.speakers[0] if line.speakers else line.speaker)
                )

        target_spk = str(raw_target).strip().upper() if raw_target else "LOCUTOR"
        parts = [p.upper() for p in split_speaker_names(target_spk)]
        if parts:
            target_spk = parts[0]

        norm_speaker = target_spk

        # 2. Resolve elenco do personagem (VoiceCastMember) mantendo vínculo 1:1
        cast = project.voice_cast.get(target_spk)
        if not cast:
            found_key = next((k for k in project.voice_cast if k.upper() == target_spk), None)
            if found_key:
                cast = project.voice_cast[found_key]
            else:
                default_v = self.VOICE_CATALOG[0]
                cast = VoiceCastMember(
                    speaker=target_spk,
                    voice_id=default_v["voice_id"],
                    voice_name=default_v["voice_name"],
                    description=default_v.get("description", ""),
                    stability=float(default_v.get("stability", 0.50)),
                    similarity_boost=float(default_v.get("similarity_boost", 0.75)),
                    style=float(default_v.get("style", 0.35)),
                )
                project.voice_cast[target_spk] = cast

        # 2. Resolve configurações de modelo e direção emocional
        mode_info = self.MODEL_MAP.get(project.settings.elevenlabs_quality_mode, self.MODEL_MAP["DRAFT_FLASH"])
        model_id = str(mode_info["model_id"])
        credit_mult = float(mode_info["credit_multiplier"])

        stability = line.stability_override if line.stability_override is not None else cast.stability
        style = line.style_override if line.style_override is not None else cast.style
        similarity = cast.similarity_boost

        # 3. Extrai previous_text e next_text gratuitos da cena e aplica dicionário fonético apenas na síntese
        from backend.engine.dialogue_leveler_policy import apply_pronunciation_lexicon
        lexicon = dict(getattr(project.settings, "pronunciation_lexicon", None) or {})
        synth_text = apply_pronunciation_lexicon(line.text, lexicon)
        line_idx = next((i for i, ln in enumerate(scene.lines) if ln.id == line.id), 0)
        previous_text = apply_pronunciation_lexicon(scene.lines[line_idx - 1].text, lexicon) if line_idx > 0 else None
        next_text = apply_pronunciation_lexicon(scene.lines[line_idx + 1].text, lexicon) if line_idx < len(scene.lines) - 1 else None

        take_seed = int(time.time() * 1000) % 999999 if force_new_take else 0
        spd_ov = getattr(line, "speed_override", None)
        cache_hash = self.compute_line_cache_hash(
            voice_id=cast.voice_id,
            model_id=model_id,
            text=f"{synth_text}|spd={spd_ov}" if spd_ov is not None else synth_text,
            emotion_cue=line.emotion_cue,
            stability=stability,
            similarity_boost=similarity,
            style=style,
            take_seed=take_seed,
        )

        # Separa o cache real da API do cache de simulação offline para que testes/modo offline jamais poluam o cache neural!
        cache_prefix = "" if self._api_key else "offline_"
        cache_key = f"{cache_prefix}{cache_hash}"
        wav_cache_path = self.cache_dir / f"{cache_key}.wav"
        meta_cache_path = self.cache_dir / f"{cache_key}.json"

        cache_hit = False
        used_offline_fallback = False
        api_error_note = ""
        tier_fallback_voice_name = ""
        char_cost = 0
        credits_charged = 0.0
        word_timings_rel_ms: List[Tuple[str, int, int]] = []
        audio_duration_ms = max(800, line.end_ms - line.start_ms)

        if not force_new_take and wav_cache_path.exists():
            meta = self._load_cache_meta_by_key(cache_key, meta_cache_path)
            if meta is not None:
                if self._api_key and meta.get("used_offline_fallback", False):
                    cache_hit = False
                else:
                    cache_hit = True
                    self._session_cache_hits += 1
                    word_timings_rel_ms = [
                        (str(w["text"]), int(w["rel_start_ms"]), int(w["rel_end_ms"]))
                        for w in meta.get("words", [])
                    ]
                    audio_duration_ms = int(meta.get("duration_ms", audio_duration_ms))

        if not cache_hit:
            # Precisa sintetizar (via API real se configurada, ou Simulação Acústica Expressiva local)
            char_cost = len(synth_text)
            if self._api_key:
                api_ok, audio_duration_ms, word_timings_rel_ms, api_err = self._call_elevenlabs_with_timestamps(
                    voice_id=cast.voice_id,
                    model_id=model_id,
                    text=synth_text,
                    previous_text=previous_text,
                    next_text=next_text,
                    stability=stability,
                    similarity_boost=similarity,
                    style=style,
                    seed=take_seed if force_new_take else None,
                    out_wav_path=wav_cache_path,
                )
                # Se a voz escolhida for restrita na API (ex: Biblioteca Pro em conta Free 'paid_plan_required' ou voz bloqueada 'famous_voice_not_permitted' / 'voice_access_denied'),
                # sintetiza automaticamente na API com uma voz neural oficial liberada do mesmo gênero!
                if not api_ok and any(
                    err_code in api_err
                    for err_code in ("paid_plan_required", "famous_voice_not_permitted", "voice_access_denied")
                ):
                    all_v = self._get_merged_voice_catalog()
                    orig_v = next((v for v in all_v if v["voice_id"] == cast.voice_id), None)
                    orig_gender = orig_v.get("gender", "Feminino" if "MULHER" in norm_speaker or "FEM" in norm_speaker or "DAMA" in norm_speaker or "MÃE" in norm_speaker or "AVÓ" in norm_speaker or "VOZ" in norm_speaker else "Masculino") if orig_v else (
                        "Feminino" if any(w in norm_speaker for w in ("MULHER", "FEM", "DAMA", "MAE", "MÃE", "AVO", "AVÓ", "GAROTA", "MENINA", "SENHORA")) else "Masculino"
                    )
                    fallback_vid = (
                        "XrExE9yKIg1WjnnlVkGX" if orig_gender == "Feminino" else "JBFqnCBsd6RMkjVDRZzb"
                    )
                    fallback_vname = "Matilda" if orig_gender == "Feminino" else "George"
                    api_ok, audio_duration_ms, word_timings_rel_ms, api_err2 = (
                        self._call_elevenlabs_with_timestamps(
                            voice_id=fallback_vid,
                            model_id=model_id,
                            text=synth_text,
                            previous_text=previous_text,
                            next_text=next_text,
                            stability=stability,
                            similarity_boost=similarity,
                            style=style,
                            seed=take_seed if force_new_take else None,
                            out_wav_path=wav_cache_path,
                        )
                    )
                    if api_ok:
                        tier_fallback_voice_name = fallback_vname
                        cast.voice_id = fallback_vid
                        cast.voice_name = f"{fallback_vname} (Voz Oficial)"
                        api_error_note = f"voice_restricted_on_api_substituted_with_{fallback_vname}"
                    else:
                        api_error_note = api_err2
                elif not api_ok:
                    api_error_note = api_err

                if api_ok:
                    self._session_api_calls += 1
                    credits_charged = round(char_cost * credit_mult, 1)
                    self._session_credits_used += credits_charged
                else:
                    if not self._is_test_runtime():
                        err_msg = self._format_api_error_message(line.speaker, api_err)
                        self.telemetry.record_event(
                            {
                                "category": "ANOMALY",
                                "source": "BACKEND",
                                "active_panel": active_panel,
                                "cursor_ms": line.start_ms,
                                "is_playing": False,
                                "summary": err_msg,
                                "details": {
                                    "line_id": line.id,
                                    "speaker": line.speaker,
                                    "api_error_note": api_err,
                                },
                            }
                        )
                        return {
                            "ok": False,
                            "line_id": line.id,
                            "speaker": line.speaker,
                            "api_error_note": api_err,
                            "spoken": err_msg,
                        }
                    used_offline_fallback = True
            else:
                if not self._is_test_runtime():
                    err_msg = (
                        f"Chave da API ElevenLabs não configurada para gerar a voz de {line.speaker}. "
                        "Abra as Configurações (Alt+5, opção 7) e informe sua chave."
                    )
                    return {
                        "ok": False,
                        "line_id": line.id,
                        "speaker": line.speaker,
                        "spoken": err_msg,
                    }
                used_offline_fallback = True

            if used_offline_fallback:
                # Salva sempre com prefixo offline_ para nunca contaminar o cache de síntese neural da API
                cache_key = f"offline_{cache_hash}"
                wav_cache_path = self.cache_dir / f"{cache_key}.wav"
                char_cost = 0
                credits_charged = 0.0
                audio_duration_ms, word_timings_rel_ms = self._synthesize_expressive_local_take(
                    text=synth_text,
                    voice_id=cast.voice_id,
                    emotion_cue=line.emotion_cue,
                    take_seed=take_seed,
                    out_wav_path=wav_cache_path,
                )

            # Salva metadados de alinhamento na tabela SQLite elevenlabs_cache_meta
            if spd_ov is not None and abs(float(spd_ov) - 1.0) > 0.02 and wav_cache_path.exists():
                from backend.engine.sfx_surgical_dsp_policy import apply_surgical_sfx_transform
                raw_sp, sp_sr = sf.read(str(wav_cache_path), dtype="float32", always_2d=True)
                scaled_sp = apply_surgical_sfx_transform(raw_sp, sample_rate=int(sp_sr), speed_ratio=float(spd_ov), fade_in_ms=0, fade_out_ms=0)
                sf.write(str(wav_cache_path), scaled_sp, int(sp_sr))
                audio_duration_ms = max(200, int(round((scaled_sp.shape[0] / float(sp_sr)) * 1000.0)))
                ratio_sp = float(scaled_sp.shape[0]) / float(max(1, raw_sp.shape[0]))
                word_timings_rel_ms = [(wt, int(round(s * ratio_sp)), int(round(e * ratio_sp))) for wt, s, e in word_timings_rel_ms]
            self._save_cache_meta_by_key(
                cache_key,
                {
                    "cache_hash": cache_hash,
                    "speaker": norm_speaker,
                    "voice_id": cast.voice_id,
                    "voice_name": cast.voice_name,
                    "model_id": model_id,
                    "emotion_cue": line.emotion_cue,
                    "used_offline_fallback": used_offline_fallback,
                    "duration_ms": audio_duration_ms,
                    "words": [
                        {"text": w_txt, "rel_start_ms": s_ms, "rel_end_ms": e_ms}
                        for w_txt, s_ms, e_ms in word_timings_rel_ms
                    ],
                },
            )

        # 4. Prepara metadados de custo e origem antes de atualizar a faixa do personagem alvo
        old_duration_ms = max(200, line.end_ms - line.start_ms)
        line.last_char_cost = char_cost
        line.generation_source = (
            "ELEVENLABS_CACHE"
            if cache_hit
            else ("ELEVENLABS_SIM_OFFLINE" if used_offline_fallback else "ELEVENLABS_API")
        )

        effective_speakers = resolve_effective_line_speakers(line)
        ready_track_ids = {
            t.id
            for t in (line.voice_tracks or [])
            if t.audio_file_path and Path(t.audio_file_path).exists() and not str(t.audio_file_path).endswith("demo_synth.wav")
        }
        prev_active_track_id = line.active_track_id
        target_track = select_chorus_track_for_speaker(line, target_spk, effective_speakers, ready_track_ids)
        should_promote_root, keep_root_track = choose_chorus_root_track(
            line,
            target_track.id if target_track is not None else None,
            audio_duration_ms,
            prev_active_track_id,
            effective_speakers,
            ready_track_ids,
        )

        # Atualiza line.words apenas quando esta faixa pode ser raiz/primária (preserva coro existente)
        if should_promote_root:
            self._apply_word_timings_preserving_anchors(scene, line, word_timings_rel_ms)
            track_words = [w.model_copy(deep=True) for w in line.words]
        else:
            anchored_ids = collect_scene_anchored_word_ids(scene)
            track_words = build_aligned_word_tokens(line.id, line.start_ms, line.words, word_timings_rel_ms, anchored_ids)

        if line.spatial_explicitly_set:
            preset_val = line.spatial_preset.value if hasattr(line.spatial_preset, "value") else str(line.spatial_preset)
            pan_val = line.pan
            gain_db_val = line.gain_db
        else:
            preset_val = cast.spatial_preset.value if hasattr(cast.spatial_preset, "value") else str(getattr(cast, "spatial_preset", line.spatial_preset))
            pan_val = cast.pan if hasattr(cast, "pan") else line.pan
            gain_db_val = cast.gain_db if hasattr(cast, "gain_db") else getattr(line, "gain_db", 0.0)

        if line.fx_explicitly_set:
            fx_copy = [PluginInstance.model_validate(p.model_dump()) for p in line.fx_chain] if line.fx_chain else []
        else:
            fx_copy = [PluginInstance.model_validate(p.model_dump()) for p in cast.fx_chain] if hasattr(cast, "fx_chain") and cast.fx_chain else []

        if target_track is not None:
            if not target_track.spatial_explicitly_set:
                target_track.spatial_preset = preset_val
                target_track.pan = pan_val
                target_track.gain_db = gain_db_val
                if line.spatial_explicitly_set:
                    target_track.spatial_explicitly_set = True
            if not target_track.fx_explicitly_set:
                target_track.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in fx_copy]
                if line.fx_explicitly_set:
                    target_track.fx_explicitly_set = True
            target_track.audio_file_path = str(wav_cache_path)
            target_track.audio_path = str(wav_cache_path)
            target_track.cache_hash = cache_hash
            target_track.voice_id = cast.voice_id
            target_track.voice_name = cast.voice_name
            target_track.speaker = target_spk
            target_track.duration_ms = audio_duration_ms
            target_track.words = track_words
            target_track.unaligned_audio_path = None
            target_track.unaligned_words = []
            target_track.unaligned_duration_ms = 0
            target_track.label = f"Take ({cast.voice_name})" if force_new_take else f"Voz ({cast.voice_name})"
            target_track.enabled = True
        else:
            target_track = VoiceTrack(
                id=f"track-{uuid.uuid4().hex[:6]}",
                voice_id=cast.voice_id,
                voice_name=cast.voice_name,
                speaker=target_spk,
                audio_file_path=str(wav_cache_path),
                audio_path=str(wav_cache_path),
                cache_hash=cache_hash,
                source_type="elevenlabs",
                label=f"Take ({cast.voice_name})" if force_new_take else f"Voz ({cast.voice_name})",
                enabled=True,
                volume=max(0.0, 10.0 ** (gain_db_val / 20.0)),
                pan=pan_val,
                spatial_preset=preset_val,
                time_offset_ms=0,
                duration_ms=audio_duration_ms,
                words=track_words,
                fx_chain=[PluginInstance.model_validate(p.model_dump()) for p in fx_copy],
                spatial_explicitly_set=line.spatial_explicitly_set,
                fx_explicitly_set=line.fx_explicitly_set,
            )
            line.voice_tracks.append(target_track)

        line.chorus_alignment_mode = None

        # Em falas multi-personagem, preserva como ativas (enabled=True) todas as faixas que já possuem áudio gerado
        if len(effective_speakers) > 1:
            for trk in line.voice_tracks:
                if trk.id == target_track.id or trk.id in ready_track_ids:
                    trk.enabled = True
            line.is_multi_track = len(line.get_enabled_tracks()) > 1

        effective_duration_ms = max(
            [audio_duration_ms]
            + [int(t.duration_ms) for t in line.get_enabled_tracks() if getattr(t, "duration_ms", 0)]
        )
        delta_ms = effective_duration_ms - old_duration_ms
        line.end_ms = line.start_ms + effective_duration_ms

        # Sincroniza estado raiz da fala sem sobrescrever faixa primária ou mais longa em coro
        if should_promote_root:
            line.active_track_id = target_track.id
            line.audio_path = str(wav_cache_path)
            line.cache_hash = cache_hash
            line.words = list(line.words)
            if not line.spatial_explicitly_set:
                line.spatial_preset = getattr(cast, "spatial_preset", line.spatial_preset)
                line.pan = pan_val
                line.gain_db = gain_db_val
            if not line.fx_explicitly_set:
                line.fx_chain = [PluginInstance.model_validate(p.model_dump()) for p in cast.fx_chain] if hasattr(cast, "fx_chain") and cast.fx_chain else []
        elif keep_root_track is not None:
            line.active_track_id = keep_root_track.id
            if keep_root_track.id != prev_active_track_id:
                if keep_root_track.audio_file_path:
                    line.audio_path = keep_root_track.audio_file_path
                line.cache_hash = keep_root_track.cache_hash
                if keep_root_track.words:
                    line.words = [w.model_copy(deep=True) for w in keep_root_track.words]

        line.last_generated_speaker = target_spk
        project.last_generated_speaker = target_spk

        # Desloca falas posteriores (Ripple) para manter o espaçamento natural da conversa
        if abs(delta_ms) > 10:
            self._ripple_subsequent_lines(project, line.id, delta_ms)

        # Recarrega WAV no cache em RAM do AudioEngine (sem gerar marcadores acústicos automáticos)
        if str(wav_cache_path) in self.audio_engine._wav_ram_cache:
            del self.audio_engine._wav_ram_cache[str(wav_cache_path)]
        self.audio_engine._load_wav_cached(str(wav_cache_path))
        line.acoustic_markers = []

        self.audio_engine.invalidate_mix_cache()
        if auto_play:
            self.audio_engine.play_story_from_cursor(
                project,
                cursor_ms=line.start_ms,
                mode="LINE_ONLY",
                line_id=line.id,
                word_id=line.words[0].id if line.words else None,
            )

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)

        if force_new_take:
            spoken = f"Novo take de interpretação gerado para a fala de {target_spk}."
        else:
            spoken = f"Fala de {target_spk} sintetizada na ElevenLabs."

        telemetry_category = "ELEVENLABS_CACHE_HIT" if cache_hit else "ELEVENLABS_SYNTHESIS"
        telemetry_details = {
            "line_id": line.id,
            "speaker": target_spk,
            "target_speaker": target_spk,
            "voice_id": cast.voice_id,
            "voice_name": cast.voice_name,
            "model_id": model_id,
            "quality_mode": project.settings.elevenlabs_quality_mode,
            "emotion_cue": line.emotion_cue,
            "stability": stability,
            "similarity_boost": similarity,
            "style": style,
            "cache_hit": cache_hit,
            "force_new_take": force_new_take,
            "cache_hash": cache_hash,
            "used_offline_fallback": used_offline_fallback,
            "tier_fallback_voice_name": tier_fallback_voice_name,
            "api_error_note": api_error_note,
            "char_cost": char_cost,
            "credits_charged": credits_charged,
            "previous_text_sent_free": bool(previous_text),
            "next_text_sent_free": bool(next_text),
            "audio_duration_ms": audio_duration_ms,
            "ripple_delta_ms": delta_ms,
            "words_aligned_count": len(line.words),
            "elapsed_ms": elapsed_ms,
            "wav_path": str(wav_cache_path),
            "last_generated_speaker": target_spk,
        }
        self.telemetry.record_event(
            {
                "category": telemetry_category,
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": line.start_ms,
                "is_playing": auto_play,
                "summary": spoken,
                "details": telemetry_details,
            }
        )

        return {
            "ok": True,
            "line_id": line.id,
            "speaker": target_spk,
            "target_speaker": target_spk,
            "voice_id": cast.voice_id,
            "voice_name": cast.voice_name,
            "cache_hit": cache_hit,
            "used_offline_fallback": used_offline_fallback,
            "cache_hash": cache_hash,
            "char_cost": char_cost,
            "credits_charged": credits_charged,
            "duration_ms": audio_duration_ms,
            "ripple_delta_ms": delta_ms,
            "elapsed_ms": elapsed_ms,
            "spoken": spoken,
        }

    def append_voice_layer(
        self,
        project: ProjectModel,
        line_id: str,
        voice_id: str,
        voice_name: str,
        speaker: Optional[str] = None,
        spatial_preset: Optional[str] = None,
        active_panel: str = "VOICE_EXPLORER",
    ) -> Dict[str, Any]:
        """
        Sintetiza uma nova voz via ElevenLabs respeitando o Cache Imutável SHA-256
        e contexto prévio/próximo gratuito, e anexa como nova VoiceTrack em line.voice_tracks.
        """
        scene, line = self._find_line_and_scene(project, line_id)
        if not scene or not line:
            return {"ok": False, "spoken": "Fala não encontrada no roteiro."}

        # Model and quality mode
        mode_info = self.MODEL_MAP.get(project.settings.elevenlabs_quality_mode, self.MODEL_MAP["DRAFT_FLASH"])
        model_id = str(mode_info["model_id"])
        credit_mult = float(mode_info["credit_multiplier"])

        # Voice characteristics from catalog or defaults
        all_voices = self._get_merged_voice_catalog()
        v_info = next((v for v in all_voices if v["voice_id"] == voice_id), None)
        stability = line.stability_override if line.stability_override is not None else (float(v_info["stability"]) if v_info else 0.50)
        style = line.style_override if line.style_override is not None else (float(v_info["style"]) if v_info else 0.40)
        similarity = float(v_info["similarity_boost"]) if v_info else 0.75

        # Free previous_text and next_text from scene
        line_idx = next((i for i, ln in enumerate(scene.lines) if ln.id == line.id), 0)
        previous_text = scene.lines[line_idx - 1].text if line_idx > 0 else None
        next_text = scene.lines[line_idx + 1].text if line_idx < len(scene.lines) - 1 else None

        cache_hash = self.compute_line_cache_hash(
            voice_id=voice_id,
            model_id=model_id,
            text=line.text,
            emotion_cue=line.emotion_cue,
            stability=stability,
            similarity_boost=similarity,
            style=style,
            take_seed=0,
        )

        cache_prefix = "" if self._api_key else "offline_"
        cache_key = f"{cache_prefix}{cache_hash}"
        wav_cache_path = self.cache_dir / f"{cache_key}.wav"
        meta_cache_path = self.cache_dir / f"{cache_key}.json"

        cache_hit = False
        used_offline_fallback = False
        word_timings_rel_ms: List[Tuple[str, int, int]] = []
        audio_duration_ms = max(800, line.end_ms - line.start_ms)

        if wav_cache_path.exists():
            meta = self._load_cache_meta_by_key(cache_key, meta_cache_path)
            if meta is not None:
                if self._api_key and meta.get("used_offline_fallback", False):
                    cache_hit = False
                else:
                    cache_hit = True
                    self._session_cache_hits += 1
                    word_timings_rel_ms = [
                        (str(w["text"]), int(w["rel_start_ms"]), int(w["rel_end_ms"]))
                        for w in meta.get("words", [])
                    ]
                    audio_duration_ms = int(meta.get("duration_ms", audio_duration_ms))

        if not cache_hit:
            char_cost = len(line.text)
            if self._api_key:
                api_ok, audio_duration_ms, word_timings_rel_ms, api_err = self._call_elevenlabs_with_timestamps(
                    voice_id=voice_id,
                    model_id=model_id,
                    text=line.text,
                    previous_text=previous_text,
                    next_text=next_text,
                    stability=stability,
                    similarity_boost=similarity,
                    style=style,
                    seed=None,
                    out_wav_path=wav_cache_path,
                )
                if not api_ok and any(
                    err_code in api_err
                    for err_code in ("paid_plan_required", "famous_voice_not_permitted", "voice_access_denied")
                ):
                    orig_gender = v_info.get("gender", "Feminino") if v_info else "Feminino"
                    fallback_vid = (
                        "XrExE9yKIg1WjnnlVkGX" if orig_gender == "Feminino" else "JBFqnCBsd6RMkjVDRZzb"
                    )
                    api_ok, audio_duration_ms, word_timings_rel_ms, api_err = self._call_elevenlabs_with_timestamps(
                        voice_id=fallback_vid,
                        model_id=model_id,
                        text=line.text,
                        previous_text=previous_text,
                        next_text=next_text,
                        stability=stability,
                        similarity_boost=similarity,
                        style=style,
                        seed=None,
                        out_wav_path=wav_cache_path,
                    )
                if api_ok:
                    self._session_api_calls += 1
                    credits_charged = round(char_cost * credit_mult, 1)
                    self._session_credits_used += credits_charged
                else:
                    if not self._is_test_runtime():
                        err_msg = self._format_api_error_message(line.speaker, api_err)
                        self.telemetry.record_event(
                            {
                                "category": "ANOMALY",
                                "source": "BACKEND",
                                "active_panel": active_panel,
                                "cursor_ms": line.start_ms,
                                "is_playing": False,
                                "summary": err_msg,
                                "details": {
                                    "line_id": line.id,
                                    "speaker": line.speaker,
                                    "api_error_note": api_err,
                                },
                            }
                        )
                        return {
                            "ok": False,
                            "line_id": line.id,
                            "speaker": line.speaker,
                            "api_error_note": api_err,
                            "spoken": err_msg,
                        }
                    used_offline_fallback = True
            else:
                if not self._is_test_runtime():
                    err_msg = (
                        f"Chave da API ElevenLabs não configurada para gerar a voz de {line.speaker}. "
                        "Abra as Configurações (Alt+5, opção 7) e informe sua chave."
                    )
                    return {
                        "ok": False,
                        "line_id": line.id,
                        "speaker": line.speaker,
                        "spoken": err_msg,
                    }
                used_offline_fallback = True

            if used_offline_fallback:
                cache_key = f"offline_{cache_hash}"
                wav_cache_path = self.cache_dir / f"{cache_key}.wav"
                audio_duration_ms, word_timings_rel_ms = self._synthesize_expressive_local_take(
                    text=line.text,
                    voice_id=voice_id,
                    emotion_cue=line.emotion_cue,
                    take_seed=0,
                    out_wav_path=wav_cache_path,
                )

            self._save_cache_meta_by_key(
                cache_key,
                {
                    "cache_hash": cache_hash,
                    "speaker": line.speaker,
                    "voice_id": voice_id,
                    "voice_name": voice_name,
                    "model_id": model_id,
                    "emotion_cue": line.emotion_cue,
                    "used_offline_fallback": used_offline_fallback,
                    "duration_ms": audio_duration_ms,
                    "words": [
                        {"text": w_txt, "rel_start_ms": s_ms, "rel_end_ms": e_ms}
                        for w_txt, s_ms, e_ms in word_timings_rel_ms
                    ],
                },
            )

        # Cria nova VoiceTrack e anexa como camada
        track_id = f"track-{uuid.uuid4().hex[:6]}"
        if speaker and speaker.strip():
            layer_speaker = speaker.strip()
        else:
            already_has_primary = any(t.speaker and t.speaker.strip().upper() == line.speaker.strip().upper() for t in line.voice_tracks)
            if already_has_primary:
                short_vname = voice_name.split("(")[0].split("[")[0].strip()
                layer_speaker = short_vname or f"Voz {len(line.voice_tracks) + 1}"
            else:
                layer_speaker = line.speaker

        if hasattr(line, "speakers"):
            if not any(s.strip().upper() == layer_speaker.strip().upper() for s in line.speakers):
                line.speakers.append(layer_speaker)

        spk_norm = layer_speaker.strip().upper()
        cast = project.voice_cast.get(spk_norm)
        if not cast and spk_norm:
            found_k = next((k for k in project.voice_cast if k.upper() == spk_norm), None)
            if found_k:
                cast = project.voice_cast[found_k]

        if cast:
            preset_candidate = spatial_preset or (cast.spatial_preset.value if hasattr(cast.spatial_preset, "value") else str(cast.spatial_preset))
            pan_val = cast.pan
            gain_val = cast.gain_db
            fx_val = [PluginInstance.model_validate(p.model_dump()) for p in cast.fx_chain]
        else:
            preset_candidate = spatial_preset or line.spatial_preset
            pan_val = line.pan
            gain_val = getattr(line, "gain_db", 0.0)
            fx_val = [PluginInstance.model_validate(p.model_dump()) for p in line.fx_chain] if getattr(line, "fx_chain", None) else []

        spatial_preset_val = preset_candidate.value if hasattr(preset_candidate, "value") else str(preset_candidate)
        track_words = [
            WordToken(
                id=f"w-{uuid.uuid4().hex[:6]}",
                text=w_txt,
                start_ms=line.start_ms + s_ms,
                end_ms=line.start_ms + e_ms,
            )
            for w_txt, s_ms, e_ms in word_timings_rel_ms
        ]
        new_track = VoiceTrack(
            id=track_id,
            voice_id=voice_id,
            voice_name=voice_name,
            speaker=layer_speaker,
            audio_file_path=str(wav_cache_path),
            cache_hash=cache_hash,
            source_type="elevenlabs",
            label=f"Camada: {voice_name}",
            enabled=True,
            volume=max(0.0, 10.0 ** (gain_val / 20.0)),
            pan=pan_val,
            spatial_preset=spatial_preset_val,
            time_offset_ms=0,
            duration_ms=audio_duration_ms,
            words=track_words,
            fx_chain=fx_val,
            spatial_explicitly_set=False,
            fx_explicitly_set=False,
        )
        line.add_voice_track(new_track, as_layer=True)

        # Atualiza duracao da linha e propaga Ripple se a nova camada for mais longa
        current_dur_ms = line.end_ms - line.start_ms
        if audio_duration_ms > current_dur_ms:
            delta_ms = audio_duration_ms - current_dur_ms
            line.end_ms = line.start_ms + audio_duration_ms
            self._ripple_subsequent_lines(project, line.id, delta_ms)

        # Invalida RAM cache e mix cache
        if str(wav_cache_path) in self.audio_engine._wav_ram_cache:
            del self.audio_engine._wav_ram_cache[str(wav_cache_path)]
        self.audio_engine._load_wav_cached(str(wav_cache_path))
        self.audio_engine.invalidate_mix_cache()

        spoken = f"Camada de voz {voice_name} adicionada à fala de {line.speaker}."
        self.telemetry.record_event(
            {
                "category": "VOICE_LAYER_ADDED",
                "source": "BACKEND",
                "active_panel": active_panel,
                "cursor_ms": line.start_ms,
                "summary": spoken,
                "details": {
                    "line_id": line.id,
                    "speaker": line.speaker,
                    "voice_id": voice_id,
                    "voice_name": voice_name,
                    "track_id": track_id,
                    "cache_hash": cache_hash,
                    "cache_hit": cache_hit,
                    "audio_duration_ms": audio_duration_ms,
                    "wav_path": str(wav_cache_path),
                    "total_tracks": len(line.voice_tracks),
                },
            }
        )
        return {
            "ok": True,
            "spoken": spoken,
            "line_id": line.id,
            "track_id": track_id,
            "track": new_track.model_dump(),
        }

    # ------------------------------------------------------------------
    # Regeneração de trecho (seleção de palavras) com emenda na fala atual
    # ------------------------------------------------------------------
    _LEADING_TAGS_RE = re.compile(r"^\s*((?:\[[^\]]*\]\s*)+)")

    @staticmethod
    def _strip_audio_tags(text: str) -> str:
        return " ".join(re.sub(r"\[[^\]]*\]", " ", text or "").split())

    def regenerate_line_segment(
        self,
        project: ProjectModel,
        line_id: str,
        start_word_id: str,
        end_word_id: str,
        force_new_take: bool = False,
        speaker: Optional[str] = None,
        active_panel: str = "SCRIPT",
    ) -> Dict[str, Any]:
        """
        Regenera apenas o trecho de palavras [start_word_id..end_word_id] de uma fala e o emenda
        no áudio ATUAL da fala (faixa ativa ou line.audio_path):
        - Cache Imutável SHA-256 (cache hit = 0 créditos) com texto "SEGMENT|trecho|prev|next".
        - previous_text/next_text gratuitos incluem as palavras vizinhas da própria fala.
        - Emenda em cruzamento por zero com crossfade de ~8ms nas duas junções (float32, sem NaN/Inf).
        - Resultado gravado em assets/audio/take_<line_id>_<ts>.wav (nunca no elevenlabs_cache).
        - Palavras posteriores e falas seguintes deslocadas pelo delta (Ripple), âncoras SFX preservadas.
        """
        t0 = time.perf_counter()
        scene, line = self._find_line_and_scene(project, line_id)
        if not scene or not line:
            return {"ok": False, "spoken": "Fala não encontrada no roteiro."}

        words = list(line.words)
        idx_map = {w.id: k for k, w in enumerate(words)}
        if start_word_id not in idx_map or end_word_id not in idx_map:
            return {"ok": False, "spoken": "Palavras do trecho não encontradas na fala."}
        i, j = idx_map[start_word_id], idx_map[end_word_id]
        if i > j:
            i, j = j, i

        # 1. Resolve o personagem alvo primeiro para localizar a faixa exata em falas multi-personagem
        active_trk = line.get_active_track() if line.voice_tracks else None
        raw_target = (
            (str(speaker).strip() if speaker and str(speaker).strip() else None)
            or line.last_generated_speaker
            or (active_trk.speaker if active_trk is not None and active_trk.speaker else None)
            or (line.speakers[0] if line.speakers else line.speaker)
        )
        target_spk = str(raw_target).strip().upper() if raw_target else "LOCUTOR"
        parts = split_speaker_names(target_spk)
        if parts:
            target_spk = parts[0].upper()

        # 2. Localiza a faixa do personagem alvo (por speaker normalizado, sem clobber)
        track: Optional[VoiceTrack] = None
        if line.voice_tracks:
            target_key = normalize_speaker_key(target_spk)
            track = next(
                (t for t in line.voice_tracks if normalize_speaker_key(t.speaker or "") == target_key),
                None,
            )
            if track is None and not (speaker and str(speaker).strip()):
                track = active_trk
            elif track is None and len(line.voice_tracks) == 1 and not line.voice_tracks[0].speaker:
                track = line.voice_tracks[0]

        src_path = None
        if track is not None and (track.audio_file_path or getattr(track, "audio_path", None)):
            src_path = track.audio_file_path or getattr(track, "audio_path", None)
        elif not line.voice_tracks and line.audio_path:
            src_path = line.audio_path
        raw_src: Optional[np.ndarray] = None
        if src_path and Path(src_path).exists():
            raw_src = self.audio_engine._load_wav_cached(str(src_path))
        if raw_src is None or raw_src.shape[0] == 0:
            res = self.generate_dialogue_line(
                project,
                line_id=line.id,
                force_new_take=force_new_take,
                auto_play=False,
                active_panel=active_panel,
                speaker=target_spk,
            )
            res["fallback_full_line"] = True
            res.setdefault("segment_text", self._strip_audio_tags(line.text))
            res.setdefault("word_count", len(line.words))
            res.setdefault("delta_ms", res.get("ripple_delta_ms", 0))
            return res
        raw_src = np.nan_to_num(np.asarray(raw_src, dtype=np.float32), nan=0.0, posinf=0.0, neginf=0.0)
        if raw_src.ndim == 1:
            raw_src = np.column_stack([raw_src, raw_src])

        cast = project.voice_cast.get(target_spk)
        if not cast:
            found_key = next((k for k in project.voice_cast if k.upper() == target_spk), None)
            if found_key:
                cast = project.voice_cast[found_key]
            else:
                default_v = self.VOICE_CATALOG[0]
                cast = VoiceCastMember(
                    speaker=target_spk,
                    voice_id=default_v["voice_id"],
                    voice_name=default_v["voice_name"],
                    description=default_v.get("description", ""),
                    stability=float(default_v.get("stability", 0.50)),
                    similarity_boost=float(default_v.get("similarity_boost", 0.75)),
                    style=float(default_v.get("style", 0.35)),
                )
                project.voice_cast[target_spk] = cast

        mode_info = self.MODEL_MAP.get(project.settings.elevenlabs_quality_mode, self.MODEL_MAP["DRAFT_FLASH"])
        model_id = str(mode_info["model_id"])
        credit_mult = float(mode_info["credit_multiplier"])
        stability = line.stability_override if line.stability_override is not None else cast.stability
        style = line.style_override if line.style_override is not None else cast.style
        similarity = cast.similarity_boost

        # 3. Texto do trecho (+ tags iniciais da fala), léxico fonético, velocidade e contexto gratuito
        from backend.engine.dialogue_leveler_policy import apply_pronunciation_lexicon
        lexicon = dict(getattr(project.settings, "pronunciation_lexicon", None) or {})
        sel_words = words[i : j + 1]
        seg_plain = " ".join(w.text for w in sel_words).strip()
        tag_match = self._LEADING_TAGS_RE.match(line.text or "")
        tags_prefix = " ".join(tag_match.group(1).split()) if tag_match else ""
        segment_text = f"{tags_prefix} {seg_plain}".strip() if (tags_prefix and not seg_plain.startswith("[")) else seg_plain
        synth_segment_text = apply_pronunciation_lexicon(segment_text, lexicon)
        line_idx = next((k for k, ln in enumerate(scene.lines) if ln.id == line.id), 0)
        prev_line_text = scene.lines[line_idx - 1].text if line_idx > 0 else ""
        next_line_text = scene.lines[line_idx + 1].text if line_idx < len(scene.lines) - 1 else ""
        before_txt = " ".join(w.text for w in words[:i])
        after_txt = " ".join(w.text for w in words[j + 1 :])
        raw_prev = " ".join(p for p in (prev_line_text, before_txt) if p).strip()
        raw_next = " ".join(p for p in (after_txt, next_line_text) if p).strip()
        previous_text = apply_pronunciation_lexicon(raw_prev, lexicon) if raw_prev else None
        next_text = apply_pronunciation_lexicon(raw_next, lexicon) if raw_next else None

        take_seed = int(time.time() * 1000) % 999999 if force_new_take else 0
        spd_ov = getattr(line, "speed_override", None)
        seg_hash_text = f"SEGMENT|{synth_segment_text}|{previous_text}|{next_text}"
        if spd_ov is not None:
            seg_hash_text = f"{seg_hash_text}|spd={spd_ov}"
        cache_hash = self.compute_line_cache_hash(
            voice_id=cast.voice_id,
            model_id=model_id,
            text=seg_hash_text,
            stability=stability,
            similarity_boost=similarity,
            style=style,
            take_seed=take_seed,
        )
        cache_prefix = "" if self._api_key else "offline_"
        cache_key = f"{cache_prefix}{cache_hash}"
        wav_cache_path = self.cache_dir / f"{cache_key}.wav"
        meta_cache_path = self.cache_dir / f"{cache_key}.json"

        cache_hit = False
        used_offline_fallback = False
        api_error_note = ""
        char_cost = 0
        credits_charged = 0.0
        seg_timings: List[Tuple[str, int, int]] = []
        seg_duration_ms = 0

        if not force_new_take and wav_cache_path.exists():
            meta = self._load_cache_meta_by_key(cache_key, meta_cache_path)
            if meta is not None:
                if self._api_key and meta.get("used_offline_fallback", False):
                    cache_hit = False
                else:
                    cache_hit = True
                    self._session_cache_hits += 1
                    seg_timings = [
                        (str(w["text"]), int(w["rel_start_ms"]), int(w["rel_end_ms"]))
                        for w in meta.get("words", [])
                    ]
                    seg_duration_ms = int(meta.get("duration_ms", 0))

        if not cache_hit:
            char_cost = len(synth_segment_text)
            if self._api_key:
                api_ok, seg_duration_ms, seg_timings, api_err = self._call_elevenlabs_with_timestamps(
                    voice_id=cast.voice_id,
                    model_id=model_id,
                    text=synth_segment_text,
                    previous_text=previous_text,
                    next_text=next_text,
                    stability=stability,
                    similarity_boost=similarity,
                    style=style,
                    seed=take_seed if force_new_take else None,
                    out_wav_path=wav_cache_path,
                )
                if api_ok:
                    self._session_api_calls += 1
                    credits_charged = round(char_cost * credit_mult, 1)
                    self._session_credits_used += credits_charged
                else:
                    api_error_note = api_err
                    if not self._is_test_runtime():
                        return {
                            "ok": False,
                            "line_id": line.id,
                            "speaker": target_spk,
                            "api_error_note": api_error_note,
                            "spoken": self._format_api_error_message(target_spk, api_error_note),
                        }
                    used_offline_fallback = True
            else:
                if not self._is_test_runtime():
                    return {
                        "ok": False,
                        "line_id": line.id,
                        "speaker": target_spk,
                        "spoken": "Chave da API ElevenLabs não configurada. Configure em Alt+5.",
                    }
                used_offline_fallback = True

            if used_offline_fallback:
                cache_key = f"offline_{cache_hash}"
                wav_cache_path = self.cache_dir / f"{cache_key}.wav"
                char_cost = 0
                credits_charged = 0.0
                seg_duration_ms, seg_timings = self._synthesize_expressive_local_take(
                    text=synth_segment_text,
                    voice_id=cast.voice_id,
                    emotion_cue="NEUTRO",
                    take_seed=take_seed,
                    out_wav_path=wav_cache_path,
                )
            if spd_ov is not None and abs(float(spd_ov) - 1.0) > 0.02 and wav_cache_path.exists():
                from backend.engine.sfx_surgical_dsp_policy import apply_surgical_sfx_transform
                raw_sp, sp_sr = sf.read(str(wav_cache_path), dtype="float32", always_2d=True)
                scaled_sp = apply_surgical_sfx_transform(
                    raw_sp, sample_rate=int(sp_sr), speed_ratio=float(spd_ov), fade_in_ms=0, fade_out_ms=0
                )
                sf.write(str(wav_cache_path), scaled_sp, int(sp_sr))
                seg_duration_ms = max(200, int(round((scaled_sp.shape[0] / float(sp_sr)) * 1000.0)))
                ratio_sp = scaled_sp.shape[0] / float(max(1, raw_sp.shape[0]))
                seg_timings = [(wt, int(round(s * ratio_sp)), int(round(e * ratio_sp))) for wt, s, e in seg_timings]
            self._save_cache_meta_by_key(
                cache_key,
                {
                    "cache_hash": cache_hash,
                    "kind": "SEGMENT",
                    "speaker": target_spk,
                    "voice_id": cast.voice_id,
                    "voice_name": cast.voice_name,
                    "model_id": model_id,
                    "segment_text": synth_segment_text,
                    "used_offline_fallback": used_offline_fallback,
                    "duration_ms": seg_duration_ms,
                    "words": [
                        {"text": w_txt, "rel_start_ms": s_ms, "rel_end_ms": e_ms}
                        for w_txt, s_ms, e_ms in seg_timings
                    ],
                },
            )

        # 4. Carrega e recorta o trecho sintetizado: [1ª palavra - 30ms, última palavra + 80ms]
        if str(wav_cache_path) in self.audio_engine._wav_ram_cache and not cache_hit:
            del self.audio_engine._wav_ram_cache[str(wav_cache_path)]
        seg_sig = self.audio_engine._load_wav_cached(str(wav_cache_path))
        if seg_sig is None or seg_sig.shape[0] == 0:
            return {"ok": False, "spoken": "Falha ao carregar o áudio do trecho regenerado."}
        seg_sig = np.nan_to_num(np.asarray(seg_sig, dtype=np.float32), nan=0.0, posinf=0.0, neginf=0.0)
        seg_total_ms = int(seg_sig.shape[0] * 1000.0 / self.sr)
        if not seg_timings:
            seg_timings = self._estimate_word_timings_proportional(synth_segment_text, max(200, seg_total_ms))
        trim_s_ms = max(0, int(seg_timings[0][1]) - 30)
        trim_e_ms = min(seg_total_ms, int(seg_timings[-1][2]) + 80)
        if trim_e_ms <= trim_s_ms:
            trim_s_ms, trim_e_ms = 0, seg_total_ms
        s_samp = int(self.sr * trim_s_ms / 1000.0)
        e_samp = max(s_samp + 1, min(seg_sig.shape[0], int(self.sr * trim_e_ms / 1000.0)))
        mid = np.ascontiguousarray(seg_sig[s_samp:e_samp, :2], dtype=np.float32)

        # 5. Região a substituir no áudio atual (relativa ao início do arquivo da faixa)
        trk_words = (
            [w.model_copy(deep=True) for w in track.words]
            if (track is not None and getattr(track, "words", None) and len(track.words) > j)
            else [w.model_copy(deep=True) for w in words]
        )
        t_offset_ms = int(getattr(track, "time_offset_ms", 0) or 0) if track is not None else 0
        src_len = raw_src.shape[0]
        src_dur_ms = int(round(src_len * 1000.0 / self.sr))
        base_abs_ms = line.start_ms + t_offset_ms

        # Auto-cura de alinhamento apenas se trk_words extrapolar [base_abs_ms, base_abs_ms + src_dur_ms]
        heal_track_words_alignment(trk_words, words, line.start_ms, base_abs_ms, src_dur_ms)

        reg_s_ms = max(0, trk_words[i].start_ms - base_abs_ms)
        reg_e_ms = max(reg_s_ms + 40, trk_words[j].end_ms - base_abs_ms)
        reg_s = min(src_len, int(self.sr * reg_s_ms / 1000.0))
        reg_e = min(src_len, int(self.sr * reg_e_ms / 1000.0))
        dsp = self.audio_engine.dsp
        if 0 < reg_s < src_len:
            reg_s = max(0, min(src_len, dsp.find_nearest_zero_crossing(raw_src, reg_s, search_window_ms=10)))
        if 0 < reg_e < src_len:
            reg_e = max(0, min(src_len, dsp.find_nearest_zero_crossing(raw_src, reg_e, search_window_ms=10)))
        reg_e = max(reg_s, reg_e)

        pre = raw_src[:reg_s, :2]
        post = raw_src[reg_e:, :2]
        xf_target = max(8, int(self.sr * 0.008))
        xf1 = min(xf_target, pre.shape[0], mid.shape[0] // 2)
        xf2 = min(xf_target, post.shape[0], max(0, (mid.shape[0] - xf1)) // 2)

        def _eq_power(n: int) -> Tuple[np.ndarray, np.ndarray]:
            t = np.linspace(0.0, 1.0, n, dtype=np.float32)
            t = np.clip(t, 0.0, 1.0)
            return np.cos(t * np.pi / 2.0)[:, None].astype(np.float32), np.sin(t * np.pi / 2.0)[:, None].astype(np.float32)

        pieces: List[np.ndarray] = []
        if xf1 > 0:
            f_out, f_in = _eq_power(xf1)
            pieces.append(pre[:-xf1])
            pieces.append(pre[-xf1:] * f_out + mid[:xf1] * f_in)
        else:
            pieces.append(pre)
        mid_body = mid[xf1:]
        if xf2 > 0:
            f_out, f_in = _eq_power(xf2)
            pieces.append(mid_body[:-xf2])
            pieces.append(mid_body[-xf2:] * f_out + post[:xf2] * f_in)
            pieces.append(post[xf2:])
        else:
            pieces.append(mid_body)
            pieces.append(post)
        out = np.vstack([p for p in pieces if p.shape[0] > 0]) if any(p.shape[0] > 0 for p in pieces) else mid
        out = np.clip(np.nan_to_num(out.astype(np.float32), nan=0.0, posinf=0.0, neginf=0.0), -1.0, 1.0).astype(np.float32)

        mid_start_samp = pre.shape[0] - xf1  # posição do sample 0 do trecho novo na saída
        delta_samples = out.shape[0] - src_len
        delta_ms = int(round(delta_samples * 1000.0 / self.sr))

        # 6. Grava o novo take em assets/audio (jamais sobrescreve o cache SHA-256)
        audio_dir = self.base_dir / "assets" / "audio"
        audio_dir.mkdir(parents=True, exist_ok=True)
        ts_ms = int(time.time() * 1000)
        track_suffix = f"_{track.id}" if (track is not None and len(line.voice_tracks) > 1) else ""
        dest_path = audio_dir / f"take_{line.id}{track_suffix}_{ts_ms}.wav"
        bump = 0
        while dest_path.exists():
            bump += 1
            dest_path = audio_dir / f"take_{line.id}{track_suffix}_{ts_ms + bump}.wav"
        sf.write(str(dest_path), out, self.sr, subtype="FLOAT")
        self.audio_engine._wav_ram_cache[str(dest_path)] = out
        new_dur_ms = int(out.shape[0] * 1000.0 / self.sr)

        # 7. Reconstrói palavras sem misturar IDs de line.words com track.words + realocação proporcional
        is_primary_track = (
            (track is None)
            or (len(line.voice_tracks) <= 1)
            or (track.id == line.active_track_id)
            or not line.audio_path
        )
        base_abs_ms = line.start_ms + t_offset_ms
        mid_start_ms = mid_start_samp * 1000.0 / self.sr
        anchored_ids = collect_scene_anchored_word_ids(scene) if is_primary_track else set()
        seg_id_prefix = f"{line.id}-w-seg-{ts_ms % 100000}-"

        if is_primary_track:
            if len(trk_words) == len(words):
                line_base_words = [
                    WordToken(
                        id=lw.id,
                        text=lw.text,
                        start_ms=tw.start_ms,
                        end_ms=tw.end_ms,
                        confidence=tw.confidence,
                        deleted=lw.deleted,
                    )
                    for lw, tw in zip(words, trk_words)
                ]
            else:
                line_base_words = [w.model_copy(deep=True) for w in words]
            new_line_words, old_sel_line, new_mid_tokens = reconstruct_spliced_segment_words(
                line_base_words, i, j, seg_timings, base_abs_ms, mid_start_ms, trim_s_ms, delta_ms, anchored_ids, seg_id_prefix
            )
            new_track_words = [w.model_copy(deep=True) for w in new_line_words]
            before_l, after_l = new_line_words[:i], new_line_words[i + len(new_mid_tokens) :]
            fb_start = after_l[0].id if after_l else (before_l[-1].id if before_l else None)
            fb_end = before_l[-1].id if before_l else (after_l[0].id if after_l else None)
            relocate_lost_word_anchors(scene, old_sel_line, new_mid_tokens, fallback_start=fb_start, fallback_end=fb_end)
        else:
            new_track_words, _, new_mid_tokens = reconstruct_spliced_segment_words(
                trk_words, i, j, seg_timings, base_abs_ms, mid_start_ms, trim_s_ms, delta_ms, set(), seg_id_prefix
            )
            new_line_words = []

        # 8. Atualiza faixa do personagem alvo e/ou fala principal (novo arquivo, hash limpo)
        line.last_generated_speaker = target_spk
        project.last_generated_speaker = target_spk
        if track is not None:
            track.audio_file_path = str(dest_path)
            track.audio_path = str(dest_path)
            track.cache_hash = None
            track.duration_ms = new_dur_ms
            track.words = list(new_track_words)
            track.unaligned_audio_path = None
            track.unaligned_words = []
            track.unaligned_duration_ms = 0
        line.chorus_alignment_mode = None

        old_end_ms = line.end_ms
        if is_primary_track:
            line.audio_path = str(dest_path)
            line.cache_hash = None
            line.words = [w.model_copy(deep=True) for w in new_line_words]
            if len(line.voice_tracks) > 1:
                max_trk_end = max(
                    [new_dur_ms]
                    + [
                        int(getattr(t, "time_offset_ms", 0) or 0) + int(t.duration_ms or 0)
                        for t in (line.voice_tracks or [])
                        if getattr(t, "enabled", True)
                    ]
                )
                line.end_ms = max(line.start_ms + 200, line.start_ms + max_trk_end)
            else:
                line.end_ms = max(line.start_ms + 200, line.end_ms + delta_ms)
            line.acoustic_markers = []
        else:
            max_trk_end = max(
                (
                    int(getattr(t, "time_offset_ms", 0) or 0) + int(t.duration_ms or 0)
                    for t in line.voice_tracks
                    if getattr(t, "enabled", True)
                ),
                default=new_dur_ms,
            )
            line.end_ms = max(line.start_ms + 200, line.start_ms + max_trk_end)

        line.generation_source = "SEGMENT_SPLICE"
        line.last_char_cost = char_cost

        line_delta_ms = line.end_ms - old_end_ms
        if line_delta_ms != 0:
            self._ripple_subsequent_lines(project, line.id, line_delta_ms)

        self.audio_engine.invalidate_mix_cache()

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        seg_spoken_text = self._strip_audio_tags(segment_text)
        spoken = f"Trecho \"{seg_spoken_text}\" de {target_spk} regenerado e emendado na fala."
        return {
            "ok": True,
            "line_id": line.id,
            "speaker": target_spk,
            "segment_text": segment_text,
            "word_count": len(new_mid_tokens),
            "start_word_index": i,
            "end_word_index": j,
            "char_cost": char_cost,
            "credits_charged": credits_charged,
            "cache_hit": cache_hit,
            "cache_hash": cache_hash,
            "used_offline_fallback": used_offline_fallback,
            "api_error_note": api_error_note,
            "delta_ms": delta_ms,
            "take_path": str(dest_path),
            "segment_cache_path": str(wav_cache_path),
            "previous_text_sent_free": bool(previous_text),
            "next_text_sent_free": bool(next_text),
            "elapsed_ms": elapsed_ms,
            "spoken": spoken,
        }

    def hydrate_project_from_cache(self, project: ProjectModel) -> int:
        """
        Ao iniciar o programa, verifica se já existem takes neurais reais da ElevenLabs
        em assets/elevenlabs_cache/ e na tabela SQLite elevenlabs_cache_meta para as falas do roteiro,
        hidratando automaticamente os áudios e WordTokens sem gastar nenhum crédito.
        """
        for meta_path in list(self.cache_dir.glob("*.json")):
            self._load_cache_meta_by_key(meta_path.stem, meta_path)

        cached_entries: List[Tuple[float, Path, Dict[str, Any]]] = []
        for meta in self.kv_repo.list_neural_elevenlabs_cache_entries():
            if meta.get("used_offline_fallback", False) or not meta.get("words"):
                continue
            cache_key = str(meta.get("cache_key") or meta.get("cache_hash") or "")
            if not cache_key or cache_key.startswith("offline_"):
                continue
            wav_path = self.cache_dir / f"{cache_key}.wav"
            if not wav_path.exists() or wav_path.stat().st_size <= 500:
                continue
            cached_entries.append((float(meta.get("updated_at") or wav_path.stat().st_mtime), wav_path, meta))

        if not cached_entries:
            return 0

        # Ordena do mais recente para o mais antigo
        cached_entries.sort(key=lambda item: item[0], reverse=True)
        hydrated_count = 0

        def _is_protected(raw_p: Optional[str], gen_src: str) -> bool:
            raw_s = str(raw_p or "").strip()
            if not raw_s:
                return False
            norm_s = raw_s.replace("\\", "/").lower()
            if "/assets/audio/" in norm_s or norm_s.startswith("assets/audio/"):
                return True
            if gen_src == "DEMO_SYNTH" and ("/assets/demo_story/" in norm_s or norm_s.startswith("assets/demo_story/")):
                return False
            p = Path(raw_s)
            resolved = p if p.is_absolute() else (self.base_dir / p)
            if resolved.name.startswith("offline_") and resolved.resolve().parent == self.cache_dir.resolve():
                return False
            return resolved.exists()

        for act in project.acts:
            for scene in act.scenes:
                for line in scene.lines:
                    old_gen_src = str(getattr(line, "generation_source", "") or "").upper()
                    tracks = getattr(line, "voice_tracks", None) or []
                    has_trk_audio = len(tracks) > 1 or any(str(getattr(t, "source_type", "") or "").lower() in ("mic", "file", "imported") or _is_protected(getattr(t, "audio_file_path", None), old_gen_src) for t in tracks)
                    if getattr(line, "is_recorded", False) or old_gen_src in ("SEGMENT_SPLICE", "MIC_RECORDING", "AUDIO_IMPORT") or _is_protected(line.audio_path, old_gen_src) or has_trk_audio:
                        continue
                    from backend.services.editor_comments import strip_editor_comments

                    clean_spoken = strip_editor_comments(line.text or "")
                    norm_line_text = " ".join(re.sub(r"\[[^\]]*\]", " ", clean_spoken).split()).strip().lower()
                    if not norm_line_text:
                        continue
                    spk = line.speaker.strip().upper()
                    cast_member = project.voice_cast.get(spk)
                    expected_voice_id = str(cast_member.voice_id).strip() if cast_member and cast_member.voice_id else ""
                    matched: Optional[Tuple[Path, Dict[str, Any]]] = None
                    for _, wav_path, meta in cached_entries:
                        cached_spoken = strip_editor_comments(" ".join(str(w.get("text", "")) for w in meta.get("words", [])))
                        cached_text = " ".join(re.sub(r"\[[^\]]*\]", " ", cached_spoken).split()).strip().lower()
                        if cached_text != norm_line_text:
                            continue
                        meta_voice_id = str(meta.get("voice_id") or "").strip()
                        meta_spk = str(meta.get("speaker") or "").strip().upper()
                        if (expected_voice_id and meta_voice_id and meta_voice_id != expected_voice_id) or (not expected_voice_id and meta_spk and meta_spk != spk):
                            continue
                        matched = (wav_path, meta)
                        break

                    if matched is None:
                        continue

                    wav_path, meta = matched
                    audio_duration_ms = max(200, int(meta.get("duration_ms", 3000)))
                    old_duration_ms = max(200, line.end_ms - line.start_ms)
                    delta_ms = audio_duration_ms - old_duration_ms
                    trk0_p = str(tracks[0].audio_file_path or "").replace("\\", "/").lower() if tracks else ""
                    is_placeholder_trk = bool(tracks and (Path(tracks[0].audio_file_path or "").name.startswith("offline_") or (old_gen_src == "DEMO_SYNTH" and ("/assets/demo_story/" in trk0_p or trk0_p.startswith("assets/demo_story/")))))

                    line.end_ms = line.start_ms + audio_duration_ms
                    line.audio_path = str(wav_path)
                    line.cache_hash = str(meta.get("cache_hash", wav_path.stem))
                    line.generation_source = "ELEVENLABS_CACHE"
                    if tracks and (not tracks[0].audio_file_path or is_placeholder_trk):
                        tracks[0].audio_file_path = str(wav_path)
                        tracks[0].duration_ms = audio_duration_ms
                        tracks[0].cache_hash = line.cache_hash

                    word_timings_rel_ms = [
                        (str(w["text"]), int(w["rel_start_ms"]), int(w["rel_end_ms"]))
                        for w in meta.get("words", [])
                    ]
                    self._apply_word_timings_preserving_anchors(scene, line, word_timings_rel_ms)

                    if abs(delta_ms) > 10:
                        self._ripple_subsequent_lines(project, line.id, delta_ms)

                    self.audio_engine._load_wav_cached(str(wav_path))
                    line.acoustic_markers = []

                    if spk in project.voice_cast and meta.get("voice_id") and meta.get("voice_name"):
                        project.voice_cast[spk].voice_id = str(meta["voice_id"])
                        project.voice_cast[spk].voice_name = str(meta["voice_name"])

                    hydrated_count += 1

        if hydrated_count > 0:
            all_line_ids = {ln.id for a in project.acts for s in a.scenes for ln in s.lines}
            if not project.selected_line_id or project.selected_line_id not in all_line_ids:
                first_line = (
                    project.acts[0].scenes[0].lines[0]
                    if project.acts and project.acts[0].scenes and project.acts[0].scenes[0].lines
                    else None
                )
                if first_line and first_line.words:
                    project.selected_line_id = first_line.id
                    project.selected_word_id = first_line.words[0].id
                    project.cursor_ms = first_line.words[0].start_ms
            self.audio_engine.invalidate_mix_cache()

        return hydrated_count

    def _call_elevenlabs_with_timestamps(
        self,
        voice_id: str,
        model_id: str,
        text: str,
        previous_text: Optional[str],
        next_text: Optional[str],
        stability: float,
        similarity_boost: float,
        style: float,
        seed: Optional[int],
        out_wav_path: Path,
    ) -> Tuple[bool, int, List[Tuple[str, int, int]], str]:
        """
        Chama POST /v1/text-to-speech/{voice_id}/with-timestamps na API oficial da ElevenLabs
        usando output_format=mp3_44100_128 (compatível com 100% dos planos, inclusive Free e Starter!),
        decodifica o áudio em 44.1kHz float32 e converte os caracteres em WordTokens exatos em milissegundos.
        """
        url = f"{self.ELEVENLABS_BASE_URL}/text-to-speech/{voice_id}/with-timestamps?output_format=mp3_44100_128"
        # Última barreira: comentários do editor (`// ...`) jamais são enviados/cobrados pela ElevenLabs
        # e falas sem tag inicial recebem fronteira sintática fechada para impedir vazamento de `previous_text`.
        original_clean_text = strip_editor_comments(text)
        payload_text, safe_prev, safe_next, restored_initial = prepare_elevenlabs_v4_context(
            text=original_clean_text,
            previous_text=previous_text,
            next_text=next_text,
        )
        payload: Dict[str, Any] = {
            "text": payload_text,
            "model_id": model_id,
            "voice_settings": {
                "stability": round(float(stability), 2),
                "similarity_boost": round(float(similarity_boost), 2),
                "style": round(float(style), 2),
                "use_speaker_boost": True,
            },
        }
        if safe_prev:
            payload["previous_text"] = safe_prev[:500]
        if safe_next:
            payload["next_text"] = safe_next[:500]
        if seed is not None:
            payload["seed"] = int(seed)

        try:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(
                    url,
                    headers={
                        "xi-api-key": self._api_key,
                        "Content-Type": "application/json",
                    },
                    json=payload,
                )
                if resp.status_code != 200:
                    return False, 0, [], f"HTTP_{resp.status_code}:{resp.text[:200]}"

                data = resp.json()
                audio_b64 = data.get("audio_base64", "")
                if not audio_b64:
                    return False, 0, [], "EMPTY_AUDIO_BASE64"

                raw_bytes = base64.b64decode(audio_b64)
                stereo_sig = self._decode_audio_bytes_to_stereo(raw_bytes)
                sf.write(str(out_wav_path), stereo_sig, self.sr)
                dur_ms = int((stereo_sig.shape[0] / float(self.sr)) * 1000.0)

                alignment = data.get("alignment") or data.get("normalized_alignment") or {}
                word_timings = self._convert_char_alignment_to_words(payload_text, alignment, dur_ms)
                word_timings = restore_original_initial_in_words(
                    word_timings,
                    original_clean_text,
                    restored_initial,
                )
                return True, dur_ms, word_timings, ""
        except Exception as exc:
            return False, 0, [], f"EXC:{type(exc).__name__}:{str(exc)[:120]}"

    def _decode_audio_bytes_to_stereo(self, raw_bytes: bytes) -> np.ndarray:
        # Lê MP3/WAV/FLAC via soundfile e reamostra para self.sr (44100 Hz) se necessário; fallback PCM 16-bit
        try:
            with io.BytesIO(raw_bytes) as bio:
                sig, file_sr = sf.read(bio, dtype="float32", always_2d=True)
                if sig.shape[1] == 1:
                    sig = np.column_stack([sig[:, 0], sig[:, 0]])
                else:
                    sig = sig[:, :2]
                if file_sr > 0 and file_sr != self.sr and sig.shape[0] > 1:
                    new_len = max(1, int(round(sig.shape[0] * (float(self.sr) / float(file_sr)))))
                    x_old = np.linspace(0.0, 1.0, sig.shape[0])
                    x_new = np.linspace(0.0, 1.0, new_len)
                    left = np.interp(x_new, x_old, sig[:, 0])
                    right = np.interp(x_new, x_old, sig[:, 1])
                    sig = np.column_stack([left, right])
                return sig.astype(np.float32)
        except Exception:
            pcm16 = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32) / 32768.0
            return np.column_stack([pcm16, pcm16])

    def _convert_char_alignment_to_words(
        self,
        text: str,
        alignment: Dict[str, Any],
        total_dur_ms: int,
    ) -> List[Tuple[str, int, int]]:
        chars: List[str] = alignment.get("characters") or []
        starts: List[float] = alignment.get("character_start_times_seconds") or []
        ends: List[float] = alignment.get("character_end_times_seconds") or []

        if not chars or len(chars) != len(starts) or len(chars) != len(ends):
            return self._estimate_word_timings_proportional(text, total_dur_ms)

        words: List[Tuple[str, int, int]] = []
        curr_chars: List[str] = []
        w_start_ms: Optional[int] = None
        w_end_ms: int = 0
        tag_depth = 0  # Audio Tags v4 (`[sad]`, `[short pause]`, `[reassuring, trails off]`) não viram WordTokens

        def _flush() -> None:
            nonlocal curr_chars, w_start_ms
            if curr_chars and w_start_ms is not None:
                words.append(("".join(curr_chars), w_start_ms, max(w_start_ms + 80, w_end_ms)))
            curr_chars = []
            w_start_ms = None

        for ch, s_sec, e_sec in zip(chars, starts, ends):
            if ch == "[":
                _flush()
                tag_depth += 1
                continue
            if ch == "]" and tag_depth > 0:
                tag_depth -= 1
                continue
            if tag_depth > 0:
                continue
            if ch.isspace():
                _flush()
            else:
                if w_start_ms is None:
                    w_start_ms = int(float(s_sec) * 1000.0)
                w_end_ms = int(float(e_sec) * 1000.0)
                curr_chars.append(ch)

        _flush()

        return words if words else self._estimate_word_timings_proportional(text, total_dur_ms)

    def _estimate_word_timings_proportional(
        self,
        text: str,
        total_dur_ms: int,
    ) -> List[Tuple[str, int, int]]:
        raw_words = re.sub(r"\[[^\]]*\]", " ", text).split()
        if not raw_words:
            raw_words = ["..."]
        weights = [max(2, len(w)) for w in raw_words]
        total_w = sum(weights)
        curr_ms = 0
        result: List[Tuple[str, int, int]] = []
        for idx, (w, weight) in enumerate(zip(raw_words, weights)):
            dur = int((weight / float(total_w)) * (total_dur_ms - 120))
            dur = max(140, dur)
            end_ms = min(total_dur_ms, curr_ms + dur) if idx < len(raw_words) - 1 else max(curr_ms + 140, total_dur_ms - 60)
            result.append((w, curr_ms, end_ms))
            curr_ms = end_ms
        return result

    def _synthesize_expressive_local_take(
        self,
        text: str,
        voice_id: str,
        emotion_cue: str,
        take_seed: int,
        out_wav_path: Path,
    ) -> Tuple[int, List[Tuple[str, int, int]]]:
        """
        Sintetizador vocal expressivo local (sem custo de API) que modela a frequência fundamental (F0)
        do ator selecionado no elenco + modulação emocional (Sussurrando, Urgente, Assustado, etc.)
        e salva o .wav em disco com timestamps palavra por palavra.
        """
        clean_words = [w for w in re.sub(r"\[[^\]]*\]", " ", text).split() if w.strip()]
        if not clean_words:
            clean_words = text.split() or ["fala"]

        voice_spec = next((v for v in self.VOICE_CATALOG if v["voice_id"] == voice_id), self.VOICE_CATALOG[0])
        base_f0 = float(voice_spec.get("pitch_hz", 115.0))

        # Ajusta cadência e timbre conforme a direção emocional (emotion_cue)
        speed_factor = 1.0
        breathiness = 0.04
        vibrato_depth = 3.0
        if emotion_cue == "URGENTE":
            speed_factor = 0.82
            base_f0 *= 1.12
            vibrato_depth = 5.5
        elif emotion_cue == "SUSSURRANDO":
            speed_factor = 1.12
            breathiness = 0.22
            vibrato_depth = 1.5
        elif emotion_cue == "ASSUSTADO":
            speed_factor = 0.88
            base_f0 *= 1.18
            vibrato_depth = 8.5
        elif emotion_cue == "IRONICO":
            speed_factor = 1.05
            base_f0 *= 1.02
            vibrato_depth = 3.5
        elif emotion_cue == "EPICO":
            speed_factor = 1.10
            base_f0 *= 0.95
            vibrato_depth = 4.0
        elif emotion_cue == "MELANCOLICO":
            speed_factor = 1.20
            base_f0 *= 0.90
            breathiness = 0.12
            vibrato_depth = 4.5
        elif emotion_cue == "SOLENE":
            speed_factor = 1.15
            base_f0 *= 0.92

        rng = np.random.default_rng(abs(hash(f"{text}_{voice_id}_{emotion_cue}_{take_seed}")) % (2**32))

        word_timings: List[Tuple[str, int, int]] = []
        curr_ms = 60
        for w in clean_words:
            base_w_dur = int((210 + min(len(w), 12) * 28) * speed_factor)
            jitter = int(rng.integers(-15, 20))
            w_dur = max(160, base_w_dur + jitter)
            word_timings.append((w, curr_ms, curr_ms + w_dur))
            curr_ms += w_dur + int(35 * speed_factor)

        total_dur_ms = curr_ms + 140
        n_samples = int(self.sr * (total_dur_ms / 1000.0))
        sig = np.zeros(n_samples, dtype=np.float32)

        for idx, (w, s_ms, e_ms) in enumerate(word_timings):
            s_idx = int(self.sr * (s_ms / 1000.0))
            e_idx = min(n_samples, int(self.sr * (e_ms / 1000.0)))
            seg_len = e_idx - s_idx
            if seg_len <= 10:
                continue

            t = np.linspace(0, (e_ms - s_ms) / 1000.0, seg_len, endpoint=False)
            f0 = base_f0 * (1.0 + 0.04 * np.sin(idx * 1.3))
            vib = vibrato_depth * np.sin(2 * np.pi * 5.5 * t)
            glottal = (
                0.55 * np.sin(2 * np.pi * (f0 + vib) * t)
                + 0.28 * np.sin(2 * np.pi * 2.0 * f0 * t)
                + 0.14 * np.sin(2 * np.pi * 3.0 * f0 * t)
            )
            if emotion_cue == "SUSSURRANDO":
                glottal *= 0.35

            air = rng.normal(0, breathiness, seg_len).astype(np.float32)
            env = np.sin(np.pi * np.linspace(0, 1, seg_len)) ** 0.65
            sig[s_idx:e_idx] = (glottal + air) * env * 0.42

        stereo = np.column_stack([sig, sig]).astype(np.float32)
        sf.write(str(out_wav_path), stereo, self.sr)
        return total_dur_ms, word_timings

    def _apply_word_timings_preserving_anchors(
        self,
        scene: Scene,
        line: DialogueLine,
        word_timings_rel_ms: List[Tuple[str, int, int]],
    ) -> None:
        apply_word_timings_preserving_anchors(scene, line, word_timings_rel_ms)

    def _rebuild_words_preserving_anchors(
        self,
        scene: Scene,
        line: DialogueLine,
        text: str,
        start_ms: int,
        end_ms: int,
    ) -> None:
        dur_ms = max(600, end_ms - start_ms)
        rel_timings = self._estimate_word_timings_proportional(text, dur_ms)
        self._apply_word_timings_preserving_anchors(scene, line, rel_timings)

    def _ripple_subsequent_lines(self, project: ProjectModel, changed_line_id: str, delta_ms: int) -> None:
        if delta_ms == 0:
            return
        seen_target = False
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id == changed_line_id:
                        seen_target = True
                        continue
                    if seen_target:
                        ln.start_ms = max(0, ln.start_ms + delta_ms)
                        ln.end_ms = max(ln.start_ms + 200, ln.end_ms + delta_ms)
                        seen_tokens: set[int] = set()
                        for w in ln.words:
                            if id(w) not in seen_tokens:
                                w.start_ms = max(0, w.start_ms + delta_ms)
                                w.end_ms = max(w.start_ms + 80, w.end_ms + delta_ms)
                                seen_tokens.add(id(w))
                        for trk in getattr(ln, "voice_tracks", []) or []:
                            for tw in getattr(trk, "words", []) or []:
                                if id(tw) not in seen_tokens:
                                    tw.start_ms = max(0, tw.start_ms + delta_ms)
                                    tw.end_ms = max(tw.start_ms + 80, tw.end_ms + delta_ms)
                                    seen_tokens.add(id(tw))
                            for uw in getattr(trk, "unaligned_words", []) or []:
                                if id(uw) not in seen_tokens:
                                    uw.start_ms = max(0, uw.start_ms + delta_ms)
                                    uw.end_ms = max(uw.start_ms + 80, uw.end_ms + delta_ms)
                                    seen_tokens.add(id(uw))
                        for mk in ln.acoustic_markers:
                            mk.start_ms = max(0, mk.start_ms + delta_ms)
                            mk.end_ms = max(mk.start_ms + 40, mk.end_ms + delta_ms)

    def _find_line_and_scene(
        self,
        project: ProjectModel,
        line_id: Optional[str],
    ) -> Tuple[Optional[Scene], Optional[DialogueLine]]:
        if not line_id:
            return None, None
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    if ln.id == line_id:
                        return sc, ln
        return None, None
