# Role: controller
"""Modal F para edição do texto, tags `[...]` e comentários `//` da fala atual."""

from __future__ import annotations

from typing import Any, Callable, Optional
import wx

from ui_wx.controller import StudioController
from ui_wx.dialogs.project_dialog_parts.focus_bridge import (
    bind_project_dialog_close,
    check_auto_repeat,
    schedule_focus,
)
from ui_wx.focus_guard import is_window_alive
from ui_wx.script_text import format_speaker_group_short


class LineEditDialog(wx.Dialog):
    """Modal F para editar o texto, tags `[...]` e comentários `//` da fala atual."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        line: Any,
        origin_control: Optional[wx.Window] = None,
        on_done: Optional[Callable[[str, bool], None]] = None,
    ) -> None:
        super().__init__(
            parent,
            title=f"Editar Fala de {line.speaker} (Tecla F)",
            size=(680, 230),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.line = line
        self.origin_control = origin_control
        self.on_done = on_done

        notes = [n.strip() for n in (getattr(line, "editor_notes", None) or []) if n and n.strip()]
        self.canonical_text = f"{line.text} // {' | '.join(notes)}" if notes else line.text
        self.draft_key = f"echosphere_draft_edit_{controller.project.id}_{line.id}"
        saved_draft = controller.read_draft(self.draft_key)
        has_draft = bool(saved_draft is not None and saved_draft.strip() and saved_draft != self.canonical_text)
        initial_val = saved_draft if (has_draft and saved_draft is not None) else self.canonical_text

        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(
            self,
            label=(
                f"Texto da fala de {line.speaker} (use [sad], [whispers], etc. e // para comentários do editor).\n"
                "Enter = Salvar | Ctrl+Enter = Salvar e Gerar Voz | Escape = Cancelar:"
            ),
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        self.text_input = wx.TextCtrl(
            self,
            value=initial_val,
            style=wx.TE_PROCESS_ENTER,
            name=f"Editar fala de {line.speaker}",
        )
        sizer.Add(self.text_input, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        btn_save = wx.Button(self, wx.ID_OK, label="&Salvar (Enter)")
        btn_synth = wx.Button(self, wx.ID_APPLY, label="Salvar e &Gerar Voz (Ctrl+Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(btn_save, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_synth, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_cancel, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        if has_draft:
            self.controller.record_client_action(
                "DRAFT_RESTORED",
                f"Rascunho de edição restaurado para {line.id}",
                {"field": "edit-line-text-input", "line_id": line.id},
            )
        notes_msg = ", com comentário do editor após barras duplas" if notes else ""
        draft_msg = " (rascunho anterior restaurado)" if has_draft else ""
        spk_short = format_speaker_group_short(line)
        self.controller.announce(
            f"Editando fala de {spk_short} ({len(line.text)} caracteres){notes_msg}{draft_msg}."
        )
        self.controller.record_focus_change("edit-line-text-input", "SCRIPT")

        self.text_input.Bind(wx.EVT_TEXT, self._on_text_change)
        btn_save.Bind(wx.EVT_BUTTON, lambda _e: self._submit(False))
        btn_synth.Bind(wx.EVT_BUTTON, lambda _e: self._submit(True))
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self._restore_focus_fn = bind_project_dialog_close(
            self, origin_control=self.origin_control, controller=self.controller,
        )
        schedule_focus(self.text_input, delay_ms=30)
        if wx.App.Get() is not None:
            wx.CallLater(35, self._move_caret_to_end)
        else:
            self._move_caret_to_end()

    def _move_caret_to_end(self) -> None:
        if is_window_alive(self) and is_window_alive(self.text_input):
            self.text_input.SetInsertionPointEnd()

    def _on_text_change(self, _event: wx.CommandEvent) -> None:
        self.controller.write_draft(self.draft_key, self.text_input.GetValue())

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), check_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.AltDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, (wx.Button, wx.Choice)):
                event.Skip()
                return
            if not is_rep:
                self._submit(bool(event.ControlDown()))
            return
        event.Skip()

    def _restore_focus(self) -> None:
        self._restore_focus_fn()

    def _submit(self, synthesize_now: bool) -> None:
        new_text = self.text_input.GetValue().strip()
        if not new_text:
            self._cancel()
            return
        self.controller.clear_draft(self.draft_key)
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()
        self._restore_focus()
        if self.on_done:
            self.on_done(new_text, synthesize_now)

    def _cancel(self) -> None:
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
        self._restore_focus()
        self.controller.announce(
            "Edição de texto cancelada (rascunho preservado). De volta ao Roteiro Vivo."
        )
