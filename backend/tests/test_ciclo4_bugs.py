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
from backend.engine.audio_engine import AudioEngine
from backend.engine.export_service import ExportDelivery, ExportFormat, ExportScope, ExportService, LufsPreset
from backend.engine.scene_mix_cache import SceneMixCache
from backend.models.project import (
    AcousticMarker,
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    StemLayer,
    VoiceTrack,
    WordToken,
)
from backend.storage.project_repository import SqliteProjectRepository
from backend.storage.sqlite_connection import SqliteConnectionManager
from ui_wx.dialogs.generate_sfx_dialog import GenerateSfxDialog
from ui_wx.panels.script.scene_events_and_manager_actions import open_markers_dropdown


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
    orig_api_key = bm.state.elevenlabs._api_key
    try:
        yield bm.state
    finally:
        bm.state.project = orig_project
        bm.state.undo_stack[:] = orig_undo
        bm.state.redo_stack[:] = orig_redo
        bm.state.elevenlabs._api_key = orig_api_key


def _write_tone_wav(path: Path, sr: int = 44100, duration_s: float = 1.0, freq_hz: float = 440.0, amp: float = 0.25) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(sr * duration_s)
    t = np.arange(n, dtype=np.float32) / float(sr)
    mono = (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    stereo = np.column_stack([mono, mono]).astype(np.float32)
    sf.write(str(path), stereo, sr)


def test_bug_046_remove_editor_comment_and_preserve_on_speaker_only(isolated_app_state) -> None:
    line = DialogueLine(
        id="ln-46",
        speaker="NARRADOR",
        text="Olá mundo.",
        editor_notes=["respirar antes"],
        start_ms=0,
        end_ms=1200,
        words=[
            WordToken(id="w-46-1", text="Olá", start_ms=0, end_ms=500),
            WordToken(id="w-46-2", text="mundo.", start_ms=500, end_ms=1200),
        ],
    )
    scene = Scene(id="sc-46", title="Cena 46", lines=[line])
    proj = ProjectModel(
        id="proj-46",
        title="Teste BUG-046",
        acts=[Act(id="act-46", title="Ato 1", scenes=[scene])],
        selected_scene_id="sc-46",
        selected_line_id="ln-46",
    )

    res_spk = isolated_app_state.elevenlabs.update_line_text(
        proj, line.id, new_text=None, speaker="MARIA"
    )
    assert res_spk["ok"] is True
    assert line.speaker == "MARIA"
    assert line.editor_notes == ["respirar antes"]

    res_clear = isolated_app_state.elevenlabs.update_line_text(
        proj, line.id, new_text="Olá mundo."
    )
    assert res_clear["ok"] is True
    assert line.editor_notes == []
    assert "removido" in res_clear["spoken"].lower()

    line.editor_notes = ["nota para remover junto"]
    res_both = isolated_app_state.elevenlabs.update_line_text(
        proj, line.id, new_text="Olá mundo novo."
    )
    assert res_both["ok"] is True
    assert line.text == "Olá mundo novo."
    assert line.editor_notes == []
    assert "comentário do editor removido." in res_both["spoken"].lower()

    line.editor_notes = ["nota preservada em erro"]
    res_empty = isolated_app_state.elevenlabs.update_line_text(
        proj, line.id, new_text="   "
    )
    assert res_empty["ok"] is False
    assert line.editor_notes == ["nota preservada em erro"]

    res_spk_empty_txt = isolated_app_state.elevenlabs.update_line_text(
        proj, line.id, new_text="   ", speaker="CARLOS"
    )
    assert res_spk_empty_txt["ok"] is True
    assert line.speaker == "CARLOS"
    assert line.editor_notes == ["nota preservada em erro"]

    res_prefix = isolated_app_state.elevenlabs.update_line_text(
        proj, line.id, new_text="ANA: Olá mundo novo."
    )
    assert res_prefix["ok"] is True
    assert line.speaker == "ANA"
    assert line.text == "Olá mundo novo."
    assert line.editor_notes == []
    assert "comentário do editor removido." in res_prefix["spoken"].lower()


def test_bug_047_open_markers_dropdown_resolves_real_index_by_event_id() -> None:
    events = [
        AnchoredEvent(id="ev-1", name="Passo", layer=StemLayer.SFX, asset_path="passo.wav", anchor_word_id="w-1", scene_id="sc-47"),
        AnchoredEvent(id="ev-2", name="Porta", layer=StemLayer.SFX, asset_path="porta.wav", anchor_word_id="w-1", scene_id="sc-47"),
        AnchoredEvent(id="ev-3", name="Trovão", layer=StemLayer.SFX, asset_path="trovao.wav", anchor_word_id="w-1", scene_id="sc-47"),
    ]
    line = DialogueLine(
        id="ln-47",
        speaker="NARRADOR",
        text="Teste",
        start_ms=0,
        end_ms=1000,
        words=[WordToken(id="w-1", text="Teste", start_ms=0, end_ms=1000)],
    )
    scene = Scene(id="sc-47", title="Cena 47", lines=[line], scene_events=events)
    focused_indices = []
    panel = SimpleNamespace(
        current_scene=scene,
        current_word=line.words[0],
        marker_idx=-1,
        controller=SimpleNamespace(announce=MagicMock()),
        list_ctrl=object(),
        sync_from_project=MagicMock(),
        _focus_scene_event=lambda idx: focused_indices.append(idx),
        GetTopLevelParent=lambda: SimpleNamespace(),
    )

    fake_dlg = MagicMock()
    fake_dlg.ShowModal.return_value = wx.ID_OK
    fake_dlg.open_vst_for_event_id = None
    fake_dlg.jump_target = ("ev-3", "ln-47", "w-1", "Trovão na palavra 'Teste' (NARRADOR)")
    fake_dlg.selected_index = 0

    with patch("ui_wx.panels.script.scene_events_and_manager_actions.SceneEventsManagerDialog", return_value=fake_dlg):
        open_markers_dropdown(panel)

    assert focused_indices == [2]


def test_bug_048_scene_mix_cache_signature_tracks_words_tracks_and_take_mode() -> None:
    cache = SceneMixCache()
    trk = VoiceTrack(
        id="trk-1",
        speaker="ANA",
        audio_file_path="assets/audio/ana.wav",
        unaligned_audio_path=None,
    )
    line = DialogueLine(
        id="ln-48",
        speaker="ANA",
        text="Olá mundo",
        start_ms=0,
        end_ms=1500,
        words=[WordToken(id="w-48-1", text="Olá", start_ms=0, end_ms=700)],
        voice_tracks=[trk],
        is_multi_track=True,
    )
    scene = Scene(id="sc-48", title="Cena 48", lines=[line])
    proj = ProjectModel(
        id="proj-48",
        title="Teste BUG-048",
        acts=[Act(id="act-48", title="Ato 1", scenes=[scene])],
    )

    sig_base = cache.compute_scene_signature(proj, scene)

    line.words[0].start_ms = 120
    sig_words = cache.compute_scene_signature(proj, scene)
    assert sig_words != sig_base

    trk.speaker = "CARLOS"
    sig_spk = cache.compute_scene_signature(proj, scene)
    assert sig_spk != sig_words

    trk.unaligned_audio_path = "assets/audio/raw_unaligned.wav"
    sig_unaligned = cache.compute_scene_signature(proj, scene)
    assert sig_unaligned != sig_spk

    line.take_mode_explicit = "EXCLUSIVE"
    sig_take_mode = cache.compute_scene_signature(proj, scene)
    assert sig_take_mode != sig_unaligned


def test_bug_049_export_four_stems_current_scene_isolates_adjacent_music_spillover(tmp_path: Path) -> None:
    sr = 44100
    music_wav = tmp_path / "assets" / "sfx_imported" / "music_sc1.wav"
    voice_wav = tmp_path / "assets" / "audio" / "voice_sc2.wav"
    _write_tone_wav(music_wav, sr=sr, duration_s=3.5, freq_hz=220.0, amp=0.35)
    _write_tone_wav(voice_wav, sr=sr, duration_s=1.0, freq_hz=520.0, amp=0.25)

    line1 = DialogueLine(
        id="ln-sc1",
        speaker="NARRADOR",
        text="Cena um",
        start_ms=0,
        end_ms=1000,
        words=[WordToken(id="w-sc1-1", text="Cena", start_ms=0, end_ms=1000)],
    )
    ev_music = AnchoredEvent(
        id="ev-music-sc1",
        name="Musica Cena 1",
        layer=StemLayer.MUSIC,
        asset_path=str(music_wav),
        anchor_word_id="w-sc1-1",
        scene_id="sc-1",
        duration_ms=3500,
        loop_scene=False,
    )
    sc1 = Scene(
        id="sc-1",
        title="Cena 1",
        lines=[line1],
        scene_events=[ev_music],
        music_bridge=True,
        spillover_tail_ms=2000,
    )

    line2 = DialogueLine(
        id="ln-sc2",
        speaker="MARIA",
        text="Cena dois limpa",
        audio_path=str(voice_wav),
        start_ms=1500,
        end_ms=2500,
        words=[WordToken(id="w-sc2-1", text="Cena", start_ms=1500, end_ms=2500)],
    )
    sc2 = Scene(id="sc-2", title="Cena 2", lines=[line2], scene_events=[])

    proj = ProjectModel(
        id="proj-49",
        title="Teste BUG-049",
        acts=[Act(id="act-49", title="Ato 1", scenes=[sc1, sc2])],
        selected_scene_id="sc-2",
        selected_line_id="ln-sc2",
    )

    engine = AudioEngine(base_dir=tmp_path, sample_rate=sr)
    exp_svc = ExportService(base_dir=tmp_path, sample_rate=sr)
    out_dir = tmp_path / "out_stems"
    try:
        res = exp_svc.export_project(
            project=proj,
            audio_engine=engine,
            scope=ExportScope.CURRENT_SCENE,
            delivery=ExportDelivery.FOUR_STEMS,
            audio_format=ExportFormat.WAV_FLOAT,
            lufs_preset=LufsPreset.BYPASS,
            export_subtitles=False,
            output_dir=out_dir,
            scene_id="sc-2",
        )
    finally:
        engine.stop_playback()
        if getattr(engine, "_stream", None) is not None:
            engine._stream.close()

    assert res["ok"] is True
    files_by_stem = {f["stem_name"]: Path(f["path"]) for f in res["files"]}
    assert "stem_music" in files_by_stem and "stem_voices" in files_by_stem

    music_data, _ = sf.read(str(files_by_stem["stem_music"]), dtype="float32", always_2d=True)
    voice_data, _ = sf.read(str(files_by_stem["stem_voices"]), dtype="float32", always_2d=True)
    assert float(np.max(np.abs(music_data))) == pytest.approx(0.0, abs=1e-6)
    assert float(np.max(np.abs(voice_data))) > 0.01


def test_bug_050_generate_sfx_dialog_stays_open_on_failure_and_exception(wx_app) -> None:
    frame = wx.Frame(None)
    announced = []
    ctrl = SimpleNamespace(
        project=SimpleNamespace(selected_word_id=None),
        active_panel="SCRIPT",
        run_generation_sync=True,
        record_telemetry=MagicMock(),
        announce=lambda msg, assertive=False: announced.append(msg),
        generate_sfx=MagicMock(return_value={"ok": False, "spoken": "Erro de cota"}),
    )
    dlg = GenerateSfxDialog(frame, controller=ctrl, initial_prompt="trovão distante")
    end_modal_calls = []
    close_calls = []
    try:
        with (
            patch.object(dlg, "EndModal", side_effect=lambda rc: end_modal_calls.append(rc)),
            patch.object(dlg, "Close", side_effect=lambda force=False: close_calls.append(force)),
        ):
            dlg._on_generate_click(wx.CommandEvent())
            assert end_modal_calls == []
            assert close_calls == []
            assert dlg.is_generating is False
            assert dlg.btn_generate.IsEnabled() is True
            assert dlg.btn_cancel.IsEnabled() is True
            assert dlg.txt_prompt.GetValue() == "trovão distante"
            assert any("Erro de cota" in m for m in announced)

            ctrl.generate_sfx.side_effect = RuntimeError("timeout")
            dlg._on_generate_click(wx.CommandEvent())
            assert end_modal_calls == []
            assert close_calls == []
            assert dlg.is_generating is False
            assert dlg.btn_generate.IsEnabled() is True
            assert dlg.btn_cancel.IsEnabled() is True
            assert dlg.txt_prompt.GetValue() == "trovão distante"
            assert any("timeout" in m for m in announced)
    finally:
        dlg.Destroy()
        frame.Destroy()


def test_bug_051_append_voice_layer_applies_pronunciation_lexicon_and_speed_override(
    isolated_app_state, tmp_path: Path
) -> None:
    svc = isolated_app_state.elevenlabs
    orig_cache_dir = svc.cache_dir
    svc.cache_dir = tmp_path / "el_cache"
    svc.cache_dir.mkdir(parents=True, exist_ok=True)

    prev_line = DialogueLine(
        id="ln-51-prev",
        speaker="NARRADOR",
        text="Antes de Echosphere começar.",
        start_ms=0,
        end_ms=500,
    )
    line = DialogueLine(
        id="ln-51",
        speaker="NARRADOR",
        text="Bem-vindo ao Echosphere.",
        start_ms=500,
        end_ms=2000,
        speed_override=1.2,
        words=[
            WordToken(id="w-51-1", text="Bem-vindo", start_ms=500, end_ms=1000),
            WordToken(id="w-51-2", text="ao", start_ms=1000, end_ms=1300),
            WordToken(id="w-51-3", text="Echosphere.", start_ms=1300, end_ms=2000),
        ],
    )
    next_line = DialogueLine(
        id="ln-51-next",
        speaker="NARRADOR",
        text="Depois de Echosphere terminar.",
        start_ms=2000,
        end_ms=2600,
    )
    scene = Scene(id="sc-51", title="Cena 51", lines=[prev_line, line, next_line])
    proj = ProjectModel(
        id="proj-51",
        title="Teste BUG-051",
        acts=[Act(id="act-51", title="Ato 1", scenes=[scene])],
        selected_scene_id="sc-51",
        selected_line_id="ln-51",
    )
    proj.settings.pronunciation_lexicon = {"Echosphere": "Eco-sfir"}

    captured_texts = []
    captured_api_calls = []
    speed_calls = []

    def _fake_local_synth(text, voice_id, emotion_cue, take_seed, out_wav_path):
        captured_texts.append(text)
        _write_tone_wav(out_wav_path, sr=44100, duration_s=1.0, freq_hz=330.0, amp=0.2)
        return 1000, [("Bem-vindo", 0, 300), ("ao", 300, 500), ("Eco-sfir.", 500, 1000)]

    def _fake_api_synth(
        voice_id, model_id, text, previous_text, next_text,
        stability, similarity_boost, style, seed, out_wav_path,
    ):
        captured_api_calls.append({"text": text, "previous_text": previous_text, "next_text": next_text})
        _write_tone_wav(out_wav_path, sr=44100, duration_s=1.0, freq_hz=330.0, amp=0.2)
        return True, 1000, [("Bem-vindo", 0, 300), ("ao", 300, 500), ("Eco-sfir.", 500, 1000)], ""

    from backend.services.elevenlabs.dialogue_gen_synth_service import _apply_speed_override_to_wav as real_speed_fn

    def _spy_speed(wav_cache_path, spd_ov, audio_duration_ms, word_timings_rel_ms):
        speed_calls.append(spd_ov)
        return real_speed_fn(wav_cache_path, spd_ov, audio_duration_ms, word_timings_rel_ms)

    try:
        svc._api_key = ""
        with (
            patch.object(svc, "_synthesize_expressive_local_take", side_effect=_fake_local_synth),
            patch("backend.services.elevenlabs.dialogue_gen_synth_service._apply_speed_override_to_wav", side_effect=_spy_speed),
        ):
            res = svc.append_voice_layer(proj, line.id, voice_id="JBFqnCBsd6RMkjVDRZzb", voice_name="George")
        assert res["ok"] is True
        assert captured_texts and "Eco-sfir" in captured_texts[0]
        assert "Echosphere" not in captured_texts[0]
        assert speed_calls == [1.2]

        svc._api_key = "sk_test_dummy_key_for_bug051"
        with (
            patch.object(svc, "_call_elevenlabs_with_timestamps", side_effect=_fake_api_synth),
            patch("backend.services.elevenlabs.dialogue_gen_synth_service._apply_speed_override_to_wav", side_effect=_spy_speed),
        ):
            res_api = svc.append_voice_layer(proj, line.id, voice_id="XrExE9yKIg1WjnnlVkGX", voice_name="Matilda")
        assert res_api["ok"] is True
        assert len(captured_api_calls) == 1
        assert captured_api_calls[0]["text"] == "Bem-vindo ao Eco-sfir."
        assert captured_api_calls[0]["previous_text"] == "Antes de Eco-sfir começar."
        assert captured_api_calls[0]["next_text"] == "Depois de Eco-sfir terminar."

        plain_hash = svc.compute_line_cache_hash(
            voice_id="JBFqnCBsd6RMkjVDRZzb",
            model_id=svc.MODEL_MAP[proj.settings.elevenlabs_quality_mode]["model_id"],
            text=line.text,
            emotion_cue=line.emotion_cue,
            stability=0.50,
            similarity_boost=0.75,
            style=0.40,
            take_seed=0,
        )
        assert res["track"]["cache_hash"] != plain_hash
    finally:
        svc.cache_dir = orig_cache_dir


def test_bug_052_sqlite_roundtrip_preserves_acoustic_markers(tmp_path: Path) -> None:
    db_path = tmp_path / "bug052.db"
    conn_mgr = SqliteConnectionManager(db_path)
    repo = SqliteProjectRepository(conn_mgr)

    markers = [
        AcousticMarker(id="mk-1", event_type="LONG_PAUSE", start_ms=100, end_ms=350, label="Pausa curta", peak_db=-48.0),
        AcousticMarker(id="mk-2", event_type="BREATH", start_ms=420, end_ms=590, label="Respiração", peak_db=-34.5),
    ]
    line = DialogueLine(
        id="ln-52",
        speaker="NARRADOR",
        text="Frase com marcadores acústicos.",
        start_ms=0,
        end_ms=1800,
        acoustic_markers=markers,
    )
    proj = ProjectModel(
        id="proj-52",
        title="Teste BUG-052",
        acts=[Act(id="act-52", title="Ato 1", scenes=[Scene(id="sc-52", title="Cena 52", lines=[line])])],
    )

    repo.save_project(proj)
    loaded_res = repo.load_project_exact("proj-52")
    assert loaded_res is not None
    loaded = loaded_res[0] if isinstance(loaded_res, tuple) else loaded_res
    loaded_markers = loaded.acts[0].scenes[0].lines[0].acoustic_markers
    assert len(loaded_markers) == 2
    assert [(m.id, str(m.event_type.value), m.start_ms, m.end_ms) for m in loaded_markers] == [
        ("mk-1", "LONG_PAUSE", 100, 350),
        ("mk-2", "BREATH", 420, 590),
    ]
