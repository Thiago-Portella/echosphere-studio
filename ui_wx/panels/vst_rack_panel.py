# Role: controller
"""Painel 4: Host Acessível de Plugins VST3 / JSFX / Nyquist (VstRackPanel — Alt+4) em wxPython."""

from __future__ import annotations

from typing import List, Optional

import wx

import backend.main as bm
from backend.models.project import PluginInstance, PluginParameter, StemLayer
from ui_wx.controller import StudioController
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.fx_presets_dialog import FxChainPresetsDialog
from ui_wx.focus_guard import is_auto_repeat, safe_focus, schedule_safe_focus
from ui_wx.panels.vst_rack import (
    vst_announcements,
    vst_chain_actions,
    vst_key_handler,
    vst_navigation_actions,
    vst_param_actions,
    vst_view_sync,
)
from ui_wx.panels.vst_rack.vst_view_sync import SEMANTIC_CATEGORIES
from ui_wx.panels.vst_rack_targets import (
    VstTargetItem,
    build_available_targets,
    resolve_chain_for_target,
    show_vst_context_menu,
)

__all__ = [
    "CycleDropdownDialog",
    "CycleDropdownItem",
    "FxChainPresetsDialog",
    "SEMANTIC_CATEGORIES",
    "VstRackPanel",
    "VstTargetItem",
    "bm",
    "is_auto_repeat",
    "schedule_safe_focus",
]


class VstRackPanel(wx.Panel):
    """Host Acessível de 60 Plugins DSP com 5 Categorias Semânticas, Auto-Gain Match e Sonda GR."""

    def __init__(self, parent: wx.Window, controller: StudioController) -> None:
        super().__init__(parent)
        self.SetName("Host Acessível de Plugins VST3")
        self.controller = controller
        self.selected_layer_idx, self.selected_plugin_idx = 0, 0
        self.selected_category_idx, self.selected_param_idx = 0, 0
        self.catalog_cursor_idx: int = 0
        self.soloed_band_param_id: Optional[str] = None
        self._soloed_band_context: Optional[tuple] = None
        self._last_synced_vst_context: Optional[tuple] = None
        self._last_announced_param_category: Optional[str] = None
        self._updating_ui = False
        self._build_ui()
        self.sync_from_project()

    def _build_ui(self) -> None:
        vst_view_sync.build_vst_rack_ui(self)

    def focus_main_control(self) -> None:
        self.sync_from_project()
        self.controller.record_focus_change("vst-rack-focus-zone", "VST_RACK")
        safe_focus(self.list_ctrl)

    def _on_list_focus(self, event: wx.FocusEvent) -> None:
        self.controller.record_focus_change("vst-rack-focus-zone", "VST_RACK")
        event.Skip()

    @property
    def available_targets(self) -> List[VstTargetItem]:
        return build_available_targets(self.controller)

    @property
    def current_target(self) -> VstTargetItem:
        targets = self.available_targets
        if not targets:
            return VstTargetItem("BUS", "voices", "[Bus] Vozes & Diálogos (VOICES)", "", StemLayer.VOICES)
        idx = max(0, min(len(targets) - 1, self.selected_layer_idx))
        return targets[idx]

    @property
    def current_layer(self) -> StemLayer:
        return self.current_target.layer or StemLayer.VOICES

    @property
    def current_chain(self) -> List[PluginInstance]:
        tgt = self.current_target
        return resolve_chain_for_target(self.controller, tgt.target_type, tgt.target_id, tgt.layer)

    @property
    def current_plugin(self) -> Optional[PluginInstance]:
        chain = self.current_chain
        if not chain:
            return None
        idx = max(0, min(len(chain) - 1, self.selected_plugin_idx))
        return chain[idx]

    @property
    def filtered_parameters(self) -> List[PluginParameter]:
        plugin = self.current_plugin
        if not plugin:
            return []
        cat = SEMANTIC_CATEGORIES[self.selected_category_idx]
        if cat == "TODOS":
            return list(plugin.parameters)
        return [
            p
            for p in plugin.parameters
            if (p.category or "Principais") == cat or (cat == "Saída/Mix" and p.category in ("Saída", "Saída/Mix"))
        ]

    @property
    def current_parameter(self) -> Optional[PluginParameter]:
        params = self.filtered_parameters
        if not params:
            return None
        idx = max(0, min(len(params) - 1, self.selected_param_idx))
        return params[idx]

    def sync_from_project(self) -> None:
        vst_view_sync.sync_vst_rack_from_project(self)

    def select_event_target(self, event_id: str, announce: bool = True) -> bool:
        return vst_view_sync.select_vst_event_target(self, event_id, announce=announce)

    def _ensure_visible_category(self) -> Optional[str]:
        return vst_view_sync.ensure_visible_category(self)

    def _on_choice_layer(self, _event: wx.CommandEvent) -> None:
        self.selected_layer_idx = self.choice_layer.GetSelection()
        self.selected_plugin_idx, self.selected_param_idx = 0, 0
        self.soloed_band_param_id, self._last_announced_param_category = None, None
        self._ensure_visible_category()
        self.sync_from_project()
        self.announce_current_target()

    def _on_choice_plugin(self, _event: wx.CommandEvent) -> None:
        self.selected_plugin_idx = self.choice_plugin.GetSelection()
        self.selected_param_idx = 0
        self.soloed_band_param_id, self._last_announced_param_category = None, None
        self._ensure_visible_category()
        self.sync_from_project()
        self.announce_current_plugin()

    def _on_choice_cat(self, _event: wx.CommandEvent) -> None:
        self.selected_category_idx = self.choice_cat.GetSelection()
        self.selected_param_idx = 0
        self._last_announced_param_category = None
        self.sync_from_project()
        self.announce_current_category()

    def _on_param_selected(self, event: wx.ListEvent) -> None:
        if self._updating_ui:
            return
        idx = event.GetIndex()
        if 0 <= idx < len(self.filtered_parameters):
            self.selected_param_idx = idx
            self.announce_current_parameter()
        event.Skip()

    def announce_current_target(self) -> None:
        vst_announcements.announce_current_target(self)

    def announce_current_plugin(self) -> None:
        vst_announcements.announce_current_plugin(self)

    def announce_current_category(self) -> None:
        vst_announcements.announce_current_category(self)

    def announce_current_parameter(self) -> None:
        vst_announcements.announce_current_parameter(self)

    def _announce_empty_parameters_or_chain(self) -> None:
        vst_announcements.announce_empty_parameters_or_chain(self)

    def cycle_target(self, direction: int) -> None:
        vst_navigation_actions.cycle_target(self, direction)

    def open_target_dropdown(self) -> None:
        vst_navigation_actions.open_target_dropdown(self)

    def set_target(self, target_type: str, target_id: Optional[str] = None, select_plugin_id: Optional[str] = None, announce: bool = True) -> bool:
        return vst_navigation_actions.set_target(self, target_type, target_id=target_id, select_plugin_id=select_plugin_id, announce=announce)

    def cycle_plugin(self, direction: int) -> None:
        vst_navigation_actions.cycle_plugin(self, direction)

    def open_plugin_chain_dropdown(self) -> None:
        vst_navigation_actions.open_plugin_chain_dropdown(self)

    def cycle_category(self, direction: int) -> None:
        vst_navigation_actions.cycle_category(self, direction)

    def open_category_dropdown(self) -> None:
        vst_navigation_actions.open_category_dropdown(self)

    def _selected_line_ids_for_target(self, tgt: VstTargetItem) -> Optional[List[str]]:
        return vst_param_actions.selected_line_ids_for_target(self, tgt)

    def adjust_current_parameter(self, direction: int, fine: bool = False, coarse: bool = False) -> None:
        vst_param_actions.adjust_current_parameter(self, direction, fine=fine, coarse=coarse)

    def toggle_bypass(self) -> None:
        vst_param_actions.toggle_bypass(self)

    def announce_gain_reduction_probe(self) -> None:
        vst_param_actions.announce_gain_reduction_probe(self)

    def toggle_eq_band_solo(self) -> None:
        vst_param_actions.toggle_eq_band_solo(self)

    def add_plugin_by_catalog_index(self, idx: int) -> None:
        vst_chain_actions.add_plugin_by_catalog_index(self, idx)

    def open_add_plugin_dropdown(self) -> None:
        vst_chain_actions.open_add_plugin_dropdown(self)

    def remove_current_plugin(self) -> None:
        vst_chain_actions.remove_current_plugin(self)

    def clear_current_chain(self) -> None:
        vst_chain_actions.clear_current_chain(self)

    def reorder_current_plugin(self, direction: int) -> None:
        vst_chain_actions.reorder_current_plugin(self, direction)

    def reset_current_parameter(self, reset_all: bool = False) -> None:
        vst_param_actions.reset_current_parameter(self, reset_all=reset_all)

    def open_fx_presets_dialog(self, focus_save_input: bool = False) -> None:
        vst_chain_actions.open_fx_presets_dialog(self, focus_save_input=focus_save_input)

    def announce_parameter_details(self) -> None:
        vst_param_actions.announce_parameter_details(self)

    def return_to_script_panel(self) -> None:
        vst_key_handler.return_to_script_panel(self)

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        vst_key_handler.handle_vst_key_down(self, event)

    def _on_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        show_vst_context_menu(self)
