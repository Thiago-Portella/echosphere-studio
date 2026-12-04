# Role: controller
"""Controlador In-Process do Echosphere Studio para wxPython."""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

import backend.main as bm
from backend.models.project import StemLayer
from ui_wx.controller_parts import drafts_and_telemetry as dt_mod
from ui_wx.controller_parts import generation_queue as gq_mod
from ui_wx.controller_parts import generation_worker as gw_mod
from ui_wx.controller_parts import playback_transport as pt_mod
from ui_wx.controller_parts import project_commands as pc_mod
from ui_wx.controller_parts.panel_catalog import PANEL_HELP, PANEL_LABELS, PANEL_ORDER, GenJob
from ui_wx.nvda_speaker import NvdaSpeaker

_LOGGER = logging.getLogger(__name__)
__all__ = ["GenJob", "PANEL_HELP", "PANEL_LABELS", "PANEL_ORDER", "StudioController"]


class StudioController:
    """Controlador central da aplicação wxPython conectado diretamente ao AppState."""

    def __init__(
        self,
        app_state: Optional[bm.AppState] = None,
        on_state_change: Optional[Callable[[], None]] = None,
        ui_dispatch: Optional[Callable[[Callable[[], None]], None]] = None,
    ) -> None:
        self.state: bm.AppState = app_state or bm.state
        self.on_state_change = on_state_change
        self.on_cursor_only_change: Optional[Callable[[], None]] = None
        self.ui_dispatch = ui_dispatch
        self.active_panel: str = "SCRIPT"
        self.active_element_id: str = "script-timeline-focus-zone"
        self._last_recorded_focus: Tuple[str, str] = ("", "")
        self._last_recorded_key: Tuple[str, float] = ("", 0.0)
        self.selected_line_ids: List[str] = []
        self.active_selection_info: Optional[Dict[str, Any]] = None
        self.speaker = NvdaSpeaker(base_dir=self.state.base_dir, telemetry=self.state.telemetry, on_caption_change=self._on_caption_change)
        self.available_plugins: List[Dict[str, Any]] = []
        self.spatial_presets: List[Dict[str, str]] = []
        self.voice_catalog_items: List[Dict[str, Any]] = []
        self.sfx_items: List[Dict[str, Any]] = []
        self.refresh_catalogs()
        self._play_start_info: Optional[Dict[str, Any]] = None
        self.playhead_ms: Optional[int] = None
        self._gen_lock = threading.Lock()
        self.gen_queue: List[GenJob] = []
        self.gen_active: Optional[GenJob] = None
        self.gen_done_count: int = 0
        self.gen_batch_total: int = 0
        self.run_generation_sync: bool = False
        self._drafts_path = self.state.base_dir / "data" / "ui_drafts.json"
        self._drafts: Dict[str, str] = self._load_drafts_file()
        self.last_autosave_time_str: str = ""
        self._sync_speaker_context()

    def _dispatch_ui(self, fn: Callable[[], None]) -> None:
        if self.ui_dispatch is not None:
            try:
                self.ui_dispatch(fn); return
            except Exception as exc:
                _LOGGER.debug("Fallback de ui_dispatch: %s", exc)
        try:
            import wx
            if wx.GetApp() is not None:
                wx.CallAfter(fn); return
        except Exception as exc:
            _LOGGER.debug("Fallback wx.CallAfter indisponível: %s", exc)
        fn()

    def _notify_state_change(self) -> None:
        self._sync_speaker_context()
        if self.on_state_change is not None:
            try:
                self.on_state_change()
            except Exception as exc:
                _LOGGER.debug("Erro ao notificar mudança de estado na UI: %s", exc)

    def _on_caption_change(self, _text: str) -> None:
        if self.on_state_change is not None:
            try:
                self.on_state_change()
            except Exception as exc:
                _LOGGER.debug("Erro ao atualizar legenda na UI: %s", exc)

    def _sync_speaker_context(self) -> None:
        proj = self.state.project
        self.speaker.set_context(
            active_panel=self.active_panel, cursor_ms=proj.cursor_ms, is_playing=proj.is_playing,
            smart_ducking=proj.settings.smart_ducking_announcements,
            sapi_fallback=proj.settings.web_speech_fallback, speech_rate=proj.settings.speech_rate,
        )

    @property
    def project(self) -> bm.ProjectModel:
        return self.state.project

    @property
    def audio_engine(self) -> Any:
        return self.state.audio_engine

    def refresh_catalogs(self) -> None:
        data = bm.get_project()
        self.available_plugins = data.get("available_plugins", [])
        self.spatial_presets = data.get("spatial_presets", [])
        self.voice_catalog_items = data.get("elevenlabs_voices", [])
        self.sfx_items = bm.search_sfx("").get("items", [])

    def _load_drafts_file(self) -> Dict[str, str]: return dt_mod.load_drafts_file(self)
    def _save_drafts_file(self) -> None: dt_mod.save_drafts_file(self)
    def read_draft(self, key: str) -> Optional[str]: return dt_mod.read_draft(self, key)
    def write_draft(self, key: str, value: str) -> None: dt_mod.write_draft(self, key, value)
    def clear_draft(self, key: str) -> None: dt_mod.clear_draft(self, key)

    def announce(self, message: str, priority: str = "assertive", assertive: Optional[bool] = None) -> str:
        return dt_mod.announce(self, message, priority=priority, assertive=assertive)

    def silence_announcer(self) -> None: dt_mod.silence_announcer(self)

    def record_telemetry(self, category: str, summary: str, active_element_id: Optional[str] = None, details: Optional[Dict[str, Any]] = None, panel: Optional[str] = None) -> None:
        dt_mod.record_telemetry(self, category, summary, active_element_id=active_element_id, details=details, panel=panel)

    def record_key_press(self, key_name: Union[str, int], code: Union[str, int] = "", ctrl: bool = False, alt: bool = False, shift: bool = False, is_repeat: bool = False) -> None:
        dt_mod.record_key_press(self, key_name, code=code, ctrl=ctrl, alt=alt, shift=shift, is_repeat=is_repeat)

    def record_focus_change(self, element_id: str, panel: Optional[str] = None) -> None:
        dt_mod.record_focus_change(self, element_id, panel=panel)

    def record_client_action(self, category: str, summary: str, details: Optional[Dict[str, Any]] = None, panel: Optional[str] = None) -> None:
        dt_mod.record_client_action(self, category, summary, details=details, panel=panel)

    def flag_user_bug(self, note: str) -> str: return dt_mod.flag_user_bug(self, note)
    def toggle_telemetry(self, enabled: Optional[bool] = None) -> str: return dt_mod.toggle_telemetry(self, enabled=enabled)

    def set_active_panel(self, panel_id: str, announce_switch: bool = True) -> None:
        if panel_id not in PANEL_LABELS:
            return
        self.active_panel = panel_id
        zone_map = {"SCRIPT": "script-timeline-focus-zone", "MIXER": "mixer-focus-zone", "VST_RACK": "vst-rack-focus-zone", "SETTINGS": "settings-focus-zone"}
        self.record_focus_change(zone_map.get(panel_id, "script-timeline-focus-zone"), panel_id)
        if announce_switch:
            self.announce(f"{PANEL_LABELS[panel_id].split('. ', 1)[-1].strip()}.")
        self._notify_state_change()

    def cycle_panel(self, direction: int = 1) -> None:
        idx = PANEL_ORDER.index(self.active_panel) if self.active_panel in PANEL_ORDER else 0
        self.set_active_panel(PANEL_ORDER[(idx + direction + len(PANEL_ORDER)) % len(PANEL_ORDER)], announce_switch=True)

    def get_all_scenes(self) -> List[Any]: return pt_mod.get_all_scenes(self)
    def get_flat_lines(self) -> List[Dict[str, Any]]: return pt_mod.get_flat_lines(self)
    def find_line_info(self, line_id: Optional[str] = None) -> Optional[Dict[str, Any]]: return pt_mod.find_line_info(self, line_id=line_id)
    def find_selected_word_text(self) -> str: return pt_mod.find_selected_word_text(self)
    def locate_word_at(self, abs_ms: float) -> Optional[Dict[str, Any]]: return pt_mod.locate_word_at(self, abs_ms)
    def is_currently_playing(self) -> bool: return pt_mod.is_currently_playing(self)
    def estimate_playhead_ms(self) -> Optional[int]: return pt_mod.estimate_playhead_ms(self)

    def start_playback(self, cursor_ms: Optional[int] = None, duration_ms: Optional[int] = None, mode: str = "LINE_ONLY", line_id: Optional[str] = None, word_id: Optional[str] = None, loop: bool = False) -> Dict[str, Any]:
        return pt_mod.start_playback(self, cursor_ms=cursor_ms, duration_ms=duration_ms, mode=mode, line_id=line_id, word_id=word_id, loop=loop)

    def pause_playback(self) -> Dict[str, Any]: return pt_mod.pause_playback(self)
    def select_word_cursor(self, word_id: str, cursor_ms: int, line_id: str, scene_id: str) -> None: pt_mod.select_word_cursor(self, word_id, cursor_ms, line_id, scene_id)
    def enqueue_generation(self, jobs: List[GenJob]) -> None: gq_mod.enqueue_generation(self, jobs)
    def _process_gen_queue_worker(self) -> None: gw_mod.process_gen_queue_worker(self)
    def announce_queue_status(self) -> str: return gq_mod.announce_queue_status(self)
    def get_queue_status_text(self) -> str: return gq_mod.get_queue_status_text(self)
    def create_new_project(self, title: str) -> Dict[str, Any]: return pc_mod.create_new_project(self, title)
    def save_project(self, title: Optional[str] = None) -> Dict[str, Any]: return pc_mod.save_project(self, title=title)

    def open_project(self, filename: Optional[str] = None, project_id: Optional[str] = None, title: Optional[str] = None) -> Dict[str, Any]:
        return pc_mod.open_project(self, filename=filename, project_id=project_id, title=title)

    def list_projects(self) -> List[Dict[str, Any]]: return pc_mod.list_projects(self)
    def undo(self) -> Dict[str, Any]: return pc_mod.undo(self)
    def redo(self) -> Dict[str, Any]: return pc_mod.redo(self)
    def execute_natural_command(self, cmd: str) -> Dict[str, Any]: return pc_mod.execute_natural_command(self, cmd)
    def inspect_vertical_moment(self) -> str: return pc_mod.inspect_vertical_moment(self)
    def request_mix_summary(self) -> str: return pc_mod.request_mix_summary(self)
    def sync_autosave_state(self) -> Dict[str, Any]: return pc_mod.sync_autosave_state(self)

    def anchor_sfx_file(self, file_path: str, word_id: Optional[str] = None, layer: StemLayer = StemLayer.SFX, offset_ms: int = 0, entry_mode: str = "RIPPLE", custom_name: Optional[str] = None) -> Dict[str, Any]:
        return pc_mod.anchor_sfx_file(self, file_path, word_id=word_id, layer=layer, offset_ms=offset_ms, entry_mode=entry_mode, custom_name=custom_name)

    def export_project(self, options: Dict[str, Any]) -> Dict[str, Any]: return pc_mod.export_project(self, options)
    def generate_sfx(self, options: Dict[str, Any]) -> Dict[str, Any]: return pc_mod.generate_sfx(self, options)
