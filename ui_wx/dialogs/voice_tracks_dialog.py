# Role: controller
"""Diálogo Nativo de Gerenciamento de Faixas e Takes da Fala (`Shift+L` / `Alt+T`).
Atalhos: Setas (navega), Espaço (muta), Enter (principal), M (modo), Esq/Dir ou [/] (volume),
,/. (pan com pré-escuta), E/Shift+E (espalhar estéreo), V (Rack VST), Delete (exclui), P (solo), Esc (fecha).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional
import wx

from ui_wx.controller import StudioController
from ui_wx.dialogs.voice_tracks_actions import VoiceTracksActionsMixin
from ui_wx.dialogs.voice_tracks_formatting import (
    MAX_GAIN_DB,
    MIN_GAIN_DB,
    _format_pan_short,
    compute_track_gain_db,
    extract_line_tracks,
    format_source_type,
    format_track_details_text,
    format_track_row_cells,
    format_track_short_text,
)
from ui_wx.focus_guard import allow_tab_in_char, is_auto_repeat, schedule_safe_focus
from ui_wx.script_text import clean_voice_track_label, format_speaker_group_short


class VoiceTracksDialog(VoiceTracksActionsMixin, wx.Dialog):
    """Gerenciador de Faixas e Takes de Voz da Fala (`Shift+L` / `Alt+T`)."""

    def __init__(
        self,
        parent: wx.Window,
        controller: StudioController,
        line_id: str,
        selected_line_ids: Optional[List[str]] = None,
        origin_element_id: str = "script-timeline-focus-zone",
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(parent, title="Gerenciador de Faixas e Takes da Fala (Shift+L)", size=(780, 460), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.controller = controller
        self.line_id = line_id
        self.selected_line_ids = selected_line_ids or []
        self.origin_element_id = origin_element_id
        self.origin_control = origin_control
        self.origin_panel: str = getattr(controller, "active_panel", "SCRIPT") or "SCRIPT"
        self._closed_handled: bool = False
        self.selected_idx: int = 0
        self._optimistic_gains: Dict[str, float] = {}
        self.open_vst_for_track_target_id: Optional[str] = None
        self._build_ui()
        self._refresh_tracks_list()
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        is_exclusive = (getattr(line, "take_mode", "SIMULTANEOUS") if line else "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE")
        self.controller.record_focus_change("voice-tracks-listbox", "SCRIPT")
        if tracks:
            spk_short = format_speaker_group_short(line) if line else "Personagem"
            mode_short = "Take Exclusivo" if is_exclusive else "Camadas"
            self.controller.announce(
                f"Faixas de voz de {spk_short} ({len(tracks)} faixas, {mode_short}). "
                f"{self._format_track_short(0, tracks, line)}"
            )
        else:
            self.controller.announce("Nenhuma faixa de áudio encontrada para esta fala.")
        schedule_safe_focus(self.list_ctrl)

    def _get_current_line(self) -> Optional[Any]:
        info = self.controller.find_line_info(self.line_id)
        return info["line"] if info else None

    def _get_tracks(self, line: Optional[Any]) -> List[Dict[str, Any]]:
        return extract_line_tracks(line)

    def _get_track_gain_db(self, trk: Dict[str, Any]) -> float:
        return compute_track_gain_db(trk, self._optimistic_gains)

    def _build_ui(self) -> None:
        sizer = wx.BoxSizer(wx.VERTICAL)
        self.lbl_header = wx.StaticText(
            self,
            label="Faixas de Voz e Takes da Fala (Espaço=Ativar/Mutar, Enter=Principal, M=Modo, Esq/Dir=Volume, P=Solo):",
        )
        sizer.Add(self.lbl_header, 0, wx.ALL | wx.EXPAND, 10)

        self.list_ctrl = wx.ListCtrl(
            self,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
            name="Faixas de Voz da Fala",
        )
        columns = [("#", 42), ("Faixa / Personagem", 210), ("Fonte", 130), ("Papel", 120), ("Estado", 90), ("Volume (dB)", 90), ("Pan", 80)]
        for col_idx, (title, width) in enumerate(columns):
            self.list_ctrl.InsertColumn(col_idx, title, width=width)
        sizer.Add(self.list_ctrl, 1, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        btn_sizer = wx.BoxSizer(wx.HORIZONTAL)
        self.btn_toggle = wx.Button(self, label="&Ativar/Mutar (Espaço)")
        self.btn_primary = wx.Button(self, label="&Principal (Enter)")
        self.btn_mode = wx.Button(self, label="Alternar &Modo (M)")
        self.btn_spread = wx.Button(self, label="&Espalhar Estéreo (E)")
        self.btn_vst = wx.Button(self, label="Rack &VST da Faixa (V)")
        self.btn_solo = wx.Button(self, label="Preview &Solo (P)")
        self.btn_delete = wx.Button(self, label="E&xcluir Faixa (Delete)")
        self.btn_close = wx.Button(self, wx.ID_CANCEL, label="&Fechar (Escape)")
        for btn in (self.btn_toggle, self.btn_primary, self.btn_mode, self.btn_spread, self.btn_vst, self.btn_solo, self.btn_delete):
            btn_sizer.Add(btn, 0, wx.RIGHT, 6)
        btn_sizer.AddStretchSpacer(1)
        btn_sizer.Add(self.btn_close, 0)
        sizer.Add(btn_sizer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, 10)

        self.SetSizer(sizer)
        self.CentreOnParent()
        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.list_ctrl.Bind(wx.EVT_CHAR, allow_tab_in_char)
        self.list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        self.btn_toggle.Bind(wx.EVT_BUTTON, lambda _e: self.action_toggle_track())
        self.btn_primary.Bind(wx.EVT_BUTTON, lambda _e: self.action_set_primary())
        self.btn_mode.Bind(wx.EVT_BUTTON, lambda _e: self.action_toggle_mode())
        self.btn_spread.Bind(wx.EVT_BUTTON, lambda _e: self.action_spread_stereo(False))
        self.btn_vst.Bind(wx.EVT_BUTTON, lambda _e: self.action_open_track_vst())
        self.btn_solo.Bind(wx.EVT_BUTTON, lambda _e: self.action_preview_solo())
        self.btn_delete.Bind(wx.EVT_BUTTON, lambda _e: self.action_delete_track())
        self.btn_close.Bind(wx.EVT_BUTTON, lambda _e: self._close_dialog())
        self.Bind(wx.EVT_CLOSE, self._on_window_close)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _refresh_tracks_list(self) -> None:
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        is_exclusive = (getattr(line, "take_mode", "SIMULTANEOUS") if line else "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE")
        active_track_id = getattr(line, "active_track_id", None) if line else None

        self.list_ctrl.Freeze()
        try:
            same_count = self.list_ctrl.GetItemCount() == len(tracks)
            if not same_count:
                self.list_ctrl.DeleteAllItems()
            for idx, trk in enumerate(tracks):
                cells = format_track_row_cells(idx, trk, self._get_track_gain_db(trk), is_exclusive, active_track_id)
                row = idx if same_count else self.list_ctrl.InsertItem(idx, cells[0])
                if same_count:
                    self.list_ctrl.SetItem(row, 0, cells[0])
                for col_i in range(1, 7):
                    self.list_ctrl.SetItem(row, col_i, cells[col_i])
            if tracks:
                self.selected_idx = max(0, min(len(tracks) - 1, self.selected_idx))
                self.list_ctrl.SetItemState(self.selected_idx, wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED, wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED)
                self.list_ctrl.EnsureVisible(self.selected_idx)
        finally:
            self.list_ctrl.Thaw()

    def _format_track_short(self, idx: int, tracks: List[Dict[str, Any]], line: Optional[Any]) -> str:
        trk = tracks[idx]
        is_exclusive = (getattr(line, "take_mode", "SIMULTANEOUS") if line else "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE")
        active_track_id = getattr(line, "active_track_id", None) if line else None
        short_label = clean_voice_track_label(str(trk.get("label") or trk.get("name") or "Sem nome"))
        return format_track_short_text(idx, len(tracks), short_label, self._get_track_gain_db(trk), trk, is_exclusive, active_track_id)

    def announce_track(self, idx: int) -> None:
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if 0 <= idx < len(tracks):
            self.controller.announce(self._format_track_short(idx, tracks, line))

    def announce_track_details(self) -> None:
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if not (0 <= self.selected_idx < len(tracks)):
            return
        trk = tracks[self.selected_idx]
        is_exclusive = (getattr(line, "take_mode", "SIMULTANEOUS") if line else "SIMULTANEOUS") in ("EXCLUSIVE", "TAKE_EXCLUSIVE")
        active_track_id = getattr(line, "active_track_id", None) if line else None
        self.controller.announce(format_track_details_text(self.selected_idx, len(tracks), trk, self._get_track_gain_db(trk), is_exclusive, active_track_id))

    def move_selection(self, delta: int) -> None:
        line = self._get_current_line()
        tracks = self._get_tracks(line)
        if not tracks:
            return
        next_idx = max(0, min(len(tracks) - 1, self.selected_idx + delta))
        self.selected_idx = next_idx
        self._refresh_tracks_list()
        self.announce_track(next_idx)
        self.controller.record_client_action("VOICE_TRACK_NAVIGATE", f"Navegou para faixa {next_idx + 1}", {"track_id": tracks[next_idx].get("id")})

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            if not is_auto_repeat(event):
                self._close_dialog()
            return
        event.Skip()

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        code, uni = event.GetKeyCode(), event.GetUnicodeKey()
        ch = chr(uni).lower() if uni != wx.WXK_NONE and 32 <= uni <= 126 else ""
        shift, ctrl, alt, rep = event.ShiftDown(), event.ControlDown(), event.AltDown(), is_auto_repeat(event)

        if not ctrl and not alt and code in (wx.WXK_DOWN, wx.WXK_UP):
            self.move_selection(1 if code == wx.WXK_DOWN else -1); return
        if not ctrl and not alt and code == wx.WXK_SPACE:
            if not rep:
                self.action_toggle_track()
            return
        if not ctrl and not alt and code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if not rep:
                self.action_set_primary()
            return
        if not ctrl and not alt and (code in (wx.WXK_LEFT, wx.WXK_RIGHT) or ch in ("[", "]")):
            step = 3.0 if shift else 1.0
            self.action_adjust_gain(-step if (code == wx.WXK_LEFT or ch == "[") else step); return
        if not ctrl and not alt and ch in (",", ".", "<", ">"):
            step = 0.2 if shift else 0.1
            self.action_adjust_pan(-step if ch in (",", "<") else step); return
        if not ctrl and not alt:
            single_actions = {"m": self.action_toggle_mode, "e": lambda: self.action_spread_stereo(reverse=shift), "v": self.action_open_track_vst, "p": self.action_preview_solo, "h": self.announce_track_details}
            if ch in single_actions or code == wx.WXK_DELETE:
                if not rep:
                    (self.action_delete_track if code == wx.WXK_DELETE else single_actions[ch])()
                return
        event.Skip()
