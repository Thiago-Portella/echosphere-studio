# Role: controller
"""Roteador global de teclado (EVT_CHAR_HOOK), guardas de foco e telemetria de latência."""

from __future__ import annotations

import sys
import time
from typing import TYPE_CHECKING, Any, Optional
import wx

from ui_wx.focus_guard import is_auto_repeat, safe_focus, wx_keycode_to_name

if TYPE_CHECKING:
    from ui_wx.main_frame import EchosphereMainFrame

_DEFAULT_MODIFIER_KEYCODES = {wx.WXK_SHIFT, wx.WXK_CONTROL, wx.WXK_ALT, wx.WXK_WINDOWS_LEFT, wx.WXK_WINDOWS_RIGHT}


def _resolve(name: str, fallback: Any) -> Any:
    facade = sys.modules.get("ui_wx.main_frame")
    return getattr(facade, name, fallback) if facade is not None else fallback


def is_focus_in_modal_dialog(focused: Optional[wx.Window], event_obj: Optional[Any] = None) -> bool:
    for candidate in (focused, event_obj if isinstance(event_obj, wx.Window) else None):
        win = candidate
        while win is not None:
            if isinstance(win, wx.Dialog):
                return True
            win = win.GetParent()
    for top in wx.GetTopLevelWindows():
        if isinstance(top, wx.Dialog) and top.IsShown() and (top.IsModal() or top.IsActive()):
            return True
    return False


def is_focus_in_text_input(focused: Optional[wx.Window]) -> bool:
    return isinstance(focused, wx.TextCtrl)


def record_key_dispatch_perf(frame: EchosphereMainFrame, key_name: Optional[str], t0: float) -> None:
    dt_ms = (time.perf_counter() - t0) * 1000.0
    if dt_ms >= 20.0 and hasattr(frame.controller.state.telemetry, "record_perf_sample"):
        frame.controller.state.telemetry.record_perf_sample(f"KEY_{key_name or 'CMD'}", dt_ms, max_tick_ms=dt_ms)


def handle_main_frame_char_hook(frame: EchosphereMainFrame, event: wx.KeyEvent) -> None:
    code = event.GetKeyCode()
    mod_codes = _resolve("MODIFIER_KEYCODES", _DEFAULT_MODIFIER_KEYCODES)
    if code in mod_codes:
        event.Skip()
        return

    ctrl = event.ControlDown()
    shift = event.ShiftDown()
    alt = event.AltDown()
    is_repeat = _resolve("is_auto_repeat", is_auto_repeat)(event)
    focused = wx.Window.FindFocus()
    uni = event.GetUnicodeKey()

    key_name_fn = _resolve(
        "keycode_to_name",
        lambda c, u=0: wx_keycode_to_name(c, unicode_key=u, preserve_ascii_case=True),
    )
    key_name = key_name_fn(code, uni)
    if key_name:
        frame.controller.record_key_press(
            key_name=key_name,
            code=key_name,
            ctrl=ctrl,
            alt=alt,
            shift=shift,
            is_repeat=is_repeat,
        )

    if (
        code == ord("Z")
        and ctrl
        and shift
        and not alt
        and not is_repeat
        and not frame._is_focus_in_modal_dialog(focused, event.GetEventObject())
    ):
        from ui_wx.studio_pro_actions import open_undo_history_dialog
        open_undo_history_dialog(frame)
        return
    if code == wx.WXK_F12 and not ctrl and not alt and not shift:
        if not is_repeat:
            frame.controller.flag_user_bug(f"Acionado via F12 no painel {frame.controller.active_panel}")
        return

    if frame._is_focus_in_modal_dialog(focused, event.GetEventObject()):
        event.Skip()
        return

    in_text = frame._is_focus_in_text_input(focused)

    if code == wx.WXK_F1 and not alt and not ctrl:
        if not is_repeat:
            frame.open_user_manual_dialog() if shift else frame.announce_context_help()
        return

    if code == ord("D") and ctrl and shift and not alt:
        if not is_repeat:
            frame.controller.toggle_telemetry()
        return

    if alt and not ctrl and not shift and code == ord("M"):
        if not is_repeat:
            frame.script_panel.open_publication_metadata_dialog()
        return

    if alt and not ctrl and not shift and ord("1") <= code <= ord("5"):
        if is_repeat:
            return
        panel_hotkey_map = {ord("1"): "SCRIPT", ord("3"): "MIXER", ord("4"): "VST_RACK", ord("5"): "SETTINGS"}
        if code == ord("2"):
            frame._open_unified_sfx_manager()
            return
        target_pid = panel_hotkey_map.get(code)
        if target_pid:
            frame.switch_to_panel(target_pid, announce=True)
        return

    if code == wx.WXK_F6 and not alt:
        if is_repeat:
            return
        if ctrl:
            frame.open_panel_dropdown()
        else:
            frame.cycle_panel(-1 if shift else 1)
        return

    if not in_text:
        t_dispatch0 = time.perf_counter()
        handled_panel = False
        if code == wx.WXK_F9 and not ctrl and not alt and not shift and not is_repeat:
            from ui_wx.studio_pro_actions import open_preflight_dialog
            open_preflight_dialog(frame)
            handled_panel = True
        elif ctrl and not alt and not shift:
            ctrl_map = {
                ord("Z"): frame.controller.undo,
                ord("Y"): frame.controller.redo,
                ord("S"): frame.controller.save_project,
                ord("N"): frame.open_new_project_dialog,
                ord("O"): frame.open_project_dialog,
                ord("E"): frame.open_export_dialog,
                ord("P"): frame.open_voice_profile_builder,
            }
            if code in ctrl_map:
                if not is_repeat:
                    ctrl_map[code]()
                handled_panel = True
        if handled_panel:
            frame._record_key_dispatch_perf(key_name, t_dispatch0)
            return

        if (code in (ord("/"), wx.WXK_DIVIDE) or uni == ord("/")) and not ctrl and not alt and not shift:
            if not is_repeat:
                frame.open_command_palette()
            return

        if code == wx.WXK_F10 and not ctrl and not alt:
            event.Skip()
            return

        safe_focus_fn = _resolve("safe_focus", safe_focus)

        if frame.controller.active_panel == "SCRIPT":
            is_script_alt = alt and (
                code in (wx.WXK_UP, wx.WXK_DOWN, wx.WXK_LEFT, wx.WXK_RIGHT)
                or (32 <= code <= 126 and chr(code).lower() in ("e", "l", "v", "c"))
            )
            if alt and not is_script_alt:
                event.Skip()
                return
            if code in (wx.WXK_SPACE, wx.WXK_TAB) or focused != frame.script_panel.list_ctrl:
                if not alt and frame.script_panel.list_ctrl and focused in (frame, frame.notebook, frame.script_panel):
                    safe_focus_fn(frame.script_panel.list_ctrl)
                if frame.script_panel.handle_key_event(
                    key_code=code, unicode_key=uni, ctrl=ctrl, alt=alt, shift=shift, is_repeat=is_repeat
                ):
                    frame._record_key_dispatch_perf(key_name, t_dispatch0)
                    return

        if frame.controller.active_panel == "SETTINGS":
            if isinstance(focused, (wx.Button, wx.CheckBox, wx.Choice, wx.TextCtrl)) and code != wx.WXK_ESCAPE:
                event.Skip()
                return
            if code == wx.WXK_TAB and not ctrl and not alt and focused == frame.settings_panel.list_ctrl:
                event.Skip()
                return
            if not alt and frame.settings_panel.list_ctrl and focused in (frame, frame.notebook, frame.settings_panel):
                safe_focus_fn(frame.settings_panel.list_ctrl)
            if frame.settings_panel.handle_key_event(
                key_code=code, ctrl=ctrl, alt=alt, shift=shift, is_repeat=is_repeat
            ):
                frame._record_key_dispatch_perf(key_name, t_dispatch0)
                return

        if (
            code == wx.WXK_SPACE
            and not alt
            and frame.controller.active_panel not in ("SCRIPT", "SETTINGS")
            and not isinstance(focused, (wx.Button, wx.CheckBox, wx.Choice, wx.TextCtrl))
        ):
            if not is_repeat:
                frame.script_panel.trigger_contextual_space_playback(loop=shift, ctrl=ctrl)
                frame._record_key_dispatch_perf(key_name, t_dispatch0)
            return

    event.Skip()
