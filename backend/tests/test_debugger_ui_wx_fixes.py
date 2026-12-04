# Role: test
"""Testes de regressão TDD para causas raiz da subtarefa 04 (UI wxPython, transporte, foco e navegação)."""

from __future__ import annotations

import logging
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import wx

import backend.main as bm
from ui_wx.controller_parts import playback_transport as pt_mod
from ui_wx.panels.mixer_panel import SceneMixerPanel
from ui_wx.panels.script import key_editing_dialogs_handler as edit_handler
from ui_wx.panels.script import key_nav_selection_handler as nav_handler
from ui_wx.panels.script.timeline_view_sync import ScriptTimelineViewMixin
from ui_wx.panels.settings import settings_actions
from ui_wx.panels.settings_panel import SettingsPanel
from ui_wx.panels.vst_rack_panel import VstRackPanel
from ui_wx.studio_pro_actions import jump_script_cursor_to_issue


def _make_word(wid: str, text: str, start_ms: int = 0) -> SimpleNamespace:
    return SimpleNamespace(id=wid, text=text, start_ms=start_ms, end_ms=start_ms + 300)


def _make_line(lid: str, speaker: str, text: str, words=None, start_ms: int = 0) -> SimpleNamespace:
    w_list = words if words is not None else [_make_word(f"{lid}_w1", text, start_ms)]
    return SimpleNamespace(id=lid, speaker=speaker, text=text, words=w_list, start_ms=start_ms, end_ms=start_ms + 500)


def _make_scene(sid: str, title: str, lines=None, events=None, env: str = "ESTUDIO") -> SimpleNamespace:
    return SimpleNamespace(
        id=sid,
        title=title,
        lines=list(lines or []),
        scene_events=list(events or []),
        environment_preset=env,
    )


def _make_fake_controller(scenes=None, is_playing: bool = False) -> SimpleNamespace:
    sc_list = list(scenes or [])
    first_sc = sc_list[0] if sc_list else None
    first_ln = first_sc.lines[0] if (first_sc and first_sc.lines) else None
    first_w = first_ln.words[0] if (first_ln and first_ln.words) else None
    settings = SimpleNamespace(
        smart_ducking_announcements=False,
        earcons_enabled=True,
        continuous_preroll_ms=0,
    )
    proj = SimpleNamespace(
        acts=[SimpleNamespace(scenes=sc_list)],
        selected_scene_id=first_sc.id if first_sc else None,
        selected_line_id=first_ln.id if first_ln else None,
        selected_word_id=first_w.id if first_w else None,
        cursor_ms=0,
        is_playing=is_playing,
        settings=settings,
    )
    announced = []
    undo_labels = []
    state = SimpleNamespace(
        push_undo=lambda label: undo_labels.append(label),
        auto_save=MagicMock(),
    )
    ctrl = SimpleNamespace(
        project=proj,
        state=state,
        _play_start_info={"start_ms": 0, "end_ms": 1000, "started_at": 0.0, "loop": False} if is_playing else None,
        playhead_ms=100 if is_playing else None,
        on_cursor_only_change=None,
        _sync_speaker_context=MagicMock(),
        _notify_state_change=MagicMock(),
        record_focus_change=MagicMock(),
        sync_autosave_state=MagicMock(),
        announce=lambda msg, **kw: announced.append(msg),
        _dispatch_ui=lambda fn: fn(),
        select_word_cursor=MagicMock(),
        announced=announced,
        undo_labels=undo_labels,
    )
    return ctrl


class _DestroyedListCtrl:
    """Simula um wx.ListCtrl cujo ponteiro C++ já foi destruído."""

    def __bool__(self) -> bool:
        return False

    def SetFocus(self) -> None:
        raise RuntimeError("wrapped C/C++ object of type ListCtrl has been deleted")


class _DeletingListCtrl:
    """Simula um wx.ListCtrl em processo de destruição (IsBeingDeleted=True)."""

    def IsBeingDeleted(self) -> bool:
        return True

    def SetFocus(self) -> None:
        raise RuntimeError("wrapped C/C++ object of type ListCtrl has been deleted")


def test_select_word_cursor_stops_transport_when_playing(monkeypatch: pytest.MonkeyPatch) -> None:
    sc = _make_scene("sc1", "Cena 1", [_make_line("ln1", "ANA", "Olá")])
    ctrl = _make_fake_controller([sc], is_playing=True)
    stop_spy = MagicMock(return_value={"ok": True})
    monkeypatch.setattr(bm, "transport_stop", stop_spy)

    pt_mod.select_word_cursor(ctrl, "ln1_w1", 250, "ln1", "sc1")

    assert stop_spy.call_count == 1
    assert ctrl.project.is_playing is False
    assert ctrl.project.selected_line_id == "ln1"
    assert ctrl.project.selected_scene_id == "sc1"


def test_select_word_cursor_ignores_none_or_empty_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    sc = _make_scene("sc1", "Cena 1", [_make_line("ln1", "ANA", "Olá")])
    ctrl = _make_fake_controller([sc], is_playing=False)
    monkeypatch.setattr(bm, "transport_stop", MagicMock())

    pt_mod.select_word_cursor(ctrl, "w_bad", 500, None, "sc1")  # type: ignore[arg-type]
    assert ctrl.project.selected_line_id == "ln1"
    assert ctrl.project.selected_scene_id == "sc1"
    assert ctrl.project.selected_word_id == "ln1_w1"

    pt_mod.select_word_cursor(ctrl, "w_bad", 500, "ln1", "")
    assert ctrl.project.selected_line_id == "ln1"
    assert ctrl.project.selected_scene_id == "sc1"
    assert ctrl.project.selected_word_id == "ln1_w1"


def test_jump_script_cursor_to_issue_guards_missing_target() -> None:
    sc = _make_scene("sc1", "Cena 1", [_make_line("ln1", "ANA", "Olá")])
    ctrl = _make_fake_controller([sc])
    frame = SimpleNamespace(
        controller=ctrl,
        switch_to_panel=MagicMock(),
        script_panel=SimpleNamespace(sync_from_project=MagicMock(), focus_main_control=MagicMock()),
    )

    jump_script_cursor_to_issue(frame, {"scene_id": "sc_inexistente", "line_id": "ln_inexistente", "spoken": "Problema X"})

    assert ctrl.select_word_cursor.call_count == 0
    assert frame.switch_to_panel.call_count == 0
    assert len(ctrl.announced) == 1
    assert any(tok in ctrl.announced[0].lower() for tok in ("não encontrad", "inexistente", "indisponível"))


def test_jump_script_cursor_to_issue_empty_project_guards_none() -> None:
    ctrl = _make_fake_controller([])
    frame = SimpleNamespace(
        controller=ctrl,
        switch_to_panel=MagicMock(),
        script_panel=SimpleNamespace(sync_from_project=MagicMock(), focus_main_control=MagicMock()),
    )

    jump_script_cursor_to_issue(frame, {"spoken": "Projeto sem cenas"})

    assert ctrl.select_word_cursor.call_count == 0
    assert len(ctrl.announced) == 1


@pytest.mark.parametrize("destroyed_cls", [_DestroyedListCtrl, _DeletingListCtrl])
def test_focus_main_control_all_panels_uses_safe_focus(destroyed_cls: type) -> None:
    ctrl = _make_fake_controller([])

    timeline_stub = SimpleNamespace(controller=ctrl, list_ctrl=destroyed_cls())
    ScriptTimelineViewMixin.focus_main_control(timeline_stub)

    mixer_stub = SimpleNamespace(controller=ctrl, list_ctrl=destroyed_cls(), sync_from_project=MagicMock())
    SceneMixerPanel.focus_main_control(mixer_stub)

    vst_stub = SimpleNamespace(controller=ctrl, list_ctrl=destroyed_cls(), sync_from_project=MagicMock())
    VstRackPanel.focus_main_control(vst_stub)

    settings_stub = SimpleNamespace(
        controller=ctrl,
        list_ctrl=destroyed_cls(),
        selected_idx=0,
        sync_from_project=MagicMock(),
        select_row=MagicMock(),
    )
    SettingsPanel.focus_main_control(settings_stub, announce=False, deferred=False)

    assert ctrl.record_focus_change.call_count == 4


def test_credits_bg_handles_network_error_and_dead_panel(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    sc = _make_scene("sc1", "Cena 1", [_make_line("ln1", "ANA", "Olá")])
    ctrl = _make_fake_controller([sc])
    spawned: list[threading.Thread] = []
    orig_thread = threading.Thread

    class _TrackingThread(orig_thread):
        def start(self) -> None:
            spawned.append(self)
            super().start()

    monkeypatch.setattr(edit_handler.threading, "Thread", _TrackingThread)
    monkeypatch.setattr(bm.state.elevenlabs, "has_api_key", lambda: True)
    monkeypatch.setattr(bm.state.elevenlabs, "_is_test_runtime", lambda: False)

    def _failing_status(*args, fetch_live: bool = False, **kwargs):
        if fetch_live:
            raise ConnectionError("rede indisponível")
        return {"subscription": {"live_from_api": False}}

    monkeypatch.setattr(bm, "get_elevenlabs_status", _failing_status)

    unhandled: list[BaseException] = []
    orig_hook = threading.excepthook
    threading.excepthook = lambda args: unhandled.append(args.exc_value)
    try:
        panel_alive = SimpleNamespace(
            controller=ctrl,
            format_credits_status_short=lambda res: "Créditos: 1000",
            IsBeingDeleted=lambda: False,
        )
        ctx = {"ch": "c", "ctrl": False, "alt": False, "shift": False, "is_repeat": False, "cur_line": sc.lines[0]}
        with caplog.at_level(logging.DEBUG):
            assert edit_handler._handle_voice_and_credits(panel_alive, ctx) is True
            for th in spawned:
                th.join(timeout=2.0)
        assert unhandled == []

        # Agora testa painel morto: fetch_live retorna dados, mas não deve despachar anúncio
        spawned.clear()
        ctrl.announced.clear()
        monkeypatch.setattr(
            bm,
            "get_elevenlabs_status",
            lambda *a, fetch_live=False, **kw: {"subscription": {"live_from_api": bool(fetch_live)}},
        )
        panel_dead = SimpleNamespace(
            controller=ctrl,
            format_credits_status_short=lambda res: "Créditos ao vivo: 999",
            IsBeingDeleted=lambda: True,
        )
        assert edit_handler._handle_voice_and_credits(panel_dead, ctx) is True
        for th in spawned:
            th.join(timeout=2.0)
        assert unhandled == []
        # Apenas o anúncio síncrono inicial ocorreu; o anúncio assíncrono de créditos ao vivo não foi despachado
        assert len(ctrl.announced) == 1
    finally:
        threading.excepthook = orig_hook


@pytest.mark.parametrize(
    ("setting_id", "attr_name", "expected_after"),
    [
        ("SMART_DUCKING", "smart_ducking_announcements", True),
        ("EARCONS", "earcons_enabled", False),
        ("CONTINUOUS_PREROLL", "continuous_preroll_ms", 1000),
    ],
)
def test_settings_actions_push_undo_before_mutating_project_settings(
    setting_id: str, attr_name: str, expected_after: object
) -> None:
    ctrl = _make_fake_controller([])
    snapshots_at_undo = []
    ctrl.state.push_undo = lambda label: snapshots_at_undo.append((label, getattr(ctrl.project.settings, attr_name)))
    before_val = getattr(ctrl.project.settings, attr_name)

    panel = SimpleNamespace(
        controller=ctrl,
        selected_idx=0,
        _build_items_model=lambda: [{"id": setting_id}],
        _populate_rows=MagicMock(),
    )
    settings_actions.activate_selected_setting(panel, direction=1)

    assert len(snapshots_at_undo) == 1
    label, val_when_pushed = snapshots_at_undo[0]
    assert isinstance(label, str) and len(label.strip()) > 0
    assert val_when_pushed == before_val
    assert getattr(ctrl.project.settings, attr_name) == expected_after


def test_ctrl_up_down_at_scene_boundaries_announces_edge() -> None:
    sc1 = _make_scene("sc1", "Cena 1", [_make_line("ln1", "ANA", "Primeira")])
    sc2 = _make_scene("sc2", "Cena 2", [_make_line("ln2", "BRUNO", "Segunda")])
    ctrl = _make_fake_controller([sc1, sc2])

    panel = SimpleNamespace(
        controller=ctrl,
        all_scenes=[sc1, sc2],
        scene_idx=0,
        line_idx=0,
        word_idx=0,
        marker_idx=-1,
        selection=None,
        pending_anchor=None,
        _refresh_ui=MagicMock(),
    )
    ctx_base = {
        "ctrl": True,
        "alt": False,
        "shift": False,
        "is_repeat": False,
        "cur_line": sc1.lines[0],
        "cur_scene": sc1,
        "words": sc1.lines[0].words,
        "lines": sc1.lines,
        "flat": [{"s_idx": 0, "l_idx": 0, "scene": sc1, "line": sc1.lines[0]}, {"s_idx": 1, "l_idx": 0, "scene": sc2, "line": sc2.lines[0]}],
        "cur_g": 0,
        "resolved": None,
        "inside": False,
    }

    # Ctrl+ArrowUp na primeira cena deve anunciar limite de início (não ficar silencioso)
    assert nav_handler.handle_nav_selection_key(panel, {**ctx_base, "key_code": wx.WXK_UP}) is True
    assert len(ctrl.announced) == 1
    assert any(tok in ctrl.announced[-1].lower() for tok in ("primeira", "início"))

    # Avança para última cena e testa Ctrl+ArrowDown no limite final
    panel.scene_idx = 1
    ctrl.announced.clear()
    assert nav_handler.handle_nav_selection_key(
        panel,
        {**ctx_base, "key_code": wx.WXK_DOWN, "cur_scene": sc2, "cur_line": sc2.lines[0], "lines": sc2.lines, "cur_g": 1},
    ) is True
    assert len(ctrl.announced) == 1
    assert any(tok in ctrl.announced[-1].lower() for tok in ("última", "fim"))
