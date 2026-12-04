# Role: controller
"""Manipulador de teclado: edição, diálogos, deleção, voz, busca e metadados."""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict
import wx

import backend.main as bm
from ui_wx.clipboard_sfx_helper import (
    handle_script_copy_sfx,
    handle_script_copy_text,
    handle_script_paste,
)
from ui_wx.dialogs.project_dialogs import ImportAudioDialog
from ui_wx.focus_guard import is_window_alive
from ui_wx.script_text import get_line_speakers

_LOGGER = logging.getLogger(__name__)


def _handle_delete_and_cut(panel: Any, ctx: Dict[str, Any]) -> bool:
    key_code, ctrl, alt, shift, is_repeat = ctx["key_code"], ctx["ctrl"], ctx["alt"], ctx["shift"], ctx["is_repeat"]
    cur_line, cur_word, resolved, inside = ctx["cur_line"], ctx["cur_word"], ctx["resolved"], ctx["inside"]

    is_ctrl_backspace = ctrl and not alt and key_code == wx.WXK_BACK
    is_line_sel_del = (
        not ctrl and not alt and not shift
        and key_code == wx.WXK_DELETE
        and bool(resolved and inside and resolved["kind"] == "lines")
    )
    if is_ctrl_backspace or is_line_sel_del:
        if is_repeat or not cur_line:
            return True
        target_ids = resolved["line_ids"] if (resolved and inside and resolved["kind"] == "lines") else [cur_line.id]
        panel.delete_lines_with_ripple(target_ids)
        return True

    if key_code == wx.WXK_DELETE and shift and not ctrl and not alt:
        if not is_repeat:
            panel.remove_anchored_sfx_at_cursor()
        return True

    if key_code == wx.WXK_DELETE and not ctrl and not alt:
        if is_repeat:
            return True
        if resolved and inside and resolved["kind"] == "words":
            sel_txt, s_ms, e_ms = resolved["text"], int(resolved["start_ms"]), int(resolved["end_ms"])
            res = bm.cut_word(start_ms=s_ms, end_ms=e_ms)
            if res.get("ok", True):
                panel.controller.record_client_action("SELECTION_CUT", f"Corte de seleção: {s_ms}-{e_ms}ms", {"selection_start_ms": s_ms, "selection_end_ms": e_ms})
                panel.selection = None
                panel.controller.selected_line_ids = []
                panel.pending_anchor = None
                panel.sync_from_project()
                panel.controller.announce(f'Trecho "{sel_txt}" cortado com Zero-Crossing e micro-crossfade.')
            else:
                panel.controller.announce(res.get("spoken") or "Não foi possível cortar o trecho selecionado.")
            return True
        if cur_word:
            w_txt = cur_word.text
            res = bm.cut_word(word_id=cur_word.id)
            if res.get("ok", True):
                panel.word_idx = max(0, panel.word_idx - 1)
                panel.sync_from_project()
                panel.controller.announce(f"Palavra '{w_txt}' cortada com Zero-Crossing e Ripple aplicado.")
            else:
                panel.controller.announce(res.get("spoken") or "Não foi possível cortar a palavra.")
        return True

    return False


def _handle_voice_and_credits(panel: Any, ctx: Dict[str, Any]) -> bool:
    ch, ctrl, alt, shift, is_repeat = ctx["ch"], ctx["ctrl"], ctx["alt"], ctx["shift"], ctx["is_repeat"]
    cur_line = ctx["cur_line"]

    if ch == "g" and ctrl and not alt:
        if not is_repeat:
            panel.open_jump_direct_dialog()
        return True
    if ch == "g" and not ctrl and not alt:
        if not is_repeat and cur_line:
            panel.trigger_generation(force_new=bool(shift))
        return True
    if ch == "v" and ctrl and not alt:
        return True if is_repeat else handle_script_paste(panel, open_dialog=shift)
    if ch == "v" and not ctrl and not alt:
        if is_repeat or not cur_line:
            return True
        if shift:
            spks = get_line_speakers(cur_line)
            target_spk = (getattr(cur_line, "last_generated_speaker", None) or (spks[0] if spks else cur_line.speaker) or "NARRADOR").strip().upper()
            res = bm.update_elevenlabs_cast(bm.ElevenLabsCastUpdateRequest(speaker=target_spk, character_name=target_spk, direction=-1, active_panel="SCRIPT"))
            panel._refresh_ui()
            if res.get("spoken"):
                panel.controller.announce(res["spoken"])
            return True
        panel.open_voice_catalog_dialog(initial_tab="MY_VOICES")
        return True
    if ch == "b" and not ctrl and not alt:
        if not is_repeat and cur_line:
            panel.open_voice_catalog_dialog(initial_tab="COMMUNITY")
        return True
    if ch == "c" and ctrl and not alt:
        if is_repeat:
            return True
        return handle_script_copy_text(panel) if shift else handle_script_copy_sfx(panel)
    if ch == "c" and not ctrl and not alt:
        if is_repeat or not cur_line:
            return True
        res = bm.get_elevenlabs_status(line_id=cur_line.id, active_panel="SCRIPT", fetch_live=False)
        panel.controller.announce(panel.format_credits_status_short(res))
        if bm.state.elevenlabs.has_api_key() and not bm.state.elevenlabs._is_test_runtime():
            line_ref = cur_line.id
            def _refresh_credits_bg() -> None:
                try:
                    live = bm.get_elevenlabs_status(line_id=line_ref, active_panel="SCRIPT", fetch_live=True)
                    if not live.get("subscription", {}).get("live_from_api") or not is_window_alive(panel):
                        return
                    msg = panel.format_credits_status_short(live)
                    panel.controller._dispatch_ui(
                        lambda txt=msg: panel.controller.announce(txt, priority="polite") if is_window_alive(panel) else None
                    )
                except Exception as exc:
                    _LOGGER.debug("Falha ao atualizar créditos ElevenLabs em segundo plano: %s", exc)
            threading.Thread(target=_refresh_credits_bg, daemon=True).start()
        return True
    return False


def handle_editing_dialogs_key(panel: Any, ctx: Dict[str, Any]) -> bool:
    key_code, ch = ctx["key_code"], ctx["ch"]
    ctrl, alt, shift, is_repeat = ctx["ctrl"], ctx["alt"], ctx["shift"], ctx["is_repeat"]
    cur_line, cur_scene, lines = ctx["cur_line"], ctx["cur_scene"], ctx["lines"]

    if ch == "v" and alt and not ctrl and not shift and not is_repeat and cur_line:
        from ui_wx.dialogs.studio_diagnostics_dialogs import LineVoiceExpressionDialog
        dlg = LineVoiceExpressionDialog(panel, panel.controller, cur_line, origin_control=panel.list_ctrl)
        dlg.ShowModal()
        dlg.Destroy()
        panel.sync_from_project()
        return True
    if ch == "c" and alt and not ctrl and not shift:
        if not is_repeat:
            panel.open_scene_manager_dialog()
        return True
    if key_code == wx.WXK_INSERT and not ctrl and not alt:
        if not is_repeat and cur_line:
            panel.open_insert_lines_dialog("before" if shift else "after")
        return True
    if ch == "h" and not ctrl and not alt:
        if is_repeat or not cur_line:
            return True
        if shift:
            panel.announce_line_comment()
            return True
        panel.controller.announce(panel.line_details(cur_line, panel.line_idx, len(lines), cur_scene))
        panel.controller.record_client_action("LINE_DETAILS", f"Detalhes da fala {cur_line.id}", {"line_id": cur_line.id})
        return True
    if ch == "u" and not ctrl and not alt:
        if not is_repeat:
            panel.controller.announce_queue_status()
        return True
    if ch == "l" and shift and not ctrl and not alt:
        if not is_repeat and cur_line:
            panel.open_voice_tracks_dialog()
        return True
    if ch == "i" and not ctrl and not alt:
        if not is_repeat and cur_line and cur_scene:
            dlg = ImportAudioDialog(panel, panel.controller, cur_line, cur_scene.id, origin_control=panel.list_ctrl)
            dlg.ShowModal()
            dlg.Destroy()
            panel.sync_from_project()
        return True
    if _handle_delete_and_cut(panel, ctx):
        return True
    if _handle_voice_and_credits(panel, ctx):
        return True
    if ch == "f" and ctrl and not alt:
        if not is_repeat:
            panel.open_unified_search_dialog()
        return True
    if key_code == wx.WXK_F3 and not ctrl and not alt:
        if not is_repeat:
            panel.navigate_search_occurrences(-1 if shift else 1)
        return True
    if ch == "f" and shift and not ctrl and not alt:
        if not is_repeat and cur_line:
            panel.open_speaker_edit_dialog()
        return True
    if ch == "f" and not shift and not ctrl and not alt:
        if not is_repeat and cur_line:
            panel.open_line_edit_dialog()
        return True
    if ch == "n" and not ctrl and not alt:
        if not is_repeat and cur_scene:
            panel.open_paste_script_dialog()
        return True
    if ch == "w" and not ctrl and not shift and not alt:
        if not is_repeat and cur_line:
            panel.open_automation_keyframe_dialog()
        return True
    if ch == "m" and alt and not ctrl and not shift:
        if not is_repeat:
            panel.open_publication_metadata_dialog()
        return True
    if ctrl and not alt and not shift and (key_code in (ord("M"), ord("m")) or ch == "m"):
        if not is_repeat:
            panel.merge_current_or_selected_lines()
        return True
    return False
