# Role: controller
"""Painel 3: Mixer Inteligente de 4 Camadas (SceneMixerPanel — Alt+3) em wxPython."""

from __future__ import annotations

import wx

import backend.main as bm
from backend.models.project import StemLayer
from ui_wx.controller import StudioController
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.ducking_config_dialog import DuckingConfigDialog
from ui_wx.focus_guard import is_auto_repeat, safe_focus
from ui_wx.panels import mixer_actions
from ui_wx.panels.mixer_constants import (
    MIXER_COLUMNS,
    STEM_ORDER,
    STEM_ROLES,
    format_master_cells,
    format_pan,
    format_stem_cells,
)
from ui_wx.studio_pro_actions import adjust_master_bus_gain, handle_mixer_pro_key, toggle_master_mono_check

__all__ = [
    "STEM_ORDER",
    "STEM_ROLES",
    "SceneMixerPanel",
    "bm",
    "CycleDropdownDialog",
    "CycleDropdownItem",
    "DuckingConfigDialog",
    "is_auto_repeat",
    "adjust_master_bus_gain",
    "handle_mixer_pro_key",
    "toggle_master_mono_check",
]


class SceneMixerPanel(wx.Panel):
    """Mixer de 4 Camadas com controles nativos Win32, Auto-Ducking e Inspeção Vertical."""

    def __init__(self, parent: wx.Window, controller: StudioController) -> None:
        super().__init__(parent)
        self.SetName("Mixer de 4 Camadas")
        self.controller = controller

        self.selected_idx: int = 0
        self.vertical_inspection_mode: bool = False
        self._updating_ui = False

        self._build_ui()
        self.sync_from_project()

    def _build_ui(self) -> None:
        root_sizer = wx.BoxSizer(wx.VERTICAL)

        self.lbl_header = wx.StaticText(
            self,
            label="Mixer de 4 Camadas (Setas Cima/Baixo: camada | Esq/Dir: ganho dB | M: Mute | S: Solo | D: Auto-Ducking | Shift+D: Configurar Ducking | I: Inspeção Vertical | H: Saúde da Mix)",
        )
        root_sizer.Add(self.lbl_header, 0, wx.ALL | wx.EXPAND, 6)

        self.list_ctrl = wx.ListCtrl(
            self,
            style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.BORDER_SUNKEN | wx.WANTS_CHARS,
        )
        self.list_ctrl.SetName("Busses do Mixer de 4 Camadas")
        for col_idx, (col_title, col_width) in enumerate(MIXER_COLUMNS):
            self.list_ctrl.InsertColumn(col_idx, col_title, width=col_width)

        root_sizer.Add(self.list_ctrl, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)

        ctrl_box = wx.StaticBoxSizer(wx.HORIZONTAL, self, "Controles Diretos da Camada Selecionada")
        box_parent = ctrl_box.GetStaticBox()

        self.chk_ducking = wx.CheckBox(box_parent, label="Auto-&Ducking Espectral (D)")
        self.chk_ducking.SetName("Auto-Ducking Espectral Inteligente")

        self.btn_mute = wx.Button(box_parent, label="&Mute (M)")
        self.btn_solo = wx.Button(box_parent, label="&Solo (S)")
        self.btn_duck_cfg = wx.Button(box_parent, label="Configurar D&ucking (Shift+D)")
        self.btn_gain_down = wx.Button(box_parent, label="-1.5 dB")
        self.btn_gain_up = wx.Button(box_parent, label="+1.5 dB")
        self.btn_toggle_inspect = wx.Button(box_parent, label="Modo &Inspeção Vertical (I)")
        self.btn_health = wx.Button(box_parent, label="Resumo de &Saúde da Mix (H)")

        ctrl_box.Add(self.chk_ducking, 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 6)
        for btn in (
            self.btn_mute,
            self.btn_solo,
            self.btn_duck_cfg,
            self.btn_gain_down,
            self.btn_gain_up,
            self.btn_toggle_inspect,
            self.btn_health,
        ):
            ctrl_box.Add(btn, 0, wx.ALIGN_CENTER_VERTICAL | wx.ALL, 4)

        root_sizer.Add(ctrl_box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
        self.SetSizer(root_sizer)

        self.list_ctrl.Bind(wx.EVT_LIST_ITEM_SELECTED, self._on_item_selected)
        self.list_ctrl.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.list_ctrl.Bind(wx.EVT_CHAR, lambda evt: evt.Skip() if evt.GetKeyCode() == wx.WXK_TAB else None)
        self.list_ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        self.list_ctrl.Bind(wx.EVT_SET_FOCUS, self._on_list_focus)

        self.chk_ducking.Bind(wx.EVT_CHECKBOX, lambda evt: self.toggle_ducking())
        self.btn_mute.Bind(wx.EVT_BUTTON, lambda evt: self.toggle_mute())
        self.btn_solo.Bind(wx.EVT_BUTTON, lambda evt: self.toggle_solo())
        self.btn_duck_cfg.Bind(wx.EVT_BUTTON, lambda evt: self.open_ducking_config_dialog())
        self.btn_gain_down.Bind(wx.EVT_BUTTON, lambda evt: self.adjust_selected_gain(-1.5))
        self.btn_gain_up.Bind(wx.EVT_BUTTON, lambda evt: self.adjust_selected_gain(1.5))
        self.btn_toggle_inspect.Bind(wx.EVT_BUTTON, lambda evt: self.toggle_vertical_inspection())
        self.btn_health.Bind(wx.EVT_BUTTON, lambda evt: self.announce_mix_health())

    def focus_main_control(self) -> None:
        self.sync_from_project()
        self.controller.record_focus_change("mixer-focus-zone", "MIXER")
        safe_focus(self.list_ctrl)

    def _on_list_focus(self, event: wx.FocusEvent) -> None:
        self.controller.record_focus_change("mixer-focus-zone", "MIXER")
        event.Skip()

    @property
    def selected_layer(self) -> StemLayer:
        return STEM_ORDER[max(0, min(len(STEM_ORDER) - 1, self.selected_idx))]

    def _format_pan(self, pan: float) -> str:
        return format_pan(pan)

    def sync_from_project(self) -> None:
        self._updating_ui = True
        try:
            proj = self.controller.project
            cur_bus = proj.stems.get(self.selected_layer) if self.selected_idx < 4 else None
            is_stem = cur_bus is not None
            self.chk_ducking.Enable(is_stem)
            self.btn_solo.Enable(is_stem)
            self.btn_duck_cfg.Enable(is_stem)
            if cur_bus:
                self.chk_ducking.SetValue(bool(cur_bus.ducking.enabled))
            total_rows = len(STEM_ORDER) + 1
            reuse_rows = self.list_ctrl.GetItemCount() == total_rows
            if not reuse_rows:
                self.list_ctrl.DeleteAllItems()
            for idx, layer in enumerate(STEM_ORDER):
                name, cols = format_stem_cells(layer, proj.stems.get(layer))
                row = idx if reuse_rows else self.list_ctrl.InsertItem(idx, name)
                if reuse_rows:
                    self.list_ctrl.SetItem(row, 0, name)
                for ci, cv in enumerate(cols, start=1):
                    self.list_ctrl.SetItem(row, ci, cv)
            m_name, m_cols = format_master_cells(proj)
            mrow = 4 if reuse_rows else self.list_ctrl.InsertItem(4, m_name)
            if reuse_rows:
                self.list_ctrl.SetItem(mrow, 0, m_name)
            for ci, cv in enumerate(m_cols, start=1):
                self.list_ctrl.SetItem(mrow, ci, cv)
            if self.list_ctrl.GetFirstSelected() != self.selected_idx:
                self.list_ctrl.Select(self.selected_idx)
                self.list_ctrl.Focus(self.selected_idx)
        finally:
            self._updating_ui = False

    def _on_item_selected(self, event: wx.ListEvent) -> None:
        if self._updating_ui:
            return
        idx = event.GetIndex()
        if 0 <= idx <= len(STEM_ORDER):
            self.selected_idx = idx
            self.announce_current_layer()
        event.Skip()

    def announce_current_layer(self, prefix: str = "") -> None:
        mixer_actions.announce_current_layer(self, prefix=prefix)

    def select_layer_index(self, idx: int, prefix: str = "") -> None:
        self.selected_idx = idx % (len(STEM_ORDER) + 1)
        self.sync_from_project()
        self.announce_current_layer(prefix=prefix)

    def adjust_selected_gain(self, delta_db: float) -> None:
        mixer_actions.adjust_selected_gain(self, delta_db)

    def adjust_selected_pan(self, delta_pan: float) -> None:
        mixer_actions.adjust_selected_pan(self, delta_pan)

    def toggle_ducking(self) -> None:
        mixer_actions.toggle_ducking(self)

    def toggle_mute(self) -> None:
        mixer_actions.toggle_mute(self)

    def toggle_solo(self) -> None:
        mixer_actions.toggle_solo(self)

    def open_ducking_config_dialog(self) -> None:
        mixer_actions.open_ducking_config_dialog(self)

    def toggle_vertical_inspection(self) -> None:
        mixer_actions.toggle_vertical_inspection(self)

    def announce_mix_health(self) -> None:
        self.controller.request_mix_summary()

    def open_layer_dropdown(self) -> None:
        mixer_actions.open_layer_dropdown(self)

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        mixer_actions.handle_mixer_key_down(self, event)

    def _on_context_menu(self, event: wx.ContextMenuEvent) -> None:
        mixer_actions.show_mixer_context_menu(self, event)
