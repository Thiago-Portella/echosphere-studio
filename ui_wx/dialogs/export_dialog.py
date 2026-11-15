# Role: controller
"""Diálogo de Exportação e Masterização Final com LUFS."""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional
import wx

from ui_wx.focus_guard import is_window_alive, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController


SCOPE_CHOICES = [
    ("História Inteira (Projeto Completo)", "ENTIRE_STORY"),
    ("Cena Atual", "CURRENT_SCENE"),
    ("Todas as Cenas Separadas (Arquivos por Cena)", "ALL_SCENES_SEPARATE"),
    ("Seleção Ativa no Roteiro", "ACTIVE_SELECTION"),
]

DELIVERY_CHOICES = [
    ("Master Mixado Estéreo (Arquivo Final Único)", "MASTER_STEREO"),
    ("4 Stems Separados (VOZES, SFX, AMBIÊNCIA, MÚSICA)", "FOUR_STEMS"),
    ("Faixas Isoladas por Personagem (Multi-Track Vocals)", "ISOLATED_CHARACTERS"),
]

FORMAT_CHOICES = [
    ("WAV (24-bit PCM Linear)", "WAV_24"),
    ("WAV (Float32 Estúdio)", "WAV_FLOAT"),
    ("FLAC (24-bit Sem Perdas)", "FLAC"),
    ("MP3 (320 kbps CBR Alta Qualidade)", "MP3"),
]

SAMPLE_RATE_CHOICES = [
    ("44.1 kHz (CD / Streaming)", 44100),
    ("48.0 kHz (Cinema / Broadcast)", 48000),
    ("96.0 kHz (Alta Resolução)", 96000),
]

LUFS_PRESET_CHOICES = [
    ("Podcast (-16.0 LUFS Integrado, Limiter -1.0 dBTP)", "-16_PODCAST"),
    ("Streaming / YouTube / Spotify (-14.0 LUFS Integrado, Limiter -1.0 dBTP)", "-14_STREAMING"),
    ("Broadcast / EBU R128 (-23.0 LUFS Integrado, Limiter -1.0 dBTP)", "-23_BROADCAST"),
    ("Sem Normalização / Bypass (Mixagem Pura em Ganho Nominal)", "BYPASS"),
]

SUBTITLE_CHOICES = [
    "Gerar legendas sincronizadas SRT (.srt)",
    "Gerar legendas sincronizadas WebVTT (.vtt)",
    "Gerar arquivo de roteiro sincronizado com timestamps (.txt)",
]


def _slugify(text: str) -> str:
    s = re.sub(r"[^\w\s-]", "", text or "").strip().lower()
    return re.sub(r"[-\s]+", "_", s) or "projeto"


class ExportProjectDialog(wx.Dialog):
    """Diálogo nativo wxPython para exportação e masterização de projeto com acessibilidade NVDA."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        origin_element_id: str = "main-frame",
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(
            parent,
            title="Exportação e Masterização do Projeto (Ctrl+E)",
            size=(760, 620),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.controller = controller
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self.is_exporting = False

        self._build_ui()
        self.CentreOnParent()

        # Telemetria e anúncio inicial acessível para NVDA
        self.controller.record_telemetry(
            "FOCUS_CHANGE",
            "ExportProjectDialog aberto",
            active_element_id="export-dialog-scope",
        )
        self.controller.announce(
            "Exportação e Masterização do Projeto aberta. Padrão: História Inteira, Master Estéreo, "
            "WAV 24-bit, -16 LUFS Podcast. Use Tab para navegar pelas configurações e Enter para exportar.",
            assertive=False,
        )
        schedule_safe_focus(self.choice_scope)

    def _focus_initial(self) -> None:
        schedule_safe_focus(self.choice_scope, delay_ms=0)

    def _build_ui(self) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)

        # Instrução de topo
        lbl_info = wx.StaticText(
            self,
            label="Configure o escopo de áudio, formato, normalização LUFS ITU-R BS.1770-4 e legendas:",
        )
        root_sizer.Add(lbl_info, 0, wx.ALL | wx.EXPAND, 8)

        form_sizer = wx.FlexGridSizer(rows=7, cols=2, vgap=10, hgap=12)
        form_sizer.AddGrowableCol(1, 1)

        # 1. Escopo
        lbl_scope = wx.StaticText(self, label="&Escopo do Áudio:")
        scope_labels = [label for label, _ in SCOPE_CHOICES]
        self.choice_scope = wx.Choice(self, choices=scope_labels)
        self.choice_scope.SetName("Escopo do Áudio para Exportação")
        self.choice_scope.SetSelection(0)
        form_sizer.Add(lbl_scope, 0, wx.ALIGN_CENTER_VERTICAL)
        form_sizer.Add(self.choice_scope, 1, wx.EXPAND)

        # 2. Tipo de Entrega
        lbl_delivery = wx.StaticText(self, label="&Tipo de Entrega:")
        delivery_labels = [label for label, _ in DELIVERY_CHOICES]
        self.choice_delivery = wx.Choice(self, choices=delivery_labels)
        self.choice_delivery.SetName("Tipo de Entrega e Stems")
        self.choice_delivery.SetSelection(0)
        form_sizer.Add(lbl_delivery, 0, wx.ALIGN_CENTER_VERTICAL)
        form_sizer.Add(self.choice_delivery, 1, wx.EXPAND)

        # 3. Formato
        lbl_format = wx.StaticText(self, label="&Formato de Áudio:")
        format_labels = [label for label, _ in FORMAT_CHOICES]
        self.choice_format = wx.Choice(self, choices=format_labels)
        self.choice_format.SetName("Formato de Codificação de Áudio")
        self.choice_format.SetSelection(0)
        form_sizer.Add(lbl_format, 0, wx.ALIGN_CENTER_VERTICAL)
        form_sizer.Add(self.choice_format, 1, wx.EXPAND)

        # 4. Sample Rate
        lbl_sr = wx.StaticText(self, label="&Taxa de Amostragem:")
        sr_labels = [label for label, _ in SAMPLE_RATE_CHOICES]
        self.choice_sr = wx.Choice(self, choices=sr_labels)
        self.choice_sr.SetName("Taxa de Amostragem em Hertz")
        self.choice_sr.SetSelection(0)
        form_sizer.Add(lbl_sr, 0, wx.ALIGN_CENTER_VERTICAL)
        form_sizer.Add(self.choice_sr, 1, wx.EXPAND)

        # 5. Preset LUFS
        lbl_lufs = wx.StaticText(self, label="Normalização &LUFS:")
        lufs_labels = [label for label, _ in LUFS_PRESET_CHOICES]
        self.choice_lufs = wx.Choice(self, choices=lufs_labels)
        self.choice_lufs.SetName("Preset de Sonoridade LUFS e Limiter")
        self.choice_lufs.SetSelection(0)
        form_sizer.Add(lbl_lufs, 0, wx.ALIGN_CENTER_VERTICAL)
        form_sizer.Add(self.choice_lufs, 1, wx.EXPAND)

        # 6. Legendas e Roteiro (Single-Tab-Stop CheckListBox)
        lbl_subs = wx.StaticText(self, label="Le&gendas e Roteiro:")
        self.clb_subtitles = wx.CheckListBox(
            self,
            choices=SUBTITLE_CHOICES,
            size=(-1, 85),
            name="Geração de Legendas e Roteiro Sincronizado",
        )
        self.clb_subtitles.Check(0, True)  # SRT por padrão
        self.clb_subtitles.Check(2, True)  # TXT por padrão
        form_sizer.Add(lbl_subs, 0, wx.ALIGN_TOP | wx.TOP, 4)
        form_sizer.Add(self.clb_subtitles, 1, wx.EXPAND)

        # 7. Pasta de Destino
        lbl_dir = wx.StaticText(self, label="Pasta de &Destino:")
        dir_box = wx.BoxSizer(wx.HORIZONTAL)
        slug = _slugify(self.controller.project.title)
        default_dir = f"exports/{slug}"
        self.txt_output_dir = wx.TextCtrl(self, value=default_dir)
        self.txt_output_dir.SetName("Caminho da Pasta de Destino da Exportação")
        self.btn_browse = wx.Button(self, label="Pro&curar...")
        self.btn_browse.SetName("Procurar Pasta de Destino")
        dir_box.Add(self.txt_output_dir, 1, wx.EXPAND | wx.RIGHT, 6)
        dir_box.Add(self.btn_browse, 0, wx.ALIGN_CENTER_VERTICAL)
        form_sizer.Add(lbl_dir, 0, wx.ALIGN_CENTER_VERTICAL)
        form_sizer.Add(dir_box, 1, wx.EXPAND)

        root_sizer.Add(form_sizer, 1, wx.ALL | wx.EXPAND, 12)

        # Botões de Ação
        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_export = wx.Button(self, wx.ID_OK, label="&Exportar Agora (Enter)")
        self.btn_export.SetDefault()
        self.btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")

        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(self.btn_cancel, 0, wx.RIGHT, 8)
        btn_sizer.Add(self.btn_export, 0)
        root_sizer.Add(btn_sizer, 0, wx.ALL | wx.EXPAND, 12)

        self.SetSizer(root_sizer)

        # Event bindings
        self.btn_browse.Bind(wx.EVT_BUTTON, self._on_browse)
        self.btn_export.Bind(wx.EVT_BUTTON, self._on_export)
        self.btn_cancel.Bind(wx.EVT_BUTTON, self._on_cancel)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _on_browse(self, _event: wx.CommandEvent) -> None:
        dlg = wx.DirDialog(
            self,
            message="Escolha a pasta de destino para exportação",
            defaultPath=str(Path.cwd() / "exports"),
            style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST,
        )
        if dlg.ShowModal() == wx.ID_OK:
            self.txt_output_dir.SetValue(dlg.GetPath())
            self.controller.announce(f"Pasta de destino selecionada: {dlg.GetPath()}")
        dlg.Destroy()

    def get_export_payload(self) -> Dict[str, Any]:
        """Extrai os parâmetros selecionados no formulário."""
        scope_idx = max(0, min(len(SCOPE_CHOICES) - 1, self.choice_scope.GetSelection()))
        delivery_idx = max(0, min(len(DELIVERY_CHOICES) - 1, self.choice_delivery.GetSelection()))
        format_idx = max(0, min(len(FORMAT_CHOICES) - 1, self.choice_format.GetSelection()))
        sr_idx = max(0, min(len(SAMPLE_RATE_CHOICES) - 1, self.choice_sr.GetSelection()))
        lufs_idx = max(0, min(len(LUFS_PRESET_CHOICES) - 1, self.choice_lufs.GetSelection()))

        out_dir = self.txt_output_dir.GetValue().strip()
        if not out_dir:
            slug = _slugify(self.controller.project.title)
            out_dir = f"exports/{slug}"

        subs_srt = self.clb_subtitles.IsChecked(0)
        subs_vtt = self.clb_subtitles.IsChecked(1)
        subs_txt = self.clb_subtitles.IsChecked(2)
        any_subs = subs_srt or subs_vtt or subs_txt

        return {
            "scope": SCOPE_CHOICES[scope_idx][1],
            "delivery": DELIVERY_CHOICES[delivery_idx][1],
            "format": FORMAT_CHOICES[format_idx][1],
            "sample_rate": SAMPLE_RATE_CHOICES[sr_idx][1],
            "lufs_preset": LUFS_PRESET_CHOICES[lufs_idx][1],
            "export_subtitles": any_subs,
            "subtitles_srt": subs_srt,
            "subtitles_vtt": subs_vtt,
            "subtitles_txt": subs_txt,
            "output_dir": out_dir,
            "scene_id": self.controller.project.selected_scene_id,
            "active_panel": self.controller.active_panel,
        }

    @property
    def choice_rate(self) -> wx.Choice:
        return self.choice_sr

    @property
    def subtitles_checklist(self) -> wx.CheckListBox:
        return self.clb_subtitles

    def get_export_options(self) -> Dict[str, Any]:
        return self.get_export_payload()

    def _do_export(self) -> None:
        self._on_export(None)

    def _on_export(self, _event: Optional[Any] = None) -> None:
        if self.is_exporting:
            return
        self.is_exporting = True
        payload = self.get_export_payload()

        self.btn_export.Enable(False)
        self.btn_cancel.Enable(False)
        self.controller.announce(
            "Iniciando exportação e masterização com LUFS... Aguarde.",
            assertive=True,
        )

        def _do_export() -> None:
            spoken_msg = ""
            try:
                res = self.controller.export_project(payload)
                spoken_msg = res.get("spoken") or "Exportação de projeto concluída com sucesso!"
            except Exception as ex:
                spoken_msg = f"Erro durante a exportação: {ex}"
            finally:
                wx.CallAfter(self._finish_and_close, spoken_msg)

        if getattr(self.controller, "run_generation_sync", False):
            _do_export()
        else:
            t = threading.Thread(target=_do_export, daemon=True)
            t.start()

    def _finish_and_close(self, spoken_msg: str = "") -> None:
        if not is_window_alive(self):
            return
        if self.IsModal():
            self.EndModal(wx.ID_OK)
        else:
            self.Close()
        self._restore_origin_focus()
        if spoken_msg:
            self.controller.announce(spoken_msg, assertive=True)

    def _on_cancel(self, _event: wx.CommandEvent) -> None:
        if self.is_exporting:
            self.controller.announce("Exportação em andamento, aguarde a conclusão.", assertive=True)
            return
        if self.IsModal():
            self.EndModal(wx.ID_CANCEL)
        else:
            self.Close()
        self._restore_origin_focus()
        self.controller.announce("Exportação cancelada.")

    def _restore_origin_focus(self) -> None:
        schedule_safe_focus(self.origin_control)
        self.controller.record_focus_change(self.origin_element_id)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        try:
            self.controller.record_key_press(code, ctrl=event.ControlDown(), alt=event.AltDown(), shift=event.ShiftDown())
        except Exception:
            pass
        if code == wx.WXK_ESCAPE:
            self._on_cancel(event)
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ControlDown() and not event.AltDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Button) and focused is not getattr(self, "btn_export", None):
                event.Skip()
                return
            self._on_export(event)
            return
        event.Skip()
