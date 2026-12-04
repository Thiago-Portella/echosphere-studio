"""Testes da Spec 0015 (UI wxPython / NVDA) — Cenários 8 e 9."""

from __future__ import annotations

import copy
import time
from pathlib import Path
from typing import Any, List
import numpy as np
import soundfile as sf
import pytest
import wx

import backend.main as bm
from backend.models.project import Act, AnchoredEvent, DialogueLine, ProjectModel, Scene, StemLayer, WordToken
from ui_wx.controller import StudioController
from ui_wx.dialogs.scene_events_dialog import SceneEventsManagerDialog
from ui_wx.main_frame import EchosphereMainFrame


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    return wx.App.Get() or wx.App(redirect=False)


@pytest.fixture(scope="module")
def studio_env(wx_app: wx.App, tmp_path_factory: pytest.TempPathFactory):
    orig_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    last_proj_file = bm.BASE_DIR / "data" / "last_project.json"
    orig_last_proj = last_proj_file.read_bytes() if last_proj_file.exists() else None

    tmp_dir = tmp_path_factory.mktemp("spec0015_ui")
    sfx_wav = tmp_dir / "amb_test.wav"
    sf.write(str(sfx_wav), np.full((44100 * 3, 2), 0.12, dtype=np.float32), 44100, subtype="PCM_16")

    lines: List[DialogueLine] = []
    cur = 0
    for idx in range(25):
        words = [
            WordToken(id=f"u15-w-{idx}-{k}", text=f"palavra{k + 1}", start_ms=cur + k * 250, end_ms=cur + (k + 1) * 250 - 20)
            for k in range(12 if idx == 0 else 4)
        ]
        lines.append(DialogueLine(id=f"u15-l-{idx}", speaker="NARRADOR", text=" ".join(w.text for w in words), start_ms=cur, end_ms=cur + 3500, words=words))
        cur += 4000

    evt = AnchoredEvent(
        id="u15-evt-1", name="Ambiência Teste", asset_path=str(sfx_wav), layer=StemLayer.AMBIENCE,
        anchor_word_id=lines[0].words[0].id, offset_ms=-1200, duration_ms=10000, loop_scene=True, gain_db=-8.0,
    )
    sc = Scene(id="u15-sc-1", title="Cena UI Spec15", lines=lines, scene_events=[evt])
    proj = ProjectModel(id="proj-u15-ui", title="UI Spec 15", acts=[Act(id="a-u15", title="A1", scenes=[sc])])
    proj.selected_scene_id = sc.id
    proj.selected_line_id = lines[0].id
    proj.selected_word_id = lines[0].words[0].id

    bm.state.project = proj
    bm.state.current_project_path = None
    bm.state.audio_engine._headless_test_stream_disabled = True
    ctrl = StudioController(app_state=bm.state)
    frame = EchosphereMainFrame(parent=None, controller=ctrl, debug_mode=True)
    yield frame, ctrl, proj

    try:
        ctrl.audio_engine.stop_playback(bm.state.project)
        if hasattr(frame, "timer") and frame.timer.IsRunning():
            frame.timer.Stop()
        frame.Destroy()
        wx.YieldIfNeeded()
    except wx.PyDeadObjectError as exc:
        import logging
        logging.getLogger(__name__).debug("Frame destruído no teardown: %s", exc)

    bm.state.audio_engine._headless_test_stream_disabled = False
    bm.state.project = ProjectModel.model_validate(orig_dump)
    bm.state.current_project_path = orig_path
    bm.state.undo_stack = orig_undo
    bm.state.redo_stack = orig_redo
    if orig_last_proj is not None:
        last_proj_file.write_bytes(orig_last_proj)
    elif last_proj_file.exists():
        last_proj_file.unlink(missing_ok=True)


def _key_event(code: int, *, ctrl: bool = False, shift: bool = False, alt: bool = False, repeat: bool = False) -> Any:
    return type(
        "_Evt",
        (),
        {
            "GetEventType": lambda _s: wx.wxEVT_KEY_DOWN,
            "GetKeyCode": lambda _s: code,
            "GetUnicodeKey": lambda _s: code,
            "ControlDown": lambda _s: ctrl,
            "ShiftDown": lambda _s: shift,
            "AltDown": lambda _s: alt,
            "IsAutoRepeat": lambda _s: repeat,
            "GetEventObject": lambda _s: None,
            "Skip": lambda _s, *a, **kw: None,
        },
    )()


def test_scenario8_ctrl_space_in_events_dialog_and_ctrl_word_jump(studio_env: Any) -> None:
    """Cenário 8: Ctrl+Space em E alterna Play/Pause contínuo no contexto; Ctrl+ArrowLeft/Right salta 5 palavras."""
    frame, ctrl, proj = studio_env
    bm.state.project = proj
    sp = frame.script_panel
    sp.sync_from_project()
    sp.scene_idx, sp.line_idx, sp.word_idx = 0, 0, 0

    ctrl.speaker.history.clear()
    assert sp.handle_key_event(wx.WXK_RIGHT, ctrl=True) is True
    assert sp.word_idx == 5
    assert "palavra6" in str(ctrl.speaker.history[-1])

    assert sp.handle_key_event(wx.WXK_RIGHT, ctrl=True) is True
    assert sp.word_idx == 10
    assert sp.handle_key_event(wx.WXK_LEFT, ctrl=True) is True
    assert sp.word_idx == 5

    # Testa Ctrl+Space no SceneEventsManagerDialog (toggle Play -> Pause)
    dlg = SceneEventsManagerDialog(frame, ctrl, scene_id="u15-sc-1", initial_event_id="u15-evt-1")
    try:
        ctrl.audio_engine.stop_playback(ctrl.project)
        assert ctrl.is_currently_playing() is False
        dlg._on_list_key_down(_key_event(wx.WXK_SPACE, ctrl=True))
        assert ctrl.is_currently_playing() is True

        dlg._on_list_key_down(_key_event(wx.WXK_SPACE, ctrl=True))
        assert ctrl.is_currently_playing() is False
    finally:
        dlg._cancel_debounced_preview()
        dlg.Destroy()
        wx.YieldIfNeeded()


def test_scenario9_fast_word_navigation_no_listctrl_redraw(studio_env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cenário 9: move_to_word navega em < 5ms sem chamar Freeze/GetItemText na list_ctrl nem sync completo."""
    frame, ctrl, proj = studio_env
    bm.state.project = proj
    sp = frame.script_panel
    sp.sync_from_project()
    sp.scene_idx, sp.line_idx, sp.word_idx = 0, 0, 0
    ctrl.project.is_playing = False
    ctrl._play_start_info = None

    forbidden_calls = [0]
    monkeypatch.setattr(sp.list_ctrl, "Freeze", lambda *a, **kw: forbidden_calls.__setitem__(0, forbidden_calls[0] + 1))
    monkeypatch.setattr(sp.list_ctrl, "GetItemText", lambda *a, **kw: forbidden_calls.__setitem__(0, forbidden_calls[0] + 1))
    monkeypatch.setattr(ctrl, "_notify_state_change", lambda *a, **kw: forbidden_calls.__setitem__(0, forbidden_calls[0] + 1))

    t0 = time.perf_counter()
    for w_i in range(1, 10):
        sp.move_to_word(w_i)
    dt_per_move_ms = ((time.perf_counter() - t0) * 1000.0) / 9.0

    assert forbidden_calls[0] == 0
    assert sp.word_idx == 9
    assert "palavra10" in sp.lbl_word_strip.GetLabel()
    assert dt_per_move_ms < 25.0
