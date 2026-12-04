"""Testes unitários de cobertura para ui_wx/dialogs/scene_events e ui_wx/dialogs/project_dialog_parts."""

from __future__ import annotations

import sys
import types
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest
import wx

import backend.main as bm
from backend.models.project import StemLayer
from ui_wx.dialogs.cycle_dropdown_dialog import CycleDropdownItem
from ui_wx.dialogs.project_dialog_parts import focus_bridge
from ui_wx.dialogs.project_dialog_parts.import_audio_dialog import ImportAudioDialog
from ui_wx.dialogs.project_dialog_parts.insert_lines_dialog import InsertLinesDialog
from ui_wx.dialogs.project_dialog_parts.line_edit_dialog import LineEditDialog
from ui_wx.dialogs.project_dialog_parts.new_project_dialog import NewProjectDialog
from ui_wx.dialogs.project_dialog_parts.open_project_dialog import OpenProjectDialog
from ui_wx.dialogs.project_dialog_parts.paste_script_dialog import PasteScriptDialog
from ui_wx.dialogs.project_dialog_parts.speaker_edit_dialog import SpeakerEditDialog
from ui_wx.dialogs.scene_events import (
    event_dropdown_actions,
    event_exit_and_dialogs,
    event_format_policy,
    event_inplace_actions,
    event_list_navigation,
)


@pytest.fixture(scope="module")
def wx_app():
    app = wx.App.Get()
    created = False
    if app is None:
        app = wx.App(False)
        created = True
    yield app
    if created:
        app.Destroy()


@pytest.fixture()
def parent_frame(wx_app):
    frame = wx.Frame(None, title="TestHost")
    try:
        yield frame
    finally:
        if frame:
            frame.Destroy()


class _FakeKeyEvent:
    def __init__(
        self,
        code: int,
        ctrl: bool = False,
        shift: bool = False,
        alt: bool = False,
        repeat: bool = False,
    ) -> None:
        self._code = code
        self._ctrl = ctrl
        self._shift = shift
        self._alt = alt
        self._repeat = repeat
        self.skipped = False

    def GetKeyCode(self) -> int:
        return self._code

    def ControlDown(self) -> bool:
        return self._ctrl

    def ShiftDown(self) -> bool:
        return self._shift

    def AltDown(self) -> bool:
        return self._alt

    def IsAutoRepeat(self) -> bool:
        return self._repeat

    def Skip(self) -> None:
        self.skipped = True


class _FakeController:
    def __init__(self) -> None:
        self.project = SimpleNamespace(id="proj-1", selected_word_id="w1")
        self.announcements: List[Tuple[str, bool]] = []
        self.focus_changes: List[Tuple[str, Optional[str]]] = []
        self.client_actions: List[Tuple[str, str, Dict[str, Any]]] = []
        self.drafts: Dict[str, str] = {}
        self.silenced = 0
        self.state_notified = 0
        self.created_titles: List[str] = []
        self.opened_projects: List[Dict[str, Any]] = []
        self.projects_list: List[Dict[str, Any]] = []
        self.playing = False
        self.paused = 0
        self.started_playback: List[Dict[str, Any]] = []
        self.undo_result: Dict[str, Any] = {"spoken": "Ação desfeita."}
        self.redo_result: Dict[str, Any] = {"spoken": "Ação refeita."}
        self.word_lookup: Dict[str, Tuple[Any, Any, Any]] = {}
        self.audio_engine = SimpleNamespace(
            resolve_event_timeline_window=lambda _proj, ev: (1250, 2250),
            find_word_by_id=lambda _proj, wid: self.word_lookup.get(wid, (None, None, None)),
        )

    def announce(self, msg: str, assertive: bool = True) -> None:
        self.announcements.append((msg, assertive))

    def silence_announcer(self) -> None:
        self.silenced += 1

    def record_focus_change(self, element_id: str, panel: Optional[str] = None) -> None:
        self.focus_changes.append((element_id, panel))

    def record_client_action(self, action: str, summary: str, payload: Dict[str, Any]) -> None:
        self.client_actions.append((action, summary, payload))

    def read_draft(self, key: str) -> Optional[str]:
        return self.drafts.get(key)

    def write_draft(self, key: str, value: str) -> None:
        self.drafts[key] = value

    def clear_draft(self, key: str) -> None:
        self.drafts.pop(key, None)

    def _notify_state_change(self) -> None:
        self.state_notified += 1

    def create_new_project(self, title: str) -> None:
        self.created_titles.append(title)

    def list_projects(self) -> List[Dict[str, Any]]:
        return list(self.projects_list)

    def open_project(self, filename: Any = None, project_id: Any = None, title: Any = None) -> None:
        self.opened_projects.append({"filename": filename, "project_id": project_id, "title": title})

    def is_currently_playing(self) -> bool:
        return self.playing

    def pause_playback(self) -> None:
        self.paused += 1
        self.playing = False

    def start_playback(self, **kwargs: Any) -> None:
        self.started_playback.append(kwargs)
        self.playing = True

    def undo(self) -> Dict[str, Any]:
        res = dict(self.undo_result)
        if res.get("spoken"):
            self.announce(res["spoken"], assertive=True)
        return res

    def redo(self) -> Dict[str, Any]:
        res = dict(self.redo_result)
        if res.get("spoken"):
            self.announce(res["spoken"], assertive=True)
        return res


def _make_event(
    ev_id: str = "ev-1",
    name: str = "Trovão",
    layer: StemLayer = StemLayer.SFX,
    gain_db: float = -3.0,
    pan: float = 0.0,
    offset_ms: int = 0,
    entry_mode: str = "RIPPLE",
    muted: bool = False,
    loop_scene: bool = False,
    fade_in_ms: int = 50,
    fade_out_ms: int = 100,
    end_anchor_word_id: Optional[str] = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=ev_id,
        name=name,
        layer=layer,
        gain_db=gain_db,
        pan=pan,
        offset_ms=offset_ms,
        entry_mode=entry_mode,
        muted=muted,
        loop_scene=loop_scene,
        fade_in_ms=fade_in_ms,
        fade_out_ms=fade_out_ms,
        end_anchor_word_id=end_anchor_word_id,
    )


def _make_line(
    line_id: str = "line-1",
    speaker: str = "ALICE",
    text: str = "Olá mundo",
    editor_notes: Optional[List[str]] = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=line_id,
        speaker=speaker,
        text=text,
        editor_notes=editor_notes or [],
        voice_tracks=[],
        words=[
            SimpleNamespace(id="w1", text="Olá", start_ms=100),
            SimpleNamespace(id="w2", text="mundo", start_ms=500),
        ],
    )


# =====================================================================
# 1. ui_wx/dialogs/scene_events/event_format_policy.py
# =====================================================================


def test_event_format_policy_labels_and_matching() -> None:
    assert event_format_policy._norm("  Trovão Ácido  ") == "trovao acido"
    assert event_format_policy.format_pan_label(None) == "Centro"
    assert event_format_policy.format_pan_label(0.0) == "Centro"
    assert event_format_policy.format_pan_label(-0.35) == "35% Esq"
    assert event_format_policy.format_pan_label(0.5) == "50% Dir"

    assert event_format_policy.format_offset_label(0, for_details=False) == "0.0s (no ponto)"
    assert event_format_policy.format_offset_label(0, for_details=True) == "no ponto da palavra"
    assert event_format_policy.format_offset_label(-1500, for_details=False) == "-1.5s"
    assert event_format_policy.format_offset_label(500, for_details=True) == "antecedência +0.5s"

    assert event_format_policy.format_entry_mode_label("RIPPLE") == "Ripple"
    assert event_format_policy.format_entry_mode_label("overlap") == "Sobrepor"

    ev = _make_event(
        name="Chuva Forte",
        layer=StemLayer.AMBIENCE,
        gain_db=-6.5,
        pan=-0.4,
        offset_ms=-2000,
        entry_mode="OVERLAP",
        muted=True,
        loop_scene=True,
        fade_in_ms=250,
        fade_out_ms=500,
    )
    cells = event_format_policy.format_event_row_cells(0, ev, "NARRADOR", "noite")
    assert cells == (
        "1",
        "Chuva Forte",
        "AMBIENCE",
        "noite (NARRADOR)",
        "-6.5 dB",
        "40% Esq",
        "-2.0s",
        "Sobrepor",
        "Mudo [Loop]",
    )

    speech = event_format_policy.build_event_speech(
        ev, "NARRADOR", "noite", end_lbl="para em 'fim'", index=0, total=2
    )
    assert "1 de 2: Chuva Forte, -6.5 dB, palavra 'noite' (NARRADOR)" in speech
    assert "AMBIENCE" in speech
    assert "Mudo" in speech
    assert "Loop" in speech
    assert "Pan 40% Esq" in speech
    assert "antecedência -2.0s" in speech
    assert "Sobrepor" in speech
    assert "para em 'fim'" in speech

    ev_simple = _make_event(pan=0.25)
    speech_simple = event_format_policy.build_event_speech(ev_simple, "ANA", "oi")
    assert "Pan 25% Dir" in speech_simple
    assert "AMBIENCE" not in speech_simple

    details = event_format_policy.build_event_details_speech(
        ev, "NARRADOR", "noite", end_str=", até fim", index=1, total=3
    )
    assert "2 de 3: Chuva Forte [AMBIENCE, Mudo, Loop]" in details
    assert "Fade 250ms/500ms, até fim." in details

    assert event_format_policy.event_matches_query(ev, "NARRADOR", "noite", "") is True
    assert event_format_policy.event_matches_query(ev, "NARRADOR", "noite", "chuva") is True
    assert event_format_policy.event_matches_query(ev, "NARRADOR", "noite", "ambience") is True
    assert event_format_policy.event_matches_query(ev, "NARRADOR", "noite", "inexistente") is False


# =====================================================================
# 2. ui_wx/dialogs/scene_events/event_list_navigation.py
# =====================================================================


class _DummyEventsDialog(wx.Dialog):
    """Diálogo mínimo para testar build_events_dialog_ui e navegação real de wx.ListCtrl."""

    def __init__(self, parent: wx.Window, ctrl: _FakeController, events: List[Any]) -> None:
        super().__init__(parent, title="DummyEvents")
        self.ctrl = ctrl
        self.scene_id = "sc-1"
        self._scene = SimpleNamespace(id="sc-1", title="Cena Teste", scene_events=events, lines=[_make_line()])
        self.filtered_events: List[Any] = []
        self.selected_index = 0
        self.selected_event_id: Optional[str] = None
        self.calls: List[Tuple[str, Any]] = []
        event_list_navigation.build_events_dialog_ui(self)

    def _find_scene(self) -> Any:
        return self._scene

    def _resolve_event_anchor_info(self, ev: Any) -> Tuple[str, str, str, str]:
        return ("line-1", "w1", "ALICE", "Olá")

    def _current_event(self) -> Any:
        if 0 <= self.selected_index < len(self.filtered_events):
            return self.filtered_events[self.selected_index]
        return None

    def format_event_speech(self, ev: Any, idx: int) -> str:
        return f"speech:{ev.name}:{idx}"

    def format_event_details_speech(self, ev: Any, idx: int) -> str:
        return f"details:{ev.name}:{idx}"

    def refresh_events(self, preserve_event_id: Optional[str] = None) -> None:
        event_list_navigation.refresh_events_list(self, preserve_event_id=preserve_event_id)

    def _on_filter_text(self, event: wx.CommandEvent) -> None:
        event_list_navigation.on_filter_text(self, event)

    def _on_filter_key_down(self, event: wx.KeyEvent) -> None:
        event_list_navigation.on_filter_key_down(self, event)

    def _on_list_key_down(self, event: wx.KeyEvent) -> None:
        event_list_navigation.on_list_key_down(self, event)

    def _on_list_char(self, _event: wx.KeyEvent) -> None:
        pass

    def _on_context_menu(self, _event: Any) -> None:
        self.calls.append(("context_menu", None))

    def _on_char_hook(self, event: wx.KeyEvent) -> None:
        event_list_navigation.on_events_char_hook(self, event)

    def _on_window_close(self, event: wx.CloseEvent) -> None:
        event.Skip()

    def _move_selection(self, step: int) -> None:
        event_list_navigation.move_selection(self, step)

    def _open_add_file_dialog(self) -> None:
        self.calls.append(("add_file", None))

    def _open_generate_sfx_dialog(self) -> None:
        self.calls.append(("gen_sfx", None))

    def _open_vst_for_selected(self) -> None:
        self.calls.append(("vst", None))

    def _jump_to_selected_and_close(self) -> None:
        self.calls.append(("jump", None))

    def _preview_selected(self) -> None:
        self.calls.append(("preview", None))

    def _toggle_mute_selected(self) -> None:
        self.calls.append(("mute", None))

    def _toggle_context_playback_selected(self) -> None:
        self.calls.append(("ctx_play", None))

    def _adjust_gain_selected(self, delta: float) -> None:
        self.calls.append(("gain", delta))

    def _nudge_offset_ms_selected(self, delta: int) -> None:
        self.calls.append(("nudge", delta))

    def _open_surgical_editor_selected(self) -> None:
        self.calls.append(("surgical", None))

    def _adjust_pan_selected(self, delta: float, is_end: bool = False) -> None:
        self.calls.append(("pan", (delta, is_end)))

    def _open_offset_dropdown(self) -> None:
        self.calls.append(("offset_dd", None))

    def _cycle_offset_selected(self, step: int) -> None:
        self.calls.append(("offset_cycle", step))

    def _open_entry_mode_dropdown(self) -> None:
        self.calls.append(("mode_dd", None))

    def _toggle_entry_mode_selected(self) -> None:
        self.calls.append(("mode_toggle", None))

    def _open_layer_dropdown(self) -> None:
        self.calls.append(("layer_dd", None))

    def _cycle_layer_selected(self, step: int) -> None:
        self.calls.append(("layer_cycle", step))

    def _open_fade_in_dropdown(self) -> None:
        self.calls.append(("fade_in_dd", None))

    def _cycle_fade_in_selected(self, step: int) -> None:
        self.calls.append(("fade_in_cycle", step))

    def _open_fade_out_dropdown(self) -> None:
        self.calls.append(("fade_out_dd", None))

    def _cycle_fade_out_selected(self, step: int) -> None:
        self.calls.append(("fade_out_cycle", step))

    def _toggle_loop_selected(self) -> None:
        self.calls.append(("loop", None))

    def _open_exit_point_dropdown(self) -> None:
        self.calls.append(("exit_dd", None))

    def _delete_selected(self) -> None:
        self.calls.append(("delete", None))

    def _close_cancel(self) -> None:
        self.calls.append(("close_cancel", None))


def test_event_list_navigation_ui_filter_char_hook_and_keys(
    parent_frame: wx.Frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctrl = _FakeController()
    ev1 = _make_event("ev-1", "Trovão")
    ev2 = _make_event("ev-2", "Porta Rangendo", layer=StemLayer.AMBIENCE)
    focus_calls: List[Any] = []
    copy_calls: List[Any] = []
    paste_calls: List[Any] = []
    monkeypatch.setattr(event_list_navigation, "schedule_safe_focus", lambda w, **kw: focus_calls.append((w, kw)))
    monkeypatch.setattr(event_list_navigation, "handle_scene_events_copy", lambda d: copy_calls.append(d))
    monkeypatch.setattr(event_list_navigation, "handle_scene_events_paste", lambda d: paste_calls.append(d))
    monkeypatch.delitem(sys.modules, "ui_wx.dialogs.scene_events_dialog", raising=False)

    dlg = _DummyEventsDialog(parent_frame, ctrl, [ev1, ev2])
    try:
        dlg.refresh_events(preserve_event_id="ev-2")
        assert dlg.selected_index == 1
        assert dlg.selected_event_id == "ev-2"
        assert dlg.list_ctrl.GetItemCount() == 2

        # Reuse path (mesmo item count)
        dlg.refresh_events(preserve_event_id="ev-1")
        assert dlg.selected_index == 0

        # Filtro com correspondência e sem correspondência
        dlg.txt_filter.ChangeValue("porta")
        event_list_navigation.on_filter_text(dlg, wx.CommandEvent())
        assert len(dlg.filtered_events) == 1
        assert "speech:Porta Rangendo:0" in ctrl.announcements[-1][0]

        dlg.txt_filter.ChangeValue("xyz_sem_match")
        event_list_navigation.on_filter_text(dlg, wx.CommandEvent())
        assert dlg.filtered_events == []
        assert dlg.selected_event_id is None
        assert "Nenhum efeito ancorado corresponde ao filtro." in ctrl.announcements[-1][0]

        # move_selection com lista vazia
        event_list_navigation.move_selection(dlg, 1)
        assert "Nenhum efeito ancorado nesta cena." in ctrl.announcements[-1][0]

        # Limpar filtro e testar on_filter_key_down
        dlg.txt_filter.ChangeValue("")
        dlg.refresh_events()
        ev_down = _FakeKeyEvent(wx.WXK_DOWN)
        event_list_navigation.on_filter_key_down(dlg, ev_down)
        assert dlg.selected_index == 1
        assert focus_calls[-1][0] is dlg.list_ctrl

        ev_ret = _FakeKeyEvent(wx.WXK_RETURN)
        event_list_navigation.on_filter_key_down(dlg, ev_ret)
        assert ("jump", None) in dlg.calls

        ev_other = _FakeKeyEvent(ord("X"))
        event_list_navigation.on_filter_key_down(dlg, ev_other)
        assert ev_other.skipped is True

        # on_events_char_hook: Escape, Ctrl+F, Ctrl+Z, Ctrl+Y, Ctrl+Shift+Z, auto-repeat, skip
        event_list_navigation.on_events_char_hook(dlg, _FakeKeyEvent(wx.WXK_ESCAPE, repeat=True))
        assert ("close_cancel", None) not in dlg.calls
        event_list_navigation.on_events_char_hook(dlg, _FakeKeyEvent(wx.WXK_ESCAPE))
        assert ("close_cancel", None) in dlg.calls
        event_list_navigation.on_events_char_hook(dlg, _FakeKeyEvent(ord("F"), ctrl=True))
        assert focus_calls[-1][0] is dlg.txt_filter
        event_list_navigation.on_events_char_hook(dlg, _FakeKeyEvent(ord("Z"), ctrl=True))
        assert "Ação desfeita." in ctrl.announcements[-1][0]
        event_list_navigation.on_events_char_hook(dlg, _FakeKeyEvent(ord("Y"), ctrl=True))
        assert "Ação refeita." in ctrl.announcements[-1][0]
        event_list_navigation.on_events_char_hook(dlg, _FakeKeyEvent(ord("Z"), ctrl=True, shift=True))
        assert "Ação refeita." in ctrl.announcements[-1][0]
        ev_skip = _FakeKeyEvent(ord("Q"))
        event_list_navigation.on_events_char_hook(dlg, ev_skip)
        assert ev_skip.skipped is True

        # on_list_key_down: cobertura completa dos atalhos
        dlg.calls.clear()
        event_list_navigation.on_list_key_down(dlg, _FakeKeyEvent(wx.WXK_SPACE, repeat=True))
        assert dlg.calls == []

        key_matrix = [
            _FakeKeyEvent(wx.WXK_DOWN),
            _FakeKeyEvent(wx.WXK_UP),
            _FakeKeyEvent(wx.WXK_HOME),
            _FakeKeyEvent(wx.WXK_END),
            _FakeKeyEvent(wx.WXK_RETURN),
            _FakeKeyEvent(wx.WXK_SPACE, ctrl=True),
            _FakeKeyEvent(wx.WXK_SPACE),
            _FakeKeyEvent(wx.WXK_LEFT),
            _FakeKeyEvent(ord("["), shift=True),
            _FakeKeyEvent(wx.WXK_RIGHT),
            _FakeKeyEvent(ord("]"), shift=True),
            _FakeKeyEvent(wx.WXK_LEFT, alt=True),
            _FakeKeyEvent(wx.WXK_RIGHT, alt=True, shift=True),
            _FakeKeyEvent(ord("E")),
            _FakeKeyEvent(wx.WXK_F2),
            _FakeKeyEvent(ord(",")),
            _FakeKeyEvent(ord("<"), shift=True),
            _FakeKeyEvent(ord(".")),
            _FakeKeyEvent(ord(">"), shift=True),
            _FakeKeyEvent(ord("O")),
            _FakeKeyEvent(ord("O"), shift=True),
            _FakeKeyEvent(ord("O"), ctrl=True),
            _FakeKeyEvent(ord("M")),
            _FakeKeyEvent(ord("M"), ctrl=True),
            _FakeKeyEvent(ord("L")),
            _FakeKeyEvent(ord("L"), ctrl=True),
            _FakeKeyEvent(ord("I")),
            _FakeKeyEvent(ord("I"), ctrl=True),
            _FakeKeyEvent(ord("F")),
            _FakeKeyEvent(ord("F"), ctrl=True),
            _FakeKeyEvent(ord("F"), ctrl=True, shift=True),
            _FakeKeyEvent(ord("C"), ctrl=True),
            _FakeKeyEvent(ord("V"), ctrl=True),
            _FakeKeyEvent(ord("R")),
            _FakeKeyEvent(ord("T")),
            _FakeKeyEvent(ord("A")),
            _FakeKeyEvent(wx.WXK_INSERT),
            _FakeKeyEvent(ord("G")),
            _FakeKeyEvent(ord("V")),
            _FakeKeyEvent(ord("P")),
            _FakeKeyEvent(ord("H")),
            _FakeKeyEvent(wx.WXK_DELETE),
        ]
        for ke in key_matrix:
            event_list_navigation.on_list_key_down(dlg, ke)

        called_names = {c[0] for c in dlg.calls}
        assert {
            "jump", "ctx_play", "mute", "gain", "nudge", "surgical", "pan",
            "offset_cycle", "offset_dd", "mode_toggle", "mode_dd",
            "layer_cycle", "layer_dd", "fade_in_cycle", "fade_in_dd",
            "fade_out_cycle", "fade_out_dd", "loop", "exit_dd",
            "add_file", "gen_sfx", "vst", "preview", "delete",
        }.issubset(called_names)
        assert ("gain", -1.0) in dlg.calls
        assert ("gain", -3.0) in dlg.calls
        assert ("gain", 1.0) in dlg.calls
        assert ("gain", 3.0) in dlg.calls
        assert ("nudge", -50) in dlg.calls
        assert ("nudge", 10) in dlg.calls
        assert ("pan", (-0.1, False)) in dlg.calls
        assert ("pan", (-0.1, True)) in dlg.calls
        assert ("pan", (0.1, False)) in dlg.calls
        assert ("pan", (0.1, True)) in dlg.calls
        assert len(copy_calls) == 1
        assert len(paste_calls) == 1
        assert any("details:" in msg for msg, _ in ctrl.announcements)

        ev_unknown = _FakeKeyEvent(ord("Z"))
        event_list_navigation.on_list_key_down(dlg, ev_unknown)
        assert ev_unknown.skipped is True
    finally:
        dlg.Destroy()


# =====================================================================
# 3. ui_wx/dialogs/scene_events/event_inplace_actions.py
# =====================================================================


def test_event_inplace_actions_all_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    ctrl = _FakeController()
    ev = _make_event("ev-1", "Vento", offset_ms=-1000, entry_mode="RIPPLE", muted=False, loop_scene=False)
    updated_reqs: List[Any] = []
    removed_reqs: List[Any] = []
    refreshed: List[Optional[str]] = []
    scheduled: List[str] = []

    update_reply: Dict[str, Any] = {"ok": True, "spoken": "OK"}

    def _fake_update(req: Any) -> Dict[str, Any]:
        updated_reqs.append(req)
        if getattr(req, "muted", None) is not None:
            ev.muted = req.muted
        if getattr(req, "loop_scene", None) is not None:
            ev.loop_scene = req.loop_scene
        if getattr(req, "entry_mode", None) is not None:
            ev.entry_mode = req.entry_mode
        if getattr(req, "delta_offset_ms", None) is not None:
            ev.offset_ms += req.delta_offset_ms
        if getattr(req, "offset_ms", None) is not None:
            ev.offset_ms = req.offset_ms
        return dict(update_reply)

    def _fake_remove(req: Any) -> Dict[str, Any]:
        removed_reqs.append(req)
        return {"ok": True, "spoken": "Removido."}

    monkeypatch.delitem(sys.modules, "ui_wx.dialogs.scene_events_dialog", raising=False)
    monkeypatch.setattr(event_inplace_actions, "update_anchored_sfx_event", _fake_update)
    monkeypatch.setattr(event_inplace_actions, "remove_anchored_sfx", _fake_remove)

    cur_holder: List[Optional[Any]] = [ev]
    dlg = SimpleNamespace(
        ctrl=ctrl,
        scene_id="sc-1",
        filtered_events=[ev],
        selected_index=0,
        _preview_timer=None,
        _current_event=lambda: cur_holder[0],
        refresh_events=lambda preserve_event_id=None: refreshed.append(preserve_event_id),
        _resolve_event_anchor_info=lambda _e: ("line-1", "w1", "ALICE", "Olá"),
        _schedule_debounced_preview=lambda eid: scheduled.append(eid),
        format_event_speech=lambda e, idx: f"{e.name}#{idx}",
    )

    # Sem evento selecionado -> no-op seguro
    cur_holder[0] = None
    event_inplace_actions.toggle_loop_selected(dlg)
    event_inplace_actions.toggle_mute_selected(dlg)
    event_inplace_actions.toggle_context_playback_selected(dlg)
    assert "Nenhum efeito selecionado" in ctrl.announcements[-1][0]
    event_inplace_actions.adjust_gain_selected(dlg, 1.0)
    event_inplace_actions.adjust_pan_selected(dlg, 0.1)
    event_inplace_actions.adjust_offset_selected(dlg, -500)
    event_inplace_actions.nudge_offset_ms_selected(dlg, 50)
    event_inplace_actions.toggle_entry_mode_selected(dlg)
    event_inplace_actions.preview_selected(dlg)
    event_inplace_actions.delete_selected(dlg)
    assert updated_reqs == [] and removed_reqs == []

    # Com evento selecionado
    cur_holder[0] = ev
    event_inplace_actions.toggle_loop_selected(dlg)
    assert ev.loop_scene is True
    assert "ativada" in ctrl.announcements[-1][0]

    update_reply.update({"ok": False, "spoken": "Erro de loop"})
    event_inplace_actions.toggle_loop_selected(dlg)
    assert "Erro de loop" in ctrl.announcements[-1][0]
    update_reply.update({"ok": True, "spoken": "OK"})

    event_inplace_actions.toggle_mute_selected(dlg)
    assert ev.muted is True
    assert "Mudo (Silenciado)" in ctrl.announcements[-1][0]

    # Context playback start & pause
    event_inplace_actions.toggle_context_playback_selected(dlg)
    assert ctrl.started_playback[-1]["cursor_ms"] == 1250
    event_inplace_actions.toggle_context_playback_selected(dlg)
    assert ctrl.paused == 1

    # Debounced preview: sem main loop -> executa direto
    monkeypatch.setattr(wx, "GetApp", lambda: None)
    event_inplace_actions.schedule_debounced_preview(dlg, "ev-1")
    assert updated_reqs[-1].auto_preview is True

    # Debounced preview: com main loop rodando e timer anterior que falha no Stop()
    class _BrokenTimer:
        def Stop(self) -> None:
            raise RuntimeError("timer dead")

    fake_timers: List[Any] = []
    monkeypatch.setattr(wx, "GetApp", lambda: SimpleNamespace(IsMainLoopRunning=lambda: True))
    monkeypatch.setattr(wx, "CallLater", lambda ms, fn: fake_timers.append((ms, fn)) or _BrokenTimer())
    dlg._preview_timer = _BrokenTimer()
    event_inplace_actions.schedule_debounced_preview(dlg, "ev-1")
    assert fake_timers[-1][0] == 50
    fake_timers[-1][1]()
    event_inplace_actions.cancel_debounced_preview(dlg)
    assert dlg._preview_timer is None

    # Gain com debouncing e com hit_limit
    update_reply.update({"ok": True, "hit_limit": False})
    event_inplace_actions.adjust_gain_selected(dlg, 1.0)
    assert scheduled[-1] == "ev-1"
    update_reply.update({"ok": True, "hit_limit": True, "limit_spoken": "Limite máximo +24 dB."})
    event_inplace_actions.adjust_gain_selected(dlg, 3.0)
    assert "Limite máximo +24 dB." in ctrl.announcements[-1][0]
    update_reply.pop("hit_limit", None)
    update_reply.pop("limit_spoken", None)

    # Pan início e fim, offset, nudge, modo de entrada, preview
    event_inplace_actions.adjust_pan_selected(dlg, -0.1, is_end=False)
    event_inplace_actions.adjust_pan_selected(dlg, 0.1, is_end=True)
    assert updated_reqs[-1].delta_pan_end == 0.1

    event_inplace_actions.adjust_offset_selected(dlg, -500)
    assert "Antecedência de Vento" in ctrl.announcements[-1][0]

    event_inplace_actions.nudge_offset_ms_selected(dlg, 100)
    assert updated_reqs[-1].offset_ms == -1400

    event_inplace_actions.toggle_entry_mode_selected(dlg)
    assert ev.entry_mode == "OVERLAP"
    assert "Overlap" in ctrl.announcements[-1][0]

    event_inplace_actions.preview_selected(dlg)
    assert updated_reqs[-1].auto_preview is True

    # Delete com eventos restantes e sem eventos restantes
    event_inplace_actions.delete_selected(dlg)
    assert "Agora em: Vento#0" in ctrl.announcements[-1][0]

    dlg.filtered_events = []
    event_inplace_actions.delete_selected(dlg)
    assert "Nenhum efeito restante na cena." in ctrl.announcements[-1][0]


# =====================================================================
# 4. ui_wx/dialogs/scene_events/event_dropdown_actions.py
# =====================================================================


def test_event_dropdown_actions_all_cycles_and_dropdowns(monkeypatch: pytest.MonkeyPatch) -> None:
    ctrl = _FakeController()
    ev = _make_event("ev-1", "Chuva", layer=StemLayer.SFX, offset_ms=0, entry_mode="RIPPLE", fade_in_ms=50, fade_out_ms=100)
    updated_reqs: List[Any] = []
    focus_calls: List[Any] = []

    def _fake_update(req: Any) -> Dict[str, Any]:
        updated_reqs.append(req)
        if getattr(req, "layer", None) is not None:
            ev.layer = req.layer
        if getattr(req, "offset_ms", None) is not None:
            ev.offset_ms = req.offset_ms
        if getattr(req, "entry_mode", None) is not None:
            ev.entry_mode = req.entry_mode
        if getattr(req, "fade_in_ms", None) is not None:
            ev.fade_in_ms = req.fade_in_ms
        if getattr(req, "fade_out_ms", None) is not None:
            ev.fade_out_ms = req.fade_out_ms
        return {"ok": True}

    class _FakeDropdown:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs
            self.destroyed = False

        def ShowModal(self) -> int:
            # Simula seleção do segundo item (se houver) ou primeiro
            items = self.kwargs["items"]
            chosen = items[1] if len(items) > 1 else items[0]
            self.kwargs["on_select"](chosen)
            return wx.ID_OK

        def Destroy(self) -> None:
            self.destroyed = True

    monkeypatch.delitem(sys.modules, "ui_wx.dialogs.scene_events_dialog", raising=False)
    monkeypatch.setattr(event_dropdown_actions, "update_anchored_sfx_event", _fake_update)
    monkeypatch.setattr(event_dropdown_actions, "CycleDropdownDialog", _FakeDropdown)
    monkeypatch.setattr(event_dropdown_actions, "schedule_safe_focus", lambda w, **kw: focus_calls.append(w))

    cur_holder: List[Optional[Any]] = [ev]
    dlg = SimpleNamespace(
        ctrl=ctrl,
        list_ctrl="list_ctrl_stub",
        PREROLL_OPTIONS=event_format_policy.PREROLL_OPTIONS,
        FADE_IN_PRESETS=event_format_policy.FADE_IN_PRESETS,
        FADE_OUT_PRESETS=event_format_policy.FADE_OUT_PRESETS,
        GetTopLevelParent=lambda: None,
        _current_event=lambda: cur_holder[0],
        refresh_events=lambda preserve_event_id=None: None,
    )
    dlg._show_cycle_dropdown = lambda *a, **kw: event_dropdown_actions.show_cycle_dropdown(dlg, *a, **kw)

    # Sem evento -> no-op
    cur_holder[0] = None
    event_dropdown_actions.open_offset_dropdown(dlg)
    event_dropdown_actions.cycle_offset_selected(dlg, 1)
    event_dropdown_actions.open_entry_mode_dropdown(dlg)
    event_dropdown_actions.cycle_layer_selected(dlg, 1)
    event_dropdown_actions.open_layer_dropdown(dlg)
    event_dropdown_actions.cycle_fade_in_selected(dlg, 1)
    event_dropdown_actions.open_fade_out_dropdown(dlg)
    assert updated_reqs == []

    # Com evento
    cur_holder[0] = ev
    event_dropdown_actions.open_offset_dropdown(dlg)
    assert ev.offset_ms == -500
    assert "Antecedência de Chuva definida" in ctrl.announcements[-1][0]

    event_dropdown_actions.cycle_offset_selected(dlg, 1)
    assert ev.offset_ms == -1000

    event_dropdown_actions.open_entry_mode_dropdown(dlg)
    assert ev.entry_mode == "OVERLAP"

    event_dropdown_actions.cycle_layer_selected(dlg, 1)
    assert ev.layer == StemLayer.AMBIENCE

    event_dropdown_actions.open_layer_dropdown(dlg)
    assert ev.layer == StemLayer.AMBIENCE
    assert "Camada definida para AMBIENCE." in ctrl.announcements[-1][0]

    event_dropdown_actions.cycle_fade_in_selected(dlg, 1)
    assert ev.fade_in_ms == 100
    event_dropdown_actions.cycle_fade_out_selected(dlg, 1)
    assert ev.fade_out_ms == 250

    event_dropdown_actions.open_fade_in_dropdown(dlg)
    assert ev.fade_in_ms == 50
    event_dropdown_actions.open_fade_out_dropdown(dlg)
    assert ev.fade_out_ms == 50
    assert len(focus_calls) >= 5


# =====================================================================
# 5. ui_wx/dialogs/scene_events/event_exit_and_dialogs.py
# =====================================================================


def test_event_exit_and_dialogs_all_actions(
    parent_frame: wx.Frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctrl = _FakeController()
    line = _make_line()
    ctrl.word_lookup["w1"] = (None, line, line.words[0])
    ev = _make_event("ev-1", "Trilha", layer=StemLayer.MUSIC)
    scene = SimpleNamespace(id="sc-1", title="Cena 1", lines=[line], scene_events=[ev])

    updated_reqs: List[Any] = []
    refreshed: List[Optional[str]] = []
    focus_calls: List[Any] = []
    copied: List[Any] = []

    monkeypatch.delitem(sys.modules, "ui_wx.dialogs.scene_events_dialog", raising=False)
    monkeypatch.setattr(event_exit_and_dialogs, "update_anchored_sfx_event", lambda r: updated_reqs.append(r) or {"ok": True})
    monkeypatch.setattr(event_exit_and_dialogs, "schedule_safe_focus", lambda w, **kw: focus_calls.append(w))
    monkeypatch.setattr(event_exit_and_dialogs, "handle_scene_events_copy", lambda d: copied.append(d))

    captured_dd: List[Tuple[List[CycleDropdownItem], Callable[[CycleDropdownItem], None], List[str]]] = []

    def _capture_dd(_title: str, items: List[CycleDropdownItem], _init: int, on_sel: Any, spoken_msg: List[str]) -> None:
        captured_dd.append((items, on_sel, spoken_msg))

    cur_holder: List[Optional[Any]] = [ev]
    closed_flags: List[str] = []
    dlg = SimpleNamespace(
        ctrl=ctrl,
        list_ctrl="list_ctrl_stub",
        open_vst_for_event_id=None,
        _current_event=lambda: cur_holder[0],
        _find_scene=lambda: scene,
        _show_cycle_dropdown=_capture_dd,
        refresh_events=lambda preserve_event_id=None: refreshed.append(preserve_event_id),
        IsModal=lambda: False,
        Close=lambda: closed_flags.append("close"),
        EndModal=lambda code: closed_flags.append(f"modal:{code}"),
    )

    # open_exit_point_dropdown: __clear__, __cursor__ (com e sem selected_word_id), e palavra específica
    event_exit_and_dialogs.open_exit_point_dropdown(dlg)
    items, on_sel, spoken_msg = captured_dd[-1]
    assert len(items) == 4  # __clear__, __cursor__, w1, w2
    on_sel(items[0])
    assert updated_reqs[-1].clear_end_anchor is True
    on_sel(items[1])
    assert updated_reqs[-1].end_anchor_word_id == "w1"
    ctrl.project.selected_word_id = None
    on_sel(items[1])
    assert updated_reqs[-1].end_anchor_word_id == "w1"
    on_sel(items[3])
    assert updated_reqs[-1].end_anchor_word_id == "w2"
    assert len(spoken_msg) == 4

    # Subdiálogos: AddSfxFileDialog, GenerateSfxDialog, SfxSurgicalEditorDialog
    class _FakeSub:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.anchored_event = {"id": "ev-new"}
            self.destroyed = False

        def ShowModal(self) -> int:
            return wx.ID_OK

        def Destroy(self) -> None:
            self.destroyed = True

    import ui_wx.dialogs.add_sfx_file_dialog as add_mod
    import ui_wx.dialogs.generate_sfx_dialog as gen_mod

    monkeypatch.setattr(add_mod, "AddSfxFileDialog", _FakeSub)
    monkeypatch.setattr(gen_mod, "GenerateSfxDialog", _FakeSub)
    monkeypatch.setattr(event_exit_and_dialogs, "SfxSurgicalEditorDialog", _FakeSub)

    event_exit_and_dialogs.open_add_file_dialog(dlg)
    assert refreshed[-1] == "ev-new"
    event_exit_and_dialogs.open_generate_sfx_dialog(dlg)
    assert refreshed[-1] == "ev-new"
    event_exit_and_dialogs.open_surgical_editor_selected(dlg)
    assert refreshed[-1] == "ev-1"

    # open_vst_for_selected (sem evento e com evento)
    cur_holder[0] = None
    event_exit_and_dialogs.open_exit_point_dropdown(dlg)
    event_exit_and_dialogs.open_vst_for_selected(dlg)
    assert "Selecione um efeito ancorado antes de abrir o Rack VST." in ctrl.announcements[-1][0]
    event_exit_and_dialogs.open_surgical_editor_selected(dlg)
    assert "Selecione um efeito ancorado para editar." in ctrl.announcements[-1][0]

    cur_holder[0] = ev
    event_exit_and_dialogs.open_vst_for_selected(dlg)
    assert dlg.open_vst_for_event_id == "ev-1"
    assert closed_flags[-1] == "close"

    # Context menu em um wx.Dialog real (PopupMenu stubado para não bloquear)
    real_dlg = _DummyEventsDialog(parent_frame, ctrl, [ev])
    try:
        real_dlg.refresh_events()
        popped_counts: List[int] = []
        monkeypatch.setattr(real_dlg, "PopupMenu", lambda m: popped_counts.append(m.GetMenuItemCount()) or True)
        event_exit_and_dialogs.show_events_context_menu(real_dlg)
        assert len(popped_counts) == 1
        assert popped_counts[0] > 10
    finally:
        real_dlg.Destroy()


# =====================================================================
# 6. ui_wx/dialogs/project_dialog_parts/focus_bridge.py
# =====================================================================


def test_focus_bridge_with_and_without_facade(
    parent_frame: wx.Frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: List[Tuple[str, Any]] = []
    fake_facade = types.ModuleType("ui_wx.dialogs.project_dialogs")
    fake_facade.schedule_safe_focus = lambda w, **kw: calls.append(("focus", (w, kw)))  # type: ignore[attr-defined]
    fake_facade.is_auto_repeat = lambda ev: True  # type: ignore[attr-defined]

    monkeypatch.setitem(sys.modules, "ui_wx.dialogs.project_dialogs", fake_facade)
    focus_bridge.schedule_focus(parent_frame, delay_ms=15, select_all=False)
    focus_bridge.schedule_focus(parent_frame, delay_ms=25, select_all=True)
    assert calls[0] == ("focus", (parent_frame, {"delay_ms": 15}))
    assert calls[1] == ("focus", (parent_frame, {"delay_ms": 25, "select_all": True}))
    assert focus_bridge.check_auto_repeat(_FakeKeyEvent(wx.WXK_RETURN, repeat=False)) is True

    dlg = wx.Dialog(parent_frame, title="BridgeTest")
    try:
        ctrl = _FakeController()
        restore_fn = focus_bridge.bind_project_dialog_close(dlg, origin_control=parent_frame, controller=ctrl)
        restore_fn()
        assert calls[-1][0] == "focus"
    finally:
        dlg.Destroy()


# =====================================================================
# 7. ui_wx/dialogs/project_dialog_parts/* (7 diálogos)
# =====================================================================


def test_new_project_dialog_confirm_and_cancel(
    parent_frame: wx.Frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(focus_bridge, "schedule_focus", lambda *a, **kw: None)
    ctrl = _FakeController()
    dlg = NewProjectDialog(parent_frame, ctrl, origin_control=parent_frame)
    try:
        assert ctrl.focus_changes[-1][0] == "new-project-title-input"
        dlg.title_input.SetValue("Crônicas do Vento")
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN))
        assert dlg.created_title == "Crônicas do Vento"
        assert ctrl.created_titles == ["Crônicas do Vento"]

        # Cancel via Escape e fallback de título padrão
        dlg.title_input.SetValue("   ")
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
        assert "Criação de novo projeto cancelada." in ctrl.announcements[-1][0]

        ev_skip = _FakeKeyEvent(ord("A"))
        dlg._on_char_hook(ev_skip)
        assert ev_skip.skipped is True
    finally:
        dlg.Destroy()


def test_open_project_dialog_search_nav_confirm_and_empty(
    parent_frame: wx.Frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(focus_bridge, "schedule_focus", lambda *a, **kw: None)
    ctrl = _FakeController()
    ctrl.projects_list = [
        {"id": "proj-0", "title": "Alvorada", "filename": "alvorada.json", "line_count": 5},
        {"id": "proj-1", "title": "Tempestade Ácida", "filename": "tempestade.json", "line_count": 12, "is_active": True},
    ]
    dlg = OpenProjectDialog(parent_frame, ctrl, origin_control=parent_frame)
    try:
        assert dlg.selected_idx == 1
        assert dlg.listbox.GetCount() == 2

        # Navegação com setas (wrap-around)
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_DOWN))
        assert dlg.selected_idx == 0
        dlg._on_key_down(_FakeKeyEvent(wx.WXK_UP))
        assert dlg.selected_idx == 1

        # Filtro NFKD sem acento
        dlg.search_input.ChangeValue("acida")
        dlg._on_search(wx.CommandEvent())
        assert len(dlg.filtered_projects) == 1
        assert dlg.filtered_projects[0]["id"] == "proj-1"

        # Seleção na lista e confirmação via Enter
        dlg.listbox.SetSelection(0)
        dlg._on_list_select(wx.CommandEvent())
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN))
        assert ctrl.opened_projects[-1]["project_id"] == "proj-1"

        # Filtro vazio (nenhum encontrado) -> confirm cai no cancel
        dlg.search_input.ChangeValue("nao_existe_xyz")
        dlg._on_search(wx.CommandEvent())
        assert dlg.filtered_projects == []
        assert "Nenhum projeto encontrado." in ctrl.announcements[-1][0]
        dlg._confirm()
        assert "Janela de abrir projeto fechada." in ctrl.announcements[-1][0]
    finally:
        dlg.Destroy()

    # Lista inicial vazia
    ctrl_empty = _FakeController()
    dlg_empty = OpenProjectDialog(parent_frame, ctrl_empty)
    try:
        assert "Nenhum projeto salvo encontrado." in ctrl_empty.announcements[-1][0]
    finally:
        dlg_empty.Destroy()


def test_paste_script_dialog_draft_submit_and_cancel(
    parent_frame: wx.Frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(focus_bridge, "schedule_focus", lambda *a, **kw: None)
    ctrl = _FakeController()
    draft_key = "echosphere_draft_paste_proj-1_sc-1"
    ctrl.drafts[draft_key] = "ALICE: Rascunho salvo"
    submitted: List[Tuple[str, str]] = []

    dlg = PasteScriptDialog(
        parent_frame,
        ctrl,
        scene_id="sc-1",
        scene_title="Cena 1",
        origin_control=parent_frame,
        on_done=lambda txt, sid: submitted.append((txt, sid)),
    )
    try:
        assert "rascunho anterior restaurado" in ctrl.announcements[-1][0]
        dlg.textarea.SetValue("BOB: Nova fala")
        dlg._on_text_change(wx.CommandEvent())
        assert ctrl.drafts[draft_key] == "BOB: Nova fala"

        # Ctrl+S submete e limpa draft
        dlg._on_char_hook(_FakeKeyEvent(ord("S"), ctrl=True))
        assert submitted == [("BOB: Nova fala", "sc-1")]
        assert draft_key not in ctrl.drafts

        # Texto vazio no _submit cancela
        dlg.textarea.SetValue("   ")
        dlg._submit()
        assert "Edição de roteiro cancelada." in ctrl.announcements[-1][0]
    finally:
        dlg.Destroy()


def test_insert_lines_dialog_draft_submit_and_validation(
    parent_frame: wx.Frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(focus_bridge, "schedule_focus", lambda *a, **kw: None)
    ctrl = _FakeController()
    line = _make_line()
    draft_key = f"echosphere_draft_insert_proj-1_{line.id}_before"
    ctrl.drafts[draft_key] = "ALICE: Antes"
    done_calls: List[Tuple[str, str, bool]] = []

    dlg = InsertLinesDialog(
        parent_frame,
        ctrl,
        anchor_line=line,
        line_idx_in_scene=0,
        total_in_scene=3,
        position="before",
        origin_control=parent_frame,
        on_done=lambda pos, txt, gen: done_calls.append((pos, txt, gen)),
    )
    try:
        assert any(a[0] == "DRAFT_RESTORED" for a in ctrl.client_actions)
        # Validação vazia anuncia sem chamar on_done
        dlg.textarea.SetValue("   ")
        dlg._submit(False)
        assert "Nenhuma fala digitada para inserir." in ctrl.announcements[-1][0]
        assert done_calls == []

        # Ctrl+Enter submete com generate_now=True
        dlg.textarea.SetValue("ALICE: Fala inserida")
        dlg._on_text_change(wx.CommandEvent())
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN, ctrl=True))
        assert done_calls == [("before", "ALICE: Fala inserida", True)]
        assert draft_key not in ctrl.drafts

        # Escape cancela
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
        assert "Inserção de falas cancelada" in ctrl.announcements[-1][0]
    finally:
        dlg.Destroy()


def test_line_edit_dialog_notes_draft_submit_and_cancel(
    parent_frame: wx.Frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(focus_bridge, "schedule_focus", lambda *a, **kw: None)
    ctrl = _FakeController()
    line = _make_line(text="[sad] Olá", editor_notes=["falar baixo"])
    draft_key = f"echosphere_draft_edit_proj-1_{line.id}"
    ctrl.drafts[draft_key] = "[sad] Olá revisado // falar baixo"
    done_calls: List[Tuple[str, bool]] = []

    dlg = LineEditDialog(
        parent_frame,
        ctrl,
        line=line,
        origin_control=parent_frame,
        on_done=lambda txt, synth: done_calls.append((txt, synth)),
    )
    try:
        assert dlg.canonical_text == "[sad] Olá // falar baixo"
        assert any(a[0] == "DRAFT_RESTORED" for a in ctrl.client_actions)
        dlg._move_caret_to_end()

        dlg.text_input.SetValue("[excited] Olá final")
        dlg._on_text_change(wx.CommandEvent())
        assert ctrl.drafts[draft_key] == "[excited] Olá final"

        # Ctrl+Enter submete com synthesize_now=True
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN, ctrl=True))
        assert done_calls == [("[excited] Olá final", True)]
        assert draft_key not in ctrl.drafts

        # Texto vazio no _submit -> cancel
        dlg.text_input.SetValue("  ")
        dlg._submit(False)
        assert "Edição de texto cancelada" in ctrl.announcements[-1][0]
    finally:
        dlg.Destroy()


def test_speaker_edit_dialog_submit_empty_and_cancel(
    parent_frame: wx.Frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(focus_bridge, "schedule_focus", lambda *a, **kw: None)
    ctrl = _FakeController()
    line = _make_line(speaker="ALICE")
    done_calls: List[str] = []

    dlg = SpeakerEditDialog(
        parent_frame,
        ctrl,
        line=line,
        origin_control=parent_frame,
        on_done=lambda spk: done_calls.append(spk),
    )
    try:
        dlg.speaker_input.SetValue("  narrador  ")
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_RETURN))
        assert done_calls == ["NARRADOR"]

        dlg.speaker_input.SetValue("   ")
        dlg._submit()
        assert "Edição de personagem cancelada." in ctrl.announcements[-1][0]

        ev_skip = _FakeKeyEvent(ord("B"))
        dlg._on_char_hook(ev_skip)
        assert ev_skip.skipped is True
    finally:
        dlg.Destroy()


def test_import_audio_dialog_browse_submit_and_cancel(
    parent_frame: wx.Frame, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(focus_bridge, "schedule_focus", lambda *a, **kw: None)
    imported_reqs: List[Any] = []
    monkeypatch.setattr(
        bm,
        "import_audio_to_script",
        lambda req: imported_reqs.append(req) or {"ok": True, "spoken": "Áudio alinhado."},
    )

    class _FakeFileDialog:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def __enter__(self) -> "_FakeFileDialog":
            return self

        def __exit__(self, *args: Any) -> None:
            pass

        def ShowModal(self) -> int:
            return wx.ID_OK

        def GetPath(self) -> str:
            return "C:/tmp/fala.wav"

    monkeypatch.setattr(wx, "FileDialog", _FakeFileDialog)

    ctrl = _FakeController()
    line = _make_line(speaker="ALICE")
    dlg = ImportAudioDialog(parent_frame, ctrl, line=line, scene_id="sc-1", origin_control=parent_frame)
    try:
        # _on_browse preenche path_input
        dlg._on_browse(wx.CommandEvent())
        assert dlg.path_input.GetValue() == "C:/tmp/fala.wav"

        # _submit importa e notifica
        dlg._submit()
        assert len(imported_reqs) == 1
        assert imported_reqs[0].file_path == "C:/tmp/fala.wav"
        assert ctrl.state_notified == 1
        assert any(a[0] == "AUDIO_IMPORTED" for a in ctrl.client_actions)
        assert "Áudio alinhado." in ctrl.announcements[-1][0]

        # Caminho vazio cancela
        dlg.path_input.SetValue("  ")
        dlg._submit()
        assert "Importação de áudio cancelada." in ctrl.announcements[-1][0]

        # Escape via char hook cancela
        dlg._on_char_hook(_FakeKeyEvent(wx.WXK_ESCAPE))
        assert "Importação de áudio cancelada." in ctrl.announcements[-1][0]
    finally:
        dlg.Destroy()
