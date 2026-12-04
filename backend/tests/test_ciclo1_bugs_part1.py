from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
import soundfile as sf

from backend.engine.audio_engine import AudioEngine
from backend.engine.elastic_automation_policy import (
    apply_elastic_automation_to_signal,
    resolve_event_keyframes_ms,
)
from backend.engine.playback_streamer import PlaybackWindowStreamer
from backend.models.project import (
    Act,
    AnchoredEvent,
    AutomationKeyframe,
    DialogueLine,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemLayer,
    WordToken,
)
from backend.services.telemetry_async_writer import TelemetryAsyncWriter
from backend.services.telemetry_sqlite_store import TelemetrySqliteStore
from backend.storage import async_persistence_worker as apw
from ui_wx.controller_parts.generation_worker import process_gen_queue_worker
from ui_wx.controller_parts.panel_catalog import GenJob


def _make_simple_project(tmp_path: Path, sr: int = 22050) -> ProjectModel:
    wav_path = tmp_path / "tone.wav"
    t = np.arange(int(sr * 2.0), dtype=np.float32) / float(sr)
    sig = np.column_stack([0.25 * np.sin(2.0 * np.pi * 220.0 * t), 0.25 * np.sin(2.0 * np.pi * 220.0 * t)]).astype(np.float32)
    sf.write(str(wav_path), sig, sr)

    line1 = DialogueLine(
        id="line-1",
        speaker="NARRADOR",
        text="Ola mundo",
        start_ms=0,
        end_ms=2000,
        audio_path=str(wav_path),
        words=[
            WordToken(id="w-1", text="Ola", start_ms=0, end_ms=1000),
            WordToken(id="w-2", text="mundo", start_ms=1000, end_ms=2000),
        ],
    )
    line2 = DialogueLine(
        id="line-2",
        speaker="ELENA",
        text="Segunda fala",
        start_ms=2300,
        end_ms=4300,
        audio_path=str(wav_path),
        words=[
            WordToken(id="w-3", text="Segunda", start_ms=2300, end_ms=3300),
            WordToken(id="w-4", text="fala", start_ms=3300, end_ms=4300),
        ],
    )
    scene = Scene(id="scene-1", title="Cena 1", lines=[line1, line2])
    return ProjectModel(
        id="proj-ciclo1-part1",
        title="Teste Ciclo 1 Parte 1",
        acts=[Act(id="act-1", title="Ato 1", scenes=[scene])],
        selected_scene_id="scene-1",
        selected_line_id="line-1",
        selected_word_id="w-1",
    )


def test_bug001_async_persistence_worker_concurrent_flush_and_close(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(apw, "_is_test_runtime", lambda: False)
    worker = apw.AsyncPersistenceWorker(debounce_sec=0.05)

    active = 0
    max_concurrent = 0
    executed_undo: list[int] = []
    executed_save: list[int] = []
    executed_full: list[int] = []
    guard = threading.Lock()

    def _make_undo(idx: int):
        def _fn() -> None:
            nonlocal active, max_concurrent
            with guard:
                active += 1
                max_concurrent = max(max_concurrent, active)
            time.sleep(0.002)
            with guard:
                executed_undo.append(idx)
                active -= 1
        return _fn

    def _make_save(idx: int):
        def _fn() -> None:
            nonlocal active, max_concurrent
            with guard:
                active += 1
                max_concurrent = max(max_concurrent, active)
            time.sleep(0.002)
            with guard:
                executed_save.append(idx)
                active -= 1
        return _fn

    def _make_full(idx: int):
        def _fn() -> None:
            nonlocal active, max_concurrent
            with guard:
                active += 1
                max_concurrent = max(max_concurrent, active)
            time.sleep(0.002)
            with guard:
                executed_full.append(idx)
                active -= 1
        return _fn

    def _producer(start: int, count: int) -> None:
        for i in range(start, start + count):
            worker.schedule_undo_op(_make_undo(i))
            worker.schedule_autosave(_make_save(i))
            if i % 4 == 0:
                worker.flush(timeout=2.0)

    threads = [threading.Thread(target=_producer, args=(k * 10, 10)) for k in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    worker.flush(timeout=5.0)
    assert sorted(executed_undo) == list(range(30))

    # Dispara chamadas concorrentes durante e após close() para garantir serialização em _exec_lock.
    post_close_errors: list[Exception] = []
    worker.schedule_undo_op(_make_undo(100))
    worker.schedule_autosave(_make_save(100))

    def _late_caller() -> None:
        try:
            for k in range(200, 206):
                worker.schedule_autosave(_make_save(k))
                worker.schedule_undo_op(_make_undo(k))
                worker.schedule_undo_full_sync(_make_full(k))
        except Exception as exc:
            post_close_errors.append(exc)

    late_t = threading.Thread(target=_late_caller)
    late_t.start()
    worker.close(timeout=5.0)
    late_t.join(timeout=5.0)

    # Chamadas adicionais após close() já encerrado também devem executar serialmente.
    worker.schedule_autosave(_make_save(300))
    worker.schedule_undo_op(_make_undo(300))
    worker.schedule_undo_full_sync(_make_full(300))

    assert post_close_errors == []
    assert max_concurrent == 1
    assert set(range(30)).issubset(set(executed_undo))
    assert 300 in executed_undo
    assert 300 in executed_save
    assert 300 in executed_full
    assert worker._closed is True
    assert worker._idle.is_set()
    assert worker._thread is None or not worker._thread.is_alive()


def test_bug002_generation_worker_preserves_user_navigation_and_project_switch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import backend.main as bm

    proj_a = _make_simple_project(tmp_path)
    proj_b = ProjectModel(
        id="proj-outro",
        title="Outro Projeto",
        acts=[Act(id="act-b", title="Ato B", scenes=[Scene(id="sc-b", title="Cena B", lines=[])])],
        selected_scene_id="sc-b",
        selected_line_id="line-b",
        selected_word_id="word-b",
        cursor_ms=9999,
        is_playing=True,
    )

    started_callbacks: list[object] = []

    class FakeController:
        def __init__(self, project: ProjectModel) -> None:
            self.project = project
            self._gen_lock = threading.Lock()
            self.gen_active = None
            self.gen_queue = [GenJob(id="job-1", kind="line", line_id="line-1", label="NARRADOR", force_new=False, auto_play=True)]
            self.gen_done_count = 0
            self.gen_batch_total = 1
            self.announced: list[str] = []
            self.played_calls: list[dict] = []

        def _dispatch_ui(self, fn) -> None:
            fn()

        def _notify_state_change(self) -> None:
            started_callbacks.append("notify")

        def find_line_info(self, line_id: str):
            for a in self.project.acts:
                for sc in a.scenes:
                    for idx, ln in enumerate(sc.lines):
                        if ln.id == line_id:
                            return {"scene": sc, "line": ln, "l_idx": idx}
            return None

        def announce(self, msg: str, priority: str = "polite") -> None:
            self.announced.append(msg)

        def record_client_action(self, *args, **kwargs) -> None:
            return None

        def start_playback(self, **kwargs) -> None:
            self.played_calls.append(kwargs)

    ctrl = FakeController(proj_a)

    def _fake_generate(req):
        ctrl.project.selected_scene_id = "scene-1"
        ctrl.project.selected_line_id = "line-2"
        ctrl.project.selected_word_id = "w-4"
        ctrl.project.cursor_ms = 3500
        ctrl.project.is_playing = True
        return {"ok": True}

    monkeypatch.setattr(bm, "generate_elevenlabs_line", _fake_generate)
    monkeypatch.setattr(bm, "api_play_earcon", lambda req: {"ok": True})

    process_gen_queue_worker(ctrl)
    assert ctrl.project.selected_line_id == "line-2"
    assert ctrl.project.selected_word_id == "w-4"
    assert ctrl.project.cursor_ms == 3500
    assert ctrl.project.is_playing is True
    assert ctrl.played_calls == []

    ctrl2 = FakeController(proj_a)

    def _fake_generate_switch(req):
        ctrl2.project = proj_b
        return {"ok": True}

    monkeypatch.setattr(bm, "generate_elevenlabs_line", _fake_generate_switch)
    process_gen_queue_worker(ctrl2)
    assert ctrl2.project.id == "proj-outro"
    assert ctrl2.project.selected_scene_id == "sc-b"
    assert ctrl2.project.selected_line_id == "line-b"
    assert ctrl2.project.cursor_ms == 9999
    assert ctrl2.played_calls == []


def test_bug003_telemetry_store_and_async_writer_share_single_lock_concurrently(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import backend.services.telemetry_sqlite_store as tss

    monkeypatch.setattr(tss, "_is_test_env", lambda: False)
    db_path = tmp_path / "telemetry_concurrent.db"
    store = TelemetrySqliteStore(db_path)
    assert store._lock is store._writer._conn_lock

    errors: list[Exception] = []

    def _writer_worker(tid: int) -> None:
        try:
            for i in range(15):
                store.insert_event(
                    session_id=f"sess-{tid}",
                    timestamp_ms=1000 + i,
                    category="KEY_PRESS",
                    source="TEST",
                    payload_data={"tid": tid, "i": i},
                )
        except Exception as exc:
            errors.append(exc)

    def _direct_store_worker() -> None:
        try:
            for i in range(6):
                store.insert_bug_snapshot(session_id="sess-0", note=f"bug-{i}")
                store.record_mcp_command("sess-0", "ping", {"i": i}, {"ok": True}, 1.2)
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=_writer_worker, args=(0,))
    t2 = threading.Thread(target=_writer_worker, args=(1,))
    t3 = threading.Thread(target=_direct_store_worker)
    for t in (t1, t2, t3):
        t.start()
    for t in (t1, t2, t3):
        t.join(timeout=8.0)

    store.flush(timeout=3.0)
    store.close(session_id="sess-0")
    assert errors == []

    with sqlite3.connect(str(db_path)) as conn:
        ev_count = conn.execute("SELECT COUNT(*) FROM telemetry_events").fetchone()[0]
        bug_count = conn.execute("SELECT COUNT(*) FROM telemetry_bug_snapshots").fetchone()[0]
    assert ev_count == 30
    assert bug_count == 6


def test_bug004_telemetry_writer_batch_fallback_and_concurrent_close(tmp_path: Path) -> None:
    db_path = tmp_path / "telemetry_batch.db"
    writer = TelemetryAsyncWriter(db_path, is_test_fn=lambda: False)
    with writer._conn_lock:
        conn = writer.get_connection()
        with conn:
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, val TEXT NOT NULL);")

    writer.enqueue_write(lambda c: c.execute("INSERT INTO items (id, val) VALUES (1, 'ok1')"))
    writer.enqueue_write(lambda c: c.execute("INSERT INTO items (id, val) VALUES (2, NULL)"))
    writer.enqueue_write(lambda c: c.execute("INSERT INTO items (id, val) VALUES (3, 'ok3')"))
    writer.flush(timeout=3.0)

    errs: list[Exception] = []

    def _spam_writes() -> None:
        try:
            for i in range(10, 30):
                writer.enqueue_write(
                    lambda c, idx=i: c.execute("INSERT OR IGNORE INTO items (id, val) VALUES (?, ?)", (idx, f"v{idx}"))
                )
        except Exception as exc:
            errs.append(exc)

    t = threading.Thread(target=_spam_writes)
    t.start()
    time.sleep(0.002)
    writer.close()
    t.join(timeout=5.0)
    assert errs == []

    with sqlite3.connect(str(db_path)) as conn:
        rows = sorted(r[0] for r in conn.execute("SELECT id FROM items").fetchall())
    assert 1 in rows and 3 in rows and 2 not in rows


def test_bug005_playback_refresh_cancels_streamer_and_preserves_continuous_position(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    engine = AudioEngine(base_dir=tmp_path)
    proj = _make_simple_project(tmp_path, sr=engine.sr)
    engine._streamer = MagicMock()

    with engine._pb_lock:
        engine._pb_buffer = np.zeros((engine.sr, 2), dtype=np.float32)
        engine._pb_pos = 1000
        engine._pb_abs_start_ms = 0
        engine._pb_context = {"cursor_ms": 0, "duration_ms": None, "mode": "CONTINUOUS", "line_id": "line-1", "word_id": "w-1", "loop": False}

    res_switch = engine.refresh_active_playback_or_preview(proj, line_id="line-2")
    assert res_switch["mode"] == "MICRO_PREVIEW"
    assert engine._streamer.cancel.call_count >= 1

    captured: dict = {}

    def _fake_play_story(**kwargs):
        captured.update(kwargs)
        return {"ok": True, "cursor_ms": kwargs.get("cursor_ms")}

    monkeypatch.setattr(engine, "play_story_from_cursor", _fake_play_story)
    with engine._pb_lock:
        engine._pb_buffer = np.zeros((engine.sr * 2, 2), dtype=np.float32)
        engine._pb_abs_start_ms = 4000
        engine._pb_pos = int(engine.sr * 0.5)
        engine._pb_context = {"cursor_ms": 0, "duration_ms": None, "mode": "CONTINUOUS", "line_id": "line-1", "word_id": "w-1", "loop": False}

    res_hot = engine.refresh_active_playback_or_preview(proj, line_id="line-1")
    assert res_hot["mode"] == "LIVE_HOT_SWAP"
    assert captured["cursor_ms"] == 4500
    assert captured["preserve_pos_samples"] == 0


def test_bug006_playback_streamer_respects_abs_start_ms_in_continuous_loop(tmp_path: Path) -> None:
    streamer = PlaybackWindowStreamer(initial_chunk_ms=500, next_chunk_ms=1000, max_queued_chunks=4)
    proj = _make_simple_project(tmp_path)
    rendered_starts: list[int] = []
    enqueued_starts: list[int] = []

    class FakeEngine:
        _headless_test_stream_disabled = False
        _pb_context: dict = {}

        def _render_fast_window(self, project, start_ms, dur_ms, realtime_master=True):
            rendered_starts.append(int(start_ms))
            return np.ones((128, 2), dtype=np.float32)

        def _route_and_play_playback_buffer(self, **kwargs):
            return None

        def pending_playback_chunks_count(self, gen_id):
            return 0

        def enqueue_playback_chunk(self, gen_id, buf, chunk_start_ms=0):
            enqueued_starts.append(int(chunk_start_ms))
            if len(enqueued_starts) >= 3:
                streamer.cancel()
                return False
            return True

    fake_eng = FakeEngine()
    streamer.start_continuous(
        engine=fake_eng,
        project=proj,
        abs_start_ms=2000,
        end_ms=3000,
        loop=True,
        enable_background=True,
    )
    if streamer._worker is not None:
        streamer._worker.join(timeout=3.0)

    assert len(enqueued_starts) >= 2
    assert all(ms >= 2000 for ms in rendered_starts), f"Starts regressivos detectados: {rendered_starts}"
    assert enqueued_starts[0] == 2500
    assert enqueued_starts[1] == 2000


def test_bug007_elastic_automation_continuous_vs_chunked_and_no_double_pan(tmp_path: Path) -> None:
    sr = 8000
    engine = AudioEngine(base_dir=tmp_path)
    engine.sr = sr

    sfx_path = tmp_path / "const.wav"
    total_samples = sr * 2
    const_sig = np.full((total_samples, 2), 0.5, dtype=np.float32)
    sf.write(str(sfx_path), const_sig, sr)

    kf = AutomationKeyframe(
        id="kf-1",
        anchor_line_id="line-1",
        offset_ms=500,
        ramp_ms=1000,
        curve="LINEAR",
        target_gain_db=-6.0,
        target_pan=1.0,
    )
    evt = AnchoredEvent(
        id="ev-1",
        scene_id="scene-1",
        name="Vento",
        asset_path=str(sfx_path),
        layer=StemLayer.AMBIENCE,
        gain_db=0.0,
        pan=-1.0,
        fade_in_ms=0,
        fade_out_ms=0,
        automation_keyframes=[kf],
    )
    proj = ProjectModel(
        id="proj-auto",
        title="Auto",
        acts=[
            Act(
                id="act-1",
                title="Ato 1",
                scenes=[
                    Scene(
                        id="scene-1",
                        title="Cena 1",
                        crossfade_ms=0,
                        lines=[
                            DialogueLine(
                                id="line-1",
                                speaker="NARRADOR",
                                text="Teste",
                                start_ms=0,
                                end_ms=2000,
                                words=[WordToken(id="w-1", text="Teste", start_ms=0, end_ms=2000)],
                            )
                        ],
                        scene_events=[evt],
                    )
                ],
            )
        ],
    )

    resolved = resolve_event_keyframes_ms(evt, {"w-1": 0}, {"line-1": 0}, 0, 2000)
    full_out = apply_elastic_automation_to_signal(const_sig, sr, 0.0, -1.0, None, resolved)

    chunk_a = apply_elastic_automation_to_signal(
        const_sig[:sr], sr, 0.0, -1.0, None, resolved, slice_offset_samples=0, total_event_samples=total_samples
    )
    chunk_b = apply_elastic_automation_to_signal(
        const_sig[sr:], sr, 0.0, -1.0, None, resolved, slice_offset_samples=sr, total_event_samples=total_samples
    )
    stitched = np.vstack([chunk_a, chunk_b])
    assert np.allclose(full_out, stitched, atol=1e-5)

    # Verifica ausência de double-panning no render da janela: em t=0 (pan=-1.0), canal L recebe sinal pleno (~0.5) e R ~0.
    win = engine._render_bg_slice_for_window(proj, abs_start_ms=0, v_slice=np.zeros((sr // 2, 2), dtype=np.float32), apply_end_fade=False)
    assert float(np.mean(np.abs(win[:400, 0]))) > 0.40
    assert float(np.mean(np.abs(win[:400, 1]))) < 0.05

    # Presets MOVE_LEFT_TO_RIGHT e MOVE_RIGHT_TO_LEFT com keyframe target_pan não podem sofrer double-panning.
    for move_preset in (SpatialPreset.MOVE_LEFT_TO_RIGHT, SpatialPreset.MOVE_RIGHT_TO_LEFT):
        evt.spatial_preset = move_preset
        evt.pan = 1.0
        kf.target_pan = 1.0
        win_move = engine._render_bg_slice_for_window(proj, abs_start_ms=0, v_slice=np.zeros((sr // 2, 2), dtype=np.float32), apply_end_fade=False)
        assert float(np.mean(np.abs(win_move[:400, 0]))) < 0.05
        assert float(np.mean(np.abs(win_move[:400, 1]))) > 0.40
