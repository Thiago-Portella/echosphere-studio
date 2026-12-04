from __future__ import annotations

import copy
from unittest.mock import patch

import pytest
import wx

import backend.main as bm
from backend.models.project import (
    Act,
    DialogueLine,
    ProjectModel,
    Scene,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)
from backend.routes.schemas_script_tracks import LineTrackGainRequest, ScriptAdjustVolumeRequest
from backend.routes.volume_character_service import (
    adjust_script_volume_impl,
    set_voice_track_gain_impl,
)
from backend.routes.volume_scope_service import MAX_GAIN_DB
from ui_wx.controller import StudioController
from ui_wx.panels.script.line_edit_actions import announce_line_comment
from ui_wx.panels.script.vst_playback_and_hygiene_actions import (
    trigger_contextual_space_playback,
)
from ui_wx.panels.script_panel import ScriptTimelinePanel
from ui_wx.panels.vst_rack_panel import VstRackPanel


@pytest.fixture(scope="module")
def wx_app():
    app = wx.GetApp()
    created = False
    if app is None:
        app = wx.App(False)
        created = True
    yield app
    if created:
        app.Destroy()


@pytest.fixture()
def isolated_app_state():
    orig_project = copy.deepcopy(bm.state.project)
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    try:
        yield bm.state
    finally:
        bm.state.project = orig_project
        bm.state.undo_stack[:] = orig_undo
        bm.state.redo_stack[:] = orig_redo


def _make_line(
    line_id: str,
    speaker: str,
    text: str,
    start_ms: int,
    end_ms: int,
    gain_db: float = 0.0,
    editor_notes: list[str] | None = None,
    voice_tracks: list[VoiceTrack] | None = None,
) -> DialogueLine:
    tracks = (
        voice_tracks
        if voice_tracks is not None
        else [VoiceTrack(id=f"trk-{line_id}", label=f"Voz {speaker}", speaker=speaker, gain_db=gain_db)]
    )
    return DialogueLine(
        id=line_id,
        speaker=speaker,
        speakers=[speaker],
        text=text,
        start_ms=start_ms,
        end_ms=end_ms,
        gain_db=gain_db,
        editor_notes=list(editor_notes or []),
        active_track_id=tracks[0].id if tracks else None,
        voice_tracks=tracks,
        words=[WordToken(id=f"w-{line_id}-1", text=text, start_ms=start_ms, end_ms=end_ms)],
    )


def test_bug_057_non_contiguous_selection_comment_summary_and_play_count(wx_app, isolated_app_state) -> None:
    l0 = _make_line("L0", "Alice", "Primeira fala", 0, 1000, editor_notes=["nota A"])
    l1 = _make_line("L1", "Bob", "Fala intermediaria", 1000, 2000, editor_notes=["nota B"])
    l2 = _make_line("L2", "Alice", "Segunda fala", 2000, 3000, editor_notes=["nota C"])
    scene = Scene(id="sc-57", title="Cena 57", lines=[l0, l1, l2])
    isolated_app_state.project = ProjectModel(
        id="proj-57",
        title="Teste BUG-057",
        acts=[Act(id="act-57", title="Ato 1", scenes=[scene])],
        selected_scene_id="sc-57",
        selected_line_id="L0",
    )

    frame = wx.Frame(None)
    try:
        ctrl = StudioController(app_state=isolated_app_state)
        announcements: list[str] = []
        recorded_actions: list[tuple[str, str]] = []
        ctrl.announce = lambda msg, interrupt=True: announcements.append(str(msg))
        ctrl.record_client_action = lambda cat, summary, details=None, panel=None: recorded_actions.append(
            (str(cat), str(summary))
        )
        ctrl.is_currently_playing = lambda: False
        ctrl.start_playback = lambda **kwargs: None

        panel = ScriptTimelinePanel(frame, ctrl)
        panel.sync_from_project()
        panel.move_to_global(0)

        non_contig_sel = {"kind": "lines", "line_ids": ["L0", "L2"]}
        panel.apply_selection(non_contig_sel, "SCRIPT_SELECT_SPEAKER")

        assert any(cat == "SCRIPT_SELECT_SPEAKER" and "Seleção de falas: 2 falas" in summary for cat, summary in recorded_actions)
        assert all("3 falas" not in summary for _, summary in recorded_actions)

        announcements.clear()
        announce_line_comment(panel)
        assert len(announcements) == 1
        assert "nota A" in announcements[0]
        assert "nota C" in announcements[0]
        assert "nota B" not in announcements[0]
        assert "Bob" not in announcements[0]

        recorded_actions.clear()
        assert trigger_contextual_space_playback(panel, loop=False, ctrl=False) is True
        assert any(
            cat == "SELECTION_PLAY" and "Reproduzindo 2 falas selecionadas" in summary
            for cat, summary in recorded_actions
        )
        assert all("3 falas" not in summary for _, summary in recorded_actions)

        # Regressão: apply_selection com kind="words" não deve exigir chaves ga/gb
        recorded_actions.clear()
        word_id = l0.words[0].id
        panel.apply_selection(
            {"kind": "words", "line_id": "L0", "anchor_word_id": word_id, "focus_word_id": word_id},
            "SELECTION_START",
        )
        assert any(cat == "SELECTION_START" and "Seleção de palavras:" in summary for cat, summary in recorded_actions)
    finally:
        frame.Destroy()


def test_bug_058_vst_rack_clears_soloed_band_on_external_mutations(wx_app, isolated_app_state) -> None:
    host = isolated_app_state.audio_engine.vst_host
    line = _make_line("ln-58", "NARRADOR", "Fala de teste.", 0, 1000)
    scene = Scene(id="sc-58", title="Cena 58", lines=[line])

    p1 = host.create_plugin_instance("vst3.reaeq")
    p2 = host.create_plugin_instance("vst3.reaeq")
    assert p1.instance_id != p2.instance_id
    shared_param_id = p1.parameters[0].id

    proj_a = ProjectModel(
        id="proj-58-a",
        title="Projeto A",
        acts=[Act(id="act-58-a", title="Ato 1", scenes=[scene])],
        selected_scene_id="sc-58",
        selected_line_id="ln-58",
        stems={StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes", fx_chain=[p1])},
    )
    isolated_app_state.project = proj_a

    frame = wx.Frame(None)
    try:
        ctrl = StudioController(app_state=isolated_app_state)
        announcements: list[str] = []
        ctrl.announce = lambda msg, interrupt=True: announcements.append(str(msg))
        panel = VstRackPanel(frame, ctrl)
        panel.sync_from_project()

        def _assert_no_stale_solo() -> None:
            assert panel.soloed_band_param_id is None
            for row in range(panel.list_ctrl.GetItemCount()):
                assert "[SOLO EQ ATIVO]" not in panel.list_ctrl.GetItemText(row, 1)
            announcements.clear()
            panel.announce_current_parameter()
            assert all("[Solo de Banda Ativo]" not in msg for msg in announcements)

        def _activate_solo_on_first_param() -> None:
            panel.selected_param_idx = 0
            panel.sync_from_project()
            with patch.object(bm, "probe_eq_solo", return_value={"ok": True, "spoken": "Solo ativo."}):
                panel.toggle_eq_band_solo()
            assert panel.soloed_band_param_id == shared_param_id

        # 1. Remoção externa do plugin via undo() limpa o solo
        isolated_app_state.undo_stack.clear()
        isolated_app_state.project.stems[StemLayer.VOICES].fx_chain = []
        isolated_app_state.push_undo("Estado antes de inserir P1")
        isolated_app_state.project.stems[StemLayer.VOICES].fx_chain = [p1]
        panel.sync_from_project()
        _activate_solo_on_first_param()

        bm.api_project_undo()
        panel.sync_from_project()
        _assert_no_stale_solo()

        # 2. Substituição externa de P1 por outra instância P2 com o mesmo param_id limpa o solo
        isolated_app_state.project.stems[StemLayer.VOICES].fx_chain = [p1]
        panel.sync_from_project()
        _activate_solo_on_first_param()

        isolated_app_state.project.stems[StemLayer.VOICES].fx_chain = [p2]
        panel.sync_from_project()
        _assert_no_stale_solo()

        # 3. Troca externa para outro ProjectModel (mesmo mantendo mesma instance_id) limpa o solo
        _activate_solo_on_first_param()
        p2_clone = copy.deepcopy(p2)
        proj_b = ProjectModel(
            id="proj-58-b",
            title="Projeto B",
            acts=[Act(id="act-58-b", title="Ato 1", scenes=[copy.deepcopy(scene)])],
            selected_scene_id="sc-58",
            selected_line_id="ln-58",
            stems={StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes", fx_chain=[p2_clone])},
        )
        isolated_app_state.project = proj_b
        panel.sync_from_project()
        _assert_no_stale_solo()

        # 4. Remoção do parâmetro da lista de parâmetros do plugin ativo também limpa o solo
        _activate_solo_on_first_param()
        p2_clone.parameters = [p for p in p2_clone.parameters if p.id != shared_param_id]
        panel.sync_from_project()
        _assert_no_stale_solo()
    finally:
        frame.Destroy()


def test_bug_059_case_a_adjust_volume_character_solo_multitrack_undo_and_autosave(isolated_app_state) -> None:
    t0 = VoiceTrack(id="trk-a0", label="Take 1", speaker="ALICE", gain_db=MAX_GAIN_DB)
    t1 = VoiceTrack(id="trk-a1", label="Take 2", speaker="ALICE", gain_db=0.0)
    line = _make_line(
        "ln-59-a",
        "ALICE",
        "Fala solo com duas faixas.",
        0,
        1000,
        gain_db=MAX_GAIN_DB,
        voice_tracks=[t0, t1],
    )
    scene = Scene(id="sc-59-a", title="Cena 59A", lines=[line])
    isolated_app_state.project = ProjectModel(
        id="proj-59-a",
        title="Teste BUG-059A",
        acts=[Act(id="act-59-a", title="Ato 1", scenes=[scene])],
        selected_scene_id="sc-59-a",
        selected_line_id="ln-59-a",
        voice_cast={"ALICE": VoiceCastMember(speaker="ALICE", voice_id="v1", voice_name="Alice", gain_db=MAX_GAIN_DB)},
    )
    isolated_app_state.undo_stack.clear()
    isolated_app_state.redo_stack.clear()
    undo_before = len(isolated_app_state.undo_stack)

    with patch.object(isolated_app_state, "auto_save") as mock_auto_save:
        resp = adjust_script_volume_impl(
            ScriptAdjustVolumeRequest(
                line_id="ln-59-a",
                delta_db=2.0,
                auto_preview=False,
            )
        )
        assert resp["ok"] is True
        assert t1.gain_db == pytest.approx(2.0)
        assert len(isolated_app_state.undo_stack) == undo_before + 1
        assert mock_auto_save.call_count == 1

    bm.api_project_undo()
    restored_line = isolated_app_state.project.acts[0].scenes[0].lines[0]
    restored_t1 = next(t for t in restored_line.voice_tracks if t.id == "trk-a1")
    assert restored_t1.gain_db == pytest.approx(0.0)


def test_bug_059_case_b_set_voice_track_gain_secondary_solo_line_gain_undo_and_autosave(isolated_app_state) -> None:
    primary = _make_line(
        "ln-59-b1",
        "ALICE",
        "Fala primaria no limite.",
        0,
        1000,
        gain_db=MAX_GAIN_DB,
    )
    sec_track = VoiceTrack(id="trk-b2", label="Voz ALICE", speaker="ALICE", gain_db=MAX_GAIN_DB)
    secondary = _make_line(
        "ln-59-b2",
        "ALICE",
        "Fala secundaria com line.gain_db defasado.",
        1000,
        2000,
        gain_db=0.0,
        voice_tracks=[sec_track],
    )
    scene = Scene(id="sc-59-b", title="Cena 59B", lines=[primary, secondary])
    isolated_app_state.project = ProjectModel(
        id="proj-59-b",
        title="Teste BUG-059B",
        acts=[Act(id="act-59-b", title="Ato 1", scenes=[scene])],
        selected_scene_id="sc-59-b",
        selected_line_id="ln-59-b1",
    )
    isolated_app_state.undo_stack.clear()
    isolated_app_state.redo_stack.clear()
    undo_before = len(isolated_app_state.undo_stack)

    with patch.object(isolated_app_state, "auto_save") as mock_auto_save:
        resp = set_voice_track_gain_impl(
            LineTrackGainRequest(
                line_id="ln-59-b1",
                delta_db=2.0,
                line_ids=["ln-59-b1", "ln-59-b2"],
                auto_preview=False,
            )
        )
        assert resp["ok"] is True
        assert secondary.gain_db == pytest.approx(MAX_GAIN_DB)
        assert len(isolated_app_state.undo_stack) == undo_before + 1
        assert mock_auto_save.call_count == 1

    bm.api_project_undo()
    restored_secondary = isolated_app_state.project.acts[0].scenes[0].lines[1]
    assert restored_secondary.gain_db == pytest.approx(0.0)
