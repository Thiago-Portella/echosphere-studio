# Role: value
"""Catálogo de sugestões e filtragem NFKD da Paleta de Comandos Natural (`/`)."""

from __future__ import annotations

from typing import Dict, List
import unicodedata

COMMAND_SUGGESTIONS: List[Dict[str, str]] = [
    {"cmd": "/volume +3db", "desc": "Aumenta em 3 dB o volume do personagem ou seleção atual"},
    {"cmd": "/volume fala -2db", "desc": "Reduz em 2 dB apenas a fala atual"},
    {"cmd": "/cortar silencio", "desc": "Atenua respirações e encurta pausas longas acima de 400ms"},
    {"cmd": "/ambiente taverna de madeira", "desc": "Aplica ambiência contínua de Taverna de Madeira na cena"},
    {"cmd": "/ambiente chuva -3s", "desc": "Ancora ambiência de chuva iniciando 3s antes da fala (abre espaço com Ripple)"},
    {"cmd": "/musica suspense -5s sobrepor", "desc": "Ancora música iniciando 5s antes da fala (sobrepondo na fala anterior com Auto-Ducking)"},
    {"cmd": "/sfx trovao -1.5s", "desc": "Ancora efeito sonoro iniciando 1.5s antes da palavra atual"},
    {"cmd": "/ambiente floresta aberta", "desc": "Aplica ambiência de Floresta Aberta na cena"},
    {"cmd": "/espaco esquerda", "desc": "Move o personagem atual para Esquerda Próxima (Teatro)"},
    {"cmd": "/espaco direita", "desc": "Move o personagem atual para Direita Próxima (Teatro)"},
    {"cmd": "/espaco centro", "desc": "Move o personagem atual para Centro Próximo (Intimista)"},
    {"cmd": "/plugin vozes compressor", "desc": "Adiciona Compressor Óptico na camada de Vozes"},
    {"cmd": "/plugin vozes deesser", "desc": "Adiciona De-Esser Dinâmico na camada de Vozes"},
    {"cmd": "/plugin vozes eq", "desc": "Adiciona Equalizador Paramétrico na camada de Vozes"},
    {"cmd": "/ducking ativar", "desc": "Ativa o Auto-Ducking Espectral na camada de Música/Ambiência"},
    {"cmd": "/criar voz", "desc": "Abre o Voice Design para criar uma nova voz por descrição"},
    {"cmd": "/comunidade", "desc": "Abre a Biblioteca Pública da Comunidade ElevenLabs"},
    {"cmd": "/buscar vozes", "desc": "Abre o Catálogo de Vozes da sua conta ElevenLabs"},
    {"cmd": "/creditos", "desc": "Consulta o saldo de créditos da ElevenLabs e economia de cache"},
    {"cmd": "/resumo mix", "desc": "Lê o Resumo de Saúde da Mixagem (LUFS, Pico e Mascaramento Vocal)"},
    {"cmd": "/exportar", "desc": "Abre o diálogo de Exportação e Masterização de Áudio (Ctrl+E)"},
    {"cmd": "/parar musica", "desc": "Define ponto de saída (fade-out) para a música ativa no cursor da cena"},
    {"cmd": "/parar ambiente", "desc": "Define ponto de saída (fade-out) para a ambiência ativa no cursor da cena"},
    {"cmd": "/gerar sfx explosao laser", "desc": "Gera efeito sonoro procedural ou com IA (ElevenLabs SFX)"},
    {"cmd": "/manual", "desc": "Abre o Manual Interativo e Guia prático 'Como Fazer...' (Shift+F1)"},
]


def _normalize_palette_query(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).strip().lower()


def filter_command_suggestions(raw_query: str) -> List[Dict[str, str]]:
    """Filtra as sugestões da paleta usando normalização NFKD pura."""
    q = _normalize_palette_query(str(raw_query or "").lstrip("/"))
    if not q:
        return list(COMMAND_SUGGESTIONS)
    return [
        it
        for it in COMMAND_SUGGESTIONS
        if q in _normalize_palette_query(it["cmd"]) or q in _normalize_palette_query(it["desc"])
    ]
