# Role: controller
"""Construção de UI, atualização da tabela, filtro e navegação de teclado de eventos da cena."""

from __future__ import annotations

import sys
from typing import Any, List, Optional

import wx

from backend.models.project import AnchoredEvent
from ui_wx.clipboard_sfx_helper import handle_scene_events_copy, handle_scene_events_paste
from ui_wx.dialogs.scene_events.event_format_policy import _norm, event_matches_query, format_event_row_cells
from ui_wx.focus_guard import is_auto_repeat, schedule_safe_focus

_EVENT_COLUMNS = (
    ("#", 40), ("Efeito Sonoro", 210), ("Camada (L)", 95), ("Palavra Âncora", 155),
    ("Volume", 85), ("Pan", 80), ("Antecedência (O)", 110), ("Modo (M)", 95), ("Estado", 70),
)
_NO_REPEAT_KEYS = (
    wx.WXK_CONTROL, wx.WXK_SHIFT, wx.WXK_ALT, wx.WXK_DELETE, wx.WXK_SPACE,
    wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, wx.WXK_INSERT, wx.WXK_F2,
    ord("M"), ord("R"), ord("A"), ord("G"), ord("V"), ord("E"), ord("T"), ord("H"), ord("C"),
)


def _facade_attr(name: str, fallback: Any) -> Any:
    facade = sys.modules.get("ui_wx.dialogs.scene_events_dialog")
    return getattr(facade, name, fallback) if facade is not None else fallback


def build_events_dialog_ui(dlg: Any) -> None:
    root = wx.BoxSizer(wx.VERTICAL)
    dlg.lbl_header = wx.StaticText(dlg, label="Efeitos Sonoros, Ambiências e Trilhas Ancorados na Cena")
    root.Add(dlg.lbl_header, 0, wx.ALL | wx.EXPAND, 8)
    filter_row = wx.BoxSizer(wx.HORIZONTAL)
    lbl_search = wx.StaticText(dlg, label="&Filtrar efeitos (Ctrl+F):")
    dlg.txt_filter = wx.TextCtrl(dlg)
    dlg.txt_filter.SetName("Filtrar efeitos sonoros da cena")
    dlg.txt_filter.Bind(wx.EVT_TEXT, dlg._on_filter_text)
    dlg.txt_filter.Bind(wx.EVT_KEY_DOWN, dlg._on_filter_key_down)
    filter_row.Add(lbl_search, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
    filter_row.Add(dlg.txt_filter, 1, wx.EXPAND)
    root.Add(filter_row, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 8)
    dlg.list_ctrl = wx.ListCtrl(dlg, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS)
    dlg.list_ctrl.SetName("Lista de Efeitos Sonoros Ancorados na Cena")
    for ci, (col_t, col_w) in enumerate(_EVENT_COLUMNS):
        dlg.list_ctrl.InsertColumn(ci, col_t, width=col_w)
    dlg.list_ctrl.Bind(wx.EVT_KEY_DOWN, dlg._on_list_key_down)
    dlg.list_ctrl.Bind(wx.EVT_CHAR, dlg._on_list_char)
    dlg.list_ctrl.Bind(wx.EVT_CONTEXT_MENU, dlg._on_context_menu)
    root.Add(dlg.list_ctrl, 1, wx.ALL | wx.EXPAND, 8)
    btn_row = wx.BoxSizer(wx.HORIZONTAL)
    dlg.btn_add = wx.Button(dlg, wx.ID_ANY, "&Adicionar Arquivo... (A)")
    dlg.btn_gen = wx.Button(dlg, wx.ID_ANY, "&Gerar SFX IA... (G)")
    dlg.btn_vst = wx.Button(dlg, wx.ID_ANY, "Plugins &VST (V)")
    dlg.btn_jump = wx.Button(dlg, wx.ID_OK, "Ir para &Palavra (Enter)")
    dlg.btn_preview = wx.Button(dlg, wx.ID_ANY, "Ouvir no &Contexto (P)")
    dlg.btn_mute = wx.Button(dlg, wx.ID_ANY, "Ativar/&Mutar (Espaço)")
    dlg.btn_mode = wx.Button(dlg, wx.ID_ANY, "Alternar &Ripple/Sobrepor (M)")
    dlg.btn_delete = wx.Button(dlg, wx.ID_ANY, "&Remover Efeito (Del)")
    dlg.btn_close = wx.Button(dlg, wx.ID_CANCEL, "&Fechar (Esc)")
    for btn, fn in (
        (dlg.btn_add, dlg._open_add_file_dialog), (dlg.btn_gen, dlg._open_generate_sfx_dialog),
        (dlg.btn_vst, dlg._open_vst_for_selected), (dlg.btn_jump, dlg._jump_to_selected_and_close),
        (dlg.btn_preview, dlg._preview_selected), (dlg.btn_mute, dlg._toggle_mute_selected),
        (dlg.btn_mode, dlg._toggle_entry_mode_selected), (dlg.btn_delete, dlg._delete_selected),
        (dlg.btn_close, dlg._close_cancel),
    ):
        btn.Bind(wx.EVT_BUTTON, lambda _e, cb=fn: cb())
        btn_row.Add(btn, 0, wx.RIGHT, 4)
    root.Add(btn_row, 0, wx.ALL | wx.ALIGN_RIGHT, 8)
    dlg.SetSizer(root)
    dlg.Bind(wx.EVT_CHAR_HOOK, dlg._on_char_hook)
    dlg.Bind(wx.EVT_CLOSE, dlg._on_window_close)


def refresh_events_list(dlg: Any, preserve_event_id: Optional[str] = None) -> None:
    scene = dlg._find_scene()
    all_events = list(getattr(scene, "scene_events", []) or []) if scene else []
    q = _norm(dlg.txt_filter.GetValue() if hasattr(dlg, "txt_filter") else "")
    if q:
        filtered: List[AnchoredEvent] = []
        for ev in all_events:
            _, _, spk, w_txt = dlg._resolve_event_anchor_info(ev)
            if event_matches_query(ev, spk, w_txt, q):
                filtered.append(ev)
        dlg.filtered_events = filtered
    else:
        dlg.filtered_events = all_events
    target_id = preserve_event_id or dlg.selected_event_id
    dlg.list_ctrl.Freeze()
    try:
        new_sel = 0
        reuse = dlg.list_ctrl.GetItemCount() == len(dlg.filtered_events)
        if not reuse:
            dlg.list_ctrl.DeleteAllItems()
        for idx, ev in enumerate(dlg.filtered_events):
            _, _, spk, w_txt = dlg._resolve_event_anchor_info(ev)
            row = idx if reuse else dlg.list_ctrl.InsertItem(idx, str(idx + 1))
            for col_i, col_val in enumerate(format_event_row_cells(idx, ev, spk, w_txt)):
                if reuse or col_i > 0:
                    dlg.list_ctrl.SetItem(row, col_i, col_val)
            if target_id and ev.id == target_id:
                new_sel = idx
        if dlg.filtered_events:
            dlg.selected_index = max(0, min(new_sel, len(dlg.filtered_events) - 1))
            dlg.selected_event_id = dlg.filtered_events[dlg.selected_index].id
            dlg.list_ctrl.Select(dlg.selected_index)
            dlg.list_ctrl.Focus(dlg.selected_index)
        else:
            dlg.selected_index, dlg.selected_event_id = 0, None
    finally:
        dlg.list_ctrl.Thaw()
    sc_title = scene.title if scene else "Cena"
    dlg.lbl_header.SetLabel(f"{sc_title} — {len(dlg.filtered_events)} efeito(s) [Espaço=Mutar | R=Loop | Ctrl+C/V=Copiar/Colar | T=Término | L=Camada | P=Ouvir | Del=Remover]")


def on_filter_text(dlg: Any, _event: wx.CommandEvent) -> None:
    dlg.refresh_events()
    if dlg.filtered_events:
        dlg.ctrl.announce(dlg.format_event_speech(dlg.filtered_events[0], 0), assertive=False)
    else:
        dlg.ctrl.announce("Nenhum efeito ancorado corresponde ao filtro.", assertive=False)


def on_filter_key_down(dlg: Any, event: wx.KeyEvent) -> None:
    code, alt = event.GetKeyCode(), event.AltDown()
    if not alt and code in (wx.WXK_DOWN, wx.WXK_UP):
        _facade_attr("schedule_safe_focus", schedule_safe_focus)(dlg.list_ctrl, delay_ms=0)
        dlg._move_selection(1 if code == wx.WXK_DOWN else -1)
        return
    if not alt and code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
        dlg._jump_to_selected_and_close(); return
    event.Skip()


def on_events_char_hook(dlg: Any, event: wx.KeyEvent) -> None:
    code, ctrl, shift, is_rep = event.GetKeyCode(), event.ControlDown(), event.ShiftDown(), is_auto_repeat(event)
    if code == wx.WXK_ESCAPE:
        if not is_rep:
            dlg._close_cancel()
        return
    if ctrl and not shift and code == ord("F"):
        if not is_rep:
            _facade_attr("schedule_safe_focus", schedule_safe_focus)(dlg.txt_filter, delay_ms=0, select_all=True)
            dlg.ctrl.announce("Filtrar eventos da cena.", assertive=True)
        return
    if ctrl and not shift and code == ord("Z"):
        if not is_rep:
            res = dlg.ctrl.undo(); dlg.refresh_events()
            if not res.get("spoken"):
                dlg.ctrl.announce("Desfeito.", assertive=True)
        return
    if (ctrl and not shift and code == ord("Y")) or (ctrl and shift and code == ord("Z")):
        if not is_rep:
            res = dlg.ctrl.redo(); dlg.refresh_events()
            if not res.get("spoken"):
                dlg.ctrl.announce("Refeito.", assertive=True)
        return
    event.Skip()


def move_selection(dlg: Any, step: int) -> None:
    if not dlg.filtered_events:
        dlg.ctrl.announce("Nenhum efeito ancorado nesta cena.", assertive=True)
        return
    dlg.selected_index = (dlg.selected_index + step) % len(dlg.filtered_events)
    ev = dlg.filtered_events[dlg.selected_index]
    dlg.selected_event_id = ev.id
    dlg.list_ctrl.Select(dlg.selected_index)
    dlg.list_ctrl.Focus(dlg.selected_index)
    dlg.ctrl.announce(dlg.format_event_speech(ev, dlg.selected_index), assertive=True)


def on_list_key_down(dlg: Any, event: wx.KeyEvent) -> None:
    code = event.GetKeyCode()
    if is_auto_repeat(event) and code in _NO_REPEAT_KEYS:
        return
    ctrl, shift, alt = event.ControlDown(), event.ShiftDown(), event.AltDown()
    if code == wx.WXK_DOWN and not ctrl and not alt: dlg._move_selection(1); return
    if code == wx.WXK_UP and not ctrl and not alt: dlg._move_selection(-1); return
    if code == wx.WXK_HOME and not ctrl and not alt:
        if dlg.filtered_events: dlg.selected_index = 0; dlg._move_selection(0)
        return
    if code == wx.WXK_END and not ctrl and not alt:
        if dlg.filtered_events: dlg.selected_index = len(dlg.filtered_events) - 1; dlg._move_selection(0)
        return
    if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not ctrl and not alt: dlg._jump_to_selected_and_close(); return
    if code == wx.WXK_SPACE and ctrl and not alt: dlg._toggle_context_playback_selected(); return
    if code == wx.WXK_SPACE and not ctrl and not alt: dlg._toggle_mute_selected(); return
    if code in (wx.WXK_LEFT, ord("[")) and not ctrl and not alt: dlg._adjust_gain_selected(-3.0 if shift else -1.0); return
    if code in (wx.WXK_RIGHT, ord("]")) and not ctrl and not alt: dlg._adjust_gain_selected(3.0 if shift else 1.0); return
    if alt and not ctrl and code in (wx.WXK_LEFT, wx.WXK_RIGHT):
        dlg._nudge_offset_ms_selected((10 if shift else 50) * (1 if code == wx.WXK_RIGHT else -1)); return
    if (code == ord("E") or code == wx.WXK_F2) and not ctrl and not alt and not shift: dlg._open_surgical_editor_selected(); return
    if code in (ord(","), ord("<")) and not ctrl and not alt: dlg._adjust_pan_selected(-0.1, is_end=shift); return
    if code in (ord("."), ord(">")) and not ctrl and not alt: dlg._adjust_pan_selected(0.1, is_end=shift); return
    if code == ord("O") and not alt: dlg._open_offset_dropdown() if ctrl else dlg._cycle_offset_selected(-1 if shift else 1); return
    if code == ord("M") and not alt: dlg._open_entry_mode_dropdown() if ctrl else dlg._toggle_entry_mode_selected(); return
    if code == ord("L") and not alt: dlg._open_layer_dropdown() if ctrl else dlg._cycle_layer_selected(-1 if shift else 1); return
    if code == ord("I") and not alt: dlg._open_fade_in_dropdown() if ctrl else dlg._cycle_fade_in_selected(-1 if shift else 1); return
    if code == ord("F"):
        if ctrl and not shift:
            _facade_attr("schedule_safe_focus", schedule_safe_focus)(dlg.txt_filter, delay_ms=0, select_all=True)
            dlg.ctrl.announce("Filtrar eventos da cena.", assertive=True); return
        if ctrl and shift: dlg._open_fade_out_dropdown(); return
        if not ctrl and not alt: dlg._cycle_fade_out_selected(-1 if shift else 1); return
    if code == ord("C") and ctrl and not alt: _facade_attr("handle_scene_events_copy", handle_scene_events_copy)(dlg); return
    if code == ord("V") and ctrl and not alt: _facade_attr("handle_scene_events_paste", handle_scene_events_paste)(dlg); return
    if code == ord("R") and not ctrl and not alt: dlg._toggle_loop_selected(); return
    if code == ord("T") and not alt: dlg._open_exit_point_dropdown(); return
    if code in (ord("A"), wx.WXK_INSERT) and not ctrl and not alt: dlg._open_add_file_dialog(); return
    if code == ord("G") and not ctrl and not alt: dlg._open_generate_sfx_dialog(); return
    if code == ord("V") and not ctrl and not alt: dlg._open_vst_for_selected(); return
    if code == ord("P") and not ctrl and not alt: dlg._preview_selected(); return
    if code == ord("H") and not ctrl and not alt:
        ev_det = dlg._current_event()
        if ev_det: dlg.ctrl.announce(dlg.format_event_details_speech(ev_det, dlg.selected_index), assertive=True)
        return
    if code == wx.WXK_DELETE and not alt: dlg._delete_selected(); return
    event.Skip()
