# Role: controller
"""Diálogo rápido pós-seleção de voz quando o personagem já possui falas geradas no roteiro."""
from __future__ import annotations

from typing import Dict, List, Optional
import wx

from ui_wx.controller import StudioController
from ui_wx.focus_guard import schedule_safe_focus


class VoiceChangeRegenDialog(wx.Dialog):
    """Diálogo rápido pós-seleção de voz quando o personagem já possui falas geradas no roteiro."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        speaker: str,
        voice_name: str,
        speaker_lines_count: int,
        has_current_line: bool = True,
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(
            parent,
            title=f"Nova Voz de {speaker}: {voice_name}",
            size=(660, 290),
            style=wx.DEFAULT_DIALOG_STYLE,
        )
        self.controller = controller
        self.origin_control: Optional[wx.Window] = origin_control
        self.speaker = speaker
        self.voice_name = voice_name
        self.speaker_lines_count = max(1, speaker_lines_count)
        self.has_current_line = has_current_line
        self.chosen_action: str = "KEEP"  # 'KEEP' | 'CURRENT_LINE' | 'ALL_SPEAKER_LINES'

        self.options: List[Dict[str, str]] = [
            {
                "id": "KEEP",
                "label": "1. Manter os áudios atuais (usar a nova voz apenas nas próximas gerações)",
            },
            {
                "id": "CURRENT_LINE",
                "label": f"2. Regenerar apenas a fala atual de {self.speaker} com a nova voz",
            },
            {
                "id": "ALL_SPEAKER_LINES",
                "label": f"3. Regenerar todas as {self.speaker_lines_count} falas de {self.speaker} no roteiro com a nova voz",
            },
        ]

        self._build_ui()
        self.controller.record_focus_change("voice-change-regen-dialog", "SCRIPT")
        self.controller.announce(
            f"Voz de {self.speaker} alterada para {self.voice_name}. "
            f"{self.speaker} já possui áudio gerado no roteiro. "
            "O que deseja fazer? 1: Manter os áudios atuais. 2: Regenerar apenas a fala atual. "
            f"3: Regenerar todas as {self.speaker_lines_count} falas de {self.speaker}. "
            "Use Setas Cima/Baixo e Enter (ou pressione 1, 2 ou 3)."
        )
        schedule_safe_focus(self.listbox)

    def _build_ui(self) -> None:
        root = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(
            self,
            label=(
                f"O personagem {self.speaker} agora usa a voz '{self.voice_name}'.\n"
                "Escolha como deseja atualizar os áudios já gravados deste personagem no roteiro:"
            ),
        )
        root.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        self.listbox = wx.ListBox(
            self,
            choices=[o["label"] for o in self.options],
            style=wx.LB_SINGLE | wx.WANTS_CHARS,
            name="Opções de Regeneração Pós-Troca de Voz",
        )
        self.listbox.SetSelection(0)
        root.Add(self.listbox, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        footer = wx.BoxSizer(wx.HORIZONTAL)
        footer.AddStretchSpacer(1)
        btn_ok = wx.Button(self, wx.ID_OK, label="&Confirmar (Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Manter Áudios Atuais (Escape)")
        footer.Add(btn_ok, 0, wx.RIGHT, 6)
        footer.Add(btn_cancel, 0)
        root.Add(footer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(root)
        self.CentreOnParent()

        self.listbox.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.listbox.Bind(wx.EVT_CHAR, lambda evt: evt.Skip() if evt.GetKeyCode() == wx.WXK_TAB else None)
        btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._confirm_selection())
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        cur = max(0, self.listbox.GetSelection())
        count = len(self.options)
        if code == wx.WXK_DOWN:
            nxt = min(count - 1, cur + 1)
            self.listbox.SetSelection(nxt)
            self.controller.announce(self.options[nxt]["label"])
            return
        if code == wx.WXK_UP:
            nxt = max(0, cur - 1)
            self.listbox.SetSelection(nxt)
            self.controller.announce(self.options[nxt]["label"])
            return
        if code in (ord("1"), wx.WXK_NUMPAD1):
            self.listbox.SetSelection(0)
            self._confirm_selection()
            return
        if code in (ord("2"), wx.WXK_NUMPAD2):
            self.listbox.SetSelection(1)
            self._confirm_selection()
            return
        if code in (ord("3"), wx.WXK_NUMPAD3):
            self.listbox.SetSelection(2)
            self._confirm_selection()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, wx.WXK_SPACE):
            self._confirm_selection()
            return
        event.Skip()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        is_repeat = bool(hasattr(event, "IsAutoRepeat") and event.IsAutoRepeat())
        if not is_repeat and code not in (wx.WXK_CONTROL, wx.WXK_SHIFT, wx.WXK_ALT, wx.WXK_RAW_CONTROL):
            try:
                self.controller.record_key_press(
                    code, ctrl=event.ControlDown(), alt=event.AltDown(), shift=event.ShiftDown()
                )
            except Exception:
                pass
        if code == wx.WXK_ESCAPE:
            self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Button) and focused.GetId() == wx.ID_CANCEL:
                event.Skip()
                return
        event.Skip()

    def _confirm_selection(self) -> None:
        sel = max(0, min(len(self.options) - 1, self.listbox.GetSelection()))
        self.chosen_action = self.options[sel]["id"]
        schedule_safe_focus(self.origin_control)
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()

    def _cancel(self) -> None:
        self.chosen_action = "KEEP"
        schedule_safe_focus(self.origin_control)
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
