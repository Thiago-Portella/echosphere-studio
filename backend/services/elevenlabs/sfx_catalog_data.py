# Role: value
"""Dicionários de mapeamento PT->EN para adaptação de prompts de efeitos sonoros."""
from __future__ import annotations

from typing import Dict, List, Tuple

SFX_PHRASE_MAP: List[Tuple[str, str]] = [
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

SFX_WORD_MAP: Dict[str, str] = {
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
