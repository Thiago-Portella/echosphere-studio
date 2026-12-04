# Role: policy
"""Opções puras e cálculo de parâmetros do diálogo de exportação e masterização."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCOPE_CHOICES: List[Tuple[str, str]] = [
    ("História Inteira (Projeto Completo)", "ENTIRE_STORY"),
    ("Cena Atual", "CURRENT_SCENE"),
    ("Todas as Cenas Separadas (Arquivos por Cena)", "ALL_SCENES_SEPARATE"),
    ("Seleção Ativa no Roteiro", "ACTIVE_SELECTION"),
]

DELIVERY_CHOICES: List[Tuple[str, str]] = [
    ("Master Mixado Estéreo (Arquivo Final Único)", "MASTER_STEREO"),
    ("4 Stems Separados (VOZES, SFX, AMBIÊNCIA, MÚSICA)", "FOUR_STEMS"),
    ("Faixas Isoladas por Personagem (Multi-Track Vocals)", "ISOLATED_CHARACTERS"),
]

FORMAT_CHOICES: List[Tuple[str, str]] = [
    ("WAV (24-bit PCM Linear)", "WAV_24"),
    ("WAV (Float32 Estúdio)", "WAV_FLOAT"),
    ("FLAC (24-bit Sem Perdas)", "FLAC"),
    ("MP3 (320 kbps CBR Alta Qualidade)", "MP3"),
]

SAMPLE_RATE_CHOICES: List[Tuple[str, int]] = [
    ("44.1 kHz (CD / Streaming)", 44100),
    ("48.0 kHz (Cinema / Broadcast)", 48000),
    ("96.0 kHz (Alta Resolução)", 96000),
]

LUFS_PRESET_CHOICES: List[Tuple[str, str]] = [
    ("Podcast (-16.0 LUFS Integrado, Limiter -1.0 dBTP)", "-16_PODCAST"),
    ("Streaming / YouTube / Spotify (-14.0 LUFS Integrado, Limiter -1.0 dBTP)", "-14_STREAMING"),
    ("Broadcast / EBU R128 (-23.0 LUFS Integrado, Limiter -1.0 dBTP)", "-23_BROADCAST"),
    ("Sem Normalização / Bypass (Mixagem Pura em Ganho Nominal)", "BYPASS"),
]

SUBTITLE_CHOICES: List[str] = [
    "Gerar legendas sincronizadas SRT (.srt)",
    "Gerar legendas sincronizadas WebVTT (.vtt)",
    "Gerar arquivo de roteiro sincronizado com timestamps (.txt)",
]


def _slugify(text: Optional[str]) -> str:
    """Converte texto em identificador seguro preservando letras Unicode."""
    s = re.sub(r"[^\w\s-]", "", text or "").strip().lower()
    return re.sub(r"[-\s]+", "_", s) or "projeto"


def default_export_dir(project_title: Optional[str]) -> str:
    """Retorna pasta de exportação padrão baseada no título do projeto."""
    return f"exports/{_slugify(project_title)}"


def clamp_choice_value(options: Sequence[Tuple[str, Any]], selected_index: int) -> Any:
    """Seleciona o valor correspondente ao índice dentro dos limites válidos."""
    idx = max(0, min(len(options) - 1, selected_index))
    return options[idx][1]


def build_export_payload(
    *,
    scope_idx: int,
    delivery_idx: int,
    format_idx: int,
    sample_rate_idx: int,
    lufs_idx: int,
    subs_srt: bool,
    subs_vtt: bool,
    subs_txt: bool,
    embed_chapters: bool,
    raw_output_dir: str,
    project_title: Optional[str],
    scene_id: Optional[str],
    active_panel: str,
) -> Dict[str, Any]:
    """Monta dicionário completo de opções de exportação com 13 chaves."""
    out_dir = (raw_output_dir or "").strip() or default_export_dir(project_title)
    return {
        "scope": clamp_choice_value(SCOPE_CHOICES, scope_idx),
        "delivery": clamp_choice_value(DELIVERY_CHOICES, delivery_idx),
        "format": clamp_choice_value(FORMAT_CHOICES, format_idx),
        "sample_rate": clamp_choice_value(SAMPLE_RATE_CHOICES, sample_rate_idx),
        "lufs_preset": clamp_choice_value(LUFS_PRESET_CHOICES, lufs_idx),
        "export_subtitles": bool(subs_srt or subs_vtt or subs_txt),
        "subtitles_srt": bool(subs_srt),
        "subtitles_vtt": bool(subs_vtt),
        "subtitles_txt": bool(subs_txt),
        "embed_chapters": bool(embed_chapters),
        "output_dir": out_dir,
        "scene_id": scene_id,
        "active_panel": active_panel,
    }


def find_subtitle_match(q: str, order: List[int], norms: List[str]) -> Optional[int]:
    """Encontra primeiro índice correspondente por prefixo, palavra ou substring."""
    for pred in (
        lambda i: norms[i].startswith(q),
        lambda i: any(tok.lstrip("(").startswith(q) for tok in norms[i].split()),
        lambda i: q in norms[i],
    ):
        hit = next((i for i in order if pred(i)), None)
        if hit is not None:
            return hit
    return None


def compute_typeahead_order(current_idx: int, count: int, buf_len: int) -> List[int]:
    """Calcula ordem circular de busca type-ahead a partir do item atual."""
    if count <= 0:
        return []
    start = (current_idx + 1) % count if buf_len == 1 else max(0, current_idx)
    return [(start + i) % count for i in range(count)]
