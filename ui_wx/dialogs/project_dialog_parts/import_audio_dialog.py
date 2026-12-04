# Role: controller
"""Modal I para importar arquivo WAV/MP3 para a fala atual."""

from __future__ import annotations

from typing import Any, Optional
import wx

import backend.main as bm
from ui_wx.controller import StudioController
from ui_wx.dialogs.project_dialog_parts.focus_bridge import (
    bind_project_dialog_close,
    check_auto_repeat,
    schedule_focus,
)
from ui_wx.script_text import format_speaker_group_short


class ImportAudioDialog(wx.Dialog):
    """Modal I para importar um arquivo WAV/MP3 para a fala atual (com botão Procurar nativo do Windows)."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        line: Any,
        scene_id: str,
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(
            parent,
            title=f"Importar Áudio para {line.speaker} (Tecla I)",
            size=(620, 220),
        )
        self.controller = controller
        self.line = line
        self.scene_id = scene_id
        self.origin_control = origin_control

        sizer = wx.BoxSizer(wx.VERTICAL)
        lbl = wx.StaticText(
            self,
            label=f"Caminho do arquivo WAV/MP3 para a fala de {line.speaker} (Enter importa, Alt+P abre Procurar Arquivo):",
        )
        sizer.Add(lbl, 0, wx.ALL | wx.EXPAND, 10)

        row = wx.BoxSizer(wx.HORIZONTAL)
        self.path_input = wx.TextCtrl(
            self,
            value="",
            style=wx.TE_PROCESS_ENTER,
            name="Caminho do Arquivo de Áudio",
        )
        btn_browse = wx.Button(self, label="&Procurar Arquivo...")
        row.Add(self.path_input, 1, wx.RIGHT | wx.EXPAND, 8)
        row.Add(btn_browse, 0)
        sizer.Add(row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        btn_ok = wx.Button(self, wx.ID_OK, label="&Importar e Alinhar (Enter)")
        btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(btn_ok, 0, wx.RIGHT, 8)
        btn_sizer.Add(btn_cancel, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()

        spk_short = format_speaker_group_short(line)
        self.controller.announce(f"Importar áudio para a fala de {spk_short}.")
        self.controller.record_focus_change("import-audio-input", "SCRIPT")

        btn_browse.Bind(wx.EVT_BUTTON, self._on_browse)
        btn_ok.Bind(wx.EVT_BUTTON, lambda _e: self._submit())
        btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._cancel())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self._restore_focus_fn = bind_project_dialog_close(
            self, origin_control=self.origin_control, controller=self.controller,
        )
        schedule_focus(self.path_input)

    def _on_browse(self, _event: wx.CommandEvent) -> None:
        with wx.FileDialog(
            self,
            "Selecionar arquivo de áudio",
            wildcard="Arquivos de Áudio (*.wav;*.mp3;*.flac;*.ogg)|*.wav;*.mp3;*.flac;*.ogg|Todos os arquivos (*.*)|*.*",
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
        ) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.path_input.SetValue(dlg.GetPath())
        schedule_focus(self.path_input)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), check_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._cancel()
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ControlDown() and not event.AltDown() and self.FindFocus() == self.path_input:
            if not is_rep:
                self._submit()
            return
        event.Skip()

    def _restore_focus(self) -> None:
        self._restore_focus_fn()

    def _submit(self) -> None:
        path_val = self.path_input.GetValue().strip()
        if not path_val:
            self._cancel()
            return
        res = bm.import_audio_to_script(
            bm.ScriptImportRequest(
                source_path=path_val,
                file_path=path_val,
                line_id=self.line.id,
                scene_id=self.scene_id,
                speaker=self.line.speaker,
            )
        )
        spoken_res = res.get("spoken")
        if not res.get("ok", True):
            self.controller.announce(spoken_res or "Falha ao importar o arquivo de áudio.")
            schedule_focus(self.path_input)
            return
        self.controller.record_client_action(
            "AUDIO_IMPORTED",
            res.get("spoken") or f"Áudio importado para {self.line.speaker}",
            {"line_id": self.line.id, "file_path": path_val},
        )
        self.controller._notify_state_change()
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()
        self._restore_focus()
        if spoken_res:
            self.controller.announce(spoken_res)

    def _cancel(self) -> None:
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
        self._restore_focus()
        self.controller.announce("Importação de áudio cancelada.")
