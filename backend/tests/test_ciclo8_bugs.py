from __future__ import annotations

import copy
from pathlib import Path
import shutil
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
import soundfile as sf
import wx

import backend.main as bm
from backend.models.project import (
    Act,
    AnchoredEvent,
    AutomationKeyframe,
    DialogueLine,
    ProjectModel,
    Scene,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)
from backend.routes.command_diagnostic_routes import run_natural_command
from backend.routes.schemas_script_tracks import (
    CommandRequest,
    LineTrackGainRequest,
    LineTrackPanRequest,
    ScriptAdjustVolumeRequest,
)
from backend.routes.track_pan_service import set_voice_track_pan_impl
from backend.routes.volume_character_service import (
    adjust_script_volume_impl,
    set_voice_track_gain_impl,
)
from backend.routes.volume_scope_service import MAX_GAIN_DB
from backend.services.echopack_archive_service import export_portable_echopack
from backend.services.workstation_pro_service import update_master_bus_config
from ui_wx.controller import StudioController
from ui_wx.dialogs.automation_keyframe_dialog import AutomationKeyframeDialog
from ui_wx.studio_pro_actions import (
    adjust_master_bus_gain,
    import_echopack_dialog,
    open_import_cast_bible_dialog,
)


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
    st = bm.state
    if getattr(st, "_persistence_worker", None) is not None:
        st._persistence_worker.flush()
    orig_project = copy.deepcopy(st.project)
    orig_path = st.current_project_path
    orig_svc_path = st.project_service.current_project_path
    orig_last_ptr = st.project_service.load_last_project_pointer()
    orig_undo = copy.deepcopy(st.undo_stack)
    orig_redo = copy.deepcopy(st.redo_stack)
    orig_tel_enabled = st.telemetry.enabled
    try:
        yield st
    finally:
        if getattr(st, "_persistence_worker", None) is not None:
            st._persistence_worker.flush()
        st.project = orig_project
        st.current_project_path = orig_path
        st.project_service.current_project_path = orig_svc_path
        st.undo_stack[:] = orig_undo
        st.redo_stack[:] = orig_redo
        st.telemetry.set_enabled(orig_tel_enabled, reason="Teardown test_ciclo8_bugs")
        if orig_last_ptr is not None:
            st.project_service.kv_repo.set_config("last_project", orig_last_ptr)
        else:
            st.project_service.kv_repo.delete_config("last_project")


def _make_line(
    line_id: str,
    speaker: str,
    text: str,
    start_ms: int,
    end_ms: int,
    gain_db: float = 0.0,
    pan: float = 0.0,
    speakers: list[str] | None = None,
    voice_tracks: list[VoiceTrack] | None = None,
) -> DialogueLine:
    spk_list = list(speakers) if speakers is not None else [speaker]
    tracks = (
        voice_tracks
        if voice_tracks is not None
        else [VoiceTrack(id=f"trk-{line_id}", label=f"Voz {speaker}", speaker=spk_list[0], gain_db=gain_db, pan=pan)]
    )
    return DialogueLine(
        id=line_id,
        speaker=speaker,
        speakers=spk_list,
        text=text,
        start_ms=start_ms,
        end_ms=end_ms,
        gain_db=gain_db,
        pan=pan,
        active_track_id=tracks[0].id if tracks else None,
        voice_tracks=tracks,
        words=[WordToken(id=f"w-{line_id}-1", text=text, start_ms=start_ms, end_ms=end_ms)],
    )


def test_bug_068_multi_target_volume_limit_only_when_all_at_limit(isolated_app_state) -> None:
    # 1. SINGLE_LINE com duas faixas (uma no limite +24 e outra livre em 0.0)
    t_lim = VoiceTrack(id="trk-68-lim", label="Take 1", speaker="ALICE", gain_db=MAX_GAIN_DB)
    t_free = VoiceTrack(id="trk-68-free", label="Take 2", speaker="ALICE", gain_db=0.0)
    ln_single = _make_line("ln-68-s", "ALICE", "Fala dupla", 0, 1000, gain_db=MAX_GAIN_DB, voice_tracks=[t_lim, t_free])
    isolated_app_state.project = ProjectModel(
        id="proj-68-s", title="Teste 68 Single",
        acts=[Act(id="a68", title="Ato 1", scenes=[Scene(id="s68", title="Cena 1", lines=[ln_single])])],
        selected_scene_id="s68", selected_line_id="ln-68-s",
    )
    with patch.object(isolated_app_state, "auto_save"):
        r1 = adjust_script_volume_impl(ScriptAdjustVolumeRequest(line_id="ln-68-s", selection_kind="single_line", delta_db=2.0, auto_preview=False))
        assert r1["hit_limit"] is False and r1["limit_spoken"] == ""
        assert t_free.gain_db == pytest.approx(2.0)
        t_free.gain_db = MAX_GAIN_DB
        r2 = adjust_script_volume_impl(ScriptAdjustVolumeRequest(line_id="ln-68-s", selection_kind="single_line", delta_db=2.0, auto_preview=False))
        assert r2["hit_limit"] is True and "+24.0 dB" in r2["limit_spoken"]

    # 2. SELECTED_LINES, CHARACTER e set_voice_track_gain_impl com duas falas (uma em +24 e outra em 0.0)
    for mode in ("lines", "char", "track_batch"):
        l1 = _make_line("ln-68-1", "ALICE", "Fala 1", 0, 1000, gain_db=MAX_GAIN_DB)
        l2 = _make_line("ln-68-2", "ALICE", "Fala 2", 1000, 2000, gain_db=0.0)
        isolated_app_state.project = ProjectModel(
            id=f"proj-68-{mode}", title=f"Teste 68 {mode}",
            acts=[Act(id="a68", title="Ato 1", scenes=[Scene(id="s68", title="Cena 1", lines=[l1, l2])])],
            selected_scene_id="s68", selected_line_id="ln-68-1",
        )
        with patch.object(isolated_app_state, "auto_save"):
            if mode == "lines":
                res_a = adjust_script_volume_impl(ScriptAdjustVolumeRequest(line_id="ln-68-1", selection_kind="lines", line_ids=["ln-68-1", "ln-68-2"], delta_db=2.0, auto_preview=False))
                assert res_a["hit_limit"] is False and res_a["limit_spoken"] == "" and l2.gain_db == pytest.approx(2.0)
                l2.gain_db = l2.voice_tracks[0].gain_db = MAX_GAIN_DB
                res_b = adjust_script_volume_impl(ScriptAdjustVolumeRequest(line_id="ln-68-1", selection_kind="lines", line_ids=["ln-68-1", "ln-68-2"], delta_db=2.0, auto_preview=False))
            elif mode == "char":
                res_a = adjust_script_volume_impl(ScriptAdjustVolumeRequest(line_id="ln-68-1", speaker="ALICE", selection_kind="none", delta_db=2.0, auto_preview=False))
                assert res_a["hit_limit"] is False and res_a["limit_spoken"] == "" and l2.gain_db == pytest.approx(2.0)
                l2.gain_db = l2.voice_tracks[0].gain_db = MAX_GAIN_DB
                res_b = adjust_script_volume_impl(ScriptAdjustVolumeRequest(line_id="ln-68-1", speaker="ALICE", selection_kind="none", delta_db=2.0, auto_preview=False))
            else:
                res_a = set_voice_track_gain_impl(LineTrackGainRequest(line_id="ln-68-1", track_id="trk-ln-68-1", line_ids=["ln-68-1", "ln-68-2"], delta_db=2.0, auto_preview=False))
                assert res_a["hit_limit"] is False and res_a["limit_spoken"] == "" and l2.gain_db == pytest.approx(2.0)
                l2.gain_db = l2.voice_tracks[0].gain_db = MAX_GAIN_DB
                res_b = set_voice_track_gain_impl(LineTrackGainRequest(line_id="ln-68-1", track_id="trk-ln-68-1", line_ids=["ln-68-1", "ln-68-2"], delta_db=2.0, auto_preview=False))
            assert res_b["hit_limit"] is True and "+24.0 dB" in res_b["limit_spoken"]


def test_bug_068_secondary_chorus_line_without_target_speaker_track_reports_limit(isolated_app_state) -> None:
    l1 = _make_line("ln-68-c1", "ALICE", "Fala primária no teto", 0, 1000, gain_db=MAX_GAIN_DB)
    bob_track = VoiceTrack(id="trk-68-bob", label="Voz BOB", speaker="BOB", gain_db=0.0)
    l2 = _make_line(
        "ln-68-c2",
        "ALICE, BOB",
        "Fala de coro sem faixa de ALICE",
        1000,
        2000,
        gain_db=0.0,
        speakers=["ALICE", "BOB"],
        voice_tracks=[bob_track],
    )
    isolated_app_state.project = ProjectModel(
        id="proj-68-chorus-missing",
        title="Teste 68 Coro Sem Faixa Alvo",
        acts=[Act(id="a68c", title="Ato 1", scenes=[Scene(id="s68c", title="Cena 1", lines=[l1, l2])])],
        selected_scene_id="s68c",
        selected_line_id="ln-68-c1",
    )
    with patch.object(isolated_app_state, "auto_save"):
        res = set_voice_track_gain_impl(
            LineTrackGainRequest(
                line_id="ln-68-c1",
                track_id="trk-ln-68-c1",
                line_ids=["ln-68-c1", "ln-68-c2"],
                delta_db=2.0,
                auto_preview=False,
            )
        )
    assert res["ok"] is True
    assert res["hit_limit"] is True
    assert res["limit_spoken"] != ""
    assert "+24.0 dB" in res["limit_spoken"]
    assert bob_track.gain_db == pytest.approx(0.0)


def test_bug_069_single_autosave_and_zero_save_for_noop_commands(isolated_app_state) -> None:
    t1 = VoiceTrack(id="trk-69-1", label="Alice", speaker="ALICE")
    t2 = VoiceTrack(id="trk-69-2", label="Bob", speaker="BOB")
    line = _make_line("ln-69", "ALICE, BOB", "Fala de teste", 0, 1000, speakers=["ALICE", "BOB"], voice_tracks=[t1, t2])
    isolated_app_state.project = ProjectModel(
        id="proj-69", title="Teste 69",
        acts=[Act(id="a69", title="Ato 1", scenes=[Scene(id="s69", title="Cena Inicial", lines=[line])])],
        selected_scene_id="s69", selected_line_id="ln-69", selected_word_id=line.words[0].id,
        stems={StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes", fx_chain=[])},
        voice_cast={"ALICE": VoiceCastMember(speaker="ALICE", voice_id="v1", voice_name="Alice")},
    )
    with patch.object(isolated_app_state, "auto_save") as mock_save:
        res_m = update_master_bus_config(isolated_app_state.project, isolated_app_state.audio_engine, mono_check=True)
        assert res_m["ok"] is True
        assert mock_save.call_count == 1

    single_save_cmds = [
        "/cena renomear Cena Nova",
        "/pronuncia Kael=Cael",
        "/preroll 900ms",
        "/mono",
        "/espalhar",
        "/plugin vozes reaeq",
        "/mover esquerda",
        "/autosave 30",
    ]
    for cmd_txt in single_save_cmds:
        with patch.object(isolated_app_state, "auto_save") as mock_save:
            res = run_natural_command(CommandRequest(command=cmd_txt))
            assert res["ok"] is True, f"Falha em {cmd_txt}: {res}"
            assert mock_save.call_count == 1, f"{cmd_txt} salvou {mock_save.call_count} vezes"

    with patch.object(isolated_app_state, "auto_save") as mock_save:
        with patch("backend.services.media_consolidator.MediaConsolidator.purge_orphan_takes", return_value={"removed_count": 0, "spoken": "Nenhum órfão."}):
            res_orphan = run_natural_command(CommandRequest(command="/limpar orfaos"))
            assert res_orphan["ok"] is True and res_orphan["action"] == "ORPHAN_TAKES_PURGED"
            assert mock_save.call_count == 0
        with patch.object(isolated_app_state.audio_engine, "precompose_line_monitoring_buffer", return_value=None):
            res_lvl = run_natural_command(CommandRequest(command="/nivelar"))
            assert res_lvl["ok"] is True and res_lvl["adjusted_count"] == 0
            assert mock_save.call_count == 0


def test_bug_071_palette_telemetry_commands_toggle_diag_daemon(isolated_app_state) -> None:
    with (
        patch.object(isolated_app_state, "auto_save"),
        patch.object(isolated_app_state.diag_daemon, "start") as mock_start,
        patch.object(isolated_app_state.diag_daemon, "stop") as mock_stop,
    ):
        res_on = run_natural_command(CommandRequest(command="/telemetria ligar"))
        assert res_on["ok"] is True and res_on["action"] == "TELEMETRY_ON"
        assert mock_start.call_count == 1
        assert mock_stop.call_count == 0

        res_off = run_natural_command(CommandRequest(command="/telemetria desligar"))
        assert res_off["ok"] is True and res_off["action"] == "TELEMETRY_OFF"
        assert mock_stop.call_count == 1


def test_bug_072_import_cast_bible_preserves_current_project_path_slug_and_last_project(isolated_app_state) -> None:
    ps = isolated_app_state.project_service
    created_ids: list[str] = []
    try:
        p1, _, _ = isolated_app_state.create_new_project("Episodio Um Ciclo8")
        created_ids.append(p1.id)
        p1.voice_cast["HEROI"] = VoiceCastMember(speaker="HEROI", voice_id="v-heroi", voice_name="Heroi")
        p1.settings.pronunciation_lexicon = {"Echosphere": "Ecoesfera"}
        isolated_app_state.save_project()

        p2, path2, _ = isolated_app_state.create_new_project("Episodio Dois Ciclo8")
        created_ids.append(p2.id)
        slug2_before = path2.name.replace(".echo.json", "")

        def _fake_dialog(parent, controller, title, items, initial_selected_idx, origin_element_id, origin_control, on_select):
            target_it = next(it for it in items if it.id == p1.id)
            dlg = MagicMock()
            dlg.ShowModal.side_effect = lambda: (on_select(target_it), wx.ID_OK)[1]
            return dlg

        fake_frame = SimpleNamespace(
            controller=SimpleNamespace(
                project=isolated_app_state.project,
                state=isolated_app_state,
                audio_engine=isolated_app_state.audio_engine,
                list_projects=isolated_app_state.list_projects,
                announce=lambda *_a, **_kw: None,
            ),
            _on_controller_state_change=lambda: None,
        )
        with (
            patch("ui_wx.studio_pro_actions.CycleDropdownDialog", side_effect=_fake_dialog),
            patch("ui_wx.studio_pro_actions.wx.Window.FindFocus", return_value=None),
        ):
            open_import_cast_bible_dialog(fake_frame)
            if getattr(isolated_app_state, "_persistence_worker", None) is not None:
                isolated_app_state._persistence_worker.flush()

        assert "HEROI" in isolated_app_state.project.voice_cast
        assert isolated_app_state.project.settings.pronunciation_lexicon.get("Echosphere") == "Ecoesfera"
        assert ps.current_project_path == isolated_app_state.current_project_path == path2
        loaded_p2 = ps.project_repo.load_project_exact(p2.id)
        assert loaded_p2 is not None and loaded_p2[1] == slug2_before
        last_ptr = ps.load_last_project_pointer()
        assert last_ptr is not None and last_ptr.get("project_id") == p2.id
    finally:
        for pid in created_ids:
            ps.project_repo.delete_project(pid)


def test_bug_073_import_echopack_dialog_synchronizes_lifecycle_state(isolated_app_state, tmp_path: Path) -> None:
    ps = isolated_app_state.project_service
    created_ids: list[str] = []
    media_dirs: list[Path] = []
    try:
        proj_a, _, _ = isolated_app_state.create_new_project("Projeto A Ciclo8")
        created_ids.append(proj_a.id)
        isolated_app_state.push_undo("Mutação em Projeto A")
        assert len(isolated_app_state.undo_stack) == 1

        proj_b = ProjectModel(
            id="proj-b-ciclo8-pack",
            title="Projeto B Pacote Ciclo8",
            acts=[Act(id="ab", title="Ato 1", scenes=[Scene(id="sb", title="Cena B", lines=[_make_line("ln-b", "ALICE", "Ola B", 0, 1000)])])],
            selected_scene_id="sb",
            selected_line_id="ln-b",
        )
        pack_path = tmp_path / "proj_b_ciclo8.echopack"
        exp = export_portable_echopack(proj_b, isolated_app_state.base_dir, pack_path)
        assert exp["ok"] is True

        fake_fd = MagicMock()
        fake_fd.__enter__.return_value = fake_fd
        fake_fd.__exit__.return_value = False
        fake_fd.ShowModal.return_value = wx.ID_OK
        fake_fd.GetPath.return_value = str(pack_path)

        fake_frame = SimpleNamespace(
            controller=SimpleNamespace(
                state=isolated_app_state,
                audio_engine=isolated_app_state.audio_engine,
                announce=lambda *_a, **_kw: None,
            ),
            _on_controller_state_change=lambda: None,
        )
        with (
            patch("ui_wx.studio_pro_actions.wx.FileDialog", return_value=fake_fd),
            patch("ui_wx.studio_pro_actions.wx.Window.FindFocus", return_value=None),
            patch("ui_wx.studio_pro_actions.schedule_safe_focus"),
        ):
            import_echopack_dialog(fake_frame)

        imported_id = isolated_app_state.project.id
        created_ids.append(imported_id)
        media_dirs.append(isolated_app_state.base_dir / "projects" / f"pack_{imported_id}_media")

        assert imported_id == proj_b.id
        assert isolated_app_state.current_project_path == ps.current_project_path
        assert isolated_app_state.undo_stack == []
        saved_path = isolated_app_state.auto_save(force=True, reason="TEST_PACK")
        assert saved_path == ps.current_project_path
        loaded_b = ps.project_repo.load_project_exact(imported_id)
        assert loaded_b is not None and loaded_b[0].id == proj_b.id
    finally:
        for pid in created_ids:
            ps.project_repo.delete_project(pid)
        for mdir in media_dirs:
            if mdir.exists():
                shutil.rmtree(mdir, ignore_errors=True)


def test_bug_074_pan_and_master_gain_noop_at_limit_preserve_undo_redo_and_autosave(isolated_app_state) -> None:
    l1 = _make_line("ln-74-1", "ALICE", "Fala 1", 0, 1000, pan=1.0)
    l2 = _make_line("ln-74-2", "ALICE", "Fala 2", 1000, 2000, pan=0.0)
    isolated_app_state.project = ProjectModel(
        id="proj-74", title="Teste 74",
        acts=[Act(id="a74", title="Ato 1", scenes=[Scene(id="s74", title="Cena 74", lines=[l1, l2])])],
        selected_scene_id="s74", selected_line_id="ln-74-1",
        voice_cast={"ALICE": VoiceCastMember(speaker="ALICE", voice_id="v1", voice_name="Alice", pan=1.0)},
    )
    isolated_app_state.undo_stack.clear()
    isolated_app_state.redo_stack[:] = [{"label": "Redo preservado", "snapshot": {}}]

    # 1. No-op no limite direito (pan=1.0, delta_pan=+0.1)
    with patch.object(isolated_app_state, "auto_save") as mock_save:
        res_noop = set_voice_track_pan_impl(LineTrackPanRequest(line_id="ln-74-1", track_id="trk-ln-74-1", delta_pan=0.1, auto_preview=False))
        assert res_noop["ok"] is True and res_noop["hit_limit"] is True
        assert isolated_app_state.undo_stack == []
        assert len(isolated_app_state.redo_stack) == 1
        assert mock_save.call_count == 0

    # 2. Lote com alvo livre: hit_limit deve ser False enquanto l2 avança
    with patch.object(isolated_app_state, "auto_save") as mock_save:
        res_batch = set_voice_track_pan_impl(LineTrackPanRequest(line_id="ln-74-1", track_id="trk-ln-74-1", line_ids=["ln-74-1", "ln-74-2"], delta_pan=0.2, auto_preview=False))
        assert res_batch["hit_limit"] is False and l2.pan == pytest.approx(0.2)
        assert mock_save.call_count == 1

    # 3. adjust_master_bus_gain no limite máximo (+12.0 dB) não chama push_undo nem auto_save nem limpa redo_stack
    isolated_app_state.project.settings.master_gain_db = 12.0
    isolated_app_state.undo_stack.clear()
    isolated_app_state.redo_stack[:] = [{"label": "Redo Master", "snapshot": {}}]
    announced: list[str] = []
    fake_mixer = SimpleNamespace(
        controller=SimpleNamespace(
            project=isolated_app_state.project,
            audio_engine=isolated_app_state.audio_engine,
            silence_announcer=lambda: None,
            start_playback=lambda **_kw: None,
            announce=lambda msg, **_kw: announced.append(msg),
        ),
        sync_from_project=lambda: None,
    )
    with patch.object(isolated_app_state, "auto_save") as mock_save:
        adjust_master_bus_gain(fake_mixer, 1.5)
        assert isolated_app_state.undo_stack == []
        assert len(isolated_app_state.redo_stack) == 1
        assert mock_save.call_count == 0
        assert any("máximo" in m for m in announced)


def test_bug_075_automation_dialog_non_destructive_preview_and_failure_rollback(wx_app, isolated_app_state, tmp_path: Path) -> None:
    amb_wav = tmp_path / "amb_bug075.wav"
    sr = isolated_app_state.audio_engine.sr
    t_axis = np.arange(int(sr * 3.0), dtype=np.float32) / float(sr)
    tone = (0.35 * np.sin(2.0 * np.pi * 220.0 * t_axis)).astype(np.float32)
    sf.write(str(amb_wav), np.column_stack([tone, tone]), sr)

    line = _make_line("ln-75", "ALICE", "Fala automação", 0, 3000)
    ev = AnchoredEvent(
        id="ev-75",
        name="Chuva",
        layer=StemLayer.AMBIENCE,
        asset_path=str(amb_wav),
        anchor_word_id=line.words[0].id,
        duration_ms=3000,
        automation_keyframes=[],
    )
    isolated_app_state.project = ProjectModel(
        id="proj-75", title="Teste 75",
        acts=[Act(id="a75", title="Ato 1", scenes=[Scene(id="s75", title="Cena 75", lines=[line], scene_events=[ev])])],
        selected_scene_id="s75", selected_line_id="ln-75", selected_word_id=line.words[0].id,
    )
    isolated_app_state.undo_stack.clear()
    isolated_app_state.redo_stack[:] = [{"label": "Redo 75", "snapshot": {}}]

    isolated_app_state.audio_engine.invalidate_mix_cache()
    _, orig_bg_bus, _ = isolated_app_state.audio_engine.render_full_mix(isolated_app_state.project, compute_health_report=False)
    assert float(np.max(np.abs(orig_bg_bus))) > 0.05

    frame = wx.Frame(None)
    dlg = None
    try:
        ctrl = StudioController(app_state=isolated_app_state)
        ctrl.announce = lambda *_a, **_kw: None
        ctrl.silence_announcer = lambda: None
        ctrl.record_telemetry = lambda *_a, **_kw: None
        ctrl.record_focus_change = lambda *_a, **_kw: None
        dlg = AutomationKeyframeDialog(frame, ctrl)

        # 1. Pré-escuta real seguida de Esc não muta state.project, não empilha Undo,
        # não chama auto_save e não envenena o cache compartilhado do audio_engine
        preview_buffers: list[np.ndarray] = []
        with (
            patch.object(
                isolated_app_state.audio_engine,
                "_play_buffer_nonblocking",
                side_effect=lambda buf, **_kw: preview_buffers.append(buf.copy()),
            ),
            patch.object(isolated_app_state, "auto_save") as mock_save,
        ):
            dlg._on_preview()
            dlg._on_close()
            assert len(preview_buffers) == 1
            assert ev.automation_keyframes == []
            assert isolated_app_state.undo_stack == []
            assert len(isolated_app_state.redo_stack) == 1
            assert mock_save.call_count == 0
            assert isolated_app_state.audio_engine._mix_dirty is True

        _, after_cancel_bg_bus, _ = isolated_app_state.audio_engine.render_full_mix(
            isolated_app_state.project, compute_health_report=False
        )
        assert after_cancel_bg_bus.shape == orig_bg_bus.shape
        assert np.allclose(after_cancel_bg_bus, orig_bg_bus, atol=1e-5)
        preview_tail_rms = float(np.sqrt(np.mean(preview_buffers[0][-int(sr * 0.5) :] ** 2)))
        orig_tail_rms = float(np.sqrt(np.mean(orig_bg_bus[int(sr * 1.5) : int(sr * 2.0)] ** 2)))
        assert preview_tail_rms < orig_tail_rms * 0.5

        # 2. Falha em upsert faz rollback preservando undo_stack e redo_stack
        with (
            patch("ui_wx.dialogs.automation_keyframe_dialog.upsert_event_automation_keyframe", return_value={"ok": False, "spoken": "Erro"}),
            patch.object(isolated_app_state, "auto_save") as mock_save,
        ):
            res_fail = dlg._apply_current_fields()
            assert res_fail is not None and res_fail["ok"] is False
            assert isolated_app_state.undo_stack == []
            assert len(isolated_app_state.redo_stack) == 1
            assert mock_save.call_count == 0

        # 3. Falha em remove faz rollback preservando undo_stack e redo_stack
        ev.automation_keyframes.append(AutomationKeyframe(id="kf-75", anchor_word_id=line.words[0].id, anchor_line_id=line.id, ramp_ms=500, target_gain_db=-10.0))
        dlg._refresh_kfs()
        dlg.list_kfs.SetSelection(0)
        with (
            patch("ui_wx.dialogs.automation_keyframe_dialog.remove_event_automation_keyframe", return_value={"ok": False, "spoken": "Falha"}),
            patch.object(isolated_app_state, "auto_save") as mock_save,
        ):
            dlg._on_remove()
            assert isolated_app_state.undo_stack == []
            assert len(isolated_app_state.redo_stack) == 1
            assert mock_save.call_count == 0
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()
