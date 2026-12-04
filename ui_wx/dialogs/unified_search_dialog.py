# Role: controller
"""Diálogo de Busca Unificada no Roteiro Vivo (Ctrl+F)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple
import wx

from ui_wx.dialogs.unified_search_policy import (
    FILTER_OPTIONS,
    _norm,
    build_search_index,
    collect_all_records,
    filter_search_matches,
)
from ui_wx.focus_guard import is_auto_repeat, schedule_safe_focus

if TYPE_CHECKING:
    from ui_wx.controller import StudioController


class UnifiedSearchDialog(wx.Dialog):
    """Diálogo nativo wxPython de busca unificada no Roteiro Vivo (Ctrl+F)."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        on_jump: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_select_speaker: Optional[Callable[[str], None]] = None,
        origin_element_id: str = "script-timeline-focus-zone",
        origin_control: Optional[wx.Window] = None,
        initial_query: str = "",
    ) -> None:
        super().__init__(parent, title="Busca Unificada no Roteiro Vivo (Ctrl+F)", size=(820, 540), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.controller = controller
        self.on_jump = on_jump
        self.on_select_speaker = on_select_speaker
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self.matches: List[Dict[str, Any]] = []
        self.selected_match_idx: int = 0
        self._updating = False
        self._origin_restored = False
        self._last_search_key: Optional[Tuple[str, int]] = None
        self._search_index: List[Dict[str, Any]] = build_search_index(self.controller.project)
        self._build_ui(initial_query=initial_query)
        self.CentreOnParent()
        self.controller.record_telemetry("FOCUS_CHANGE", "UnifiedSearchDialog aberto", active_element_id="search-dialog-query")
        self.controller.announce(
            "Busca no Roteiro Vivo aberta. Digite o termo de busca, use Setas para navegar nas ocorrências e Enter para saltar.",
            assertive=False,
        )
        schedule_safe_focus(self.txt_query)

    def _focus_input(self) -> None:
        schedule_safe_focus(self.txt_query, delay_ms=0)

    def _build_ui(self, initial_query: str = "") -> None:
        root_sizer, top_sizer = wx.BoxSizer(wx.VERTICAL), wx.BoxSizer(wx.HORIZONTAL)
        lbl_query = wx.StaticText(self, label="&Termo de Busca:")
        self.txt_query = wx.TextCtrl(self, value=initial_query)
        self.txt_query.SetName("Campo de Busca no Roteiro")
        lbl_filter = wx.StaticText(self, label="&Filtro:")
        self.choice_filter = wx.Choice(self, choices=FILTER_OPTIONS)
        self.choice_filter.SetName("Filtro por Categoria de Busca"); self.choice_filter.SetSelection(0)
        top_sizer.Add(lbl_query, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        top_sizer.Add(self.txt_query, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
        top_sizer.Add(lbl_filter, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        top_sizer.Add(self.choice_filter, 0, wx.ALIGN_CENTER_VERTICAL)
        root_sizer.Add(top_sizer, 0, wx.EXPAND | wx.ALL, 10)

        self.results_list = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS)
        self.results_list.SetName("Resultados da Busca no Roteiro")
        for col_idx, (col_lbl, col_w) in enumerate([("Cena / Fala", 140), ("Personagem", 160), ("Trecho Encontrado", 360), ("Tipo", 120)]):
            self.results_list.InsertColumn(col_idx, col_lbl, width=col_w)
        root_sizer.Add(self.results_list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_jump = wx.Button(self, wx.ID_OK, label="&Ir para Ocorrência (Enter)"); self.btn_jump.SetDefault()
        self.btn_select_speaker = wx.Button(self, label="&Selecionar Todas as Falas do Personagem (Alt+S)")
        self.btn_close = wx.Button(self, wx.ID_CANCEL, label="&Fechar (Escape)")
        btn_sizer.Add(self.btn_select_speaker, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(self.btn_close, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        btn_sizer.Add(self.btn_jump, 0, wx.ALIGN_CENTER_VERTICAL)
        root_sizer.Add(btn_sizer, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)
        self.SetSizer(root_sizer)

        self.txt_query.Bind(wx.EVT_TEXT, self._on_query_changed)
        self.txt_query.Bind(wx.EVT_KEY_DOWN, self._on_query_key_down)
        self.choice_filter.Bind(wx.EVT_CHOICE, self._on_query_changed)
        self.results_list.Bind(wx.EVT_KEY_DOWN, self._on_results_key_down)
        self.results_list.Bind(wx.EVT_CHAR, lambda e: e.Skip() if e.GetKeyCode() == wx.WXK_TAB else None)
        self.results_list.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_item_selected)
        self.results_list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self._on_item_activated)
        self.btn_jump.Bind(wx.EVT_BUTTON, self._on_jump_click)
        self.btn_select_speaker.Bind(wx.EVT_BUTTON, self._on_select_speaker_click)
        self.btn_close.Bind(wx.EVT_BUTTON, self._on_close_click)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self._on_window_close)
        if initial_query: self._perform_search()

    def _on_query_changed(self, _event: wx.CommandEvent) -> None: self._perform_search()

    def _perform_search(self) -> None:
        query = self.txt_query.GetValue().strip()
        norm_q, filter_idx = _norm(query), self.choice_filter.GetSelection()
        search_key = (norm_q, filter_idx)
        if search_key == self._last_search_key: return
        self._last_search_key = search_key
        self.matches.clear()
        if not norm_q:
            self.results_list.DeleteAllItems(); return
        self.matches.extend(filter_search_matches(self._search_index, norm_q, filter_idx))

        self.results_list.Freeze(); self._updating = True
        try:
            self.results_list.DeleteAllItems()
            for idx, m in enumerate(self.matches):
                row = self.results_list.InsertItem(idx, f"{m['scene_title']}")
                self.results_list.SetItem(row, 1, m["speaker"]); self.results_list.SetItem(row, 2, m["snippet"]); self.results_list.SetItem(row, 3, m["match_type"])
            if self.matches:
                self.selected_match_idx = 0; self.results_list.Select(0); self.results_list.Focus(0)
        finally:
            self._updating = False; self.results_list.Thaw()

        if self.matches:
            self.controller.announce(f"{len(self.matches)} ocorrência(s) encontrada(s). Pressione Enter para saltar ou Setas para navegar.", assertive=False)
        else:
            self.controller.announce(f"Nenhuma ocorrência encontrada para '{query}'.", assertive=False)

    def _move_match_selection(self, delta: int) -> None:
        if not self.matches:
            self.controller.announce("Nenhuma ocorrência encontrada.", assertive=True); return
        n = len(self.matches)
        self.selected_match_idx = (self.selected_match_idx + delta) % n
        self._updating = True
        try:
            self.results_list.Select(self.selected_match_idx); self.results_list.Focus(self.selected_match_idx)
        finally:
            self._updating = False
        m = self.matches[self.selected_match_idx]
        self.controller.announce(f"{self.selected_match_idx + 1} de {n}: {m['scene_title']}, {m['speaker']}: {m['snippet']} ({m['match_type']}).", assertive=True)

    def _on_query_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code in (wx.WXK_DOWN, wx.WXK_UP) and not event.ControlDown() and not event.AltDown():
            self._move_match_selection(1 if code == wx.WXK_DOWN else -1); return
        event.Skip()

    def _on_results_key_down(self, event: wx.KeyEvent) -> None:
        code = event.GetKeyCode()
        if code in (wx.WXK_DOWN, wx.WXK_UP) and not event.ControlDown() and not event.AltDown():
            self._move_match_selection(1 if code == wx.WXK_DOWN else -1); return
        event.Skip()

    def _on_item_selected(self, event: wx.ListEvent) -> None:
        if self._updating: event.Skip(); return
        idx = event.GetIndex()
        if 0 <= idx < len(self.matches):
            self.selected_match_idx = idx; m = self.matches[idx]
            self.controller.announce(f"{idx + 1} de {len(self.matches)}: {m['scene_title']}, {m['speaker']}: {m['snippet']} ({m['match_type']}).", assertive=True)
        event.Skip()

    def _on_item_activated(self, _event: wx.ListEvent) -> None: self._do_jump()

    @property
    def filtered_matches(self) -> List[Dict[str, Any]]: return self.matches
    @property
    def txt_search(self) -> wx.TextCtrl: return self.txt_query
    @property
    def list_results(self) -> wx.ListCtrl: return self.results_list
    @property
    def all_records(self) -> List[Dict[str, Any]]: return collect_all_records(self.controller.project)

    def _on_jump_click(self, _event: Optional[Any] = None) -> None: self._do_jump()

    def _do_jump(self) -> None:
        if not self.matches:
            self.controller.announce("Nenhuma ocorrência selecionada."); return
        idx = max(0, min(len(self.matches) - 1, self.selected_match_idx))
        if self.on_jump: self.on_jump(self.matches[idx])
        self._restore_origin_focus()
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()

    def _on_select_speaker_click(self, _event: Optional[Any] = None) -> None:
        speaker = ""
        if self.matches and 0 <= self.selected_match_idx < len(self.matches):
            speaker = self.matches[self.selected_match_idx]["speaker"]
        elif self.txt_query.GetValue().strip():
            speaker = self.txt_query.GetValue().strip()
        if not speaker:
            self.controller.announce("Nenhum personagem selecionado para selecionar em lote."); return
        if self.on_select_speaker: self.on_select_speaker(speaker)
        self._restore_origin_focus()
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()

    def _on_close_click(self, _event: Optional[Any] = None) -> None:
        self.controller.announce("Busca fechada."); self._restore_origin_focus()
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()

    def _on_window_close(self, event: wx.CloseEvent) -> None: self._restore_origin_focus(); event.Skip()

    def _restore_origin_focus(self) -> None:
        if getattr(self, "_origin_restored", False): return
        self._origin_restored = True
        self.controller.record_focus_change(self.origin_element_id)
        schedule_safe_focus(self.origin_control)

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        code, alt, ctrl, is_repeat = event.GetKeyCode(), event.AltDown(), event.ControlDown(), is_auto_repeat(event)
        if code == wx.WXK_ESCAPE:
            if not is_repeat: self._on_close_click(event)
            return
        if code == ord("S") and alt and not ctrl:
            if not is_repeat: self._on_select_speaker_click(event)
            return
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not ctrl and not alt:
            focused = wx.Window.FindFocus()
            if isinstance(focused, wx.Choice) or (isinstance(focused, wx.Button) and focused is not getattr(self, "btn_jump", None)):
                event.Skip(); return
            if not is_repeat: self._do_jump()
            return
        event.Skip()
