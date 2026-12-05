# Role: controller
"""Diálogo rápido pós-seleção de voz quando o personagem já possui falas geradas no roteiro."""
from __future__ import annotations

from typing import Dict, List, Optional
import wx

from ui_wx.controller import StudioController
from ui_wx.focus_guard import allow_tab_in_char, is_auto_repeat, schedule_safe_focus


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
        self._origin_panel: str = getattr(controller, "active_panel", "VOICE_EXPLORER") or "VOICE_EXPLORER"
        self._origin_element_id: str = getattr(controller, "active_element_id", "voice-catalog-list") or "voice-catalog-list"
        self._closed_handled: bool = False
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
        ]
        if self.has_current_line:
            self.options.append(
                {
                    "id": "CURRENT_LINE",
                    "label": f"2. Regenerar apenas a fala atual de {self.speaker} com a nova voz",
                }
            )
            all_num, keys_hint = 3, "1, 2 ou 3"
            opts_spoken = (
                "1: Manter os áudios atuais. 2: Regenerar apenas a fala atual. "
                f"3: Regenerar todas as {self.speaker_lines_count} falas de {self.speaker}."
            )
        else:
            all_num, keys_hint = 2, "1 ou 2"
            opts_spoken = (
                "1: Manter os áudios atuais. "
                f"2: Regenerar todas as {self.speaker_lines_count} falas de {self.speaker}."
            )
        self.options.append(
            {
                "id": "ALL_SPEAKER_LINES",
                "label": f"{all_num}. Regenerar todas as {self.speaker_lines_count} falas de {self.speaker} no roteiro com a nova voz",
            }
        )

        self._build_ui()
        self.controller.record_focus_change("voice-change-regen-dialog", "SCRIPT")
        self.controller.announce(
            f"Voz de {self.speaker} alterada para {self.voice_name}. "
            f"{self.speaker} já possui áudio gerado no roteiro. "
            f"O que deseja fazer? {opts_spoken} "
            f"Use Setas Cima/Baixo e Enter (ou pressione {keys_hint})."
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
        self.listbox.Bind(wx.EVT_CHAR, allow_tab_in_char)
        btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._confirm_selection())
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CLOSE, self._on_window_close)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        cur = max(0, self.listbox.GetSelection())
        count = len(self.options)
        nav_map = {
            wx.WXK_DOWN: min(count - 1, cur + 1),
            wx.WXK_UP: max(0, cur - 1),
            wx.WXK_HOME: 0,
            wx.WXK_END: count - 1,
            wx.WXK_PAGEDOWN: min(count - 1, cur + 2),
            wx.WXK_PAGEUP: max(0, cur - 2),
        }
        if code in nav_map and not event.ControlDown() and not event.AltDown():
            nxt = nav_map[code]
            self.listbox.SetSelection(nxt)
            self.controller.announce(self.options[nxt]["label"])
            return
        rep = is_auto_repeat(event)
        num_map = {
            k: idx
            for k, idx in (
                (ord("1"), 0), (wx.WXK_NUMPAD1, 0),
                (ord("2"), 1), (wx.WXK_NUMPAD2, 1),
                (ord("3"), 2), (wx.WXK_NUMPAD3, 2),
            )
            if idx < count
        }
        if code in num_map and not event.ControlDown() and not event.AltDown():
            if not rep:
                self.listbox.SetSelection(num_map[code])
                self._confirm_selection()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, wx.WXK_SPACE) and not event.AltDown() and not event.ControlDown():
            if not rep:
                self._confirm_selection()
            return
        event.Skip()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        rep = is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not rep:
                self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Button) and focused.GetId() == wx.ID_CANCEL:
                event.Skip()
                return
        event.Skip()

    def _finalize_close(self) -> None:
        if self._closed_handled:
            return
        self._closed_handled = True
        self.controller.record_focus_change(self._origin_element_id, self._origin_panel)
        schedule_safe_focus(self.origin_control)

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._finalize_close()
        event.Skip()

    def _confirm_selection(self) -> None:
        sel = max(0, min(len(self.options) - 1, self.listbox.GetSelection()))
        self.chosen_action = self.options[sel]["id"]
        self._finalize_close()
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()

    def _cancel(self) -> None:
        self.chosen_action = "KEEP"
        self._finalize_close()
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
