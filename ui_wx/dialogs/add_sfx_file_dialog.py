# Role: controller
"""Accessible dialog to anchor a direct audio file or built-in stem into a scene."""

from __future__ import annotations
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import wx
from backend.main import AnchorSfxRequest, SfxPreviewRequest, anchor_sfx, audition_sfx_in_place, preview_sfx_isolated, state
from backend.models.project import SpatialPreset, StemLayer
from ui_wx.focus_guard import bind_dialog_safe_close, is_auto_repeat, schedule_safe_focus

_LOGGER = logging.getLogger(__name__)
AUDIO_WILDCARD = "Arquivos de Áudio (*.wav;*.mp3;*.ogg;*.flac;*.aiff;*.m4a)|*.wav;*.mp3;*.ogg;*.flac;*.aiff;*.m4a|Todos (*.*)|*.*"


class AddSfxFileDialog(wx.Dialog):
    """Direct file/built-in stem SFX anchoring dialog with DSP inspection and audition."""

    LAYER_OPTIONS: List[Tuple[StemLayer, str]] = [
        (StemLayer.SFX, "Efeitos Pontuais (SFX)"),
        (StemLayer.AMBIENCE, "Ambiência Contínua (Loop na Cena)"),
        (StemLayer.MUSIC, "Música / Trilha (Loop com Auto-Ducking)"),
    ]
    ENTRY_MODES: List[Tuple[str, str]] = [("RIPPLE", "Abrir Espaço (Ripple na timeline)"), ("OVERLAP", "Sobrepor Fala Anterior (Overlap)")]
    DEFAULT_LAYER_GAIN: Dict[StemLayer, float] = {StemLayer.SFX: -2.0, StemLayer.AMBIENCE: -14.0, StemLayer.MUSIC: -8.0}

    def __init__(
        self, parent: Optional[wx.Window], controller: Any, word_id: Optional[str] = None,
        origin_control: Optional[wx.Window] = None, initial_file_path: Optional[str] = None,
        origin_element_id: str = "scene-events-manager-list",
    ) -> None:
        super().__init__(parent, title="Adicionar Efeito Sonoro / Áudio na Cena", size=(640, 440))
        self.ctrl = controller
        self.word_id = word_id or getattr(state.project, "selected_word_id", None)
        self.origin_control, self.origin_element_id = origin_control, origin_element_id
        self.anchored_event: Optional[Dict[str, Any]] = None
        self._last_auto_name: str = ""
        self.builtin_items: List[Dict[str, Any]] = state.sfx_librarian.list_builtin_stems(limit=60)
        self._build_ui()
        if initial_file_path:
            self.txt_path.SetValue(str(initial_file_path))
            self._set_auto_name(Path(str(initial_file_path)).stem)
            self._apply_suggested_layer(str(initial_file_path))
        self._bind_events()
        self.CentreOnParent()
        self._restore_origin_focus = bind_dialog_safe_close(
            self, origin_control=self.origin_control, origin_element_id=self.origin_element_id,
            controller=self.ctrl, origin_panel="SCRIPT",
        )
        self.ctrl.record_focus_change("add-sfx-file-dialog", "SCRIPT")
        self.ctrl.announce(
            "Adicionar Efeito Sonoro ou Áudio. Selecione um arquivo de áudio, ajuste camada e antecedência e pressione Enter para ancorar.",
            assertive=True,
        )
        schedule_safe_focus(self.txt_path, delay_ms=30)

    def _build_ui(self) -> None:
        panel = wx.Panel(self)
        root = wx.BoxSizer(wx.VERTICAL)
        root.Add(wx.StaticText(panel, label="Escolha um arquivo de áudio no disco ou um stem integrado:"), 0, wx.ALL | wx.EXPAND, 8)
        path_row = wx.BoxSizer(wx.HORIZONTAL)
        self.txt_path = wx.TextCtrl(panel, value="")
        self.txt_path.SetName("Caminho do Arquivo de Áudio")
        self.btn_browse = wx.Button(panel, label="&Procurar Arquivo...")
        path_row.Add(wx.StaticText(panel, label="&Arquivo:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        path_row.Add(self.txt_path, 1, wx.EXPAND | wx.RIGHT, 6)
        path_row.Add(self.btn_browse, 0)
        root.Add(path_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        builtin_choices = ["(Usar caminho do arquivo acima)"] + [f"{it['name']} [{it.get('category', 'Efeitos')}]" for it in self.builtin_items]
        self.choice_builtin = wx.Choice(panel, choices=builtin_choices)
        self.choice_builtin.SetName("Atalho para Stems Internos e IA")
        self.choice_builtin.SetSelection(0)
        root.Add(wx.StaticText(panel, label="Ou escolha um efeito &interno / gerado por IA:"), 0, wx.LEFT | wx.RIGHT, 8)
        root.Add(self.choice_builtin, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        row_name = wx.BoxSizer(wx.HORIZONTAL)
        self.txt_name = wx.TextCtrl(panel, value="")
        self.txt_name.SetName("Nome do Evento na Cena (opcional)")
        self.choice_layer = wx.Choice(panel, choices=[lbl for _, lbl in self.LAYER_OPTIONS])
        self.choice_layer.SetName("Camada do Efeito")
        self.choice_layer.SetSelection(0)
        row_name.Add(wx.StaticText(panel, label="&Nome (opcional):"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        row_name.Add(self.txt_name, 1, wx.RIGHT, 8)
        row_name.Add(wx.StaticText(panel, label="&Camada:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        row_name.Add(self.choice_layer, 1)
        root.Add(row_name, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        row_timing = wx.BoxSizer(wx.HORIZONTAL)
        self.spin_offset = wx.SpinCtrl(panel, min=-10000, max=10000, initial=0)
        self.spin_offset.SetName("Antecedência ou Atraso em milissegundos")
        self.choice_mode = wx.Choice(panel, choices=[lbl for _, lbl in self.ENTRY_MODES])
        self.choice_mode.SetName("Modo de Entrada na Timeline")
        self.choice_mode.SetSelection(0)
        row_timing.Add(wx.StaticText(panel, label="Antecedência (&ms):"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        row_timing.Add(self.spin_offset, 0, wx.RIGHT, 10)
        row_timing.Add(wx.StaticText(panel, label="&Entrada:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        row_timing.Add(self.choice_mode, 1)
        root.Add(row_timing, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        self._spatial_presets = list(SpatialPreset)
        self.choice_spatial = wx.Choice(panel, choices=[sp.value for sp in self._spatial_presets])
        self.choice_spatial.SetName("Posição Espacial Inicial")
        self.choice_spatial.SetSelection(0)
        root.Add(wx.StaticText(panel, label="&Posição Espacial:"), 0, wx.LEFT | wx.RIGHT, 8)
        root.Add(self.choice_spatial, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)

        btn_row = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_preview = wx.Button(panel, label="&Ouvir Isolado (P)")
        self.btn_audition = wx.Button(panel, label="Ouvir no &Contexto (A)")
        self.btn_anchor = wx.Button(panel, wx.ID_OK, label="A&ncorar na Cena (Enter)")
        self.btn_cancel = wx.Button(panel, wx.ID_CANCEL, label="Cancelar (Esc)")
        btn_row.Add(self.btn_preview, 0, wx.RIGHT, 6)
        btn_row.Add(self.btn_audition, 0, wx.RIGHT, 6)
        btn_row.AddStretchSpacer()
        btn_row.Add(self.btn_anchor, 0, wx.RIGHT, 6)
        btn_row.Add(self.btn_cancel, 0)
        root.Add(btn_row, 0, wx.ALL | wx.EXPAND, 8)
        panel.SetSizer(root)
        self.SetAffirmativeId(wx.ID_OK)

    def _bind_events(self) -> None:
        self.btn_browse.Bind(wx.EVT_BUTTON, self._on_browse)
        self.choice_builtin.Bind(wx.EVT_CHOICE, self._on_builtin_pick)
        self.btn_preview.Bind(wx.EVT_BUTTON, lambda _e: self._on_preview())
        self.btn_audition.Bind(wx.EVT_BUTTON, lambda _e: self._on_audition())
        self.btn_anchor.Bind(wx.EVT_BUTTON, lambda _e: self._on_anchor())
        self.btn_cancel.Bind(wx.EVT_BUTTON, lambda _e: self._close_with(wx.ID_CANCEL))
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _close_with(self, code: int) -> None:
        if self.IsModal():
            self.EndModal(code)
        else:
            self.SetReturnCode(code)
            self.Hide()
        self._restore_origin_focus()

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, focused, is_repeat = event.GetKeyCode(), self.FindFocus(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_repeat:
                self._close_with(wx.ID_CANCEL)
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.ControlDown() and not event.AltDown():
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not self.btn_anchor):
                event.Skip()
                return
            if not is_repeat:
                self._on_anchor()
            return
        if not isinstance(focused, wx.TextCtrl) and not event.ControlDown() and not event.AltDown():
            if code == ord("P") and not is_repeat:
                self._on_preview(); return
            if code == ord("A") and not is_repeat:
                self._on_audition(); return
        event.Skip()

    def _set_auto_name(self, candidate: str) -> None:
        cur = self.txt_name.GetValue().strip()
        if not cur or cur == self._last_auto_name:
            self.txt_name.SetValue(candidate)
            self._last_auto_name = candidate

    def _apply_suggested_layer(self, file_path: str, hint: str = "") -> None:
        low, dur_s = f"{file_path or ''} {hint or ''}".lower(), 0.0
        try:
            dur_s = float(state.sfx_librarian.inspect_audio_file(file_path).get("duration_ms", 0) or 0) / 1000.0
        except Exception as exc:
            _LOGGER.debug("Falha ao inspecionar duração para sugestão de camada (%s): %s", file_path, exc)
        if any(k in low for k in ("music", "musica", "música", "trilha", "piano", "song")) or dur_s >= 45.0:
            self.choice_layer.SetSelection(2); self.choice_mode.SetSelection(1)
        elif any(k in low for k in ("ambience", "ambiente", "ambiência", "fundo", "rain", "chuva", "wind", "vento")) or dur_s >= 20.0:
            self.choice_layer.SetSelection(1); self.choice_mode.SetSelection(1)
        else:
            self.choice_layer.SetSelection(0); self.choice_mode.SetSelection(0)

    def _on_browse(self, _evt: wx.CommandEvent) -> None:
        with wx.FileDialog(self, "Selecionar Arquivo de Áudio", wildcard=AUDIO_WILDCARD, style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST) as fd:
            if fd.ShowModal() == wx.ID_OK:
                picked = fd.GetPath()
                self.txt_path.SetValue(picked)
                self.choice_builtin.SetSelection(0)
                self._set_auto_name(Path(picked).stem)
                self._apply_suggested_layer(picked)
                self.ctrl.announce(f"Arquivo selecionado: {Path(picked).name}.", assertive=True)
        schedule_safe_focus(self.txt_path)

    def _on_builtin_pick(self, _evt: wx.CommandEvent) -> None:
        idx = self.choice_builtin.GetSelection()
        if idx > 0 and (idx - 1) < len(self.builtin_items):
            item = self.builtin_items[idx - 1]
            self.txt_path.SetValue(item["file_path"])
            self._set_auto_name(item["name"])
            self._apply_suggested_layer(item["file_path"], hint=f"{item.get('name', '')} {item.get('category', '')}")

    def _current_request_kwargs(self) -> Tuple[Optional[str], Optional[str], Optional[str]]:
        raw_path, idx = self.txt_path.GetValue().strip(), self.choice_builtin.GetSelection()
        sfx_id = self.builtin_items[idx - 1]["id"] if idx > 0 and (idx - 1) < len(self.builtin_items) else None
        return (raw_path or None), sfx_id, (self.txt_name.GetValue().strip() or None)

    def _on_preview(self) -> None:
        fpath, sfx_id, cname = self._current_request_kwargs()
        self.ctrl.silence_announcer()
        res = preview_sfx_isolated(SfxPreviewRequest(sfx_id=sfx_id, file_path=fpath, custom_name=cname))
        if not res.get("ok"):
            self.ctrl.announce(res.get("spoken", "Não foi possível reproduzir o arquivo."), assertive=True)

    def _on_audition(self) -> None:
        fpath, sfx_id, cname = self._current_request_kwargs()
        layer = self.LAYER_OPTIONS[max(0, self.choice_layer.GetSelection())][0]
        sp_idx = max(0, self.choice_spatial.GetSelection())
        spatial = self._spatial_presets[sp_idx] if sp_idx < len(self._spatial_presets) else SpatialPreset.CENTER_CLOSE
        self.ctrl.silence_announcer()
        res = audition_sfx_in_place(AnchorSfxRequest(
            sfx_id=sfx_id, file_path=fpath, custom_name=cname, word_id=self.word_id, layer=layer,
            spatial_preset=spatial, gain_db=self.DEFAULT_LAYER_GAIN.get(layer, -2.0),
            offset_ms=int(self.spin_offset.GetValue()), active_panel="SCRIPT",
        ))
        if not res.get("ok"):
            self.ctrl.announce(res.get("spoken", "Falha na audição em contexto."), assertive=True)

    def _on_anchor(self) -> None:
        fpath, sfx_id, cname = self._current_request_kwargs()
        if not fpath and not sfx_id:
            self.ctrl.announce("Informe ou selecione um arquivo de áudio antes de ancorar.", assertive=True)
            schedule_safe_focus(self.txt_path); return
        layer = self.LAYER_OPTIONS[max(0, self.choice_layer.GetSelection())][0]
        mode = self.ENTRY_MODES[max(0, self.choice_mode.GetSelection())][0]
        sp_idx = max(0, self.choice_spatial.GetSelection())
        spatial = self._spatial_presets[sp_idx] if sp_idx < len(self._spatial_presets) else SpatialPreset.CENTER_CLOSE
        res = anchor_sfx(AnchorSfxRequest(
            sfx_id=sfx_id, file_path=fpath, custom_name=cname, word_id=self.word_id, layer=layer,
            spatial_preset=spatial, gain_db=self.DEFAULT_LAYER_GAIN.get(layer, -2.0),
            offset_ms=int(self.spin_offset.GetValue()), entry_mode=mode,
            loop_scene=(layer in (StemLayer.AMBIENCE, StemLayer.MUSIC)), active_panel="SCRIPT",
        ))
        if not res.get("ok"):
            self.ctrl.announce(res.get("spoken", "Falha ao ancorar o efeito sonoro."), assertive=True)
            schedule_safe_focus(self.txt_path); return
        self.anchored_event = res.get("event")
        self.ctrl.announce(res.get("spoken", "Efeito sonoro ancorado na cena."), assertive=True)
        self.ctrl._notify_state_change()
        self._close_with(wx.ID_OK)
