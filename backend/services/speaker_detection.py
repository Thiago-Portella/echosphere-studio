"""
Regra de detecção de personagem no prefixo "NOME: fala".

Evita falsos positivos como "meu desejo para você é: viva uma vida", horários ("10:30"),
URLs ("https://...") e tags de instrução ("[sad]: ..."). Um prefixo só é aceito como
personagem quando TODAS as partes (separadas por `,` `+` `&`) forem personagens conhecidos
ou nomes curtos (até 3 palavras) compostos apenas de letras, dígitos, espaço, hífen ou apóstrofo.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable, Optional, Set, Tuple

_SPLIT_RE = re.compile(r"[,+&]")
_FORBIDDEN_PREFIX_START = ("[", '"', "'", "“", "”", "‘", "’", "-", "—", "–")
_NAME_CHARS_RE = re.compile(r"^[^\W_]+(?:[\s\-'’][^\W_]+)*[\s\-'’]*$", re.UNICODE)


def normalize_speaker_key(name: str) -> str:
    """Normaliza nome para comparação: NFKD sem diacríticos, maiúsculo, espaços colapsados."""
    raw = unicodedata.normalize("NFKD", str(name or ""))
    no_marks = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return " ".join(no_marks.upper().split())


def split_speaker_names(raw: str) -> list[str]:
    return [p.strip() for p in _SPLIT_RE.split(str(raw or "")) if p.strip()]


def collect_known_speakers(project: Any) -> Set[str]:
    """Nomes (maiúsculos) do elenco (voice_cast) e de todas as falas do projeto."""
    known: Set[str] = set()
    if project is None:
        return known
    for key in getattr(project, "voice_cast", {}) or {}:
        for part in split_speaker_names(str(key)):
            known.add(part.upper())
    for act in getattr(project, "acts", []) or []:
        for sc in getattr(act, "scenes", []) or []:
            for ln in getattr(sc, "lines", []) or []:
                for spk in list(getattr(ln, "speakers", []) or []):
                    for part in split_speaker_names(str(spk)):
                        known.add(part.upper())
                for part in split_speaker_names(str(getattr(ln, "speaker", "") or "")):
                    known.add(part.upper())
    return known


_MAX_UNKNOWN_NAME_CHARS = 40


def _is_plausible_name(part: str) -> bool:
    words = part.split()
    if not words or len(words) > 3 or len(part) > _MAX_UNKNOWN_NAME_CHARS:
        return False
    return bool(_NAME_CHARS_RE.match(part))


def detect_speaker_prefix(text: str, known_speakers: Iterable[str]) -> Tuple[Optional[str], str]:
    """
    Retorna (speaker, resto) quando o texto começa com um prefixo de personagem válido,
    ou (None, texto_original_sem_espaços_nas_pontas) caso contrário.
    """
    original = (text or "").strip()
    if ":" not in original:
        return None, original
    prefix_raw, rest_raw = original.split(":", 1)
    prefix = prefix_raw.strip()
    rest = rest_raw.strip()
    if not rest or not prefix:
        return None, original
    if prefix.startswith(_FORBIDDEN_PREFIX_START):
        return None, original
    if rest.startswith("//") or rest_raw.startswith("//"):
        return None, original
    if prefix[-1].isdigit() and rest[0].isdigit():
        return None, original

    known_norm = {normalize_speaker_key(k) for k in (known_speakers or []) if str(k).strip()}
    parts = split_speaker_names(prefix)
    if not parts:
        return None, original
    for part in parts:
        if normalize_speaker_key(part) in known_norm:
            continue
        if _is_plausible_name(part):
            continue
        return None, original
    return ", ".join(p.upper() for p in parts), rest
