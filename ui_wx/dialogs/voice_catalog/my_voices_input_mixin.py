# Role: controller
"""Mixin de teclado e menu de contexto da aba Minhas Vozes."""

from __future__ import annotations

import wx

from ui_wx.dialogs.voice_catalog.facade_bridge import facade_is_auto_repeat


class MyVoicesInputMixin:
    """Menu de contexto e navegação por teclado da aba Minhas Vozes."""

    def _on_my_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        menu = wx.Menu()
        id_prev = menu.Append(wx.ID_ANY, "&Ouvir Amostra Gratuita\tEspaço")
        id_det = menu.Append(wx.ID_ANY, "Ouvir &Descrição Completa da Voz\tH")
        id_fav = menu.Append(wx.ID_ANY, "Fa&voritar / Remover da Conta\tF7 / Alt+F")
        id_del = menu.Append(wx.ID_ANY, "&Remover Voz da Conta\tDelete")
        menu.AppendSeparator()
        id_assign = menu.Append(wx.ID_ANY, f"&Escalar Voz para {self.target_speaker}\tEnter")
        id_synth = menu.Append(wx.ID_ANY, "Escalar e &Sintetizar Fala Atual\tCtrl+Enter")
        id_layer = menu.Append(wx.ID_ANY, "Adicionar como &Camada de Coro\tShift+Enter")
        menu.AppendSeparator()
        id_filt = menu.Append(wx.ID_ANY, "Abrir Menu de &Filtros e Ordenação...\tF2")
        id_sort = menu.Append(wx.ID_ANY, "Alternar &Ordenação\tF8 / Alt+O")
        id_clear = menu.Append(wx.ID_ANY, "&Limpar Todos os Filtros\tF3")
        id_search = menu.Append(wx.ID_ANY, "Focar Campo de &Busca\tF4")

        self.Bind(wx.EVT_MENU, lambda _e: self._preview_my_voice(), id_prev)
        self.Bind(wx.EVT_MENU, lambda _e: self._announce_my_voice_details(self.my_selected_idx), id_det)
        self.Bind(wx.EVT_MENU, lambda _e: self.toggle_active_tab_favorite(), id_fav)
        self.Bind(wx.EVT_MENU, lambda _e: self.delete_selected_my_voice(), id_del)
        self.Bind(wx.EVT_MENU, lambda _e: self._assign_my_voice(synthesize_now=False), id_assign)
        self.Bind(wx.EVT_MENU, lambda _e: self._assign_my_voice(synthesize_now=True), id_synth)
        self.Bind(wx.EVT_MENU, lambda _e: self._append_my_voice_layer(), id_layer)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_quick_filter_dialog(), id_filt)
        self.Bind(wx.EVT_MENU, lambda _e: self.cycle_active_tab_sort(step=1), id_sort)
        self.Bind(wx.EVT_MENU, lambda _e: self.reset_active_tab_filters(), id_clear)
        self.Bind(wx.EVT_MENU, lambda _e: self._focus_search_input_for_active_tab(), id_search)

        self.PopupMenu(menu)
        menu.Destroy()

    def _on_my_key_down(self, event: wx.KeyEvent) -> None:
        code, uni = event.GetKeyCode(), event.GetUnicodeKey()
        ctrl, alt, shift = event.ControlDown(), event.AltDown(), event.ShiftDown()
        rep = facade_is_auto_repeat(event)
        is_in_search = self.FindFocus() == self.my_search_input

        if not is_in_search and not ctrl and not alt and code == wx.WXK_DELETE:
            if not rep:
                self.delete_selected_my_voice()
            return

        if not alt and not ctrl and code in (wx.WXK_DOWN, wx.WXK_UP, wx.WXK_PAGEDOWN, wx.WXK_PAGEUP):
            if not self.my_voices:
                self._announce_my_voice(-1)
                return
            if is_in_search:
                self._focus_my_list()
            step = 1 if code == wx.WXK_DOWN else (-1 if code == wx.WXK_UP else (5 if code == wx.WXK_PAGEDOWN else -5))
            new_idx = max(0, min(len(self.my_voices) - 1, self.my_selected_idx + step))
            self._select_my_row(new_idx)
            self._announce_my_voice(self.my_selected_idx)
            return

        if not is_in_search and not alt and not ctrl and code in (wx.WXK_HOME, wx.WXK_END):
            if not self.my_voices:
                self._announce_my_voice(-1)
                return
            new_idx = 0 if code == wx.WXK_HOME else len(self.my_voices) - 1
            self._select_my_row(new_idx)
            self._announce_my_voice(self.my_selected_idx)
            return

        if not is_in_search and not alt and not ctrl and code in (wx.WXK_LEFT, wx.WXK_RIGHT):
            self._announce_my_voice(self.my_selected_idx if self.my_voices else -1)
            return

        if not alt and code == wx.WXK_SPACE:
            if is_in_search and not ctrl and bool(self.my_search_input.GetValue().strip()):
                event.Skip()
                return
            if not rep:
                self._preview_my_voice()
            return

        if not ctrl and ((not is_in_search and not alt and code in (ord("H"), ord("h"))) or (alt and code in (ord("H"), ord("h")))):
            if not rep:
                self._announce_my_voice_details(self.my_selected_idx)
            return

        if not alt and code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if not rep:
                if shift:
                    self._append_my_voice_layer()
                else:
                    self._assign_my_voice(synthesize_now=ctrl)
            return

        if not is_in_search and not ctrl and not alt:
            if code == wx.WXK_BACK:
                cur_val = self.my_search_input.GetValue()
                self._focus_search_input_for_active_tab(initial_text=cur_val[:-1] if cur_val else "", announce=False)
                return
            ch = chr(uni) if uni and uni >= 32 else (chr(code) if 32 < code <= 126 else "")
            if ch and (ch.isalnum() or ch in ("-", "_")) and ch.lower() != "h":
                cur_val = self.my_search_input.GetValue()
                self._focus_search_input_for_active_tab(initial_text=cur_val + (ch if shift else ch.lower()), announce=False)
                return

        event.Skip()
