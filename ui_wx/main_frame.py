# Role: controller
"""Janela Principal Nativa (wx.Frame) do Echosphere Studio."""
from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional
import wx

from backend.version import APP_VERSION, get_version_info
from ui_wx.controller import PANEL_HELP, PANEL_LABELS, PANEL_ORDER, StudioController
from ui_wx.focus_guard import is_auto_repeat, is_window_alive, safe_focus, schedule_safe_focus, wx_keycode_to_name
from ui_wx.dialogs.command_palette_dialog import CommandPaletteDialog
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.project_dialogs import ImportAudioDialog, NewProjectDialog, OpenProjectDialog
from ui_wx.dialogs.voice_profile_dialog import VoiceProfileBuilderDialog
from ui_wx.main_frame_parts import dialog_launchers as dl_mod
from ui_wx.main_frame_parts import key_hook_router as kh_mod
from ui_wx.main_frame_parts import menubar_builder as mb_mod
from ui_wx.main_frame_parts import status_sync as ss_mod
from ui_wx.panels.mixer_panel import SceneMixerPanel
from ui_wx.panels.script_panel import ScriptTimelinePanel
from ui_wx.panels.settings_panel import SettingsPanel
from ui_wx.panels.vst_rack_panel import VstRackPanel

_LOGGER = logging.getLogger(__name__)
MODIFIER_KEYCODES = {wx.WXK_SHIFT, wx.WXK_CONTROL, wx.WXK_ALT, wx.WXK_WINDOWS_LEFT, wx.WXK_WINDOWS_RIGHT}


def keycode_to_name(code: int, unicode_key: int = 0) -> str:
    return wx_keycode_to_name(code, unicode_key=unicode_key, preserve_ascii_case=True)


class EchosphereMainFrame(wx.Frame):
    """Frame principal Win32/wxPython do Echosphere Studio."""

    def __init__(
        self,
        parent: Optional[wx.Window] = None,
        controller: Optional[StudioController] = None,
        debug_mode: bool = False,
    ) -> None:
        super().__init__(
            parent,
            title="Echosphere Studio — Estúdio de Áudio-Drama e Direção de Voz Acessível (NVDA Nativo)",
            size=(1340, 840),
        )
        self.SetName("Echosphere Studio")
        self.controller = controller or StudioController()
        self.controller.on_state_change = self._on_controller_state_change
        self.debug_mode = debug_mode
        if debug_mode or self.controller.project.settings.agent_diagnostic_enabled:
            try:
                self.controller.state.telemetry.set_enabled(True, reason="Modo Debug ativo")
            except Exception as exc:
                _LOGGER.debug("Fallback ao ativar telemetria na inicialização: %s", exc)
                self.controller.toggle_telemetry(enabled=True)
        self._changing_notebook_programmatically = False
        self._last_project_fingerprint: str = self._compute_project_fingerprint()
        self._last_autosave_ts: float = time.monotonic()
        self.controller.on_cursor_only_change = self._update_title_and_statusbar
        self._build_menubar()
        self._build_body()
        self._build_statusbar()
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, self._on_timer_tick, self.timer)
        self.timer.Start(60)
        self.Centre(wx.BOTH)
        self._update_title_and_statusbar()
        schedule_safe_focus(self)
        wx.CallLater(50, self._initial_focus)

    def _logger_debug(self, msg: str, *args: Any) -> None:
        _LOGGER.debug(msg, *args)

    def _initial_focus(self) -> None:
        if not is_window_alive(self):
            return
        self.script_panel.focus_main_control()
        proj = self.controller.project
        sc = self.script_panel.current_scene
        self.controller.announce(
            f"Echosphere Studio pronto. Projeto: {proj.title}. {sc.title if sc else 'Cena 1'}. Roteiro Vivo ativo.",
            priority="polite",
        )

    def _build_menubar(self) -> None:
        mb_mod.build_main_menubar(self)

    def _build_body(self) -> None:
        main_sizer = wx.BoxSizer(wx.VERTICAL)
        self.notebook = wx.Notebook(self, style=wx.NB_TOP)
        self.notebook.SetName("Painéis do Echosphere Studio")
        self.script_panel = ScriptTimelinePanel(self.notebook, controller=self.controller)
        self.mixer_panel = SceneMixerPanel(self.notebook, controller=self.controller)
        self.vst_panel = VstRackPanel(self.notebook, controller=self.controller)
        self.settings_panel = SettingsPanel(self.notebook, controller=self.controller)
        self.panels_by_id: Dict[str, wx.Panel] = {
            "SCRIPT": self.script_panel,
            "MIXER": self.mixer_panel,
            "VST_RACK": self.vst_panel,
            "SETTINGS": self.settings_panel,
        }
        self.notebook.AddPage(self.script_panel, "1. Roteiro Vivo (Alt+1)")
        self.notebook.AddPage(self.mixer_panel, "2. Mixer 4 Camadas (Alt+3)")
        self.notebook.AddPage(self.vst_panel, "3. Rack Plugins VST3 (Alt+4)")
        self.notebook.AddPage(self.settings_panel, "4. Configurações (Alt+5)")
        self.notebook.Bind(wx.EVT_NOTEBOOK_PAGE_CHANGED, self._on_notebook_page_changed)
        main_sizer.Add(self.notebook, 1, wx.EXPAND | wx.ALL, 2)
        self.SetSizer(main_sizer)

    def _build_statusbar(self) -> None:
        self.statusbar = self.CreateStatusBar(5)
        self.statusbar.SetStatusWidths([-3, -2, -2, -2, -2])

    def _compute_project_fingerprint(self) -> str:
        return ss_mod.compute_project_fingerprint(self)

    def _update_title_and_statusbar(self) -> None:
        ss_mod.update_title_and_statusbar(self)

    def _on_controller_state_change(self) -> None:
        ss_mod.on_controller_state_change(self)

    def _on_timer_tick(self, event: wx.TimerEvent) -> None:
        ss_mod.on_timer_tick(self, event)

    def _on_notebook_page_changed(self, event: wx.BookCtrlEvent) -> None:
        idx = event.GetSelection()
        if 0 <= idx < len(PANEL_ORDER) and not self._changing_notebook_programmatically:
            panel_id = PANEL_ORDER[idx]
            self.controller.set_active_panel(panel_id, announce_switch=True)
            self._focus_panel_primary_control(panel_id, announce=False)
        event.Skip()

    def switch_to_panel(self, panel_id: str, announce: bool = True) -> None:
        ss_mod.switch_to_panel(self, panel_id, announce=announce)

    def _focus_panel_primary_control(self, panel_id: str, announce: bool = False) -> None:
        if announce:
            self.controller.announce(f"Painel alterado para: {PANEL_LABELS.get(panel_id, panel_id)}.")
        panel_widget = self.panels_by_id.get(panel_id)
        if panel_widget is not None:
            panel_widget.focus_main_control()

    def cycle_panel(self, direction: int) -> None:
        cur_idx = PANEL_ORDER.index(self.controller.active_panel) if self.controller.active_panel in PANEL_ORDER else 0
        self.switch_to_panel(PANEL_ORDER[(cur_idx + direction) % len(PANEL_ORDER)], announce=True)

    def open_panel_dropdown(self) -> None: dl_mod.open_panel_dropdown(self)
    def open_command_palette(self) -> None: dl_mod.open_command_palette(self)
    def open_new_project_dialog(self) -> None: dl_mod.open_new_project_dialog(self)
    def open_project_dialog(self) -> None: dl_mod.open_project_dialog(self)
    def open_export_dialog(self) -> None: dl_mod.open_export_dialog(self)
    def export_project_backup_dialog(self) -> None: dl_mod.export_project_backup_dialog(self)
    def import_project_backup_dialog(self) -> None: dl_mod.import_project_backup_dialog(self)
    def open_scene_manager_dialog(self) -> None: dl_mod.open_scene_manager_dialog(self)
    def open_import_audio_dialog(self) -> None: dl_mod.open_import_audio_dialog(self)
    def open_voice_profile_builder(self) -> None: dl_mod.open_voice_profile_builder(self)
    def _open_unified_sfx_manager(self) -> None: dl_mod.open_unified_sfx_manager(self)

    def open_user_manual_dialog(self, initial_query: str = "", initial_category: str = "ALL") -> None:
        dl_mod.open_user_manual_dialog(self, initial_query=initial_query, initial_category=initial_category)

    def announce_context_help(self) -> None: dl_mod.announce_context_help(self)
    def announce_version_info(self) -> None: dl_mod.announce_version_info(self)

    def _is_focus_in_modal_dialog(self, focused: Optional[wx.Window], event_obj: Optional[Any] = None) -> bool:
        return kh_mod.is_focus_in_modal_dialog(focused, event_obj)

    def _is_focus_in_text_input(self, focused: Optional[wx.Window]) -> bool:
        return kh_mod.is_focus_in_text_input(focused)

    def _on_char_hook(self, event: wx.KeyEvent) -> None: kh_mod.handle_main_frame_char_hook(self, event)
    def _record_key_dispatch_perf(self, key_name: Optional[str], t0: float) -> None: kh_mod.record_key_dispatch_perf(self, key_name, t0)

    def _on_close(self, event: wx.CloseEvent) -> None:
        has_gen = bool(self.controller.gen_active is not None or self.controller.gen_queue)
        if has_gen and event.CanVeto():
            event.Veto()
            self.controller.announce(
                "Há uma geração de voz em andamento na fila. Aguarde a conclusão antes de fechar o Echosphere Studio."
            )
            return
        try:
            sp_timer = getattr(getattr(self, "script_panel", None), "_preview_timer", None)
            if sp_timer is not None:
                sp_timer.Stop()
                self.script_panel._preview_timer = None
            if self.timer.IsRunning():
                self.timer.Stop()
        except Exception as exc:
            _LOGGER.debug("Erro ao parar timer no fechamento: %s", exc)
        try:
            self.controller.state.close()
        except Exception as exc:
            _LOGGER.debug("Erro ao fechar AppState: %s", exc)
        event.Skip()
