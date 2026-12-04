# Role: value
"""Constantes imutáveis e metadados do painel de Roteiro Vivo."""

from __future__ import annotations

from typing import Dict, List, Tuple

QUALITY_OPTION_SPECS: List[Tuple[str, str, str]] = [
    (
        "DRAFT_FLASH",
        "Modo Rascunho Eleven v4 Turbo",
        "0.5x créditos por caractere, síntese rápida com Audio Tags de emoção",
    ),
    (
        "STUDIO_V3",
        "Modo Estúdio Dramático Eleven v4",
        "1x crédito por caractere, fidelidade máxima com Audio Tags de emoção",
    ),
]

CHORUS_ALIGN_OPTION_SPECS: List[Tuple[str, str, str]] = [
    (
        "PHRASES",
        "Técnica 1 — Alinhamento por Frases e Pontuação",
        "Ajusta micro-pausas nas respirações antes de cada frase, mantendo 100% da velocidade natural",
    ),
    (
        "SUBBLOCKS",
        "Técnica 3 — Alinhamento por Sub-blocos Curtos (2 a 3 palavras)",
        "Sincroniza o ataque a cada 2 ou 3 palavras nos cruzamentos por zero de menor energia, sem time-stretch",
    ),
    (
        "ORIGINAL",
        "Original — Sem alinhamento de coro",
        "Restaura os takes originais com a cadência independente de cada personagem",
    ),
]

DEFAULT_SPATIAL_PRESETS: List[Dict[str, str]] = [
    {"id": "CENTER_CLOSE", "label": "Centro Próximo (Intimista)"},
    {"id": "LEFT_CLOSE", "label": "Esquerda Próxima (Teatro)"},
    {"id": "RIGHT_CLOSE", "label": "Direita Próxima (Teatro)"},
    {"id": "CINEMATIC_WIDE", "label": "Panorâmico Amplo (Cinematográfico)"},
]

MARKER_NAMES: Dict[str, Tuple[str, str]] = {
    "BREATH": ("respiração", "respirações"),
    "MOUTH_CLICK": ("clique", "cliques"),
    "TRANSIENT": ("transiente", "transientes"),
    "LONG_PAUSE": ("pausa longa", "pausas longas"),
    "CLIPPING": ("pico", "picos"),
}
