# Role: controller
"""Modal Ctrl+N para criação de um novo projeto no Echosphere Studio."""

from __future__ import annotations

from typing import Optional
import wx

from ui_wx.controller import StudioController
from ui_wx.dialogs.project_dialog_parts.focus_bridge import (
    bind_project_dialog_close,
    check_auto_repeat,
    schedule_focus,
)


class NewProjectDialog(wx.Dialog):
    """Modal Ctrl+N para criar um novo projeto."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(parent, title="Novo Projeto (Ctrl+N)", size=(500, 200))
        self.controller = controller
        self.origin_control = origin_control
        self.created_title: Optional[str] = None

        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(
            self,
            label="Título do novo projeto (Enter cria, Escape cancela):",
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        self.title_input = wx.TextCtrl(
            self,
            value="",
            style=wx.TE_PROCESS_ENTER,
            name="Título do Novo Projeto",
        )
        sizer.Add(self.title_input, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        btn_ok = wx.Button(self, wx.ID_OK, label="&Criar Projeto (Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(btn_ok, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_cancel, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        self.controller.record_focus_change("new-project-title-input")
        self.controller.announce(
            "Novo projeto. Digite o título da história e pressione Enter para criar, ou Escape para cancelar."
        )

        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._confirm())
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self._restore_focus_fn = bind_project_dialog_close(
            self, origin_control=self.origin_control, controller=self.controller,
        )
        schedule_focus(self.title_input)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), check_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ControlDown() and not event.AltDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused.GetId() != wx.ID_OK):
                event.Skip()
                return
            if not is_rep:
                self._confirm()
            return
        event.Skip()

    def _restore_focus(self) -> None:
        self._restore_focus_fn()

    def _confirm(self) -> None:
        title = self.title_input.GetValue().strip() or "Novo Projeto"
        self.created_title = title
        self.controller.create_new_project(title)
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()
        self._restore_focus()

    def _cancel(self) -> None:
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
        self._restore_focus()
        self.controller.announce("Criação de novo projeto cancelada.")
