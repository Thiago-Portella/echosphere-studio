# Role: policy
"""Utilitários de texto do roteiro, tags de áudio ElevenLabs v3 e formatação de tempo."""

from __future__ import annotations

import re
import zlib
from typing import Any, List, Tuple

LEADING_TAG_GROUP_RE = re.compile(r"^\s*(?:\[[^\]]+\]\s*)+")
ANY_TAG_RE = re.compile(r"\[([^\]]+)\]")
MULTI_SPACE_RE = re.compile(r"\s{2,}")


def split_leading_tags(raw: str) -> Tuple[List[str], str]:
    """Separa tags de instrução no início da fala (ex.: '[sad] [whispers] Olá') do texto falado."""
    if not raw:
        return [], ""
    m = LEADING_TAG_GROUP_RE.match(raw)
    if not m:
        return [], raw
    lead = m.group(0)
    tags = [t.strip() for t in ANY_TAG_RE.findall(lead) if t.strip()]
    return tags, raw[len(lead) :]


def extract_audio_tags(raw: str) -> List[str]:
    """Extrai todas as tags `[...]` presentes na fala, na ordem em que aparecem."""
    if not raw:
        return []
    return [t.strip() for t in ANY_TAG_RE.findall(raw) if t.strip()]


def strip_audio_tags(raw: str) -> str:
    """Remove todas as tags `[...]` deixando apenas o texto que será falado."""
    if not raw:
        return ""
    cleaned = ANY_TAG_RE.sub(" ", raw)
    return MULTI_SPACE_RE.sub(" ", cleaned).strip()


def format_seconds(ms: float) -> str:
    """Formata milissegundos como segundos curtos para fala ('3.4s')."""
    return f"{ms / 1000.0:.1f}s"


def format_clock(ms: float) -> str:
    """Formata milissegundos como relógio curto ('0:03.4') para a barra de status."""
    total_sec = max(0.0, ms / 1000.0)
    m = int(total_sec // 60)
    s = total_sec - m * 60
    s_str = f"0{s:.1f}" if s < 10 else f"{s:.1f}"
    return f"{m}:{s_str}"


def speaker_hue(speaker: str) -> int:
    """Gera um matiz determinístico para cada personagem."""
    crc = zlib.crc32((speaker or "").upper().encode("utf-8"))
    return int(crc % 360)


def get_line_speakers(line: Any) -> List[str]:
    """Retorna a lista de personagens de uma fala (suporta falas coletivas/coro)."""
    if not line:
        return ["NARRADOR"]
    pattern = r"[,+&]|\s+[eE]\s+"
    speakers = getattr(line, "speakers", None)
    if speakers is None and isinstance(line, dict):
        speakers = line.get("speakers")
    if isinstance(speakers, list) and speakers:
        expanded: List[str] = []
        for s in speakers:
            if isinstance(s, str) and s.strip():
                parts = [p.strip() for p in re.split(pattern, s) if p.strip()]
                expanded.extend(parts if parts else [s.strip()])
        if expanded:
            return expanded
    raw_spk = getattr(line, "speaker", None)
    if raw_spk is None and isinstance(line, dict):
        raw_spk = line.get("speaker")
    if not raw_spk:
        return ["NARRADOR"]
    parts = [s.strip() for s in re.split(pattern, str(raw_spk)) if s.strip()]
    return parts if parts else [str(raw_spk).strip()]


def clean_spoken_parameter_name(raw_name: str) -> str:
    """Remove dicas explicativas entre parênteses do nome do parâmetro para leitura enxuta."""
    cleaned = re.sub(r"\s*\([^)]*\)", "", raw_name or "").strip()
    return MULTI_SPACE_RE.sub(" ", cleaned) or (raw_name or "").strip()


def format_speaker_group_short(speaker_or_line: Any) -> str:
    """Abrevia grupos de coro com 3 ou mais personagens para 'Coro (Primeiro e mais N)'."""
    if isinstance(speaker_or_line, str):
        spks = [s.strip() for s in re.split(r"[,+&]|\s+[eE]\s+", speaker_or_line) if s.strip()]
        raw = speaker_or_line.strip()
    else:
        spks = get_line_speakers(speaker_or_line)
        raw = str(getattr(speaker_or_line, "speaker", "") or "").strip()
    if len(spks) >= 3:
        return f"Coro ({spks[0]} e mais {len(spks) - 1})"
    return raw or (spks[0] if spks else "NARRADOR")


def clean_voice_track_label(raw_label: str) -> str:
    """Remove sufixos descritivos longos dentro de 'Voz (Nome - Descrição)' mantendo o nome principal."""
    txt = (raw_label or "").strip()
    if not txt:
        return "Faixa de Voz"
    return re.sub(r"\(([^()]+?)\s+-\s+[^()]+\)", r"(\1)", txt).strip()


def clean_spoken_voice_name(raw_name: str) -> str:
    """Remove sufixos descritivos após ' - ' e tags entre parênteses/colchetes do nome da voz."""
    base = (raw_name or "").split("(")[0].split("[")[0].strip()
    if " - " in base:
        base = base.split(" - ", 1)[0].strip()
    return base or "Voz Padrão"


