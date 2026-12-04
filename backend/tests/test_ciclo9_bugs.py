from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
import soundfile as sf
import wx

import backend.main as bm
from backend.engine.audio.timeline_ripple_policy import build_words_preserving_anchors
from backend.models.project import (
    Act,
    AnchoredEvent,
    AutomationKeyframe,
    DialogueLine,
    PluginInstance,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemBusConfig,
    StemLayer,
    VoiceTrack,
    WordToken,
)
from backend.routes.command_diagnostic_routes import (
    api_update_publication_metadata,
    run_natural_command,
)
from backend.routes.scene_ops_service import split_scene_impl
from backend.routes.schemas_project_audio import (
    AutoSaveConfigRequest,
    PublicationMetadataRequest,
)
from backend.routes.schemas_script_tracks import CommandRequest, SceneSplitRequest
from ui_wx.controller import StudioController
from ui_wx.dialogs.publication_metadata_dialog import PublicationMetadataDialog
from ui_wx.dialogs.sfx_surgical_dialog import SfxSurgicalEditorDialog
from ui_wx.dialogs.voice_catalog.community_list_mixin import CommunityListMixin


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
        st.telemetry.set_enabled(orig_tel_enabled, reason="Teardown test_ciclo9_bugs")
        if orig_last_ptr is not None:
            st.project_service.kv_repo.set_config("last_project", orig_last_ptr)
        else:
            st.project_service.kv_repo.delete_config("last_project")


def _write_tone_wav(path: Path, sr: int, dur_sec: float, freq_hz: float = 220.0, amp: float = 0.3) -> Path:
    n = int(sr * dur_sec)
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    sf.write(str(path), np.column_stack([sig, sig]), sr)
    return path


def test_bug_076_autosave_off_and_max_backups_persist_and_skip_demo(isolated_app_state) -> None:
    ps = isolated_app_state.project_service
    created_ids: list[str] = []
    try:
        proj, _, _ = isolated_app_state.create_new_project("Projeto Autosave Ciclo9")
        created_ids.append(proj.id)
        proj.settings.auto_save_enabled = True
        proj.settings.auto_save_interval_sec = 30
        isolated_app_state.save_project()

        # 1. Desligar via comando natural `/autosave desligar` persiste imediatamente no SQLite
        res_cmd = run_natural_command(CommandRequest(command="/autosave desligar"))
        assert res_cmd["ok"] is True
        if getattr(isolated_app_state, "_persistence_worker", None) is not None:
            isolated_app_state._persistence_worker.flush()
        loaded_cmd = ps.project_repo.load_project_exact(proj.id)
        assert loaded_cmd is not None
        assert loaded_cmd[0].settings.auto_save_enabled is False
        assert loaded_cmd[0].settings.auto_save_interval_sec == 0

        # 2. Atualizar mode="OFF" e max_backups=7 via rota persiste no SQLite sem save_project() manual
        res_api = bm.api_update_autosave_config(AutoSaveConfigRequest(mode="OFF", max_backups=7))
        assert res_api["ok"] is True
        if getattr(isolated_app_state, "_persistence_worker", None) is not None:
            isolated_app_state._persistence_worker.flush()
        loaded_api = ps.project_repo.load_project_exact(proj.id)
        assert loaded_api is not None
        assert loaded_api[0].settings.auto_save_enabled is False
        assert loaded_api[0].settings.auto_save_interval_sec == 0
        assert loaded_api[0].settings.auto_save_max_backups == 7

        # 3. Demo em memória (`current_project_path is None`) não grava registro no SQLite
        demo_proj, _, _ = ps.open_project("demo")
        isolated_app_state.project = demo_proj
        isolated_app_state.current_project_path = None
        assert ps.current_project_path is None
        before_ids = {r["id"] for r in ps.project_repo.list_projects_metadata()}
        bm.api_update_autosave_config(AutoSaveConfigRequest(mode="OFF", max_backups=4))
        if getattr(isolated_app_state, "_persistence_worker", None) is not None:
            isolated_app_state._persistence_worker.flush()
        after_ids = {r["id"] for r in ps.project_repo.list_projects_metadata()}
        assert after_ids == before_ids
        assert "proj-echosphere-demo" not in after_ids
    finally:
        for pid in created_ids:
            ps.project_repo.delete_project(pid)


def test_bug_077_split_scene_prunes_cross_scene_keyframes_and_end_line_id(isolated_app_state) -> None:
    w1 = WordToken(id="w-c9-1", text="Inicio", start_ms=0, end_ms=500)
    w2 = WordToken(id="w-c9-2", text="Depois", start_ms=1000, end_ms=1500)
    w2_trk_only = WordToken(id="w-c9-2-trk", text="Camada", start_ms=1100, end_ms=1400)
    l1 = DialogueLine(id="ln-c9-1", speaker="ALICE", text="Inicio", start_ms=0, end_ms=800, words=[w1])
    l2 = DialogueLine(
        id="ln-c9-2",
        speaker="BOB",
        text="Depois",
        start_ms=1000,
        end_ms=1800,
        words=[w2],
        voice_tracks=[VoiceTrack(id="trk-c9-2", label="Take 2", speaker="BOB", words=[w2_trk_only])],
    )
    ev_stay = AnchoredEvent(
        id="ev-c9-stay",
        name="Chuva",
        layer=StemLayer.AMBIENCE,
        asset_path="assets/sfx/chuva.wav",
        scene_id="sc-c9",
        anchor_word_id=w1.id,
        end_anchor_word_id=None,
        end_line_id=l2.id,
        duration_ms=2000,
        automation_keyframes=[
            AutomationKeyframe(id="kf-move-line", anchor_word_id=None, anchor_line_id=l2.id, target_gain_db=-10.0),
            AutomationKeyframe(id="kf-move-trk-word", anchor_word_id=w2_trk_only.id, anchor_line_id=l2.id, target_gain_db=-8.0),
            AutomationKeyframe(id="kf-valid-l1", anchor_word_id=w1.id, anchor_line_id=l1.id, target_gain_db=-4.0),
        ],
    )
    ev_move = AnchoredEvent(
        id="ev-c9-move",
        name="Trovão",
        layer=StemLayer.SFX,
        asset_path="assets/sfx/trovao.wav",
        scene_id="sc-c9",
        anchor_word_id=w2_trk_only.id,
        duration_ms=1000,
        automation_keyframes=[
            AutomationKeyframe(id="kf-cross-stay", anchor_word_id=w1.id, anchor_line_id=l1.id, target_gain_db=-12.0),
            AutomationKeyframe(id="kf-valid-l2", anchor_word_id=w2.id, anchor_line_id=l2.id, target_gain_db=-3.0),
        ],
    )
    isolated_app_state.project = ProjectModel(
        id="proj-c9-77",
        title="Teste 77",
        acts=[Act(id="a77", title="Ato 1", scenes=[Scene(id="sc-c9", title="Cena 1", lines=[l1, l2], scene_events=[ev_stay, ev_move])])],
        selected_scene_id="sc-c9",
        selected_line_id=l2.id,
    )
    with patch.object(isolated_app_state, "auto_save"):
        res = split_scene_impl(SceneSplitRequest(line_id=l2.id, new_scene_title="Cena 2"))
    assert res["ok"] is True
    sc1, sc2 = isolated_app_state.project.acts[0].scenes
    assert [e.id for e in sc1.scene_events] == ["ev-c9-stay"]
    assert [e.id for e in sc2.scene_events] == ["ev-c9-move"]
    kept_ev = sc1.scene_events[0]
    assert kept_ev.end_line_id is None
    assert kept_ev.end_anchor_word_id is None
    assert [kf.id for kf in kept_ev.automation_keyframes] == ["kf-valid-l1"]
    moved_ev = sc2.scene_events[0]
    assert [kf.id for kf in moved_ev.automation_keyframes] == ["kf-valid-l2"]


def test_bug_078_render_fast_window_applies_voices_fx_chain_once(isolated_app_state, tmp_path: Path) -> None:
    eng = isolated_app_state.audio_engine
    wav_p = _write_tone_wav(tmp_path / "voice_bug078.wav", eng.sr, 1.0, freq_hz=300.0, amp=0.35)
    trk = VoiceTrack(id="trk-78", label="Alice", speaker="ALICE", audio_file_path=str(wav_p), enabled=True, duration_ms=1000)
    ln = DialogueLine(
        id="ln-78",
        speaker="ALICE",
        text="Teste",
        start_ms=0,
        end_ms=1000,
        audio_path=str(wav_p),
        active_track_id=trk.id,
        voice_tracks=[trk],
        hygiene_mode="NATURAL",
        words=[WordToken(id="w-78", text="Teste", start_ms=0, end_ms=1000)],
    )
    voice_plugin = eng.vst_host.create_plugin_instance("ggain")
    assert voice_plugin is not None
    for p in voice_plugin.parameters:
        if "gain" in p.name.lower() or "ganho" in p.name.lower():
            p.value = -6.0
    proj = ProjectModel(
        id="proj-c9-78",
        title="Teste 78",
        acts=[Act(id="a78", title="Ato 1", scenes=[Scene(id="s78", title="Cena 78", environment_preset="Estúdio Seco", reverb_wet_pct=0.0, lines=[ln])])],
        stems={StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes", fx_chain=[voice_plugin])},
    )
    proj.settings.default_hygiene_mode = "NATURAL"
    proj.settings.auto_room_tone_enabled = False
    eng.invalidate_mix_cache()

    calls: list[list[PluginInstance]] = []
    orig_proc = eng.vst_host.process_chain_with_auto_gain

    def _spy_proc(buf: np.ndarray, chain: list[PluginInstance], *args, **kwargs):
        calls.append(list(chain))
        return orig_proc(buf, chain, *args, **kwargs)

    with patch.object(eng.vst_host, "process_chain_with_auto_gain", side_effect=_spy_proc):
        fast_buf = eng._render_fast_window(proj, 0, 1000, realtime_master=False)
    voice_chain_calls = [c for c in calls if any(p.instance_id == voice_plugin.instance_id for p in c)]
    assert len(voice_chain_calls) == 1

    eng.invalidate_mix_cache()
    full_v, full_bg, _ = eng.render_full_mix(proj, compute_health_report=False)
    full_master = eng._apply_project_master_stage(proj, full_v[: fast_buf.shape[0]] + full_bg[: fast_buf.shape[0]], realtime=False)
    fast_rms = float(np.sqrt(np.mean(fast_buf[1000:-1000] ** 2)))
    full_rms = float(np.sqrt(np.mean(full_master[1000:-1000] ** 2)))
    assert fast_rms == pytest.approx(full_rms, rel=0.08)


def test_bug_079_refresh_continuous_uses_stream_sr_and_played_samples(isolated_app_state) -> None:
    eng = isolated_app_state.audio_engine
    proj = copy.deepcopy(isolated_app_state.project)
    orig_sr = eng.sr
    orig_stream_sr = getattr(eng, "_stream_sr", None)
    try:
        eng.sr = 44100
        eng._stream_sr = 48000
        with eng._pb_lock:
            eng._pb_buffer = np.zeros((96000, 2), dtype=np.float32)
            eng._pb_abs_start_ms = 1000
            eng._pb_pos = 48000
            eng._pb_played_samples = 0
            eng._pb_loop = False
            eng._pb_stream_gen = 1
            eng._pb_context = {"mode": "CONTINUOUS", "cursor_ms": 1000, "duration_ms": None, "line_id": None, "word_id": None, "loop": False}

        with patch.object(eng, "play_story_from_cursor", return_value={"ok": True}) as spy_play:
            res1 = eng.refresh_active_playback_or_preview(proj)
            assert res1["mode"] == "LIVE_HOT_SWAP"
            assert abs(spy_play.call_args.kwargs["cursor_ms"] - 2000) <= 2

        with eng._pb_lock:
            eng._pb_played_samples = 48000
        with patch.object(eng, "play_story_from_cursor", return_value={"ok": True}) as spy_play:
            res2 = eng.refresh_active_playback_or_preview(proj)
            assert res2["mode"] == "LIVE_HOT_SWAP"
            assert abs(spy_play.call_args.kwargs["cursor_ms"] - 3000) <= 2
    finally:
        with eng._pb_lock:
            eng._pb_buffer = None
            eng._pb_abs_start_ms = None
            eng._pb_pos = 0
            eng._pb_played_samples = 0
            eng._pb_context = None
        eng.sr = orig_sr
        eng._stream_sr = orig_stream_sr


def test_bug_080_default_hygiene_change_invalidates_mix_cache(wx_app, isolated_app_state, tmp_path: Path) -> None:
    eng = isolated_app_state.audio_engine
    wav_p = _write_tone_wav(tmp_path / "voice_bug080.wav", eng.sr, 0.5)
    ln = DialogueLine(
        id="ln-80",
        speaker="ALICE",
        text="Ola",
        start_ms=0,
        end_ms=500,
        audio_path=str(wav_p),
        hygiene_mode="INHERIT",
        words=[WordToken(id="w-80", text="Ola", start_ms=0, end_ms=500)],
    )
    isolated_app_state.project = ProjectModel(
        id="proj-c9-80",
        title="Teste 80",
        acts=[Act(id="a80", title="Ato 1", scenes=[Scene(id="s80", title="Cena 80", lines=[ln])])],
        selected_scene_id="s80",
        selected_line_id="ln-80",
    )
    isolated_app_state.project.settings.default_hygiene_mode = "NATURAL"
    eng.invalidate_mix_cache()
    eng.render_full_mix(isolated_app_state.project, compute_health_report=False)
    assert eng._mix_dirty is False

    # 1. Caminho via API `/api/project/metadata`
    with patch.object(isolated_app_state, "auto_save"):
        res_api = api_update_publication_metadata(PublicationMetadataRequest(default_hygiene_mode="CLEAN"))
    assert res_api["ok"] is True
    assert isolated_app_state.project.settings.default_hygiene_mode == "CLEAN"
    assert eng._mix_dirty is True

    # 2. Caminho via PublicationMetadataDialog._on_save()
    eng.render_full_mix(isolated_app_state.project, compute_health_report=False)
    assert eng._mix_dirty is False
    frame = wx.Frame(None)
    dlg = None
    try:
        ctrl = StudioController(app_state=isolated_app_state)
        ctrl.announce = lambda *_a, **_kw: None
        ctrl.record_telemetry = lambda *_a, **_kw: None
        ctrl.record_focus_change = lambda *_a, **_kw: None
        dlg = PublicationMetadataDialog(frame, ctrl)
        dlg.choice_hygiene.SetSelection(0)  # NATURAL (diferente de STUDIO_CLEAN)
        with patch.object(isolated_app_state, "auto_save"):
            dlg._on_save()
        assert isolated_app_state.project.settings.default_hygiene_mode == "NATURAL"
        assert eng._mix_dirty is True
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()


def test_bug_081_build_words_preserving_anchors_keeps_keyframe_word_id() -> None:
    w1 = WordToken(id="w1", text="Um", start_ms=0, end_ms=300)
    w2 = WordToken(id="w2", text="Dois", start_ms=300, end_ms=600)
    w3 = WordToken(id="w3", text="Tres", start_ms=600, end_ms=900)
    ln = DialogueLine(id="ln-81", speaker="ALICE", text="Um Dois Tres", start_ms=0, end_ms=900, words=[w1, w2, w3])
    ev = AnchoredEvent(
        id="ev-81",
        name="Musica",
        layer=StemLayer.MUSIC,
        asset_path="assets/sfx/musica.wav",
        scene_id="s81",
        anchor_word_id=w1.id,
        duration_ms=2000,
        automation_keyframes=[AutomationKeyframe(id="kf-81", anchor_word_id="w2", anchor_line_id=ln.id, target_gain_db=-12.0)],
    )
    proj = ProjectModel(
        id="proj-81",
        title="Teste 81",
        acts=[Act(id="a81", title="Ato 1", scenes=[Scene(id="s81", title="Cena 81", lines=[ln], scene_events=[ev])])],
    )
    aligned = [
        WordToken(id="new-0", text="Um", start_ms=10, end_ms=310),
        WordToken(id="new-1", text="Dois", start_ms=310, end_ms=610),
        WordToken(id="new-2", text="Tres", start_ms=610, end_ms=910),
    ]
    rebuilt = build_words_preserving_anchors(proj, ln, aligned, line_start_ms=0)
    assert len(rebuilt) == 3
    assert rebuilt[0].id == "w1"
    assert rebuilt[1].id == "w2"
    assert rebuilt[2].id == "new-2"


def test_bug_082_word_cut_reanchors_automation_keyframes(isolated_app_state, tmp_path: Path) -> None:
    eng = isolated_app_state.audio_engine
    wav_p = _write_tone_wav(tmp_path / "voice_bug082.wav", eng.sr, 0.9)
    w1 = WordToken(id="w1", text="Um", start_ms=0, end_ms=300)
    w2 = WordToken(id="w2", text="Dois", start_ms=300, end_ms=600)
    w3 = WordToken(id="w3", text="Tres", start_ms=600, end_ms=900)
    ln = DialogueLine(id="ln-82", speaker="ALICE", text="Um Dois Tres", start_ms=0, end_ms=900, audio_path=str(wav_p), words=[w1, w2, w3])
    kf_same = AutomationKeyframe(id="kf-82-a", anchor_word_id="w2", anchor_line_id=ln.id, target_gain_db=-10.0)
    kf_other = AutomationKeyframe(id="kf-82-b", anchor_word_id="w2", anchor_line_id=ln.id, target_gain_db=-6.0)
    ev1 = AnchoredEvent(id="ev-82-1", name="Amb 1", layer=StemLayer.AMBIENCE, asset_path="assets/sfx/a1.wav", scene_id="s82-1", anchor_word_id="w1", duration_ms=1000, automation_keyframes=[kf_same])
    ev2 = AnchoredEvent(id="ev-82-2", name="Amb 2", layer=StemLayer.MUSIC, asset_path="assets/sfx/a2.wav", scene_id="s82-2", anchor_word_id=None, duration_ms=1000, automation_keyframes=[kf_other])
    proj = ProjectModel(
        id="proj-82",
        title="Teste 82",
        acts=[
            Act(
                id="a82",
                title="Ato 1",
                scenes=[
                    Scene(id="s82-1", title="Cena 1", lines=[ln], scene_events=[ev1]),
                    Scene(id="s82-2", title="Cena 2", lines=[], scene_events=[ev2]),
                ],
            )
        ],
        selected_scene_id="s82-1",
        selected_line_id=ln.id,
        selected_word_id="w2",
    )
    created_take: Path | None = None
    try:
        res = eng.delete_word_or_selection_with_ripple(proj, word_id="w2")
        assert res["ok"] is True
        if ln.audio_path and ln.audio_path != str(wav_p):
            created_take = Path(ln.audio_path)
        assert kf_same.anchor_word_id in ("w1", "w3")
        assert kf_other.anchor_word_id in ("w1", "w3")
        assert kf_same.anchor_word_id != "w2"
        assert kf_other.anchor_word_id != "w2"
    finally:
        if created_take is not None and created_take.exists():
            created_take.unlink(missing_ok=True)


def test_bug_083_audition_in_place_avoids_double_pan_and_uses_real_timeline_window(isolated_app_state, tmp_path: Path) -> None:
    eng = isolated_app_state.audio_engine
    sfx_p = _write_tone_wav(tmp_path / "sfx_bug083.wav", eng.sr, 2.5, freq_hz=440.0, amp=0.4)
    word = WordToken(id="w-83", text="Agora", start_ms=10000, end_ms=12500)
    ln = DialogueLine(id="ln-83", speaker="ALICE", text="Agora", start_ms=10000, end_ms=12500, words=[word])
    evt = AnchoredEvent(
        id="ev-83",
        name="Trilha 83",
        layer=StemLayer.AMBIENCE,
        asset_path=str(sfx_p),
        scene_id="s83",
        anchor_word_id=word.id,
        offset_ms=0,
        pan=0.8,
        gain_db=0.0,
        duration_ms=2500,
        automation_keyframes=[
            AutomationKeyframe(
                id="kf-83",
                anchor_word_id=word.id,
                anchor_line_id=ln.id,
                ramp_ms=100,
                target_gain_db=-18.0,
                target_pan=-0.8,
            )
        ],
    )
    proj = ProjectModel(
        id="proj-83",
        title="Teste 83",
        acts=[Act(id="a83", title="Ato 1", scenes=[Scene(id="s83", title="Cena 83", lines=[ln], scene_events=[evt])])],
        selected_scene_id="s83",
        selected_line_id=ln.id,
        selected_word_id=word.id,
    )
    played: list[np.ndarray] = []
    with (
        patch.object(eng.painter, "apply_spatial_preset", wraps=eng.painter.apply_spatial_preset) as spy_spatial,
        patch.object(eng, "_apply_event_elastic_automation", wraps=eng._apply_event_elastic_automation) as spy_auto,
        patch.object(eng, "_play_buffer_nonblocking", side_effect=lambda buf, **_kw: played.append(buf.copy())),
    ):
        res = eng.render_audition_in_place(
            proj,
            candidate_sfx={"name": "Trilha 83", "file_path": str(sfx_p), "sync_point_ms": 0},
            word_id=word.id,
            offset_ms=0,
            layer=StemLayer.AMBIENCE,
            spatial_preset=SpatialPreset.CENTER_CLOSE,
            gain_db=0.0,
            pan=0.8,
            event=evt,
        )
    assert res["ok"] is True
    assert spy_spatial.call_count == 1
    assert spy_spatial.call_args.kwargs.get("skip_pan") is True
    assert spy_auto.call_count == 1
    ev_start_passed = spy_auto.call_args.args[3]
    assert ev_start_passed >= 10000
    assert len(played) == 1
    # Após rampa de 100ms (a partir de anchor_sample ~0.7s), target_pan=-0.8 concentra energia no canal esquerdo e atenua em ~-18dB
    tail = played[0][int(eng.sr * 1.1) : int(eng.sr * 1.8)]
    rms_l = float(np.sqrt(np.mean(tail[:, 0] ** 2)))
    rms_r = float(np.sqrt(np.mean(tail[:, 1] ** 2)))
    assert rms_l > rms_r * 3.0
    assert rms_l < 0.12


def test_bug_084a_community_add_voice_aborts_on_failure() -> None:
    class _DummyCommunityDialog(CommunityListMixin):
        def __init__(self) -> None:
            self.comm_voices = [{"voice_id": "v-comm-1", "name": "Voz Teste", "public_owner_id": "owner-1"}]
            self.comm_selected_idx = 0
            self.target_speaker = "ALICE"
            self.target_line_id = "ln-84a"
            self.announced: list[str] = []
            self.closed = False
            self.prompted = False
            self.controller = SimpleNamespace(
                announce=lambda msg, **_kw: self.announced.append(msg),
                _notify_state_change=MagicMock(),
            )

        def _maybe_prompt_post_voice_change(self, *_a, **_kw) -> bool:
            self.prompted = True
            return True

        def _close_dialog(self, *_a, **_kw) -> None:
            self.closed = True

    for as_layer in (False, True):
        dlg = _DummyCommunityDialog()
        with (
            patch.object(bm, "add_community_voice", return_value={"ok": False, "spoken": "Limite de vozes atingido."}),
            patch.object(bm, "api_append_voice_layer") as mock_append,
        ):
            dlg._add_comm_voice(as_layer=as_layer)
        assert mock_append.call_count == 0
        assert dlg.prompted is False
        assert dlg.closed is False
        assert dlg.controller._notify_state_change.call_count == 0
        assert dlg.announced == ["Limite de vozes atingido."]


def test_bug_084b_sfx_surgical_preview_preserves_zero_fades(wx_app, isolated_app_state, tmp_path: Path) -> None:
    eng = isolated_app_state.audio_engine
    sfx_p = _write_tone_wav(tmp_path / "sfx_bug084b.wav", eng.sr, 0.5)
    evt = AnchoredEvent(
        id="ev-84b",
        name="Clique Seco",
        layer=StemLayer.SFX,
        asset_path=str(sfx_p),
        fade_in_ms=0,
        fade_out_ms=0,
        duration_ms=500,
    )
    frame = wx.Frame(None)
    dlg = None
    try:
        ctrl = StudioController(app_state=isolated_app_state)
        ctrl.announce = lambda *_a, **_kw: None
        ctrl.silence_announcer = lambda: None
        ctrl.record_focus_change = lambda *_a, **_kw: None
        dlg = SfxSurgicalEditorDialog(frame, ctrl, evt)
        with (
            patch("ui_wx.dialogs.sfx_surgical_dialog.apply_surgical_sfx_transform", return_value=np.zeros((64, 2), dtype=np.float32)) as spy_tx,
            patch.object(eng, "_play_buffer_nonblocking"),
        ):
            dlg._preview_surgical()
        assert spy_tx.call_count == 1
        assert spy_tx.call_args.kwargs["fade_in_ms"] == 0
        assert spy_tx.call_args.kwargs["fade_out_ms"] == 0
    finally:
        if dlg is not None:
            dlg.Destroy()
        frame.Destroy()
