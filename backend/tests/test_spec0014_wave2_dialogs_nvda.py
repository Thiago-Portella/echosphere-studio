# Role: controller
"""Testes da Onda 2 (Spec 0014): Acessibilidade NVDA, Tab livre, Enter/Ctrl+Enter, Delete, type-ahead e EVT_CLOSE nos diálogos."""

from __future__ import annotations

import gc
from pathlib import Path
from typing import Any, List
import pytest
import wx

import backend.main as bm
from backend.models.project import AnchoredEvent, StemLayer
from ui_wx.controller import StudioController
from ui_wx.main_frame import EchosphereMainFrame

import ui_wx.dialogs.add_sfx_file_dialog as add_sfx_mod
import ui_wx.dialogs.automation_keyframe_dialog as auto_mod
import ui_wx.dialogs.command_palette_dialog as pal_mod
import ui_wx.dialogs.cycle_dropdown_dialog as cyc_mod
import ui_wx.dialogs.ducking_config_dialog as duck_mod
import ui_wx.dialogs.export_dialog as exp_mod
import ui_wx.dialogs.fx_presets_dialog as fx_mod
import ui_wx.dialogs.generate_sfx_dialog as gen_mod
import ui_wx.dialogs.jump_dialog as jump_mod
import ui_wx.dialogs.scene_events_dialog as ev_mod
import ui_wx.dialogs.scene_manager_dialog as sm_mod
import ui_wx.dialogs.sfx_surgical_dialog as surg_mod
import ui_wx.dialogs.studio_diagnostics_dialogs as diag_mod
import ui_wx.dialogs.unified_search_dialog as search_mod
import ui_wx.focus_guard as fg_mod


@pytest.fixture()
def studio_env():
    prev_proj = bm.state.project
    prev_path = bm.state.current_project_path
    app = wx.App.Get() or wx.App(False)
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    ctrl = StudioController(app_state=bm.state)
    frame = EchosphereMainFrame(parent=None, controller=ctrl, debug_mode=False)
    try:
        yield frame, ctrl
    finally:
        if getattr(frame, "timer", None) and frame.timer.IsRunning():
            frame.timer.Stop()
        frame.Destroy()
        wx.YieldIfNeeded()
        bm.state.project = prev_proj
        bm.state.current_project_path = prev_path
        gc.collect()


def _make_key(
    evt_type: int,
    code: int,
    *,
    ctrl: bool = False,
    shift: bool = False,
    alt: bool = False,
    repeat: bool = False,
    unicode_key: int = 0,
    obj: Any = None,
) -> wx.KeyEvent:
    evt = wx.KeyEvent(evt_type)
    evt.SetKeyCode(code)
    if unicode_key:
        evt.SetUnicodeKey(unicode_key)
    evt.SetControlDown(ctrl)
    evt.SetShiftDown(shift)
    evt.SetAltDown(alt)
    if repeat and hasattr(evt, "m_isRepeat"):
        evt.m_isRepeat = True
    if obj is not None:
        evt.SetEventObject(obj)
    return evt


def _fire_char(widget: wx.Window, code: int, unicode_key: int = 0) -> wx.KeyEvent:
    evt = _make_key(wx.wxEVT_CHAR, code, unicode_key=unicode_key, obj=widget)
    evt.Skip(False)
    widget.GetEventHandler().ProcessEvent(evt)
    return evt


def test_wave2_add_sfx_file_dialog_focus_choice_and_evt_close(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    scheduled: List[Any] = []
    monkeypatch.setattr(add_sfx_mod, "schedule_safe_focus", lambda win, delay_ms=30, **kw: scheduled.append((win, delay_ms)))
    monkeypatch.setattr(fg_mod, "schedule_safe_focus", lambda win, delay_ms=30, **kw: scheduled.append((win, delay_ms)))

    origin = wx.TextCtrl(frame)
    sc0 = ctrl.get_all_scenes()[0]
    wid = sc0.lines[0].words[0].id
    dlg = add_sfx_mod.AddSfxFileDialog(frame, ctrl, word_id=wid, origin_control=origin)
    try:
        assert "Adicionar Efeito Sonoro" in ctrl.speaker.last_announcement
        assert (dlg.txt_path, 30) in scheduled

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.choice_layer))
        ent_evt = _make_key(wx.wxEVT_CHAR_HOOK, wx.WXK_RETURN)
        ent_evt.Skip(False)
        dlg._on_char_hook(ent_evt)
        assert ent_evt.GetSkipped() is True
        assert dlg.anchored_event is None

        scheduled.clear()
        dlg.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert any(w is origin and d == 30 for w, d in scheduled)
    finally:
        dlg.Destroy()
        origin.Destroy()


def test_wave2_fx_presets_dialog_enter_saves_and_only_delete_removes(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    scheduled: List[Any] = []
    monkeypatch.setattr(fx_mod, "schedule_safe_focus", lambda win, delay_ms=30, **kw: scheduled.append((win, delay_ms)))

    origin = wx.TextCtrl(frame)
    dlg = fx_mod.FxChainPresetsDialog(frame, ctrl, StemLayer.VOICES, origin_control=origin, focus_save_input=True)
    saved_id = None
    try:
        assert _fire_char(dlg.list_ctrl, wx.WXK_TAB).GetSkipped() is True

        dlg.txt_name.SetValue("Preset Wave2 Enter")
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.txt_name))
        ent_evt = _make_key(wx.wxEVT_CHAR_HOOK, wx.WXK_RETURN)
        dlg._on_char_hook(ent_evt)
        assert dlg.applied_spoken is None
        created = next((p for p in dlg.presets if p["name"] == "Preset Wave2 Enter"), None)
        assert created is not None
        saved_id = created["id"]

        dlg.selected_index = dlg.presets.index(created)
        back_evt = _make_key(wx.wxEVT_KEY_DOWN, wx.WXK_BACK)
        dlg._on_list_key_down(back_evt)
        assert any(p["id"] == saved_id for p in dlg.presets)

        del_evt = _make_key(wx.wxEVT_KEY_DOWN, wx.WXK_DELETE)
        dlg._on_list_key_down(del_evt)
        assert all(p["id"] != saved_id for p in dlg.presets)
        saved_id = None

        scheduled.clear()
        dlg.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert any(w is origin for w, _ in scheduled)
    finally:
        if saved_id:
            bm.delete_vst_chain_preset(bm.VstPresetDeleteRequest(preset_id=saved_id))
        dlg.Destroy()
        origin.Destroy()


def test_wave2_scene_events_dialog_tab_free_delete_only_and_autorepeat(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    scheduled: List[Any] = []
    monkeypatch.setattr(ev_mod, "schedule_safe_focus", lambda win, delay_ms=30, **kw: scheduled.append((win, delay_ms)))

    sc0 = ctrl.get_all_scenes()[0]
    ev_temp = AnchoredEvent(id="ev-w2-test", name="Sino W2", layer=StemLayer.SFX, asset_path="", anchor_word_id=sc0.lines[0].words[0].id)
    sc0.scene_events.append(ev_temp)
    origin = wx.TextCtrl(frame)
    dlg = ev_mod.SceneEventsManagerDialog(frame, ctrl, scene=sc0, initial_event_id="ev-w2-test", origin_control=origin)
    try:
        assert _fire_char(dlg.list_ctrl, wx.WXK_TAB).GetSkipped() is True
        tab_kd = _make_key(wx.wxEVT_KEY_DOWN, wx.WXK_TAB)
        tab_kd.Skip(False)
        dlg._on_list_key_down(tab_kd)
        assert tab_kd.GetSkipped() is True

        rep_m = _make_key(wx.wxEVT_KEY_DOWN, ord("M"), repeat=True)
        monkeypatch.setattr(rep_m, "IsAutoRepeat", lambda: True)
        prev_mode = ev_temp.entry_mode
        dlg._on_list_key_down(rep_m)
        assert ev_temp.entry_mode == prev_mode

        rep_r = _make_key(wx.wxEVT_KEY_DOWN, ord("R"))
        monkeypatch.setattr(rep_r, "IsAutoRepeat", lambda: True)
        prev_loop = ev_temp.loop_scene
        dlg._on_list_key_down(rep_r)
        assert ev_temp.loop_scene == prev_loop

        rep_sp = _make_key(wx.wxEVT_KEY_DOWN, wx.WXK_SPACE)
        monkeypatch.setattr(rep_sp, "IsAutoRepeat", lambda: True)
        prev_muted = ev_temp.muted
        dlg._on_list_key_down(rep_sp)
        assert ev_temp.muted == prev_muted

        dlg._on_list_key_down(_make_key(wx.wxEVT_KEY_DOWN, wx.WXK_BACK))
        assert any(e.id == "ev-w2-test" for e in sc0.scene_events)

        rep_del = _make_key(wx.wxEVT_KEY_DOWN, wx.WXK_DELETE)
        monkeypatch.setattr(rep_del, "IsAutoRepeat", lambda: True)
        dlg._on_list_key_down(rep_del)
        assert any(e.id == "ev-w2-test" for e in sc0.scene_events)

        dlg._on_list_key_down(_make_key(wx.wxEVT_KEY_DOWN, wx.WXK_DELETE))
        assert all(e.id != "ev-w2-test" for e in sc0.scene_events)

        scheduled.clear()
        dlg.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert any(w is origin for w, _ in scheduled)
    finally:
        sc0.scene_events = [e for e in sc0.scene_events if e.id != "ev-w2-test"]
        dlg.Destroy()
        origin.Destroy()


def test_wave2_scene_manager_and_edit_props_dialogs(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    scheduled: List[Any] = []
    monkeypatch.setattr(sm_mod, "schedule_safe_focus", lambda win, delay_ms=30, **kw: scheduled.append((win, delay_ms)))
    monkeypatch.setattr(fg_mod, "schedule_safe_focus", lambda win, delay_ms=30, **kw: scheduled.append((win, delay_ms)))

    origin = wx.TextCtrl(frame)
    dlg = sm_mod.SceneManagerDialog(frame, ctrl, origin_control=origin)
    try:
        cnt_before = len(dlg.scenes)
        dlg._on_list_key_down(_make_key(wx.wxEVT_KEY_DOWN, wx.WXK_BACK))
        assert len(dlg.scenes) == cnt_before

        rep_ins = _make_key(wx.wxEVT_KEY_DOWN, wx.WXK_INSERT)
        monkeypatch.setattr(rep_ins, "IsAutoRepeat", lambda: True)
        dlg._on_list_key_down(rep_ins)
        assert len(dlg.scenes) == cnt_before

        dlg._create_new_scene(before=False)
        assert len(dlg.scenes) == cnt_before + 1
        dlg._on_list_key_down(_make_key(wx.wxEVT_KEY_DOWN, wx.WXK_DELETE))
        assert len(dlg.scenes) == cnt_before

        sc0 = dlg.scenes[0]
        sc0.spillover_tail_ms = 0
        focus_events: List[str] = []
        monkeypatch.setattr(ctrl, "record_focus_change", lambda eid, *a, **kw: focus_events.append(eid))
        ep = sm_mod.SceneEditPropsDialog(dlg, ctrl, sc0, origin_control=dlg.list_ctrl)
        try:
            assert "scene-edit-props-title" in focus_events
            assert "Propriedades da cena" in ctrl.speaker.last_announcement
            assert ep.txt_spillover.GetValue() == "0"

            class _FakeFileDlg:
                def __init__(self, *a, **kw): pass
                def __enter__(self): return self
                def __exit__(self, *a): pass
                def ShowModal(self): return wx.ID_OK
                def GetPath(self): return "C:/ir/sala.wav"

            monkeypatch.setattr(wx, "FileDialog", _FakeFileDlg)
            scheduled.clear()
            ep._on_browse_ir(wx.CommandEvent())
            assert ep.txt_custom_ir.GetValue() == "C:/ir/sala.wav"
            assert any(w is ep.txt_custom_ir for w, _ in scheduled)

            scheduled.clear()
            ep.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
            assert any(w is dlg.list_ctrl for w, _ in scheduled)
        finally:
            ep.Destroy()

        scheduled.clear()
        dlg.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert any(w is origin for w, _ in scheduled)
    finally:
        dlg.Destroy()
        origin.Destroy()


def test_wave2_command_palette_and_unified_search(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    scheduled: List[Any] = []
    monkeypatch.setattr(pal_mod, "schedule_safe_focus", lambda win, delay_ms=30, **kw: scheduled.append(win))
    monkeypatch.setattr(search_mod, "schedule_safe_focus", lambda win, delay_ms=30, **kw: scheduled.append(win))

    origin = wx.TextCtrl(frame)
    pal = pal_mod.CommandPaletteDialog(frame, ctrl, origin_control=origin)
    try:
        pal.cmd_input.SetValue("")
        tab_list = _make_key(wx.wxEVT_KEY_DOWN, wx.WXK_TAB, obj=pal.suggestions_list)
        tab_list.Skip(False)
        pal._on_list_key_down(tab_list)
        assert tab_list.GetSkipped() is True
        assert pal.cmd_input.GetValue() == ""

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: pal.cmd_input))
        tab_inp = _make_key(wx.wxEVT_KEY_DOWN, wx.WXK_TAB, obj=pal.cmd_input)
        pal._on_key_down(tab_inp)
        assert pal.cmd_input.GetValue().startswith("/")

        scheduled.clear()
        pal.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled
    finally:
        pal.Destroy()

    recorded_keys: List[Any] = []
    monkeypatch.setattr(ctrl, "record_key_press", lambda *a, **kw: recorded_keys.append(a))
    srch = search_mod.UnifiedSearchDialog(frame, ctrl, origin_control=origin, initial_query="a")
    try:
        assert len(srch.matches) >= 2
        assert _fire_char(srch.results_list, wx.WXK_TAB).GetSkipped() is True
        assert _fire_char(srch.results_list, ord("A")).GetSkipped() is False

        idx0 = srch.selected_match_idx
        srch._on_query_key_down(_make_key(wx.wxEVT_KEY_DOWN, wx.WXK_DOWN))
        assert srch.selected_match_idx == (idx0 + 1) % len(srch.matches)
        srch._on_query_key_down(_make_key(wx.wxEVT_KEY_DOWN, wx.WXK_UP))
        assert srch.selected_match_idx == idx0

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: srch.choice_filter))
        ent_ch = _make_key(wx.wxEVT_CHAR_HOOK, wx.WXK_RETURN)
        ent_ch.Skip(False)
        srch._on_char_hook(ent_ch)
        assert ent_ch.GetSkipped() is True
        assert recorded_keys == []

        scheduled.clear()
        srch.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled
    finally:
        srch.Destroy()
        origin.Destroy()


def test_wave2_generate_sfx_and_diagnostics_multiline(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    scheduled: List[Any] = []
    monkeypatch.setattr(fg_mod, "schedule_safe_focus", lambda win, delay_ms=30, **kw: scheduled.append(win))
    recorded_keys: List[Any] = []
    monkeypatch.setattr(ctrl, "record_key_press", lambda *a, **kw: recorded_keys.append(a))

    origin = wx.TextCtrl(frame)
    gen = gen_mod.GenerateSfxDialog(frame, ctrl, initial_prompt="Chuva", origin_control=origin)
    try:
        assert "Ctrl+Enter" in ctrl.speaker.last_announcement
        assert "Ctrl+Enter" in gen.btn_generate.GetLabel()

        gen_calls: List[bool] = []
        monkeypatch.setattr(gen, "_on_generate_click", lambda _e=None: gen_calls.append(True))
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: gen.txt_prompt))
        plain_ent = _make_key(wx.wxEVT_CHAR_HOOK, wx.WXK_RETURN)
        plain_ent.Skip(False)
        gen._on_char_hook(plain_ent)
        assert plain_ent.GetSkipped() is True
        assert gen_calls == []
        assert recorded_keys == []

        gen._on_char_hook(_make_key(wx.wxEVT_CHAR_HOOK, wx.WXK_RETURN, ctrl=True))
        assert gen_calls == [True]

        scheduled.clear()
        gen.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled
    finally:
        gen.Destroy()

    pre = diag_mod.PreflightAndAnomalyDialog(frame, ctrl, "Pré-voo", [{"severity": "AVISO", "kind": "K", "spoken": "Ok"}], origin_control=origin)
    try:
        assert _fire_char(pre.list_ctrl, wx.WXK_TAB).GetSkipped() is True
        scheduled.clear()
        pre.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled
    finally:
        pre.Destroy()

    ln = ctrl.get_all_scenes()[0].lines[0]
    exp = diag_mod.LineVoiceExpressionDialog(frame, ctrl, ln, origin_control=origin)
    try:
        applied: List[bool] = []
        monkeypatch.setattr(exp, "_apply", lambda: applied.append(True))
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: exp.txt_lexicon))
        ent_lex = _make_key(wx.wxEVT_CHAR_HOOK, wx.WXK_RETURN)
        ent_lex.Skip(False)
        exp._on_hook(ent_lex)
        assert ent_lex.GetSkipped() is True
        assert applied == []

        exp._on_hook(_make_key(wx.wxEVT_CHAR_HOOK, wx.WXK_RETURN, ctrl=True))
        assert applied == [True]

        scheduled.clear()
        exp.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled
    finally:
        exp.Destroy()
        origin.Destroy()


def test_wave2_export_dialog_typeahead_space_choice_and_browse(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    scheduled: List[Any] = []
    monkeypatch.setattr(exp_mod, "schedule_safe_focus", lambda win, delay_ms=30, **kw: scheduled.append(win))
    monkeypatch.setattr(fg_mod, "schedule_safe_focus", lambda win, delay_ms=30, **kw: scheduled.append(win))
    recorded_keys: List[Any] = []
    monkeypatch.setattr(ctrl, "record_key_press", lambda *a, **kw: recorded_keys.append(a))

    origin = wx.TextCtrl(frame)
    dlg = exp_mod.ExportProjectDialog(frame, ctrl, origin_control=origin)
    try:
        assert _fire_char(dlg.clb_subtitles, wx.WXK_TAB).GetSkipped() is True

        _fire_char(dlg.clb_subtitles, ord("W"), unicode_key=ord("w"))
        assert dlg.clb_subtitles.GetSelection() == 1
        assert "WebVTT" in ctrl.speaker.last_announcement

        was_chk = dlg.clb_subtitles.IsChecked(1)
        dlg._on_subtitles_key_down(_make_key(wx.wxEVT_KEY_DOWN, wx.WXK_SPACE))
        assert dlg.clb_subtitles.IsChecked(1) is (not was_chk)
        assert ("marcado" in ctrl.speaker.last_announcement) or ("desmarcado" in ctrl.speaker.last_announcement)

        dlg._sub_type_buf = ""
        _fire_char(dlg.clb_subtitles, ord("R"), unicode_key=ord("r"))
        assert dlg.clb_subtitles.GetSelection() == 2
        dlg._sub_type_buf = ""
        _fire_char(dlg.clb_subtitles, ord("S"), unicode_key=ord("s"))
        _fire_char(dlg.clb_subtitles, ord("R"), unicode_key=ord("r"))
        assert dlg.clb_subtitles.GetSelection() == 0
        dlg._sub_type_buf = ""
        _fire_char(dlg.clb_subtitles, ord("W"), unicode_key=ord("é"))
        assert dlg.clb_subtitles.GetSelection() == 1

        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: dlg.choice_scope))
        ent_ch = _make_key(wx.wxEVT_CHAR_HOOK, wx.WXK_RETURN)
        ent_ch.Skip(False)
        dlg._on_char_hook(ent_ch)
        assert ent_ch.GetSkipped() is True
        assert dlg.is_exporting is False
        assert recorded_keys == []

        class _FakeDirDlg:
            def __init__(self, *a, **kw): pass
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def ShowModal(self): return wx.ID_OK
            def GetPath(self): return "C:/exports/w2"

        monkeypatch.setattr(wx, "DirDialog", _FakeDirDlg)
        scheduled.clear()
        dlg._on_browse(wx.CommandEvent())
        assert dlg.txt_output_dir.GetValue() == "C:/exports/w2"
        assert dlg.txt_output_dir in scheduled

        scheduled.clear()
        dlg.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled
    finally:
        dlg.Destroy()
        origin.Destroy()


def test_wave2_remaining_dialogs_and_project_dialogs(studio_env, monkeypatch: pytest.MonkeyPatch) -> None:
    frame, ctrl = studio_env
    scheduled: List[Any] = []
    for mod in (auto_mod, surg_mod, duck_mod, jump_mod, cyc_mod, fg_mod):
        monkeypatch.setattr(mod, "schedule_safe_focus", lambda win, delay_ms=30, **kw: scheduled.append(win))

    recorded_keys: List[Any] = []
    monkeypatch.setattr(ctrl, "record_key_press", lambda *a, **kw: recorded_keys.append(a))

    origin = wx.TextCtrl(frame)
    sc0 = ctrl.get_all_scenes()[0]
    ln0 = sc0.lines[0]
    ev0 = AnchoredEvent(id="ev-rem", name="Passo", layer=StemLayer.SFX, asset_path="", anchor_word_id=ln0.words[0].id)

    # 1. AutomationKeyframeDialog
    d_auto = auto_mod.AutomationKeyframeDialog(frame, ctrl, origin_control=origin)
    try:
        assert _fire_char(d_auto.list_kfs, wx.WXK_TAB).GetSkipped() is True
        assert _fire_char(d_auto.list_kfs, ord("A")).GetSkipped() is False
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: d_auto.choice_event))
        ent = _make_key(wx.wxEVT_CHAR_HOOK, wx.WXK_RETURN)
        ent.Skip(False)
        d_auto._on_char_hook(ent)
        assert ent.GetSkipped() is True
        scheduled.clear()
        d_auto.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled
    finally:
        d_auto.Destroy()

    # 2. SfxSurgicalEditorDialog
    d_surg = surg_mod.SfxSurgicalEditorDialog(frame, ctrl, ev0, origin_control=origin)
    try:
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: d_surg.choice_curve))
        ent = _make_key(wx.wxEVT_CHAR_HOOK, wx.WXK_RETURN)
        ent.Skip(False)
        d_surg._on_char_hook(ent)
        assert ent.GetSkipped() is True
        scheduled.clear()
        d_surg.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled
    finally:
        d_surg.Destroy()

    # 3. DuckingConfigDialog
    d_duck = duck_mod.DuckingConfigDialog(frame, ctrl, StemLayer.AMBIENCE, origin_control=origin)
    try:
        assert _fire_char(d_duck.list_ctrl, wx.WXK_TAB).GetSkipped() is True
        d_duck._on_char_hook(_make_key(wx.wxEVT_CHAR_HOOK, wx.WXK_DOWN))
        assert recorded_keys == []
        scheduled.clear()
        d_duck.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled
    finally:
        d_duck.Destroy()

    # 4. JumpDirectDialog
    d_jump = jump_mod.JumpDirectDialog(frame, ctrl, origin_control=origin)
    try:
        d_jump._on_char_hook(_make_key(wx.wxEVT_CHAR_HOOK, ord("1")))
        assert recorded_keys == []
        scheduled.clear()
        d_jump.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled
    finally:
        d_jump.Destroy()

    # 5. CycleDropdownDialog
    d_cyc = cyc_mod.CycleDropdownDialog(frame, ctrl, "Teste", [cyc_mod.CycleDropdownItem(id="1", label="Um")], origin_control=origin)
    try:
        assert _fire_char(d_cyc.listbox, wx.WXK_TAB).GetSkipped() is True
        assert _fire_char(d_cyc.listbox, ord("U")).GetSkipped() is False
        scheduled.clear()
        d_cyc.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
        assert origin in scheduled
    finally:
        d_cyc.Destroy()

    # 6. Todas as 7 classes de project_dialogs.py respondem ao EVT_CLOSE e ImportAudioDialog restaura foco após browse
    import ui_wx.dialogs.project_dialogs as pd_mod
    monkeypatch.setattr(pd_mod, "schedule_safe_focus", lambda win, delay_ms=30, **kw: scheduled.append(win))
    proj_dlgs = [
        pd_mod.NewProjectDialog(frame, ctrl, origin_control=origin),
        pd_mod.OpenProjectDialog(frame, ctrl, origin_control=origin),
        pd_mod.LineEditDialog(frame, ctrl, ln0, origin_control=origin),
        pd_mod.SpeakerEditDialog(frame, ctrl, ln0, origin_control=origin),
        pd_mod.InsertLinesDialog(frame, ctrl, ln0, 0, 1, origin_control=origin),
        pd_mod.PasteScriptDialog(frame, ctrl, sc0.id, sc0.title, origin_control=origin),
        pd_mod.ImportAudioDialog(frame, ctrl, ln0, sc0.id, origin_control=origin),
    ]
    for d in proj_dlgs:
        try:
            scheduled.clear()
            d.ProcessEvent(wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW))
            assert origin in scheduled, f"EVT_CLOSE não agendou foco em {type(d).__name__}"
            if isinstance(d, pd_mod.OpenProjectDialog):
                assert _fire_char(d.listbox, wx.WXK_TAB).GetSkipped() is True
            if isinstance(d, pd_mod.ImportAudioDialog):
                class _FakeImpFD:
                    def __init__(self, *a, **kw): pass
                    def __enter__(self): return self
                    def __exit__(self, *a): pass
                    def ShowModal(self): return wx.ID_OK
                    def GetPath(self): return str(Path("audio_teste.wav"))

                monkeypatch.setattr(wx, "FileDialog", _FakeImpFD)
                scheduled.clear()
                d._on_browse(wx.CommandEvent())
                assert d.path_input in scheduled
        finally:
            d.Destroy()
    origin.Destroy()
