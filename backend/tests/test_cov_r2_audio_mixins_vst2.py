# Role: adapter
"""Testes unitários de cobertura R2 para mixins de áudio, política de coro e ponte VST2 nativa."""

from __future__ import annotations

import ctypes
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Optional
import numpy as np
import pytest
import soundfile as sf

from backend.engine import chorus_alignment_policy as cap
from backend.engine import vst2_native_bridge as vst2
from backend.engine.audio import batch_cleanup_mixin as bcm
from backend.engine.audio import chorus_align_mixin as cam
from backend.engine.audio import recording_mixin as rm
from backend.engine.audio import stream_transport_mixin as stm
from backend.engine.audio import word_cut_mixin as wcm
from backend.engine.audio_engine import AudioEngine
from backend.models.project import (
    AcousticEventType,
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


def _write_wav(path: Path, dur_sec: float = 0.6, sr: int = 44100, freq: float = 220.0, channels: int = 2) -> Path:
    n = max(64, int(sr * dur_sec))
    t = np.linspace(0.0, dur_sec, n, endpoint=False, dtype=np.float32)
    sig = (0.3 * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    data = np.column_stack([sig, sig]) if channels == 2 else sig
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), data, sr, subtype="FLOAT")
    return path


def _make_engine(tmp_path: Path, sr: int = 44100) -> AudioEngine:
    eng = AudioEngine(base_dir=tmp_path, sample_rate=sr)
    eng._headless_test_stream_disabled = True
    return eng


def _make_words(prefix: str, start_ms: int, count: int = 3, step_ms: int = 200) -> List[WordToken]:
    return [
        WordToken(
            id=f"{prefix}-w{i}",
            text=f"palavra{i}",
            start_ms=start_ms + i * step_ms,
            end_ms=start_ms + (i + 1) * step_ms - 10,
        )
        for i in range(count)
    ]


def _make_project(lines: Optional[List[DialogueLine]] = None, scenes: Optional[List[Scene]] = None) -> ProjectModel:
    if scenes is None:
        sc = Scene(id="scene-1", title="Cena 1", lines=lines if lines is not None else [])
        scenes = [sc]
    act = Act(id="act-1", title="Ato 1", scenes=scenes)
    from backend.models.project import StemBusConfig
    proj = ProjectModel(
        id="proj-r2",
        title="Teste R2",
        acts=[act],
        stems={
            StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes"),
            StemLayer.AMBIENCE: StemBusConfig(layer=StemLayer.AMBIENCE, name="Ambiência"),
            StemLayer.MUSIC: StemBusConfig(layer=StemLayer.MUSIC, name="Música"),
            StemLayer.SFX: StemBusConfig(layer=StemLayer.SFX, name="Efeitos"),
        },
    )
    if scenes and scenes[0].lines:
        proj.selected_scene_id = scenes[0].id
        proj.selected_line_id = scenes[0].lines[0].id
        if scenes[0].lines[0].words:
            proj.selected_word_id = scenes[0].lines[0].words[0].id
    return proj


# ---------------------------------------------------------------------------
# 1. batch_cleanup_mixin.py
# ---------------------------------------------------------------------------


def test_batch_cleanup_helpers_and_pause_non_primary_ripple(tmp_path: Path) -> None:
    eng = _make_engine(tmp_path)
    wav1 = _write_wav(tmp_path / "assets" / "audio" / "l1_t1.wav", dur_sec=1.2)
    wav2 = _write_wav(tmp_path / "assets" / "audio" / "l1_t2.wav", dur_sec=1.2)
    short_wav = tmp_path / "assets" / "audio" / "tiny.wav"
    sf.write(str(short_wav), np.zeros((16, 2), dtype=np.float32), eng.sr)

    w_main = _make_words("l1", 1000, count=3, step_ms=300)
    t1 = VoiceTrack(
        id="t1", speaker="ANA", audio_file_path=str(wav1), enabled=False, duration_ms=1200,
        words=_make_words("t1", 1000, count=3, step_ms=300),
    )
    t2 = VoiceTrack(
        id="t2", speaker="BIA", audio_file_path=str(wav2), enabled=False, duration_ms=1200,
        words=_make_words("t2", 1000, count=3, step_ms=300),
    )
    line1 = DialogueLine(
        id="l1", speaker="ANA", text="palavra0 palavra1 palavra2", start_ms=1000, end_ms=2200,
        audio_path=str(wav1), words=w_main, voice_tracks=[t1, t2], active_track_id="t1",
        acoustic_markers=[
            AcousticMarker(id="m1", event_type=AcousticEventType.LONG_PAUSE, label="Pausa longa", start_ms=1100, end_ms=1900, peak_db=-45.0),
            AcousticMarker(id="m2", event_type=AcousticEventType.BREATH, label="Respiração", start_ms=1050, end_ms=1250, peak_db=-24.0),
        ],
    )
    line2 = DialogueLine(
        id="l2", speaker="CARLOS", text="depois", start_ms=2500, end_ms=3100,
        audio_path=str(short_wav), words=_make_words("l2", 2500, count=2, step_ms=200),
    )
    line3 = DialogueLine(
        id="l3", speaker="DANI", text="sem track", start_ms=3200, end_ms=3800,
        audio_path=str(wav1), words=_make_words("l3", 3200, count=2, step_ms=200),
    )
    line3.voice_tracks.clear()
    proj = _make_project([line1, line2, line3])

    # _resolve_cleanup_units com todas faixas desabilitadas e sem faixas (fallback ln.audio_path)
    units_disabled = bcm._resolve_cleanup_units(line1)
    assert len(units_disabled) == 1 and units_disabled[0][0] is t1
    units_plain = bcm._resolve_cleanup_units(line3)
    assert units_plain == [(None, str(wav1), True)]

    # _apply_pause_cut_timeline_ripple com is_primary=False retorna sem deslocar linha2
    before_l2 = line2.start_ms
    bcm._apply_pause_cut_timeline_ripple(proj, line1, t2, False, 50, 200)
    assert line2.start_ms == before_l2

    # _synth_clip_gain_fallback gera estéreo finito
    fb = bcm._synth_clip_gain_fallback(line3, eng.sr)
    assert fb.ndim == 2 and fb.shape[1] == 2 and fb.shape[0] > 0

    # Força analyze_semantic_xray vazio para exercer fallback de ln.acoustic_markers (linhas 98-100)
    orig_xray = eng.dsp.analyze_semantic_xray
    eng.dsp.analyze_semantic_xray = lambda *_a, **_kw: []
    try:
        res_pause = eng.batch_cleanup(proj, action="encurtar_pausa", max_pause_ms=300.0)
        assert res_pause["ok"] is True
        assert res_pause["modified_count"] >= 1
        assert line2.start_ms < before_l2

        res_other = eng.batch_cleanup(proj, action="custom_noop")
        assert res_other["ok"] is True
        assert "custom_noop" in res_other["spoken"]
    finally:
        eng.dsp.analyze_semantic_xray = orig_xray


def test_apply_word_selection_clip_gain_branches(tmp_path: Path) -> None:
    eng = _make_engine(tmp_path)
    wav1 = _write_wav(tmp_path / "assets" / "audio" / "cg1.wav", dur_sec=0.8)

    line_no_words = DialogueLine(id="l-nowords", speaker="A", text="", start_ms=0, end_ms=500, words=[])
    w_line = _make_words("lw", 1000, count=3, step_ms=200)
    t_misaligned = VoiceTrack(
        id="t-mis", speaker="A", audio_file_path=str(wav1), enabled=False, duration_ms=800,
        words=_make_words("tm", 500, count=3, step_ms=150),
    )
    t_diff_len = VoiceTrack(
        id="t-diff", speaker="B", audio_file_path="", enabled=True, duration_ms=800,
        words=_make_words("td", 1000, count=1, step_ms=200),
    )
    line_tracks_disabled = DialogueLine(
        id="l-dis", speaker="A", text="a b c", start_ms=1000, end_ms=1800,
        audio_path=str(wav1), words=w_line, voice_tracks=[t_misaligned], active_track_id="t-mis",
    )
    line_diff = DialogueLine(
        id="l-diff", speaker="B", text="a b c", start_ms=2000, end_ms=2800,
        audio_path="", words=_make_words("ld", 2000, count=3, step_ms=200),
        voice_tracks=[t_diff_len], active_track_id="t-diff",
    )
    line_no_tracks = DialogueLine(
        id="l-plain", speaker="C", text="a b c", start_ms=3000, end_ms=3800,
        audio_path="", words=_make_words("lp", 3000, count=3, step_ms=200),
    )
    proj = _make_project([line_no_words, line_tracks_disabled, line_diff, line_no_tracks])

    assert eng.apply_word_selection_clip_gain(proj, "inexistente", "x", "y", 3.0)["ok"] is False
    assert eng.apply_word_selection_clip_gain(proj, "l-nowords", "x", "y", 3.0)["ok"] is False
    assert eng.apply_word_selection_clip_gain(proj, "l-dis", "bad", "lw-w1", 3.0)["ok"] is False

    r_dis = eng.apply_word_selection_clip_gain(proj, "l-dis", "lw-w0", "lw-w1", 4.0)
    assert r_dis["ok"] is True and r_dis["modified_tracks"] == 1

    r_diff = eng.apply_word_selection_clip_gain(proj, "l-diff", "ld-w1", "ld-w2", -3.0)
    assert r_diff["ok"] is True and r_diff["modified_tracks"] == 1

    r_plain = eng.apply_word_selection_clip_gain(proj, "l-plain", "lp-w0", "lp-w2", 2.0)
    assert r_plain["ok"] is True and r_plain["modified_tracks"] == 1
    assert line_no_tracks.audio_path and Path(line_no_tracks.audio_path).exists()


# ---------------------------------------------------------------------------
# 2. chorus_align_mixin.py
# ---------------------------------------------------------------------------


def test_chorus_align_mixin_uncovered_paths(tmp_path: Path) -> None:
    eng = _make_engine(tmp_path)
    wav_a = _write_wav(tmp_path / "assets" / "audio" / "ch_a.wav", dur_sec=1.0, freq=200.0)
    wav_b = _write_wav(tmp_path / "assets" / "audio" / "ch_b.wav", dur_sec=1.1, freq=260.0)
    wav_bad = tmp_path / "assets" / "audio" / "ch_bad.wav"
    wav_bad.write_bytes(b"not-a-wav")

    # Metadado JSON válido e corrompido
    wav_a.with_suffix(".json").write_text(
        '{"words": [{"rel_start_ms": 20, "rel_end_ms": 220}, {"rel_start_ms": 300, "rel_end_ms": 520}, {"rel_start_ms": 600, "rel_end_ms": 880}]}',
        encoding="utf-8",
    )
    wav_b.with_suffix(".json").write_text("{corrupted-json", encoding="utf-8")

    # _shift_words_to_base com deslocamento > 1200ms
    shifted = cam._shift_words_to_base(_make_words("sh", 5000, count=2, step_ms=150), 1000, 50)
    assert shifted[0].start_ms == 1050

    # Métodos utilitários diretos do mixin
    sig_a = eng._load_wav_cached(str(wav_a))
    assert sig_a is not None
    assert eng._find_quiet_zero_crossing(sig_a, 100.0, 400.0) >= 0
    assert eng._detect_segment_acoustic_onset_samp(sig_a, 1000) >= 0
    assert eng._calibrate_track_words_from_cache_and_audio(str(wav_a), sig_a, [], 1000) == []
    cal_ok = eng._calibrate_track_words_from_cache_and_audio(str(wav_a), sig_a, _make_words("ca", 1000, 3, 250), 1000)
    assert len(cal_ok) == 3
    cal_corrupt = eng._calibrate_track_words_from_cache_and_audio(str(wav_b), sig_a, _make_words("cb", 1000, 3, 250), 1000)
    assert len(cal_corrupt) == 3
    assert isinstance(eng._has_clear_acoustic_valley_across_tracks([sig_a, sig_a], [cal_ok, cal_corrupt], 1000, 1), bool)

    # Validações de erro em align_multi_track_chorus
    w_line = _make_words("cw", 1000, count=3, step_ms=280)
    t_one = VoiceTrack(id="t1", speaker="A", audio_file_path=str(wav_a), enabled=True, duration_ms=1000, words=_make_words("t1", 1000, 3, 280))
    t_two = VoiceTrack(id="t2", speaker="B", audio_file_path=str(wav_b), enabled=True, duration_ms=1100, words=_make_words("t2", 1000, 3, 300))
    t_bad = VoiceTrack(id="tb", speaker="C", audio_file_path=str(wav_bad), enabled=True, duration_ms=500, words=_make_words("tb", 1000, 3, 200))

    line_one_trk = DialogueLine(id="l-one", speaker="A", text="a b c", start_ms=0, end_ms=1000, words=w_line, voice_tracks=[t_one])
    line_no_words = DialogueLine(id="l-nw", speaker="A", text="", start_ms=0, end_ms=1000, words=[], voice_tracks=[t_one, t_two])
    line_bad_audio = DialogueLine(id="l-bad", speaker="A", text="a b c", start_ms=1000, end_ms=2000, words=_make_words("lb", 1000, 3, 250), voice_tracks=[t_one, t_bad])
    line_ok = DialogueLine(
        id="l-ok", speaker="CORO", text="palavra0 palavra1 palavra2", start_ms=1000, end_ms=2100,
        audio_path=str(wav_a), words=_make_words("ok", 1000, 3, 280),
        voice_tracks=[t_one.model_copy(deep=True), t_two.model_copy(deep=True)], active_track_id="t1",
    )
    proj = _make_project([line_one_trk, line_no_words, line_bad_audio, line_ok])

    assert eng.align_multi_track_chorus(proj, "nao-existe")["ok"] is False
    assert eng.align_multi_track_chorus(proj, "l-one")["ok"] is False
    res_nw = eng.align_multi_track_chorus(proj, "l-nw")
    assert "ok" in res_nw
    assert eng.align_multi_track_chorus(proj, "l-bad", technique="PHRASES")["ok"] is False

    # Seleção parcial + selection_start/end + auto_play=True
    proj.selection_start_ms, proj.selection_end_ms = 1000, 1550
    res_sel = eng.align_multi_track_chorus(
        proj, "l-ok", technique="PHRASES",
        start_word_id=line_ok.words[0].id, end_word_id=line_ok.words[1].id, auto_play=True,
    )
    assert res_sel["ok"] is True and res_sel["scope"] == "SELECTION"
    assert proj.selection_start_ms is not None and proj.selection_end_ms is not None

    # Restauração ORIGINAL com auto_play=True (linha 125)
    res_orig = eng.align_multi_track_chorus(proj, "l-ok", technique="ORIGINAL", auto_play=True)
    assert res_orig["ok"] is True and res_orig["technique"] == "ORIGINAL"


# ---------------------------------------------------------------------------
# 3. import_mixin.py
# ---------------------------------------------------------------------------


def test_import_mixin_new_line_scene_resolution_resample_and_layer_ripple(tmp_path: Path) -> None:
    eng = _make_engine(tmp_path, sr=44100)
    # SR primo (22051) força gcd pequeno -> max(up, down) > 2048 -> Fraction.limit_denominator
    src_weird_sr = _write_wav(tmp_path / "ext_weird.wav", dur_sec=0.4, sr=22051, channels=1)
    src_long = _write_wav(tmp_path / "ext_long.wav", dur_sec=1.5, sr=44100, channels=2)

    class _FakeWhisper:
        def transcribe_or_align_audio(self, **kwargs: Any) -> Any:
            s0 = int(kwargs.get("start_ms", 0))
            return SimpleNamespace(
                text="texto transcrito",
                words=[
                    WordToken(id="w-tr-1", text="texto", start_ms=s0, end_ms=s0 + 180),
                    WordToken(id="w-tr-2", text="transcrito", start_ms=s0 + 200, end_ms=s0 + 380),
                ],
            )

    # Sem cenas -> erro (linhas 42-43, 89)
    empty_proj = ProjectModel(id="p-empty", title="Vazio", acts=[])
    r_no_scene = eng.import_audio_file(empty_proj, _FakeWhisper(), str(src_weird_sr))
    assert r_no_scene["ok"] is False

    # Cena existente sem selected_line_id -> cria nova linha na cena alvo e transcreve texto
    sc1 = Scene(id="sc-1", title="C1", lines=[])
    sc2 = Scene(id="sc-2", title="C2", lines=[])
    proj = _make_project(scenes=[sc1, sc2])
    proj.selected_line_id = None

    r_new_sc2 = eng.import_audio_file(proj, _FakeWhisper(), str(src_weird_sr), scene_id="sc-2", speaker="NARRADOR")
    assert r_new_sc2["ok"] is True
    assert len(sc2.lines) == 1
    assert sc2.lines[0].text == "texto transcrito"

    # Fallback para primeira cena quando scene_id não é fornecido
    r_fallback_sc1 = eng.import_audio_file(proj, _FakeWhisper(), str(src_weird_sr))
    assert r_fallback_sc1["ok"] is True and len(sc1.lines) == 1

    # Importação como camada (as_layer=True) maior que a duração atual da linha -> dispara ripple (linhas 139-140)
    l_after = DialogueLine(id="l-after", speaker="OUTRO", text="oi", start_ms=900, end_ms=1300, words=_make_words("la", 900, 1))
    sc1.lines.append(l_after)
    before_after_start = l_after.start_ms
    r_layer = eng.import_audio_file(proj, _FakeWhisper(), str(src_long), line_id=sc1.lines[0].id, as_layer=True)
    assert r_layer["ok"] is True and r_layer["as_layer"] is True
    assert l_after.start_ms > before_after_start


# ---------------------------------------------------------------------------
# 4. playback_story_mixin.py
# ---------------------------------------------------------------------------


def test_playback_story_mixin_multitrack_slice_and_stem_controls(tmp_path: Path) -> None:
    eng = _make_engine(tmp_path)
    wav1 = _write_wav(tmp_path / "assets" / "audio" / "pb1.wav", dur_sec=1.0, freq=220.0)
    wav2 = _write_wav(tmp_path / "assets" / "audio" / "pb2.wav", dur_sec=1.0, freq=330.0)

    w_line = _make_words("pw", 1000, count=3, step_ms=250)
    # Track 1 com palavras desalinhadas (< t_base) -> cobre linhas 34-43
    t1 = VoiceTrack(
        id="pt1", speaker="A", audio_file_path=str(wav1), enabled=True, duration_ms=1000,
        words=_make_words("pt1w", 200, count=3, step_ms=250),
    )
    # Track 2 sem lista de palavras compatível -> cobre linhas 44-47
    t2 = VoiceTrack(
        id="pt2", speaker="B", audio_file_path=str(wav2), enabled=True, duration_ms=1000,
        words=[],
    )
    line_multi = DialogueLine(
        id="l-multi", speaker="CORO", text="palavra0 palavra1 palavra2", start_ms=1000, end_ms=2000,
        audio_path=str(wav1), words=w_line, voice_tracks=[t1, t2], active_track_id="pt1",
    )
    line_plain = DialogueLine(
        id="l-plain", speaker="SOLO", text="palavra0", start_ms=2500, end_ms=3300,
        audio_path=str(wav1), words=_make_words("plw", 2500, count=2, step_ms=250),
    )
    proj = _make_project([line_multi, line_plain])

    # Multi-track com word_id + duration_ms (linhas 31-47, 64-70, 137)
    r_slice_dur = eng.play_story_from_cursor(proj, mode="LINE_ONLY", line_id="l-multi", word_id=w_line[1].id, duration_ms=300)
    assert r_slice_dur["ok"] is True and r_slice_dur["no_audio_generated"] is False

    # Multi-track sem word_id (usa cursor_ms -> sel_start_idx por proximidade) e sem duration_ms (linhas 43, 47, 67)
    r_slice_open = eng.play_story_from_cursor(proj, cursor_ms=1260, mode="LINE_ONLY", line_id="l-multi")
    assert r_slice_open["ok"] is True

    # Linha sem voice_tracks com audio_path direto (linhas 90-93) + VOICES gain/pan (linha 134)
    proj.stems[StemLayer.VOICES].gain_db = -3.0
    proj.stems[StemLayer.VOICES].pan = 0.2
    r_plain_gain = eng.play_story_from_cursor(proj, mode="LINE_ONLY", line_id="l-plain")
    assert r_plain_gain["ok"] is True

    # VOICES muted (linha 132)
    proj.stems[StemLayer.VOICES].muted = True
    r_muted = eng.play_story_from_cursor(proj, mode="LINE_ONLY", line_id="l-plain")
    assert r_muted["ok"] is True

    # Outro stem em solo (voice_silenced_by_solo -> linha 147)
    proj.stems[StemLayer.VOICES].muted = False
    proj.stems[StemLayer.VOICES].solo = False
    proj.stems[StemLayer.SFX].solo = True
    r_solo = eng.play_story_from_cursor(proj, mode="LINE_ONLY", line_id="l-plain")
    assert r_solo["ok"] is True


# ---------------------------------------------------------------------------
# 5. recording_mixin.py
# ---------------------------------------------------------------------------


def test_recording_mixin_normalize_input_stream_and_ripple(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    eng = _make_engine(tmp_path)

    # _normalize_captured_frames 1D, (N,1) e (N,2) (linhas 20, 22)
    f1 = np.ones(16, dtype=np.float32) * 0.1
    f2 = np.ones((16, 1), dtype=np.float32) * 0.2
    f3 = np.ones((16, 2), dtype=np.float32) * 0.3
    norm = rm._normalize_captured_frames([f1, f2, f3])
    assert norm.shape == (48, 2)

    # Projeto sem falas -> start_recording falha (linha 76)
    empty_proj = _make_project(lines=[])
    assert eng.start_recording(empty_proj)["ok"] is False

    # Fake sounddevice InputStream bem-sucedido e com erro no close/stop + callback real (linhas 94-109, 140-144, 209)
    created_streams: List[Any] = []

    class _FakeInputStream:
        def __init__(self, **kwargs: Any) -> None:
            self.callback = kwargs["callback"]
            self.fail_on_stop = False
            created_streams.append(self)

        def start(self) -> None:
            self.started = True

        def stop(self) -> None:
            if self.fail_on_stop:
                raise RuntimeError("stop-err")

        def close(self) -> None:
            pass

    class _FakeSD:
        InputStream = _FakeInputStream

    monkeypatch.setattr(rm, "has_sounddevice", lambda: True)
    monkeypatch.setattr(rm, "get_sounddevice", lambda: _FakeSD)
    monkeypatch.setattr(eng, "query_audio_devices", lambda: {"default_input": 0})
    monkeypatch.setattr(eng, "_play_buffer_nonblocking", lambda *_a, **_kw: None)
    monkeypatch.setattr(eng, "_init_persistent_stream", lambda *_a, **_kw: None)
    eng._headless_test_stream_disabled = False

    l1 = DialogueLine(id="r1", speaker="ANA", text="ola", start_ms=0, end_ms=300, words=_make_words("rw", 0, 1))
    l2 = DialogueLine(id="r2", speaker="BIA", text="oi", start_ms=500, end_ms=900, words=_make_words("rw2", 500, 1))
    proj = _make_project([l1, l2])

    class _FakeWhisper:
        def transcribe_or_align_audio(self, **kwargs: Any) -> Any:
            s0 = int(kwargs.get("start_ms", 0))
            return SimpleNamespace(text="ola", words=[WordToken(id="rw-new", text="ola", start_ms=s0, end_ms=s0 + 200)])

    r_start = eng.start_recording(proj, line_id="r1")
    assert r_start["ok"] is True and len(created_streams) == 1
    created_streams[0].callback(np.ones((64, 1), dtype=np.float32) * 0.15, 64, None, None)
    created_streams[0].fail_on_stop = True

    # Adiciona 1 segundo de frames capturados para disparar ripple (rec_dur_ms > current_dur_ms -> linha 209)
    eng._recording_frames.append(np.ones((eng.sr, 1), dtype=np.float32) * 0.1)
    before_l2 = l2.start_ms
    r_stop = eng.stop_recording(proj, _FakeWhisper(), as_layer=False)
    assert r_stop["ok"] is True
    assert l2.start_ms > before_l2

    # Erro na criação do InputStream (linhas 107-109)
    class _BoomSD:
        @staticmethod
        def InputStream(**_kwargs: Any) -> Any:
            raise RuntimeError("no-mic")

    monkeypatch.setattr(rm, "get_sounddevice", lambda: _BoomSD)
    r_start2 = eng.start_recording(proj, line_id="r1")
    assert r_start2["ok"] is True and eng._recording_stream is None
    eng.stop_recording(proj, _FakeWhisper())


# ---------------------------------------------------------------------------
# 6. stream_transport_mixin.py
# ---------------------------------------------------------------------------


def test_stream_transport_mixin_callbacks_and_device_edge_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    eng = _make_engine(tmp_path)

    # _query_device_default_sr sem sounddevice (linha 19) e com exceção (linhas 25-27)
    monkeypatch.setattr(stm, "has_sounddevice", lambda: False)
    assert eng._query_device_default_sr(None) is None

    class _ErrSD:
        default = SimpleNamespace(device=(0, 2))

        @staticmethod
        def query_devices(*_a: Any, **_kw: Any) -> Any:
            raise RuntimeError("dev-err")

        @staticmethod
        def OutputStream(**_kw: Any) -> Any:
            raise RuntimeError("out-err")

    monkeypatch.setattr(stm, "has_sounddevice", lambda: True)
    monkeypatch.setattr(stm, "get_sounddevice", lambda: _ErrSD)
    assert eng._query_device_default_sr(0) is None

    # _open_output_stream quando todos candidatos falham (linha 87)
    assert eng._open_output_stream(_ErrSD, 0, [44100, 48000], eng._main_stream_callback) == (None, None)

    # _close_stream_attrs com erro no stop (linhas 35-36)
    class _BadStream:
        def stop(self) -> None:
            raise RuntimeError("bad-stop")

        def close(self) -> None:
            pass

    eng._stream = _BadStream()
    eng._close_stream_attrs(("_stream",))
    assert eng._stream is None

    # _monitor_stream_callback com buffer vazio (linha 66)
    out = np.ones((16, 2), dtype=np.float32)
    eng._monitor_buffer = None
    eng._monitor_stream_callback(out, 16, None, None)
    assert float(np.max(np.abs(out))) == 0.0

    # _main_stream_callback: esgota buffer, avança fila com next_start_ms=None (linha 135) e depois zera resto (linhas 59, 137)
    eng._pb_loop = False
    eng._pb_stream_gen = 1
    eng._pb_buffer = np.ones((4, 2), dtype=np.float32) * 0.25
    eng._pb_pos = 0
    eng._pb_played_samples = 0
    eng._pb_queue.clear()
    eng._pb_queue.append((np.ones((4, 2), dtype=np.float32) * 0.5, None))
    out_main = np.ones((12, 2), dtype=np.float32)
    eng._main_stream_callback(out_main, 12, None, None)
    assert np.allclose(out_main[:4], 0.25)
    assert np.allclose(out_main[4:8], 0.5)
    assert np.allclose(out_main[8:], 0.0)
    assert eng._pb_buffer is None

    # _main_stream_callback quando _pb_buffer se torna None dentro do loop (linha 54)
    eng._pb_buffer = np.zeros((0, 2), dtype=np.float32)
    eng._pb_pos = 0
    eng._pb_queue.clear()
    orig_adv = eng._advance_playback_queue_unlocked

    def _adv_clear_and_true(_cur_len: int) -> bool:
        eng._pb_buffer = None
        return True

    eng._advance_playback_queue_unlocked = _adv_clear_and_true  # type: ignore[method-assign]
    try:
        out_null = np.ones((8, 2), dtype=np.float32)
        eng._main_stream_callback(out_null, 8, None, None)
        assert float(np.max(np.abs(out_null))) == 0.0
    finally:
        eng._advance_playback_queue_unlocked = orig_adv  # type: ignore[method-assign]

    # enqueue_playback_chunk falha quando gen ativa mas _pb_buffer is None (linha 158)
    gen_id = 777
    monkeypatch.setattr(eng._streamer, "is_active", lambda g: g == gen_id)
    eng._pb_stream_gen = gen_id
    eng._pb_buffer = None
    assert eng.enqueue_playback_chunk(gen_id, np.ones((16, 2), dtype=np.float32)) is False

    # _route_and_play_playback_buffer e _play_buffer_nonblocking com buffers vazios (linhas 214, 225)
    proj = _make_project([])
    eng._route_and_play_playback_buffer(np.zeros((0, 2), dtype=np.float32), proj, 0, 0)
    eng._play_buffer_nonblocking(np.zeros((0, 2), dtype=np.float32))

    # Mudança de default output device dispara _init_persistent_stream (linha 232)
    called_init = {"n": 0}
    monkeypatch.setattr(eng, "_init_persistent_stream", lambda: called_init.__setitem__("n", called_init["n"] + 1))
    eng._headless_test_stream_disabled = False
    eng.main_output_device_id = None
    eng._opened_default_out_dev = 1
    eng._stream = SimpleNamespace(active=True)
    eng._play_buffer_nonblocking(np.ones((32, 2), dtype=np.float32) * 0.1)
    assert called_init["n"] >= 1


# ---------------------------------------------------------------------------
# 7. wav_cache_mixin.py
# ---------------------------------------------------------------------------


def test_wav_cache_mixin_mirror_fallback_readonly_and_invalidate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    eng = _make_engine(tmp_path)

    # _resolve_existing_audio_path vazio e hit direto no RAM cache (linhas 26, 28)
    assert eng._resolve_existing_audio_path("") is None
    eng._wav_ram_cache["mem-key"] = np.zeros((16, 2), dtype=np.float32)
    assert eng._resolve_existing_audio_path("mem-key") == "mem-key"

    # Espelho em elevenlabs_cache/takes quando copy2 falha -> usa mirror (linhas 38-40)
    mirror_wav = _write_wav(tmp_path / "assets" / "elevenlabs_cache" / "takes" / "lost.wav", dur_sec=0.1)
    missing_rel = "assets/audio/lost.wav"
    monkeypatch.setattr("backend.engine.audio.wav_cache_mixin.shutil.copy2", lambda *_a, **_kw: (_ for _ in ()).throw(OSError("denied")))
    resolved = eng._resolve_existing_audio_path(missing_rel)
    assert resolved == str(mirror_wav.resolve())

    # _load_wav_readonly vazio e inexistente (linhas 62, 68)
    assert eng._load_wav_readonly("") is None
    assert eng._load_wav_readonly("assets/audio/does_not_exist.wav") is None

    # _invalidate_wav_cache vazio, relativo, absoluto e erro no resolve (linhas 80-91)
    eng._invalidate_wav_cache(None)
    eng._invalidate_wav_cache("")
    rel_wav = _write_wav(tmp_path / "assets" / "audio" / "inv.wav", dur_sec=0.1)
    assert eng._load_wav_cached("assets/audio/inv.wav") is not None
    eng._invalidate_wav_cache("assets/audio/inv.wav")
    assert str(rel_wav.resolve()) not in eng._wav_ram_cache

    eng._wav_ram_cache["bad-key"] = np.zeros((8, 2), dtype=np.float32)
    monkeypatch.setattr(Path, "resolve", lambda _self: (_ for _ in ()).throw(OSError("resolve-fail")))
    eng._invalidate_wav_cache("bad-key")
    assert "bad-key" not in eng._wav_ram_cache


# ---------------------------------------------------------------------------
# 8. word_cut_mixin.py
# ---------------------------------------------------------------------------


def test_word_cut_mixin_uncovered_branches(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    eng = _make_engine(tmp_path)

    # _fallback_line_tone (linha 36)
    dummy_ln = DialogueLine(id="d", speaker="A", text="oi", start_ms=0, end_ms=400, words=[])
    assert wcm._fallback_line_tone(dummy_ln, eng.sr).shape[1] == 2

    # _resolve_cut_target: seleção fora das linhas mas com selected_line_id (linhas 22-24) e sem nenhuma linha (linha 26)
    l_far = DialogueLine(id="l-far", speaker="A", text="oi", start_ms=100, end_ms=500, words=_make_words("lf", 100, 2))
    proj_sel = _make_project([l_far])
    proj_sel.selection_start_ms, proj_sel.selection_end_ms = 5000, 5500
    hits, *_ = wcm._resolve_cut_target(eng, proj_sel, None)
    assert hits and hits[0][1].id == "l-far"

    proj_sel.selected_line_id = "nao-existe"
    hits_none, *_, err_msg = wcm._resolve_cut_target(eng, proj_sel, None)
    assert hits_none is None and "Nenhuma fala" in err_msg

    # _update_tokens_for_cut wrapper (linha 81)
    kept = eng._update_tokens_for_cut(_make_words("ut", 0, 2, 200), 0, 190, 190, 0, 210)
    assert len(kept) == 1

    # _write_cut_take com exceção em sf.write deve propagar o erro sem envenenar o cache em RAM
    orig_sf_write = wcm.sf.write
    monkeypatch.setattr(wcm.sf, "write", lambda *_a, **_kw: (_ for _ in ()).throw(OSError("disk-full")))
    with pytest.raises(OSError, match="disk-full"):
        eng._write_cut_take(tmp_path / "fail.wav", np.zeros((32, 2), dtype=np.float32))
    assert str(tmp_path / "fail.wav") not in eng._wav_ram_cache
    monkeypatch.setattr(wcm.sf, "write", orig_sf_write)

    # delete_word_or_selection_with_ripple:
    # Caso A: linha sem voice_tracks (linhas 168-179) + end_anchor_word_id em scene_events (linha 52)
    wav_plain = _write_wav(tmp_path / "assets" / "audio" / "cut_plain.wav", dur_sec=0.8)
    w_plain = _make_words("cp", 0, count=3, step_ms=250)
    l_plain = DialogueLine(id="l-plain", speaker="A", text="palavra0 palavra1 palavra2", start_ms=0, end_ms=800, audio_path=str(wav_plain), words=w_plain)
    ev = AnchoredEvent(
        id="ev-1", name="Fundo", layer=StemLayer.AMBIENCE, asset_path=str(wav_plain),
        anchor_word_id=w_plain[0].id, end_anchor_word_id=w_plain[1].id,
    )
    sc_plain = Scene(id="sc-p", title="P", lines=[l_plain], scene_events=[ev])
    proj_plain = _make_project(scenes=[sc_plain])
    res_plain = eng.delete_word_or_selection_with_ripple(proj_plain, word_id=w_plain[1].id)
    assert res_plain["ok"] is True
    assert ev.end_anchor_word_id != w_plain[1].id

    # Caso B: 2 linhas em seleção onde a 2ª tem track desabilitada e curta (linhas 114, 154, 160)
    wav_short = _write_wav(tmp_path / "assets" / "audio" / "cut_short.wav", dur_sec=0.1)
    l_a = DialogueLine(id="la", speaker="A", text="p0 p1", start_ms=0, end_ms=600, audio_path=str(wav_plain), words=_make_words("la", 0, 2, 250))
    t_dis = VoiceTrack(id="td", speaker="B", audio_file_path=str(wav_short), enabled=False, duration_ms=100, words=_make_words("tb", 700, 2, 250))
    l_b = DialogueLine(id="lb", speaker="B", text="q0 q1", start_ms=700, end_ms=1300, audio_path=str(wav_short), words=_make_words("lb", 700, 2, 250), voice_tracks=[t_dis], active_track_id="td")
    proj_multi = _make_project([l_a, l_b])
    proj_multi.selection_start_ms, proj_multi.selection_end_ms = 200, 1200
    res_multi = eng.delete_word_or_selection_with_ripple(proj_multi)
    assert res_multi["ok"] is True

    # Caso C: seleção fora de l_b via fallback selected_line_id para acionar loc_e <= loc_s (linha 154)
    proj_oob = _make_project([l_b])
    proj_oob.selected_line_id = "lb"
    proj_oob.selection_start_ms, proj_oob.selection_end_ms = 5000, 5200
    res_oob = eng.delete_word_or_selection_with_ripple(proj_oob)
    assert res_oob["ok"] is True

    # Caso D: _resolve_cut_target retornando linha None (linha 140)
    monkeypatch.setattr(wcm, "_resolve_cut_target", lambda *_a, **_kw: ([(None, None)], 0, 100, None, False, "", ""))
    assert eng.delete_word_or_selection_with_ripple(proj_plain)["ok"] is False


# ---------------------------------------------------------------------------
# 9. chorus_alignment_policy.py
# ---------------------------------------------------------------------------


def test_chorus_alignment_policy_edge_cases() -> None:
    sr = 16000
    # _to_mono_finite 1D (linha 14)
    m1 = cap._to_mono_finite(np.array([0.1, np.nan, np.inf, -np.inf], dtype=np.float32))
    assert m1.ndim == 1 and np.all(np.isfinite(m1))

    # _nearest_zero_crossing com n < 2 (linha 20) e seg.size < 2 (linha 26)
    assert cap._nearest_zero_crossing(np.array([0.5], dtype=np.float32), 0, 5) == 0
    assert cap._nearest_zero_crossing(np.array([0.5, 0.4, 0.3], dtype=np.float32), 1, 1) in (0, 1, 2)

    # find_phrase_valley_cut_sample: sinal curto/sr<=0 (linha 45)
    assert cap.find_phrase_valley_cut_sample(np.zeros((2, 2), dtype=np.float32), sr, 0, 100, 150, 300) == 0
    assert cap.find_phrase_valley_cut_sample(np.zeros((1000, 2), dtype=np.float32), 0, 0, 100, 150, 300) == 0

    # limit_next_ms <= retreat_ms + 25 e limit_next_ms <= retreat_ms (linhas 62-67) + sub curto (linha 74)
    sig_short = np.ones((int(sr * 0.5), 2), dtype=np.float32) * 0.2
    idx_col = cap.find_phrase_valley_cut_sample(sig_short, sr, 200.0, 200.0, 190.0, 195.0)
    assert 0 <= idx_col < sig_short.shape[0]

    # Janela curta demais (sub.shape[0] <= win * 2 -> linha 74)
    idx_tiny_win = cap.find_phrase_valley_cut_sample(sig_short, sr, 495.0, 498.0, 499.0, 500.0)
    assert 0 <= idx_tiny_win < sig_short.shape[0]

    # quiet_idxs vazio (RMS alto constante -> linha 90)
    t = np.linspace(0.0, 1.0, sr, endpoint=False, dtype=np.float32)
    loud = np.column_stack([0.8 * np.sin(2 * np.pi * 440.0 * t), 0.8 * np.sin(2 * np.pi * 440.0 * t)]).astype(np.float32)
    idx_loud = cap.find_phrase_valley_cut_sample(loud, sr, 100.0, 300.0, 500.0, 800.0)
    assert 0 <= idx_loud < sr

    # _wsola_piecewise_stereo: n_in/n_out curto (linha 108), quase idêntico (linha 111), n_in <= win_size+16 (linha 117)
    tiny_sig = np.zeros((100, 2), dtype=np.float32)
    assert cap._wsola_piecewise_stereo(tiny_sig, sr, [0, 100], [0, 100]).shape == (100, 2)

    mid_sig = np.ones((2000, 2), dtype=np.float32) * 0.1
    assert cap._wsola_piecewise_stereo(mid_sig, sr, [0, 2000], [0, 2005]).shape == (2000, 2)

    # sr=2000 -> int(sr*0.055)=110, win_size=128 -> n_in=130 passa linha 107 mas cai em n_in <= win_size+16 (linha 117)
    border_sig = np.ones((130, 2), dtype=np.float32) * 0.1
    assert cap._wsola_piecewise_stereo(border_sig, 2000, [0, 130], [0, 180]).shape == (130, 2)

    # wsola_time_scale_stereo com entrada vazia (linha 186)
    empty = np.zeros((0, 2), dtype=np.float32)
    assert cap.wsola_time_scale_stereo(empty, sr, 1000).shape == (0, 2)

    # warp_phrase_by_internal_subblocks com argumentos inválidos (linha 208)
    warped_err, pts_err = cap.warp_phrase_by_internal_subblocks(mid_sig, sr, [0], [0])
    assert warped_err.shape == mid_sig.shape and pts_err == [0]


# ---------------------------------------------------------------------------
# 10. vst2_native_bridge.py
# ---------------------------------------------------------------------------


def test_vst2_native_bridge_callbacks_normalization_and_fake_c_abi(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # _write_cstr com ptr None (linha 40)
    assert vst2._write_cstr(None, b"abc") == 0

    # _host_callback opcodes descobertos (linhas 56, 62, 67-69)
    assert vst2._host_callback(None, vst2._AUDIO_MASTER_GET_PROCESS_LEVEL, 0, 0, None, 0.0) == 1
    assert vst2._host_callback(None, vst2._AUDIO_MASTER_GET_LANGUAGE, 0, 0, None, 0.0) == 1
    assert vst2._host_callback(None, vst2._AUDIO_MASTER_GET_VENDOR_VER, 0, 0, None, 0.0) == 1000
    assert vst2._host_callback(None, vst2._AUDIO_MASTER_GET_VENDOR, 0, 0, None, 0.0) == 0
    assert vst2._host_callback(None, vst2._AUDIO_MASTER_GET_PRODUCT, 0, 0, None, 0.0) == 0

    buf_cap = ctypes.create_string_buffer(b"supplyIdle")
    assert vst2._host_callback(None, vst2._AUDIO_MASTER_CAN_DO, 0, 0, ctypes.addressof(buf_cap), 0.0) == 1
    monkeypatch.setattr(vst2.ctypes, "string_at", lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("bad-ptr")))
    assert vst2._host_callback(None, vst2._AUDIO_MASTER_CAN_DO, 0, 0, 1234, 0.0) == 0
    monkeypatch.undo()

    # _normalize_stereo_f32: 1D, 3D, 0-ch, 1-ch, 4-ch (linhas 109, 111, 114, 116, 119)
    assert vst2._normalize_stereo_f32(np.ones(8, dtype=np.float32)).shape == (8, 2)
    assert vst2._normalize_stereo_f32(np.ones((4, 2, 2), dtype=np.float32)).shape == (4, 2)
    assert vst2._normalize_stereo_f32(np.zeros((5, 0), dtype=np.float32)).shape == (5, 2)
    assert vst2._normalize_stereo_f32(np.ones((6, 1), dtype=np.float32)).shape == (6, 2)
    assert vst2._normalize_stereo_f32(np.ones((6, 4), dtype=np.float32)).shape == (6, 2)

    bridge = vst2.Vst2NativeBridge(sample_rate=44100, block_size=256)
    fake_dll = tmp_path / "fake.dll"
    fake_dll.write_bytes(b"MZ")
    audio = np.ones((300, 2), dtype=np.float32) * 0.2

    # Entrada vazia / DLL inexistente (linha 158)
    assert bridge.process_dll(tmp_path / "missing.dll", audio) is None
    assert bridge.process_dll(fake_dll, np.zeros((0, 2), dtype=np.float32)) is None

    # _get_dll falha no ctypes.CDLL -> blacklist (linhas 143, 147-150)
    monkeypatch.setattr(vst2.ctypes, "CDLL", lambda _p: (_ for _ in ()).throw(OSError("bad-dll")))
    assert bridge.process_dll(fake_dll, audio) is None
    assert bridge.is_blacklisted(fake_dll) is True
    assert bridge._get_dll(fake_dll) is None

    # DLL sem entry_addr (linhas 164-165)
    dll_no_entry = tmp_path / "no_entry.dll"
    dll_no_entry.write_bytes(b"MZ")
    bridge._loaded_dlls[str(dll_no_entry.resolve())] = SimpleNamespace()  # type: ignore[assignment]
    assert bridge.process_dll(dll_no_entry, audio) is None
    assert bridge.is_blacklisted(dll_no_entry) is True

    # entry_ptr == 0 (linhas 175-176)
    dll_null_ptr = tmp_path / "null_ptr.dll"
    dll_null_ptr.write_bytes(b"MZ")
    bridge._loaded_dlls[str(dll_null_ptr.resolve())] = SimpleNamespace(VSTPluginMain=ctypes.c_void_p(0))  # type: ignore[assignment]
    assert bridge.process_dll(dll_null_ptr, audio) is None
    assert bridge.is_blacklisted(dll_null_ptr) is True

    # Monta callbacks C ABI reais com ctypes para testar magic inválido, io=0, mono+PDC e exceção no processamento
    ae_state: dict[str, Any] = {"boom": False}

    def _fake_disp(_eff: Any, _op: int, _idx: int, _val: int, _ptr: Any, _opt: float) -> int:
        if ae_state["boom"] and _op == vst2._EFF_SET_SAMPLE_RATE:
            raise RuntimeError("disp-boom")
        return 0

    def _fake_set_param(_eff: Any, _idx: int, _val: float) -> None:
        return None

    def _fake_proc(_eff: Any, in_ptrs: Any, out_ptrs: Any, frames: int) -> None:
        for i in range(frames):
            out_ptrs[0][i] = in_ptrs[0][i] * 0.5

    cb_disp = vst2._DispatcherProc(_fake_disp)
    cb_set = vst2._SetParamProc(_fake_set_param)
    cb_proc = vst2._ProcessReplacingProc(_fake_proc)

    entry_registry: Dict[int, Any] = {}

    def _make_entry(ae_obj: vst2._AEffect) -> Any:
        token = len(entry_registry) + 1001
        entry_registry[token] = lambda _host_cb: ctypes.pointer(ae_obj)
        return ctypes.c_void_p(token)

    monkeypatch.setattr(vst2, "_VstEntryProc", lambda ptr_int: entry_registry[int(ptr_int)])

    # 1) Magic inválido -> blacklist (linhas 184-185)
    ae_bad_magic = vst2._AEffect(magic=0x1234, dispatcher=ctypes.cast(cb_disp, ctypes.c_void_p).value, processReplacing=ctypes.cast(cb_proc, ctypes.c_void_p).value, numInputs=2, numOutputs=2)
    entry_bad_magic = _make_entry(ae_bad_magic)
    dll_bad_magic = tmp_path / "bad_magic.dll"
    dll_bad_magic.write_bytes(b"MZ")
    bridge._loaded_dlls[str(dll_bad_magic.resolve())] = SimpleNamespace(VSTPluginMain=entry_bad_magic)  # type: ignore[assignment]
    assert bridge.process_dll(dll_bad_magic, audio) is None
    assert bridge.is_blacklisted(dll_bad_magic) is True

    # 2) numInputs == 0 -> retorna None sem blacklist (linha 188)
    ae_zero_io = vst2._AEffect(magic=vst2._VST_MAGIC, dispatcher=ctypes.cast(cb_disp, ctypes.c_void_p).value, processReplacing=ctypes.cast(cb_proc, ctypes.c_void_p).value, numInputs=0, numOutputs=2)
    entry_zero_io = _make_entry(ae_zero_io)
    dll_zero_io = tmp_path / "zero_io.dll"
    dll_zero_io.write_bytes(b"MZ")
    bridge._loaded_dlls[str(dll_zero_io.resolve())] = SimpleNamespace(VSTPluginMain=entry_zero_io)  # type: ignore[assignment]
    assert bridge.process_dll(dll_zero_io, audio) is None

    # 3) Mono (1 in, 1 out) + initialDelay (PDC) + setParameter
    ae_mono = vst2._AEffect(
        magic=vst2._VST_MAGIC,
        dispatcher=ctypes.cast(cb_disp, ctypes.c_void_p).value,
        setParameter=ctypes.cast(cb_set, ctypes.c_void_p).value,
        processReplacing=ctypes.cast(cb_proc, ctypes.c_void_p).value,
        numParams=2, numInputs=1, numOutputs=1, initialDelay=16,
    )
    entry_mono = _make_entry(ae_mono)
    dll_mono = tmp_path / "mono.dll"
    dll_mono.write_bytes(b"MZ")
    bridge._loaded_dlls[str(dll_mono.resolve())] = SimpleNamespace(VSTPluginMain=entry_mono)  # type: ignore[assignment]
    out_mono = bridge.process_dll(dll_mono, audio, normalized_params=[0.5, 1.5])
    assert out_mono is not None and out_mono.shape == audio.shape
    assert np.allclose(out_mono[:-16], 0.1, atol=1e-4)

    # 4) Exceção durante o processamento -> blacklist (linhas 232-235)
    dll_boom = tmp_path / "boom.dll"
    dll_boom.write_bytes(b"MZ")
    bridge._loaded_dlls[str(dll_boom.resolve())] = SimpleNamespace(VSTPluginMain=entry_mono)  # type: ignore[assignment]
    monkeypatch.setattr(vst2, "_DispatcherProc", lambda _addr: (_ for _ in ()).throw(RuntimeError("abi-fail")))
    assert bridge.process_dll(dll_boom, audio) is None
    assert bridge.is_blacklisted(dll_boom) is True
