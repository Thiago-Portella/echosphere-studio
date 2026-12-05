# Role: controller
"""Diálogo de Exportação e Masterização Final com LUFS."""

from __future__ import annotations

from pathlib import Path
import threading
import time
from typing import TYPE_CHECKING, Any, Dict, Optional
import wx

from ui_wx.dialogs.export_options_policy import (
    DELIVERY_CHOICES, FORMAT_CHOICES, LUFS_PRESET_CHOICES, SAMPLE_RATE_CHOICES,
    SCOPE_CHOICES, SUBTITLE_CHOICES, _slugify, build_export_payload,
    compute_typeahead_order, default_export_dir, find_subtitle_match,
)
from ui_wx.focus_guard import (
    bind_dialog_safe_close, is_auto_repeat, is_window_alive,
    normalize_nfkd_text, schedule_safe_focus,
)

if TYPE_CHECKING:
    from ui_wx.controller import StudioController


class ExportProjectDialog(wx.Dialog):
    """Diálogo nativo wxPython para exportação e masterização de projeto com acessibilidade NVDA."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        origin_element_id: str = "main-frame",
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(parent, title="Exportação e Masterização do Projeto (Ctrl+E)", size=(760, 620), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.controller = controller
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self.is_exporting = False
        self._sub_type_buf, self._sub_type_ts = "", 0.0
        self._build_ui()
        self.CentreOnParent()
        self._restore_origin_focus = bind_dialog_safe_close(
            self, origin_control=None, origin_element_id=self.origin_element_id,
            controller=self.controller, on_close_cb=lambda: schedule_safe_focus(self.origin_control),
        )
        self.Bind(wx.EVT_CLOSE, self._on_window_close)
        self.controller.record_telemetry("FOCUS_CHANGE", "ExportProjectDialog aberto", active_element_id="export-dialog-scope")
        self.controller.announce(
            "Exportação e Masterização do Projeto aberta. Padrão: História Inteira, Master Estéreo, "
            "WAV 24-bit, -16 LUFS Podcast. Use Tab para navegar pelas configurações e Enter para exportar.",
            assertive=False,
        )
        schedule_safe_focus(self.choice_scope)

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        if self.is_exporting:
            if event.CanVeto(): event.Veto()
            self.controller.announce("Exportação em andamento, aguarde a conclusão.", assertive=True); return
        event.Skip()

    def _focus_initial(self) -> None:
        schedule_safe_focus(self.choice_scope, delay_ms=0)

    def _build_ui(self) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)
        root_sizer.Add(wx.StaticText(self, label="Configure o escopo de áudio, formato, normalização LUFS ITU-R BS.1770-4 e legendas:"), 0, wx.ALL | wx.EXPAND, 8)
        form_sizer = wx.FlexGridSizer(rows=7, cols=2, vgap=10, hgap=12)
        form_sizer.AddGrowableCol(1, 1)

        def _add_choice(lbl_txt: str, choices: list, a11y_name: str) -> wx.Choice:
            ch = wx.Choice(self, choices=[c[0] for c in choices])
            ch.SetName(a11y_name); ch.SetSelection(0)
            form_sizer.Add(wx.StaticText(self, label=lbl_txt), 0, wx.ALIGN_CENTER_VERTICAL)
            form_sizer.Add(ch, 1, wx.EXPAND)
            return ch

        self.choice_scope = _add_choice("&Escopo do Áudio:", SCOPE_CHOICES, "Escopo do Áudio para Exportação")
        self.choice_delivery = _add_choice("&Tipo de Entrega:", DELIVERY_CHOICES, "Tipo de Entrega e Stems")
        self.choice_format = _add_choice("&Formato de Áudio:", FORMAT_CHOICES, "Formato de Codificação de Áudio")
        self.choice_sr = _add_choice("&Taxa de Amostragem:", SAMPLE_RATE_CHOICES, "Taxa de Amostragem em Hertz")
        self.choice_lufs = _add_choice("Normalização &LUFS:", LUFS_PRESET_CHOICES, "Preset de Sonoridade LUFS e Limiter")

        lbl_subs = wx.StaticText(self, label="Le&gendas e Roteiro:")
        self.clb_subtitles = wx.CheckListBox(self, choices=SUBTITLE_CHOICES, size=(-1, 85), name="Geração de Legendas e Roteiro Sincronizado")
        self.clb_subtitles.Check(0, True); self.clb_subtitles.Check(2, True)
        form_sizer.Add(lbl_subs, 0, wx.ALIGN_TOP | wx.TOP, 4); form_sizer.Add(self.clb_subtitles, 1, wx.EXPAND)

        lbl_dir = wx.StaticText(self, label="Pasta de &Destino:")
        dir_box = wx.BoxSizer(wx.HORIZONTAL)
        self.txt_output_dir = wx.TextCtrl(self, value=default_export_dir(self.controller.project.title))
        self.txt_output_dir.SetName("Caminho da Pasta de Destino da Exportação")
        self.btn_browse = wx.Button(self, label="Pro&curar...")
        self.btn_browse.SetName("Procurar Pasta de Destino")
        dir_box.Add(self.txt_output_dir, 1, wx.EXPAND | wx.RIGHT, 6); dir_box.Add(self.btn_browse, 0, wx.ALIGN_CENTER_VERTICAL)
        form_sizer.Add(lbl_dir, 0, wx.ALIGN_CENTER_VERTICAL); form_sizer.Add(dir_box, 1, wx.EXPAND)
        root_sizer.Add(form_sizer, 1, wx.ALL | wx.EXPAND, 12)

        self.chk_embed_chapters = wx.CheckBox(self, label="&Embutir Ficha Técnica, Capítulos por Cena e Marcadores BWF Cue")
        self.chk_embed_chapters.SetName("Embutir Ficha Técnica, Capítulos por Cena e Marcadores BWF Cue")
        self.chk_embed_chapters.SetValue(bool(getattr(self.controller.project.settings, "embed_chapters_on_export", True)))
        root_sizer.Add(self.chk_embed_chapters, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 12)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_meta = wx.Button(self, label="&Ficha Técnica (Alt+M)")
        self.btn_export = wx.Button(self, wx.ID_OK, label="&Exportar Agora (Enter)"); self.btn_export.SetDefault()
        self.btn_cancel = wx.Button(self, wx.ID_CANCEL, label="&Cancelar (Escape)")
        btn_sizer.Add(self.btn_meta, 0, wx.RIGHT, 8); btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(self.btn_cancel, 0, wx.RIGHT, 8); btn_sizer.Add(self.btn_export, 0)
        root_sizer.Add(btn_sizer, 0, wx.ALL | wx.EXPAND, 12)
        self.SetSizer(root_sizer)
        self.btn_meta.Bind(wx.EVT_BUTTON, self._on_open_metadata); self.btn_browse.Bind(wx.EVT_BUTTON, self._on_browse)
        self.btn_export.Bind(wx.EVT_BUTTON, self._on_export); self.btn_cancel.Bind(wx.EVT_BUTTON, self._on_cancel)
        self.clb_subtitles.Bind(wx.EVT_KEY_DOWN, self._on_subtitles_key_down); self.clb_subtitles.Bind(wx.EVT_CHAR, self._on_subtitles_char)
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
        if code == wx.WXK_SPACE and not event.AltDown() and not event.ControlDown():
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
                self.clb_subtitles.SetSelection(nxt); self._announce_sub_item(nxt, with_pos=True)
            return
        event.Skip()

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
        norms = [normalize_nfkd_text(self.clb_subtitles.GetString(i)) for i in range(cnt)]
        idx = find_subtitle_match(cand, compute_typeahead_order(cur, cnt, len(cand)), norms)
        if idx is None and len(cand) > 1:
            self._sub_type_buf = norm_ch
            idx = find_subtitle_match(norm_ch, compute_typeahead_order(cur, cnt, 1), norms)
        if idx is not None:
            self.clb_subtitles.SetSelection(idx); self._announce_sub_item(idx, with_pos=True)

    def _on_browse(self, _event: wx.CommandEvent) -> None:
        with wx.DirDialog(self, message="Escolha a pasta de destino para exportação", defaultPath=str(Path.cwd() / "exports"), style=wx.DD_DEFAULT_STYLE | wx.DD_DIR_MUST_EXIST) as dlg:
            if dlg.ShowModal() == wx.ID_OK:
                self.txt_output_dir.SetValue(dlg.GetPath())
                self.controller.announce(f"Pasta de destino selecionada: {dlg.GetPath()}")
        schedule_safe_focus(self.txt_output_dir)

    def get_export_payload(self) -> Dict[str, Any]:
        """Extrai os parâmetros selecionados no formulário."""
        return build_export_payload(
            scope_idx=self.choice_scope.GetSelection(), delivery_idx=self.choice_delivery.GetSelection(),
            format_idx=self.choice_format.GetSelection(), sample_rate_idx=self.choice_sr.GetSelection(),
            lufs_idx=self.choice_lufs.GetSelection(), subs_srt=self.clb_subtitles.IsChecked(0),
            subs_vtt=self.clb_subtitles.IsChecked(1), subs_txt=self.clb_subtitles.IsChecked(2),
            embed_chapters=bool(self.chk_embed_chapters.GetValue()) if hasattr(self, "chk_embed_chapters") else True,
            raw_output_dir=self.txt_output_dir.GetValue(), project_title=self.controller.project.title,
            scene_id=self.controller.project.selected_scene_id, active_panel=self.controller.active_panel,
        )

    def _on_open_metadata(self, _event: Any) -> None:
        from ui_wx.dialogs.publication_metadata_dialog import PublicationMetadataDialog
        dlg = PublicationMetadataDialog(self, self.controller, origin_element_id="export-dialog-scope", origin_control=self.btn_meta)
        dlg.ShowModal(); dlg.Destroy()
        if hasattr(self, "chk_embed_chapters"):
            self.chk_embed_chapters.SetValue(bool(getattr(self.controller.project.settings, "embed_chapters_on_export", True)))
        schedule_safe_focus(self.btn_meta)

    @property
    def choice_rate(self) -> wx.Choice: return self.choice_sr
    @property
    def subtitles_checklist(self) -> wx.CheckListBox: return self.clb_subtitles
    def get_export_options(self) -> Dict[str, Any]: return self.get_export_payload()
    def _do_export(self) -> None: self._on_export(None)
    def _on_export(self, _event: Optional[Any] = None) -> None:
        if self.is_exporting: return
        self.is_exporting = True
        payload = self.get_export_payload()
        self.btn_export.Enable(False); self.btn_cancel.Enable(False)
        self.controller.announce("Iniciando exportação e masterização com LUFS... Aguarde.", assertive=True)
        is_sync = bool(getattr(self.controller, "run_generation_sync", False))
        def _do_export() -> None:
            spoken_msg = ""
            try:
                res = self.controller.export_project(payload)
                spoken_msg = res.get("spoken") or "Exportação de projeto concluída com sucesso!"
            except Exception as ex:
                spoken_msg = f"Erro durante a exportação: {ex}"
            finally:
                self._finish_and_close(spoken_msg) if is_sync else wx.CallAfter(self._finish_and_close, spoken_msg)
        _do_export() if is_sync else threading.Thread(target=_do_export, daemon=True).start()

    def _finish_and_close(self, spoken_msg: str = "") -> None:
        self.is_exporting = False
        if not is_window_alive(self): return
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()
        self._restore_origin_focus()
        if spoken_msg: self.controller.announce(spoken_msg, assertive=True)

    def _on_cancel(self, _event: wx.CommandEvent) -> None:
        if self.is_exporting:
            self.controller.announce("Exportação em andamento, aguarde a conclusão.", assertive=True); return
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
        self._restore_origin_focus(); self.controller.announce("Exportação cancelada.")

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, is_rep = event.GetKeyCode(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_rep: self._on_cancel(event)
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ControlDown() and not event.AltDown():
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not getattr(self, "btn_export", None)):
                event.Skip(); return
            if not is_rep: self._on_export(event)
            return
        event.Skip()
