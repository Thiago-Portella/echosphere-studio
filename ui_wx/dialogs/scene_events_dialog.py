# Role: controller
"""Gerenciador e Editor In-Place de Efeitos Sonoros Ancorados na Cena em wxPython."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, List, Optional, Tuple
import wx

from backend.main import (
    SfxEventUpdateRequest,
    SfxRemoveRequest,
    remove_anchored_sfx,
    update_anchored_sfx_event,
)
from backend.models.project import AnchoredEvent, Scene, StemLayer
from ui_wx.clipboard_sfx_helper import handle_scene_events_copy, handle_scene_events_paste
from ui_wx.dialogs.add_sfx_file_dialog import AddSfxFileDialog
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.generate_sfx_dialog import GenerateSfxDialog
from ui_wx.dialogs.scene_events import (
    event_dropdown_actions as _dd_act,
    event_exit_and_dialogs as _exit_act,
    event_inplace_actions as _in_act,
    event_list_navigation as _nav_act,
)
from ui_wx.dialogs.scene_events.event_format_policy import (
    FADE_IN_PRESETS,
    FADE_OUT_PRESETS,
    PREROLL_OPTIONS,
    _norm,
    build_event_details_speech,
    build_event_speech,
)
from ui_wx.dialogs.sfx_surgical_dialog import SfxSurgicalEditorDialog
from ui_wx.focus_guard import schedule_safe_focus
from ui_wx.script_text import format_speaker_group_short

if TYPE_CHECKING:
    from ui_wx.controller import StudioController

__all__ = [
    "_norm", "FADE_IN_PRESETS", "FADE_OUT_PRESETS", "PREROLL_OPTIONS",
    "schedule_safe_focus", "CycleDropdownDialog", "CycleDropdownItem",
    "AddSfxFileDialog", "GenerateSfxDialog",
    "SfxSurgicalEditorDialog", "handle_scene_events_copy", "handle_scene_events_paste",
    "SfxEventUpdateRequest", "SfxRemoveRequest", "remove_anchored_sfx", "update_anchored_sfx_event",
    "SceneEventsManagerDialog",
]


class SceneEventsManagerDialog(wx.Dialog):
    FADE_IN_PRESETS: List[int] = FADE_IN_PRESETS
    FADE_OUT_PRESETS: List[int] = FADE_OUT_PRESETS
    PREROLL_OPTIONS: List[Tuple[int, str]] = PREROLL_OPTIONS

    def __init__(
        self, parent: wx.Window, controller: StudioController,
        scene_id: Optional[str] = None, scene: Optional[Scene] = None,
        initial_event_id: Optional[str] = None, origin_element_id: str = "script-timeline-focus-zone",
        origin_control: Optional[wx.Window] = None,
    ) -> None:
        super().__init__(
            parent, title="Gerenciador de Efeitos Sonoros da Cena (Ctrl+Tab)",
            size=(920, 520), style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        self.ctrl = controller
        self.scene_id = scene_id or (scene.id if scene else controller.project.selected_scene_id) or ""
        self.selected_event_id: Optional[str] = initial_event_id
        self.origin_element_id = origin_element_id
        self.origin_control: Optional[wx.Window] = origin_control
        self.jump_target: Optional[Tuple[str, Optional[str], Optional[str], str]] = None
        self.open_vst_for_event_id: Optional[str] = None
        self.filtered_events: List[AnchoredEvent] = []
        self.selected_index: int = 0
        self._origin_restored = False
        self._preview_timer: Optional[wx.CallLater] = None
        self._build_ui()
        self.refresh_events(preserve_event_id=initial_event_id)
        self.CentreOnParent()
        cur_scene = self._find_scene()
        sc_title = cur_scene.title if cur_scene else "Cena"
        self.ctrl.record_telemetry(
            "FOCUS_CHANGE",
            f"Gerenciador de Efeitos da Cena aberto ({sc_title}, {len(self.filtered_events)} efeitos)",
            active_element_id="scene-events-manager-list",
        )
        first_txt = f" {self.format_event_speech(self.filtered_events[0], 0)}" if self.filtered_events else ""
        self.ctrl.announce(f"Efeitos da {sc_title} ({len(self.filtered_events)} efeitos).{first_txt}", assertive=False)
        schedule_safe_focus(self.list_ctrl)

    def _focus_list_initial(self) -> None:
        schedule_safe_focus(self.list_ctrl, delay_ms=0)

    def _find_scene(self) -> Optional[Scene]:
        for act in self.ctrl.project.acts:
            for sc in act.scenes:
                if sc.id == self.scene_id:
                    return sc
        if self.ctrl.project.acts and self.ctrl.project.acts[0].scenes:
            return self.ctrl.project.acts[0].scenes[0]
        return None

    def _resolve_event_anchor_info(self, evt: AnchoredEvent) -> Tuple[Optional[str], Optional[str], str, str]:
        """Retorna (line_id, word_id, speaker, word_text)."""
        if evt.anchor_word_id:
            _, ln, w = self.ctrl.audio_engine.find_word_by_id(self.ctrl.project, evt.anchor_word_id)
            if ln and w:
                return ln.id, w.id, ln.speaker, w.text
        sc = self._find_scene()
        if sc and sc.lines:
            ln0 = sc.lines[0]
            w0 = ln0.words[0] if ln0.words else None
            return ln0.id, (w0.id if w0 else None), ln0.speaker, (w0.text if w0 else "início da cena")
        return None, None, "CENA", "início da cena"

    def _build_ui(self) -> None: _nav_act.build_events_dialog_ui(self)
    def refresh_events(self, preserve_event_id: Optional[str] = None) -> None: _nav_act.refresh_events_list(self, preserve_event_id)

    def _current_event(self) -> Optional[AnchoredEvent]:
        if not self.filtered_events:
            return None
        return self.filtered_events[max(0, min(self.selected_index, len(self.filtered_events) - 1))]

    @property
    def current_event(self) -> Optional[AnchoredEvent]:
        return self._current_event()

    def _resolve_end_anchor_label(self, ev: AnchoredEvent, short: bool) -> str:
        end_w_id = getattr(ev, "end_anchor_word_id", None)
        if not end_w_id:
            return ""
        _, end_ln, end_w = self.ctrl.audio_engine.find_word_by_id(self.ctrl.project, end_w_id)
        end_spk = getattr(end_ln, "speaker", "") if end_ln else ""
        if short:
            end_spk = format_speaker_group_short(end_spk) if end_spk else ""
            return f"Saída em '{end_w.text}' ({end_spk})" if end_w else f"Saída em '{end_w_id}'"
        return f", Saída na palavra '{end_w.text}' ({end_spk})" if end_w else f", Saída em '{end_w_id}'"

    def format_event_speech(self, ev: AnchoredEvent, index: Optional[int] = None) -> str:
        _, _, spk, w_txt = self._resolve_event_anchor_info(ev)
        end_lbl = self._resolve_end_anchor_label(ev, short=True)
        return build_event_speech(ev, format_speaker_group_short(spk), w_txt, end_lbl, index, len(self.filtered_events))

    def format_event_details_speech(self, ev: AnchoredEvent, index: Optional[int] = None) -> str:
        _, _, spk, w_txt = self._resolve_event_anchor_info(ev)
        end_str = self._resolve_end_anchor_label(ev, short=False)
        return build_event_details_speech(ev, spk, w_txt, end_str, index, len(self.filtered_events))

    def _on_filter_text(self, event: wx.CommandEvent) -> None: _nav_act.on_filter_text(self, event)
    def _on_filter_key_down(self, event: wx.KeyEvent) -> None: _nav_act.on_filter_key_down(self, event)
    def _on_char_hook(self, event: wx.KeyEvent) -> None: _nav_act.on_events_char_hook(self, event)

    def _on_list_char(self, event: wx.KeyEvent) -> None:
        if event.GetKeyCode() == wx.WXK_TAB:
            event.Skip()

    def _move_selection(self, step: int) -> None: _nav_act.move_selection(self, step)
    def _on_list_key_down(self, event: wx.KeyEvent) -> None: _nav_act.on_list_key_down(self, event)
    def _toggle_loop_selected(self) -> None: _in_act.toggle_loop_selected(self)
    def _toggle_mute_selected(self) -> None: _in_act.toggle_mute_selected(self)
    def _schedule_debounced_preview(self, event_id: str) -> None: _in_act.schedule_debounced_preview(self, event_id)
    def _cancel_debounced_preview(self) -> None: _in_act.cancel_debounced_preview(self)
    def _toggle_context_playback_selected(self) -> None: _in_act.toggle_context_playback_selected(self)
    def _adjust_gain_selected(self, delta_db: float) -> None: _in_act.adjust_gain_selected(self, delta_db)
    def _adjust_pan_selected(self, delta_pan: float, is_end: bool = False) -> None: _in_act.adjust_pan_selected(self, delta_pan, is_end)
    def _adjust_offset_selected(self, delta_ms: int) -> None: _in_act.adjust_offset_selected(self, delta_ms)
    def _show_cycle_dropdown(self, title: str, items: List[CycleDropdownItem], init_idx: int, on_select: Any, spoken_msg: Optional[List[str]] = None) -> None: _dd_act.show_cycle_dropdown(self, title, items, init_idx, on_select, spoken_msg)
    def _open_offset_dropdown(self) -> None: _dd_act.open_offset_dropdown(self)
    def _toggle_entry_mode_selected(self) -> None: _in_act.toggle_entry_mode_selected(self)
    def _cycle_offset_selected(self, step: int) -> None: _dd_act.cycle_offset_selected(self, step)
    def _open_entry_mode_dropdown(self) -> None: _dd_act.open_entry_mode_dropdown(self)
    def _cycle_layer_selected(self, step: int) -> None: _dd_act.cycle_layer_selected(self, step)
    def _open_layer_dropdown(self) -> None: _dd_act.open_layer_dropdown(self)
    def _cycle_fade_in_selected(self, direction: int) -> None: _dd_act.cycle_fade_in_selected(self, direction)
    def _cycle_fade_out_selected(self, direction: int) -> None: _dd_act.cycle_fade_out_selected(self, direction)
    def _open_fade_in_dropdown(self) -> None: _dd_act.open_fade_in_dropdown(self)
    def _open_fade_out_dropdown(self) -> None: _dd_act.open_fade_out_dropdown(self)
    def _open_exit_point_dropdown(self) -> None: _exit_act.open_exit_point_dropdown(self)
    def _preview_selected(self) -> None: _in_act.preview_selected(self)
    def _delete_selected(self) -> None: _in_act.delete_selected(self)
    def _open_add_file_dialog(self) -> None: _exit_act.open_add_file_dialog(self)
    def _open_generate_sfx_dialog(self) -> None: _exit_act.open_generate_sfx_dialog(self)
    def _open_vst_for_selected(self) -> None: _exit_act.open_vst_for_selected(self)
    def _nudge_offset_ms_selected(self, delta_ms: int) -> None: _in_act.nudge_offset_ms_selected(self, delta_ms)
    def _open_surgical_editor_selected(self) -> None: _exit_act.open_surgical_editor_selected(self)

    def _jump_to_selected_and_close(self) -> None:
        ev = self._current_event()
        if not ev:
            self._close_cancel()
            return
        lid, wid, spk, w_txt = self._resolve_event_anchor_info(ev)
        self.jump_target = (ev.id, lid, wid, f"{ev.name} na palavra '{w_txt}' ({spk})")
        self.EndModal(wx.ID_OK) if self.IsModal() else self.Close()
        self._restore_origin_focus()

    def _close_cancel(self) -> None:
        self.EndModal(wx.ID_CANCEL) if self.IsModal() else self.Close()
        self._restore_origin_focus()
        self.ctrl.announce("Gerenciador de efeitos da cena fechado.", assertive=True)

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        self._cancel_debounced_preview()
        if not self.open_vst_for_event_id:
            self._restore_origin_focus()
        event.Skip()

    def _restore_origin_focus(self) -> None:
        self._cancel_debounced_preview()
        if getattr(self, "_origin_restored", False):
            return
        self._origin_restored = True
        self.ctrl.record_telemetry(
            "FOCUS_CHANGE", "Gerenciador de Efeitos da Cena fechado; foco restaurado ao Roteiro Vivo",
            active_element_id=self.origin_element_id,
        )
        schedule_safe_focus(self.origin_control)

    def _on_context_menu(self, _event: wx.ContextMenuEvent) -> None: _exit_act.show_events_context_menu(self)
