"""Testes de regressão para os bugs corrigidos durante a caçada sistemática (Ondas 1-5)."""

from __future__ import annotations

import copy
from pathlib import Path
import shutil
import tempfile
import uuid

import numpy as np
import soundfile as sf
import wx

import backend.main as bm
from backend.engine.dsp_analyzer import DspAnalyzer
from backend.engine.export_service import ExportDelivery, ExportFormat, ExportScope, LufsPreset
from backend.engine.lru_wav_cache import LruWavCache
from backend.engine.subtitle_formatter_policy import build_subtitles_srt, build_subtitles_vtt
from backend.models.project import Act, DialogueLine, ProjectModel, Scene, WordToken
from backend.services.telemetry_models import sanitize_secrets_in_data
from backend.services.telemetry_sqlite_store import TelemetrySqliteStore
from backend.storage import SqliteConnectionManager, SqliteProjectRepository
from ui_wx.controller import StudioController
from ui_wx.focus_guard import is_window_alive, safe_focus


def test_normalize_lufs_silence_does_not_amplify_noise() -> None:
    dsp = DspAnalyzer(sample_rate=44100)
    audio = np.zeros((4410, 2), dtype=np.float32)
    out, gain_db, measured = dsp.normalize_lufs(audio, target_lufs=-16.0)
    assert gain_db == 0.0
    assert np.allclose(out, 0.0)
    assert measured <= -69.5 or not np.isfinite(measured)


def test_lru_wav_cache_returns_isolated_copy() -> None:
    cache = LruWavCache(target_sr=44100, max_bytes=1024 * 1024)
    src = np.ones((128, 2), dtype=np.float32) * 0.25
    cache.put("k1", src)
    got = cache.get("k1")
    assert got is not None
    got[:] = 99.0
    got_again = cache.get("k1")
    assert got_again is not None
    assert np.allclose(got_again, 0.25)


def test_sqlite_roundtrip_persists_muted_and_take_mode_explicit(tmp_path: Path) -> None:
    db_file = tmp_path / "test_roundtrip.db"
    conn_mgr = SqliteConnectionManager(db_file)
    repo = SqliteProjectRepository(conn_mgr)
    line = DialogueLine(
        id="ln-m1",
        speaker="NARRADOR",
        text="Teste mudo",
        start_ms=0,
        end_ms=500,
        muted=True,
        take_mode_explicit="EXCLUSIVE",
        words=[WordToken(id="w-m1", text="Teste", start_ms=0, end_ms=250)],
    )
    proj = ProjectModel(
        id="proj-muted-rt",
        title="Muted Roundtrip",
        selected_act_id=None,
        selected_scene_id=None,
        selected_line_id=None,
        selected_word_id=None,
        acts=[Act(id="act-1", title="Ato 1", scenes=[Scene(id="sc-1", title="Cena 1", lines=[line])])],
    )
    try:
        repo.save_project(proj, slug="muted-roundtrip")
        res = repo.load_project("proj-muted-rt")
        assert res is not None
        loaded, _slug = res
        assert loaded.selected_act_id is None
        assert loaded.selected_scene_id is None
        assert loaded.selected_line_id is None
        assert loaded.selected_word_id is None
        loaded_ln = loaded.acts[0].scenes[0].lines[0]
        assert loaded_ln.muted is True
        assert loaded_ln.take_mode_explicit == "EXCLUSIVE"
    finally:
        for suf in ("", "-wal", "-shm"):
            Path(f"{db_file}{suf}").unlink(missing_ok=True)


def test_muted_line_silenced_in_mix_and_isolated_export(tmp_path: Path) -> None:
    wav_path = tmp_path / "voice.wav"
    sf.write(str(wav_path), np.ones((22050, 2), dtype=np.float32) * 0.5, 44100, subtype="PCM_24")
    ln = DialogueLine(
        id="ln-mute-mix",
        speaker="VITOR",
        text="Olá [sad] mundo // nota interna",
        start_ms=0,
        end_ms=500,
        audio_path=str(wav_path),
        muted=True,
        words=[WordToken(id="w-1", text="Olá", start_ms=0, end_ms=250)],
    )
    proj = ProjectModel(
        id="proj-mute-mix",
        title="Mute Mix",
        acts=[Act(id="act-1", title="Ato 1", scenes=[Scene(id="sc-1", title="Cena 1", lines=[ln])])],
    )
    mixed, _, _ = bm.state.audio_engine.render_full_mix(proj)
    assert float(np.max(np.abs(mixed))) == 0.0

    out_dir = tmp_path / "exports"
    res = bm.state.export_service.export_project(
        proj,
        bm.state.audio_engine,
        scope=ExportScope.ENTIRE_STORY,
        delivery=ExportDelivery.ISOLATED_CHARACTERS,
        audio_format=ExportFormat.WAV_24,
        lufs_preset=LufsPreset.BYPASS,
        output_dir=out_dir,
        sample_rate=48000,
    )
    assert res["ok"] is True
    assert res["files"] == []
    srt = build_subtitles_srt([ln])
    vtt = build_subtitles_vtt([ln])
    assert "[sad]" in srt and "nota interna" not in srt
    assert "WEBVTT" in vtt


def test_scenes_crud_works_in_second_act() -> None:
    orig_proj = copy.deepcopy(bm.state.project)
    try:
        sc1 = Scene(
            id="sc-a1",
            title="Cena Ato 1",
            lines=[DialogueLine(id="l1", speaker="A", text="Um", start_ms=0, end_ms=400, words=[WordToken(id="w1", text="Um", start_ms=0, end_ms=400)])],
        )
        sc2_l1 = DialogueLine(id="l21", speaker="B", text="Dois", start_ms=400, end_ms=800, words=[WordToken(id="w21", text="Dois", start_ms=400, end_ms=800)])
        sc2_l2 = DialogueLine(id="l22", speaker="B", text="Três", start_ms=800, end_ms=1200, words=[WordToken(id="w22", text="Três", start_ms=800, end_ms=1200)])
        sc2 = Scene(id="sc-a2", title="Cena Ato 2", lines=[sc2_l1, sc2_l2])
        bm.state.project = ProjectModel(
            id="proj-multi-act",
            title="Multi Act",
            acts=[Act(id="act-1", title="Ato 1", scenes=[sc1]), Act(id="act-2", title="Ato 2", scenes=[sc2])],
            selected_scene_id="sc-a2",
            selected_line_id="l22",
        )
        res_split = bm.api_split_scene(bm.SceneSplitRequest(line_id="l22", new_scene_title="Ato 2 Parte B"))
        assert res_split["ok"] is True
        assert len(bm.state.project.acts[0].scenes) == 1
        assert len(bm.state.project.acts[1].scenes) == 2

        new_id = res_split["new_scene_id"]
        res_merge = bm.api_merge_scenes(bm.SceneMergeRequest(scene_id="sc-a2", target_scene_id=new_id))
        assert res_merge["ok"] is True
        assert len(bm.state.project.acts[1].scenes) == 1
    finally:
        bm.state.project = orig_proj


def test_controller_record_key_press_int_and_destroyed_window_safe_focus() -> None:
    app = wx.App.Get() or wx.App(False)
    frame = wx.Frame(None)
    btn = wx.Button(frame, label="Temp")
    ctrl = StudioController()
    destroyed = False
    try:
        ctrl.record_key_press(wx.WXK_ESCAPE)
        frame.Destroy()
        destroyed = True
        if app:
            app.Yield()
        assert not is_window_alive(btn)
        safe_focus(btn)
    finally:
        if not destroyed and is_window_alive(frame):
            frame.Destroy()


def test_sanitize_secrets_masks_hex_keys_preserves_word_token_count() -> None:
    hex32 = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
    cleaned = sanitize_secrets_in_data({"xi-api-key": hex32, "word_token_count": 42, "msg": f"api_key={hex32}"})
    assert cleaned["word_token_count"] == 42
    assert hex32 not in str(cleaned["xi-api-key"])
    assert hex32 not in str(cleaned["msg"])


def test_telemetry_retention_protects_bug_markers_and_pinned_even_if_ephemeral(tmp_path: Path) -> None:
    db_file = tmp_path / "telemetry_ret.db"
    store = TelemetrySqliteStore(db_file)
    try:
        for idx in range(4):
            store.ensure_session(f"s_norm_{idx}", started_at_ms=100 + idx, is_ephemeral=0)
        store.ensure_session("s_eph_bug", started_at_ms=200, is_ephemeral=1)
        store.insert_bug_snapshot(session_id="s_eph_bug", note="F12 protegido")
        store.ensure_session("s_eph_pin", started_at_ms=300, is_ephemeral=1, is_pinned=1)
        deleted = store.enforce_retention(max_sessions=1)
        assert deleted == 3
        sessions = {r["session_id"] for r in store.list_sessions(limit=20)} if hasattr(store, "list_sessions") else None
        if sessions is None:
            import contextlib
            import sqlite3
            with contextlib.closing(sqlite3.connect(str(db_file))) as c:
                sessions = {r[0] for r in c.execute("SELECT session_id FROM telemetry_sessions").fetchall()}
        assert "s_eph_bug" in sessions and "s_eph_pin" in sessions
    finally:
        store.close()
        import gc
        gc.collect()
        for suf in ("", "-wal", "-shm"):
            Path(f"{db_file}{suf}").unlink(missing_ok=True)
