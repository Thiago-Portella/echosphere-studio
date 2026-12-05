# Role: policy
"""Testes TDD (Wave 4 Bug Hunt — UI Núcleo): veto de fechamento, fila TTS isolada, transporte e cópia de seleção."""

from __future__ import annotations

import copy
from typing import Any, Dict, List

import pytest
import wx

import backend.main as bm
from backend.models.project import ProjectModel
from ui_wx.clipboard_sfx_helper import (
    handle_script_copy_text,
    read_clipboard_payload,
    set_clipboard_fallback_for_test,
)
from ui_wx.controller import GenJob, StudioController
from ui_wx.controller_parts.generation_worker import process_gen_queue_worker
from ui_wx.main_frame import EchosphereMainFrame


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    return wx.App.Get() or wx.App(redirect=False)


@pytest.fixture()
def isolated_state():
    orig_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    last_proj_file = bm.BASE_DIR / "data" / "last_project.json"
    orig_last_proj = last_proj_file.read_bytes() if last_proj_file.exists() else None
    bm.state.open_project("demo")
    bm.state.current_project_path = None
    bm.state.undo_stack.clear()
    bm.state.redo_stack.clear()
    try:
        yield bm.state
    finally:
        set_clipboard_fallback_for_test(None)
        bm.state.project = ProjectModel.model_validate(orig_dump)
        bm.state.current_project_path = orig_path
        bm.state.undo_stack = orig_undo
        bm.state.redo_stack = orig_redo
        if orig_last_proj is not None:
            last_proj_file.write_bytes(orig_last_proj)
        elif last_proj_file.exists():
            last_proj_file.unlink(missing_ok=True)


def test_main_frame_on_close_vetoes_when_gen_active_or_gen_queue(
    wx_app: wx.App,
    isolated_state: bm.AppState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctrl = StudioController(app_state=isolated_state)
    ctrl.run_generation_sync = True
    frame = EchosphereMainFrame(parent=None, controller=ctrl, debug_mode=False)
    announcements: List[str] = []
    close_calls: List[bool] = []
    monkeypatch.setattr(ctrl, "announce", lambda msg, **kw: announcements.append(msg) or msg)
    monkeypatch.setattr(isolated_state, "close", lambda: close_calls.append(True))

    try:
        # 1. Vetar quando gen_active estiver em andamento
        ctrl.gen_active = GenJob(id="j1", kind="line", line_id="ln-1", label="NARRADOR")
        ctrl.gen_queue = []
        ev_active = wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW)
        ev_active.SetCanVeto(True)
        frame._on_close(ev_active)
        assert ev_active.GetVeto() is True
        assert close_calls == []
        assert any("geração" in a.lower() for a in announcements)

        # 2. Vetar quando gen_queue tiver itens pendentes
        announcements.clear()
        ctrl.gen_active = None
        ctrl.gen_queue = [GenJob(id="j2", kind="line", line_id="ln-2", label="ELENA")]
        ev_queued = wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW)
        ev_queued.SetCanVeto(True)
        frame._on_close(ev_queued)
        assert ev_queued.GetVeto() is True
        assert close_calls == []
        assert any("geração" in a.lower() for a in announcements)

        # 3. Permitir fechamento quando não houver geração ativa nem fila
        ctrl.gen_active = None
        ctrl.gen_queue = []
        ev_ok = wx.CloseEvent(wx.wxEVT_CLOSE_WINDOW)
        ev_ok.SetCanVeto(True)
        frame._on_close(ev_ok)
        assert ev_ok.GetVeto() is False
        assert len(close_calls) == 1
    finally:
        ctrl.gen_active = None
        ctrl.gen_queue = []
        frame.Destroy()
        wx.YieldIfNeeded()


def test_generation_worker_discards_stale_project_jobs_before_and_after_call(
    isolated_state: bm.AppState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctrl = StudioController(app_state=isolated_state, ui_dispatch=lambda fn: fn())
    ctrl.project.id = "proj-A"
    ctrl.project.settings.earcons_enabled = True

    announcements: List[str] = []
    earcons: List[str] = []
    called_lines: List[str] = []
    client_actions: List[str] = []

    monkeypatch.setattr(ctrl, "announce", lambda msg, **kw: announcements.append(msg) or msg)
    monkeypatch.setattr(ctrl, "record_client_action", lambda cat, *a, **kw: client_actions.append(cat))
    monkeypatch.setattr(bm, "api_play_earcon", lambda req: earcons.append(req.kind) or {"ok": True})

    def _fake_generate(req: Any) -> Dict[str, Any]:
        called_lines.append(req.line_id)
        # Usuário troca de projeto durante o 1º job da fila
        ctrl.project.id = "proj-B"
        return {"ok": True, "spoken": "ok"}

    monkeypatch.setattr(bm, "generate_elevenlabs_line", _fake_generate)

    job1 = GenJob(id="j1", kind="line", line_id="ln-a1", label="NARRADOR")
    job2 = GenJob(id="j2", kind="line", line_id="ln-a2", label="ELENA")
    ctrl.gen_queue = [job1, job2]
    ctrl.gen_batch_total = 2
    ctrl.gen_done_count = 0

    process_gen_queue_worker(ctrl)

    # job2 não pode ser chamado no proj-B; fila órfã deve ser limpa; sem anúncio/earcon no proj-B
    assert called_lines == ["ln-a1"]
    assert ctrl.gen_queue == []
    assert ctrl.gen_active is None
    assert announcements == []
    assert earcons == []
    assert client_actions == []

    # Caso 2: job já carrega project_id diferente do projeto atual antes da chamada
    stale_job = GenJob(id="j3", kind="line", line_id="ln-a3", label="MARCOS")
    setattr(stale_job, "project_id", "proj-A")
    ctrl.gen_queue = [stale_job]
    ctrl.gen_batch_total = 1
    ctrl.gen_done_count = 0

    process_gen_queue_worker(ctrl)
    assert called_lines == ["ln-a1"]
    assert ctrl.gen_queue == []
    assert announcements == []
    assert earcons == []


def test_locate_word_at_skips_deleted_words_and_select_word_cursor_validates_ids(
    isolated_state: bm.AppState,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctrl = StudioController(app_state=isolated_state, ui_dispatch=lambda fn: fn())
    sc0 = ctrl.get_all_scenes()[0]
    ln0 = sc0.lines[0]
    assert len(ln0.words) >= 2

    # Marca a 1ª palavra como deletada e consulta no instante dela
    w0, w1 = ln0.words[0], ln0.words[1]
    w0.deleted = True
    w1.deleted = False
    loc = ctrl.locate_word_at(w0.start_ms + 1)
    assert loc is not None
    assert loc["word"].id == w1.id

    # Quando todas as palavras da linha estão deletadas, locate_word_at retorna None
    for w in ln0.words:
        w.deleted = True
    assert ctrl.locate_word_at(w0.start_ms + 1) is None

    # Restaura palavras e valida select_word_cursor
    for w in ln0.words:
        w.deleted = False
    ctrl.project.selected_scene_id = sc0.id
    ctrl.project.selected_line_id = ln0.id
    ctrl.project.selected_word_id = w0.id
    ctrl.project.cursor_ms = int(w0.start_ms)

    stop_calls: List[bool] = []
    monkeypatch.setattr(bm, "transport_stop", lambda: stop_calls.append(True) or {"ok": True})
    ctrl.project.is_playing = True

    # Cena inexistente não sobrescreve cursor nem para transporte
    ctrl.select_word_cursor("w-ghost", 9999, ln0.id, "scene-inexistente")
    assert ctrl.project.selected_scene_id == sc0.id
    assert ctrl.project.selected_line_id == ln0.id
    assert ctrl.project.selected_word_id == w0.id
    assert ctrl.project.cursor_ms == int(w0.start_ms)
    assert stop_calls == []

    # Fala inexistente não sobrescreve cursor
    ctrl.select_word_cursor("w-ghost", 9999, "line-inexistente", sc0.id)
    assert ctrl.project.selected_scene_id == sc0.id
    assert ctrl.project.selected_line_id == ln0.id
    assert ctrl.project.selected_word_id == w0.id
    assert stop_calls == []

    # Cena e fala válidas movem o cursor corretamente
    ctrl.select_word_cursor(w1.id, int(w1.start_ms), ln0.id, sc0.id)
    assert ctrl.project.selected_scene_id == sc0.id
    assert ctrl.project.selected_line_id == ln0.id
    assert ctrl.project.selected_word_id == w1.id
    assert ctrl.project.cursor_ms == int(w1.start_ms)
    assert len(stop_calls) == 1


def test_handle_script_copy_text_copies_word_and_line_selections(
    wx_app: wx.App,
    isolated_state: bm.AppState,
) -> None:
    ctrl = StudioController(app_state=isolated_state)
    ctrl.run_generation_sync = True
    frame = EchosphereMainFrame(parent=None, controller=ctrl, debug_mode=False)
    sp = frame.script_panel
    sp.sync_from_project()
    set_clipboard_fallback_for_test("")

    try:
        sc0 = ctrl.get_all_scenes()[0]
        assert len(sc0.lines) >= 2
        ln0, ln1 = sc0.lines[0], sc0.lines[1]
        assert len(ln0.words) >= 2

        # 1. Seleção de palavras (kind == "words")
        sp.selection = {
            "kind": "words",
            "line_id": ln0.id,
            "anchor_word_id": ln0.words[0].id,
            "focus_word_id": ln0.words[1].id,
        }
        assert handle_script_copy_text(sp) is True
        _, copied_words = read_clipboard_payload()
        expected_words = f"{ln0.words[0].text} {ln0.words[1].text}".strip()
        assert copied_words == expected_words

        # 2. Seleção contínua de múltiplas falas (kind == "lines")
        sp.selection = {
            "kind": "lines",
            "anchor_line_id": ln0.id,
            "focus_line_id": ln1.id,
        }
        assert handle_script_copy_text(sp) is True
        _, copied_lines = read_clipboard_payload()
        assert ln0.speaker in copied_lines and ln1.speaker in copied_lines
        assert len(copied_lines.splitlines()) == 2

        # 3. Seleção não-contígua explícita via line_ids
        if len(sc0.lines) >= 3:
            ln2 = sc0.lines[2]
            sp.selection = {
                "kind": "lines",
                "line_ids": [ln0.id, ln2.id],
            }
            assert handle_script_copy_text(sp) is True
            _, copied_explicit = read_clipboard_payload()
            assert len(copied_explicit.splitlines()) == 2
            assert ln0.speaker in copied_explicit and ln2.speaker in copied_explicit

        # 4. Sem seleção: copia a fala atual limpa
        sp.selection = None
        sp.move_to_global(0)
        assert handle_script_copy_text(sp) is True
        _, copied_single = read_clipboard_payload()
        assert copied_single.startswith(f"{ln0.speaker}:")
    finally:
        set_clipboard_fallback_for_test(None)
        frame.Destroy()
        wx.YieldIfNeeded()
