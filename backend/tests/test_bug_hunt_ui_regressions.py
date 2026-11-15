# Role: policy
"""Testes de regressão wxPython (Wave 2 Bug Hunt) para bugs reais de UI, foco e atalhos."""

from __future__ import annotations

import copy
import sys
import time
from typing import Any, List
import pytest
import wx

import backend.main as bm
from backend.models.project import ProjectModel, StemLayer
from ui_wx.controller import StudioController
from ui_wx.dialogs.command_palette_dialog import CommandPaletteDialog
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownDialog, CycleDropdownItem
from ui_wx.dialogs.ducking_config_dialog import DuckingConfigDialog
from ui_wx.dialogs.fx_presets_dialog import FxChainPresetsDialog
from ui_wx.dialogs.project_dialogs import LineEditDialog, NewProjectDialog, OpenProjectDialog, SpeakerEditDialog
from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog
from ui_wx.dialogs.scene_manager_dialog import SceneManagerDialog
from ui_wx.dialogs.voice_catalog_dialog import VoiceCatalogDialog
from ui_wx.dialogs.voice_filter_dialog import VoiceFilterDialog
from ui_wx.dialogs.voice_profile_dialog import VoiceProfileBuilderDialog
from ui_wx.dialogs.voice_regen_dialog import VoiceChangeRegenDialog
from ui_wx.dialogs.voice_tracks_dialog import VoiceTracksDialog
from ui_wx.main_frame import EchosphereMainFrame


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    return wx.App.Get() or wx.App(redirect=False)


@pytest.fixture(scope="module")
def studio_env(wx_app: wx.App):
    orig_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo, orig_redo = copy.deepcopy(bm.state.undo_stack), copy.deepcopy(bm.state.redo_stack)
    last_proj_file = bm.BASE_DIR / "data" / "last_project.json"
    orig_last_proj = last_proj_file.read_bytes() if last_proj_file.exists() else None

    bm.state.open_project("demo")
    bm.state.current_project_path = None
    bm.state.undo_stack.clear()
    bm.state.redo_stack.clear()
    bm.state.telemetry.set_enabled(True, reason="Bug Hunt UI Regression Suite")

    ctrl = StudioController(app_state=bm.state)
    ctrl.run_generation_sync = True
    frame = EchosphereMainFrame(parent=None, controller=ctrl, debug_mode=True)
    yield frame, ctrl

    try:
        frame.Destroy()
        wx.YieldIfNeeded()
    except Exception:
        pass
    bm.state.project = ProjectModel.model_validate(orig_dump)
    bm.state.current_project_path = orig_path
    bm.state.undo_stack, bm.state.redo_stack = orig_undo, orig_redo
    if orig_last_proj is not None:
        last_proj_file.write_bytes(orig_last_proj)
    elif last_proj_file.exists():
        last_proj_file.unlink(missing_ok=True)


def _fire_char(win: wx.Window, key_code: int) -> wx.KeyEvent:
    evt = wx.KeyEvent(wx.wxEVT_CHAR)
    evt.SetKeyCode(key_code)
    evt.ResumePropagation(0)
    win.GetEventHandler().ProcessEvent(evt)
    return evt


def test_bug11a_timer_tick_syncs_speaker_playing_false_when_playback_ends(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    ctrl.project.is_playing = True
    ctrl.speaker.set_context(is_playing=True, smart_ducking=True)
    monkeypatch.setattr(ctrl, "is_currently_playing", lambda: (setattr(ctrl.project, "is_playing", False) or False))
    frame._on_timer_tick(wx.CommandEvent(wx.wxEVT_TIMER))
    assert ctrl.project.is_playing is False
    assert ctrl.speaker.is_playing is False


def test_bug11b_menubar_avoids_global_steal_accels_and_ctrl_slash_ignored(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, _ = studio_env
    mb = frame.GetMenuBar()
    assert mb is not None
    forbidden = []
    for m_idx in range(mb.GetMenuCount()):
        for item in mb.GetMenu(m_idx).GetMenuItems():
            lbl = item.GetItemLabel()
            if "\t" in lbl and lbl.split("\t", 1)[1].strip().lower() in ("insert", "shift+insert", "ctrl+tab", "ctrl+p"):
                forbidden.append(lbl)
    assert forbidden == []

    opened: List[bool] = []
    monkeypatch.setattr(frame, "open_command_palette", lambda *a, **k: opened.append(True))
    evt = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    evt.SetKeyCode(ord("/"))
    evt.SetUnicodeKey(ord("/"))
    evt.SetControlDown(True)
    frame._on_char_hook(evt)
    assert opened == []


def test_bug12a_voice_filter_dialog_focus_restore_tab_buttons_and_no_modifier_telemetry(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    import ui_wx.dialogs.voice_filter_dialog as vfd

    scheduled: List[Any] = []
    monkeypatch.setattr(vfd, "schedule_safe_focus", lambda win, **kw: scheduled.append(win))
    recorded: List[int] = []
    monkeypatch.setattr(ctrl, "record_key_press", lambda code, **kw: recorded.append(code))

    origin = wx.TextCtrl(frame)
    dlg = VoiceFilterDialog(frame, ctrl, "MY_VOICES", 0, 0, 0, 0, 0, origin_control=origin)
    try:
        mod_evt = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        mod_evt.SetKeyCode(wx.WXK_CONTROL)
        dlg._on_char_hook(mod_evt)
        assert recorded == []

        last_lb = dlg.filter_lists[-1][0]
        tab_evt = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        tab_evt.SetKeyCode(wx.WXK_TAB)
        dlg._on_list_key_down(tab_evt, last_lb, dlg.filter_lists[-1][1], dlg.filter_lists[-1][2])
        assert tab_evt.GetSkipped() is True

        scheduled.clear()
        dlg._apply_and_close()
        assert origin in scheduled
    finally:
        dlg.Destroy()
        origin.Destroy()


def test_bug12b_voice_regen_dialog_origin_control_tab_and_telemetry(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    import ui_wx.dialogs.voice_regen_dialog as vrd

    scheduled: List[Any] = []
    monkeypatch.setattr(vrd, "schedule_safe_focus", lambda win, **kw: scheduled.append(win))
    recorded: List[int] = []
    monkeypatch.setattr(ctrl, "record_key_press", lambda code, **kw: recorded.append(code))

    origin = wx.TextCtrl(frame)
    dlg = VoiceChangeRegenDialog(frame, ctrl, "NARRADOR", "Voz X", 2, origin_control=origin)
    try:
        assert _fire_char(dlg.listbox, wx.WXK_TAB).GetSkipped() is True
        k_evt = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
        k_evt.SetKeyCode(wx.WXK_DOWN)
        dlg._on_char_hook(k_evt)
        assert wx.WXK_DOWN in recorded

        scheduled.clear()
        dlg._cancel()
        assert origin in scheduled
    finally:
        dlg.Destroy()
        origin.Destroy()


def test_bug12c_dialogs_allow_tab_out_of_lists_and_protect_cancel_from_enter(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    dlg_duck = DuckingConfigDialog(frame, ctrl, StemLayer.AMBIENCE, origin_control=frame)
    assert _fire_char(dlg_duck.list_ctrl, wx.WXK_TAB).GetSkipped() is True
    dlg_duck.Destroy()

    dlg_vc = VoiceCatalogDialog(frame, ctrl, origin_control=frame)
    assert _fire_char(dlg_vc.my_list_ctrl, wx.WXK_TAB).GetSkipped() is True
    assert _fire_char(dlg_vc.comm_list_ctrl, wx.WXK_TAB).GetSkipped() is True
    dlg_vc.Destroy()

    ret = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    ret.SetKeyCode(wx.WXK_RETURN)
    dlg_open = OpenProjectDialog(frame, ctrl, origin_control=frame)
    assert _fire_char(dlg_open.listbox, wx.WXK_TAB).GetSkipped() is True

    cases = [
        (dlg_open, "_confirm", dlg_open.FindWindowById(wx.ID_CANCEL)),
        (d_new := NewProjectDialog(frame, ctrl, origin_control=frame), "_confirm", d_new.FindWindowById(wx.ID_CANCEL)),
        (d_cyc := CycleDropdownDialog(frame, ctrl, "T", [CycleDropdownItem(id="1", label="U")], origin_control=frame), "_confirm_selection", d_cyc.btn_cancel),
        (d_pal := CommandPaletteDialog(frame, ctrl, origin_control=frame), "_execute", d_pal.btn_close),
    ]
    for dlg, confirm_attr, cancel_btn in cases:
        called: List[bool] = []
        monkeypatch.setattr(dlg, confirm_attr, lambda c=called: c.append(True))
        cancel_btn.SetFocus()
        dlg._on_char_hook(ret)
        assert called == []
        dlg.Destroy()


def test_bug12d_dialogs_tolerate_destroyed_origin_and_fast_teardown(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    line, scene = ctrl.get_all_scenes()[0].lines[0], ctrl.get_all_scenes()[0]
    timer_errors, dead_focus_calls, orig_hook = [], [], sys.excepthook

    def _dead_origin(tag: str = "destroyed") -> wx.TextCtrl:
        w = wx.TextCtrl(frame)
        w.Destroy()
        if tag == "destroyed":
            wx.YieldIfNeeded()
        else:
            monkeypatch.setattr(w, "SetFocus", lambda: dead_focus_calls.append(tag))
        return w

    dlgs = [
        DuckingConfigDialog(frame, ctrl, StemLayer.AMBIENCE, origin_control=_dead_origin("ducking")),
        NewProjectDialog(frame, ctrl, origin_control=_dead_origin("new_proj")),
        OpenProjectDialog(frame, ctrl, origin_control=_dead_origin("open_proj")),
        LineEditDialog(frame, ctrl, line, origin_control=_dead_origin("line_edit")),
        SpeakerEditDialog(frame, ctrl, line, origin_control=_dead_origin("spk_edit")),
        CycleDropdownDialog(frame, ctrl, "Test", [CycleDropdownItem(id="1", label="Um")], origin_control=_dead_origin("cycle")),
        CommandPaletteDialog(frame, ctrl, origin_control=_dead_origin("cmd_pal")),
        FxChainPresetsDialog(frame, ctrl, StemLayer.VOICES, origin_control=_dead_origin("fx_presets")),
        SceneEventsManagerDialog(frame, ctrl, scene=scene, origin_control=_dead_origin("scene_events")),
        SceneManagerDialog(frame, ctrl, origin_control=_dead_origin("scene_mgr")),
        VoiceCatalogDialog(frame, ctrl, origin_control=_dead_origin("voice_cat")),
        VoiceProfileBuilderDialog(frame, ctrl, origin_control=_dead_origin("voice_prof")),
        VoiceTracksDialog(frame, ctrl, line_id=line.id, origin_control=_dead_origin("voice_tracks")),
        NewProjectDialog(frame, ctrl, origin_control=_dead_origin("destroyed")),
    ]
    sys.excepthook = lambda et, ev, tb: timer_errors.append((et, ev))
    try:
        for dlg in dlgs:
            fn = getattr(dlg, "_cancel", None) or getattr(dlg, "_close_dialog", None) or getattr(dlg, "_close_cancel", None) or getattr(dlg, "_on_close", None)
            if fn is not None:
                try:
                    fn()
                except TypeError:
                    fn(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
            dlg.Destroy()
        deadline = time.monotonic() + 0.08
        while time.monotonic() < deadline:
            wx.YieldIfNeeded()
            time.sleep(0.01)
    finally:
        sys.excepthook = orig_hook
    assert timer_errors == [] and dead_focus_calls == []
