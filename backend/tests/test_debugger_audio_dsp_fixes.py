"""Testes TDD determinísticos para as 7 causas raízes da subtarefa 01 (Áudio, Streaming e DSP)."""

from __future__ import annotations

from collections import deque
from pathlib import Path
import threading
import uuid
from typing import Any, List, Optional
import numpy as np
import pytest
import soundfile as sf

import backend.engine.export_service as export_service_mod
import backend.engine.scene_bus_render_service as scene_bus_mod
import backend.engine.audio.mix_render_mixin as mix_render_mod
from backend.engine.audio_engine import AudioEngine
from backend.engine.export_service import ExportFormat, ExportService, LufsPreset
from backend.engine.playback_streamer import PlaybackWindowStreamer
from backend.models.project import (
    Act,
    AnchoredEvent,
    AutomationKeyframe,
    DialogueLine,
    ProjectModel,
    Scene,
    StemLayer,
    WordToken,
)
from backend.services.studio_pro_service import preview_automation_ramp


def _write_wav(path: Path, seconds: float = 0.25, sr: int = 44100, amp: float = 0.3, freq: float = 220.0) -> Path:
    n = max(64, int(sr * seconds))
    t = np.linspace(0.0, seconds, n, endpoint=False, dtype=np.float32)
    sig = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    sf.write(str(path), np.column_stack([sig, sig]), sr, subtype="PCM_16")
    return path


def _make_simple_project(tmp_path: Path, sr: int = 44100, line_dur_ms: int = 1200) -> tuple[ProjectModel, Path]:
    wav = _write_wav(tmp_path / f"line_{uuid.uuid4().hex[:6]}.wav", seconds=line_dur_ms / 1000.0, sr=sr)
    w1 = WordToken(id="w-1", text="Ola", start_ms=0, end_ms=line_dur_ms // 2)
    w2 = WordToken(id="w-2", text="mundo", start_ms=line_dur_ms // 2, end_ms=line_dur_ms)
    ln1 = DialogueLine(
        id="line-1",
        speaker="NARRADOR",
        text="Ola mundo",
        start_ms=0,
        end_ms=line_dur_ms,
        audio_path=str(wav),
        words=[w1, w2],
    )
    ln2 = DialogueLine(
        id="line-2",
        speaker="NARRADOR",
        text="Segunda fala",
        start_ms=line_dur_ms + 200,
        end_ms=line_dur_ms * 2 + 200,
        audio_path=str(wav),
        words=[WordToken(id="w-3", text="Segunda", start_ms=line_dur_ms + 200, end_ms=line_dur_ms * 2 + 200)],
    )
    sc = Scene(id="sc-1", title="Cena 1", environment_preset="Caverna", reverb_wet_pct=35.0, lines=[ln1, ln2])
    proj = ProjectModel(
        id=f"proj-{uuid.uuid4().hex[:6]}",
        title="Teste Debugger Subtask 01",
        acts=[Act(id="act-1", title="Ato 1", scenes=[sc])],
    )
    proj.selected_scene_id = sc.id
    proj.selected_line_id = ln1.id
    proj.selected_word_id = w1.id
    return proj, wav


class _DummyWhisper:
    def transcribe_or_align_audio(
        self, audio_path: str, fallback_text: str, speaker: str, start_ms: int, line_id: str,
    ) -> Any:
        _ = (audio_path, speaker, line_id)
        words = [WordToken(id="w-rec-1", text=fallback_text.split()[0], start_ms=start_ms, end_ms=start_ms + 200)]

        class _Aligned:
            pass

        res = _Aligned()
        res.words = words
        return res


def test_stop_recording_no_deadlock_with_concurrent_portaudio_callback(tmp_path: Path) -> None:
    """Causa raiz 1: stop_recording() não pode segurar _recording_lock durante stream.stop()."""
    engine = AudioEngine(tmp_path)
    engine._headless_test_stream_disabled = True
    proj, _ = _make_simple_project(tmp_path)

    callback_acquired_lock = threading.Event()
    callback_done = threading.Event()

    class _BlockingInputStream:
        def __init__(self) -> None:
            self.stopped = False
            self.closed = False

        def stop(self) -> None:
            self.stopped = True
            # Simula callback PortAudio rodando em outra thread que tenta adquirir _recording_lock
            # enquanto PortAudio aguarda o callback terminar dentro de stream.stop().
            def _portaudio_cb() -> None:
                if engine._recording_lock.acquire(timeout=0.35):
                    try:
                        callback_acquired_lock.set()
                        if engine.is_recording:
                            engine._recording_frames.append(np.zeros((16, 1), dtype=np.float32))
                    finally:
                        engine._recording_lock.release()
                callback_done.set()

            t = threading.Thread(target=_portaudio_cb, daemon=True)
            t.start()
            t.join(timeout=0.45)

        def close(self) -> None:
            self.closed = True

    fake_stream = _BlockingInputStream()
    engine.is_recording = True
    engine.recording_line_id = "line-1"
    engine.recording_speaker = "NARRADOR"
    engine._recording_stream = fake_stream
    engine._recording_frames = [np.full((128, 1), 0.1, dtype=np.float32)]

    result_holder: List[Any] = []
    exc_holder: List[BaseException] = []

    def _run_stop() -> None:
        try:
            result_holder.append(engine.stop_recording(proj, _DummyWhisper()))
        except BaseException as exc:  # pragma: no cover
            exc_holder.append(exc)

    stop_thread = threading.Thread(target=_run_stop, daemon=True)
    stop_thread.start()
    stop_thread.join(timeout=0.8)

    assert not stop_thread.is_alive(), "Deadlock detectado em stop_recording()!"
    assert not exc_holder, f"Erro inesperado: {exc_holder}"
    assert callback_done.is_set()
    assert callback_acquired_lock.is_set(), "_recording_lock permaneceu retido durante stream.stop()"
    assert fake_stream.stopped and fake_stream.closed
    assert result_holder and result_holder[0]["ok"] is True
    assert engine.is_recording is False


def test_playback_streamer_loop_single_buffer_has_no_redundant_worker_and_gen_zero(tmp_path: Path) -> None:
    """Causa raiz 2: loop=True com has_more_timeline=False não deve iniciar worker nem clonar projeto."""
    proj, _ = _make_simple_project(tmp_path, line_dur_ms=1200)
    streamer = PlaybackWindowStreamer(initial_chunk_ms=2500, next_chunk_ms=4000)

    captured_stream_gens: List[Optional[int]] = []
    captured_loops: List[bool] = []

    class _FakeEngine:
        _headless_test_stream_disabled = False
        _pb_context: Optional[dict[str, Any]] = None

        def _render_fast_window(self, project: ProjectModel, start_ms: int, dur_ms: int, realtime_master: bool = True) -> np.ndarray:
            _ = (project, start_ms, dur_ms, realtime_master)
            return np.full((256, 2), 0.2, dtype=np.float32)

        def _route_and_play_playback_buffer(self, **kwargs: Any) -> None:
            captured_stream_gens.append(kwargs.get("stream_gen"))
            captured_loops.append(bool(kwargs.get("loop")))

    clone_calls = {"count": 0}
    orig_copy = ProjectModel.model_copy

    def _spy_copy(self_proj: ProjectModel, *args: Any, **kwargs: Any) -> ProjectModel:
        clone_calls["count"] += 1
        return orig_copy(self_proj, *args, **kwargs)

    proj_cls_orig = ProjectModel.model_copy
    ProjectModel.model_copy = _spy_copy  # type: ignore[method-assign]
    try:
        res = streamer.start_continuous(
            engine=_FakeEngine(),
            project=proj,
            abs_start_ms=0,
            end_ms=1000,
            loop=True,
            enable_background=True,
        )
    finally:
        ProjectModel.model_copy = proj_cls_orig  # type: ignore[method-assign]

    assert res["ok"] is True
    assert captured_stream_gens == [0], f"Esperado stream_gen=0 para loop de buffer único, obtido {captured_stream_gens}"
    assert captured_loops == [True]
    assert streamer._worker is None, "Worker redundante não deve ser criado quando has_more_timeline=False"
    assert clone_calls["count"] == 0, "Projeto não deve ser clonado quando nenhum worker será iniciado"


def test_split_monitoring_consumes_queued_chunks_across_continuous_stream(tmp_path: Path) -> None:
    """Causa raiz 3: split-monitoring em streaming contínuo (> 2.5s) deve enfileirar e tocar chunks subsequentes."""
    engine = AudioEngine(tmp_path)
    engine._headless_test_stream_disabled = True
    engine.split_monitoring_enabled = True

    gen_id = engine._streamer.cancel()
    chunk1 = np.full((64, 2), 0.25, dtype=np.float32)
    chunk2 = np.full((64, 2), 0.55, dtype=np.float32)
    chunk3 = np.full((64, 2), -0.35, dtype=np.float32)

    engine._play_buffer_nonblocking(chunk1, monitor_buf=chunk1, abs_start_ms=0, loop=False, stream_gen=gen_id)
    assert engine.enqueue_playback_chunk(gen_id, chunk2, chunk_start_ms=2500) is True
    assert engine.enqueue_playback_chunk(gen_id, chunk3, chunk_start_ms=6500) is True

    out_a = np.zeros((64, 2), dtype=np.float32)
    out_b = np.zeros((64, 2), dtype=np.float32)
    out_c = np.zeros((64, 2), dtype=np.float32)
    engine._monitor_stream_callback(out_a, 64, None, None)
    engine._monitor_stream_callback(out_b, 64, None, None)
    engine._monitor_stream_callback(out_c, 64, None, None)

    assert np.allclose(out_a, 0.25, atol=1e-3)
    assert np.allclose(out_b, 0.55, atol=1e-3), "Monitor silenciou ou travou no 1º chunk em vez de consumir chunk2"
    assert np.allclose(out_c, -0.35, atol=1e-3), "Monitor não consumiu chunk3 da fila de monitoração"

    # Verifica limpeza de _monitor_queue em stop_playback, _play_buffer_nonblocking e close.
    engine._play_buffer_nonblocking(chunk1, monitor_buf=chunk1, abs_start_ms=0, loop=False, stream_gen=gen_id)
    assert engine.enqueue_playback_chunk(gen_id, chunk2, chunk_start_ms=2500) is True
    assert len(getattr(engine, "_monitor_queue", deque())) == 1
    engine.stop_playback()
    assert len(getattr(engine, "_monitor_queue", deque())) == 0

    gen_id2 = engine._streamer.cancel()
    engine._play_buffer_nonblocking(chunk1, monitor_buf=chunk1, abs_start_ms=0, loop=False, stream_gen=gen_id2)
    assert engine.enqueue_playback_chunk(gen_id2, chunk2, chunk_start_ms=2500) is True
    engine.close()
    assert len(getattr(engine, "_monitor_queue", deque())) == 0


def test_refresh_active_playback_cancels_other_line_and_clears_streaming_queues(tmp_path: Path) -> None:
    """Causa raiz 4: refresh_active_playback_or_preview() cancelando outra linha zera filas e contadores."""
    engine = AudioEngine(tmp_path)
    engine._headless_test_stream_disabled = True
    engine.split_monitoring_enabled = True
    proj, _ = _make_simple_project(tmp_path)

    gen_id = engine._streamer.cancel()
    chunk = np.full((64, 2), 0.2, dtype=np.float32)
    engine._play_buffer_nonblocking(chunk, monitor_buf=chunk, abs_start_ms=0, loop=False, stream_gen=gen_id)
    engine._pb_context = {"cursor_ms": 0, "duration_ms": None, "mode": "CONTINUOUS", "line_id": "line-1", "word_id": "w-1", "loop": False}
    engine._pb_queue.append((chunk.copy(), 2500))
    engine._monitor_queue = deque([chunk.copy()])
    engine._pb_played_samples = 4096
    engine._pb_stream_gen = gen_id

    # Intercepta _play_buffer_nonblocking do micro-preview para inspecionar o estado limpo no cancelamento.
    snapshot_before_preview: dict[str, Any] = {}
    orig_play = engine._play_buffer_nonblocking

    def _capture_before_preview(*args: Any, **kwargs: Any) -> None:
        snapshot_before_preview["pb_queue_len"] = len(engine._pb_queue)
        snapshot_before_preview["mon_queue_len"] = len(getattr(engine, "_monitor_queue", deque()))
        snapshot_before_preview["played_samples"] = engine._pb_played_samples
        snapshot_before_preview["stream_gen"] = engine._pb_stream_gen
        orig_play(*args, **kwargs)

    engine._play_buffer_nonblocking = _capture_before_preview  # type: ignore[method-assign]
    res = engine.refresh_active_playback_or_preview(proj, line_id="line-2", preview_duration_ms=250)

    assert res["ok"] is True
    assert res["mode"] == "MICRO_PREVIEW"
    assert snapshot_before_preview["pb_queue_len"] == 0
    assert snapshot_before_preview["mon_queue_len"] == 0
    assert snapshot_before_preview["played_samples"] == 0
    assert snapshot_before_preview["stream_gen"] == 0


def test_missing_custom_ir_path_falls_back_to_synthetic_scene_ir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Causa raiz 5: custom_ir_path inexistente deve cair em build_synthetic_scene_ir em ambos os renderizadores."""
    engine = AudioEngine(tmp_path)
    engine._headless_test_stream_disabled = True
    proj, _ = _make_simple_project(tmp_path, line_dur_ms=400)
    scene = proj.acts[0].scenes[0]
    scene.custom_ir_path = str(tmp_path / "ir_que_nao_existe.wav")
    scene.reverb_wet_pct = 50.0

    synth_calls = {"scene_bus": 0, "mix_render": 0}
    orig_synth_sb = scene_bus_mod.build_synthetic_scene_ir
    orig_synth_mr = mix_render_mod.build_synthetic_scene_ir

    def _spy_sb(preset: str, sr: int) -> np.ndarray:
        synth_calls["scene_bus"] += 1
        return orig_synth_sb(preset, sr)

    def _spy_mr(preset: str, sr: int) -> np.ndarray:
        synth_calls["mix_render"] += 1
        return orig_synth_mr(preset, sr)

    monkeypatch.setattr(scene_bus_mod, "build_synthetic_scene_ir", _spy_sb)
    monkeypatch.setattr(mix_render_mod, "build_synthetic_scene_ir", _spy_mr)

    cached = scene_bus_mod.render_single_scene_buses(engine, proj, scene, total_samples=engine.sr * 2, signature="sig-1")
    assert cached.voice_bus.shape[0] > 0
    assert synth_calls["scene_bus"] >= 1, "scene_bus_render_service não fez fallback para build_synthetic_scene_ir"

    char_bus = engine.render_isolated_character_bus(
        proj, "NARRADOR", scene.lines[:1], [scene], t_start_ms=0, win_samples=engine.sr,
    )
    assert char_bus.shape[0] == engine.sr
    assert synth_calls["mix_render"] >= 1, "mix_render_mixin não fez fallback para build_synthetic_scene_ir"


def test_export_project_passes_engine_sample_rate_48000_to_master_bus_stage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Causa raiz 6: ExportService.export_project() deve passar sample_rate=48000 do audio_engine."""
    sr = 48000
    proj, _ = _make_simple_project(tmp_path, sr=sr, line_dur_ms=400)
    engine = AudioEngine(tmp_path, sample_rate=sr)
    engine._headless_test_stream_disabled = True

    seen_sample_rates: List[int] = []
    orig_master = export_service_mod.apply_master_bus_stage

    def _spy_master(stereo: np.ndarray, *args: Any, **kwargs: Any) -> np.ndarray:
        seen_sample_rates.append(int(kwargs.get("sample_rate", -1)))
        return orig_master(stereo, *args, **kwargs)

    monkeypatch.setattr(export_service_mod, "apply_master_bus_stage", _spy_master)

    svc = ExportService(base_dir=tmp_path, sample_rate=sr)
    res = svc.export_project(
        project=proj,
        audio_engine=engine,
        audio_format=ExportFormat.WAV_24,
        lufs_preset=LufsPreset.BYPASS,
        export_subtitles=False,
        output_dir=tmp_path / "out_48k",
        sample_rate=sr,
    )
    assert res["ok"] is True
    assert seen_sample_rates == [48000], f"Esperado sample_rate=48000 em apply_master_bus_stage, obtido {seen_sample_rates}"


def test_preview_automation_ramp_applies_master_stage_and_guards_end_of_mix(tmp_path: Path) -> None:
    """Causa raiz 7: preview_automation_ramp aplica _apply_project_master_stage e evita janela degenerada no fim."""
    proj, wav = _make_simple_project(tmp_path, line_dur_ms=500)
    sc = proj.acts[0].scenes[0]
    kf = AutomationKeyframe(
        id="kf-end",
        anchor_word_id="w-3",
        anchor_line_id="line-2",
        offset_ms=5000,
        ramp_ms=1000,
        target_gain_db=-6.0,
    )
    ev = AnchoredEvent(
        id="evt-1",
        name="Chuva",
        asset_path=str(wav),
        layer=StemLayer.AMBIENCE,
        anchor_word_id="w-1",
        offset_ms=0,
        duration_ms=2000,
        automation_keyframes=[kf],
    )
    sc.scene_events = [ev]

    master_calls = {"count": 0}
    played_bufs: List[np.ndarray] = []

    class _StubAudioEngine:
        sr = 44100

        def resolve_event_timeline_window(self, project: ProjectModel, event: AnchoredEvent) -> tuple[int, int]:
            _ = (project, event)
            return 0, 2000

        def render_full_mix(self, project: ProjectModel) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
            _ = project
            # Mix curto (1.0s) enquanto a janela do keyframe cai depois do fim do áudio.
            voice = np.full((self.sr, 2), 0.15, dtype=np.float32)
            bg = np.full((self.sr, 2), 0.10, dtype=np.float32)
            return voice, bg, {}

        def _apply_project_master_stage(self, project: ProjectModel, mix: np.ndarray) -> np.ndarray:
            _ = project
            master_calls["count"] += 1
            return (mix * 0.5).astype(np.float32)

        def _play_buffer_nonblocking(self, buf: np.ndarray, **kwargs: Any) -> None:
            _ = kwargs
            played_bufs.append(buf)

    res = preview_automation_ramp(proj, _StubAudioEngine(), ev.id, kf.id)
    assert res["ok"] is True
    assert master_calls["count"] == 1, "_apply_project_master_stage deveria ter sido invocado"
    assert len(played_bufs) == 1
    assert played_bufs[0].shape[0] >= 64, f"Janela degenerada no fim do mix: {played_bufs[0].shape[0]} amostras"
    assert np.allclose(played_bufs[0], 0.125, atol=1e-4)
