# Role: policy
"""Políticas puras de resolução de cursor, pré-rolagem contínua e fatiamento de reprodução."""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, Optional, Tuple

from backend.engine.audio.timeline_ripple_policy import find_line_by_id, find_word_by_id
from backend.models.project import DialogueLine, ProjectModel, StemLayer, WordToken


def _s_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    return int(round(num)) if math.isfinite(num) else default


def resolve_playback_cursor_target(
    project: ProjectModel, cursor_ms: Optional[int], line_id: Optional[str], word_id: Optional[str],
) -> Tuple[Optional[DialogueLine], Optional[WordToken], int, int]:
    """Resolve fala, palavra, deslocamento relativo na fala e instante absoluto de início."""
    safe_cursor = None if cursor_ms is None else max(0, _s_int(cursor_ms, 0))
    target_word_id = word_id
    if not target_word_id and project.selected_word_id:
        _, _, sel_w = find_word_by_id(project, project.selected_word_id)
        if sel_w and (safe_cursor is None or abs(max(0, _s_int(sel_w.start_ms, 0)) - safe_cursor) <= 80):
            target_word_id = sel_w.id

    _, line_from_word, word = find_word_by_id(project, target_word_id)
    _, line_explicit = find_line_by_id(project, line_id or project.selected_line_id)
    if line_id and line_explicit:
        line = line_explicit
        if word and all(w.id != word.id for w in line.words):
            word = line.words[0] if line.words else None
    else:
        line = line_from_word or line_explicit

    line_s = max(0, _s_int(line.start_ms, 0)) if line is not None else 0
    line_e = max(line_s, _s_int(line.end_ms, line_s)) if line is not None else 0
    if safe_cursor is not None and (line is None or not (line_s <= safe_cursor <= line_e)):
        for act in project.acts:
            for sc in act.scenes:
                for ln in sc.lines:
                    ln_s = max(0, _s_int(ln.start_ms, 0))
                    ln_e = max(ln_s, _s_int(ln.end_ms, ln_s))
                    if ln_s <= safe_cursor <= ln_e:
                        line = ln
                        word = next(
                            (
                                w for w in ln.words
                                if max(0, _s_int(w.start_ms, 0)) <= safe_cursor <= max(max(0, _s_int(w.start_ms, 0)), _s_int(w.end_ms, 0))
                            ),
                            ln.words[0] if ln.words else None,
                        )
                        break

    if line is None and project.acts and project.acts[0].scenes and project.acts[0].scenes[0].lines:
        line = project.acts[0].scenes[0].lines[0]
        if word is None and line.words:
            word = line.words[0]

    rel_word_ms = 0
    if line is not None:
        line_s = max(0, _s_int(line.start_ms, 0))
        line_e = max(line_s, _s_int(line.end_ms, line_s))
        if word is not None and any(w.id == word.id for w in line.words):
            if line.words and line.words[0].id == word.id:
                abs_start_ms = line_s
            else:
                word_s = max(line_s, _s_int(word.start_ms, line_s))
                rel_word_ms = max(0, word_s - line_s)
                abs_start_ms = line_s + rel_word_ms
        elif safe_cursor is not None and line_s <= safe_cursor <= line_e:
            rel_word_ms = max(0, safe_cursor - line_s)
            abs_start_ms = safe_cursor
        else:
            abs_start_ms = line_s
    else:
        abs_start_ms = max(0, safe_cursor if safe_cursor is not None else _s_int(project.cursor_ms, 0))

    return line, word, rel_word_ms, abs_start_ms


def resolve_continuous_preroll_start_ms(
    project: ProjectModel, line: Optional[DialogueLine], rel_word_ms: int, abs_start_ms: int,
    cursor_ms: Optional[int], duration_ms: Optional[int],
    resolve_event_window_fn: Callable[[ProjectModel, Any], Tuple[int, int]],
) -> int:
    """Ajusta o ponto de início contínuo para incluir pré-rolagem de eventos ou cenário."""
    eff_start_ms, preroll_hit = max(0, _s_int(abs_start_ms, 0)), False
    if line is not None and max(0, _s_int(rel_word_ms, 0)) == 0:
        line_word_ids = {w.id for w in line.words}
        for act in project.acts:
            for sc in act.scenes:
                if any(ln.id == line.id for ln in sc.lines):
                    is_first_in_sc = bool(sc.lines and sc.lines[0].id == line.id)
                    for evt in getattr(sc, "scene_events", []) or []:
                        if getattr(evt, "muted", False):
                            continue
                        has_preroll_off = _s_int(getattr(evt, "offset_ms", 0), 0) < 0
                        has_scene_pre = is_first_in_sc and evt.layer in (StemLayer.AMBIENCE, StemLayer.MUSIC) and _s_int(getattr(sc, "intro_preroll_ms", 0), 0) > 0
                        if (has_preroll_off or has_scene_pre) and ((evt.anchor_word_id in line_word_ids) or (evt.anchor_word_id is None and is_first_in_sc) or has_scene_pre):
                            ev_s, _ = resolve_event_window_fn(project, evt)
                            safe_ev_s = _s_int(ev_s, eff_start_ms)
                            if safe_ev_s < eff_start_ms:
                                eff_start_ms, preroll_hit = max(0, safe_ev_s), True
                    break
    if not preroll_hit:
        cont_pre = max(0, _s_int(getattr(project.settings, "continuous_preroll_ms", 0), 0))
        if cont_pre > 0 and cursor_ms is not None and duration_ms is None:
            eff_start_ms = max(0, eff_start_ms - min(5000, cont_pre))
    return eff_start_ms


def compute_story_end_ms(project: ProjectModel) -> int:
    """Retorna o instante final da história com cauda de segurança de 350ms."""
    last_line_end_ms = max(
        (max(0, _s_int(ln.start_ms, 0), _s_int(ln.end_ms, 0)) for act in project.acts for sc in act.scenes for ln in sc.lines),
        default=14000,
    )
    return max(0, last_line_end_ms + 350)


def build_playback_context(
    abs_start_ms: int, duration_ms: Optional[int], mode: str,
    line: Optional[DialogueLine], word: Optional[WordToken], loop: bool,
) -> Dict[str, Any]:
    """Cria dicionário padronizado de contexto de reprodução para hot-swap."""
    safe_abs = max(0, _s_int(abs_start_ms, 0))
    safe_dur = None if duration_ms is None else max(0, _s_int(duration_ms, 0))
    return {
        "cursor_ms": safe_abs,
        "duration_ms": safe_dur,
        "mode": mode,
        "line_id": line.id if line else None,
        "word_id": word.id if word else None,
        "loop": bool(loop),
    }


def build_continuous_playback_response(
    line: Optional[DialogueLine], word: Optional[WordToken],
    abs_start_ms: int, played_duration_ms: int, loop: bool,
) -> Dict[str, Any]:
    """Constrói resposta da reprodução contínua a partir do cursor ou trecho."""
    safe_abs = max(0, _s_int(abs_start_ms, 0))
    safe_played = max(0, _s_int(played_duration_ms, 0))
    word_txt = (word.text or "") if word else ""
    return {
        "ok": True,
        "is_playing": True,
        "mode": "CONTINUOUS",
        "line_id": line.id if line else None,
        "word_id": word.id if word else None,
        "word_text": word_txt,
        "cursor_ms": safe_abs,
        "played_duration_ms": safe_played,
        "loop": bool(loop),
        "spoken": f"Reproduzindo da palavra '{word_txt}' em diante." if word else f"Reproduzindo em {(safe_abs / 1000.0):.1f}s em diante.",
    }


def resolve_preview_refresh_window(
    project: ProjectModel, line_id: Optional[str], word_id: Optional[str],
    preview_duration_ms: int, start_word_id: Optional[str], end_word_id: Optional[str],
) -> Tuple[Optional[DialogueLine], int, int]:
    """Resolve fala, offset relativo em ms e duração do micro-preview após parada."""
    _, line = find_line_by_id(project, line_id or project.selected_line_id)
    if line is None and project.acts and project.acts[0].scenes and project.acts[0].scenes[0].lines:
        line = project.acts[0].scenes[0].lines[0]
    if line is None:
        return None, 0, 0
    words = list(line.words or [])
    start_w = next((w for w in words if w.id == start_word_id), None) if start_word_id else None
    end_w = next((w for w in words if w.id == end_word_id), None) if end_word_id else None
    if start_w is None:
        target_wid = word_id or project.selected_word_id
        start_w = next((w for w in words if w.id == target_wid), None)
    line_s = max(0, _s_int(line.start_ms, 0))
    start_ws = max(line_s, _s_int(start_w.start_ms, line_s)) if start_w is not None else line_s
    end_we = max(0, _s_int(end_w.end_ms, 0)) if end_w is not None else 0
    rel_start_ms = max(0, start_ws - line_s) if (start_w is not None and words and words[0].id != start_w.id) else 0
    eff_dur_ms = (
        max(250, min(3500, end_we - (line_s + rel_start_ms) + 80))
        if (start_w is not None and end_w is not None and end_we > start_ws)
        else max(250, _s_int(preview_duration_ms, 250))
    )
    return line, rel_start_ms, eff_dur_ms
