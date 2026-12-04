from __future__ import annotations

import copy
from pathlib import Path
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
from backend.models.schema.dialogue_track_ops import (
    remove_voice_track_from_line,
    toggle_track_enabled_on_line,
)
from backend.routes.command_diagnostic_routes import run_natural_command
from backend.routes.schemas_script_tracks import (
    CommandRequest,
    LineTrackGainRequest,
    ScriptAdjustVolumeRequest,
)
from backend.routes.volume_character_service import (
    adjust_script_volume_impl,
    set_voice_track_gain_impl,
)
from backend.routes.volume_scope_service import MAX_GAIN_DB
from ui_wx.controller import StudioController
from ui_wx.panels.script.key_nav_selection_handler import handle_nav_selection_key
from ui_wx.panels.script_panel import ScriptTimelinePanel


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
    speakers: list[str] | None = None,
    voice_tracks: list[VoiceTrack] | None = None,
    last_generated_speaker: str | None = None,
) -> DialogueLine:
    spk_list = list(speakers) if speakers is not None else [speaker]
    tracks = (
        voice_tracks
        if voice_tracks is not None
        else [VoiceTrack(id=f"trk-{line_id}", label=f"Voz {speaker}", speaker=spk_list[0], gain_db=gain_db)]
    )
    return DialogueLine(
        id=line_id,
        speaker=speaker,
        speakers=spk_list,
        text=text,
        start_ms=start_ms,
        end_ms=end_ms,
        gain_db=gain_db,
        last_generated_speaker=last_generated_speaker,
        active_track_id=tracks[0].id if tracks else None,
        voice_tracks=tracks,
        words=[WordToken(id=f"w-{line_id}-1", text=text, start_ms=start_ms, end_ms=end_ms)],
    )


def test_bug_060_single_line_multitrack_desync_and_chorus_undo_and_autosave(isolated_app_state) -> None:
    # Caso 1: fala solo multi-faixa com line.gain_db=MAX_GAIN_DB, t0=MAX_GAIN_DB, t1=0.0
    t0 = VoiceTrack(id="trk-60-0", label="Take 1", speaker="ALICE", gain_db=MAX_GAIN_DB)
    t1 = VoiceTrack(id="trk-60-1", label="Take 2", speaker="ALICE", gain_db=0.0)
    line_solo = _make_line("ln-60-1", "ALICE", "Fala solo multi-faixa", 0, 1000, gain_db=MAX_GAIN_DB, voice_tracks=[t0, t1])
    isolated_app_state.project = ProjectModel(
        id="proj-60-1",
        title="Teste BUG-060 Caso 1",
        acts=[Act(id="act-60", title="Ato 1", scenes=[Scene(id="sc-60", title="Cena 60", lines=[line_solo])])],
        selected_scene_id="sc-60",
        selected_line_id="ln-60-1",
    )
    isolated_app_state.undo_stack.clear()
    isolated_app_state.redo_stack.clear()

    with patch.object(isolated_app_state, "auto_save") as mock_save:
        resp = adjust_script_volume_impl(
            ScriptAdjustVolumeRequest(line_id="ln-60-1", selection_kind="single_line", delta_db=2.0, auto_preview=False)
        )
        assert resp["ok"] is True
        assert t1.gain_db == pytest.approx(2.0)
        assert len(isolated_app_state.undo_stack) == 1
        assert mock_save.call_count == 1

    bm.api_project_undo()
    restored_t1 = next(t for t in isolated_app_state.project.acts[0].scenes[0].lines[0].voice_tracks if t.id == "trk-60-1")
    assert restored_t1.gain_db == pytest.approx(0.0)

    # Caso 2: fala solo dessincronizada com line.gain_db=0.0, t0=MAX_GAIN_DB
    t_desync = VoiceTrack(id="trk-60-desync", label="Voz ALICE", speaker="ALICE", gain_db=MAX_GAIN_DB)
    line_desync = _make_line("ln-60-2", "ALICE", "Fala dessincronizada", 0, 1000, gain_db=0.0, voice_tracks=[t_desync])
    isolated_app_state.project = ProjectModel(
        id="proj-60-2",
        title="Teste BUG-060 Caso 2",
        acts=[Act(id="act-60", title="Ato 1", scenes=[Scene(id="sc-60", title="Cena 60", lines=[line_desync])])],
        selected_scene_id="sc-60",
        selected_line_id="ln-60-2",
    )
    isolated_app_state.undo_stack.clear()
    isolated_app_state.redo_stack.clear()

    with patch.object(isolated_app_state, "auto_save") as mock_save:
        resp = adjust_script_volume_impl(
            ScriptAdjustVolumeRequest(line_id="ln-60-2", selection_kind="single_line", delta_db=2.0, auto_preview=False)
        )
        assert resp["ok"] is True
        assert line_desync.gain_db == pytest.approx(MAX_GAIN_DB)
        assert len(isolated_app_state.undo_stack) == 1
        assert mock_save.call_count == 1

    bm.api_project_undo()
    assert isolated_app_state.project.acts[0].scenes[0].lines[0].gain_db == pytest.approx(0.0)

    # Caso 3: fala de coro com 2 faixas de ALICE (MAX_GAIN_DB e 0.0)
    ta0 = VoiceTrack(id="trk-c0", label="Alice 1", speaker="ALICE", gain_db=MAX_GAIN_DB)
    ta1 = VoiceTrack(id="trk-c1", label="Alice 2", speaker="ALICE", gain_db=0.0)
    tb0 = VoiceTrack(id="trk-cb", label="Bob", speaker="BOB", gain_db=0.0)
    line_chorus = _make_line(
        "ln-60-3",
        "ALICE, BOB",
        "Coro junto",
        0,
        1000,
        gain_db=MAX_GAIN_DB,
        speakers=["ALICE", "BOB"],
        voice_tracks=[ta0, ta1, tb0],
        last_generated_speaker="ALICE",
    )
    isolated_app_state.project = ProjectModel(
        id="proj-60-3",
        title="Teste BUG-060 Caso 3",
        acts=[Act(id="act-60", title="Ato 1", scenes=[Scene(id="sc-60", title="Cena 60", lines=[line_chorus])])],
        selected_scene_id="sc-60",
        selected_line_id="ln-60-3",
    )
    isolated_app_state.undo_stack.clear()
    isolated_app_state.redo_stack.clear()

    with patch.object(isolated_app_state, "auto_save") as mock_save:
        resp = adjust_script_volume_impl(
            ScriptAdjustVolumeRequest(line_id="ln-60-3", selection_kind="single_line", delta_db=2.0, auto_preview=False)
        )
        assert resp["ok"] is True
        assert ta1.gain_db == pytest.approx(2.0)
        assert len(isolated_app_state.undo_stack) == 1
        assert mock_save.call_count == 1


def test_bug_061_set_voice_track_gain_guards_line_and_cast_mutations_at_limit(isolated_app_state) -> None:
    # Caso 1: target_track já em MAX_GAIN_DB, mas line.gain_db e cast.gain_db divergem em 0.0
    trk = VoiceTrack(id="trk-61-a", label="Voz ALICE", speaker="ALICE", gain_db=MAX_GAIN_DB)
    line = _make_line("ln-61-a", "ALICE", "Fala divergente", 0, 1000, gain_db=0.0, voice_tracks=[trk])
    isolated_app_state.project = ProjectModel(
        id="proj-61-a",
        title="Teste BUG-061 Caso 1",
        acts=[Act(id="act-61", title="Ato 1", scenes=[Scene(id="sc-61", title="Cena 61", lines=[line])])],
        selected_scene_id="sc-61",
        selected_line_id="ln-61-a",
        voice_cast={"ALICE": VoiceCastMember(speaker="ALICE", voice_id="v1", voice_name="Alice", gain_db=0.0)},
    )
    isolated_app_state.undo_stack.clear()
    isolated_app_state.redo_stack.clear()

    with patch.object(isolated_app_state, "auto_save") as mock_save:
        resp = set_voice_track_gain_impl(
            LineTrackGainRequest(line_id="ln-61-a", track_id="trk-61-a", delta_db=2.0, auto_preview=False)
        )
        assert resp["ok"] is True
        assert line.gain_db == pytest.approx(MAX_GAIN_DB)
        assert isolated_app_state.project.voice_cast["ALICE"].gain_db == pytest.approx(MAX_GAIN_DB)
        assert len(isolated_app_state.undo_stack) == 1
        assert mock_save.call_count == 1

    bm.api_project_undo()
    assert isolated_app_state.project.acts[0].scenes[0].lines[0].gain_db == pytest.approx(0.0)
    assert isolated_app_state.project.voice_cast["ALICE"].gain_db == pytest.approx(0.0)

    # Caso 2: tudo já em MAX_GAIN_DB e sem membro prévio em voice_cast -> no-op sem criar membro fantasma
    trk2 = VoiceTrack(id="trk-61-b", label="Voz BOB", speaker="BOB", gain_db=MAX_GAIN_DB)
    line2 = _make_line("ln-61-b", "BOB", "Fala no limite", 0, 1000, gain_db=MAX_GAIN_DB, voice_tracks=[trk2])
    isolated_app_state.project = ProjectModel(
        id="proj-61-b",
        title="Teste BUG-061 Caso 2",
        acts=[Act(id="act-61", title="Ato 1", scenes=[Scene(id="sc-61", title="Cena 61", lines=[line2])])],
        selected_scene_id="sc-61",
        selected_line_id="ln-61-b",
        voice_cast={},
    )
    isolated_app_state.undo_stack.clear()
    isolated_app_state.redo_stack.clear()

    with patch.object(isolated_app_state, "auto_save") as mock_save_noop:
        resp2 = set_voice_track_gain_impl(
            LineTrackGainRequest(line_id="ln-61-b", track_id="trk-61-b", delta_db=2.0, auto_preview=False)
        )
        assert resp2["ok"] is True
        assert len(isolated_app_state.undo_stack) == 0
        assert mock_save_noop.call_count == 0
        assert "BOB" not in isolated_app_state.project.voice_cast


def test_bug_062_nav_selection_key_handles_line_ids_only_selection(wx_app, isolated_app_state) -> None:
    l0 = _make_line("L0", "Alice", "Primeira fala", 0, 1000)
    l1 = _make_line("L1", "Bob", "Segunda fala", 1000, 2000)
    l2 = _make_line("L2", "Alice", "Terceira fala", 2000, 3000)
    scene = Scene(id="sc-62", title="Cena 62", lines=[l0, l1, l2])
    isolated_app_state.project = ProjectModel(
        id="proj-62",
        title="Teste BUG-062",
        acts=[Act(id="act-62", title="Ato 1", scenes=[scene])],
        selected_scene_id="sc-62",
        selected_line_id="L0",
    )

    frame = wx.Frame(None)
    try:
        ctrl = StudioController(app_state=isolated_app_state)
        ctrl.announce = lambda msg, interrupt=True: None
        ctrl.record_client_action = lambda *args, **kwargs: None
        panel = ScriptTimelinePanel(frame, ctrl)
        panel.sync_from_project()
        panel.move_to_global(0)

        def _build_ctx(key_code: int, *, ctrl_mod: bool = False, shift_mod: bool = True) -> dict:
            cur_scene = panel.all_scenes[panel.scene_idx]
            lines = cur_scene.lines
            cur_line = lines[panel.line_idx]
            resolved = panel.resolve_selection(panel.selection)
            cur_g = panel.global_index_of(cur_line.id)
            return {
                "key_code": key_code,
                "ctrl": ctrl_mod,
                "alt": False,
                "shift": shift_mod,
                "is_repeat": False,
                "cur_line": cur_line,
                "cur_scene": cur_scene,
                "words": cur_line.words,
                "lines": lines,
                "flat": panel.flat_lines,
                "cur_g": cur_g,
                "resolved": resolved,
                "inside": panel.is_inside_selection(cur_g, panel.word_idx, resolved),
            }

        # Shift+Down com seleção {"kind": "lines", "line_ids": ["L0"]}
        panel.selection = {"kind": "lines", "line_ids": ["L0"]}
        assert handle_nav_selection_key(panel, _build_ctx(wx.WXK_DOWN, ctrl_mod=False, shift_mod=True)) is True
        assert panel.selection["anchor_line_id"] == "L0"
        assert panel.selection["focus_line_id"] == "L1"

        # Ctrl+Shift+End com seleção {"kind": "lines", "line_ids": ["L0"]}
        panel.move_to_global(0)
        panel.selection = {"kind": "lines", "line_ids": ["L0"]}
        assert handle_nav_selection_key(panel, _build_ctx(wx.WXK_END, ctrl_mod=True, shift_mod=True)) is True
        assert panel.selection["anchor_line_id"] == "L0"
        assert panel.selection["focus_line_id"] == "L2"

        # Shift+End em seleção de palavras sem anchor_word_id explícito
        panel.move_to_global(0)
        panel.selection = {"kind": "words", "line_id": "L0"}
        assert handle_nav_selection_key(panel, _build_ctx(wx.WXK_END, ctrl_mod=False, shift_mod=True)) is True
        assert panel.selection["anchor_word_id"] == l0.words[0].id
    finally:
        frame.Destroy()


def test_bug_063_bypass_and_remove_voice_plugin_sync_all_four_chains(isolated_app_state) -> None:
    trk = VoiceTrack(id="trk-63", label="Voz ALICE", speaker="ALICE")
    line = _make_line("ln-63", "ALICE", "Testando plugin vocal", 0, 1000, voice_tracks=[trk])
    isolated_app_state.project = ProjectModel(
        id="proj-63",
        title="Teste BUG-063",
        acts=[Act(id="act-63", title="Ato 1", scenes=[Scene(id="sc-63", title="Cena 63", lines=[line])])],
        selected_scene_id="sc-63",
        selected_line_id="ln-63",
        selected_word_id=line.words[0].id,
        stems={StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes", fx_chain=[])},
        voice_cast={"ALICE": VoiceCastMember(speaker="ALICE", voice_id="v1", voice_name="Alice")},
    )
    proj = isolated_app_state.project

    with patch.object(isolated_app_state, "auto_save"):
        res_add = isolated_app_state.cmd_parser.execute("/plugin vozes reaeq", proj)
        assert res_add["ok"] is True
        assert len(proj.stems[StemLayer.VOICES].fx_chain) == 1
        assert len(line.fx_chain) == 1
        assert len(trk.fx_chain) == 1
        assert len(proj.voice_cast["ALICE"].fx_chain) == 1

        res_bypass = isolated_app_state.cmd_parser.execute("/bypass vozes reaeq", proj)
        assert res_bypass["ok"] is True
        assert proj.stems[StemLayer.VOICES].fx_chain[0].bypassed is True
        assert line.fx_chain[0].bypassed is True
        assert trk.fx_chain[0].bypassed is True
        assert proj.voice_cast["ALICE"].fx_chain[0].bypassed is True

        res_rem = isolated_app_state.cmd_parser.execute("/remover plugin vozes reaeq", proj)
        assert res_rem["ok"] is True
        assert proj.stems[StemLayer.VOICES].fx_chain == []
        assert line.fx_chain == []
        assert trk.fx_chain == []
        assert proj.voice_cast["ALICE"].fx_chain == []


def test_bug_064_eq_preserves_negative_gain_without_cut_keyword(isolated_app_state) -> None:
    line = _make_line("ln-64", "ALICE", "Teste de EQ", 0, 1000)
    isolated_app_state.project = ProjectModel(
        id="proj-64",
        title="Teste BUG-064",
        acts=[Act(id="act-64", title="Ato 1", scenes=[Scene(id="sc-64", title="Cena 64", lines=[line])])],
        selected_scene_id="sc-64",
        selected_line_id="ln-64",
        stems={StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes", fx_chain=[])},
    )
    proj = isolated_app_state.project

    res_neg = isolated_app_state.cmd_parser.execute("/eq voz 250hz -4db", proj)
    assert res_neg["ok"] is True
    assert res_neg["gain_db"] == pytest.approx(-4.0)
    assert "corte de 4 dB" in res_neg["spoken"]
    eq_inst = next(p for p in proj.stems[StemLayer.VOICES].fx_chain if p.plugin_id == "native.vocal_clarity_eq")
    mud_param = next(p for p in eq_inst.parameters if p.id == "mud_cut_db")
    assert mud_param.value == pytest.approx(-4.0)

    res_cut_kw = isolated_app_state.cmd_parser.execute("/eq voz cortar 250hz 4db", proj)
    assert res_cut_kw["ok"] is True
    assert res_cut_kw["gain_db"] == pytest.approx(-4.0)

    res_boost_kw = isolated_app_state.cmd_parser.execute("/eq voz realcar 3.5khz 3db", proj)
    assert res_boost_kw["ok"] is True
    assert res_boost_kw["gain_db"] == pytest.approx(3.0)


def test_bug_065_remove_and_toggle_track_preserve_recorded_and_cache_hash_invariants() -> None:
    # 1. Remover faixa elevenlabs promovendo faixa mic
    trk_el = VoiceTrack(
        id="trk-el-1",
        speaker="ALICE",
        source_type="elevenlabs",
        audio_file_path="el.wav",
        cache_hash="hash-el-1",
        enabled=True,
    )
    trk_mic = VoiceTrack(
        id="trk-mic-1",
        speaker="ALICE",
        source_type="mic",
        audio_file_path="mic.wav",
        cache_hash="stale-mic-hash",
        enabled=True,
    )
    line_rm = DialogueLine(
        id="ln-65-1",
        speaker="ALICE",
        text="Teste",
        active_track_id="trk-el-1",
        cache_hash="hash-el-1",
        is_recorded=False,
        take_id=None,
        voice_tracks=[trk_el, trk_mic],
    )
    assert remove_voice_track_from_line(line_rm, "trk-el-1") is True
    assert line_rm.active_track_id == "trk-mic-1"
    assert line_rm.cache_hash is None
    assert line_rm.is_recorded is True
    assert line_rm.take_id == "trk-mic-1"

    # 2. Desativar faixa elevenlabs promovendo faixa mic
    trk_el2 = VoiceTrack(id="trk-el-2", speaker="ALICE", source_type="elevenlabs", audio_file_path="el2.wav", cache_hash="hash-el-2", enabled=True)
    trk_mic2 = VoiceTrack(id="trk-mic-2", speaker="ALICE", source_type="mic", audio_file_path="mic2.wav", cache_hash="stale-2", enabled=True)
    line_tg = DialogueLine(
        id="ln-65-2",
        speaker="ALICE",
        text="Teste 2",
        active_track_id="trk-el-2",
        cache_hash="hash-el-2",
        is_recorded=False,
        take_id=None,
        voice_tracks=[trk_el2, trk_mic2],
    )
    assert toggle_track_enabled_on_line(line_tg, "trk-el-2", enabled=False) is True
    assert line_tg.active_track_id == "trk-mic-2"
    assert line_tg.cache_hash is None
    assert line_tg.is_recorded is True
    assert line_tg.take_id == "trk-mic-2"

    # 3. Remover e desativar a faixa mic promovendo faixa elevenlabs restaura cache_hash e limpa is_recorded
    trk_mic3 = VoiceTrack(id="trk-mic-3", speaker="ALICE", source_type="mic", audio_file_path="mic3.wav", enabled=True)
    trk_el3 = VoiceTrack(id="trk-el-3", speaker="ALICE", source_type="elevenlabs", audio_file_path="el3.wav", cache_hash="hash-el-3", enabled=True)
    line_back_rm = DialogueLine(
        id="ln-65-3",
        speaker="ALICE",
        text="Teste 3",
        active_track_id="trk-mic-3",
        cache_hash=None,
        is_recorded=True,
        take_id="trk-mic-3",
        voice_tracks=[trk_mic3, trk_el3],
    )
    assert remove_voice_track_from_line(line_back_rm, "trk-mic-3") is True
    assert line_back_rm.active_track_id == "trk-el-3"
    assert line_back_rm.cache_hash == "hash-el-3"
    assert line_back_rm.is_recorded is False

    trk_mic4 = VoiceTrack(id="trk-mic-4", speaker="ALICE", source_type="mic", audio_file_path="mic4.wav", enabled=True)
    trk_el4 = VoiceTrack(id="trk-el-4", speaker="ALICE", source_type="elevenlabs", audio_file_path="el4.wav", cache_hash="hash-el-4", enabled=True)
    line_back_tg = DialogueLine(
        id="ln-65-4",
        speaker="ALICE",
        text="Teste 4",
        active_track_id="trk-mic-4",
        cache_hash=None,
        is_recorded=True,
        take_id="trk-mic-4",
        voice_tracks=[trk_mic4, trk_el4],
    )
    assert toggle_track_enabled_on_line(line_back_tg, "trk-mic-4", enabled=False) is True
    assert line_back_tg.active_track_id == "trk-el-4"
    assert line_back_tg.cache_hash == "hash-el-4"
    assert line_back_tg.is_recorded is False


def test_bug_066_single_undo_for_scene_rename_pronuncia_and_preroll(isolated_app_state) -> None:
    line = _make_line("ln-66", "ALICE", "Texto base", 0, 1000)
    scene = Scene(id="sc-66", title="Cena Original", lines=[line])
    isolated_app_state.project = ProjectModel(
        id="proj-66",
        title="Teste BUG-066",
        acts=[Act(id="act-66", title="Ato 1", scenes=[scene])],
        selected_scene_id="sc-66",
        selected_line_id="ln-66",
    )
    isolated_app_state.project.settings.continuous_preroll_ms = 500
    isolated_app_state.project.settings.pronunciation_lexicon = {}
    isolated_app_state.undo_stack.clear()
    isolated_app_state.redo_stack.clear()

    with patch.object(isolated_app_state, "auto_save"):
        # 1. /cena renomear
        undo_before = len(isolated_app_state.undo_stack)
        res1 = run_natural_command(CommandRequest(command="/cena renomear Cena Renomeada 1"))
        assert res1["ok"] is True
        assert len(isolated_app_state.undo_stack) == undo_before + 1
        assert isolated_app_state.project.acts[0].scenes[0].title == "Cena Renomeada 1"
        bm.api_project_undo()
        assert isolated_app_state.project.acts[0].scenes[0].title == "Cena Original"

        # 2. /renomear cena
        undo_before = len(isolated_app_state.undo_stack)
        res2 = run_natural_command(CommandRequest(command="/renomear cena Cena Renomeada 2"))
        assert res2["ok"] is True
        assert len(isolated_app_state.undo_stack) == undo_before + 1
        assert isolated_app_state.project.acts[0].scenes[0].title == "Cena Renomeada 2"
        bm.api_project_undo()
        assert isolated_app_state.project.acts[0].scenes[0].title == "Cena Original"

        # 3. /pronuncia
        undo_before = len(isolated_app_state.undo_stack)
        res3 = run_natural_command(CommandRequest(command="/pronuncia Kael=Cael"))
        assert res3["ok"] is True
        assert len(isolated_app_state.undo_stack) == undo_before + 1
        assert isolated_app_state.project.settings.pronunciation_lexicon.get("Kael") == "Cael"
        bm.api_project_undo()
        assert "Kael" not in (isolated_app_state.project.settings.pronunciation_lexicon or {})

        # 4. /preroll
        undo_before = len(isolated_app_state.undo_stack)
        res4 = run_natural_command(CommandRequest(command="/preroll 1200ms"))
        assert res4["ok"] is True
        assert len(isolated_app_state.undo_stack) == undo_before + 1
        assert isolated_app_state.project.settings.continuous_preroll_ms == 1200
        bm.api_project_undo()
        assert isolated_app_state.project.settings.continuous_preroll_ms == 500

        # 5. Comandos inválidos não devem empilhar Undo
        undo_before = len(isolated_app_state.undo_stack)
        res_err = run_natural_command(CommandRequest(command="/cena renomear"))
        assert res_err["ok"] is False
        assert len(isolated_app_state.undo_stack) == undo_before


def test_bug_067_export_and_save_do_not_push_ghost_undo_or_autosave(isolated_app_state) -> None:
    line = _make_line("ln-67", "ALICE", "Exportar e salvar", 0, 1000)
    isolated_app_state.project = ProjectModel(
        id="proj-67",
        title="Teste BUG-067",
        acts=[Act(id="act-67", title="Ato 1", scenes=[Scene(id="sc-67", title="Cena 67", lines=[line])])],
        selected_scene_id="sc-67",
        selected_line_id="ln-67",
    )
    isolated_app_state.undo_stack.clear()
    isolated_app_state.redo_stack.clear()
    undo_before = len(isolated_app_state.undo_stack)

    fake_report = {"exported_path": "exports/historia_masterizada.wav", "status_spoken": "OK"}
    with (
        patch.object(isolated_app_state.audio_engine, "render_full_mix", return_value=(None, 44100, fake_report)),
        patch.object(isolated_app_state, "auto_save") as mock_auto_save,
    ):
        res_exp = run_natural_command(CommandRequest(command="/exportar wav"))
        assert res_exp["ok"] is True
        assert res_exp["action"] == "EXPORTED"
        assert len(isolated_app_state.undo_stack) == undo_before
        assert mock_auto_save.call_count == 0

        res_rend = run_natural_command(CommandRequest(command="/renderizar wav"))
        assert res_rend["ok"] is True
        assert res_rend["action"] == "EXPORTED"
        assert len(isolated_app_state.undo_stack) == undo_before
        assert mock_auto_save.call_count == 0

    with (
        patch.object(isolated_app_state, "save_project", return_value=(Path("proj-67.echo.json"), "Projeto salvo.")) as mock_save_proj,
        patch.object(isolated_app_state, "auto_save") as mock_auto_save_save,
    ):
        res_save = run_natural_command(CommandRequest(command="/salvar"))
        assert res_save["ok"] is True
        assert res_save["action"] == "PROJECT_SAVED"
        assert mock_save_proj.call_count == 1
        assert len(isolated_app_state.undo_stack) == undo_before
        assert mock_auto_save_save.call_count == 0
