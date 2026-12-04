# Role: controller
"""Composição dos métodos de ação e despacho de teclado do Roteiro Vivo."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple
import wx

from ui_wx.panels.script import context_menu_actions as ctx_act
from ui_wx.panels.script import generation_actions as gen_act
from ui_wx.panels.script import key_audio_timing_handler as key_aud
from ui_wx.panels.script import key_editing_dialogs_handler as key_edt
from ui_wx.panels.script import key_nav_selection_handler as key_nav
from ui_wx.panels.script import line_dialog_actions as dlg_act
from ui_wx.panels.script import line_edit_actions as edt_act
from ui_wx.panels.script import scene_events_and_manager_actions as scn_act
from ui_wx.panels.script import search_and_jump_actions as srch_act
from ui_wx.panels.script import voice_and_quality_actions as vq_act
from ui_wx.panels.script import vst_playback_and_hygiene_actions as vst_act


class ScriptActionsMixin:
    """Mixin que conecta o painel do Roteiro Vivo aos submódulos controladores de ação."""

    def _on_key_down(self, event: wx.KeyEvent) -> None:
        self.handle_key_event(
            key_code=event.GetKeyCode(),
            unicode_key=event.GetUnicodeKey(),
            ctrl=event.ControlDown(),
            alt=event.AltDown(),
            shift=event.ShiftDown(),
            is_repeat=event.IsAutoRepeat(),
            raw_event=event,
        )

    def handle_key_event(
        self,
        key_code: int,
        unicode_key: int = 0,
        ctrl: bool = False,
        alt: bool = False,
        shift: bool = False,
        is_repeat: bool = False,
        raw_event: Optional[wx.KeyEvent] = None,
    ) -> bool:
        """Processa teclas do Roteiro Vivo mantendo precedência exata. Retorna True se consumiu."""
        ch = chr(unicode_key).lower() if unicode_key and 32 <= unicode_key <= 126 else ""
        if not ch and 32 <= key_code <= 126:
            ch = chr(key_code).lower()

        cur_line = self.current_line
        cur_scene = self.current_scene
        resolved = self.resolve_selection(self.selection)
        cur_g = self.current_global_idx
        ctx: Dict[str, Any] = {
            "key_code": key_code,
            "ch": ch,
            "ctrl": ctrl,
            "alt": alt,
            "shift": shift,
            "is_repeat": is_repeat,
            "cur_line": cur_line,
            "cur_scene": cur_scene,
            "cur_word": self.current_word,
            "words": cur_line.words if cur_line else [],
            "lines": cur_scene.lines if cur_scene else [],
            "flat": self.flat_lines,
            "cur_g": cur_g,
            "resolved": resolved,
            "inside": self.is_inside_selection(cur_g, self.word_idx, resolved),
        }
        if key_nav.handle_nav_selection_key(self, ctx):
            return True
        if key_aud.handle_audio_timing_key(self, ctx):
            return True
        if key_edt.handle_editing_dialogs_key(self, ctx):
            return True
        if raw_event is not None:
            raw_event.Skip()
        return False

    def trigger_generation(self, force_new: bool = False) -> None:
        gen_act.trigger_generation(self, force_new=force_new)

    def _open_speaker_dropdown_for_generation(self, line: Any, segment: Optional[Tuple[str, str, str]], force_new: bool) -> None:
        gen_act.open_speaker_dropdown_for_generation(self, line, segment, force_new)

    def delete_lines_with_ripple(self, target_ids: List[str]) -> None:
        edt_act.delete_lines_with_ripple(self, target_ids)

    def announce_line_comment(self) -> None:
        edt_act.announce_line_comment(self)

    def merge_current_or_selected_lines(self) -> None:
        edt_act.merge_current_or_selected_lines(self)

    def open_insert_lines_dialog(self, position: str = "after", initial_text: Optional[str] = None) -> None:
        dlg_act.open_insert_lines_dialog(self, position=position, initial_text=initial_text)

    def open_line_edit_dialog(self) -> None:
        dlg_act.open_line_edit_dialog(self)

    def open_speaker_edit_dialog(self) -> None:
        dlg_act.open_speaker_edit_dialog(self)

    def open_paste_script_dialog(self) -> None:
        dlg_act.open_paste_script_dialog(self)

    def open_voice_tracks_dialog(self) -> None:
        vq_act.open_voice_tracks_dialog(self)

    def open_voice_catalog_dialog(self, initial_tab: str = "MY_VOICES", initial_query: str = "", initial_prompt: str = "") -> None:
        vq_act.open_voice_catalog_dialog(self, initial_tab=initial_tab, initial_query=initial_query, initial_prompt=initial_prompt)

    def cycle_quality_mode(self, direction: int = 1, explicit_mode: Optional[str] = None) -> None:
        vq_act.cycle_quality_mode(self, direction=direction, explicit_mode=explicit_mode)

    def _open_quality_dropdown(self) -> None:
        vq_act.open_quality_dropdown(self)

    def _open_spatial_dropdown(self) -> None:
        vq_act.open_spatial_dropdown(self)

    def _open_chorus_dropdown(self) -> None:
        vq_act.open_chorus_dropdown(self)

    def _resolve_scene_event_target(self, cur_scene: Any, ev: Any) -> Tuple[Optional[int], Optional[Any], Optional[int], Optional[Any]]:
        return scn_act.resolve_scene_event_target(cur_scene, ev)

    def _focus_scene_event(self, ev_idx: int) -> None:
        scn_act.focus_scene_event(self, ev_idx)

    def remove_anchored_sfx_at_cursor(self) -> None:
        scn_act.remove_anchored_sfx_at_cursor(self)

    def _open_markers_dropdown(self) -> None:
        scn_act.open_markers_dropdown(self)

    def open_scene_manager_dialog(self, origin_control: Optional[wx.Window] = None, origin_element_id: Optional[str] = None) -> bool:
        return scn_act.open_scene_manager_dialog(self, origin_control=origin_control, origin_element_id=origin_element_id)

    def set_exit_anchor_point_at_cursor(self) -> None:
        scn_act.set_exit_anchor_point_at_cursor(self)

    def open_unified_search_dialog(self) -> None:
        srch_act.open_unified_search_dialog(self)

    def jump_to_search_result(self, match: Dict[str, Any], announce: bool = True) -> None:
        srch_act.jump_to_search_result(self, match, announce=announce)

    def navigate_search_occurrences(self, direction: int = 1) -> None:
        srch_act.navigate_search_occurrences(self, direction=direction)

    def select_all_lines_for_speaker(self, speaker: str) -> None:
        srch_act.select_all_lines_for_speaker(self, speaker)

    def open_jump_direct_dialog(self) -> None:
        srch_act.open_jump_direct_dialog(self)

    def jump_direct(self, target: Dict[str, Any]) -> None:
        srch_act.jump_direct(self, target)

    def _open_vst_target(self, target_type: str, target_id: str, empty_msg: str, select_painter: bool) -> None:
        vst_act.open_vst_target(self, target_type, target_id, empty_msg, select_painter)

    def focus_vst_for_character(self, select_painter: bool = False) -> None:
        vst_act.focus_vst_for_character(self, select_painter=select_painter)

    def trigger_contextual_space_playback(self, loop: bool = False, ctrl: bool = False) -> bool:
        return vst_act.trigger_contextual_space_playback(self, loop=loop, ctrl=ctrl)

    def focus_vst_for_line(self, select_painter: bool = False) -> None:
        vst_act.focus_vst_for_line(self, select_painter=select_painter)

    def open_automation_keyframe_dialog(self) -> None:
        vst_act.open_automation_keyframe_dialog(self)

    def open_publication_metadata_dialog(self) -> None:
        vst_act.open_publication_metadata_dialog(self)

    def cycle_line_hygiene(self, direction: int = 1, explicit_mode: Optional[str] = None) -> None:
        vst_act.cycle_line_hygiene(self, direction=direction, explicit_mode=explicit_mode)

    def _open_hygiene_dropdown(self) -> None:
        vst_act.open_hygiene_dropdown(self)

    def _on_context_menu(self, event: wx.ContextMenuEvent) -> None:
        ctx_act.show_script_context_menu(self, event)
