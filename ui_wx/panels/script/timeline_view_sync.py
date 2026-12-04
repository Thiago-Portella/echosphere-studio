# Role: controller
"""Sincronização da visualização do Roteiro Vivo, lista de falas e prévia agendada."""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional
import wx

from ui_wx.controller import StudioController
from ui_wx.focus_guard import safe_focus
from ui_wx.panels.script.waveform_canvas import WaveformCanvas
from ui_wx.script_text import extract_audio_tags, format_seconds, strip_audio_tags

_LOGGER = logging.getLogger(__name__)


class ScriptTimelineViewMixin:
    """Mixin de construção da lista, sincronização de projeto e atualização da tela."""

    controller: StudioController
    scene_idx: int
    line_idx: int
    word_idx: int
    marker_idx: int
    spatial_idx: int
    last_voice_by_speaker: Dict[str, str]
    selection: Optional[Dict[str, Any]]
    pending_anchor: Optional[Dict[str, str]]
    _suppress_list_select_event: bool
    cached_search_matches: List[Dict[str, Any]]
    cached_search_idx: int
    _preview_timer: Optional[wx.CallLater]

    def _init_timeline_state(self, controller: StudioController) -> None:
        self.controller = controller
        self.scene_idx = 0
        self.line_idx = 0
        self.word_idx = 0
        self.marker_idx = -1
        self.spatial_idx = 0
        self.last_voice_by_speaker = {}
        self.selection = None
        self.pending_anchor = None
        self._suppress_list_select_event = False
        self.cached_search_matches = []
        self.cached_search_idx = 0
        self._preview_timer = None
        self._build_ui()
        self.sync_from_project()

    def _build_ui(self) -> None:
        sizer = wx.BoxSizer(wx.VERTICAL)
        self.lbl_scene_banner = wx.StaticText(
            self,
            label="Cena 1 — Roteiro Vivo (Setas Cima/Baixo=Falas, Esq/Dir=Palavras, G=Gerar Voz, V=Catálogo, F=Editar, H=Detalhes)",
        )
        font = self.lbl_scene_banner.GetFont()
        font.MakeBold()
        self.lbl_scene_banner.SetFont(font)
        sizer.Add(self.lbl_scene_banner, 0, wx.ALL | wx.EXPAND, 8)
        self.list_ctrl = wx.ListCtrl(
            self,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
            name="Roteiro Vivo — Lista de Falas",
        )
        cols = [("#", 48), ("Cena", 150), ("Personagem", 130), ("Texto da Fala", 390), ("Tags", 110), ("Voz Escalada", 140), ("Volume", 75), ("Tempo", 95)]
        for idx, (title, width) in enumerate(cols):
            self.list_ctrl.InsertColumn(idx, title, width=width)
        sizer.Add(self.list_ctrl, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)
        self.lbl_word_strip = wx.StaticText(self, label="Palavra atual: —")
        sizer.Add(self.lbl_word_strip, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 6)
        self.waveform = WaveformCanvas(self, self.controller, on_word_clicked=self._on_waveform_word_clicked)
        sizer.Add(self.waveform, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)
        self.SetSizer(sizer)
        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.list_ctrl.Bind(wx.EVT_CHAR, self._on_char_block_typeahead)
        self.list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        self.list_ctrl.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_mouse_item_selected)

    def focus_main_control(self) -> None:
        self.controller.record_focus_change("script-timeline-focus-zone", "SCRIPT")
        safe_focus(self.list_ctrl)

    def _on_char_block_typeahead(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if 32 <= code <= 126 and not event.ControlDown() and not event.AltDown():
            return
        event.Skip()

    def _on_waveform_word_clicked(self, w_idx: int) -> None:
        cur_line, cur_scene = self.current_line, self.current_scene
        if not cur_line or not cur_scene or not (0 <= w_idx < len(cur_line.words)):
            return
        self.move_to_word(w_idx)
        w = cur_line.words[w_idx]
        self.controller.announce(f'Cursor movido pela tela: {cur_line.speaker}, palavra "{w.text}".')
        self.focus_main_control()

    def _on_mouse_item_selected(self, event: wx.ListEvent) -> None:
        if self._suppress_list_select_event:
            return
        g_idx = event.GetIndex()
        flat = self.controller.get_flat_lines()
        if 0 <= g_idx < len(flat) and g_idx != self.current_global_idx:
            self.move_to_global(g_idx)
            f = flat[g_idx]
            self.controller.announce(f"Cursor movido pela tela: {self.line_announcement(f['line'], f['l_idx'], len(f['scene'].lines), f['scene'])}")
            self.focus_main_control()

    @property
    def all_scenes(self) -> List[Any]:
        return self.controller.get_all_scenes()

    @property
    def flat_lines(self) -> List[Dict[str, Any]]:
        return self.controller.get_flat_lines()

    @property
    def current_scene(self) -> Optional[Any]:
        scenes = self.all_scenes
        return scenes[min(len(scenes) - 1, max(0, self.scene_idx))] if scenes else None

    @property
    def current_line(self) -> Optional[Any]:
        sc = self.current_scene
        return sc.lines[min(len(sc.lines) - 1, max(0, self.line_idx))] if (sc and sc.lines) else None

    @property
    def current_word(self) -> Optional[Any]:
        ln = self.current_line
        return ln.words[min(len(ln.words) - 1, max(0, self.word_idx))] if (ln and ln.words) else None

    @property
    def current_global_idx(self) -> int:
        ln = self.current_line
        return self.global_index_of(ln.id) if ln else -1

    def sync_from_project(self) -> None:
        proj, scenes, flat = self.controller.project, self.all_scenes, self.flat_lines
        sc_idx = next((i for i, s in enumerate(scenes) if s.id == proj.selected_scene_id), 0)
        ln_idx = next((i for i, l in enumerate(scenes[sc_idx].lines) if l.id == proj.selected_line_id), -1) if 0 <= sc_idx < len(scenes) else -1
        if ln_idx < 0:
            found = next((f for f in flat if f["line"].id == proj.selected_line_id), None)
            sc_idx, ln_idx = (found["s_idx"], found["l_idx"]) if found else (sc_idx, 0)
        self.scene_idx, self.line_idx = max(0, sc_idx), max(0, ln_idx)
        ln = self.current_line
        self.word_idx = max(0, next((i for i, w in enumerate(ln.words) if w.id == proj.selected_word_id), 0)) if (ln and ln.words) else 0
        self._refresh_ui()

    def _set_list_cell_if_changed(self, row: int, col: int, text: str) -> None:
        if self.list_ctrl.GetItemText(row, col) != text:
            self.list_ctrl.SetItem(row, col, text)

    def _refresh_ui(self) -> None:
        flat, cur_g = self.flat_lines, self.current_global_idx
        self._suppress_list_select_event = True
        self.list_ctrl.Freeze()
        try:
            if self.list_ctrl.GetItemCount() != len(flat):
                self.list_ctrl.DeleteAllItems()
                for idx in range(len(flat)):
                    self.list_ctrl.InsertItem(idx, str(idx + 1))
            for idx, f in enumerate(flat):
                ln, sc = f["line"], f["scene"]
                tags = ", ".join(extract_audio_tags(ln.text))
                gain_db = float(getattr(ln, "gain_db", 0.0) or 0.0)
                vals = [
                    f"{f['l_idx'] + 1}/{len(sc.lines)}", sc.title, ln.speaker,
                    strip_audio_tags(ln.text) or "(fala vazia)", tags or "—",
                    self.get_speaker_cast_label(ln.speaker), f"{gain_db:+.1f} dB",
                    f"{format_seconds(ln.start_ms)}–{format_seconds(ln.end_ms)}",
                ]
                for col, text in enumerate(vals):
                    self._set_list_cell_if_changed(idx, col, text)
            if 0 <= cur_g < len(flat):
                self.list_ctrl.SetItemState(cur_g, wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED, wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED)
                self.list_ctrl.EnsureVisible(cur_g)
        finally:
            self.list_ctrl.Thaw()
            self._suppress_list_select_event = False
        self._refresh_word_banner_and_strip()

    def _refresh_word_banner_and_strip(self) -> None:
        sc, ln, w = self.current_scene, self.current_line, self.current_word
        res_sel = self.resolve_selection(self.selection)
        sel_txt = f" | Seleção ativa: {self.describe_selection(res_sel)}" if res_sel else ""
        if sc and ln:
            self.lbl_scene_banner.SetLabel(f"{sc.title} (Ambiente: {sc.environment_preset}) · Fala {self.line_idx + 1} de {len(sc.lines)} · {ln.speaker}{sel_txt}")
            words_preview = " ".join(f"[{tok.text.upper()}]" if (w and tok.id == w.id) else tok.text for tok in (ln.words or []))
            self.lbl_word_strip.SetLabel(f'Palavra selecionada ({self.word_idx + 1}/{len(ln.words)}): "{w.text if w else ""}"  —  {words_preview}')
        self.waveform.Refresh()

    def _schedule_debounced_preview(self, cb: Callable[[], Any]) -> None:
        app = wx.GetApp()
        if app is None or not app.IsMainLoopRunning():
            cb()
            return
        if self._preview_timer is not None:
            try:
                self._preview_timer.Stop()
            except Exception as exc:
                _LOGGER.debug("Falha ao interromper temporizador de prévia: %s", exc)
        self._preview_timer = wx.CallLater(50, cb)
