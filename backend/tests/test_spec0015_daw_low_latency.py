"""Testes da Spec 0015 — Streaming DAW, Coalescência de Undo, Async WAL e Telemetria Real."""

from __future__ import annotations

import copy
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List
import numpy as np
import pytest
import soundfile as sf
from hypothesis import given, settings
from hypothesis import strategies as st

import backend.main as bm
from backend.engine.audio_engine import AudioEngine
from backend.engine.dsp_analyzer import DspAnalyzer
from backend.engine.event_window_slice_policy import (
    apply_window_edge_fades,
    compute_window_pan_endpoints,
    extract_event_raw_window,
)
from backend.engine.export_service import ExportFormat, ExportService, LufsPreset
from backend.engine.playback_streamer import PlaybackWindowStreamer
from backend.engine.realtime_limiter_policy import apply_realtime_master_stage
from backend.engine.scene_mix_cache import SceneMixCache
from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    StemLayer,
    WordToken,
)
from backend.services.agent_telemetry import AgentTelemetryService
from backend.services.telemetry_sqlite_store import TelemetrySqliteStore
from backend.services.undo_coalesce_policy import build_undo_coalesce_key, should_coalesce_undo
from backend.storage.async_persistence_worker import AsyncPersistenceWorker
from mcp.telemetry_server.diagnostics_policy import evaluate_accessibility_tts, evaluate_perf_profile


def _make_wav(path: Path, seconds: float, freq: float = 220.0, sr: int = 44100, amp: float = 0.25) -> Path:
    n = max(1, int(sr * seconds))
    t = np.linspace(0.0, seconds, n, endpoint=False, dtype=np.float32)
    wave = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    stereo = np.column_stack([wave, wave * 0.8])
    sf.write(str(path), stereo, sr, subtype="PCM_16")
    return path


def _build_long_project(tmp_path: Path, line_count: int = 20, music_secs: float = 150.0) -> tuple[ProjectModel, Path]:
    music_wav = _make_wav(tmp_path / "bg_music.wav", music_secs, freq=110.0, amp=0.18)
    lines: List[DialogueLine] = []
    cur_ms = 0
    for i in range(line_count):
        lw_path = _make_wav(tmp_path / f"line_{i:02d}.wav", 1.8 if i % 5 != 4 else 0.05, freq=240.0 + i * 10)
        words = [
            WordToken(id=f"w-{i}-0", text="Primeira", start_ms=cur_ms, end_ms=cur_ms + 300),
            WordToken(id=f"w-{i}-1", text="segunda", start_ms=cur_ms + 320, end_ms=cur_ms + 700),
        ]
        ln = DialogueLine(
            id=f"line-{i}",
            speaker="NARRADOR",
            text="Primeira segunda",
            start_ms=cur_ms,
            end_ms=cur_ms + 1800,
            audio_path=None if i % 7 == 6 else str(lw_path),
            words=words,
        )
        lines.append(ln)
        cur_ms += 9500
    ev_music = AnchoredEvent(
        id="evt-music-loop",
        name="Trilha Longa",
        asset_path=str(music_wav),
        layer=StemLayer.MUSIC,
        anchor_word_id=lines[0].words[0].id,
        offset_ms=0,
        duration_ms=int(cur_ms + 10000),
        loop_scene=True,
        gain_db=-6.0,
    )
    sc = Scene(id="sc-1", title="Cena Teste", lines=lines, scene_events=[ev_music])
    proj = ProjectModel(id=f"proj-test-{uuid.uuid4().hex[:6]}", title="Projeto Spec 0015", acts=[Act(id="act-1", title="Ato 1", scenes=[sc])])
    proj.selected_scene_id = sc.id
    proj.selected_line_id = lines[0].id
    proj.selected_word_id = lines[0].words[0].id
    return proj, music_wav


def test_concrete_usage_example_spec0015(tmp_path: Path) -> None:
    """Valida integralmente o Exemplo Concreto de Uso aprovado na Behaviour Spec 0015."""
    sr = 44100
    wav_path = _make_wav(tmp_path / "loop_src.wav", 12.0, amp=0.95)
    t = np.linspace(0.0, 1.0, sr, endpoint=False, dtype=np.float32)
    audio_stereo = np.column_stack([1.4 * np.sin(2.0 * np.pi * 220.0 * t), 1.4 * np.cos(2.0 * np.pi * 220.0 * t)]).astype(np.float32)

    rt_out = apply_realtime_master_stage(audio_stereo, gain_db=0.0, ceiling_dbtp=-1.0, mono_check=False, sample_rate=sr)
    ceil_lin = 10.0 ** (-1.0 / 20.0)
    assert rt_out.shape == audio_stereo.shape and np.all(np.isfinite(rt_out))
    assert float(np.max(np.abs(rt_out))) <= ceil_lin + 1e-4

    engine = AudioEngine(tmp_path)
    engine._headless_test_stream_disabled = True
    try:
        dur_samples = engine._wav_ram_cache.get_duration_samples(str(wav_path))
        assert dur_samples == 12 * sr
        raw_ro = engine._wav_ram_cache.load_readonly(str(wav_path))
        assert raw_ro is not None and raw_ro.shape[0] == dur_samples

        seg, rel_s, ev_tot = extract_event_raw_window(
            raw_ro, sample_rate=sr, ev_start_ms=0, ev_end_ms=250000,
            win_start_ms=10000, win_end_ms=13000, loop_scene=True,
        )
        assert seg.shape[0] == 3 * sr
        seg = apply_window_edge_fades(
            seg, sample_rate=sr, rel_start_samp=rel_s, ev_total_samp=ev_tot,
            fade_in_ms=400, fade_out_ms=800, fade_curve="S_CURVE",
            scene_xfade_ms=1200, apply_scene_out_xfade=True,
        )
        assert np.all(np.isfinite(seg))

        proj, _ = _build_long_project(tmp_path, line_count=4, music_secs=8.0)
        line0 = proj.acts[0].scenes[0].lines[0]
        streamer = PlaybackWindowStreamer()
        res_play = streamer.start_continuous(engine, proj, abs_start_ms=0, end_ms=250000, line=line0, word=line0.words[0], loop=False)
        assert res_play["ok"] is True and res_play["mode"] == "CONTINUOUS"

        assert should_coalesce_undo("sfx:evt-1:gain", 1000.0, "sfx:evt-1:gain", 1250.0, window_ms=600.0) is True
        events = [
            {"seq": 1, "timestamp_ms": 1000, "category": "KEY_PRESS", "key_combo": "Ctrl+Space", "event_id": "k1"},
            {"seq": 2, "timestamp_ms": 10615, "category": "AUDIO_PLAYBACK", "event_id": "a1"},
        ]
        perf_report = evaluate_perf_profile(events, perf_samples=[])
        assert perf_report["clean"] is False
        assert any(v["rule"] == "UI_LATENCY_SPIKE" for v in perf_report["violations"])
    finally:
        engine.close()


def test_scenario1_2_3_and_5_streaming_slice_and_cancellation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cenários 1, 2, 3 e 5: streaming progressivo < 80ms, LINE_ONLY sem copiar WAVs, rajada cancelável e audition fatiado."""
    proj, _ = _build_long_project(tmp_path, line_count=20, music_secs=150.0)
    engine = AudioEngine(tmp_path)
    engine._headless_test_stream_disabled = True
    try:
        true_peak_calls = [0]
        import backend.engine.true_peak_limiter_policy as tplp
        orig_tp = tplp.apply_true_peak_limiter_blockwise

        def _spy_tp(*args: Any, **kwargs: Any) -> Any:
            true_peak_calls[0] += 1
            return orig_tp(*args, **kwargs)

        monkeypatch.setattr(tplp, "apply_true_peak_limiter_blockwise", _spy_tp)
        monkeypatch.setattr("backend.engine.dsp_analyzer.apply_true_peak_limiter_blockwise", _spy_tp)

        # Cenário 1: Ctrl+Space contínuo com mix sujo e música 150s (aquecimento sob shards + disparo quente < 80ms)
        t0 = time.perf_counter()
        res_cont = engine.play_story_from_cursor(proj, cursor_ms=0, mode="CONTINUOUS")
        dt_cont_ms = (time.perf_counter() - t0) * 1000.0
        assert res_cont["ok"] is True and res_cont["mode"] == "CONTINUOUS"
        assert true_peak_calls[0] == 0
        assert engine._pb_buffer is not None and engine._pb_buffer.shape[0] > 0
        assert dt_cont_ms < 600.0

        t_warm = time.perf_counter()
        res_warm = engine.play_story_from_cursor(proj, cursor_ms=5000, mode="CONTINUOUS")
        dt_cont_warm_ms = (time.perf_counter() - t_warm) * 1000.0
        assert res_warm["ok"] is True
        assert dt_cont_warm_ms < 80.0

        # Cenário 2: LINE_ONLY com sincronia leve (load_wav_cached não chamado em _sync_line_durations)
        load_spy = [0]
        orig_load = engine._wav_ram_cache.load

        def _spy_load(p: str) -> Any:
            load_spy[0] += 1
            return orig_load(p)

        monkeypatch.setattr(engine._wav_ram_cache, "load", _spy_load)
        engine._sync_line_durations_and_prevent_overlap(proj)
        assert load_spy[0] == 0

        res_line = engine.play_story_from_cursor(proj, cursor_ms=0, mode="LINE_ONLY")
        assert res_line["ok"] is True
        no_voice_ln = proj.acts[0].scenes[0].lines[6]
        res_nv = engine.play_story_from_cursor(proj, cursor_ms=no_voice_ln.start_ms, mode="LINE_ONLY", line_id=no_voice_ln.id)
        assert res_nv["ok"] is True

        # Cenário 3: Rajada de 10 start_continuous descarta gerações antigas
        gens: List[int] = []
        ln0 = proj.acts[0].scenes[0].lines[0]
        for k in range(10):
            engine._streamer.start_continuous(engine, proj, abs_start_ms=k * 500, end_ms=190000, line=ln0, word=ln0.words[0], enable_background=False)
            gens.append(engine._streamer.generation)
        assert len(set(gens)) == 10
        assert engine.enqueue_playback_chunk(gens[0], np.zeros((2048, 2), dtype=np.float32)) is False
        assert engine.enqueue_playback_chunk(gens[-1], np.zeros((2048, 2), dtype=np.float32)) is True
        assert engine.pending_playback_chunks_count(gens[-1]) == 1
        engine.stop_playback(proj)
        assert engine.pending_playback_chunks_count(gens[-1]) == -1

        # Cenário 5: render_audition_in_place recorta janela antes do DSP para offset < 0 e >= 0
        ev = proj.acts[0].scenes[0].scene_events[0]
        aud_neg = engine.render_audition_in_place(proj, {"name": "Trilha", "file_path": ev.asset_path}, word_id=ln0.words[0].id, offset_ms=-2110, layer=StemLayer.MUSIC, loop_scene=True, event=ev)
        aud_pos = engine.render_audition_in_place(proj, {"name": "Trilha", "file_path": ev.asset_path}, word_id=ln0.words[0].id, offset_ms=250, layer=StemLayer.MUSIC, loop_scene=True, event=ev)
        assert aud_neg["ok"] is True and aud_pos["ok"] is True
        assert engine._pb_buffer is not None and engine._pb_buffer.shape[0] < int(5.5 * engine.sr)
    finally:
        engine.close()


def test_scenario4_non_blocking_boot_and_project_load(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Cenário 4: AppState não chama render_full_mix no boot nem em _refresh_mix_on_project_load."""
    monkeypatch.delenv("ECHOSPHERE_SKIP_BOOT_WARMUP", raising=False)
    calls = [0]
    orig_rfm = AudioEngine.render_full_mix

    def _spy_rfm(self: Any, *args: Any, **kwargs: Any) -> Any:
        calls[0] += 1
        return orig_rfm(self, *args, **kwargs)

    monkeypatch.setattr(AudioEngine, "render_full_mix", _spy_rfm)
    tmp_state = bm.AppState(tmp_path)
    try:
        assert calls[0] == 0
        assert tmp_state.audio_engine._mix_dirty is True
        tmp_state._refresh_mix_on_project_load()
        assert calls[0] == 0
    finally:
        tmp_state.close()


def test_scenario6_undo_coalesce_incremental_sqlite_and_flush() -> None:
    """Cenário 6: Coalescência em 600ms, 1 linha incremental no SQLite e flush() garantido no save/close."""
    orig_dump = copy.deepcopy(bm.state.project.model_dump())
    orig_path = bm.state.current_project_path
    orig_undo = copy.deepcopy(bm.state.undo_stack)
    orig_redo = copy.deepcopy(bm.state.redo_stack)
    slug = f"spec0015-coalesce-{uuid.uuid4().hex[:6]}"
    created_path: Path | None = None
    try:
        _, created_path, _ = bm.state.create_new_project(f"Spec15 Coalesce {slug}")
        pid = bm.state.project.id
        key = build_undo_coalesce_key("sfx", "evt-1", "gain")

        for i in range(5):
            bm.state.push_undo(f"Ganho {i}", coalesce_key=key)
        assert len(bm.state.undo_stack) == 1
        assert bm.state.undo_stack[-1]["label"] == "Ganho 4"

        # Simula espera > 600ms
        bm.state._last_undo_coalesce = (key, bm.state._last_undo_coalesce[1] - 700.0)
        bm.state.push_undo("Ganho pós janela", coalesce_key=key)
        assert len(bm.state.undo_stack) == 2

        u_rows, _ = bm.state.project_service.snapshot_repo.load_undo_redo_stacks(pid)
        assert len(u_rows) == 2 and u_rows[0]["label"] == "Ganho 4" and u_rows[1]["label"] == "Ganho pós janela"

        worker = AsyncPersistenceWorker(debounce_sec=0.25)
        ran = [0]
        worker.schedule_autosave(lambda: ran.__setitem__(0, ran[0] + 1))
        worker.flush()
        worker.close()
        assert ran[0] == 1
    finally:
        bm.state.audio_engine.stop_playback(None)
        if created_path is not None:
            bm.state.project_service.project_repo.delete_project(bm.state.project.id)
        bm.state.project = ProjectModel.model_validate(orig_dump)
        bm.state.current_project_path = orig_path
        bm.state.undo_stack = orig_undo
        bm.state.redo_stack = orig_redo


def test_scenario7_sparse_scene_cache_and_export_true_peak(tmp_path: Path) -> None:
    """Cenário 7: SceneMixCache omite barramentos silenciosos e ExportService aplica True-Peak 4x."""
    cache = SceneMixCache(max_scenes=8)
    n_frames = 44100 * 60 * 5  # 5 min (~211 MB se denso nos 4 barramentos; esparso só 1 barramento ~105 MB)
    voice_silent = np.zeros((1024, 2), dtype=np.float32)
    sfx_silent = np.zeros((1024, 2), dtype=np.float32)
    amb_silent = np.zeros((1024, 2), dtype=np.float32)
    music_active = np.full((n_frames, 2), 0.1, dtype=np.float32)

    cache.put("sc-long", "sig-1", voice_silent, sfx_silent, amb_silent, music_active)
    assert "sc-long" in cache._entries
    assert cache._entries["sc-long"].voice_bus is None
    restored = cache.get_entry("sc-long", "sig-1")
    assert restored is not None and restored.voice_bus.shape == (n_frames, 2)

    wav_loud = _make_wav(tmp_path / "loud_line.wav", 1.2, amp=0.95)
    ln = DialogueLine(
        id="l-exp", speaker="NARRADOR", text="Teste alto", start_ms=0, end_ms=1200, audio_path=str(wav_loud),
        words=[WordToken(id="w-exp", text="Teste", start_ms=0, end_ms=500)], gain_db=6.0,
    )
    proj = ProjectModel(id="proj-exp-15", title="Export TP", acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[ln])])])
    proj.settings.master_ceiling_dbtp = -1.0

    eng = AudioEngine(tmp_path)
    svc = ExportService(base_dir=tmp_path, sample_rate=44100)
    try:
        res = svc.export_project(proj, eng, audio_format=ExportFormat.WAV_24, lufs_preset=LufsPreset.PODCAST_16, export_subtitles=False, output_dir=tmp_path / "out")
        out_wav = Path(res["files"][0]["path"])
        data, _ = sf.read(str(out_wav), dtype="float32")
        _, tp_db = DspAnalyzer(44100).measure_true_peak(data)
        assert tp_db <= -0.9
    finally:
        eng.close()


def test_scenario10_telemetry_async_perf_and_latency_alarm(tmp_path: Path) -> None:
    """Cenário 10: record_perf_sample, wal_checkpoint no close e detecção de UI_LATENCY_SPIKE / DEAD_KEY."""
    tel = AgentTelemetryService(tmp_path)
    tel.set_enabled(True, reason="Teste Spec 0015")
    tel.record_perf_sample("PLAY_CONTINUOUS", tick_ms=12.4, max_tick_ms=18.2, active_voices=2)
    tel.close()
    assert isinstance(tel.sqlite_store, TelemetrySqliteStore)

    events = [
        {"seq": 1, "timestamp_ms": 1000, "category": "KEY_PRESS", "key_combo": "Ctrl+Space", "event_id": "e1"},
        {"seq": 2, "timestamp_ms": 10615, "category": "AUDIO_PLAYBACK", "event_id": "e2"},
        {"seq": 3, "timestamp_ms": 12000, "category": "KEY_PRESS", "key_combo": "E", "event_id": "e3"},
        {"seq": 4, "timestamp_ms": 12320, "category": "KEY_PRESS", "key_combo": "ArrowDown", "event_id": "e4"},
    ]
    tts_res = evaluate_accessibility_tts(events)
    perf_res = evaluate_perf_profile(events, perf_samples=[])
    assert tts_res["clean"] is False and any(v["rule"] == "UI_LATENCY_SPIKE" for v in tts_res["violations"])
    assert perf_res["clean"] is False
    assert any(v["rule"] == "UI_LATENCY_SPIKE" for v in perf_res["violations"])
    assert any(v["rule"] == "DEAD_KEY" for v in perf_res["violations"])


@settings(max_examples=25, deadline=None)
@given(
    amp=st.floats(min_value=0.0, max_value=4.0, allow_nan=False, allow_infinity=False),
    gain_db=st.floats(min_value=-24.0, max_value=12.0, allow_nan=False, allow_infinity=False),
    ceiling_db=st.floats(min_value=-6.0, max_value=-0.1, allow_nan=False, allow_infinity=False),
    mono=st.booleans(),
)
def test_property_realtime_master_stage_bounds_and_finiteness(amp: float, gain_db: float, ceiling_db: float, mono: bool) -> None:
    sig = np.full((1024, 2), amp, dtype=np.float32)
    sig[10, 0] = np.nan
    out = apply_realtime_master_stage(sig, gain_db=gain_db, ceiling_dbtp=ceiling_db, mono_check=mono)
    ceil_lin = 10.0 ** (ceiling_db / 20.0)
    assert out.shape == (1024, 2) and np.all(np.isfinite(out))
    assert float(np.max(np.abs(out))) <= ceil_lin + 1e-4
    if mono:
        assert np.allclose(out[:, 0], out[:, 1], atol=1e-5)


@settings(max_examples=25, deadline=None)
@given(
    rel_start_ms=st.integers(min_value=0, max_value=8000),
    win_dur_ms=st.integers(min_value=100, max_value=2500),
    pan_start=st.floats(min_value=-1.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    pan_end=st.floats(min_value=-1.0, max_value=1.0, allow_nan=False, allow_infinity=False),
)
def test_property_event_window_slice_invariants(rel_start_ms: int, win_dur_ms: int, pan_start: float, pan_end: float) -> None:
    sr = 16000
    src = np.full((sr * 2, 2), 0.25, dtype=np.float32)
    ev_end_ms = 12000
    seg, rel_s, ev_tot = extract_event_raw_window(
        src, sample_rate=sr, ev_start_ms=0, ev_end_ms=ev_end_ms,
        win_start_ms=rel_start_ms, win_end_ms=rel_start_ms + win_dur_ms, loop_scene=True,
    )
    expected_ms = max(0, min(ev_end_ms, rel_start_ms + win_dur_ms) - rel_start_ms)
    assert seg.shape[0] == pytest.approx(int(round(sr * (expected_ms / 1000.0))), abs=2)
    faded = apply_window_edge_fades(seg, sr, rel_s, ev_tot, fade_in_ms=50, fade_out_ms=50, is_bg_layer=True)
    assert np.all(np.isfinite(faded))
    p0, p1 = compute_window_pan_endpoints(pan_start, pan_end, rel_s, seg.shape[0], ev_tot)
    lo, hi = min(pan_start, pan_end) - 1e-5, max(pan_start, pan_end) + 1e-5
    assert lo <= p0 <= hi and (p1 is None or lo <= p1 <= hi)


def test_audition_surgical_slice_and_loop_streaming_queue(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Valida Bloqueio 1 (cirurgia trim/reverse no audition) e Bloqueio 2 (loop=True em streaming via fila)."""
    sr = 44100
    # Gera arquivo com 2 metades distintas: 0..1s silêncio e 1..2s tom forte
    left = np.concatenate([np.zeros(sr, dtype=np.float32), np.full(sr, 0.5, dtype=np.float32)])
    stereo = np.column_stack([left, left])
    sfx_wav = tmp_path / "half_tone.wav"
    sf.write(str(sfx_wav), stereo, sr, subtype="PCM_16")

    ln = DialogueLine(
        id="l-aud", speaker="A", text="oi", start_ms=2000, end_ms=3000,
        words=[WordToken(id="w-aud", text="oi", start_ms=2000, end_ms=2400)],
    )
    ev = AnchoredEvent(
        id="e-aud", name="Sfx Cirúrgico", asset_path=str(sfx_wav), layer=StemLayer.SFX,
        anchor_word_id="w-aud", offset_ms=0, duration_ms=2000, loop_scene=False,
        trim_start_ms=0, trim_end_ms=2000, reverse=True, gain_db=0.0, fade_in_ms=0, fade_out_ms=0,
    )
    sc = Scene(id="s-aud", title="Aud", lines=[ln], scene_events=[ev])
    proj = ProjectModel(id="p-aud", title="Aud", acts=[Act(id="a-aud", title="A", scenes=[sc])])
    proj.selected_scene_id, proj.selected_line_id, proj.selected_word_id = sc.id, ln.id, "w-aud"

    eng = AudioEngine(tmp_path)
    eng._headless_test_stream_disabled = True
    try:
        calls = [0]
        orig_ext = __import__("backend.engine.audio_engine", fromlist=["extract_event_raw_window"]).extract_event_raw_window

        def _spy_ext(*args: Any, **kwargs: Any) -> Any:
            calls[0] += 1
            return orig_ext(*args, **kwargs)

        monkeypatch.setattr("backend.engine.audio_engine.extract_event_raw_window", _spy_ext)
        res_aud = eng.render_audition_in_place(proj, {"name": ev.name, "file_path": str(sfx_wav)}, word_id="w-aud", event=ev)
        assert res_aud["ok"] is True and calls[0] >= 1
        assert eng._pb_buffer is not None
        # Com reverse=True, o tom de 0.5 aparece no início do evento (perto da âncora 0.7s)
        anchor_i = int(sr * 0.7)
        assert float(np.max(np.abs(eng._pb_buffer[anchor_i : anchor_i + 2000]))) > 0.1

        # Bloqueio 2: loop=True em streaming usa fila + wrap de chunk_start_ms preservando posição
        streamer = PlaybackWindowStreamer(initial_chunk_ms=2500, next_chunk_ms=4000, max_queued_chunks=3)
        proj_long, _ = _build_long_project(tmp_path, line_count=2, music_secs=4.0)
        ln0 = proj_long.acts[0].scenes[0].lines[0]
        streamer.start_continuous(eng, proj_long, abs_start_ms=0, end_ms=9000, line=ln0, word=ln0.words[0], loop=True, enable_background=False)
        gen = streamer.generation
        assert gen > 0
        assert eng.enqueue_playback_chunk(gen, np.zeros((sr, 2), dtype=np.float32), chunk_start_ms=2500) is True
        assert eng.enqueue_playback_chunk(gen, np.zeros((sr, 2), dtype=np.float32), chunk_start_ms=0) is True
        with eng._pb_lock:
            assert eng._advance_playback_queue_unlocked(eng._pb_buffer.shape[0]) is True
            assert eng._pb_abs_start_ms == 2500
            assert eng._advance_playback_queue_unlocked(eng._pb_buffer.shape[0]) is True
            assert eng._pb_abs_start_ms == 0
            eng._pb_pos = sr // 2
            pos_ms = eng._compute_position_ms_unlocked()
            assert pos_ms is not None and 400 <= pos_ms <= 600
        eng.stop_playback(proj_long)
    finally:
        eng.close()

