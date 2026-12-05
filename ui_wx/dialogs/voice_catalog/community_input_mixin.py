# Role: controller
"""Mixin de teclado e menu de contexto da Biblioteca da Comunidade."""

from __future__ import annotations

import wx

from ui_wx.dialogs.voice_catalog.facade_bridge import facade_is_auto_repeat


class CommunityInputMixin:
    """Menu de contexto e navegação por teclado na Biblioteca da Comunidade."""

    def _on_comm_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        menu = wx.Menu()
        id_prev = menu.Append(wx.ID_ANY, "&Ouvir Amostra da Comunidade\tEspaço")
        id_det = menu.Append(wx.ID_ANY, "Ouvir &Descrição Completa da Voz\tH")
        id_fav = menu.Append(wx.ID_ANY, "Fa&voritar / Remover da Minha Conta (Sem Escalar)\tF7 / Alt+F")
        menu.AppendSeparator()
        id_add = menu.Append(wx.ID_ANY, f"&Adicionar à Conta e Escalar para {self.target_speaker}\tEnter")
        id_synth = menu.Append(wx.ID_ANY, "Adicionar, Escalar e &Sintetizar Fala Atual\tCtrl+Enter")
        id_layer = menu.Append(wx.ID_ANY, "Adicionar como &Camada de Coro\tShift+Enter")
        menu.AppendSeparator()
        id_more = menu.Append(wx.ID_ANY, "Carregar &Mais 30 Vozes / Próxima Página\tF6 / Alt+PageDown")
        id_prev_blk = menu.Append(wx.ID_ANY, "Voltar &Página Anterior (-30 vozes)\tShift+F6 / Alt+PageUp")
        menu.AppendSeparator()
        id_filt = menu.Append(wx.ID_ANY, "Abrir Menu de &Filtros e Ordenação...\tF2")
        id_sort = menu.Append(wx.ID_ANY, "Alternar &Ordenação\tF8 / Alt+O")
        id_clear = menu.Append(wx.ID_ANY, "&Limpar Todos os Filtros\tF3")
        id_search = menu.Append(wx.ID_ANY, "Focar Campo de &Busca\tF4")

        self.Bind(wx.EVT_MENU, lambda _e: self._preview_comm_voice(), id_prev)
        self.Bind(wx.EVT_MENU, lambda _e: self._announce_comm_voice_details(self.comm_selected_idx), id_det)
        self.Bind(wx.EVT_MENU, lambda _e: self.toggle_active_tab_favorite(), id_fav)
        self.Bind(wx.EVT_MENU, lambda _e: self._add_comm_voice(as_layer=False, synthesize_now=False), id_add)
        self.Bind(wx.EVT_MENU, lambda _e: self._add_comm_voice(as_layer=False, synthesize_now=True), id_synth)
        self.Bind(wx.EVT_MENU, lambda _e: self._add_comm_voice(as_layer=True), id_layer)
        self.Bind(wx.EVT_MENU, lambda _e: self.next_comm_page_or_load_more(), id_more)
        self.Bind(wx.EVT_MENU, lambda _e: self.prev_comm_page_block(), id_prev_blk)
        self.Bind(wx.EVT_MENU, lambda _e: self.open_quick_filter_dialog(), id_filt)
        self.Bind(wx.EVT_MENU, lambda _e: self.cycle_active_tab_sort(step=1), id_sort)
        self.Bind(wx.EVT_MENU, lambda _e: self.reset_active_tab_filters(), id_clear)
        self.Bind(wx.EVT_MENU, lambda _e: self._focus_search_input_for_active_tab(), id_search)

        self.PopupMenu(menu)
        menu.Destroy()

    def _on_comm_key_down(self, event: wx.KeyEvent) -> None:
        code, uni = event.GetKeyCode(), event.GetUnicodeKey()
        ctrl, alt, shift = event.ControlDown(), event.AltDown(), event.ShiftDown()
        rep = facade_is_auto_repeat(event)
        is_in_search = self.FindFocus() == self.comm_search_input

        if code == wx.WXK_F6 and not ctrl and not alt:
            if not rep:
                self.prev_comm_page_block() if shift else self.next_comm_page_or_load_more()
            return
        if (alt or ctrl) and code in (wx.WXK_PAGEDOWN, wx.WXK_PAGEUP):
            if not rep:
                self.next_comm_page_or_load_more() if code == wx.WXK_PAGEDOWN else self.prev_comm_page_block()
            return
        if alt and not ctrl and (code in (wx.WXK_RIGHT, wx.WXK_LEFT) or code in (ord("M"), ord("m"))):
            if not rep:
                self.prev_comm_page_block() if code == wx.WXK_LEFT else self.next_comm_page_or_load_more()
            return

        if not alt and not ctrl and code in (wx.WXK_DOWN, wx.WXK_UP, wx.WXK_PAGEDOWN, wx.WXK_PAGEUP):
            if not self.comm_voices:
                self._announce_comm_voice(-1)
                return
            if is_in_search:
                self._focus_comm_list()
            if code in (wx.WXK_DOWN, wx.WXK_PAGEDOWN) and self.comm_selected_idx >= len(self.comm_voices) - 1:
                if rep:
                    return
                if self.comm_has_more:
                    self.load_more_comm_voices(announce_res=True)
                else:
                    self.controller.record_client_action(
                        "COMMUNITY_VOICES_PAGE_END",
                        f"Fim da paginação na Comunidade ({len(self.comm_voices)} vozes)",
                        {"total_loaded": len(self.comm_voices), "page": self.comm_page},
                    )
                    self.controller.announce(
                        f"Fim da lista da Comunidade ({len(self.comm_voices)} vozes, não há mais páginas). "
                        f"{self._format_comm_voice_lean(self.comm_selected_idx)}"
                    )
                return
            step = 1 if code == wx.WXK_DOWN else (-1 if code == wx.WXK_UP else (5 if code == wx.WXK_PAGEDOWN else -5))
            new_idx = max(0, min(len(self.comm_voices) - 1, self.comm_selected_idx + step))
            self._select_comm_row(new_idx)
            self._announce_comm_voice(self.comm_selected_idx)
            return

        if not is_in_search and not alt and not ctrl and code in (wx.WXK_HOME, wx.WXK_END):
            if not self.comm_voices:
                self._announce_comm_voice(-1)
                return
            self._select_comm_row(0 if code == wx.WXK_HOME else len(self.comm_voices) - 1)
            self._announce_comm_voice(self.comm_selected_idx)
            return

        if not is_in_search and not alt and not ctrl and code in (wx.WXK_LEFT, wx.WXK_RIGHT):
            self._announce_comm_voice(self.comm_selected_idx if self.comm_voices else -1)
            return

        if not alt and code == wx.WXK_SPACE:
            if is_in_search and not ctrl and bool(self.comm_search_input.GetValue().strip()):
                event.Skip()
                return
            if not rep:
                self._preview_comm_voice()
            return

        if not ctrl and ((not is_in_search and not alt and code in (ord("H"), ord("h"))) or (alt and code in (ord("H"), ord("h")))):
            if not rep:
                self._announce_comm_voice_details(self.comm_selected_idx)
            return

        if not alt and code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if rep:
                return
            if is_in_search and not ctrl and not shift and self._comm_debounce_timer.IsRunning():
                self._comm_debounce_timer.Stop()
                self._search_comm_voices(announce_res=True)
                self._focus_comm_list()
                return
            self._add_comm_voice(as_layer=shift, synthesize_now=ctrl)
            return

        if not is_in_search and not ctrl and not alt:
            if code == wx.WXK_BACK:
                cur_val = self.comm_search_input.GetValue()
                self._focus_search_input_for_active_tab(initial_text=cur_val[:-1] if cur_val else "", announce=False)
                return
            ch = chr(uni) if uni and uni >= 32 else (chr(code) if 32 < code <= 126 else "")
            if ch and (ch.isalnum() or ch in ("-", "_")) and ch.lower() != "h":
                cur_val = self.comm_search_input.GetValue()
                self._focus_search_input_for_active_tab(initial_text=cur_val + (ch if shift else ch.lower()), announce=False)
                return

        event.Skip()
