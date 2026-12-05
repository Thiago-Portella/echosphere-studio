# Role: controller
"""Diálogo da Paleta de Comandos Natural (`/`) em wxPython."""

from __future__ import annotations

from typing import Callable, Optional
import wx

from ui_wx.controller import StudioController
from ui_wx.dialogs.command_palette_catalog import (
    COMMAND_SUGGESTIONS,
    filter_command_suggestions,
)
from ui_wx.dialogs.command_palette_executor import execute_palette_command
from ui_wx.focus_guard import schedule_safe_focus


class CommandPaletteDialog(wx.Dialog):
    """Paleta de Comandos Natural (`/`) com lista de sugestões sincronizada."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        origin_element_id: str = "script-timeline-focus-zone",
        origin_control: Optional[wx.Window] = None,
        on_open_voice_hub: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            title="Paleta de Comandos Natural (/)",
            size=(700, 440),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self.on_open_voice_hub = on_open_voice_hub
        self.filtered = list(COMMAND_SUGGESTIONS)
        self.selected_idx = 0
        self.executed_command: Optional[str] = None
        self._origin_restored = False

        self._build_ui()
        self._populate_suggestions()

        self.controller.record_focus_change("cmd-palette-input")
        self.controller.announce(
            "Paleta de Comandos Natural aberta. Digite um comando como volume +3db, cortar silencio, "
            "ambiente taverna, criar voz ou use Setas Cima e Baixo nas sugestões, Enter executa e Escape fecha."
        )
        schedule_safe_focus(self.cmd_input)

    def _build_ui(self) -> None:
        sizer = wx.BoxSizer(wx.VERTICAL)

        lbl = wx.StaticText(
            self,
            label="Digite um comando natural (Setas Cima/Baixo navegam sugestões, Tab autocompleta, Enter executa):",
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        self.cmd_input = wx.TextCtrl(
            self,
            style=wx.TE_PROCESS_ENTER | wx.TE_PROCESS_TAB,
            name="Comando Natural",
        )
        sizer.Add(self.cmd_input, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.suggestions_list = wx.ListBox(
            self,
            style=wx.LB_SINGLE | wx.LB_NEEDED_SB,
            name="Sugestões da Paleta de Comandos",
        )
        sizer.Add(self.suggestions_list, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_exec = wx.Button(self, wx.ID_OK, label="&Executar (Enter)")
        self.btn_close = wx.Button(self, wx.ID_CANCEL, label="&Fechar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(self.btn_exec, 0, wx.RIGHT, 8)
        btn_sizer.Add(self.btn_close, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        self.cmd_input.Bind(wx.EVT_TEXT, self._on_text_change)
        self.cmd_input.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.suggestions_list.Bind(wx.EVT_KEY_DOWN, self._on_list_key_down)
        self.suggestions_list.Bind(wx.EVT_LISTBOX, self._on_list_select)
        self.suggestions_list.Bind(wx.EVT_LISTBOX_DCLICK, lambda _e: self._execute())
        self.btn_exec.Bind(wx.EVT_BUTTON, lambda _e: self._execute())
        self.btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self._on_window_close)

    def _populate_suggestions(self) -> None:
        self.suggestions_list.Freeze()
        try:
            self.suggestions_list.Clear()
            for idx, item in enumerate(self.filtered):
                self.suggestions_list.Append(f"{idx + 1}. {item['cmd']} — {item['desc']}")
            if self.filtered:
                self.selected_idx = max(0, min(len(self.filtered) - 1, self.selected_idx))
                self.suggestions_list.SetSelection(self.selected_idx)
        finally:
            self.suggestions_list.Thaw()

    def _on_text_change(self, _event: wx.CommandEvent) -> None:
        self.filtered = filter_command_suggestions(self.cmd_input.GetValue())
        self.selected_idx = 0
        self._populate_suggestions()

    def _on_list_select(self, _event: wx.CommandEvent) -> None:
        sel = self.suggestions_list.GetSelection()
        if sel != wx.NOT_FOUND and 0 <= sel < len(self.filtered):
            self.selected_idx = sel
            it = self.filtered[sel]
            self.controller.announce(f"{sel + 1} de {len(self.filtered)}: {it['cmd']} — {it['desc']}.")

    def move_selection(self, delta: int) -> None:
        if not self.filtered:
            return
        n = len(self.filtered)
        self.selected_idx = (self.selected_idx + delta + n) % n
        self.suggestions_list.SetSelection(self.selected_idx)
        it = self.filtered[self.selected_idx]
        self.controller.announce(f"{self.selected_idx + 1} de {n}: {it['cmd']} — {it['desc']}.")

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), event.IsAutoRepeat()
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ControlDown() and not event.AltDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not getattr(self, "btn_exec", None)):
                event.Skip()
                return
            if not is_rep:
                self._execute()
            return
        event.Skip()

    def _on_list_key_down(self, event: wx.KeyEvent) -> None:
        code, ctrl, alt = event.GetKeyCode(), event.ControlDown(), event.AltDown()
        if not alt and not ctrl and code == wx.WXK_DOWN:
            self.move_selection(1)
            return
        if not alt and not ctrl and code == wx.WXK_UP:
            self.move_selection(-1)
            return
        event.Skip()

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        code, ctrl, alt = event.GetKeyCode(), event.ControlDown(), event.AltDown()
        if not alt and not ctrl and code == wx.WXK_DOWN:
            self.move_selection(1)
            return
        if not alt and not ctrl and code == wx.WXK_UP:
            self.move_selection(-1)
            return
        if code == wx.WXK_TAB and not event.ShiftDown():
            focused = wx.Window.FindFocus()
            if event.GetEventObject() is not self.suggestions_list and focused is not self.suggestions_list:
                if self.filtered and 0 <= self.selected_idx < len(self.filtered):
                    chosen_cmd = self.filtered[self.selected_idx]["cmd"]
                    self.cmd_input.ChangeValue(chosen_cmd)
                    self.cmd_input.SetInsertionPointEnd()
                    self.controller.announce(f"Preenchido: {chosen_cmd}")
                    return
        event.Skip()

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._restore_origin_focus()
        event.Skip()

    def _restore_origin_focus(self) -> None:
        if getattr(self, "_origin_restored", False):
            return
        self._origin_restored = True
        schedule_safe_focus(self.origin_control)
        self.controller.record_focus_change(self.origin_element_id)

    def _finish_close(self, code: int) -> None:
        self.EndModal(code) if self.IsModal() else self.Close()
        self._restore_origin_focus()

    def _execute(self) -> None:
        raw_val = self.cmd_input.GetValue().strip()
        if not raw_val and self.filtered and 0 <= self.selected_idx < len(self.filtered):
            raw_val = self.filtered[self.selected_idx]["cmd"]
        if not raw_val:
            self._cancel()
            return
        execute_palette_command(self, raw_val)

    def _cancel(self) -> None:
        self._finish_close(wx.ID_CANCEL)
        self.controller.announce("Paleta de comandos fechada.")
