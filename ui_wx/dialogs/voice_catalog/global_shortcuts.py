# Role: controller
"""Despachante global de atalhos de teclado (EVT_CHAR_HOOK) do Catálogo de Vozes."""

from __future__ import annotations

import wx

from ui_wx.dialogs.voice_catalog.catalog_defaults import DESIGN_AGE_OPTIONS, DESIGN_GENDER_OPTIONS
from ui_wx.dialogs.voice_catalog.facade_bridge import facade_is_auto_repeat


def handle_catalog_char_hook(dlg: wx.Dialog, event: wx.KeyEvent) -> None:
    if facade_is_auto_repeat(event):
        event.Skip()
        return
    code = event.GetKeyCode()
    ctrl, alt, shift = event.ControlDown(), event.AltDown(), event.ShiftDown()

    if code == wx.WXK_ESCAPE:
        dlg._close_dialog()
        return

    if alt and not ctrl and code in (ord("1"), ord("2"), ord("3")):
        dlg.notebook.SetSelection(code - ord("1"))
        return

    if ctrl and not alt and code in (ord("P"), ord("p")):
        dlg._open_profile_builder()
        return

    tab = dlg._active_tab_code()
    if code == wx.WXK_F4 or (ctrl and not alt and code in (ord("F"), ord("f"))):
        if tab in ("MY_VOICES", "COMMUNITY"):
            dlg._focus_search_input_for_active_tab(announce=True)
            return

    if code == wx.WXK_F2:
        if tab == "MY_VOICES":
            dlg._open_gender_dropdown_my() if ctrl else dlg.open_quick_filter_dialog()
        elif tab == "COMMUNITY":
            dlg._open_gender_dropdown_comm() if ctrl else dlg.open_quick_filter_dialog()
        elif tab == "DESIGN":
            if ctrl:
                dlg._open_gender_dropdown_design()
            else:
                step = -1 if shift else 1
                dlg.design_gender_idx = (dlg.design_gender_idx + step + len(DESIGN_GENDER_OPTIONS)) % len(DESIGN_GENDER_OPTIONS)
                dlg.design_gender_choice.SetSelection(dlg.design_gender_idx)
                dlg.controller.announce(f"Gênero: {DESIGN_GENDER_OPTIONS[dlg.design_gender_idx]['label']}.")
        return

    if code == wx.WXK_F3:
        if tab == "MY_VOICES":
            dlg._open_cat_dropdown_my() if ctrl else dlg.reset_active_tab_filters()
        elif tab == "COMMUNITY":
            dlg._open_cat_dropdown_comm() if ctrl else dlg.reset_active_tab_filters()
        elif tab == "DESIGN":
            if ctrl:
                dlg._open_age_dropdown_design()
            else:
                step = -1 if shift else 1
                dlg.design_age_idx = (dlg.design_age_idx + step + len(DESIGN_AGE_OPTIONS)) % len(DESIGN_AGE_OPTIONS)
                dlg.design_age_choice.SetSelection(dlg.design_age_idx)
                dlg.controller.announce(f"Idade: {DESIGN_AGE_OPTIONS[dlg.design_age_idx]['label']}.")
        return

    if code == wx.WXK_F5:
        if tab == "MY_VOICES":
            dlg._search_my_voices(dlg.my_search_input.GetValue(), refresh=True, announce_res=True)
        elif tab == "COMMUNITY":
            dlg._search_comm_voices(announce_res=True)
        return

    if code == wx.WXK_F7 or (alt and not ctrl and code in (ord("F"), ord("f"))):
        if tab in ("MY_VOICES", "COMMUNITY"):
            dlg.toggle_active_tab_favorite()
            return

    if code == wx.WXK_F8 or (alt and code in (ord("O"), ord("o"))):
        if tab in ("MY_VOICES", "COMMUNITY"):
            dlg.open_sort_dropdown() if ctrl else dlg.cycle_active_tab_sort(step=-1 if shift else 1)
            return

    if tab == "COMMUNITY":
        if code == wx.WXK_F6 and not ctrl and not alt:
            dlg.prev_comm_page_block() if shift else dlg.next_comm_page_or_load_more()
            return
        if (alt or ctrl) and code in (wx.WXK_PAGEDOWN, wx.WXK_PAGEUP):
            dlg.next_comm_page_or_load_more() if code == wx.WXK_PAGEDOWN else dlg.prev_comm_page_block()
            return
        if alt and not ctrl and code in (ord("M"), ord("m")):
            dlg.next_comm_page_or_load_more()
            return
    elif code == wx.WXK_F6 and not ctrl and not alt and not shift and tab == "DESIGN":
        dlg._open_profile_builder()
        return

    if tab == "DESIGN":
        focused = wx.Window.FindFocus()
        if not isinstance(focused, (wx.TextCtrl, wx.Choice)):
            if not ctrl and not alt and code in (ord("G"), ord("g")):
                dlg._generate_design_takes()
                return
            if not ctrl and not alt and code in (wx.WXK_DOWN, wx.WXK_UP) and dlg.design_takes:
                if focused != dlg.design_takes_list:
                    dlg._focus_design_takes_list()
                    dlg._populate_design_takes()
                    dlg.controller.announce(dlg._format_design_take_announcement(dlg.design_selected_take_idx))
                    return

    event.Skip()
