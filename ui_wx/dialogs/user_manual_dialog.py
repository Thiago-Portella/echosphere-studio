# Role: controller
"""Diálogo nativo acessível do Manual Interativo e Guia 'Como Fazer...' (Shift+F1)."""

from __future__ import annotations

from typing import TYPE_CHECKING, List, Optional
import logging
import wx

from ui_wx.focus_guard import schedule_safe_focus
from ui_wx.manual_catalog_policy import (
    MANUAL_CATEGORIES,
    ManualTopic,
    format_topic_full_explanation,
    format_topic_for_speech,
    search_manual_topics,
)

if TYPE_CHECKING:
    from ui_wx.controller import StudioController

_NAV_STEPS = {wx.WXK_DOWN: (1, True), wx.WXK_UP: (-1, True), wx.WXK_PAGEDOWN: (5, False), wx.WXK_PAGEUP: (-5, False)}


class UserManualDialog(wx.Dialog):
    """Manual Interativo pesquisável com filtro por categoria, leitura e cópia de comandos."""

    def __init__(
        self, parent: wx.Window, controller: StudioController, initial_query: str = "",
        initial_category: str = "ALL", origin_element_id: str = "script-timeline-focus-zone",
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(parent, title="Manual Interativo e Guia 'Como Fazer...' (Shift+F1)", size=(900, 580), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.controller, self.origin_element_id, self.origin_control = controller, origin_element_id, origin_control
        self.filtered_topics: List[ManualTopic] = []
        self.selected_idx, self._last_filter_key, self._closed_handled, self._updating_list_selection = 0, None, False, False
        self.last_copied_text: str = ""

        self._build_ui(initial_query=initial_query, initial_category=initial_category)
        self._apply_filters(announce_count=False)
        self.CentreOnParent()
        self.controller.record_focus_change("user-manual-search")
        self.controller.announce(
            f"Manual Interativo aberto ({len(self.filtered_topics)} tópicos). "
            "Digite o que deseja fazer, use Setas para navegar, Enter para ouvir o passo a passo completo, "
            "Ctrl+C para copiar o comando ou atalho de exemplo e Escape para fechar.",
            assertive=False,
        )
        schedule_safe_focus(self.txt_search, select_all=bool(initial_query))

    def _build_ui(self, initial_query: str, initial_category: str) -> None:
        root, top = wx.BoxSizer(wx.VERTICAL), wx.BoxSizer(wx.HORIZONTAL)
        top.Add(wx.StaticText(self, label="&Pesquisar dúvida, objetivo ou atalho:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.txt_search = wx.TextCtrl(self, value=initial_query)
        self.txt_search.SetName("Pesquisar no Manual Interativo")
        top.Add(self.txt_search, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 10)
        top.Add(wx.StaticText(self, label="&Categoria:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.choice_category = wx.Choice(self, choices=[lbl for _, lbl in MANUAL_CATEGORIES])
        self.choice_category.SetName("Categoria do Manual")
        cat_codes = [c for c, _ in MANUAL_CATEGORIES]
        self.choice_category.SetSelection(cat_codes.index(initial_category) if initial_category in cat_codes else 0)
        top.Add(self.choice_category, 0, wx.ALIGN_CENTER_VERTICAL)
        root.Add(top, 0, wx.EXPAND | wx.ALL, 8)

        self.topics_list = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS)
        self.topics_list.SetName("Tópicos do Manual e Guias Como Fazer")
        for col, (title, width) in enumerate((("Tópico / Como Fazer", 390), ("Atalho / Comando Principal", 320), ("Categoria", 150))):
            self.topics_list.InsertColumn(col, title, width=width)
        root.Add(self.topics_list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        root.Add(wx.StaticText(self, label="Passo a Passo &Detalhado (Setas leem linha a linha):"), 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 4)
        self.txt_details = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_RICH2)
        self.txt_details.SetName("Detalhes do Passo a Passo")
        root.Add(self.txt_details, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        btns = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_read = wx.Button(self, wx.ID_OK, label="&Ouvir Explicação (Enter)")
        self.btn_copy_cmd = wx.Button(self, label="Copiar Comando/&Atalho (Ctrl+C)")
        self.btn_close = wx.Button(self, wx.ID_CANCEL, label="&Fechar (Escape)")
        btns.Add(self.btn_copy_cmd, 0, wx.RIGHT, 8); btns.AddStretchSpacer(1)
        btns.Add(self.btn_close, 0, wx.RIGHT, 8); btns.Add(self.btn_read, 0)
        root.Add(btns, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.SetSizer(root)
        self._bind_events()

    def _bind_events(self) -> None:
        self.txt_search.Bind(wx.EVT_TEXT, lambda _e: self._apply_filters(announce_count=True))
        self.txt_search.Bind(wx.EVT_KEY_DOWN, self._on_search_key_down)
        self.txt_search.Bind(wx.EVT_SET_FOCUS, lambda e: self._on_child_focus(e, "user-manual-search"))
        self.choice_category.Bind(wx.EVT_CHOICE, lambda _e: self._apply_filters(announce_count=True))
        self.choice_category.Bind(wx.EVT_SET_FOCUS, lambda e: self._on_child_focus(e, "user-manual-category"))
        self.topics_list.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_item_selected)
        self.topics_list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda _e: self.read_selected_topic())
        self.topics_list.Bind(wx.EVT_KEY_DOWN, self._on_list_key_down)
        self.topics_list.Bind(wx.EVT_CHAR, lambda evt: evt.Skip() if evt.GetKeyCode() == wx.WXK_TAB else None)
        self.topics_list.Bind(wx.EVT_SET_FOCUS, lambda e: self._on_child_focus(e, "user-manual-topics-list"))
        self.txt_details.Bind(wx.EVT_SET_FOCUS, lambda e: self._on_child_focus(e, "user-manual-details", reset_caret=True))
        self.btn_read.Bind(wx.EVT_BUTTON, lambda _e: self.read_selected_topic())
        self.btn_copy_cmd.Bind(wx.EVT_BUTTON, lambda _e: self.copy_selected_command())
        self.btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._close_dialog())
        self.Bind(wx.EVT_CLOSE, self._on_window_close)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _on_child_focus(self, event: wx.FocusEvent, element_id: str, reset_caret: bool = False) -> None:
        if not self._closed_handled:
            self.controller.record_focus_change(element_id)
            if reset_caret: self.txt_details.SetInsertionPoint(0)
        event.Skip()

    def _select_list_row(self, idx: int) -> None:
        count = self.topics_list.GetItemCount()
        if count <= 0 or idx < 0 or idx >= count: return
        self._updating_list_selection = True
        try:
            prev = self.topics_list.GetFirstSelected()
            while prev != -1:
                if prev != idx: self.topics_list.Select(prev, False)
                prev = self.topics_list.GetNextSelected(prev)
            self.topics_list.Select(idx); self.topics_list.Focus(idx); self.topics_list.EnsureVisible(idx)
        finally:
            self._updating_list_selection = False

    def _selected_category_code(self) -> str:
        return MANUAL_CATEGORIES[max(0, min(len(MANUAL_CATEGORIES) - 1, self.choice_category.GetSelection()))][0]

    def _apply_filters(self, announce_count: bool = False) -> None:
        query, cat_code = self.txt_search.GetValue().strip(), self._selected_category_code()
        if announce_count and (query, cat_code) == self._last_filter_key: return
        self._last_filter_key = (query, cat_code)
        self.filtered_topics = search_manual_topics(query=query, category=cat_code)
        self.topics_list.Freeze()
        try:
            self.topics_list.DeleteAllItems()
            for idx, topic in enumerate(self.filtered_topics):
                row = self.topics_list.InsertItem(idx, topic.title)
                self.topics_list.SetItem(row, 1, topic.shortcut_summary); self.topics_list.SetItem(row, 2, topic.category_label)
            self.selected_idx = 0
            if self.filtered_topics: self._select_list_row(0); self._sync_details_panel(self.filtered_topics[0])
            else: self.txt_details.SetValue("Nenhum tópico encontrado para a busca atual. Limpe o filtro para ver todos os guias.")
        finally:
            self.topics_list.Thaw()
        if announce_count:
            first = self.filtered_topics[0] if self.filtered_topics else None
            msg = f"{len(self.filtered_topics)} tópico(s) encontrado(s). 1 de {len(self.filtered_topics)}: {first.title}. Atalho: {first.shortcut_summary}." if first else f"Nenhum tópico encontrado para '{query}'."
            self.controller.announce(msg, assertive=True)

    def _sync_details_panel(self, topic: ManualTopic) -> None:
        cmd_block = f"\n\nExemplo na Paleta (/): {topic.example_command}" if topic.example_command else ""
        self.txt_details.SetValue(f"{topic.title}\nCategoria: {topic.category_label}\nAtalho / Comando: {topic.shortcut_summary}\n\n{topic.details_text}{cmd_block}")

    def set_selection_index(self, new_idx: int) -> None:
        if not self.filtered_topics:
            self.controller.announce("Nenhum tópico encontrado para a busca atual."); return
        total = len(self.filtered_topics)
        self.selected_idx = max(0, min(total - 1, new_idx))
        self._select_list_row(self.selected_idx)
        topic = self.filtered_topics[self.selected_idx]
        self._sync_details_panel(topic)
        self.controller.announce(format_topic_for_speech(topic, self.selected_idx, total), assertive=True)

    def move_selection(self, step: int, wrap: bool = True) -> None:
        if not self.filtered_topics:
            self.controller.announce("Nenhum tópico encontrado para a busca atual."); return
        total = len(self.filtered_topics)
        self.set_selection_index((self.selected_idx + step) % total if wrap else max(0, min(total - 1, self.selected_idx + step)))

    def _on_item_selected(self, event: wx.ListEvent) -> None:
        if self._updating_list_selection: event.Skip(); return
        idx = event.GetIndex()
        if 0 <= idx < len(self.filtered_topics) and idx != self.selected_idx:
            self.selected_idx = idx
            topic = self.filtered_topics[idx]
            self._sync_details_panel(topic)
            self.controller.announce(format_topic_for_speech(topic, idx, len(self.filtered_topics)), assertive=True)
        event.Skip()

    def _on_search_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        self.move_selection(*_NAV_STEPS[code]) if (code in _NAV_STEPS and not event.AltDown() and not event.ControlDown()) else event.Skip()

    def _on_list_key_down(self, event: wx.KeyEvent) -> None:
        code, no_mod = event.GetKeyCode(), (not event.AltDown() and not event.ControlDown())
        if no_mod and code in _NAV_STEPS: self.move_selection(*_NAV_STEPS[code]); return
        if no_mod and code in (wx.WXK_HOME, wx.WXK_END): self.set_selection_index(0 if code == wx.WXK_HOME else max(0, len(self.filtered_topics) - 1)); return
        if no_mod and code in (wx.WXK_LEFT, wx.WXK_RIGHT):
            msg = format_topic_for_speech(self.filtered_topics[self.selected_idx], self.selected_idx, len(self.filtered_topics)) if self.filtered_topics else "Nenhum tópico encontrado para a busca atual."
            self.controller.announce(msg, assertive=True); return
        if no_mod and code == wx.WXK_SPACE: self.read_selected_topic(); return
        event.Skip()

    def read_selected_topic(self) -> None:
        if not self.filtered_topics: self.controller.announce("Nenhum tópico selecionado no manual."); return
        topic = self.filtered_topics[max(0, min(len(self.filtered_topics) - 1, self.selected_idx))]
        self.controller.announce(format_topic_full_explanation(topic), assertive=True)

    def copy_selected_command(self) -> bool:
        if not self.filtered_topics: self.controller.announce("Nenhum tópico selecionado para copiar."); return False
        topic = self.filtered_topics[max(0, min(len(self.filtered_topics) - 1, self.selected_idx))]
        text_to_copy = topic.example_command or topic.shortcut_summary
        self.last_copied_text = text_to_copy
        app = wx.GetApp()
        if app is None or not app.IsMainLoopRunning():
            copied_ok = True
        else:
            copied_ok = False
            try:
                if wx.TheClipboard.Open():
                    try:
                        copied_ok = bool(wx.TheClipboard.SetData(wx.TextDataObject(text_to_copy)))
                        try: wx.TheClipboard.Flush()
                        except Exception as flush_exc: logging.getLogger(__name__).debug("Aviso no Flush do clipboard: %s", flush_exc)
                    finally: wx.TheClipboard.Close()
            except Exception as clip_exc:
                logging.getLogger(__name__).warning("Falha ao acessar área de transferência: %s", clip_exc)
        self.controller.announce(f"Copiado para a área de transferência: {text_to_copy}" if copied_ok else "Não foi possível acessar a área de transferência do sistema.", assertive=True)
        return copied_ok

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, ctrl, is_repeat = event.GetKeyCode(), event.ControlDown(), event.IsAutoRepeat()
        if code == wx.WXK_ESCAPE:
            if not is_repeat: self._close_dialog()
            return
        if ctrl and code == ord("F"):
            if not is_repeat: schedule_safe_focus(self.txt_search, delay_ms=0, select_all=True); self.controller.announce("Pesquisa do manual.", assertive=True)
            return
        if ctrl and code == ord("C"):
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.TextCtrl) and focused.GetStringSelection(): event.Skip(); return
            if not is_repeat: self.copy_selected_command()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not ctrl and not event.AltDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not getattr(self, "btn_read", None)): event.Skip(); return
            if not is_repeat: self.read_selected_topic()
            return
        event.Skip()

    def _finalize_close(self) -> None:
        if self._closed_handled: return
        self._closed_handled = True
        self.controller.announce("Manual Interativo fechado.")
        self.controller.record_focus_change(self.origin_element_id)
        schedule_safe_focus(self.origin_control)

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._finalize_close(); event.Skip()

    def _close_dialog(self) -> None:
        self._finalize_close(); self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
