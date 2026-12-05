"""Testes TDD (Wave 4 — Grupo A) para motor de áudio, gravação lock-free, corte/ripple, streaming, VST2 e exportação."""

from __future__ import annotations

import ctypes
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List
import numpy as np
import pytest
import soundfile as sf

from backend.engine import vst2_native_bridge as bridge_mod
from backend.engine.audio import recording_mixin as rec_mod
from backend.engine.audio_engine import AudioEngine
from backend.engine.export_service import ExportDelivery, ExportFormat, ExportScope, ExportService
from backend.engine.playback_streamer import PlaybackWindowStreamer
from backend.engine.vst2_native_bridge import Vst2NativeBridge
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


def _make_simple_project(
    line_id: str = "line-1",
    words: List[WordToken] | None = None,
    audio_path: str | None = None,
) -> ProjectModel:
    w_list = words or [
        WordToken(id="w1", text="Ola", start_ms=0, end_ms=250),
        WordToken(id="w2", text="mundo", start_ms=250, end_ms=500),
    ]
    line = DialogueLine(
        id=line_id,
        speaker="NARRADOR",
        text=" ".join(w.text for w in w_list),
        start_ms=w_list[0].start_ms,
        end_ms=w_list[-1].end_ms,
        audio_path=audio_path,
        words=w_list,
    )
    scene = Scene(id="scene-1", title="Cena 1", environment_preset="Quarto Neutro", lines=[line])
    return ProjectModel(
        id="proj-wave4-audio",
        title="Wave 4 Audio",
        selected_scene_id=scene.id,
        selected_line_id=line.id,
        selected_word_id=w_list[0].id,
        acts=[Act(id="act-1", title="Ato 1", scenes=[scene])],
        voice_cast={"NARRADOR": VoiceCastMember(speaker="NARRADOR", voice_id="v1", voice_name="Voz 1")},
    )


def _new_headless_engine(tmp_path: Path, sr: int = 44100) -> AudioEngine:
    eng = AudioEngine(base_dir=tmp_path, sample_rate=sr)
    eng._headless_test_stream_disabled = True
    return eng


def test_bug1_start_recording_releases_recording_lock_before_stream_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """start_recording() não pode segurar _recording_lock durante stream.start(), evitando deadlock com _rec_callback."""
    eng = _new_headless_engine(tmp_path)
    eng._headless_test_stream_disabled = False
    proj = _make_simple_project()
    events: Dict[str, Any] = {"lock_was_free_in_start": False, "callback_captured": False}

    class _FakeInputStream:
        def __init__(self, **kwargs: Any) -> None:
            self._cb = kwargs["callback"]
            self.stopped = False
            self.closed = False

        def start(self) -> None:
            acquired = eng._recording_lock.acquire(blocking=False)
            events["lock_was_free_in_start"] = acquired
            if acquired:
                eng._recording_lock.release()
                sample = np.full((64, 1), 0.25, dtype=np.float32)
                self._cb(sample, 64, None, None)
                events["callback_captured"] = True

        def stop(self) -> None:
            self.stopped = True

        def close(self) -> None:
            self.closed = True

    fake_sd = SimpleNamespace(InputStream=_FakeInputStream)
    monkeypatch.setattr(rec_mod, "has_sounddevice", lambda: True)
    monkeypatch.setattr(rec_mod, "get_sounddevice", lambda: fake_sd)
    monkeypatch.setattr(eng, "query_audio_devices", lambda: {"default_input": 0})

    try:
        res = eng.start_recording(proj, line_id="line-1")
        assert res["ok"] is True
        assert events["lock_was_free_in_start"] is True
        assert events["callback_captured"] is True
        assert len(eng._recording_frames) == 1
    finally:
        eng.close()


def test_bug1_start_recording_cleans_stream_when_start_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Se stream.start() falhar fora do lock, _recording_stream deve ser limpo com segurança."""
    eng = _new_headless_engine(tmp_path)
    eng._headless_test_stream_disabled = False
    proj = _make_simple_project()

    class _FailingInputStream:
        def __init__(self, **_kwargs: Any) -> None:
            self.closed = False

        def start(self) -> None:
            raise RuntimeError("falha simulada no PortAudio")

        def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(rec_mod, "has_sounddevice", lambda: True)
    monkeypatch.setattr(rec_mod, "get_sounddevice", lambda: SimpleNamespace(InputStream=_FailingInputStream))
    monkeypatch.setattr(eng, "query_audio_devices", lambda: {"default_input": 0})

    try:
        res = eng.start_recording(proj, line_id="line-1")
        assert res["ok"] is True
        assert eng._recording_stream is None
    finally:
        eng.close()


def test_bug1_stop_recording_cancels_streamer_outside_pb_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """stop_recording() deve chamar self._streamer.cancel() fora de self._pb_lock (sem inversão de lock)."""
    eng = _new_headless_engine(tmp_path)
    proj = _make_simple_project()
    eng.start_recording(proj, line_id="line-1", is_overdub=True, monitor_existing=False)

    cancel_state = {"called": False, "pb_lock_free": False}
    orig_cancel = eng._streamer.cancel

    def _spy_cancel() -> int:
        cancel_state["called"] = True
        acquired = eng._pb_lock.acquire(blocking=False)
        cancel_state["pb_lock_free"] = acquired
        if acquired:
            eng._pb_lock.release()
        return orig_cancel()

    monkeypatch.setattr(eng._streamer, "cancel", _spy_cancel)
    fake_whisper = SimpleNamespace(
        transcribe_or_align_audio=lambda **_kw: SimpleNamespace(
            words=[WordToken(id="nw1", text="Ola", start_ms=0, end_ms=250)]
        )
    )
    try:
        res = eng.stop_recording(proj, fake_whisper)
        assert res["ok"] is True
        assert cancel_state["called"] is True
        assert cancel_state["pb_lock_free"] is True
    finally:
        eng.close()


def test_bug2_close_deactivates_recording_under_lock_and_closes_stream_outside_lock(
    tmp_path: Path,
) -> None:
    """close() deve zerar is_recording e extrair _recording_stream sob _recording_lock, fechando-o fora do lock."""
    eng = _new_headless_engine(tmp_path)
    trace: Dict[str, Any] = {
        "is_recording_in_stop": None,
        "lock_free_in_stop": False,
        "lock_free_in_close": False,
        "stopped": False,
        "closed": False,
    }

    class _SpyRecStream:
        def stop(self) -> None:
            trace["stopped"] = True
            trace["is_recording_in_stop"] = eng.is_recording
            acquired = eng._recording_lock.acquire(blocking=False)
            trace["lock_free_in_stop"] = acquired
            if acquired:
                eng._recording_lock.release()

        def close(self) -> None:
            trace["closed"] = True
            acquired = eng._recording_lock.acquire(blocking=False)
            trace["lock_free_in_close"] = acquired
            if acquired:
                eng._recording_lock.release()

    with eng._recording_lock:
        eng.is_recording = True
        eng._recording_stream = _SpyRecStream()

    eng.close()
    assert eng.is_recording is False
    assert eng._recording_stream is None
    assert trace["stopped"] is True
    assert trace["closed"] is True
    assert trace["is_recording_in_stop"] is False
    assert trace["lock_free_in_stop"] is True
    assert trace["lock_free_in_close"] is True


def test_bug3_single_track_cut_has_no_phantom_20ms_ripple_when_audio_does_not_shrink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No ramo single-track, se orig_d - new_d <= 0, o ripple deve ser 0 ms (nunca 20 ms fantasma)."""
    eng = _new_headless_engine(tmp_path, sr=16000)
    wav_path = tmp_path / "line1.wav"
    audio = np.zeros((1600, 2), dtype=np.float32)  # 100 ms
    sf.write(str(wav_path), audio, 16000)

    w1 = WordToken(id="w1", text="Alpha", start_ms=0, end_ms=50)
    w2 = WordToken(id="w2", text="Beta", start_ms=50, end_ms=100)
    line1 = DialogueLine(
        id="l1", speaker="NARRADOR", text="Alpha Beta", start_ms=0, end_ms=100, audio_path=str(wav_path), words=[w1, w2]
    )
    # Limpa voice_tracks migradas automaticamente para exercitar o ramo single-track (else:) em word_cut_mixin.
    line1.voice_tracks = []
    line1.active_track_id = None
    line2 = DialogueLine(
        id="l2",
        speaker="NARRADOR",
        text="Depois",
        start_ms=1000,
        end_ms=1500,
        words=[WordToken(id="w3", text="Depois", start_ms=1000, end_ms=1500)],
    )
    scene = Scene(id="sc1", title="Cena 1", lines=[line1, line2])
    proj = ProjectModel(
        id="proj-no-phantom",
        title="No Phantom",
        selected_scene_id="sc1",
        selected_line_id="l1",
        selected_word_id="w1",
        acts=[Act(id="a1", title="A1", scenes=[scene])],
    )

    from backend.engine.audio import word_cut_mixin as wc_mod

    monkeypatch.setattr(
        wc_mod,
        "splice_word_cut_waveform",
        lambda raw, _s, _e, _sr, crossfade_ms=5.0: (raw.copy(), 100, 100),
    )
    try:
        res = eng.delete_word_or_selection_with_ripple(proj, word_id="w1")
        assert res["ok"] is True
        assert res["ripple_shift_ms"] == 0
        assert line2.start_ms == 1000
        assert line2.end_ms == 1500
    finally:
        eng.close()


def test_bug3_cross_scene_cut_never_reanchors_scene1_events_to_scene2_words(tmp_path: Path) -> None:
    """Eventos da Cena 1 nunca podem ser reancorados em word_id pertencente à Cena 2 após corte multi-cena."""
    eng = _new_headless_engine(tmp_path, sr=16000)
    wav1 = tmp_path / "sc1.wav"
    wav2 = tmp_path / "sc2.wav"
    sf.write(str(wav1), np.full((8000, 2), 0.1, dtype=np.float32), 16000)
    sf.write(str(wav2), np.full((16000, 2), 0.1, dtype=np.float32), 16000)

    # Cena 1 tem apenas uma palavra (toda removida na seleção); Cena 2 tem uma palavra sobrevivente fora da seleção.
    l1 = DialogueLine(
        id="l1",
        speaker="A",
        text="Unica",
        start_ms=0,
        end_ms=500,
        audio_path=str(wav1),
        words=[WordToken(id="w-sc1-only", text="Unica", start_ms=0, end_ms=500)],
    )
    l2 = DialogueLine(
        id="l2",
        speaker="B",
        text="Corte Fica",
        start_ms=600,
        end_ms=1600,
        audio_path=str(wav2),
        words=[
            WordToken(id="w-sc2-cut", text="Corte", start_ms=600, end_ms=1000),
            WordToken(id="w-sc2-surv", text="Fica", start_ms=1000, end_ms=1600),
        ],
    )
    ev1 = AnchoredEvent(
        id="ev-sc1",
        name="Porta",
        layer=StemLayer.SFX,
        asset_path="porta.wav",
        anchor_word_id="w-sc1-only",
        end_anchor_word_id="w-sc1-only",
        end_line_id="l1",
        scene_id="sc1",
        automation_keyframes=[AutomationKeyframe(id="kf1", anchor_word_id="w-sc1-only")],
    )
    ev2 = AnchoredEvent(
        id="ev-sc2",
        name="Passos",
        layer=StemLayer.SFX,
        asset_path="passos.wav",
        anchor_word_id="w-sc2-cut",
        scene_id="sc2",
    )
    sc1 = Scene(id="sc1", title="Cena 1", lines=[l1], scene_events=[ev1])
    sc2 = Scene(id="sc2", title="Cena 2", lines=[l2], scene_events=[ev2])
    proj = ProjectModel(
        id="proj-cross-scene",
        title="Cross Scene",
        selected_scene_id="sc1",
        selected_line_id="l1",
        selection_start_ms=0,
        selection_end_ms=1000,
        acts=[Act(id="a1", title="A1", scenes=[sc1, sc2])],
    )

    try:
        res = eng.delete_word_or_selection_with_ripple(proj)
        assert res["ok"] is True
        # Cena 1 não tem sobreviventes: não pode herdar w-sc2-surv da Cena 2.
        assert ev1.anchor_word_id is None
        assert ev1.end_anchor_word_id is None
        assert ev1.end_line_id is None
        assert ev1.automation_keyframes[0].anchor_word_id is None
        # Cena 2 tem sobrevivente próprio: deve reancorar em w-sc2-surv.
        assert ev2.anchor_word_id == "w-sc2-surv"
    finally:
        eng.close()


@pytest.mark.parametrize("headless_flag,enable_bg", [(True, True), (False, False)])
def test_bug4_streamer_uses_eff_gen_zero_and_preserves_loop_when_worker_disabled(
    tmp_path: Path, headless_flag: bool, enable_bg: bool
) -> None:
    """Quando has_more_timeline for False (todo trecho cabe no 1º buffer), eff_gen deve ser 0 preservando loop=True."""
    eng = _new_headless_engine(tmp_path, sr=1000)
    eng._headless_test_stream_disabled = headless_flag
    proj = _make_simple_project()
    streamer = PlaybackWindowStreamer(initial_chunk_ms=500, next_chunk_ms=1000)

    # Render determinístico com sinal não nulo de 500 amostras (500ms em 1kHz) cabendo no 1º buffer (0..500ms).
    eng._render_fast_window = lambda _p, _s, dur_ms, realtime_master=True: np.full(
        (max(1, int(dur_ms)), 2), 0.4, dtype=np.float32
    )
    try:
        res = streamer.start_continuous(
            engine=eng,
            project=proj,
            abs_start_ms=0,
            end_ms=500,
            loop=True,
            enable_background=enable_bg,
        )
        assert res["ok"] is True
        assert eng._pb_stream_gen == 0
        assert eng._pb_loop is True

        # Callback lendo além do tamanho do buffer (800 > 500 amostras) deve repetir o sinal em loop.
        out = np.zeros((800, 2), dtype=np.float32)
        eng._main_stream_callback(out, 800, None, None)
        assert np.allclose(out, 0.4, atol=1e-5)
    finally:
        eng.close()


def test_bug4_streamer_keeps_active_gen_when_has_more_timeline_with_manual_queue(tmp_path: Path) -> None:
    """Quando has_more_timeline for True mesmo com enable_background=False, eff_gen == gen permite enfileiramento manual."""
    eng = _new_headless_engine(tmp_path, sr=1000)
    proj = _make_simple_project()
    streamer = PlaybackWindowStreamer(initial_chunk_ms=500, next_chunk_ms=1000)
    eng._streamer = streamer
    eng._render_fast_window = lambda _p, _s, dur_ms, realtime_master=True: np.full(
        (max(1, int(dur_ms)), 2), 0.4, dtype=np.float32
    )
    try:
        res = streamer.start_continuous(
            engine=eng,
            project=proj,
            abs_start_ms=0,
            end_ms=3000,
            loop=True,
            enable_background=False,
        )
        assert res["ok"] is True
        gen = streamer.generation
        assert gen > 0
        assert eng._pb_stream_gen == gen
        assert eng.enqueue_playback_chunk(gen, np.zeros((500, 2), dtype=np.float32), chunk_start_ms=500) is True
    finally:
        eng.close()


def test_bug5_vst2_bridge_calls_eff_close_when_process_replacing_is_null(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Se ae.magic == _VST_MAGIC e dispatcher válido, mas processReplacing nulo, deve chamar _EFF_CLOSE antes de None."""
    fake_dll = tmp_path / "NullProcPlugin.dll"
    fake_dll.write_bytes(b"MZ")
    opcodes: List[int] = []

    @bridge_mod._DispatcherProc
    def fake_dispatcher(_ae_ptr, opcode, _idx, _val, _ptr, _opt):
        opcodes.append(int(opcode))
        return 0

    aeffect = bridge_mod._AEffect()
    aeffect.magic = bridge_mod._VST_MAGIC
    aeffect.dispatcher = ctypes.cast(fake_dispatcher, ctypes.c_void_p).value
    aeffect.processReplacing = 0
    aeffect.numInputs = 2
    aeffect.numOutputs = 2

    FakeEntryProc = ctypes.CFUNCTYPE(ctypes.c_void_p, bridge_mod._AudioMasterCallback)

    @FakeEntryProc
    def fake_entry(_cb):
        return ctypes.addressof(aeffect)

    entry_addr = ctypes.cast(fake_entry, ctypes.c_void_p).value
    bridge = Vst2NativeBridge(sample_rate=44100, block_size=512)
    monkeypatch.setattr(bridge, "_get_dll", lambda _p: SimpleNamespace(VSTPluginMain=entry_addr))

    sig = np.zeros((512, 2), dtype=np.float32)
    out = bridge.process_dll(fake_dll, sig)
    assert out is None
    assert bridge_mod._EFF_CLOSE in opcodes
    assert bridge.is_blacklisted(fake_dll) is True


@pytest.mark.parametrize(
    "scope,delivery",
    [
        (ExportScope.ALL_SCENES_SEPARATE, ExportDelivery.MASTER_STEREO),
        (ExportScope.ENTIRE_STORY, ExportDelivery.MASTER_STEREO),
        (ExportScope.ENTIRE_STORY, ExportDelivery.FOUR_STEMS),
        (ExportScope.ENTIRE_STORY, ExportDelivery.ISOLATED_CHARACTERS),
    ],
)
def test_bug6_export_service_uses_audio_engine_effective_sr_consistently(
    tmp_path: Path, scope: ExportScope, delivery: ExportDelivery
) -> None:
    """ExportService deve usar effective_sr de audio_engine.sr para fatiar e passar base_sr nos 4 caminhos."""
    engine_sr = 48000
    service_sr = 44100
    dur_s = 1.0
    n_samples = int(engine_sr * dur_s)

    wav_path = tmp_path / "narrador_48k.wav"
    t = np.arange(n_samples, dtype=np.float32) / float(engine_sr)
    tone = (0.3 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    stereo = np.column_stack([tone, tone]).astype(np.float32)
    sf.write(str(wav_path), stereo, engine_sr)

    proj = _make_simple_project(
        words=[
            WordToken(id="w1", text="Teste", start_ms=0, end_ms=500),
            WordToken(id="w2", text="sr", start_ms=500, end_ms=1000),
        ],
        audio_path=str(wav_path),
    )
    proj.acts[0].scenes[0].crossfade_ms = 0
    proj.acts[0].scenes[0].spillover_tail_ms = 0

    eng = _new_headless_engine(tmp_path, sr=engine_sr)
    export_svc = ExportService(base_dir=tmp_path, sample_rate=service_sr)
    out_dir = tmp_path / f"out_{scope.value}_{delivery.value}"
    # Para ALL_SCENES_SEPARATE a janela é [0, 1000ms]; para ENTIRE_STORY soma-se a folga padrão de 1200ms (2200ms).
    expected_ms = 1000 if scope == ExportScope.ALL_SCENES_SEPARATE else 2200
    expected_samples = int(engine_sr * (expected_ms / 1000.0))
    try:
        res = export_svc.export_project(
            project=proj,
            audio_engine=eng,
            scope=scope,
            delivery=delivery,
            audio_format=ExportFormat.WAV_24,
            export_subtitles=False,
            output_dir=out_dir,
            sample_rate=engine_sr,
        )
        assert res["ok"] is True
        assert len(res["files"]) >= 1
        for finfo in res["files"]:
            data, read_sr = sf.read(finfo["path"], dtype="float32")
            assert read_sr == engine_sr
            # Verifica tanto o comprimento exato da janela quanto ausência de pitch-shift por resample indevido.
            assert abs(data.shape[0] - expected_samples) <= 256, (
                f"Esperado ~{expected_samples} amostras ({expected_ms}ms @ {engine_sr}Hz), "
                f"obtido {data.shape[0]} em {finfo['filename']}"
            )
            mono = data[:, 0] if data.ndim > 1 else data
            if float(np.max(np.abs(mono[:n_samples]))) > 0.01:
                seg = mono[:n_samples] * np.hanning(n_samples)
                freqs = np.fft.rfftfreq(n_samples, d=1.0 / float(engine_sr))
                peak_hz = float(freqs[int(np.argmax(np.abs(np.fft.rfft(seg))))])
                assert abs(peak_hz - 440.0) <= 6.0, (
                    f"Frequência distorcida por base_sr incorreto: esperado ~440Hz, obtido {peak_hz:.1f}Hz"
                )
    finally:
        eng.close()
