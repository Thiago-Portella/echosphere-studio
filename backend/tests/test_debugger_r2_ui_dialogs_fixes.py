"""Testes TDD (Rodada 2 - Frente R2-C) reproduzindo e validando correções de UI/Diálogos wxPython."""

from __future__ import annotations

import gc
import threading
from types import SimpleNamespace
from typing import Any, Callable, List
import pytest
import wx

import backend.main as bm
from backend.models.project import AnchoredEvent, StemLayer
from ui_wx.controller import StudioController
import ui_wx.dialogs.command_palette_executor as pal_exec_mod
import ui_wx.dialogs.export_dialog as exp_mod
import ui_wx.dialogs.generate_sfx_dialog as gen_mod
import ui_wx.dialogs.scene_events_dialog as ev_mod
import ui_wx.dialogs.unified_search_dialog as search_mod
import ui_wx.dialogs.voice_catalog.community_search_mixin as comm_mod
from ui_wx.main_frame import EchosphereMainFrame
from ui_wx.main_frame_parts.status_sync import on_controller_state_change


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    return wx.App.Get() or wx.App(False)


@pytest.fixture()
def studio_env(wx_app: wx.App):
    prev_proj = bm.state.project
    prev_path = bm.state.current_project_path
    prev_undo = list(bm.state.undo_stack)
    prev_redo = list(bm.state.redo_stack)
    _ = wx_app
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    bm.state.audio_engine._headless_test_stream_disabled = True
    ctrl = StudioController(app_state=bm.state)
    frame = EchosphereMainFrame(parent=None, controller=ctrl, debug_mode=False)
    try:
        yield frame, ctrl
    finally:
        if getattr(frame, "timer", None) and frame.timer.IsRunning():
            frame.timer.Stop()
        frame.Destroy()
        wx.YieldIfNeeded()
        bm.state.audio_engine._headless_test_stream_disabled = False
        bm.state.project = prev_proj
        bm.state.current_project_path = prev_path
        bm.state.undo_stack = prev_undo
        bm.state.redo_stack = prev_redo
        gc.collect()


def test_bug10_on_controller_state_change_syncs_settings_panel(
    studio_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bug 10: on_controller_state_change deve sincronizar frame.settings_panel quando vivo."""
    frame, _ctrl = studio_env
    calls: List[str] = []
    monkeypatch.setattr(frame.settings_panel, "sync_from_project", lambda: calls.append("settings"))

    on_controller_state_change(frame)
    assert calls == ["settings"]


def test_bug11_evt_close_vetoed_during_background_and_export_sync_finishes(
    studio_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bug 11: EVT_CLOSE vetado durante geração/exportação e run_generation_sync finaliza sincronamente."""
    frame, ctrl = studio_env
    gen = gen_mod.GenerateSfxDialog(frame, ctrl, initial_prompt="Vento")
    try:
        gen.is_generating = True
        close_ev = wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW)
        close_ev.SetCanVeto(True)
        gen.ProcessEvent(close_ev)
        assert close_ev.GetVeto() is True
        assert "andamento" in ctrl.speaker.last_announcement.lower()

        gen.is_generating = False
        close_ok = wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW)
        close_ok.SetCanVeto(True)
        gen.ProcessEvent(close_ok)
        assert close_ok.GetVeto() is False
    finally:
        gen.Destroy()

    # Callback pós-thread de GenerateSfxDialog deve checar is_window_alive(self) antes de chamar on_success
    called_after: List[Callable[[], None]] = []
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: called_after.append(lambda: fn(*a, **kw)))

    class _SyncThread:
        def __init__(self, target: Callable[[], None], daemon: bool = True) -> None:
            self._target = target

        def start(self) -> None:
            self._target()

    monkeypatch.setattr(gen_mod.threading, "Thread", _SyncThread)
    success_calls: List[Any] = []
    ctrl.run_generation_sync = False
    monkeypatch.setattr(ctrl, "generate_sfx", lambda _p: {"ok": True, "event": {"id": "e1"}, "spoken": "Pronto"})
    gen2 = gen_mod.GenerateSfxDialog(frame, ctrl, initial_prompt="Trovão", on_success=lambda r: success_calls.append(r))
    gen2._on_generate_click(wx.CommandEvent())
    gen2.Destroy()
    wx.YieldIfNeeded()
    for cb in list(called_after):
        cb()
    assert success_calls == []

    # ExportProjectDialog: EVT_CLOSE vetado durante exportação e run_generation_sync encerra sincronamente
    exp = exp_mod.ExportProjectDialog(frame, ctrl)
    try:
        exp.is_exporting = True
        close_exp = wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW)
        close_exp.SetCanVeto(True)
        exp.ProcessEvent(close_exp)
        assert close_exp.GetVeto() is True
        assert "andamento" in ctrl.speaker.last_announcement.lower()

        exp.is_exporting = False
        ctrl.run_generation_sync = True
        called_after.clear()
        monkeypatch.setattr(ctrl, "export_project", lambda _p: {"ok": True, "spoken": "Exportado ok"})
        exp._on_export(wx.CommandEvent())
        assert exp.is_exporting is False
        assert called_after == []
        assert "Exportado ok" in ctrl.speaker.last_announcement
    finally:
        exp.Destroy()


def test_bug12_community_search_apply_ui_guards_destroyed_instance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bug 12: _apply_ui deve verificar is_window_alive(self) antes de ler/gravar atributos."""
    scheduled: List[Callable[[], None]] = []
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: scheduled.append(lambda: fn(*a, **kw)))

    class _ImmediateThread:
        def __init__(self, target: Callable[[], None], daemon: bool = True) -> None:
            self._target = target

        def start(self) -> None:
            self._target()

    monkeypatch.setattr(comm_mod.threading, "Thread", _ImmediateThread)
    monkeypatch.setattr(comm_mod.bm, "get_community_voices", lambda **_kw: {"items": [], "has_more": False, "page": 0, "total_count": 0})

    class _DestroyedHost(comm_mod.CommunitySearchMixin):
        def __init__(self) -> None:
            self._destroyed = False
            self._comm_search_seq = 0
            self._comm_load_token = 0
            self._comm_loading_more = False
            self._comm_searching_async = False
            self._comm_debounce_timer = None
            self.comm_gender_idx = 0
            self.comm_age_idx = 0
            self.comm_lang_idx = 0
            self.comm_cat_idx = 0
            self.comm_sort_idx = 0
            self.comm_page_size = 10
            self.comm_search_input = SimpleNamespace(GetValue=lambda: "")

        def __bool__(self) -> bool:
            return not self._destroyed

        def __getattribute__(self, name: str) -> Any:
            if name in ("_comm_search_seq", "_comm_searching_async") and object.__getattribute__(self, "_destroyed"):
                raise RuntimeError("wrapped C/C++ object of type VoiceCatalogDialog has been deleted")
            return object.__getattribute__(self, name)

        def __setattr__(self, name: str, value: Any) -> None:
            if name in ("_comm_search_seq", "_comm_searching_async") and self.__dict__.get("_destroyed"):
                raise RuntimeError("wrapped C/C++ object of type VoiceCatalogDialog has been deleted")
            object.__setattr__(self, name, value)

    host = _DestroyedHost()
    host._trigger_comm_search_async(announce_res=True)
    assert len(scheduled) == 1
    host._destroyed = True
    # Não deve lançar RuntimeError ao executar callback depois da janela destruída
    scheduled[0]()


def test_bug13_palette_executor_guards_dead_parent_in_callafter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bug 13: wx.CallAfter agendado por execute_palette_command não chama método em parent destruído."""
    scheduled: List[Callable[[], None]] = []
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: scheduled.append(lambda: fn(*a, **kw)))

    for cmd, attr in (
        ("/manual exportar", "open_user_manual_dialog"),
        ("/exportar", "open_export_dialog"),
        ("/parar musica", "script_panel"),
    ):
        scheduled.clear()
        invoked: List[str] = []

        class _Parent:
            def __init__(self) -> None:
                self.alive = True
                self.script_panel = SimpleNamespace(set_exit_anchor_point_at_cursor=lambda: invoked.append("exit"))

            def __bool__(self) -> bool:
                return self.alive

            def open_user_manual_dialog(self, q: str = "") -> None:
                invoked.append(f"manual:{q}")

            def open_export_dialog(self) -> None:
                invoked.append("export")

        parent = _Parent()
        assert hasattr(parent, attr)
        dlg = SimpleNamespace(
            executed_command="",
            on_open_voice_hub=None,
            controller=SimpleNamespace(execute_natural_command=lambda _c: None),
            origin_element_id="x",
            origin_control=None,
            _finish_close=lambda _code: None,
            GetParent=lambda p=parent: p,
            GetTopLevelParent=lambda p=parent: p,
        )
        pal_exec_mod.execute_palette_command(dlg, cmd)
        assert len(scheduled) == 1
        parent.alive = False
        scheduled[0]()
        assert invoked == [], f"Comando {cmd} executou sobre parent destruído!"


def test_bug14_scene_events_no_duplicate_undo_redo_and_safe_autorepeat(
    studio_env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Bug 14: Ctrl+Z/Ctrl+Y não anuncia duplicado e eventos mock sem IsAutoRepeat não quebram."""
    frame, ctrl = studio_env
    sc0 = ctrl.get_all_scenes()[0]
    ev_temp = AnchoredEvent(
        id="ev-b14", name="Sino B14", layer=StemLayer.SFX, asset_path="", anchor_word_id=sc0.lines[0].words[0].id
    )
    sc0.scene_events.append(ev_temp)
    dlg = ev_mod.SceneEventsManagerDialog(frame, ctrl, scene=sc0, initial_event_id="ev-b14")
    try:
        announcements: List[str] = []
        orig_announce = ctrl.announce

        def _spy_announce(msg: str, *a: Any, **kw: Any) -> str:
            announcements.append(msg)
            return orig_announce(msg, *a, **kw)

        monkeypatch.setattr(ctrl, "announce", _spy_announce)

        def _fake_undo() -> dict:
            ctrl.announce("Desfeito: teste.", assertive=True)
            return {"ok": True, "spoken": "Desfeito: teste."}

        def _fake_redo() -> dict:
            ctrl.announce("Refeito: teste.", assertive=True)
            return {"ok": True, "spoken": "Refeito: teste."}

        monkeypatch.setattr(ctrl, "undo", _fake_undo)
        monkeypatch.setattr(ctrl, "redo", _fake_redo)

        # Mock sem atributo IsAutoRepeat valida uso de is_auto_repeat(event)
        evt_z = SimpleNamespace(
            GetKeyCode=lambda: ord("Z"), ControlDown=lambda: True, ShiftDown=lambda: False,
            AltDown=lambda: False, Skip=lambda *a, **kw: None,
        )
        dlg._on_char_hook(evt_z)
        assert announcements == ["Desfeito: teste."]

        announcements.clear()
        evt_y = SimpleNamespace(
            GetKeyCode=lambda: ord("Y"), ControlDown=lambda: True, ShiftDown=lambda: False,
            AltDown=lambda: False, Skip=lambda *a, **kw: None,
        )
        dlg._on_char_hook(evt_y)
        assert announcements == ["Refeito: teste."]

        # Também em on_list_key_down sem IsAutoRepeat
        evt_h = SimpleNamespace(
            GetKeyCode=lambda: ord("H"), ControlDown=lambda: False, ShiftDown=lambda: False,
            AltDown=lambda: False, Skip=lambda *a, **kw: None,
        )
        dlg._on_list_key_down(evt_h)
    finally:
        sc0.scene_events = [e for e in sc0.scene_events if e.id != "ev-b14"]
        dlg.Destroy()

    # UnifiedSearchDialog._on_char_hook com mock sem IsAutoRepeat
    srch = search_mod.UnifiedSearchDialog(frame, ctrl, initial_query="a")
    try:
        evt_esc = SimpleNamespace(
            GetKeyCode=lambda: wx.WXK_ESCAPE, AltDown=lambda: False, ControlDown=lambda: False,
            ShiftDown=lambda: False, Skip=lambda *a, **kw: None,
        )
        srch._on_char_hook(evt_esc)
    finally:
        srch.Destroy()
