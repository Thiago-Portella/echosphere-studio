# Role: policy
"""Políticas puras de normalização NFC/NFKD, extração de prefixos, offsets e resolução determinística da Paleta '/'."""

from __future__ import annotations

import re
import unicodedata
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from backend.models.project import StemLayer


def _normalize_text(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


def collapse_normalized(text: str) -> str:
    """Normaliza em NFKD sem diacríticos, em minúsculas e com espaços colapsados."""
    return " ".join(_normalize_text(text).split())


def _fold_with_index_map(nfc_text: str) -> Tuple[str, List[int]]:
    folded_chars: List[str] = []
    index_map: List[int] = []
    for idx, ch in enumerate(nfc_text):
        for sub in unicodedata.normalize("NFKD", ch):
            if not unicodedata.combining(sub):
                folded_chars.append(sub.lower())
                index_map.append(idx)
    return "".join(folded_chars), index_map


_LAYER_ALIASES: Dict[str, StemLayer] = {
    "vozes": StemLayer.VOICES,
    "voz": StemLayer.VOICES,
    "fala": StemLayer.VOICES,
    "dialogo": StemLayer.VOICES,
    "dialogos": StemLayer.VOICES,
    "voices": StemLayer.VOICES,
    "voice": StemLayer.VOICES,
    "sfx": StemLayer.SFX,
    "efeitos": StemLayer.SFX,
    "efeito": StemLayer.SFX,
    "efeitos sonoros": StemLayer.SFX,
    "foley": StemLayer.SFX,
    "ambiente": StemLayer.AMBIENCE,
    "amb": StemLayer.AMBIENCE,
    "ambiencia": StemLayer.AMBIENCE,
    "bg": StemLayer.AMBIENCE,
    "clima": StemLayer.AMBIENCE,
    "ambience": StemLayer.AMBIENCE,
    "musica": StemLayer.MUSIC,
    "trilha": StemLayer.MUSIC,
    "trilha sonora": StemLayer.MUSIC,
    "music": StemLayer.MUSIC,
}

_OFFSET_PATTERNS: Tuple[Tuple[str, int], ...] = (
    (r"(?:^|\s)((-?\d+(?:\.\d+)?)\s*(ms|s|seg|segundos?)\s+antes)(?=$|\s)", -1),
    (r"(?:^|\s)(antes\s+(?:de\s+)?(-?\d+(?:\.\d+)?)\s*(ms|s|seg|segundos?))(?=$|\s)", -1),
    (r"(?:^|\s)((\d+(?:\.\d+)?)\s*(ms|s|seg|segundos?)\s+depois)(?=$|\s)", 1),
    (r"(?:^|\s)(([+-]\d+(?:\.\d+)?)\s*(ms|s|seg|segundos?))(?=$|\s)", 0),
)

_OVERLAP_TIMING_PREFIXES: Tuple[str, ...] = (
    "interromper",
    "sobrepor fala",
    "sobreposicao fala",
    "sobreposicao de fala",
)


def extract_after_prefix(
    cmd: str,
    prefixes: Sequence[str],
    *,
    require_boundary: bool = True,
) -> Optional[str]:
    """Extrai o argumento após o primeiro prefixo correspondente sem cortar caracteres em NFC/NFD ou espaços múltiplos."""
    nfc = unicodedata.normalize("NFC", (cmd or "").strip())
    if not nfc:
        return None
    folded, index_map = _fold_with_index_map(nfc)
    ordered = sorted((collapse_normalized(p) for p in prefixes if p), key=len, reverse=True)
    for pfx in ordered:
        tokens = pfx.split()
        if not tokens:
            continue
        pat = r"^\s*" + r"\s+".join(re.escape(tok) for tok in tokens)
        if require_boundary:
            pat += r"(?:\s+|$)"
        m = re.match(pat, folded)
        if m:
            end_pos = m.end()
            if end_pos >= len(index_map):
                return ""
            return nfc[index_map[end_pos]:].strip()
    return None


def _parse_offset_and_entry_mode(text: str) -> Tuple[int, str, str]:
    """Extrai pre-roll/offset em ms e entry_mode ('RIPPLE' ou 'OVERLAP') preservando nomes de arquivos e acentos."""
    cleaned = unicodedata.normalize("NFC", text or "")
    folded, index_map = _fold_with_index_map(cleaned)
    norm = re.sub(r"(\d),(\d)", r"\1.\2", folded)

    entry_mode = "OVERLAP" if re.search(r"(?:^|\s)(sobrepor|overlap)(?=$|\s)", norm) else "RIPPLE"
    remove_spans: List[Tuple[int, int]] = []

    for m in re.finditer(r"(?:^|\s)(sobrepor|overlap|ripple|abrir\s+espaco)(?=$|\s)", norm):
        s, e = m.start(1), m.end(1)
        remove_spans.append((s, e))
        norm = norm[:s] + (" " * (e - s)) + norm[e:]

    offset_ms = 0
    for pat, forced_sign in _OFFSET_PATTERNS:
        m = re.search(pat, norm)
        if m:
            raw_val = float(m.group(2))
            unit = m.group(3)
            mult = 1.0 if unit == "ms" else 1000.0
            if forced_sign == -1:
                offset_ms = -int(round(abs(raw_val) * mult))
            elif forced_sign == 1:
                offset_ms = int(round(abs(raw_val) * mult))
            else:
                offset_ms = int(round(raw_val * mult))
            remove_spans.append((m.start(1), m.end(1)))
            break

    if remove_spans:
        orig_spans: List[Tuple[int, int]] = []
        for s, e in remove_spans:
            orig_s = index_map[s]
            orig_e = index_map[e] if e < len(index_map) else len(cleaned)
            orig_spans.append((orig_s, orig_e))
        for orig_s, orig_e in sorted(orig_spans, reverse=True):
            cleaned = cleaned[:orig_s] + " " + cleaned[orig_e:]
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
    else:
        cleaned = cleaned.strip()

    return offset_ms, entry_mode, cleaned


def strip_background_modifiers(
    text: str,
    *,
    strip_scene: bool = False,
    strip_ducking: bool = False,
) -> str:
    """Remove modificadores de ganho/cena/ducking sem destruir maiúsculas, acentos ou nomes de arquivos."""
    out = unicodedata.normalize("NFC", text or "")
    changed = False
    patterns: List[str] = [r"(?:^|\s)(-?\d+(?:[.,]\d+)?)\s*db(?=$|\s)"]
    if strip_scene:
        patterns.append(r"(?:^|\s)cena(?:\s+(?:atual|\d+))?(?=$|\s)")
    if strip_ducking:
        patterns.append(r"(?:^|\s)(?:auto-?ducking|ducking)(?=$|\s)")
    for pat in patterns:
        new_out, count = re.subn(pat, " ", out, flags=re.IGNORECASE)
        if count:
            out = new_out
            changed = True
    return re.sub(r"\s+", " ", out).strip() if changed else out.strip()


def _extract_stem_and_query(text: str) -> Tuple[StemLayer, str]:
    cleaned = text.strip()
    if not cleaned:
        return StemLayer.VOICES, ""
    tokens = cleaned.split()
    if not tokens:
        return StemLayer.VOICES, ""

    if len(tokens) >= 2:
        tok0 = _normalize_text(tokens[0]).strip('"\'“”‘’')
        tok1 = _normalize_text(tokens[1]).strip('"\'“”‘’')
        first_two = f"{tok0} {tok1}".strip()
        if first_two in _LAYER_ALIASES:
            rem = " ".join(tokens[2:]).strip().strip('"\'“”‘’')
            return _LAYER_ALIASES[first_two], rem

    tok0 = _normalize_text(tokens[0]).strip('"\'“”‘’')
    if tok0 in _LAYER_ALIASES:
        rem = (" ".join(tokens[1:]).strip() if len(tokens) > 1 else "").strip('"\'“”‘’')
        return _LAYER_ALIASES[tok0], rem

    return StemLayer.VOICES, cleaned.strip('"\'“”‘’')


def resolve_known_speaker(query: str, known_speakers: Iterable[str]) -> Optional[str]:
    """Correspondência determinística de personagem: exata normalizada primeiro, depois substring ordenada."""
    cand_norm = collapse_normalized(query).upper()
    if not cand_norm:
        return None
    sorted_spks = sorted({s.strip().upper() for s in known_speakers if s and s.strip()})
    for ks in sorted_spks:
        if collapse_normalized(ks).upper() == cand_norm:
            return ks
    for ks in sorted_spks:
        if cand_norm in collapse_normalized(ks).upper():
            return ks
    return None


def parse_timing_command(low: str) -> Tuple[Optional[int], Optional[int]]:
    """Interpreta comandos de pausa/sobreposição (/pausa, /interromper, /sobrepor fala) em (delta_ms, abs_gap_ms)."""
    is_overlap = any(low == p or low.startswith(p + " ") for p in _OVERLAP_TIMING_PREFIXES)
    m_time = re.search(r"([+-]?\d+(?:\.\d+)?)\s*(ms|s|seg|segundos?)?\b", low)
    if m_time:
        raw_str, unit = m_time.group(1), (m_time.group(2) or "ms").lower()
        val_ms = int(round(float(raw_str) * (1000.0 if unit.startswith("s") else 1.0)))
        if is_overlap and val_ms > 0 and not raw_str.startswith("+"):
            val_ms = -val_ms
        if raw_str.startswith(("+", "-")) or is_overlap:
            return val_ms, None
        return None, val_ms
    return (-200 if is_overlap else 200), None


def select_eq_parameter_id(freq_hz: float) -> str:
    """Mapeia frequência alvo para o parâmetro do Equalizador Vocal (low_cut_hz <= 120 Hz, presence >= 2 kHz)."""
    if freq_hz >= 2000.0:
        return "presence_boost_db"
    if freq_hz <= 120.0:
        return "low_cut_hz"
    return "mud_cut_db"
