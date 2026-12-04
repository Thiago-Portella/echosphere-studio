# Role: controller
"""Painel 4 (Alt+5): Configurações, Áudio, ElevenLabs & Modo Debug (SettingsPanel) em wxPython."""

from __future__ import annotations

from typing import Any, Dict, List

import wx

import backend.main as bm
from ui_wx.controller import StudioController
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.focus_guard import is_auto_repeat, safe_focus, schedule_safe_focus
from ui_wx.panels.settings import (
    settings_actions,
    settings_dropdowns,
    settings_theme_audio,
)
from ui_wx.panels.settings.settings_catalog_policy import (
    AUTOSAVE_MODES,
    THEME_CYCLE,
    THEME_LABELS,
    build_settings_items_model,
    find_autosave_mode_index,
    format_autosave_label,
)

__all__ = [
    "AUTOSAVE_MODES",
    "CycleDropdownDialog",
    "CycleDropdownItem",
    "SettingsPanel",
    "THEME_CYCLE",
    "THEME_LABELS",
    "bm",
    "is_auto_repeat",
    "schedule_safe_focus",
]


class SettingsPanel(wx.Panel):
    """Painel de Configurações com lista nativa Win32 de 15 opções e suporte a Ctrl+Enter para Dropdown."""

    def __init__(self, parent: wx.Window, controller: StudioController) -> None:
        super().__init__(parent)
        self.SetName("Configurações e Diagnóstico")
        self.controller = controller

        self.selected_idx: int = 0
        self.audio_devices: List[Dict[str, Any]] = []
        self.main_device_idx: int = 0
        self.monitor_device_idx: int = 0
        self.eleven_status: Dict[str, Any] = {}
        self.backups: List[Dict[str, Any]] = []
        self.selected_backup_idx: int = 0
        self._updating_ui = False
        self._fetching_eleven_bg = False

        self._build_ui()
        self.sync_from_project()
        saved_theme = self.controller.read_draft("color-scheme") or "system"
        if saved_theme != "system":
            wx.CallAfter(self.apply_visual_theme, saved_theme)

    def _build_ui(self) -> None:
        settings_theme_audio.build_settings_ui(self)

    def focus_main_control(self, announce: bool = True, deferred: bool = False) -> None:
        self.sync_from_project()
        self.controller.record_focus_change("settings-focus-zone", "SETTINGS")
        if deferred:
            schedule_safe_focus(self.list_ctrl)
        else:
            safe_focus(self.list_ctrl)
        self.select_row(self.selected_idx, announce=announce)

    def select_row(self, idx: int, announce: bool = True) -> None:
        items = self._build_items_model()
        if not items:
            return
        self.selected_idx = max(0, min(len(items) - 1, int(idx)))
        self._updating_ui = True
        try:
            for r in range(self.list_ctrl.GetItemCount()):
                if r != self.selected_idx:
                    self.list_ctrl.SetItemState(r, 0, wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED)
            self.list_ctrl.Select(self.selected_idx)
            self.list_ctrl.Focus(self.selected_idx)
            self.list_ctrl.EnsureVisible(self.selected_idx)
        finally:
            self._updating_ui = False
        if announce:
            self.announce_current_item()

    def _on_list_focus(self, event: wx.FocusEvent) -> None:
        self.controller.record_focus_change("settings-focus-zone", "SETTINGS")
        event.Skip()

    def _sync_device_indices_from_settings(self) -> None:
        settings_theme_audio.sync_device_indices_from_settings(self)

    def _refresh_elevenlabs_bg_if_needed(self) -> None:
        settings_theme_audio.refresh_elevenlabs_bg_if_needed(self)

    def sync_from_project(self) -> None:
        settings_theme_audio.sync_settings_from_project(self)

    def _get_autosave_label(self) -> str:
        s = self.controller.project.settings
        return format_autosave_label(s.auto_save_enabled, s.auto_save_interval_sec)

    def _get_current_autosave_mode_idx(self) -> int:
        s = self.controller.project.settings
        return find_autosave_mode_index(s.auto_save_enabled, s.auto_save_interval_sec)

    def _build_items_model(self) -> List[Dict[str, str]]:
        s = self.controller.project.settings
        items, clamped_idx = build_settings_items_model(
            agent_diagnostic_enabled=bool(s.agent_diagnostic_enabled),
            smart_ducking_announcements=bool(s.smart_ducking_announcements),
            earcons_enabled=bool(s.earcons_enabled),
            split_monitoring_enabled=bool(s.split_monitoring_enabled),
            elevenlabs_api_key_configured=bool(s.elevenlabs_api_key_configured),
            elevenlabs_quality_mode=str(s.elevenlabs_quality_mode),
            continuous_preroll_ms=int(getattr(s, "continuous_preroll_ms", 0) or 0),
            auto_save_enabled=bool(s.auto_save_enabled),
            auto_save_interval_sec=int(s.auto_save_interval_sec),
            audio_devices=self.audio_devices,
            main_device_idx=self.main_device_idx,
            monitor_device_idx=self.monitor_device_idx,
            eleven_status=self.eleven_status,
            theme_id=self.controller.read_draft("color-scheme") or "system",
            backups=self.backups,
            selected_backup_idx=self.selected_backup_idx,
        )
        self.selected_backup_idx = clamped_idx
        return items

    def _populate_rows(self) -> None:
        self._updating_ui = True
        try:
            items = self._build_items_model()
            self.selected_idx = max(0, min(len(items) - 1, self.selected_idx))
            # Atualiza linhas in-place quando a contagem já coincide para não disparar eventos MSAA de destruição/recriação que cortam a fala do NVDA
            if self.list_ctrl.GetItemCount() == len(items):
                for idx, item in enumerate(items):
                    self.list_ctrl.SetItem(idx, 0, item["title"])
                    self.list_ctrl.SetItem(idx, 1, item["value"])
                    self.list_ctrl.SetItem(idx, 2, item["hint"])
            else:
                self.list_ctrl.DeleteAllItems()
                for idx, item in enumerate(items):
                    row = self.list_ctrl.InsertItem(idx, item["title"])
                    self.list_ctrl.SetItem(row, 1, item["value"])
                    self.list_ctrl.SetItem(row, 2, item["hint"])
            if self.list_ctrl.GetFirstSelected() != self.selected_idx:
                self.list_ctrl.Select(self.selected_idx)
                self.list_ctrl.Focus(self.selected_idx)
        finally:
            self._updating_ui = False

    def _on_item_selected(self, event: wx.ListEvent) -> None:
        if self._updating_ui:
            return
        idx = event.GetIndex()
        items = self._build_items_model()
        if 0 <= idx < len(items):
            self.selected_idx = idx
            it = items[idx]
            self.controller.announce(f"{it['title']}: {it['value']}. {it['hint']}")
        event.Skip()

    def announce_current_item(self) -> None:
        items = self._build_items_model()
        if 0 <= self.selected_idx < len(items):
            it = items[self.selected_idx]
            self.controller.announce(f"{it['title']}: {it['value']}. {it['hint']}")

    def _apply_audio_device_selection(self, is_monitor: bool, idx: int) -> None:
        settings_theme_audio.apply_audio_device_selection(self, is_monitor=is_monitor, idx=idx)

    def apply_visual_theme(self, theme_id: str) -> None:
        settings_theme_audio.apply_visual_theme(self, theme_id)

    def activate_selected(self, direction: int = 1) -> None:
        settings_actions.activate_selected_setting(self, direction=direction)

    def _prompt_api_key(self) -> None:
        settings_dropdowns.prompt_elevenlabs_api_key(self)

    def _show_cycle_dropdown(self, title: str, dd_items: List[CycleDropdownItem], cur_idx: int, on_select: Any) -> None:
        settings_dropdowns.show_settings_cycle_dropdown(self, title, dd_items, cur_idx, on_select)

    def open_dropdown_for_selected(self) -> None:
        settings_dropdowns.open_dropdown_for_selected_setting(self)

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        if not self.handle_key_event(
            event.GetKeyCode(),
            event.ControlDown(),
            event.AltDown(),
            event.ShiftDown(),
            is_repeat=settings_actions.auto_repeat_flag(event),
        ):
            event.Skip()

    def handle_key_event(
        self, key_code: int, ctrl: bool = False, alt: bool = False, shift: bool = False, is_repeat: bool = False
    ) -> bool:
        return settings_actions.handle_settings_key_event(
            self, key_code, ctrl=ctrl, alt=alt, shift=shift, is_repeat=is_repeat
        )

    def _on_context_menu(self, _event: wx.ContextMenuEvent) -> None:
        settings_actions.show_settings_context_menu(self)
