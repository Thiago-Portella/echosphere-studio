# Role: controller
"""Despacho de atalhos de teclado e retorno do Rack VST para o Roteiro Vivo."""

from __future__ import annotations

import sys
from typing import Any

import wx

from ui_wx.focus_guard import is_auto_repeat
from ui_wx.panels.vst_rack.vst_view_sync import SEMANTIC_CATEGORIES


def _facade_symbol(name: str, default: Any) -> Any:
    facade = sys.modules.get("ui_wx.panels.vst_rack_panel")
    return getattr(facade, name, default) if facade is not None else default


def return_to_script_panel(panel: Any) -> None:
    frame = panel.GetTopLevelParent()
    if hasattr(frame, "switch_to_panel"):
        frame.switch_to_panel("SCRIPT", announce=False)
        panel.controller.announce("De volta ao Roteiro Vivo.")


def handle_vst_key_down(panel: Any, event: wx.KeyEvent) -> None:
    """Processa atalhos de teclado do Rack VST preservando delegação em métodos da instância."""
    code, ctrl, shift, alt = event.GetKeyCode(), event.ControlDown(), event.ShiftDown(), event.AltDown()
    if code == wx.WXK_TAB and not ctrl and not alt:
        event.Skip()
        return
    auto_rep_fn = _facade_symbol("is_auto_repeat", is_auto_repeat)
    if auto_rep_fn(event) and (alt or ctrl or code not in (wx.WXK_UP, wx.WXK_DOWN, wx.WXK_LEFT, wx.WXK_RIGHT)):
        return

    if code == wx.WXK_SPACE and not alt:
        frame = panel.GetTopLevelParent()
        if hasattr(frame, "script_panel") and hasattr(frame.script_panel, "trigger_contextual_space_playback"):
            frame.script_panel.trigger_contextual_space_playback(loop=shift, ctrl=ctrl)
            return
    if code == wx.WXK_ESCAPE and not ctrl and not alt:
        panel.return_to_script_panel()
        return
    if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not ctrl and not alt:
        panel.announce_parameter_details()
        return
    if code == wx.WXK_DELETE and not alt:
        panel.clear_current_chain() if ctrl else panel.remove_current_plugin()
        return
    if alt and not ctrl and code in (wx.WXK_UP, wx.WXK_DOWN):
        panel.reorder_current_plugin(-1 if code == wx.WXK_UP else 1)
        return
    if code == ord("R") and not ctrl and not alt:
        panel.reset_current_parameter(reset_all=shift)
        return
    if code == ord("P") and not ctrl and not alt:
        panel.open_fx_presets_dialog(focus_save_input=shift)
        return
    if code == ord("L") and not alt:
        panel.open_target_dropdown() if ctrl else panel.cycle_target(-1 if shift else 1)
        return
    if code == wx.WXK_TAB and ctrl and not alt:
        panel.open_plugin_chain_dropdown()
        return
    if code == ord("C") and not alt:
        panel.open_category_dropdown() if ctrl else panel.cycle_category(-1 if shift else 1)
        return

    if ord("0") <= code <= ord("5") and not ctrl and not alt and not shift:
        idx = code - ord("0")
        if idx < len(SEMANTIC_CATEGORIES):
            panel.selected_category_idx = idx
            panel.selected_param_idx = 0
            panel.sync_from_project()
            panel.announce_current_category()
        return

    if code in (wx.WXK_UP, wx.WXK_DOWN) and not ctrl and not alt:
        params = panel.filtered_parameters
        if params:
            delta = -1 if code == wx.WXK_UP else 1
            panel.selected_param_idx = max(0, min(len(params) - 1, panel.selected_param_idx + delta))
            panel.sync_from_project()
            panel.announce_current_parameter()
        else:
            panel._announce_empty_parameters_or_chain()
        return

    if code in (wx.WXK_LEFT, wx.WXK_RIGHT, wx.WXK_PAGEUP, wx.WXK_PAGEDOWN) and not ctrl and not alt:
        if code == wx.WXK_LEFT:
            panel.adjust_current_parameter(-1, fine=shift)
        elif code == wx.WXK_RIGHT:
            panel.adjust_current_parameter(1, fine=shift)
        elif code == wx.WXK_PAGEUP:
            panel.adjust_current_parameter(1, coarse=True)
        else:
            panel.adjust_current_parameter(-1, coarse=True)
        return

    if code in (wx.WXK_HOME, wx.WXK_END) and not ctrl and not alt:
        params = panel.filtered_parameters
        if params:
            panel.selected_param_idx = 0 if code == wx.WXK_HOME else len(params) - 1
            panel.sync_from_project()
            panel.announce_current_parameter()
        else:
            panel._announce_empty_parameters_or_chain()
        return

    if code == ord("H") and not ctrl and not alt:
        panel.announce_parameter_details()
        return
    if code == ord("B") and shift and not ctrl and not alt:
        from backend.services.workstation_pro_service import toggle_ab_comparison_slot
        tgt = panel.current_target
        res = toggle_ab_comparison_slot(
            panel.controller.project,
            panel.controller.audio_engine,
            f"VST:{tgt.target_type}:{tgt.target_id}",
            target_chain=panel.current_chain,
        )
        panel.sync_from_project()
        panel.controller.announce(res["spoken"])
        return
    if code == ord("B") and not ctrl and not alt:
        panel.toggle_bypass()
        return
    if code == ord("G") and not ctrl and not alt:
        panel.announce_gain_reduction_probe()
        return
    if code == ord("S") and not ctrl and not alt:
        panel.toggle_eq_band_solo()
        return
    if (code == ord("A") and not alt and not shift) or (code == wx.WXK_INSERT and not ctrl and not alt and not shift):
        panel.open_add_plugin_dropdown()
        return

    event.Skip()
