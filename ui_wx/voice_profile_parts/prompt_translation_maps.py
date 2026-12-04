# Role: value
"""Dicionários de tradução de idioma, textura e ritmo para prompts ElevenLabs."""

from __future__ import annotations

from typing import Dict


PT_TO_EN_LANGUAGE: Dict[str, str] = {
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

PT_TO_EN_TEXTURE: Dict[str, str] = {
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

PT_TO_EN_RHYTHM: Dict[str, str] = {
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
    "fluido": "fluid and natural",
}
