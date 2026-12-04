# Role: policy
"""Políticas puras de busca na timeline, propagação ripple e resolução de janelas de eventos."""

import math
from typing import Any, List, Optional, Set, Tuple

from backend.engine.loop_crossfade_policy import resolve_same_layer_auto_crossfade_end_ms
from backend.models.project import AnchoredEvent, DialogueLine, ProjectModel, Scene, StemLayer, WordToken


def _s_int(val: Any, default: int = 0) -> int:
    if val is None or isinstance(val, bool):
        return default
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    return int(round(num)) if math.isfinite(num) else default


def find_word_by_id(project: ProjectModel, word_id: Optional[str]) -> Tuple[Optional[Scene], Optional[DialogueLine], Optional[WordToken]]:
    """Localiza cena, fala e token de palavra pelo identificador."""
    if not word_id:
        return None, None, None
    for act in project.acts:
        for scene in act.scenes:
            for line in scene.lines:
                for word in line.words:
                    if word.id == word_id:
                        return scene, line, word
    return None, None, None


def find_line_by_id(project: ProjectModel, line_id: Optional[str]) -> Tuple[Optional[Scene], Optional[DialogueLine]]:
    """Localiza cena e fala pelo identificador."""
    if not line_id:
        return None, None
    for act in project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                if ln.id == line_id:
                    return sc, ln
    return None, None


def _shift_token_collection(tokens: List[WordToken], floor_ms: int, delta_ms: int, min_dur_ms: int, seen: Set[int]) -> None:
    for tok in tokens:
        if id(tok) in seen:
            continue
        dur = max(min_dur_ms, _s_int(tok.end_ms, 0) - _s_int(tok.start_ms, 0))
        tok.start_ms = max(floor_ms, _s_int(tok.start_ms, 0) + delta_ms)
        tok.end_ms = tok.start_ms + dur
        seen.add(id(tok))


def _shift_line_payload(ln: DialogueLine, delta_ms: int, token_floor_ms: Optional[int], min_tok_dur: int) -> None:
    floor = _s_int(ln.start_ms, 0) if token_floor_ms is None else token_floor_ms
    seen_tokens: Set[int] = set()
    _shift_token_collection(getattr(ln, "words", []) or [], floor, delta_ms, min_tok_dur, seen_tokens)
    for trk in getattr(ln, "voice_tracks", []) or []:
        _shift_token_collection(getattr(trk, "words", []) or [], floor, delta_ms, min_tok_dur, seen_tokens)
        _shift_token_collection(getattr(trk, "unaligned_words", []) or [], floor, delta_ms, min_tok_dur, seen_tokens)
    mk_min = 20 if token_floor_ms is None else 40
    for mk in getattr(ln, "acoustic_markers", []) or []:
        mk_dur = max(mk_min, _s_int(mk.end_ms, 0) - _s_int(mk.start_ms, 0))
        mk.start_ms = max(floor, _s_int(mk.start_ms, 0) + delta_ms)
        mk.end_ms = mk.start_ms + mk_dur


def shift_line_and_following_by_ms(project: ProjectModel, target_line_id: str, delta_ms: int) -> None:
    """Desloca `target_line_id` e todas as falas subsequentes na história por `delta_ms`."""
    safe_delta = _s_int(delta_ms, 0)
    if safe_delta == 0:
        return
    seen_target = False
    for act in project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                seen_target = seen_target or (ln.id == target_line_id)
                if not seen_target:
                    continue
                old_dur = max(200, _s_int(ln.end_ms, 0) - _s_int(ln.start_ms, 0))
                ln.start_ms = max(0, _s_int(ln.start_ms, 0) + safe_delta)
                ln.end_ms = ln.start_ms + old_dur
                _shift_line_payload(ln, safe_delta, None, 40)


def is_first_global_line(project: ProjectModel, line_id: str) -> bool:
    """Retorna True se `line_id` for a primeira fala não-vazia do projeto."""
    for act in project.acts:
        for sc in act.scenes:
            if sc.lines:
                return sc.lines[0].id == line_id
    return False


def adjust_explicit_custom_gap_on_ripple(project: ProjectModel, line: Optional[DialogueLine], net_delta_ms: int) -> None:
    """Ajusta `custom_gap_ms` quando uma fala com pausa explícita sofre ripple."""
    safe_delta = _s_int(net_delta_ms, 0)
    if line is None or safe_delta == 0 or not getattr(line, "timing_explicitly_set", False) or getattr(line, "custom_gap_ms", None) is None:
        return
    updated_gap = _s_int(line.custom_gap_ms, 0) + safe_delta
    line.custom_gap_ms = max(0, updated_gap) if is_first_global_line(project, line.id) else updated_gap


def update_tokens_for_cut(
    words: List[WordToken], cut_s_ms: int, cut_e_ms: int, cut_dur_ms: int, line_start_ms: int, line_end_ms: int,
    shift_before_ms: int = 0, is_sel: bool = True, target_wid: Optional[str] = None, deleted_ids: Optional[Set[str]] = None, clone_ids: Optional[Set[int]] = None,
) -> List[WordToken]:
    """Recalcula tokens de palavras após corte de palavra única ou intervalo selecionado."""
    s_cut, d_cut = max(0, _s_int(cut_s_ms, 0)), max(0, _s_int(cut_dur_ms, 0))
    e_cut, l_start = max(s_cut, _s_int(cut_e_ms, s_cut)), max(0, _s_int(line_start_ms, 0))
    l_end, s_bef = max(l_start, _s_int(line_end_ms, l_start)), _s_int(shift_before_ms, 0)
    kept: List[WordToken] = []
    if not is_sel and target_wid:
        for orig_w in words:
            if orig_w.id == target_wid:
                if deleted_ids is not None:
                    deleted_ids.add(orig_w.id)
                continue
            w = orig_w.model_copy() if (clone_ids and id(orig_w) in clone_ids) else orig_w
            ws, we = _s_int(w.start_ms, 0), _s_int(w.end_ms, 0)
            shift = (d_cut + s_bef) if ws > s_cut else s_bef
            w.start_ms = max(l_start, ws - shift)
            w.end_ms = max(w.start_ms + 40, we - shift)
            kept.append(w)
        return kept
    for orig_w in words:
        os_ms, oe_ms = _s_int(orig_w.start_ms, 0), _s_int(orig_w.end_ms, 0)
        if os_ms >= s_cut and oe_ms <= e_cut:
            if deleted_ids is not None:
                deleted_ids.add(orig_w.id)
            continue
        w = orig_w.model_copy() if (clone_ids and id(orig_w) in clone_ids) else orig_w
        ws, we = os_ms, oe_ms
        if ws < s_cut < we:
            we = max(ws + 40, s_cut) if we <= e_cut else max(ws + 40, we - d_cut)
        elif s_cut <= ws < e_cut:
            ws, we = s_cut, max(s_cut + 40, we - d_cut)
        elif ws >= e_cut:
            ws = max(0, ws - d_cut)
            we = max(ws + 40, we - d_cut)
        w.start_ms = max(l_start, min(l_end, ws - s_bef))
        w.end_ms = max(w.start_ms + 40, min(l_end, we - s_bef))
        if w.end_ms > w.start_ms:
            kept.append(w)
    for i in range(len(kept) - 1):
        if kept[i].end_ms > kept[i + 1].start_ms:
            kept[i].end_ms = max(kept[i].start_ms + 20, kept[i + 1].start_ms)
    return kept


def build_words_preserving_anchors(
    project: ProjectModel, line: DialogueLine, aligned_words: List[WordToken], line_start_ms: int,
) -> List[WordToken]:
    """Preserva IDs originais de palavras com eventos ancorados após realinhamento."""
    fallback = max(0, _s_int(line_start_ms, 0))
    anchored_ids: Set[str] = {
        wid for act in project.acts for sc in act.scenes for ev in getattr(sc, "scene_events", [])
        for wid in (getattr(ev, "anchor_word_id", None), getattr(ev, "end_anchor_word_id", None), *(getattr(kf, "anchor_word_id", None) for kf in (getattr(ev, "automation_keyframes", None) or [])))
        if wid
    }
    old_words = list(line.words or [])
    out: List[WordToken] = []
    for idx, new_w in enumerate(aligned_words):
        s_ms = max(0, _s_int(getattr(new_w, "start_ms", None), fallback))
        e_ms = max(s_ms, _s_int(getattr(new_w, "end_ms", None), s_ms))
        wid = old_words[idx].id if (idx < len(old_words) and old_words[idx].id in anchored_ids) else (str(getattr(new_w, "id", "") or f"w_{idx}"))
        out.append(WordToken(id=wid, text=str(getattr(new_w, "text", "") or ""), start_ms=s_ms, end_ms=e_ms))
    return out


def ripple_subsequent_lines(project: ProjectModel, changed_line_id: str, delta_ms: int) -> None:
    """Desloca temporalmente todas as falas posteriores a `changed_line_id`."""
    safe_delta = _s_int(delta_ms, 0)
    if safe_delta == 0:
        return
    seen_target = False
    for act in project.acts:
        for sc in act.scenes:
            for ln in sc.lines:
                if ln.id == changed_line_id:
                    seen_target = True
                    continue
                if not seen_target:
                    continue
                ln.start_ms = max(0, _s_int(ln.start_ms, 0) + safe_delta)
                ln.end_ms = max(ln.start_ms + 200, _s_int(ln.end_ms, 0) + safe_delta)
                _shift_line_payload(ln, safe_delta, 0, 80)


def resolve_event_raw_start_ms(project: ProjectModel, event: AnchoredEvent) -> Tuple[Optional[Scene], int]:
    """Resolve cena e instante bruto de início de um evento ancorado em milissegundos."""
    safe_off = _s_int(getattr(event, "offset_ms", 0), 0)
    if event.anchor_word_id:
        sc, _, word = find_word_by_id(project, event.anchor_word_id)
        if word:
            eff_sync = _s_int(getattr(event, "sync_point_ms", 0), 0) if (event.layer == StemLayer.SFX and safe_off == 0) else 0
            return sc, max(0, _s_int(word.start_ms, 0) - eff_sync + safe_off)
    for act in project.acts:
        for sc in act.scenes:
            if sc.id == event.scene_id or (not event.scene_id and any(ev.id == event.id for ev in (getattr(sc, "scene_events", None) or []))):
                base = _s_int(sc.lines[0].start_ms, 0) if sc.lines else 0
                return sc, max(0, base + safe_off)
    return None, max(0, safe_off)


def _resolve_end_ms(project: ProjectModel, event: AnchoredEvent) -> Optional[int]:
    for cand_id, word_first in ((getattr(event, "end_anchor_word_id", None), True), (getattr(event, "end_line_id", None), False)):
        if not cand_id:
            continue
        if word_first:
            _, end_line, end_word = find_word_by_id(project, cand_id)
            if end_word or end_line:
                return _s_int(end_word.end_ms if end_word else end_line.end_ms, 0)
        _, end_line = find_line_by_id(project, cand_id)
        if end_line:
            return _s_int(end_line.end_ms, 0)
    return None


def resolve_event_timeline_window(project: ProjectModel, event: AnchoredEvent) -> Tuple[int, int]:
    """Calcula início e fim real em ms de um evento ancorado (intro/outro, saída ou crossfade)."""
    eff_end = _resolve_end_ms(project, event)
    sc, raw_start_ms = resolve_event_raw_start_ms(project, event)
    is_bg = event.layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)
    intro_pre = max(0, _s_int(getattr(sc, "intro_preroll_ms", 0), 0)) if (sc is not None and is_bg) else 0
    outro_post = max(0, _s_int(getattr(sc, "outro_postroll_ms", 0), 0)) if (sc is not None and is_bg) else 0
    start_ms = max(0, raw_start_ms - intro_pre)
    if eff_end is not None:
        return start_ms, max(start_ms + 10, _s_int(eff_end, start_ms) + outro_post)
    safe_cf = max(0, _s_int(getattr(sc, "crossfade_ms", 1200), 1200)) if sc is not None else 1200
    safe_dur = max(0, _s_int(getattr(event, "duration_ms", 0), 0))
    if event.loop_scene and sc is not None and is_bg:
        win_rows = [
            (ev.id, getattr(ev.layer, "value", ev.layer), resolve_event_raw_start_ms(project, ev)[1], 1 if ev.muted else 0, getattr(ev, "end_anchor_word_id", None), str(getattr(ev, "entry_mode", "RIPPLE")))
            for ev in (getattr(sc, "scene_events", None) or [])
            if ev.id == event.id or getattr(ev, "anchor_word_id", None)
        ]
        auto_end = resolve_same_layer_auto_crossfade_end_ms(win_rows, event.id, safe_cf)
        if auto_end is not None:
            return start_ms, max(start_ms + 10, _s_int(auto_end, start_ms) + outro_post)
    if event.loop_scene and sc and sc.lines:
        scene_end = _s_int(sc.lines[-1].end_ms, 0)
        for act in project.acts:
            for idx, s_item in enumerate(act.scenes):
                if s_item.id == sc.id and idx + 1 < len(act.scenes):
                    scene_end += safe_cf
        return start_ms, max(start_ms + safe_dur, scene_end + outro_post)
    return start_ms, start_ms + safe_dur + outro_post
