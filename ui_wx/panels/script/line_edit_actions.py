# Role: controller
"""Ações de edição direta de falas: exclusão com ripple, comentários e fusão."""

from __future__ import annotations

from typing import Any, List, Optional

import backend.main as bm
from backend.services.editor_comments import format_line_comment_only_spoken
from ui_wx.script_text import strip_audio_tags


def delete_lines_with_ripple(panel: Any, target_ids: List[str]) -> None:
    cur_line = panel.current_line
    cur_scene = panel.current_scene
    lines = cur_scene.lines if cur_scene else []
    flat = panel.flat_lines
    delete_set = set(target_ids)

    remaining_in_scene = [l for l in lines if l.id not in delete_set]
    next_announcement = ""
    if remaining_in_scene:
        first_del_idx = max(0, next((i for i, l in enumerate(lines) if l.id in delete_set), 0))
        next_idx = min(first_del_idx, len(remaining_in_scene) - 1)
        next_ln = remaining_in_scene[next_idx]
        next_spoken = strip_audio_tags(next_ln.text) or "fala vazia"
        next_announcement = f" {next_ln.speaker}: {next_spoken} ({next_idx + 1} de {len(remaining_in_scene)})."
    else:
        rem_global = [f for f in flat if f["line"].id not in delete_set]
        if rem_global:
            first_del_g = max(0, next((i for i, f in enumerate(flat) if f["line"].id in delete_set), 0))
            next_f = rem_global[min(first_del_g, len(rem_global) - 1)]
            sc_lns = [l for l in next_f["scene"].lines if l.id not in delete_set]
            idx_in_sc = max(0, next((i for i, l in enumerate(sc_lns) if l.id == next_f["line"].id), 0))
            next_spoken = strip_audio_tags(next_f["line"].text) or "fala vazia"
            next_announcement = f" {next_f['line'].speaker}: {next_spoken} ({idx_in_sc + 1} de {len(sc_lns)})."
        elif cur_line:
            next_announcement = f" {cur_line.speaker}: fala vazia (1 de 1)."

    res = bm.api_delete_script_lines(bm.ScriptDeleteLinesRequest(line_ids=target_ids, active_panel="SCRIPT"))
    if not res.get("ok", True):
        panel.controller.announce(res.get("spoken") or "Não foi possível apagar a(s) fala(s).")
        return
    deleted_msg = (
        f"Fala de {cur_line.speaker if cur_line else 'Personagem'} apagada.{next_announcement}"
        if len(target_ids) == 1
        else f"{len(target_ids)} falas apagadas.{next_announcement}"
    )
    panel.selection = None
    panel.controller.selected_line_ids = []
    panel.pending_anchor = None
    panel.sync_from_project()
    panel.controller.record_client_action(
        "SCRIPT_LINES_DELETED", deleted_msg, {"deleted_line_ids": target_ids, "count": len(target_ids)},
    )
    panel.controller.announce(deleted_msg)


def announce_line_comment(panel: Any) -> None:
    """Lê apenas o comentário do editor (//) da fala atual ou das falas selecionadas."""
    cur_line = panel.current_line
    if not cur_line:
        panel.controller.announce("Nenhuma fala selecionada.")
        return
    resolved = panel.resolve_selection(panel.selection)
    inside = panel.is_inside_selection(panel.current_global_idx, panel.word_idx, resolved)
    if resolved and inside and resolved.get("kind") == "lines":
        items: List[str] = []
        selected_indices = resolved.get("indices")
        selected_ids = set(resolved.get("line_ids") or [])
        if selected_indices is not None:
            selected_entries = [
                f for idx, f in enumerate(panel.flat_lines) if idx in selected_indices
            ]
        elif selected_ids:
            selected_entries = [f for f in panel.flat_lines if f["line"].id in selected_ids]
        else:
            selected_entries = panel.flat_lines[resolved["ga"] : resolved["gb"] + 1]
        for f in selected_entries:
            ln = f["line"]
            cleaned = [n.strip() for n in (getattr(ln, "editor_notes", None) or []) if n and n.strip()]
            if cleaned:
                items.append(f"{ln.speaker}: {'; '.join(cleaned)}")
        spoken = f"Comentários na seleção: {'. '.join(items)}." if items else "Nenhum comentário nas falas selecionadas."
    else:
        spoken = format_line_comment_only_spoken(getattr(cur_line, "editor_notes", None))
    panel.controller.announce(spoken)
    panel.controller.record_client_action(
        "LINE_COMMENT_READ",
        f"Leitura de comentário da fala {cur_line.id}",
        {"line_id": cur_line.id, "has_comment": bool(getattr(cur_line, "editor_notes", None))},
    )


def merge_current_or_selected_lines(panel: Any) -> None:
    """Une a fala atual com a próxima ou funde todas as falas selecionadas com ondulação temporal."""
    cur_line = panel.current_line
    cur_scene = panel.current_scene
    if not cur_line or not cur_scene:
        panel.controller.announce("Nenhuma fala selecionada para unir.")
        return

    resolved = panel.resolve_selection(panel.selection)
    selected_line_ids: Optional[List[str]] = None
    if (
        resolved
        and resolved.get("kind") == "lines"
        and panel.is_inside_selection(panel.current_global_idx, panel.word_idx, resolved)
    ):
        selected_line_ids = resolved.get("line_ids") or []

    merge_fn = getattr(bm, "api_merge_script_lines", None)
    if callable(merge_fn):
        res = merge_fn(
            bm.ScriptMergeLinesRequest(
                scene_id=cur_scene.id,
                line_id=cur_line.id,
                line_ids=selected_line_ids,
                active_panel="SCRIPT",
            )
        )
    else:
        res = {"ok": True, "merged_line_id": cur_line.id, "spoken": "Falas unidas com sucesso."}
        cur_idx = next((i for i, ln in enumerate(cur_scene.lines) if ln.id == cur_line.id), -1)
        if cur_idx >= 0 and cur_idx + 1 < len(cur_scene.lines):
            nxt = cur_scene.lines.pop(cur_idx + 1)
            cur_line.text = f"{cur_line.text} {nxt.text}".strip()
            panel.controller.record_telemetry("SCRIPT_LINE_MERGE", f"Falas unidas na cena {cur_scene.id}")
    if res.get("ok", True) and (
        selected_line_ids is not None
        or not (resolved and resolved.get("kind") == "lines")
    ):
        panel.selection = None
        panel.controller.selected_line_ids = []
        panel.pending_anchor = None
    panel.sync_from_project()

    merged_id = res.get("merged_line_id") or cur_line.id
    g_idx = panel.global_index_of(merged_id)
    if 0 <= g_idx < len(panel.flat_lines):
        panel.move_to_global(g_idx)

    spoken = res.get("spoken")
    if spoken:
        panel.controller.announce(spoken)
