# Role: policy
"""
Comentários de Editor no Roteiro (sintaxe `//`, igual a linguagens de programação).

Qualquer trecho iniciado por `//` (no início da linha ou precedido de espaço) é uma
instrução deixada para o editor/diretor e NUNCA deve virar fala, palavra navegável,
custo de créditos, hash de cache ou texto enviado à ElevenLabs.

Exemplos:
    "// Cena com chuva forte ao fundo"            -> fala: ""            | nota: "Cena com chuva forte ao fundo"
    "Eu vejo você. // respirar antes"              -> fala: "Eu vejo você." | nota: "respirar antes"
    "Acesse https://exemplo.com agora"             -> URL preservada (o `//` de `://` não é comentário)
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

# `//` no início do texto ou precedido por espaço em branco (não captura `https://`).
_COMMENT_RE = re.compile(r"(?:^|(?<=\s))//")


def split_editor_comment(text: Optional[str]) -> Tuple[str, Optional[str]]:
    """Separa (texto_falado, comentario_do_editor). Comentário vazio (`//` sozinho) vira None."""
    if not text:
        return (text or "").strip(), None
    m = _COMMENT_RE.search(text)
    if not m:
        return text.strip(), None
    speech = text[: m.start()].strip()
    comment = text[m.end():].strip().lstrip("/").strip()
    return speech, (comment or None)


def strip_editor_comments(text: Optional[str]) -> str:
    """Remove comentários `//` de um texto possivelmente multilinha, preservando apenas o que é falado."""
    if not text:
        return ""
    kept: List[str] = []
    for raw in str(text).splitlines():
        speech, _ = split_editor_comment(raw)
        if speech:
            kept.append(speech)
    return " ".join(kept).strip()


def has_editor_comment(text: Optional[str]) -> bool:
    return bool(text) and bool(_COMMENT_RE.search(str(text)))


def format_line_with_notes(text: str, notes: List[str]) -> str:
    """Reconstrói 'texto // nota' para edição (round-trip da tecla F)."""
    if not notes:
        return text
    joined = " | ".join(n for n in notes if n)
    return f"{text} // {joined}".strip() if joined else text


def format_line_comment_only_spoken(notes: Optional[List[str]]) -> str:
    """Formata apenas o comentário do editor de uma fala para leitura dedicada (Shift+H / /comentario)."""
    cleaned = [n.strip() for n in (notes or []) if n and n.strip()]
    if not cleaned:
        return "Nenhum comentário nesta fala."
    return f"Comentário: {'; '.join(cleaned)}."
