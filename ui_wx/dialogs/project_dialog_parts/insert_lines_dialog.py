# Role: controller
"""Modal Insert / Shift+Insert para inserir falas depois/antes da fala atual."""

from __future__ import annotations

from typing import Any, Callable, Optional
import wx

from ui_wx.controller import StudioController
from ui_wx.dialogs.project_dialog_parts.focus_bridge import (
    bind_project_dialog_close,
    check_auto_repeat,
    schedule_focus,
)
from ui_wx.script_text import format_speaker_group_short, get_line_speakers


class InsertLinesDialog(wx.Dialog):
    """Modal Insert / Shift+Insert para inserir falas depois/antes da fala atual."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        anchor_line: Any,
        line_idx_in_scene: int,
        total_in_scene: int,
        position: str = "after",  # 'after' | 'before'
        origin_control: Optional[wx.Window] = None,
        on_done: Optional[Callable[[str, str, bool], None]] = None,
        initial_text: Optional[str] = None,
    ) -> None:
        pos_word = "depois" if position == "after" else "antes"
        super().__init__(
            parent,
            title=f"Inserir Falas {pos_word.capitalize()} de {anchor_line.speaker}",
            size=(720, 360),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.anchor_line = anchor_line
        self.position = position
        self.origin_control = origin_control
        self.on_done = on_done

        self.draft_key = f"echosphere_draft_insert_{controller.project.id}_{anchor_line.id}_{position}"
        saved_draft = controller.read_draft(self.draft_key)
        has_draft = bool(saved_draft and saved_draft.strip()) and not bool(initial_text)
        init_val = initial_text if initial_text else (saved_draft if has_draft else "")

        sizer = wx.BoxSizer(wx.VERTICAL)
        spk = get_line_speakers(anchor_line)[0] or anchor_line.speaker
        lbl = wx.StaticText(
            self,
            label=(
                f"Inserir falas {pos_word} da fala de {anchor_line.speaker} ({line_idx_in_scene + 1} de {total_in_scene}).\n"
                f"Escreva uma fala por linha no formato PERSONAGEM: Texto (sem personagem, usa {spk}; use # Cena: Título para demarcar cena).\n"
                "Enter = Quebra linha | Ctrl+S = Inserir | Ctrl+Enter = Inserir e Gerar Vozes | Escape = Cancelar:"
            ),
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        self.textarea = wx.TextCtrl(
            self,
            value=init_val or "",
            style=wx.TE_MULTILINE,
            name="Inserir Falas",
        )
        sizer.Add(self.textarea, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        btn_insert = wx.Button(self, wx.ID_OK, label="&Inserir Falas (Ctrl+S)")
        btn_gen = wx.Button(self, wx.ID_APPLY, label="Inserir e &Gerar Vozes (Ctrl+Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(btn_insert, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_gen, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_cancel, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        if has_draft:
            self.controller.record_client_action(
                "DRAFT_RESTORED",
                f"Rascunho de inserção restaurado para {anchor_line.id}",
                {"field": "insert-lines-textarea", "line_id": anchor_line.id, "position": position},
            )
        draft_note = " (rascunho anterior restaurado)" if has_draft else ""
        anchor_short = format_speaker_group_short(anchor_line)
        self.controller.announce(
            f"Inserir falas {pos_word} de {anchor_short} ({line_idx_in_scene + 1} de {total_in_scene}){draft_note}."
        )
        self.controller.record_focus_change("insert-lines-textarea", "SCRIPT")

        self.textarea.Bind(wx.EVT_TEXT, self._on_text_change)
        btn_insert.Bind(wx.EVT_BUTTON, lambda _e: self._submit(False))
        btn_gen.Bind(wx.EVT_BUTTON, lambda _e: self._submit(True))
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
        if event.ControlDown() and not event.AltDown():
            if code in (ord("S"), ord("s")):
                if not is_rep:
                    self._submit(False)
                return
            if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
                if not is_rep:
                    self._submit(True)
                return
        event.Skip()

    def _restore_focus(self) -> None:
        self._restore_focus_fn()

    def _submit(self, generate_now: bool) -> None:
        txt = self.textarea.GetValue().strip()
        if not txt:
            self.controller.announce("Nenhuma fala digitada para inserir.")
            return
        self.controller.clear_draft(self.draft_key)
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()
        self._restore_focus()
        if self.on_done:
            self.on_done(self.position, txt, generate_now)

    def _cancel(self) -> None:
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
        self._restore_focus()
        self.controller.announce(
            "Inserção de falas cancelada (rascunho preservado). De volta ao Roteiro Vivo."
        )
