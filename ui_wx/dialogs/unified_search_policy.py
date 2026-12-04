# Role: policy
"""Políticas puras de indexação e filtragem da Busca Unificada no Roteiro Vivo."""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple
import unicodedata

from ui_wx.script_text import extract_audio_tags, get_line_speakers

FILTER_OPTIONS: List[str] = [
    "Tudo (Texto, Personagem, Tags e Comentários)",
    "Apenas Texto da Fala",
    "Apenas Nome do Personagem",
    "Apenas Tags de Instrução [...]",
    "Apenas Comentários do Editor //",
]


@lru_cache(maxsize=4096)
def _norm(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


def build_search_index(project: Any) -> List[Dict[str, Any]]:
    """Constrói índice normalizado de falas, palavras, tags e comentários do projeto."""
    index: List[Dict[str, Any]] = []
    for act in project.acts:
        for sc_idx, sc in enumerate(act.scenes):
            sc_title = sc.title or f"Cena {sc_idx + 1}"
            for line in sc.lines:
                comments_norm: List[Tuple[str, str]] = []
                if "//" in line.text:
                    part = line.text.split("//", 1)[1]
                    comments_norm.append((part, _norm(part)))
                for note in getattr(line, "editor_notes", []):
                    comments_norm.append((note, _norm(note)))
                index.append({
                    "act_id": act.id,
                    "scene_id": sc.id,
                    "scene_title": sc_title,
                    "line_id": line.id,
                    "speaker": line.speaker,
                    "text": line.text,
                    "norm_text": _norm(line.text),
                    "words_norm": [(_norm(w.text), w.id, i) for i, w in enumerate(line.words)],
                    "first_word_id": line.words[0].id if line.words else None,
                    "norm_speaker": _norm(line.speaker),
                    "norm_speakers": [_norm(s) for s in get_line_speakers(line)],
                    "tags_norm": [(t, _norm(t)) for t in extract_audio_tags(line.text)],
                    "comments_norm": comments_norm,
                })
    return index


def collect_all_records(project: Any) -> List[Dict[str, Any]]:
    """Lista todas as falas do projeto em formato compacto para inspeção."""
    records: List[Dict[str, Any]] = []
    for act in project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                records.append({"line_id": ln.id, "speaker": ln.speaker, "text": ln.text})
    return records


def make_search_match(
    rec: Dict[str, Any],
    word_idx: int,
    word_id: Optional[str],
    match_type: str,
    snippet: str,
) -> Dict[str, Any]:
    """Cria registro padronizado de ocorrência preservando `snippet` e `preview`."""
    return {
        "act_id": rec["act_id"],
        "scene_id": rec["scene_id"],
        "scene_title": rec["scene_title"],
        "line_id": rec["line_id"],
        "speaker": rec["speaker"],
        "text": rec["text"],
        "word_idx": word_idx,
        "word_id": word_id,
        "match_type": match_type,
        "snippet": snippet,
        "preview": snippet,
    }


def filter_search_matches(
    search_index: List[Dict[str, Any]],
    norm_q: str,
    filter_idx: int,
) -> List[Dict[str, Any]]:
    """Filtra o índice pré-normalizado conforme categoria selecionada."""
    if not norm_q:
        return []
    matches: List[Dict[str, Any]] = []
    for rec in search_index:
        matched_text_here = False
        if filter_idx in (0, 1) and norm_q in rec["norm_text"]:
            matched_text_here = True
            w_idx, w_id = next(
                ((i_w, wid) for wn, wid, i_w in rec["words_norm"] if norm_q in wn),
                (0, None),
            )
            matches.append(make_search_match(rec, w_idx, w_id, "Texto", rec["text"][:60]))

        if filter_idx in (0, 2) and not matched_text_here:
            if norm_q in rec["norm_speaker"] or any(norm_q in ns for ns in rec["norm_speakers"]):
                matches.append(
                    make_search_match(
                        rec, 0, rec["first_word_id"], "Personagem", f"Personagem: {rec['speaker']}"
                    )
                )

        if filter_idx in (0, 3):
            for t, t_norm in rec["tags_norm"]:
                if norm_q in t_norm:
                    matches.append(
                        make_search_match(
                            rec, 0, rec["first_word_id"], "Tag", f"[{t}] na fala de {rec['speaker']}"
                        )
                    )
                    break

        if filter_idx in (0, 4):
            for comment_part, c_norm in rec["comments_norm"]:
                if norm_q in c_norm:
                    matches.append(
                        make_search_match(
                            rec,
                            0,
                            rec["first_word_id"],
                            "Comentário",
                            f"//{comment_part.strip()[:50]}",
                        )
                    )
                    break
    return matches
