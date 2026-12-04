# Role: controller
"""Modal Shift+F para editar o nome do personagem da fala atual."""

from __future__ import annotations

from typing import Any, Callable, Optional
import wx

from ui_wx.controller import StudioController
from ui_wx.dialogs.project_dialog_parts.focus_bridge import (
    bind_project_dialog_close,
    check_auto_repeat,
    schedule_focus,
)
from ui_wx.script_text import format_speaker_group_short


class SpeakerEditDialog(wx.Dialog):
    """Modal Shift+F para editar o nome do personagem da fala atual."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        line: Any,
        origin_control: Optional[wx.Window] = None,
        on_done: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent, title="Editar Nome do Personagem (Shift+F)", size=(500, 200))
        self.controller = controller
        self.line = line
        self.origin_control = origin_control
        self.on_done = on_done

        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(
            self,
            label=f"Novo nome do personagem (atual: {line.speaker}). Enter salva, Escape cancela:",
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        self.speaker_input = wx.TextCtrl(
            self,
            value=line.speaker,
            style=wx.TE_PROCESS_ENTER,
            name="Nome do Personagem",
        )
        sizer.Add(self.speaker_input, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        btn_ok = wx.Button(self, wx.ID_OK, label="&Salvar (Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(btn_ok, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_cancel, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        spk_short = format_speaker_group_short(line)
        self.controller.announce(
            f"Editando personagem (atual: {spk_short})."
        )
        self.controller.record_focus_change("edit-speaker-name-input", "SCRIPT")

        btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._submit())
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self._restore_focus_fn = bind_project_dialog_close(
            self, origin_control=self.origin_control, controller=self.controller,
        )
        schedule_focus(self.speaker_input, select_all=True)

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
                self._submit()
            return
        event.Skip()

    def _restore_focus(self) -> None:
        self._restore_focus_fn()

    def _submit(self) -> None:
        new_spk = self.speaker_input.GetValue().strip().upper()
        if not new_spk:
            self._cancel()
            return
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()
        self._restore_focus()
        if self.on_done:
            self.on_done(new_spk)

    def _cancel(self) -> None:
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
        self._restore_focus()
        self.controller.announce("Edição de personagem cancelada. De volta ao Roteiro Vivo.")
