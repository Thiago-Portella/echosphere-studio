# Role: controller
"""Manipulador de teclado: seleção em 2 níveis, navegação contínua e Tab em eventos."""

from __future__ import annotations

from typing import Any, Dict
import wx

from ui_wx.panels.script import selection_policy as sel_pol
from ui_wx.script_text import strip_audio_tags


def _jump_to_nonempty_scene(panel: Any, step: int) -> bool:
    scenes = panel.all_scenes
    rng = range(panel.scene_idx + 1, len(scenes)) if step > 0 else range(panel.scene_idx - 1, -1, -1)
    target_idx = next((idx for idx in rng if scenes[idx].lines), None)
    if target_idx is None:
        cur_sc = scenes[panel.scene_idx] if 0 <= panel.scene_idx < len(scenes) else None
        title = f" ({cur_sc.title})" if cur_sc else ""
        edge_msg = f"Última cena do roteiro{title}." if step > 0 else f"Primeira cena do roteiro{title}."
        panel.controller.announce(edge_msg)
        return True
    panel.scene_idx, panel.line_idx, panel.word_idx = target_idx, 0, 0
    sc = scenes[target_idx]
    first_ln = sc.lines[0]
    first_w = first_ln.words[0] if first_ln.words else None
    panel.controller.select_word_cursor(
        first_w.id if first_w else "",
        first_w.start_ms if first_w else first_ln.start_ms,
        first_ln.id,
        sc.id,
    )
    panel._refresh_ui()
    if step > 0:
        panel.controller.announce(f"{sc.title}. Ambiente: {sc.environment_preset}. {len(sc.lines)} falas, {len(sc.scene_events)} efeitos sonoros na cena.")
    else:
        panel.controller.announce(f"{sc.title}. Ambiente: {sc.environment_preset}. {len(sc.lines)} falas.")
    return True


def _jump_scene_edge(panel: Any, ctx: Dict[str, Any], to_end: bool) -> bool:
    cur_scene, lines, cur_line = ctx["cur_scene"], ctx["lines"], ctx["cur_line"]
    if ctx["is_repeat"] or not cur_scene or not lines:
        return True
    target_l_idx = len(lines) - 1 if to_end else 0
    target_line = lines[target_l_idx]
    target_w_idx = max(0, len(target_line.words) - 1) if to_end else 0
    target_w = target_line.words[target_w_idx] if target_line.words else None
    g = panel.global_index_of(target_line.id)
    note = panel.selection_note(ctx["inside"], panel.is_inside_selection(g, target_w_idx, ctx["resolved"]))
    panel.line_idx, panel.word_idx, panel.marker_idx = target_l_idx, target_w_idx, -1
    panel.controller.select_word_cursor(
        target_w.id if target_w else "",
        target_w.start_ms if target_w else target_line.start_ms,
        target_line.id,
        cur_scene.id,
    )
    panel._refresh_ui()
    edge = "Fim" if to_end else "Início"
    panel.announce_line_at(g, prefix=f"{edge} da {cur_scene.title}. ", suffix=note, prev_line=cur_line)
    return True


def handle_nav_selection_key(panel: Any, ctx: Dict[str, Any]) -> bool:
    key_code = ctx["key_code"]
    ctrl, alt, shift, is_repeat = ctx["ctrl"], ctx["alt"], ctx["shift"], ctx["is_repeat"]
    cur_line, cur_scene = ctx["cur_line"], ctx["cur_scene"]
    words, lines, flat = ctx["words"], ctx["lines"], ctx["flat"]
    cur_g, resolved, inside = ctx["cur_g"], ctx["resolved"], ctx["inside"]

    if shift and not ctrl and not alt and key_code in (wx.WXK_RIGHT, wx.WXK_LEFT):
        if not cur_line or not words:
            return True
        step = 1 if key_code == wx.WXK_RIGHT else -1
        final_w, final_sel, extending = sel_pol.compute_word_selection_step(panel.selection, cur_line.id, words, panel.word_idx, step)
        panel.move_to_word(final_w)
        res = panel.apply_selection(final_sel, "SELECTION_EXTEND" if extending else "SELECTION_START")
        panel.controller.announce(panel.describe_word_selection_short(res, words[final_w].text, is_home_end=False))
        return True

    if shift and not ctrl and not alt and key_code in (wx.WXK_DOWN, wx.WXK_UP):
        if not cur_line or cur_g < 0:
            return True
        step = 1 if key_code == wx.WXK_DOWN else -1
        line_sel = panel.selection if (panel.selection and panel.selection.get("kind") == "lines") else None
        anchor_id = (
            (line_sel.get("anchor_line_id") or ((line_sel.get("line_ids") or [None])[0]) or cur_line.id)
            if line_sel
            else cur_line.id
        )
        next_g = max(0, min(len(flat) - 1, cur_g + step))
        next_sel = {"kind": "lines", "anchor_line_id": anchor_id, "focus_line_id": flat[next_g]["line"].id}
        if next_g != cur_g:
            panel.move_to_global(next_g)
        res = panel.apply_selection(next_sel, "SELECTION_EXTEND" if line_sel else "SELECTION_START")
        f = flat[next_g]
        edge = ("Fim do roteiro. " if step > 0 else "Início do roteiro. ") if next_g == cur_g else ""
        panel.controller.announce(f"{edge}{f['line'].speaker}: {strip_audio_tags(f['line'].text)} — {panel.describe_selection(res)}.")
        return True

    if shift and not ctrl and not alt and key_code in (wx.WXK_HOME, wx.WXK_END):
        if is_repeat or not cur_line or not words:
            return True
        same_sel = panel.selection if (panel.selection and panel.selection.get("kind") == "words" and panel.selection.get("line_id") == cur_line.id) else None
        fallback_word_id = words[panel.word_idx].id if panel.word_idx < len(words) else words[0].id
        anchor_id = (same_sel.get("anchor_word_id") or fallback_word_id) if same_sel else fallback_word_id
        final_w = 0 if key_code == wx.WXK_HOME else len(words) - 1
        final_sel = {"kind": "words", "line_id": cur_line.id, "anchor_word_id": anchor_id, "focus_word_id": words[final_w].id}
        panel.move_to_word(final_w)
        res = panel.apply_selection(final_sel, "SELECTION_EXTEND" if same_sel else "SELECTION_START")
        panel.controller.announce(panel.describe_word_selection_short(res, words[final_w].text, is_home_end=True))
        return True

    if ctrl and shift and not alt and key_code in (wx.WXK_HOME, wx.WXK_END):
        if is_repeat or not cur_scene or not lines or not cur_line:
            return True
        line_sel = panel.selection if (panel.selection and panel.selection.get("kind") == "lines") else None
        anchor_id = (
            (line_sel.get("anchor_line_id") or ((line_sel.get("line_ids") or [None])[0]) or cur_line.id)
            if line_sel
            else cur_line.id
        )
        target_l_idx = 0 if key_code == wx.WXK_HOME else len(lines) - 1
        target_line = lines[target_l_idx]
        target_w_idx = max(0, len(target_line.words) - 1) if key_code == wx.WXK_END else 0
        target_w = target_line.words[target_w_idx] if target_line.words else None
        panel.line_idx, panel.word_idx, panel.marker_idx = target_l_idx, target_w_idx, -1
        panel.controller.select_word_cursor(target_w.id if target_w else "", target_w.start_ms if target_w else target_line.start_ms, target_line.id, cur_scene.id)
        next_sel = {"kind": "lines", "anchor_line_id": anchor_id, "focus_line_id": target_line.id}
        res = panel.apply_selection(next_sel, "SELECTION_EXTEND" if line_sel else "SELECTION_START")
        edge = f"Início da {cur_scene.title}. " if key_code == wx.WXK_HOME else f"Fim da {cur_scene.title}. "
        panel.controller.announce(f"{edge}{target_line.speaker}: {strip_audio_tags(target_line.text)} — {panel.describe_selection(res)}.")
        return True

    if key_code == wx.WXK_ESCAPE and not ctrl and not alt:
        if is_repeat:
            return True
        if panel.selection or panel.pending_anchor:
            panel.pending_anchor = None
            panel.apply_selection(None, "SELECTION_CLEARED")
            panel.controller.announce("Seleção removida.")
        else:
            panel.controller.announce("Nenhuma seleção ativa.")
        return True

    if ctrl and not alt and not shift and key_code in (wx.WXK_DOWN, wx.WXK_UP):
        return _jump_to_nonempty_scene(panel, 1 if key_code == wx.WXK_DOWN else -1)

    if key_code in (wx.WXK_DOWN, wx.WXK_UP) and not ctrl and not alt and not shift:
        if cur_g < 0:
            return True
        step = 1 if key_code == wx.WXK_DOWN else -1
        if (step > 0 and cur_g < len(flat) - 1) or (step < 0 and cur_g > 0):
            g = cur_g + step
            f = flat[g]
            crossed = f["s_idx"] != panel.scene_idx
            note = panel.selection_note(inside, panel.is_inside_selection(g, 0, resolved))
            panel.move_to_global(g)
            prefix = (f"Entrando na {f['scene'].title} (Ambiente: {f['scene'].environment_preset}). " if step > 0 else f"Voltando para {f['scene'].title}. ") if crossed else ""
            panel.announce_line_at(g, prefix=prefix, suffix=note, prev_line=cur_line)
        else:
            edge_msg = f"Fim do Roteiro ({cur_scene.title if cur_scene else ''}, última fala)." if step > 0 else f"Início do Roteiro ({cur_scene.title if cur_scene else ''}, Fala 1)."
            panel.controller.announce(edge_msg)
        return True

    if ctrl and not shift and not alt and key_code in (wx.WXK_HOME, wx.WXK_END):
        return _jump_scene_edge(panel, ctx, to_end=(key_code == wx.WXK_END))

    if key_code in (wx.WXK_HOME, wx.WXK_END) and not ctrl and not shift and not alt:
        if is_repeat or not words:
            return True
        target_w = 0 if key_code == wx.WXK_HOME else len(words) - 1
        note = panel.selection_note(inside, panel.is_inside_selection(cur_g, target_w, resolved))
        panel.move_to_word(target_w)
        panel.controller.announce(f"{panel.word_announcement(target_w)}{note}")
        return True

    if key_code in (wx.WXK_RIGHT, wx.WXK_LEFT) and not shift and not alt:
        if not words:
            return True
        step = (5 if ctrl else 1) * (1 if key_code == wx.WXK_RIGHT else -1)
        next_w = max(0, min(len(words) - 1, panel.word_idx + step))
        if ctrl and next_w == panel.word_idx:
            edge = "Início" if step < 0 else "Fim"
            panel.controller.announce(f"{edge} da fala: {words[next_w].text}")
            return True
        note = panel.selection_note(inside, panel.is_inside_selection(cur_g, next_w, resolved))
        panel.move_to_word(next_w)
        panel.controller.announce(f"{panel.word_announcement(next_w)}{note}")
        return True

    if key_code == wx.WXK_TAB and not alt and not ctrl:
        if is_repeat:
            return True
        events = (getattr(cur_scene, "scene_events", None) or []) if cur_scene else []
        if not events:
            panel.controller.announce("Nenhum efeito sonoro ancorado nesta cena. Use a tecla E numa palavra para ancorar um efeito.")
            return True
        next_m = (len(events) - 1 if panel.marker_idx <= 0 else panel.marker_idx - 1) if shift else (0 if panel.marker_idx < 0 else (panel.marker_idx + 1) % len(events))
        panel._focus_scene_event(next_m)
        return True

    return False
