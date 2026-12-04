from __future__ import annotations

import json
import zipfile
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

import backend.main as bm
from backend.engine.audio_engine import AudioEngine
from backend.engine.dialogue_leveler_policy import splice_intra_line_word_pause
from backend.engine.vst.vst_fx_dsp_dispatch import process_fx_dsp_plugin
from backend.engine.vst_host import VstHostEngine
from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    StemLayer,
    VoiceTrack,
    WordToken,
)
from backend.routes import live_state as state
from backend.routes.scene_ops_service import split_scene_impl
from backend.routes.schemas_script_tracks import SceneSplitRequest, ScriptAdjustVolumeRequest
from backend.routes.volume_scope_service import adjust_volume_selected_lines, adjust_volume_word_clip
from backend.services.acoustic_forced_aligner import AcousticForcedAligner
from backend.services.echopack_archive_service import (
    handle_lexicon_or_preroll_command,
    import_portable_echopack,
)
from backend.services.workstation_pro_service import comp_selected_words_from_take
from ui_wx.dialogs.command_palette_executor import execute_palette_command


def _write_tone(path: Path, sr: int, dur_s: float, freq: float = 220.0) -> str:
    n = int(sr * dur_s)
    t = np.arange(n, dtype=np.float32) / float(sr)
    s = (0.25 * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    sf.write(str(path), np.column_stack([s, s]), sr)
    return str(path)


def test_bug008_splice_intra_line_word_pause_exact_sample_delta() -> None:
    sr = 22050
    sig = np.zeros((sr * 2, 2), dtype=np.float32)
    words = [
        WordToken(id="w1", text="Ola", start_ms=0, end_ms=400),
        WordToken(id="w2", text="mundo", start_ms=1000, end_ms=1600),
    ]
    merged, updated, applied_ms = splice_intra_line_word_pause(
        sig, words, line_start_ms=0, target_word_idx=1, delta_ms=-250, sample_rate=sr
    )
    expected_removed_ms = int(round(((sig.shape[0] - merged.shape[0]) / float(sr)) * 1000.0))
    assert applied_ms == -expected_removed_ms
    assert updated[1].start_ms == 1000 - expected_removed_ms


def test_bug009_split_scene_preserves_acoustic_and_transition_properties(monkeypatch: pytest.MonkeyPatch) -> None:
    orig_proj = state.project
    orig_undo = list(state.undo_stack)
    orig_redo = list(state.redo_stack)
    monkeypatch.setattr(state, "auto_save", lambda: None)
    try:
        sc = Scene(
            id="sc-1",
            title="Caverna",
            environment_preset="Caverna Profunda",
            reverb_wet_pct=42.5,
            custom_ir_path="assets/ir/caverna.wav",
            crossfade_ms=1800,
            intro_preroll_ms=750,
            outro_postroll_ms=900,
            spillover_tail_ms=1500,
            music_bridge=True,
            lines=[
                DialogueLine(
                    id="l1",
                    speaker="NARRADOR",
                    text="Primeira",
                    start_ms=0,
                    end_ms=500,
                    words=[WordToken(id="w1", text="Primeira", start_ms=0, end_ms=500)],
                ),
                DialogueLine(
                    id="l2",
                    speaker="ELENA",
                    text="Segunda",
                    start_ms=800,
                    end_ms=1300,
                    words=[WordToken(id="w2", text="Segunda", start_ms=800, end_ms=1300)],
                ),
            ],
        )
        state.project = ProjectModel(
            id="proj-split-test",
            title="Split Test",
            acts=[Act(id="a1", title="Ato 1", scenes=[sc])],
            selected_scene_id="sc-1",
            selected_line_id="l2",
        )
        res = split_scene_impl(SceneSplitRequest(line_id="l2", new_scene_title="Caverna Parte 2"))
        assert res["ok"] is True
        new_sc = state.project.acts[0].scenes[1]
        assert new_sc.reverb_wet_pct == 42.5
        assert new_sc.custom_ir_path == "assets/ir/caverna.wav"
        assert new_sc.crossfade_ms == 1800
        assert new_sc.intro_preroll_ms == 750
        assert new_sc.outro_postroll_ms == 900
        assert new_sc.spillover_tail_ms == 1500
        assert new_sc.music_bridge is True
    finally:
        state.project = orig_proj
        state.undo_stack[:] = orig_undo
        state.redo_stack[:] = orig_redo


def test_bug010_dramatic_pause_large_negative_overlap_and_batch_first_target(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine = AudioEngine(base_dir=tmp_path)
    l1 = DialogueLine(id="l1", speaker="A", text="Um", start_ms=0, end_ms=2000, words=[WordToken(id="w1", text="Um", start_ms=0, end_ms=2000)])
    l2 = DialogueLine(id="l2", speaker="B", text="Dois", start_ms=1000, end_ms=2500, words=[WordToken(id="w2", text="Dois", start_ms=1000, end_ms=2500)])
    l3 = DialogueLine(id="l3", speaker="C", text="Tres", start_ms=2800, end_ms=3600, words=[WordToken(id="w3", text="Tres", start_ms=2800, end_ms=3600)])
    proj = ProjectModel(
        id="proj-pause",
        title="Pause",
        acts=[Act(id="a1", title="Ato 1", scenes=[Scene(id="s1", title="C1", lines=[l1, l2, l3])])],
        selected_line_id="l2",
    )

    captured_bg_start: list[int] = []
    orig_bg = engine._render_bg_slice_for_window

    def _spy_bg(project, abs_start_ms, v_slice, apply_end_fade=True):
        captured_bg_start.append(int(abs_start_ms))
        return orig_bg(project, abs_start_ms, v_slice, apply_end_fade=apply_end_fade)

    monkeypatch.setattr(engine, "_render_bg_slice_for_window", _spy_bg)
    engine._render_pause_transition_preview(proj, l1, l2)
    assert captured_bg_start and captured_bg_start[0] <= l2.start_ms

    res = engine.adjust_line_dramatic_pause(proj, line_ids=["l2", "l3"], delta_ms=100, auto_preview=False)
    assert res["ok"] is True
    assert res["line_id"] == "l2"


def test_bug011_write_cut_take_failure_preserves_original_audio_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine = AudioEngine(base_dir=tmp_path)
    orig_wav = _write_tone(tmp_path / "orig.wav", engine.sr, 1.0)
    trk1_wav = _write_tone(tmp_path / "trk1.wav", engine.sr, 1.0, freq=260.0)
    trk2_wav = _write_tone(tmp_path / "trk2.wav", engine.sr, 1.0, freq=320.0)
    line2_wav = _write_tone(tmp_path / "line2.wav", engine.sr, 1.0, freq=400.0)

    # Caso 1: falha na 2ª faixa de uma fala multi-track mantém a 1ª faixa e a fala intactas em memória.
    t1 = VoiceTrack(
        id="t1", speaker="A", label="T1", audio_file_path=trk1_wav, duration_ms=1000, enabled=True,
        words=[WordToken(id="tw1", text="Ola", start_ms=0, end_ms=500), WordToken(id="tw2", text="mundo", start_ms=500, end_ms=1000)],
    )
    t2 = VoiceTrack(
        id="t2", speaker="B", label="T2", audio_file_path=trk2_wav, duration_ms=1000, enabled=True,
        words=[WordToken(id="tw3", text="Ola", start_ms=0, end_ms=500), WordToken(id="tw4", text="mundo", start_ms=500, end_ms=1000)],
    )
    ln_multi = DialogueLine(
        id="l1",
        speaker="A",
        text="Ola mundo",
        start_ms=0,
        end_ms=1000,
        audio_path=trk1_wav,
        active_track_id="t1",
        voice_tracks=[t1, t2],
        words=[
            WordToken(id="w1", text="Ola", start_ms=0, end_ms=500),
            WordToken(id="w2", text="mundo", start_ms=500, end_ms=1000),
        ],
    )
    proj_mt = ProjectModel(
        id="proj-cut-mt",
        title="Cut MT",
        acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="C1", lines=[ln_multi])])],
        selected_line_id="l1",
        selected_word_id="w1",
    )

    real_write = sf.write
    write_calls = 0

    def _fail_on_second_write(*args, **kwargs):
        nonlocal write_calls
        write_calls += 1
        if write_calls == 2:
            raise OSError("disco cheio na 2a faixa")
        return real_write(*args, **kwargs)

    monkeypatch.setattr(sf, "write", _fail_on_second_write)
    res_mt = engine.delete_word_or_selection_with_ripple(proj_mt, word_id="w1")
    assert res_mt["ok"] is False
    assert t1.audio_file_path == trk1_wav
    assert t1.duration_ms == 1000
    assert [w.text for w in t1.words] == ["Ola", "mundo"]
    assert [(w.start_ms, w.end_ms) for w in t1.words] == [(0, 500), (500, 1000)]
    assert t2.audio_file_path == trk2_wav
    assert ln_multi.audio_path == trk1_wav
    assert ln_multi.text == "Ola mundo"
    assert list((tmp_path / "assets" / "audio").glob("*.wav")) == []

    # Caso 2: falha na 2ª fala de um corte multi-fala mantém a 1ª fala intacta em memória.
    l_a = DialogueLine(
        id="la", speaker="A", text="Primeira fala", start_ms=0, end_ms=1000, audio_path=orig_wav,
        words=[WordToken(id="wa1", text="Primeira", start_ms=0, end_ms=500), WordToken(id="wa2", text="fala", start_ms=500, end_ms=1000)],
    )
    l_b = DialogueLine(
        id="lb", speaker="B", text="Segunda fala", start_ms=1000, end_ms=2000, audio_path=line2_wav,
        words=[WordToken(id="wb1", text="Segunda", start_ms=1000, end_ms=1500), WordToken(id="wb2", text="fala", start_ms=1500, end_ms=2000)],
    )
    proj_ml = ProjectModel(
        id="proj-cut-ml",
        title="Cut ML",
        acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="C1", lines=[l_a, l_b])])],
        selected_line_id="la",
        selected_word_id="wa2",
        selection_start_ms=500,
        selection_end_ms=1500,
    )
    write_calls = 0
    res_ml = engine.delete_word_or_selection_with_ripple(proj_ml)
    assert res_ml["ok"] is False
    assert l_a.audio_path == orig_wav
    assert l_a.end_ms == 1000
    assert l_a.text == "Primeira fala"
    assert [(w.start_ms, w.end_ms) for w in l_a.words] == [(0, 500), (500, 1000)]
    assert l_b.audio_path == line2_wav
    assert l_b.start_ms == 1000
    assert l_b.text == "Segunda fala"
    assert list((tmp_path / "assets" / "audio").glob("*.wav")) == []


def test_bug012_word_clip_no_orphan_undo_and_selected_lines_updates_tracks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    orig_proj = state.project
    orig_undo = list(state.undo_stack)
    orig_redo = list(state.redo_stack)
    monkeypatch.setattr(state, "auto_save", lambda: None)
    try:
        trk = VoiceTrack(id="t1", speaker="A", label="Take 1", gain_db=0.0, enabled=True)
        ln = DialogueLine(
            id="l1",
            speaker="A",
            text="Ola mundo",
            start_ms=0,
            end_ms=1000,
            gain_db=24.0,
            voice_tracks=[trk],
            words=[
                WordToken(id="w1", text="Ola", start_ms=0, end_ms=500),
                WordToken(id="w2", text="mundo", start_ms=500, end_ms=1000),
            ],
        )
        state.project = ProjectModel(
            id="proj-vol",
            title="Vol",
            acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="C1", lines=[ln])])],
            selected_line_id="l1",
            selected_word_id="w1",
        )
        state.undo_stack.clear()
        sentinel_redo = {"label": "redo-preservado", "snapshot": state.project.model_dump()}
        state.redo_stack[:] = [sentinel_redo]

        # Caso 1: retorno ok=False não deixa entrada órfã no undo_stack e preserva redo_stack.
        monkeypatch.setattr(
            state.audio_engine,
            "apply_word_selection_clip_gain",
            lambda *a, **kw: {"ok": False, "spoken": "Falhou"},
        )
        req_clip = ScriptAdjustVolumeRequest(line_id="l1", delta_db=2.0, auto_preview=False)
        res_clip = adjust_volume_word_clip(req_clip, ln, ["w1", "w2"], 0, 0, delta_db=2.0, abs_gain_db=None)
        assert res_clip["ok"] is False
        assert len(state.undo_stack) == 0
        assert len(state.redo_stack) == 1
        assert state.redo_stack[0]["label"] == "redo-preservado"

        # Caso 2: exceção em apply_word_selection_clip_gain preserva undo_stack e redo_stack.
        def _raise_clip(*a, **kw):
            raise RuntimeError("erro de disco")

        monkeypatch.setattr(state.audio_engine, "apply_word_selection_clip_gain", _raise_clip)
        with pytest.raises(RuntimeError, match="erro de disco"):
            adjust_volume_word_clip(req_clip, ln, ["w1", "w2"], 0, 0, delta_db=2.0, abs_gain_db=None)
        assert len(state.undo_stack) == 0
        assert len(state.redo_stack) == 1
        assert state.redo_stack[0]["label"] == "redo-preservado"

        # Caso 3: Mesmo com ln.gain_db no teto (+24 dB), voice_tracks em 0 dB devem subir e gerar undo.
        req_sel = ScriptAdjustVolumeRequest(line_ids=["l1"], delta_db=3.0, auto_preview=False)
        res_sel = adjust_volume_selected_lines(req_sel, ln, delta_db=3.0, abs_gain_db=None)
        assert res_sel["ok"] is True
        assert trk.gain_db == 3.0
        assert len(state.undo_stack) == 1
    finally:
        state.project = orig_proj
        state.undo_stack[:] = orig_undo
        state.redo_stack[:] = orig_redo


def test_bug013_playback_story_reports_bg_start_ms_when_lead_samples_positive(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine = AudioEngine(base_dir=tmp_path)
    wav = _write_tone(tmp_path / "line.wav", engine.sr, 1.0)
    sfx = _write_tone(tmp_path / "sfx.wav", engine.sr, 1.0, freq=440.0)
    ln = DialogueLine(
        id="l1",
        speaker="A",
        text="Ola",
        start_ms=1000,
        end_ms=2000,
        audio_path=wav,
        words=[WordToken(id="w1", text="Ola", start_ms=1000, end_ms=2000)],
    )
    evt = AnchoredEvent(
        id="e1",
        scene_id="s1",
        name="Impacto",
        asset_path=sfx,
        layer=StemLayer.SFX,
        anchor_word_id="w1",
        offset_ms=0,
        sync_point_ms=400,
    )
    proj = ProjectModel(
        id="proj-lead",
        title="Lead",
        acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="C1", lines=[ln], scene_events=[evt])])],
        selected_line_id="l1",
        selected_word_id="w1",
    )

    routed: dict = {}

    def _spy_route(**kwargs):
        routed.update(kwargs)

    monkeypatch.setattr(engine, "_route_and_play_playback_buffer", _spy_route)
    engine._play_line_only_cursor(proj, ln, ln.words[0], rel_word_ms=0, abs_start_ms=1000, duration_ms=None, loop=False, preserve_pos_samples=None)
    assert routed["abs_start_ms"] == 600


def test_bug014_import_portable_echopack_sanitizes_traversal_project_id(tmp_path: Path) -> None:
    zpath = tmp_path / "malicious.echopack"
    manifest = ProjectModel(id="../../escape_dir", title="Pacote Malicioso").model_dump()
    with zipfile.ZipFile(str(zpath), "w") as zf:
        zf.writestr("project.echo.json", json.dumps(manifest))
        zf.writestr("media/voice_0_clip.wav", b"RIFF0000WAVEfmt ")

    saved: list[ProjectModel] = []

    class FakeProjectService:
        project_repo = None
        current_project_path = None

        def save_project(self, proj: ProjectModel):
            saved.append(proj)
            return (tmp_path / "projects" / "ok.echo.json", proj)

    res = import_portable_echopack(zpath, tmp_path, FakeProjectService())
    assert res["ok"] is True
    projects_root = (tmp_path / "projects").resolve()
    extracted_dirs = [p for p in projects_root.iterdir() if p.is_dir()]
    assert len(extracted_dirs) == 1
    assert extracted_dirs[0].resolve().is_relative_to(projects_root)
    assert not (tmp_path / "escape_dir").exists()
    assert ".." not in res["project"].id


def test_bug015_acoustic_forced_aligner_empty_mono_handles_single_and_multi_words() -> None:
    aligner = AcousticForcedAligner(sample_rate=22050)
    empty = np.zeros(0, dtype=np.float32)

    single = aligner.align_waveform_to_words("l1", empty, 22050, "Unica", start_offset_ms=500)
    assert len(single) == 1
    assert single[0].start_ms >= 500
    assert single[0].end_ms > single[0].start_ms

    multi = aligner.align_waveform_to_words("l2", empty, 22050, "Uma duas tres", start_offset_ms=1000)
    assert len(multi) == 3
    for i in range(len(multi)):
        assert multi[i].end_ms > multi[i].start_ms
        if i > 0:
            assert multi[i].start_ms >= multi[i - 1].end_ms


@pytest.mark.parametrize("sr", [8000, 11025])
@pytest.mark.parametrize(
    "plugin_key",
    [
        "firex",
        "surf-oxy",
        "surf-lfo",
        "chimesdelay3",
        "ggrain",
        "grevdly",
        "gmonobass",
        "basstocenter",
        "gmulti",
        "gstereo",
        "widener",
        "grect",
        "gsnap",
        "vocoder",
        "reavocode",
        "reasurround",
        "reasurround2",
        "panlfo2a",
        "panramp",
        "clipfix",
        "repair-channel",
        "pseudostereo",
        "channel-mixer",
        "vocalrediso",
        "delaypit",
        "bouncingball",
        "studiofadeout",
        "generic_fallback",
    ],
)
def test_bug016_vst_fx_dsp_dispatch_low_sample_rates(sr: int, plugin_key: str) -> None:
    host = VstHostEngine(sample_rate=sr)
    t = np.arange(sr // 4, dtype=np.float32) / float(sr)
    stereo = np.column_stack([0.99 * np.sin(2.0 * np.pi * 300.0 * t), 0.99 * np.cos(2.0 * np.pi * 300.0 * t)]).astype(np.float32)
    out = process_fx_dsp_plugin(host, stereo, plugin_key, {}, was_mono=False)
    assert out.dtype == np.float32
    assert np.all(np.isfinite(out))


def test_bug017_comp_selected_words_updates_primary_duration_ms(tmp_path: Path) -> None:
    engine = AudioEngine(base_dir=tmp_path)
    p_wav = _write_tone(tmp_path / "primary.wav", engine.sr, 1.0, freq=220.0)
    d_wav = _write_tone(tmp_path / "donor.wav", engine.sr, 2.0, freq=330.0)

    p_words = [
        WordToken(id="w1", text="Ola", start_ms=0, end_ms=500),
        WordToken(id="w2", text="mundo", start_ms=500, end_ms=1000),
    ]
    d_words = [
        WordToken(id="dw1", text="Ola", start_ms=0, end_ms=1000),
        WordToken(id="dw2", text="mundo", start_ms=1000, end_ms=2000),
    ]
    t1 = VoiceTrack(id="t1", speaker="A", label="T1", audio_file_path=p_wav, duration_ms=1000, words=[w.model_copy() for w in p_words])
    t2 = VoiceTrack(id="t2", speaker="A", label="T2", audio_file_path=d_wav, duration_ms=2000, words=d_words)
    ln = DialogueLine(
        id="l1",
        speaker="A",
        text="Ola mundo",
        start_ms=0,
        end_ms=1000,
        audio_path=p_wav,
        active_track_id="t1",
        voice_tracks=[t1, t2],
        words=p_words,
    )
    proj = ProjectModel(
        id="proj-comp",
        title="Comp",
        acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="C1", lines=[ln])])],
    )

    res = comp_selected_words_from_take(proj, engine, "l1", "t2", "w2", "w2", auto_preview=False)
    assert res["ok"] is True
    assert t1.duration_ms == max(50, ln.end_ms - ln.start_ms)
    assert t1.duration_ms > 1000


def test_bug018_execute_palette_command_does_not_access_destroyed_dialog(monkeypatch: pytest.MonkeyPatch) -> None:
    import ui_wx.dialogs.command_palette_executor as cpe
    import ui_wx.dialogs.generate_sfx_dialog as gsd

    scheduled: list[object] = []
    created_args: list[dict] = []

    class FakeGenDialog:
        def __init__(self, **kwargs) -> None:
            created_args.append(dict(kwargs))

        def ShowModal(self) -> int:
            return 0

        def Destroy(self) -> None:
            return None

    class DestroyedDialog:
        def __init__(self) -> None:
            self._destroyed = False
            self._parent = object()
            self._controller = object()
            self._origin_element_id = "elem-1"
            self._origin_control = object()
            self.executed_command = ""

        def GetParent(self):
            if self._destroyed:
                raise RuntimeError("wrapped C/C++ object of type CommandPaletteDialog has been deleted")
            return self._parent

        @property
        def controller(self):
            if self._destroyed:
                raise RuntimeError("deleted")
            return self._controller

        @property
        def origin_element_id(self):
            if self._destroyed:
                raise RuntimeError("deleted")
            return self._origin_element_id

        @property
        def origin_control(self):
            if self._destroyed:
                raise RuntimeError("deleted")
            return self._origin_control

        def _finish_close(self, code: int) -> None:
            self._destroyed = True

    monkeypatch.setattr(cpe.wx, "CallAfter", lambda fn, *a, **kw: scheduled.append(lambda: fn(*a, **kw)))
    monkeypatch.setattr(gsd, "GenerateSfxDialog", FakeGenDialog)

    # Caso 1: parent vivo instancia GenerateSfxDialog com dados capturados antes do close.
    monkeypatch.setattr(cpe, "is_window_alive", lambda w: True)
    dlg = DestroyedDialog()
    execute_palette_command(dlg, "/gerar sfx chuva forte")
    assert len(scheduled) == 1
    scheduled[0]()
    assert len(created_args) == 1
    assert created_args[0]["initial_prompt"] == "chuva forte"
    assert created_args[0]["origin_element_id"] == "elem-1"

    # Caso 2: parent destruído (is_window_alive == False) não instancia GenerateSfxDialog.
    scheduled.clear()
    created_args.clear()
    monkeypatch.setattr(cpe, "is_window_alive", lambda w: False)
    dlg_dead = DestroyedDialog()
    execute_palette_command(dlg_dead, "/gerar sfx trovao")
    assert len(scheduled) == 1
    scheduled[0]()
    assert created_args == []


def test_bug019_lexicon_and_preroll_register_undo_and_autosave_once(monkeypatch: pytest.MonkeyPatch) -> None:
    orig_proj = state.project
    orig_undo = list(state.undo_stack)
    orig_redo = list(state.redo_stack)
    try:
        state.project = ProjectModel(id="proj-bug19", title="Bug 19")
        state.project.settings.pronunciation_lexicon = {}
        state.project.settings.continuous_preroll_ms = 0
        state.undo_stack.clear()
        state.redo_stack.clear()

        save_calls = 0

        def _spy_auto_save() -> None:
            nonlocal save_calls
            save_calls += 1

        monkeypatch.setattr(state, "auto_save", _spy_auto_save)

        res_lex = handle_lexicon_or_preroll_command(
            state.project, state.audio_engine, "pronuncia foo=bar", "pronuncia foo=bar", app_state=state
        )
        assert res_lex is not None and res_lex["ok"] is True
        assert state.project.settings.pronunciation_lexicon.get("foo") == "bar"
        assert save_calls == 1

        res_pre = handle_lexicon_or_preroll_command(
            state.project, state.audio_engine, "preroll 1200ms", "preroll 1200ms", app_state=state
        )
        assert res_pre is not None and res_pre["ok"] is True
        assert state.project.settings.continuous_preroll_ms == 1200
        assert save_calls == 2

        bm.api_project_undo()
        assert state.project.settings.continuous_preroll_ms == 0
        assert state.project.settings.pronunciation_lexicon.get("foo") == "bar"

        bm.api_project_undo()
        assert "foo" not in state.project.settings.pronunciation_lexicon
    finally:
        state.project = orig_proj
        state.undo_stack[:] = orig_undo
        state.redo_stack[:] = orig_redo
