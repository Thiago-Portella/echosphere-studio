# Role: policy
"""Política pura de fronteira sintática para `previous_text`, `text` e `next_text` no ElevenLabs v4.

Por que existe:
No modelo neural `eleven_v4` / `eleven_v4_turbo`, quando a fala atual (`text`) não inicia com uma
tag `[...]` (que funciona como fronteira dura de instrução prosódica na posição zero) e a fala
anterior (`previous_text`) contém tags de respiração/pausa (`[sighs]`, `[short pause]`) ou termina
com pontuação suspensiva aberta (`...`, `…`, `,`, `;`, `:`), o decodificador autorregressivo trata
`previous_text + text` como uma única oração inacabada e vocaliza a fala anterior dentro do áudio
gerado para `text`.

Esta política isola a fronteira sintática sem consumir caracteres extras pagos:
1. Quando `text` inicia com `[tag]`, preserva `previous_text` e `next_text` exatamente como estão
   após remover apenas comentários do editor.
2. Quando `text` NÃO inicia com `[tag]`, remove tags `[...]` de `previous_text` e `next_text`,
   converte reticências ou pontuação aberta no fim de `previous_text` em ponto final fechado (`.`) e
   capitaliza o primeiro caractere alfabético de `text` (mesmo após travessão, aspas ou reticências
   iniciais) apenas no payload enviado à API (1:1 em comprimento de caracteres), preservando a caixa
   original dos tokens do roteiro no alinhamento.
"""

from __future__ import annotations

import re
import unicodedata
from typing import List, Optional, Tuple

from backend.services.editor_comments import strip_editor_comments

_AUDIO_TAG_RE = re.compile(r"\[[^\]]*\]")
_LEADING_AUDIO_TAG_RE = re.compile(r"^\s*\[[^\]]+\]")
_OPEN_TRAILING_PUNCT_RE = re.compile(r"(?:\.{2,}|…+|[,;:\-–—]+)(['\"”’)\]}]*)\s*$")
_TERMINAL_SENTENCE_PUNCT_RE = re.compile(r"[.!?]['\"”’)\]}]*\s*$")
_TRAILING_CLOSERS_RE = re.compile(r"(['\"”’)\]}]+)\s*$")


def has_leading_audio_tag(text: Optional[str]) -> bool:
    """Indica se o texto falado inicia com uma Audio Tag `[...]` explícita."""
    cleaned = strip_editor_comments(text or "")
    return bool(_LEADING_AUDIO_TAG_RE.match(cleaned))


def strip_inline_audio_tags(text: Optional[str]) -> str:
    """Remove tags `[...]` e colapsa espaços múltiplos."""
    cleaned = strip_editor_comments(text or "")
    return " ".join(_AUDIO_TAG_RE.sub(" ", cleaned).split()).strip()


def close_open_sentence_ending(text: str) -> str:
    """Garante que o contexto anterior termine em fronteira forte de sentença (`.`, `!` ou `?`)."""
    trimmed = text.strip()
    if not trimmed:
        return ""
    closed = _OPEN_TRAILING_PUNCT_RE.sub(r".\1", trimmed).strip()
    if not any(ch.isalnum() for ch in closed):
        return ""
    if not _TERMINAL_SENTENCE_PUNCT_RE.search(closed):
        m_close = _TRAILING_CLOSERS_RE.search(closed)
        if m_close:
            stem = closed[: m_close.start()].rstrip()
            if not stem:
                return ""
            closed = f"{stem}.{m_close.group(1)}"
        else:
            closed = f"{closed}."
    return closed


def _is_dialogue_leading_punct(ch: str) -> bool:
    """Reconhece pontuação inicial de diálogo (`...`, `—`, `-`, aspas, parênteses) antes da 1ª letra."""
    if ch in {"[", "]"}:
        return False
    return unicodedata.category(ch).startswith("P")


def capitalize_first_spoken_letter(text: str) -> Tuple[str, Optional[Tuple[int, str]]]:
    """Capitaliza o 1º caractere minúsculo inicial sem alterar o comprimento do texto (1:1).

    Avança sobre espaços e pontuação inicial de diálogo (`...`, `…`, `—`, `-`, aspas, parênteses)
    e retorna `(payload_text, (char_index, original_char))` para restauração exata no alinhamento.
    """
    for idx, ch in enumerate(text):
        if ch.isspace() or _is_dialogue_leading_punct(ch):
            continue
        if ch.isalpha() and ch.islower():
            upper_ch = ch.upper()
            if len(upper_ch) == 1:
                return f"{text[:idx]}{upper_ch}{text[idx + 1:]}", (idx, ch)
        break
    return text, None


def prepare_elevenlabs_v4_context(
    text: str,
    previous_text: Optional[str],
    next_text: Optional[str],
) -> Tuple[str, Optional[str], Optional[str], Optional[Tuple[int, str]]]:
    """Prepara `(payload_text, safe_prev, safe_next, restored_initial)` para síntese ElevenLabs v4."""
    clean_text = strip_editor_comments(text or "")
    raw_prev = strip_editor_comments(previous_text) or None
    raw_next = strip_editor_comments(next_text) or None

    if has_leading_audio_tag(clean_text):
        return clean_text, raw_prev, raw_next, None

    payload_text, restored_initial = capitalize_first_spoken_letter(clean_text)

    safe_prev: Optional[str] = None
    if raw_prev:
        stripped_prev = strip_inline_audio_tags(raw_prev)
        closed_prev = close_open_sentence_ending(stripped_prev)
        safe_prev = closed_prev or None

    safe_next: Optional[str] = None
    if raw_next:
        stripped_next = strip_inline_audio_tags(raw_next)
        safe_next = stripped_next or None

    return payload_text, safe_prev, safe_next, restored_initial


def _strip_outer_non_alnum(token: str) -> str:
    start = 0
    end = len(token)
    while start < end and not token[start].isalnum():
        start += 1
    while end > start and not token[end - 1].isalnum():
        end -= 1
    return token[start:end]


def restore_original_initial_in_words(
    words: List[Tuple[str, int, int]],
    original_text: str,
    restored_initial: Optional[Tuple[int, str]],
) -> List[Tuple[str, int, int]]:
    """Restaura a grafia original do 1º token alfabético onde a inicial foi capitalizada no payload."""
    if not words or restored_initial is None:
        return words
    orig_words = strip_inline_audio_tags(original_text).split()
    expected_tok = next((tok for tok in orig_words if any(ch.isalpha() for ch in tok)), None)
    if not expected_tok:
        return words

    _, orig_ch = restored_initial
    expected_core = _strip_outer_non_alnum(expected_tok).lower()
    rebuilt: List[Tuple[str, int, int]] = list(words)
    for k, (w_txt, start_ms, end_ms) in enumerate(rebuilt):
        if not any(ch.isalpha() for ch in w_txt):
            continue
        if w_txt != expected_tok and w_txt.lower() == expected_tok.lower():
            rebuilt[k] = (expected_tok, start_ms, end_ms)
        elif expected_core and _strip_outer_non_alnum(w_txt).lower() == expected_core:
            alpha_idx = next((idx for idx, ch in enumerate(w_txt) if ch.isalpha()), -1)
            if alpha_idx >= 0 and w_txt[alpha_idx].lower() == orig_ch.lower() and w_txt[alpha_idx] != orig_ch:
                rebuilt[k] = (f"{w_txt[:alpha_idx]}{orig_ch}{w_txt[alpha_idx + 1:]}", start_ms, end_ms)
        break
    return rebuilt
