# Role: controller
"""Diálogo Dropdown Pesquisável Universal (Ctrl+<Tecla> — Regra 9)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional
import wx

from ui_wx.controller import StudioController
from ui_wx.focus_guard import allow_tab_in_char, bind_dialog_safe_close, is_auto_repeat, schedule_safe_focus
from ui_wx.voice_profile import normalize_nfkd


@dataclass
class CycleDropdownItem:
    id: str
    label: str
    description: str = ""
    is_current: bool = False
    payload: Any = None


class CycleDropdownDialog(wx.Dialog):
    """Modal pesquisável universal acionado por Ctrl+<Tecla de Ciclagem>."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        title: str,
        items: List[CycleDropdownItem],
        initial_selected_idx: int = 0,
        origin_element_id: str = "script-timeline-focus-zone",
        origin_control: Optional[wx.Window] = None,
        on_select: Optional[Callable[[CycleDropdownItem], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            title=f"Selecionar: {title}",
            size=(680, 460),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.dropdown_title = title
        self.all_items = list(items)
        self.filtered_items = list(items)
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self.on_select = on_select
        self.selected_item: Optional[CycleDropdownItem] = None

        safe_idx = max(0, min(len(self.filtered_items) - 1, initial_selected_idx)) if self.filtered_items else 0
        self.selected_idx: int = safe_idx
        self._build_ui()
        self._populate_listbox()
        self._restore_origin_focus = bind_dialog_safe_close(
            self, origin_control=self.origin_control, origin_element_id=self.origin_element_id, controller=self.controller,
        )

        self.controller.record_focus_change("cycle-dropdown-search-input")
        cur = self.filtered_items[self.selected_idx] if self.filtered_items else None
        cur_txt = (
            f"Atual ({self.selected_idx + 1} de {len(self.filtered_items)}): {cur.label}"
            + (f" — {cur.description}" if cur.description else "")
            if cur
            else "Nenhuma opção disponível"
        )
        self.controller.announce(
            f"{title} ({len(self.filtered_items)} opções). {cur_txt}.",
        )
        self.controller.record_client_action(
            "DROPDOWN_OPENED",
            f"Menu dropdown '{title}' aberto ({len(self.filtered_items)} opções)",
            {"title": title, "count": len(self.filtered_items), "origin_element_id": origin_element_id},
        )
        schedule_safe_focus(self.search_input)

    def _build_ui(self) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)

        lbl_search = wx.StaticText(
            self,
            label=f"Pesquisar em {self.dropdown_title} (Setas Cima/Baixo navegam, Enter confirma, Escape fecha):",
        )
        root_sizer.Add(lbl_search, 0, wx.ALL | wx.EXPAND, 10)

        self.search_input = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER, name=f"Pesquisar {self.dropdown_title}")
        root_sizer.Add(self.search_input, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)
        self.listbox = wx.ListBox(self, style=wx.LB_SINGLE | wx.LB_NEEDED_SB, name=f"Opções de {self.dropdown_title}")
        root_sizer.Add(self.listbox, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_ok = wx.Button(self, wx.ID_OK, label="&Aplicar (Enter)")
        self.btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(self.btn_ok, 0, wx.RIGHT, 8)
        btn_sizer.Add(self.btn_cancel, 0)
        root_sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(root_sizer)
        self.CentreOnParent()

        self.search_input.Bind(wx.EVT_TEXT, self._on_search_text)
        self.search_input.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.listbox.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.listbox.Bind(wx.EVT_CHAR, allow_tab_in_char)
        self.listbox.Bind(wx.EVT_LISTBOX, self._on_listbox_select)
        self.listbox.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self._confirm_selection())
        self.btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._confirm_selection())
        self.btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _populate_listbox(self) -> None:
        self.listbox.Freeze()
        try:
            same_count = self.listbox.GetCount() == len(self.filtered_items)
            if not same_count:
                self.listbox.Clear()
            for idx, item in enumerate(self.filtered_items):
                cur_tag = " [Atual]" if item.is_current else ""
                desc_tag = f" — {item.description}" if item.description else ""
                text = f"{idx + 1}. {item.label}{cur_tag}{desc_tag}"
                if same_count:
                    self.listbox.SetString(idx, text)
                else:
                    self.listbox.Append(text)
            if self.filtered_items:
                self.selected_idx = max(0, min(len(self.filtered_items) - 1, self.selected_idx))
                self.listbox.SetSelection(self.selected_idx)
        finally:
            self.listbox.Thaw()

    def _announce_current(self) -> None:
        if not self.filtered_items:
            self.controller.announce("Nenhuma opção encontrada para este filtro.")
            return
        it = self.filtered_items[self.selected_idx]
        cur_tag = " [Atual]" if it.is_current else ""
        self.controller.announce(f"{self.selected_idx + 1} de {len(self.filtered_items)}: {it.label}{cur_tag}.")

    def _announce_current_details(self) -> None:
        if not self.filtered_items:
            self.controller.announce("Nenhuma opção encontrada para este filtro.")
            return
        it = self.filtered_items[self.selected_idx]
        cur_tag = " [Atual]" if it.is_current else ""
        desc_tag = f" — {it.description}" if it.description else " — Sem descrição adicional."
        self.controller.announce(f"{self.selected_idx + 1} de {len(self.filtered_items)}: {it.label}{cur_tag}{desc_tag}")

    def _on_search_text(self, _event: wx.CommandEvent) -> None:
        q = normalize_nfkd(self.search_input.GetValue())
        if not q:
            self.filtered_items = list(self.all_items)
        else:
            self.filtered_items = [
                it
                for it in self.all_items
                if q in normalize_nfkd(it.label) or q in normalize_nfkd(it.description) or q in normalize_nfkd(it.id)
            ]
        self.selected_idx = 0
        self._populate_listbox()
        if self.filtered_items:
            first = self.filtered_items[0]
            self.controller.announce(
                f"{len(self.filtered_items)} opções filtradas. 1 de {len(self.filtered_items)}: {first.label}."
            )
        else:
            self.controller.announce("Nenhuma opção encontrada para este filtro.")

    def _on_listbox_select(self, _event: wx.CommandEvent) -> None:
        sel = self.listbox.GetSelection()
        if sel != wx.NOT_FOUND and 0 <= sel < len(self.filtered_items):
            self.selected_idx = sel
            self._announce_current()

    def move_selection(self, delta: int, wrap: bool = True) -> None:
        if not self.filtered_items:
            self.controller.announce("Nenhuma opção encontrada para este filtro.")
            return
        n = len(self.filtered_items)
        if wrap:
            self.selected_idx = (self.selected_idx + delta + n) % n
        else:
            self.selected_idx = max(0, min(n - 1, self.selected_idx + delta))
        self.listbox.SetSelection(self.selected_idx)
        self._announce_current()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep: self._cancel()
            return
        if (event.AltDown() and code == ord("H")) or code == wx.WXK_F1:
            if not is_rep: self._announce_current_details()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ControlDown() and not event.AltDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not getattr(self, "btn_ok", None)):
                event.Skip(); return
            if not is_rep: self._confirm_selection()
            return
        event.Skip()

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        code, ctrl, alt = event.GetKeyCode(), event.ControlDown(), event.AltDown()
        if code == ord("H") and self.FindFocus() is self.listbox and not ctrl and not alt:
            self._announce_current_details(); return
        step_map = {wx.WXK_DOWN: (1, True), wx.WXK_UP: (-1, True), wx.WXK_PAGEDOWN: (5, False), wx.WXK_PAGEUP: (-5, False)}
        if not alt and not ctrl and code in step_map:
            self.move_selection(*step_map[code]); return
        event.Skip()

    def _confirm_selection(self) -> None:
        if not self.filtered_items:
            self._cancel()
            return
        chosen = self.filtered_items[self.selected_idx]
        self.selected_item = chosen
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()
        self._restore_origin_focus()
        self.controller.record_client_action(
            "DROPDOWN_ITEM_SELECTED",
            f"Opção selecionada em '{self.dropdown_title}': {chosen.label}",
            {"title": self.dropdown_title, "selected_id": chosen.id, "selected_label": chosen.label},
        )
        if self.on_select is not None:
            self.on_select(chosen)

    def _cancel(self) -> None:
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
        self._restore_origin_focus()
        self.controller.record_client_action(
            "DROPDOWN_CANCELLED",
            f"Menu dropdown '{self.dropdown_title}' cancelado com Escape",
            {"title": self.dropdown_title},
        )
        self.controller.announce(f"Menu {self.dropdown_title} fechado.")
