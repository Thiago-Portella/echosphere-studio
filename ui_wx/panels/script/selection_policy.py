# Role: policy
"""Políticas puras de seleção em 2 níveis (palavras e falas) do Roteiro Vivo."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple


def global_index_of(flat_lines: List[Dict[str, Any]], line_id: Optional[str]) -> int:
    if not line_id:
        return -1
    for i, f in enumerate(flat_lines):
        if f["line"].id == line_id:
            return i
    return -1


def resolve_selection(flat_lines: List[Dict[str, Any]], sel: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not sel:
        return None
    if sel.get("kind") == "words":
        f = next((x for x in flat_lines if x["line"].id == sel.get("line_id")), None)
        if not f:
            return None
        words = f["line"].words
        ia = next((i for i, w in enumerate(words) if w.id == sel.get("anchor_word_id")), -1)
        ib = next((i for i, w in enumerate(words) if w.id == sel.get("focus_word_id")), -1)
        if ia < 0 or ib < 0:
            return None
        a, b = min(ia, ib), max(ia, ib)
        sw = words[a : b + 1]
        return {
            "kind": "words",
            "line": f["line"],
            "scene": f["scene"],
            "a": a,
            "b": b,
            "start_ms": sw[0].start_ms,
            "end_ms": sw[-1].end_ms,
            "text": " ".join(w.text for w in sw),
        }
    explicit_ids = sel.get("line_ids")
    if explicit_ids:
        wanted = set(explicit_ids)
        matched = [(i, r) for i, r in enumerate(flat_lines) if r["line"].id in wanted]
        if not matched:
            return None
        indices = [i for i, _ in matched]
        rng = [r for _, r in matched]
        return {
            "kind": "lines",
            "ga": indices[0],
            "gb": indices[-1],
            "indices": frozenset(indices),
            "start_ms": rng[0]["line"].start_ms,
            "end_ms": rng[-1]["line"].end_ms,
            "line_ids": [r["line"].id for r in rng],
        }
    ga0 = global_index_of(flat_lines, sel.get("anchor_line_id"))
    gb0 = global_index_of(flat_lines, sel.get("focus_line_id"))
    if ga0 < 0 or gb0 < 0:
        return None
    ga, gb = min(ga0, gb0), max(ga0, gb0)
    rng = flat_lines[ga : gb + 1]
    return {
        "kind": "lines",
        "ga": ga,
        "gb": gb,
        "start_ms": rng[0]["line"].start_ms,
        "end_ms": rng[-1]["line"].end_ms,
        "line_ids": [r["line"].id for r in rng],
    }


def is_inside_selection(
    flat_lines: List[Dict[str, Any]],
    g: int,
    w: int,
    resolved: Optional[Dict[str, Any]],
) -> bool:
    if not resolved or g < 0:
        return False
    if resolved["kind"] == "lines":
        explicit_indices = resolved.get("indices")
        if explicit_indices is not None:
            return g in explicit_indices
        return resolved["ga"] <= g <= resolved["gb"]
    if g >= len(flat_lines):
        return False
    f = flat_lines[g]
    return bool(f["line"].id == resolved["line"].id and resolved["a"] <= w <= resolved["b"])


def selection_note(resolved: Optional[Dict[str, Any]], before_inside: bool, after_inside: bool) -> str:
    if not resolved or before_inside == after_inside:
        return ""
    return " (dentro da seleção)" if after_inside else " (fora da seleção)"


def describe_selection(res: Optional[Dict[str, Any]]) -> str:
    if not res:
        return ""
    if res["kind"] == "words":
        n = res["b"] - res["a"] + 1
        return f'seleção: "{res["text"]}" ({n} {"palavra" if n == 1 else "palavras"})'
    line_ids = res.get("line_ids")
    n = len(line_ids) if line_ids is not None else (res["gb"] - res["ga"] + 1)
    return f"{n} {'fala selecionada' if n == 1 else 'falas selecionadas'}"


def describe_word_selection_short(
    res: Optional[Dict[str, Any]],
    edge_word_text: str,
    is_home_end: bool = False,
) -> str:
    if not res:
        return ""
    n = res["b"] - res["a"] + 1
    word_noun = "palavra" if n == 1 else "palavras"
    prefix = f'Até "{edge_word_text}"' if is_home_end else f'"{edge_word_text}"'
    return f"{prefix} (seleção: {n} {word_noun})"


def build_selection_context_info(
    flat_lines: List[Dict[str, Any]],
    resolved: Optional[Dict[str, Any]],
    inside: bool,
) -> Tuple[List[str], Optional[Dict[str, Any]]]:
    if not (resolved and inside):
        return [], None
    if resolved.get("kind") == "lines":
        ids = list(resolved["line_ids"])
        first_ln = flat_lines[resolved["ga"]]["line"]
        return ids, {
            "kind": "lines",
            "line_ids": ids,
            "count": len(ids),
            "start_ms": int(resolved["start_ms"]),
            "end_ms": int(resolved["end_ms"]),
            "first_line_id": first_ln.id,
            "first_word_id": first_ln.words[0].id if first_ln.words else None,
        }
    ln_sel = resolved["line"]
    sw = ln_sel.words
    a_idx, b_idx = int(resolved["a"]), int(resolved["b"])
    start_ms = ln_sel.start_ms if a_idx == 0 else int(resolved["start_ms"])
    return [], {
        "kind": "words",
        "line_id": ln_sel.id,
        "word_count": b_idx - a_idx + 1,
        "text": resolved["text"],
        "start_ms": start_ms,
        "end_ms": int(resolved["end_ms"]),
        "first_word_id": sw[a_idx].id if sw else None,
    }


def compute_word_selection_step(
    current_sel: Optional[Dict[str, Any]],
    line_id: str,
    words: List[Any],
    word_idx: int,
    step: int,
) -> Tuple[int, Dict[str, Any], bool]:
    same_sel = (
        current_sel
        if (current_sel and current_sel.get("kind") == "words" and current_sel.get("line_id") == line_id)
        else None
    )
    anchor_id = (
        same_sel["anchor_word_id"]
        if same_sel
        else (words[word_idx].id if word_idx < len(words) else words[0].id)
    )
    next_w = max(0, min(len(words) - 1, word_idx + step)) if same_sel else word_idx
    final_w = next_w if same_sel else max(0, min(len(words) - 1, word_idx + step))
    final_sel = {
        "kind": "words",
        "line_id": line_id,
        "anchor_word_id": anchor_id,
        "focus_word_id": words[final_w].id,
    }
    return final_w, final_sel, bool(same_sel)
