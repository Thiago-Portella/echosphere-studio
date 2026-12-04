# Role: controller
"""Ações de busca unificada, navegação de ocorrências, seleção por personagem e salto direto."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ui_wx.dialogs.jump_dialog import JumpDirectDialog
from ui_wx.dialogs.unified_search_dialog import UnifiedSearchDialog


def open_unified_search_dialog(panel: Any) -> None:
    """Abre a Busca Unificada no Roteiro (Ctrl+F)."""
    dlg_ref: List[Optional[UnifiedSearchDialog]] = [None]

    def _on_jump(match: Dict[str, Any]) -> None:
        dlg = dlg_ref[0]
        if dlg:
            panel.cached_search_matches = list(dlg.filtered_matches)
            try:
                panel.cached_search_idx = dlg.filtered_matches.index(match)
            except ValueError:
                panel.cached_search_idx = 0
        panel.jump_to_search_result(match)

    def _on_select_speaker(spk: str) -> None:
        panel.select_all_lines_for_speaker(spk)

    dlg = UnifiedSearchDialog(
        parent=panel.GetTopLevelParent(),
        controller=panel.controller,
        origin_element_id="script-timeline-focus-zone",
        origin_control=panel.list_ctrl,
        on_jump=_on_jump,
        on_select_speaker=_on_select_speaker,
    )
    dlg_ref[0] = dlg
    dlg.ShowModal()
    dlg.Destroy()


def jump_to_search_result(panel: Any, match: Dict[str, Any], announce: bool = True) -> None:
    """Move o cursor e foco para o resultado da busca."""
    g_idx = match.get("global_index")
    if g_idx is None or not (0 <= g_idx < len(panel.flat_lines)):
        line_id = match.get("line_id")
        g_idx = panel.global_index_of(line_id)
    if 0 <= g_idx < len(panel.flat_lines):
        panel.move_to_global(g_idx)
        w_idx = match.get("word_idx")
        if w_idx is not None and panel.current_line and 0 <= w_idx < len(panel.current_line.words):
            panel.move_to_word(w_idx)
        if announce:
            panel.announce_line_at(g_idx)


def navigate_search_occurrences(panel: Any, direction: int = 1) -> None:
    """Navega para a próxima (F3) ou anterior (Shift+F3) ocorrência da busca recente."""
    if not panel.cached_search_matches:
        panel.controller.announce("Nenhuma busca recente. Pressione Ctrl+F para buscar.")
        return
    total = len(panel.cached_search_matches)
    panel.cached_search_idx = (panel.cached_search_idx + direction + total) % total
    match = panel.cached_search_matches[panel.cached_search_idx]
    panel.jump_to_search_result(match, announce=False)
    preview = match.get("preview") or match.get("snippet") or match.get("matched_text") or match.get("text") or ""
    spk = match.get("speaker") or ""
    panel.controller.announce(f"Ocorrência {panel.cached_search_idx + 1} de {total}: {spk} — {preview}")


def select_all_lines_for_speaker(panel: Any, speaker: str) -> None:
    """Seleciona em lote todas as falas de um personagem no roteiro."""
    flat = panel.flat_lines
    matching_indices = [
        i for i, f in enumerate(flat)
        if (getattr(f["line"], "speaker", "") or "").strip().lower() == speaker.strip().lower()
    ]
    if not matching_indices:
        panel.controller.announce(f"Nenhuma fala encontrada para o personagem {speaker}.")
        return
    matching_ids = [flat[i]["line"].id for i in matching_indices]
    first_idx = matching_indices[0]
    last_idx = matching_indices[-1]
    panel.move_to_global(first_idx)
    panel.selection = {
        "kind": "lines",
        "anchor_line_id": flat[first_idx]["line"].id,
        "focus_line_id": flat[last_idx]["line"].id,
        "line_ids": matching_ids,
    }
    panel.apply_selection(panel.selection, "BATCH_SPEAKER_SELECT")
    noun = "fala" if len(matching_ids) == 1 else "falas"
    verb = "selecionada" if len(matching_ids) == 1 else "selecionadas"
    panel.controller.announce(f"{len(matching_ids)} {noun} de {speaker} {verb}.")


def open_jump_direct_dialog(panel: Any) -> None:
    """Abre o diálogo de Salto Direto por fala ou tempo (Ctrl+G)."""
    def _on_jump(target: Dict[str, Any]) -> None:
        panel.jump_direct(target)

    dlg = JumpDirectDialog(
        parent=panel.GetTopLevelParent(),
        controller=panel.controller,
        origin_element_id="script-timeline-focus-zone",
        origin_control=panel.list_ctrl,
        on_jump=_on_jump,
    )
    dlg.ShowModal()
    dlg.Destroy()


def jump_direct(panel: Any, target: Dict[str, Any]) -> None:
    """Executa salto direto por número ordinal de fala ou tempo em segundos."""
    mode = target.get("mode")
    flat = panel.flat_lines
    if not flat:
        panel.controller.announce("Roteiro vazio.")
        return

    if mode == "line":
        ord_num = target.get("line_ordinal", 1)
        g_idx = max(0, min(len(flat) - 1, ord_num - 1))
        panel.move_to_global(g_idx)
        panel.announce_line_at(g_idx, prefix=f"Salto direto para fala {g_idx + 1}: ")
    elif mode == "time":
        target_sec = float(target.get("seconds", 0.0))
        target_ms = int(target_sec * 1000)
        best_idx = 0
        best_diff = float("inf")
        for idx, f in enumerate(flat):
            ln = f["line"]
            start = getattr(ln, "start_ms", 0) or 0
            end = getattr(ln, "end_ms", start) or start
            if start <= target_ms <= end:
                best_idx = idx
                break
            diff = min(abs(target_ms - start), abs(target_ms - end))
            if diff < best_diff:
                best_diff = diff
                best_idx = idx

        panel.move_to_global(best_idx)
        cur_line = panel.current_line
        if cur_line and cur_line.words:
            best_w = 0
            best_w_diff = float("inf")
            for w_i, w in enumerate(cur_line.words):
                ws = getattr(w, "start_ms", 0) or 0
                we = getattr(w, "end_ms", ws) or ws
                if ws <= target_ms <= we:
                    best_w = w_i
                    break
                wd = min(abs(target_ms - ws), abs(target_ms - we))
                if wd < best_w_diff:
                    best_w_diff = wd
                    best_w = w_i
            panel.move_to_word(best_w)
        panel.announce_line_at(best_idx, prefix=f"Salto direto para {target_sec:g}s: ")
