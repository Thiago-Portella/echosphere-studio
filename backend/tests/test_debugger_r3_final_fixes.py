"""Testes TDD (Rodada 3 — Onda 3 cirúrgica) para os 3 bugs finais: R3-1, R3-2 e R3-3."""

from __future__ import annotations

import gc
from typing import Any, Callable, List

import pytest
import wx

import backend.main as bm
from backend.engine.scene_bus_render_service import resolve_hierarchical_voice_params
from backend.models.project import (
    Act,
    DialogueLine,
    ProjectModel,
    Scene,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)
from backend.routes.schemas_script_tracks import LineTrackGainRequest, ScriptAdjustVolumeRequest
from backend.routes.script_timing_record_routes import cut_word
from backend.routes.volume_character_service import adjust_script_volume_impl, set_voice_track_gain_impl
from backend.routes.volume_scope_service import apply_gain_to_line_or_speaker
from ui_wx.controller import StudioController
import ui_wx.dialogs.generate_sfx_dialog as gen_mod
from ui_wx.main_frame import EchosphereMainFrame


@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    return wx.App.Get() or wx.App(False)


@pytest.fixture()
def isolated_state():
    prev_proj = bm.state.project
    prev_path = bm.state.current_project_path
    prev_undo = list(bm.state.undo_stack)
    prev_redo = list(bm.state.redo_stack)
    bm.state.audio_engine._headless_test_stream_disabled = True
    try:
        yield bm.state
    finally:
        bm.state.audio_engine._headless_test_stream_disabled = False
        bm.state.project = prev_proj
        bm.state.current_project_path = prev_path
        bm.state.undo_stack = prev_undo
        bm.state.redo_stack = prev_redo


def _make_chorus_project(
    *,
    speaker: str = "ALICE, BOB",
    speakers: List[str] | None = None,
    include_solo_alice: bool = True,
) -> ProjectModel:
    w1 = WordToken(id="r3-w1", text="Vamos", start_ms=0, end_ms=400)
    w2 = WordToken(id="r3-w2", text="juntos", start_ms=420, end_ms=850)
    t_alice = VoiceTrack(
        id="r3-t-alice",
        label="ALICE",
        speaker="ALICE",
        enabled=True,
        pan=0.0,
        gain_db=0.0,
        spatial_explicitly_set=False,
    )
    t_bob = VoiceTrack(
        id="r3-t-bob",
        label="BOB",
        speaker="BOB",
        enabled=True,
        pan=0.0,
        gain_db=0.0,
        spatial_explicitly_set=False,
    )
    chorus_line = DialogueLine(
        id="r3-ln-chorus",
        speaker=speaker,
        speakers=speakers if speakers is not None else ["ALICE", "BOB"],
        text="Vamos juntos",
        start_ms=0,
        end_ms=850,
        gain_db=0.0,
        spatial_explicitly_set=False,
        words=[w1, w2],
        voice_tracks=[t_alice, t_bob],
        active_track_id="r3-t-alice",
        is_multi_track=True,
    )
    lines: List[DialogueLine] = [chorus_line]
    if include_solo_alice:
        ws = WordToken(id="r3-ws1", text="Solo", start_ms=1100, end_ms=1500)
        ts = VoiceTrack(
            id="r3-t-alice-solo",
            label="ALICE",
            speaker="ALICE",
            enabled=True,
            pan=0.0,
            gain_db=0.0,
        )
        solo_line = DialogueLine(
            id="r3-ln-solo",
            speaker="ALICE",
            speakers=["ALICE"],
            text="Solo",
            start_ms=1100,
            end_ms=1500,
            gain_db=0.0,
            words=[ws],
            voice_tracks=[ts],
            active_track_id="r3-t-alice-solo",
        )
        lines.append(solo_line)
    sc = Scene(id="r3-sc1", title="Cena R3", lines=lines, scene_events=[])
    return ProjectModel(
        id="proj-r3-final",
        title="Projeto R3",
        acts=[Act(id="r3-act1", title="Ato 1", scenes=[sc])],
        voice_cast={
            "ALICE": VoiceCastMember(speaker="ALICE", voice_id="v-alice", voice_name="Alice", gain_db=0.0),
            "BOB": VoiceCastMember(speaker="BOB", voice_id="v-bob", voice_name="Bob", gain_db=0.0),
        },
        selected_scene_id="r3-sc1",
        selected_line_id="r3-ln-chorus",
        selected_word_id="r3-w1",
        cursor_ms=0,
    )


# ---------------------------------------------------------------------------
# Bug R3-1: GenerateSfxDialog deve ler "anchored_event" (e preservar fallback "event")
# ---------------------------------------------------------------------------


def test_r3_1_generate_sfx_dialog_reads_anchored_event_and_legacy_event_fallback(
    wx_app: wx.App, isolated_state: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ = wx_app
    isolated_state.open_project("demo")
    isolated_state.current_project_path = None
    ctrl = StudioController(app_state=isolated_state)
    ctrl.run_generation_sync = True
    frame = EchosphereMainFrame(parent=None, controller=ctrl, debug_mode=False)
    try:
        # 1) Payload real de POST /api/sfx/generate (sfx_clipboard_gen_routes.py:192)
        real_event = {"id": "evt-real", "name": "Trovão real", "layer": "SFX", "anchor_word_id": "w-1"}
        monkeypatch.setattr(
            ctrl,
            "generate_sfx",
            lambda _payload: {"ok": True, "anchored_event": real_event, "spoken": "Efeito gerado."},
        )
        dlg_real = gen_mod.GenerateSfxDialog(frame, ctrl, initial_prompt="Trovão distante")
        try:
            dlg_real._on_generate_click(wx.CommandEvent())
            assert dlg_real.anchored_event == real_event
            assert dlg_real.generated_event == real_event
        finally:
            dlg_real.Destroy()

        # 2) Compatibilidade com mocks legados que retornam chave "event"
        legacy_event = {"id": "evt-legacy", "name": "Vento legado", "layer": "AMBIENCE"}
        monkeypatch.setattr(
            ctrl,
            "generate_sfx",
            lambda _payload: {"ok": True, "event": legacy_event, "spoken": "Ok"},
        )
        dlg_legacy = gen_mod.GenerateSfxDialog(frame, ctrl, initial_prompt="Vento suave")
        try:
            dlg_legacy._on_generate_click(wx.CommandEvent())
            assert dlg_legacy.anchored_event == legacy_event
            assert dlg_legacy.generated_event == legacy_event
        finally:
            dlg_legacy.Destroy()
    finally:
        if getattr(frame, "timer", None) and frame.timer.IsRunning():
            frame.timer.Stop()
        frame.Destroy()
        wx.YieldIfNeeded()
        gc.collect()


# ---------------------------------------------------------------------------
# Bug R3-2: Ganho de 1 locutor em coro NÃO contamina outros locutores nem line.gain_db
# ---------------------------------------------------------------------------


def test_r3_2_apply_gain_to_line_or_speaker_chorus_does_not_contaminate_bob() -> None:
    proj = _make_chorus_project(speaker="ALICE E BOB", speakers=[])
    line = proj.acts[0].scenes[0].lines[0]
    trk_alice, trk_bob = line.voice_tracks[0], line.voice_tracks[1]

    old_g, new_g, changed = apply_gain_to_line_or_speaker(
        line, abs_gain_db=6.0, target_speaker="ALICE", mark_explicit=True
    )
    assert (old_g, new_g, changed) == (0.0, 6.0, True)
    assert trk_alice.gain_db == 6.0
    assert trk_alice.spatial_explicitly_set is True
    assert trk_bob.gain_db == 0.0
    assert line.gain_db == 0.0
    assert line.spatial_explicitly_set is False

    _, eff_alice = resolve_hierarchical_voice_params(proj, line, "ALICE", trk_alice)
    _, eff_bob = resolve_hierarchical_voice_params(proj, line, "BOB", trk_bob)
    assert eff_alice == 6.0
    assert eff_bob == 0.0


def test_r3_2_adjust_script_volume_character_chorus_keeps_bob_at_zero_db(
    isolated_state: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = _make_chorus_project()
    isolated_state.project = proj
    isolated_state.current_project_path = None
    monkeypatch.setattr(isolated_state, "auto_save", lambda: None)

    line = proj.acts[0].scenes[0].lines[0]
    solo_line = proj.acts[0].scenes[0].lines[1]
    trk_alice, trk_bob = line.voice_tracks[0], line.voice_tracks[1]

    res = adjust_script_volume_impl(
        ScriptAdjustVolumeRequest(
            line_id=line.id,
            speaker="ALICE",
            gain_db=6.0,
            selection_kind="none",
            auto_preview=False,
        )
    )
    assert res["ok"] is True
    assert res["scope"] == "CHARACTER"
    assert res["gain_db"] == 6.0
    assert solo_line.gain_db == 6.0
    assert trk_alice.gain_db == 6.0
    assert trk_alice.spatial_explicitly_set is True
    assert trk_bob.gain_db == 0.0
    assert line.gain_db == 0.0

    _, eff_alice = resolve_hierarchical_voice_params(proj, line, "ALICE", trk_alice)
    _, eff_bob = resolve_hierarchical_voice_params(proj, line, "BOB", trk_bob)
    assert eff_alice == 6.0
    assert eff_bob == 0.0


def test_r3_2_set_voice_track_gain_chorus_does_not_overwrite_line_gain_while_solo_syncs(
    isolated_state: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = _make_chorus_project()
    isolated_state.project = proj
    isolated_state.current_project_path = None
    monkeypatch.setattr(isolated_state, "auto_save", lambda: None)

    chorus_line = proj.acts[0].scenes[0].lines[0]
    solo_line = proj.acts[0].scenes[0].lines[1]
    trk_alice, trk_bob = chorus_line.voice_tracks[0], chorus_line.voice_tracks[1]

    # 1) Em fala multi-personagem, ajustar faixa de ALICE para +6 dB não sobrescreve line.gain_db
    res_ch = set_voice_track_gain_impl(
        LineTrackGainRequest(
            line_id=chorus_line.id,
            track_id=trk_alice.id,
            speaker="ALICE",
            gain_db=6.0,
            auto_preview=False,
        )
    )
    assert res_ch["ok"] is True
    assert trk_alice.gain_db == 6.0
    assert trk_alice.spatial_explicitly_set is True
    assert trk_bob.gain_db == 0.0
    assert chorus_line.gain_db == 0.0

    _, eff_alice = resolve_hierarchical_voice_params(proj, chorus_line, "ALICE", trk_alice)
    _, eff_bob = resolve_hierarchical_voice_params(proj, chorus_line, "BOB", trk_bob)
    assert eff_alice == 6.0
    assert eff_bob == 0.0

    # 2) Em fala mono-personagem, continua sincronizando line.gain_db e line.spatial_explicitly_set
    res_solo = set_voice_track_gain_impl(
        LineTrackGainRequest(
            line_id=solo_line.id,
            track_id=solo_line.voice_tracks[0].id,
            speaker="ALICE",
            gain_db=-3.5,
            auto_preview=False,
        )
    )
    assert res_solo["ok"] is True
    assert solo_line.gain_db == -3.5
    assert solo_line.spatial_explicitly_set is True
    assert solo_line.voice_tracks[0].gain_db == -3.5


# ---------------------------------------------------------------------------
# Bug R3-3: cut_word restaura selection_start_ms/selection_end_ms em falha e exceção
# ---------------------------------------------------------------------------


def test_r3_3_cut_word_restores_previous_selection_on_failure_and_exception(
    isolated_state: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = _make_chorus_project(include_solo_alice=False)
    proj.selection_start_ms = 120
    proj.selection_end_ms = 340
    isolated_state.project = proj
    isolated_state.current_project_path = None
    isolated_state.undo_stack.clear()
    isolated_state.redo_stack.clear()

    # 1) Falha lógica (ok=False) com intervalo explícito: restaura seleção prévia e undo_stack
    monkeypatch.setattr(
        isolated_state.audio_engine,
        "delete_word_or_selection_with_ripple",
        lambda _p, _wid: {"ok": False, "spoken": "Falha simulada no corte."},
    )
    res_fail = cut_word(start_ms=500, end_ms=800)
    assert res_fail["ok"] is False
    assert isolated_state.project.selection_start_ms == 120
    assert isolated_state.project.selection_end_ms == 340
    assert len(isolated_state.undo_stack) == 0

    # 2) Exceção durante o corte com intervalo explícito: restaura seleção prévia e undo_stack
    def _boom(_p: Any, _wid: Any) -> Any:
        raise RuntimeError("Erro de IO simulado")

    monkeypatch.setattr(isolated_state.audio_engine, "delete_word_or_selection_with_ripple", _boom)
    with pytest.raises(RuntimeError, match="Erro de IO simulado"):
        cut_word(start_ms=600, end_ms=820)
    assert isolated_state.project.selection_start_ms == 120
    assert isolated_state.project.selection_end_ms == 340
    assert len(isolated_state.undo_stack) == 0
