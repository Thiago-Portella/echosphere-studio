# Role: controller
"""Diálogo de Exportação e Masterização Final com LUFS."""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Optional
import wx

from ui_wx.focus_guard import bind_dialog_safe_close, is_auto_repeat, is_window_alive, normalize_nfkd_text, schedule_safe_focus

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
        self._sub_type_buf, self._sub_type_ts = "", 0.0
        self._build_ui()
        self.CentreOnParent()
        self._restore_origin_focus = bind_dialog_safe_close(
            self, origin_control=self.origin_control, origin_element_id=self.origin_element_id, controller=self.controller,
        )
        self.controller.record_telemetry("FOCUS_CHANGE", "ExportProjectDialog aberto", active_element_id="export-dialog-scope")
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
        root_sizer.Add(wx.StaticText(self, label="Configure o escopo de áudio, formato, normalização LUFS ITU-R BS.1770-4 e legendas:"), 0, wx.ALL | wx.EXPAND, 8)

        form_sizer = wx.FlexGridSizer(rows=7, cols=2, vgap=10, hgap=12)
        form_sizer.AddGrowableCol(1, 1)

        def _add_choice(lbl_txt: str, choices: list, a11y_name: str) -> wx.Choice:
            ch = wx.Choice(self, choices=[c[0] for c in choices])
            ch.SetName(a11y_name)
            ch.SetSelection(0)
            form_sizer.Add(wx.StaticText(self, label=lbl_txt), 0, wx.ALIGN_CENTER_VERTICAL)
            form_sizer.Add(ch, 1, wx.EXPAND)
            return ch

        self.choice_scope = _add_choice("&Escopo do Áudio:", SCOPE_CHOICES, "Escopo do Áudio para Exportação")
        self.choice_delivery = _add_choice("&Tipo de Entrega:", DELIVERY_CHOICES, "Tipo de Entrega e Stems")
        self.choice_format = _add_choice("&Formato de Áudio:", FORMAT_CHOICES, "Formato de Codificação de Áudio")
        self.choice_sr = _add_choice("&Taxa de Amostragem:", SAMPLE_RATE_CHOICES, "Taxa de Amostragem em Hertz")
        self.choice_lufs = _add_choice("Normalização &LUFS:", LUFS_PRESET_CHOICES, "Preset de Sonoridade LUFS e Limiter")

        # 6. Legendas e Roteiro (Single-Tab-Stop CheckListBox)
        lbl_subs = wx.StaticText(self, label="Le&gendas e Roteiro:")
        self.clb_subtitles = wx.CheckListBox(self, choices=SUBTITLE_CHOICES, size=(-1, 85), name="Geração de Legendas e Roteiro Sincronizado")
        self.clb_subtitles.Check(0, True)
        self.clb_subtitles.Check(2, True)
        form_sizer.Add(lbl_subs, 0, wx.ALIGN_TOP | wx.TOP, 4)
        form_sizer.Add(self.clb_subtitles, 1, wx.EXPAND)

        # 7. Pasta de Destino
        lbl_dir = wx.StaticText(self, label="Pasta de &Destino:")
        dir_box = wx.BoxSizer(wx.HORIZONTAL)
        self.txt_output_dir = wx.TextCtrl(self, value=f"exports/{_slugify(self.controller.project.title)}")
        self.txt_output_dir.SetName("Caminho da Pasta de Destino da Exportação")
        self.btn_browse = wx.Button(self, label="Pro&curar...")
        self.btn_browse.SetName("Procurar Pasta de Destino")
        dir_box.Add(self.txt_output_dir, 1, wx.EXPAND | wx.RIGHT, 6)
        dir_box.Add(self.btn_browse, 0, wx.ALIGN_CENTER_VERTICAL)
        form_sizer.Add(lbl_dir, 0, wx.ALIGN_CENTER_VERTICAL)
        form_sizer.Add(dir_box, 1, wx.EXPAND)
        root_sizer.Add(form_sizer, 1, wx.ALL | wx.EXPAND, 12)

        self.chk_embed_chapters = wx.CheckBox(self, label="&Embutir Ficha Técnica, Capítulos por Cena e Marcadores BWF Cue")
        self.chk_embed_chapters.SetName("Embutir Ficha Técnica, Capítulos por Cena e Marcadores BWF Cue")
        self.chk_embed_chapters.SetValue(bool(getattr(self.controller.project.settings, "embed_chapters_on_export", True)))
        root_sizer.Add(self.chk_embed_chapters, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_meta = wx.Button(self, label="&Ficha Técnica (Alt+M)")
        self.btn_export = wx.Button(self, wx.ID_OK, label="&Exportar Agora (Enter)")
        self.btn_export.SetDefault()
        self.btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.Add(self.btn_meta, 0, wx.RIGHT, 8)
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(self.btn_cancel, 0, wx.RIGHT, 8)
        btn_sizer.Add(self.btn_export, 0)
        root_sizer.Add(btn_sizer, 0, wx.ALL | wx.EXPAND, 12)
        self.SetSizer(root_sizer)
        self.btn_meta.Bind(wx.EVT_BUTTON, self._on_open_metadata)
        self.btn_browse.Bind(wx.EVT_BUTTON, self._on_browse)
        self.btn_export.Bind(wx.EVT_BUTTON, self._on_export)
        self.btn_cancel.Bind(wx.EVT_BUTTON, self._on_cancel)
        self.clb_subtitles.Bind(wx.EVT_KEY_DOWN, self._on_subtitles_key_down)
        self.clb_subtitles.Bind(wx.EVT_CHAR, self._on_subtitles_char)
        self.clb_subtitles.Bind(wx.EVT_CHECKLISTBOX, lambda e: self._announce_sub_item(e.GetInt()))
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _announce_sub_item(self, idx: int, with_pos: bool = False) -> None:
        cnt = self.clb_subtitles.GetCount()
        if 0 <= idx < cnt:
            st = "marcado" if self.clb_subtitles.IsChecked(idx) else "desmarcado"
            pos = f" ({idx + 1} de {cnt})" if with_pos else ""
            self.controller.announce(f"{self.clb_subtitles.GetString(idx)}: {st}{pos}.", assertive=True)

    def _on_subtitles_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_SPACE:
            if not is_auto_repeat(event):
                sel = self.clb_subtitles.GetSelection()
                if sel != wx.NOT_FOUND:
                    self.clb_subtitles.Check(sel, not self.clb_subtitles.IsChecked(sel))
                    self._announce_sub_item(sel)
            return
        if code in (wx.WXK_PAGEUP, wx.WXK_PAGEDOWN) and not event.ControlDown() and not event.AltDown():
            cnt = self.clb_subtitles.GetCount()
            if cnt > 0:
                cur = max(0, self.clb_subtitles.GetSelection())
                nxt = max(0, cur - 5) if code == wx.WXK_PAGEUP else min(cnt - 1, cur + 5)
                self.clb_subtitles.SetSelection(nxt)
                self._announce_sub_item(nxt, with_pos=True)
            return
        event.Skip()

    def _find_subtitle_match(self, q: str, order: list[int], norms: list[str]) -> Optional[int]:
        for pred in (
            lambda i: norms[i].startswith(q),
            lambda i: any(tok.lstrip("(").startswith(q) for tok in norms[i].split()),
            lambda i: q in norms[i],
        ):
            hit = next((i for i in order if pred(i)), None)
            if hit is not None:
                return hit
        return None

    def _on_subtitles_char(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code == wx.WXK_TAB or event.ControlDown() or event.AltDown():
            event.Skip(); return
        uni = event.GetUnicodeKey() or code
        ch = chr(uni) if uni and uni >= 32 and uni != wx.WXK_NONE else ""
        cnt = self.clb_subtitles.GetCount()
        if not ch or not ch.isalnum() or cnt <= 0:
            if not ch or not ch.isalnum(): event.Skip()
            return
        now = time.monotonic()
        if (now - self._sub_type_ts) > 0.7: self._sub_type_buf = ""
        self._sub_type_ts = now
        norm_ch = normalize_nfkd_text(ch)
        if not norm_ch: return
        cur = max(0, self.clb_subtitles.GetSelection())
        cand = norm_ch if self._sub_type_buf == norm_ch else (self._sub_type_buf + norm_ch)
        self._sub_type_buf = cand
        order = [(((cur + 1) % cnt if len(cand) == 1 else cur) + i) % cnt for i in range(cnt)]
        norms = [normalize_nfkd_text(self.clb_subtitles.GetString(i)) for i in range(cnt)]
        idx = self._find_subtitle_match(cand, order, norms)
        if idx is None and len(cand) > 1:
            self._sub_type_buf = norm_ch
            idx = self._find_subtitle_match(norm_ch, [((cur + 1) + k) % cnt for k in range(cnt)], norms)
        if idx is not None:
            self.clb_subtitles.SetSelection(idx)
            self._announce_sub_item(idx, with_pos=True)

    def _on_browse(self, _event: wx.CommandEvent) -> None:
        with wx.DirDialog(self, message="Escolha a pasta de destino para exportação", defaultPath=str(Path.cwd() / "exports"), style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.txt_output_dir.SetValue(dlg.GetPath())
                self.controller.announce(f"Pasta de destino selecionada: {dlg.GetPath()}")
        schedule_safe_focus(self.txt_output_dir)

    def get_export_payload(self) -> Dict[str, Any]:
        """Extrai os parâmetros selecionados no formulário."""
        pick = lambda opts, ch: opts[max(0, min(len(opts) - 1, ch.GetSelection()))][1]
        out_dir = self.txt_output_dir.GetValue().strip() or f"exports/{_slugify(self.controller.project.title)}"
        subs_srt, subs_vtt, subs_txt = self.clb_subtitles.IsChecked(0), self.clb_subtitles.IsChecked(1), self.clb_subtitles.IsChecked(2)
        embed_ch = bool(self.chk_embed_chapters.GetValue()) if hasattr(self, "chk_embed_chapters") else True
        return {
            "scope": pick(SCOPE_CHOICES, self.choice_scope), "delivery": pick(DELIVERY_CHOICES, self.choice_delivery),
            "format": pick(FORMAT_CHOICES, self.choice_format), "sample_rate": pick(SAMPLE_RATE_CHOICES, self.choice_sr),
            "lufs_preset": pick(LUFS_PRESET_CHOICES, self.choice_lufs), "export_subtitles": subs_srt or subs_vtt or subs_txt,
            "subtitles_srt": subs_srt, "subtitles_vtt": subs_vtt, "subtitles_txt": subs_txt,
            "embed_chapters": embed_ch, "output_dir": out_dir,
            "scene_id": self.controller.project.selected_scene_id, "active_panel": self.controller.active_panel,
        }

    def _on_open_metadata(self, _event: Any) -> None:
        from ui_wx.dialogs.publication_metadata_dialog import PublicationMetadataDialog
        dlg = PublicationMetadataDialog(self, self.controller, origin_element_id="export-dialog-scope", origin_control=self.btn_meta)
        dlg.ShowModal()
        dlg.Destroy()
        if hasattr(self, "chk_embed_chapters"):
            self.chk_embed_chapters.SetValue(bool(getattr(self.controller.project.settings, "embed_chapters_on_export", True)))
        schedule_safe_focus(self.btn_meta)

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
        self.controller.announce("Iniciando exportação e masterização com LUFS... Aguarde.", assertive=True)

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
            threading.Thread(target=_do_export, daemon=True).start()

    def _finish_and_close(self, spoken_msg: str = "") -> None:
        self.is_exporting = False
        if not is_window_alive(self):
            return
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()
        self._restore_origin_focus()
        if spoken_msg:
            self.controller.announce(spoken_msg, assertive=True)

    def _on_cancel(self, _event: wx.CommandEvent) -> None:
        if self.is_exporting:
            self.controller.announce("Exportação em andamento, aguarde a conclusão.", assertive=True)
            return
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
        self._restore_origin_focus()
        self.controller.announce("Exportação cancelada.")

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep:
                self._on_cancel(event)
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ControlDown() and not event.AltDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not getattr(self, "btn_export", None)):
                event.Skip()
                return
            if not is_rep:
                self._on_export(event)
            return
        event.Skip()
