# Role: controller
"""Modal N para colar ou escrever novas linhas de roteiro no fim da cena."""

from __future__ import annotations

from typing import Callable, Optional
import wx

from ui_wx.controller import StudioController
from ui_wx.dialogs.project_dialog_parts.focus_bridge import (
    bind_project_dialog_close,
    check_auto_repeat,
    schedule_focus,
)


class PasteScriptDialog(wx.Dialog):
    """Modal N para colar ou escrever novas linhas de roteiro no fim da cena."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        scene_id: str,
        scene_title: str,
        origin_control: Optional[wx.Window] = None,
        on_done: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            title=f"Escrever ou Colar Roteiro em {scene_title} (Tecla N)",
            size=(720, 360),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.scene_id = scene_id
        self.origin_control = origin_control
        self.on_done = on_done

        self.draft_key = f"echosphere_draft_paste_{controller.project.id}_{scene_id}"
        saved_draft = controller.read_draft(self.draft_key)
        has_draft = bool(saved_draft and saved_draft.strip())

        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(
            self,
            label=(
                f"Cole ou escreva novas falas para {scene_title} (formato PERSONAGEM: Fala; use # Cena 3: O Confronto para demarcar cenas).\n"
                "Ctrl+Enter ou Ctrl+S = Alinhar no Roteiro | Escape = Cancelar:"
            ),
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        self.textarea = wx.TextCtrl(
            self,
            value=saved_draft if (has_draft and saved_draft) else "",
            style=wx.TE_MULTILINE,
            name="Colar Roteiro",
        )
        sizer.Add(self.textarea, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        btn_ok = wx.Button(self, wx.ID_OK, label="&Alinhar no Roteiro (Ctrl+Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(btn_ok, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_cancel, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        draft_note = " (rascunho anterior restaurado)" if has_draft else ""
        self.controller.announce(
            f"Colar roteiro em {scene_title}{draft_note}."
        )
        self.controller.record_focus_change("paste-script-textarea", "SCRIPT")

        self.textarea.Bind(wx.EVT_TEXT, self._on_text_change)
        btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._submit())
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self._restore_focus_fn = bind_project_dialog_close(
            self, origin_control=self.origin_control, controller=self.controller,
        )
        schedule_focus(self.textarea)

    def _on_text_change(self, _event: wx.CommandEvent) -> None:
        self.controller.write_draft(self.draft_key, self.textarea.GetValue())

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), check_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._cancel()
            return
        if event.ControlDown() and code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, ord("S"), ord("s")):
            if not is_rep:
                self._submit()
            return
        event.Skip()

    def _restore_focus(self) -> None:
        self._restore_focus_fn()

    def _submit(self) -> None:
        txt = self.textarea.GetValue().strip()
        if not txt:
            self._cancel()
            return
        self.controller.clear_draft(self.draft_key)
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()
        self._restore_focus()
        if self.on_done:
            self.on_done(txt, self.scene_id)

    def _cancel(self) -> None:
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
        self._restore_focus()
        self.controller.announce("Edição de roteiro cancelada. De volta ao Roteiro Vivo.")
