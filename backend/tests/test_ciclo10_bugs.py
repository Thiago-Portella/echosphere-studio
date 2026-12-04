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
from backend.models.project import (
    Act,
    AnchoredEvent,
    AutomationKeyframe,
    DialogueLine,
    ProjectModel,
    Scene,
    StemLayer,
    VoiceCastMember,
    WordToken,
)
from backend.routes.scenes_routes import api_update_scene
from backend.routes.schemas_script_tracks import SceneUpdateRequest
from backend.services.elevenlabs_anchor_policy import (
    apply_word_timings_preserving_anchors,
    collect_scene_anchored_word_ids,
)
from ui_wx.dialogs.add_sfx_file_dialog import AddSfxFileDialog
from ui_wx.dialogs.jump_dialog import JumpDirectDialog, parse_jump_target
from ui_wx.dialogs.project_dialog_parts.import_audio_dialog import ImportAudioDialog
from ui_wx.dialogs.scene_manager_actions import edit_selected_scene
from ui_wx.dialogs.studio_diagnostics_dialogs import LineVoiceExpressionDialog
from ui_wx.dialogs.voice_catalog.community_list_mixin import CommunityListMixin
from ui_wx.dialogs.voice_catalog.community_paging_mixin import CommunityPagingMixin
from ui_wx.dialogs.voice_catalog.community_search_mixin import CommunitySearchMixin
from ui_wx.dialogs.voice_regen_dialog import VoiceChangeRegenDialog
from ui_wx.dialogs.voice_tracks_actions import VoiceTracksActionsMixin
from ui_wx.panels.script.search_and_jump_actions import jump_direct
from ui_wx.voice_profile_parts.profile_state_policy import normalize_voice_profile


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
        st.telemetry.set_enabled(orig_tel_enabled, reason="Teardown test_ciclo10_bugs")
        if orig_last_ptr is not None:
            st.project_service.kv_repo.set_config("last_project", orig_last_ptr)
        else:
            st.project_service.kv_repo.delete_config("last_project")


def _write_tone_wav(path: Path, sr: int, dur_sec: float, freq_hz: float = 220.0) -> Path:
    n = int(sr * dur_sec)
    t = np.arange(n, dtype=np.float32) / float(sr)
    sig = (0.3 * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    sf.write(str(path), np.column_stack([sig, sig]), sr)
    return path


def _make_cross_scene_project() -> tuple[ProjectModel, Scene, Scene, DialogueLine, AnchoredEvent]:
    w1 = WordToken(id="sc1-w1", text="inicio", start_ms=0, end_ms=500)
    ln1 = DialogueLine(id="sc1-l1", speaker="ANA", text="inicio", start_ms=0, end_ms=600, words=[w1])
    w2a = WordToken(id="sc2-w1", text="chuva", start_ms=1000, end_ms=1400)
    w2b = WordToken(id="sc2-w2", text="forte", start_ms=1450, end_ms=1900)
    ln2 = DialogueLine(id="sc2-l1", speaker="BETO", text="chuva forte", start_ms=1000, end_ms=2000, words=[w2a, w2b])
    ev = AnchoredEvent(
        id="ev-cross-1",
        name="Chuva Continua",
        layer=StemLayer.AMBIENCE,
        asset_path="",
        anchor_word_id="sc1-w1",
        end_anchor_word_id="sc2-w2",
        end_line_id="sc2-l1",
        automation_keyframes=[AutomationKeyframe(id="kf-cross-1", anchor_word_id="sc2-w2", gain_db=-10.0, pan=0.0)],
    )
    sc1 = Scene(id="sc1", title="Cena 1", lines=[ln1], scene_events=[ev])
    sc2 = Scene(id="sc2", title="Cena 2", lines=[ln2], scene_events=[])
    proj = ProjectModel(
        id="proj-ciclo10-cross",
        title="Cross Scene Anchors",
        acts=[Act(id="act1", title="Ato 1", scenes=[sc1, sc2])],
        voice_cast={
            "ANA": VoiceCastMember(speaker="ANA", voice_id="v-ana", voice_name="Ana"),
            "BETO": VoiceCastMember(speaker="BETO", voice_id="v-beto", voice_name="Beto"),
        },
        selected_scene_id="sc2",
        selected_line_id="sc2-l1",
        selected_word_id="sc2-w2",
    )
    return proj, sc1, sc2, ln2, ev


def test_bug_085_import_audio_dialog_error_keeps_open_and_skips_telemetry(wx_app) -> None:
    frame = wx.Frame(None)
    ctrl = MagicMock()
    line = SimpleNamespace(id="ln-85", speaker="MARIA", speakers=["MARIA"])
    dlg = ImportAudioDialog(frame, ctrl, line, "sc-1")
    try:
        dlg.path_input.SetValue("C:/nao_existe_ciclo10.wav")
        ctrl.reset_mock()
        with (
            patch("ui_wx.dialogs.project_dialog_parts.import_audio_dialog.bm.import_audio_to_script", return_value={"ok": False, "spoken": "Arquivo não encontrado"}),
            patch("ui_wx.dialogs.project_dialog_parts.import_audio_dialog.schedule_focus") as mock_focus,
            patch.object(dlg, "Close") as mock_close,
            patch.object(dlg, "EndModal") as mock_end_modal,
        ):
            dlg._submit()
            ctrl.announce.assert_called_once_with("Arquivo não encontrado")
            ctrl.record_client_action.assert_not_called()
            ctrl._notify_state_change.assert_not_called()
            mock_close.assert_not_called()
            mock_end_modal.assert_not_called()
            mock_focus.assert_called_once_with(dlg.path_input)
            assert dlg.path_input.GetValue() == "C:/nao_existe_ciclo10.wav"
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_bug_086_cross_scene_anchors_preserved_in_policy_edit_hydrate_and_word_cut(isolated_app_state, tmp_path) -> None:
    st = isolated_app_state
    proj, sc1, sc2, ln2, ev = _make_cross_scene_project()

    # 1. Coleta e realocação cross-scene via policy
    assert "sc2-w2" in collect_scene_anchored_word_ids(sc2, project=proj)
    apply_word_timings_preserving_anchors(sc2, ln2, [("vento", 0, 400), ("gelado", 420, 900)], project=proj)
    valid_ids_sc2 = {w.id for w in ln2.words}
    assert ev.end_anchor_word_id in valid_ids_sc2
    assert ev.automation_keyframes[0].anchor_word_id in valid_ids_sc2

    # 2. update_line_text em sc2 preserva/realoca âncoras cross-scene em sc1
    res_upd = st.elevenlabs.update_line_text(proj, ln2.id, new_text="trovoada intensa")
    assert res_upd["ok"] is True
    valid_ids_sc2 = {w.id for w in ln2.words}
    assert ev.end_anchor_word_id in valid_ids_sc2
    assert ev.automation_keyframes[0].anchor_word_id in valid_ids_sc2

    # 3. hydrate_project_from_cache em sc2 preserva âncoras cross-scene em sc1
    cache_key = "ciclo10_cross_hydr_test"
    cache_wav = st.elevenlabs.cache_dir / f"{cache_key}.wav"
    _write_tone_wav(cache_wav, st.audio_engine.sr, 0.8)
    fake_meta = {
        "cache_key": cache_key,
        "cache_hash": cache_key,
        "used_offline_fallback": False,
        "voice_id": "v-beto",
        "voice_name": "Beto",
        "speaker": "BETO",
        "duration_ms": 800,
        "updated_at": 9999999999.0,
        "words": [
            {"text": "trovoada", "rel_start_ms": 0, "rel_end_ms": 350},
            {"text": "intensa", "rel_start_ms": 380, "rel_end_ms": 780},
        ],
    }
    try:
        with patch.object(st.elevenlabs.kv_repo, "list_neural_elevenlabs_cache_entries", return_value=[fake_meta]):
            hydrated = st.elevenlabs.hydrate_project_from_cache(proj)
        assert hydrated == 1
        valid_ids_sc2 = {w.id for w in ln2.words}
        assert ev.end_anchor_word_id in valid_ids_sc2
        assert ev.automation_keyframes[0].anchor_word_id in valid_ids_sc2
    finally:
        st.audio_engine._wav_ram_cache.pop(str(cache_wav), None)
        cache_wav.unlink(missing_ok=True)

    # 4. delete_word_or_selection_with_ripple cortando palavra ancorada em sc2 realoca e depois limpa end_line_id
    src_wav = _write_tone_wav(tmp_path / "sc2_src.wav", st.audio_engine.sr, 1.0)
    ln2.audio_path = str(src_wav)
    ln2.start_ms, ln2.end_ms = 1000, 2000
    ln2.words = [
        WordToken(id="cut-w1", text="um", start_ms=1000, end_ms=1450),
        WordToken(id="cut-w2", text="dois", start_ms=1500, end_ms=1950),
    ]
    ev.end_anchor_word_id = "cut-w2"
    ev.end_line_id = ln2.id
    ev.automation_keyframes = [AutomationKeyframe(id="kf-cross-2", anchor_word_id="cut-w2", gain_db=-8.0, pan=0.0)]
    created_takes: list[Path] = []
    try:
        res_cut1 = st.audio_engine.delete_word_or_selection_with_ripple(proj, word_id="cut-w2")
        assert res_cut1["ok"] is True
        if ln2.audio_path:
            created_takes.append(Path(ln2.audio_path))
        assert ev.end_anchor_word_id == "cut-w1"
        assert ev.end_line_id == ln2.id
        assert ev.automation_keyframes[0].anchor_word_id == "cut-w1"

        res_cut2 = st.audio_engine.delete_word_or_selection_with_ripple(proj, word_id="cut-w1")
        assert res_cut2["ok"] is True
        if ln2.audio_path:
            created_takes.append(Path(ln2.audio_path))
        assert ev.end_anchor_word_id is None
        assert ev.end_line_id is None
    finally:
        for p in created_takes:
            st.audio_engine._wav_ram_cache.pop(str(p), None)
            if p.exists() and p != src_wav:
                p.unlink(missing_ok=True)


def test_bug_087_parse_jump_target_hardening_and_clamped_announcement(wx_app) -> None:
    invalid_inputs = [
        "1:inf", "1:1e309", "1.0e309", "1,0e309", "1:2:inf", "1:nan",
        "abc12s", "1e309s", "-5s", "-1:30", "1:-30", "-2.5", "1:2:3:4", "nan",
    ]
    for raw in invalid_inputs:
        assert parse_jump_target(raw) is None, f"Esperado None para {raw!r}"

    parsed_comma = parse_jump_target("12,5s")
    assert parsed_comma is not None
    assert parsed_comma["mode"] == "time"
    assert parsed_comma["time_ms"] == 12500
    assert parsed_comma["seconds"] == pytest.approx(12.5)

    frame = wx.Frame(None)
    ctrl = MagicMock()
    ctrl.get_flat_lines.return_value = [{"line": SimpleNamespace(id=f"l{i}")} for i in range(4)]
    received: list[dict] = []
    dlg = JumpDirectDialog(frame, ctrl, on_jump=lambda t: received.append(t))
    try:
        dlg.txt_input.SetValue("9999")
        dlg._do_jump()
        assert len(received) == 1
        assert received[0]["line_ordinal"] == 4
    finally:
        dlg.Destroy()
        frame.Destroy()

    panel = MagicMock()
    panel.flat_lines = [{"line": SimpleNamespace(id=f"l{i}")} for i in range(4)]
    jump_direct(panel, {"mode": "line", "line_ordinal": 9999})
    panel.move_to_global.assert_called_once_with(3)
    panel.announce_line_at.assert_called_once_with(3, prefix="Salto direto para fala 4: ")


def test_bug_088_line_voice_expression_dialog_rejects_invalid_preserves_override(wx_app) -> None:
    frame = wx.Frame(None)
    ctrl = MagicMock()
    ctrl.project = SimpleNamespace(settings=SimpleNamespace(pronunciation_lexicon={}))
    line = SimpleNamespace(
        speaker="CARLOS",
        stability_override=0.65,
        style_override=0.40,
        speed_override=1.05,
        cache_hash="keep-this-hash",
    )
    dlg = LineVoiceExpressionDialog(frame, ctrl, line)
    try:
        for bad_val in ("abc", "nan", "inf", "-inf"):
            ctrl.reset_mock()
            dlg.txt_stability.SetValue(bad_val)
            with (
                patch("ui_wx.dialogs.studio_diagnostics_dialogs.schedule_safe_focus") as mock_focus,
                patch.object(dlg, "Close") as mock_close,
                patch.object(dlg, "EndModal") as mock_end,
            ):
                dlg._apply()
                assert line.stability_override == pytest.approx(0.65)
                assert line.cache_hash == "keep-this-hash"
                ctrl.state.push_undo.assert_not_called()
                ctrl.announce.assert_called_once()
                mock_focus.assert_called_once_with(dlg.txt_stability, select_all=True)
                mock_close.assert_not_called()
                mock_end.assert_not_called()

        # Limpar para vazio salva None legitimamente
        ctrl.reset_mock()
        dlg.txt_stability.SetValue("")
        dlg._apply()
        assert line.stability_override is None
        assert line.cache_hash is None
        ctrl.state.push_undo.assert_called_once()
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_bug_089_normalize_voice_profile_rejects_nan_inf_and_bool() -> None:
    for bad in (float("nan"), float("inf"), float("-inf"), True, False):
        prof = normalize_voice_profile({"idade": bad, "clareza": bad, "autoridade": bad})
        assert prof["idade"] == 35
        assert prof["clareza"] == 70
        assert prof["autoridade"] == 55


def test_bug_090_voice_tracks_actions_clamps_selected_idx() -> None:
    class _DummyTracksDialog(VoiceTracksActionsMixin):
        def __init__(self) -> None:
            self.selected_idx = 5
            self.selected_line_ids = ["ln-90"]
            self.controller = MagicMock()
            self._optimistic_gains = {}
            self._line = SimpleNamespace(id="ln-90", take_mode="SIMULTANEOUS")
            self._tracks = [
                {"id": "trk-1", "label": "Faixa 1", "enabled": True, "pan": 0.0, "gain_db": 0.0},
                {"id": "trk-2", "label": "Faixa 2", "enabled": True, "pan": 0.0, "gain_db": 0.0},
            ]

        def _get_current_line(self):
            return self._line

        def _get_tracks(self, _line):
            return self._tracks

        def _refresh_tracks_list(self) -> None:
            return None

    dlg = _DummyTracksDialog()
    with (
        patch("ui_wx.dialogs.voice_tracks_actions.bm.toggle_voice_track", return_value={"ok": True, "spoken": "OK"}) as mock_tog,
        patch("ui_wx.dialogs.voice_tracks_actions.bm.preview_voice_track", return_value={"ok": True}) as mock_prev,
    ):
        dlg.action_toggle_track()
        assert dlg.selected_idx == 1
        assert mock_tog.call_args[0][0].track_id == "trk-2"

        dlg.selected_idx = 99
        dlg.action_preview_solo()
        assert dlg.selected_idx == 1
        assert mock_prev.call_args[0][0].track_id == "trk-2"


def test_bug_091_add_sfx_file_dialog_builtin_layer_and_auto_name(wx_app) -> None:
    frame = wx.Frame(None)
    ctrl = MagicMock()
    builtins = [
        {"id": "st-1", "name": "Trilha Piano", "category": "Música", "file_path": "assets/sfx_library/st1_piano.wav"},
        {"id": "st-2", "name": "Chuva Floresta", "category": "Ambiência", "file_path": "assets/sfx_library/st2_rain.wav"},
        {"id": "st-3", "name": "Porta Batendo", "category": "Efeitos", "file_path": "assets/sfx_library/st3_door.wav"},
    ]
    with (
        patch.object(bm.state.sfx_librarian, "list_builtin_stems", return_value=builtins),
        patch.object(bm.state.sfx_librarian, "inspect_audio_file", return_value={"duration_ms": 5000}),
    ):
        dlg = AddSfxFileDialog(frame, ctrl, word_id="w-1")
        try:
            # Selecionar stem de música define camada MUSIC (2) e modo OVERLAP (1)
            dlg.choice_builtin.SetSelection(1)
            dlg._on_builtin_pick(MagicMock())
            assert dlg.choice_layer.GetSelection() == 2
            assert dlg.choice_mode.GetSelection() == 1
            assert dlg.txt_name.GetValue() == "Trilha Piano"

            # Trocar para stem de ambiência atualiza nome auto-preenchido e camada AMBIENCE (1) + OVERLAP (1)
            dlg.choice_builtin.SetSelection(2)
            dlg._on_builtin_pick(MagicMock())
            assert dlg.choice_layer.GetSelection() == 1
            assert dlg.choice_mode.GetSelection() == 1
            assert dlg.txt_name.GetValue() == "Chuva Floresta"

            # Digitar nome manual e trocar para outro stem preserva o nome manual
            dlg.txt_name.SetValue("Meu Som")
            dlg.choice_builtin.SetSelection(3)
            dlg._on_builtin_pick(MagicMock())
            assert dlg.txt_name.GetValue() == "Meu Som"
            assert dlg.choice_layer.GetSelection() == 0
            assert dlg.choice_mode.GetSelection() == 0
        finally:
            dlg.Destroy()
            frame.Destroy()


def test_bug_092_scene_reverb_wet_preserves_zero_and_rejects_non_finite(isolated_app_state) -> None:
    st = isolated_app_state
    sc = st.project.acts[0].scenes[0]
    sc.reverb_wet_pct = 0.0

    # 1. Rota REST rejeita NaN / ±Inf preservando valor anterior
    for bad in (float("nan"), float("inf"), float("-inf")):
        res = api_update_scene(SceneUpdateRequest(scene_id=sc.id, reverb_wet_pct=bad))
        assert res["ok"] is True
        assert sc.reverb_wet_pct == pytest.approx(0.0)

    # 2. edit_selected_scene preserva 0.0 em "", "abc", "nan", "inf"
    for bad_txt in ("", "abc", "nan", "inf"):
        captured_reqs: list[SceneUpdateRequest] = []

        class _FakeEditDlg:
            def __init__(self, *_a, **_kw) -> None:
                self.txt_title = SimpleNamespace(GetValue=lambda: sc.title)
                self.presets = [sc.environment_preset]
                self.choice_env = SimpleNamespace(GetSelection=lambda: 0)
                self.txt_xfade = SimpleNamespace(GetValue=lambda: "1000")
                self.txt_reverb_wet = SimpleNamespace(GetValue=lambda: bad_txt)
                self.txt_spillover = SimpleNamespace(GetValue=lambda: "800")
                self.txt_intro_pre = SimpleNamespace(GetValue=lambda: "0")
                self.txt_outro_post = SimpleNamespace(GetValue=lambda: "0")
                self.txt_custom_ir = SimpleNamespace(GetValue=lambda: "")
                self.chk_music_bridge = SimpleNamespace(GetValue=lambda: False)

            def ShowModal(self) -> int:
                return wx.ID_OK

            def Destroy(self) -> None:
                return None

        dlg = SimpleNamespace(
            _current_scene=lambda: sc,
            ctrl=MagicMock(),
            list_ctrl=MagicMock(),
            refresh_scenes=MagicMock(),
        )
        with (
            patch("ui_wx.dialogs.scene_manager_actions._facade_attr", side_effect=lambda name, fb: {
                "SceneEditPropsDialog": _FakeEditDlg,
                "schedule_safe_focus": lambda *_a, **_kw: None,
                "api_update_scene": lambda r: (captured_reqs.append(r), {"ok": True, "scene": {}, "spoken": "OK"})[1],
            }.get(name, fb)),
        ):
            edit_selected_scene(dlg)
        assert len(captured_reqs) == 1
        assert captured_reqs[0].reverb_wet_pct == pytest.approx(0.0)


def test_bug_093_community_search_race_and_append_layer_error() -> None:
    class _FakeTimer:
        def __init__(self) -> None:
            self.running = True
            self.stopped = False

        def IsRunning(self) -> bool:
            return self.running

        def Stop(self) -> None:
            self.running = False
            self.stopped = True

    class _DummyCommDialog(CommunitySearchMixin, CommunityPagingMixin, CommunityListMixin):
        def __init__(self) -> None:
            self.controller = MagicMock()
            self.comm_search_input = SimpleNamespace(GetValue=lambda: "teste")
            self.comm_gender_idx = 0
            self.comm_age_idx = 0
            self.comm_lang_idx = 0
            self.comm_cat_idx = 0
            self.comm_sort_idx = 0
            self.comm_page_size = 30
            self.comm_voices = [{"voice_id": "v-init", "name": "Inicial"}]
            self.comm_has_more = True
            self.comm_page = 0
            self.comm_total_count = 60
            self.comm_selected_idx = 0
            self._comm_debounce_timer = _FakeTimer()
            self._comm_search_seq = 0
            self._comm_load_token = 0
            self._comm_loading_more = False
            self.target_speaker = "ANA"
            self.target_line_id = "ln-93"
            self.closed = False

        def IsShown(self) -> bool:
            return True

        def _populate_comm_list(self) -> None:
            return None

        def _update_comm_pagination_ui(self) -> None:
            return None

        def _focus_comm_list(self) -> None:
            return None

        def _close_dialog(self, silent: bool = False) -> None:
            self.closed = True

    dlg = _DummyCommDialog()
    pending_callbacks: list = []

    class _ImmediateThread:
        def __init__(self, target, daemon=True) -> None:
            self._target = target

        def start(self) -> None:
            self._target()

    # 1. Dispara paginação + busca assíncrona em voo, executa _search_comm_voices, e depois entrega callbacks atrasados
    with (
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.threading.Thread", _ImmediateThread),
        patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.threading.Thread", _ImmediateThread),
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.wx.CallAfter", side_effect=lambda fn: pending_callbacks.append(fn)),
        patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.wx.CallAfter", side_effect=lambda fn: pending_callbacks.append(fn)),
        patch("ui_wx.dialogs.voice_catalog.community_search_mixin.is_window_alive", return_value=True),
        patch("ui_wx.dialogs.voice_catalog.community_paging_mixin.is_window_alive", return_value=True),
        patch("backend.main.get_community_voices") as mock_get_comm,
    ):
        mock_get_comm.return_value = {"items": [{"voice_id": "v-stale-page", "name": "StalePage"}], "has_more": False, "page": 1, "total_count": 2}
        dlg.load_more_comm_voices(announce_res=False, sync=False)
        assert dlg._comm_loading_more is True
        mock_get_comm.return_value = {"items": [{"voice_id": "v-stale-async", "name": "StaleAsync"}], "has_more": False, "page": 0, "total_count": 1}
        dlg._trigger_comm_search_async(announce_res=False)

        mock_get_comm.return_value = {"items": [{"voice_id": "v-fresh", "name": "Voz Nova"}], "has_more": False, "page": 0, "total_count": 1}
        dlg._search_comm_voices(announce_res=False)
        assert dlg._comm_debounce_timer.stopped is True
        assert dlg._comm_loading_more is False
        assert [v["voice_id"] for v in dlg.comm_voices] == ["v-fresh"]

        for cb in pending_callbacks:
            cb()
        assert [v["voice_id"] for v in dlg.comm_voices] == ["v-fresh"]

    # 2. _add_comm_voice(as_layer=True) trata falha de api_append_voice_layer sem fechar diálogo
    dlg.controller.reset_mock()
    dlg.closed = False
    with (
        patch("ui_wx.dialogs.voice_catalog.community_list_mixin.bm.add_community_voice", return_value={"ok": True, "voice_id": "v-fresh", "spoken": "Adicionada"}),
        patch("ui_wx.dialogs.voice_catalog.community_list_mixin.bm.api_append_voice_layer", return_value={"ok": False, "spoken": "Fala não encontrada"}),
    ):
        dlg._add_comm_voice(as_layer=True)
        dlg.controller.announce.assert_called_once_with("Fala não encontrada")
        assert dlg.closed is False


def test_bug_094_voice_change_regen_dialog_respects_has_current_line(wx_app) -> None:
    frame = wx.Frame(None)
    ctrl = MagicMock()
    ctrl.active_panel = "VOICE_EXPLORER"
    ctrl.active_element_id = "voice-catalog-list"

    # 1. has_current_line=False expõe apenas KEEP e ALL_SPEAKER_LINES, ignora tecla '3' e confirma ALL em '2'
    dlg_no_cur = VoiceChangeRegenDialog(frame, ctrl, "JOAO", "Voz X", 5, has_current_line=False)
    try:
        assert [o["id"] for o in dlg_no_cur.options] == ["KEEP", "ALL_SPEAKER_LINES"]
        open_msg = ctrl.announce.call_args[0][0]
        assert "fala atual" not in open_msg.lower()
        assert "1 ou 2" in open_msg

        with patch.object(dlg_no_cur, "Close") as mock_close:
            ev3 = MagicMock()
            ev3.GetKeyCode.return_value = ord("3")
            ev3.ControlDown.return_value = False
            ev3.AltDown.return_value = False
            ev3.IsAutoRepeat.return_value = False
            dlg_no_cur._on_key_down(ev3)
            mock_close.assert_not_called()
            assert dlg_no_cur.chosen_action == "KEEP"

            ev2 = MagicMock()
            ev2.GetKeyCode.return_value = ord("2")
            ev2.ControlDown.return_value = False
            ev2.AltDown.return_value = False
            ev2.IsAutoRepeat.return_value = False
            dlg_no_cur._on_key_down(ev2)
            assert dlg_no_cur.chosen_action == "ALL_SPEAKER_LINES"
            mock_close.assert_called_once()
    finally:
        dlg_no_cur.Destroy()

    # 2. has_current_line=True preserva as 3 opções
    ctrl.reset_mock()
    dlg_cur = VoiceChangeRegenDialog(frame, ctrl, "JOAO", "Voz X", 5, has_current_line=True)
    try:
        assert [o["id"] for o in dlg_cur.options] == ["KEEP", "CURRENT_LINE", "ALL_SPEAKER_LINES"]
        open_msg = ctrl.announce.call_args[0][0]
        assert "fala atual" in open_msg.lower()
        assert "1, 2 ou 3" in open_msg
    finally:
        dlg_cur.Destroy()
        frame.Destroy()
