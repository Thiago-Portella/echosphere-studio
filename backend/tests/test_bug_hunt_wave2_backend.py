# Role: policy
"""Testes de regressão (Wave 2 Bug Hunt) para bugs confirmados no backend e runner de testes."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Dict, Tuple

import numpy as np
import pytest

import backend.tests.conftest as test_conftest
from backend.engine.dsp_analyzer import DspAnalyzer, apply_true_peak_limiter, measure_mix_health, measure_true_peak
from backend.engine.export_service import ExportDelivery, ExportFormat, ExportScope, ExportService
from backend.engine.lru_wav_cache import LruWavCache
from backend.engine.scene_mix_cache import SceneMixCache
from backend.engine.spatial_painter import SpatialPainter
from backend.engine.vst_host import VstHostEngine
from backend.models.project import Act, DialogueLine, DuckingProfile, PluginInstance, ProjectModel, Scene, SpatialPreset, VoiceCastMember, VoiceTrack
from backend.storage.app_kv_repository import SqliteAppKvRepository
from backend.storage.sqlite_connection import SqliteConnectionManager


def _make_sample_project(wav_a: str = "a.wav", wav_b: str = "b.wav") -> ProjectModel:
    trk1 = VoiceTrack(id="trk-1", speaker="NARRADOR", audio_file_path=wav_a, enabled=True)
    trk2 = VoiceTrack(id="trk-2", speaker="NARRADOR", audio_file_path=wav_b, enabled=False)
    line = DialogueLine(
        id="line-1",
        speaker="NARRADOR",
        text="Fala de teste",
        start_ms=0,
        end_ms=500,
        voice_tracks=[trk1, trk2],
        active_track_id="trk-1",
    )
    scene = Scene(id="scene-1", title="Cena 1", environment_preset="Quarto Neutro", lines=[line])
    proj = ProjectModel(
        id="proj-bug-hunt",
        title="Bug Hunt",
        acts=[Act(id="act-1", title="Ato 1", scenes=[scene])],
        voice_cast={"NARRADOR": VoiceCastMember(speaker="NARRADOR", voice_id="v1", voice_name="Voz 1")},
    )
    return proj


def test_bug0_dev_runner_isolates_cache_sensitive_suites_from_parallel_shards() -> None:
    import tools.dev as dev_runner

    all_files = sorted(
        p.relative_to(dev_runner.ROOT_DIR).as_posix()
        for p in (dev_runner.ROOT_DIR / "backend" / "tests").glob("test_*.py")
    )
    parallel_shards, serial_groups = dev_runner.build_test_execution_plan(all_files)
    parallel_flat = {f for shard in parallel_shards for f in shard}

    cache_sensitive = {
        "backend/tests/test_challenger_m2_2_generation_adversarial.py",
        "backend/tests/test_challenger_m2_2_multitrack_splicing.py",
        "backend/tests/test_challenger_m2_empirical_adversarial.py",
        "backend/tests/test_challenger_m3_2_ripple_anchors.py",
        "backend/tests/test_round_nov_selection_insert_segment.py",
    }
    assert parallel_flat.isdisjoint(cache_sensitive)
    serial_flat = {f for grp in serial_groups for f in grp}
    assert cache_sensitive.issubset(serial_flat)
    assert "backend/tests/test_bug_hunt_ui_regressions.py" in dev_runner.WX_SERIAL_SUITES


def test_bug1_kv_repo_delete_config_and_conftest_cleans_absent_favorites(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mgr = SqliteConnectionManager(tmp_path / "app.db")
    repo = SqliteAppKvRepository(mgr)
    repo.set_config("voice_favorites_v1", {"ids": ["v1"]})
    repo.delete_config("voice_favorites_v1")
    assert repo.get_config("voice_favorites_v1", default=None) is None

    state_kv = test_conftest.state.project_service.kv_repo
    had_orig = state_kv.get_config("voice_favorites_v1", default=None)
    monkeypatch.setattr(test_conftest, "_ORIG_VOICE_FAVORITES_CFG", None)
    try:
        state_kv.set_config("voice_favorites_v1", {"leaked_by_test": True})
        test_conftest.perform_disk_hygiene()
        assert state_kv.get_config("voice_favorites_v1", default=None) is None
    finally:
        if had_orig is not None:
            state_kv.set_config("voice_favorites_v1", had_orig)
        elif hasattr(state_kv, "delete_config"):
            state_kv.delete_config("voice_favorites_v1")


def test_bug2_scene_mix_cache_signature_reflects_env_and_line_routing() -> None:
    proj = _make_sample_project()
    scene = proj.acts[0].scenes[0]
    line = scene.lines[0]
    cache = SceneMixCache()
    base_sig = cache.compute_scene_signature(proj, scene)

    scene.environment_preset = "Caverna Grande"
    assert cache.compute_scene_signature(proj, scene) != base_sig
    scene.environment_preset = "Quarto Neutro"

    line.active_track_id = "trk-2"
    assert cache.compute_scene_signature(proj, scene) != base_sig
    line.active_track_id = "trk-1"

    line.is_multi_track = True
    assert cache.compute_scene_signature(proj, scene) != base_sig
    line.is_multi_track = False

    line.take_mode_explicit = "SIMULTANEOUS"
    assert cache.compute_scene_signature(proj, scene) != base_sig
    line.take_mode_explicit = "EXCLUSIVE"

    line.chorus_alignment_mode = "AUTO_ALIGN"
    assert cache.compute_scene_signature(proj, scene) != base_sig
    line.chorus_alignment_mode = "FREE"

    line.spatial_explicitly_set = True
    assert cache.compute_scene_signature(proj, scene) != base_sig
    line.spatial_explicitly_set = False

    line.voice_tracks[0].spatial_preset = "LEFT_FAR"
    assert cache.compute_scene_signature(proj, scene) != base_sig


def test_bug3_dsp_and_lru_cache_sanitize_nan_and_inf() -> None:
    buf_nan = np.array([[0.5, np.nan], [0.25, 0.25]], dtype=np.float32)
    tp_lin, tp_db = measure_true_peak(buf_nan, 44100)
    assert math.isfinite(tp_lin) and math.isfinite(tp_db) and tp_lin >= 0.45

    buf_mix = np.array([[0.2, np.nan], [np.inf, -np.inf]], dtype=np.float32)
    limited = apply_true_peak_limiter(buf_mix, fs=44100, ceiling_dbtp=-1.0)
    assert np.all(np.isfinite(limited))

    health = measure_mix_health(buf_nan.repeat(2048, axis=0), np.zeros((4096, 2), dtype=np.float32))
    assert all(math.isfinite(float(health[k])) for k in ("integrated_lufs", "true_peak_db", "headroom_db", "voice_masking_percent"))

    cache = LruWavCache(target_sr=44100, max_bytes=1024 * 1024)
    cache.put("bad.wav", buf_mix)
    got = cache.get("bad.wav")
    assert got is not None and np.all(np.isfinite(got))


def test_bug4_export_four_stems_handles_none_cached_buses(tmp_path: Path) -> None:
    proj = _make_sample_project()
    n_samples = 4410
    voice_bus = np.full((n_samples, 2), 0.1, dtype=np.float32)
    bg_bus = np.full((n_samples, 2), 0.05, dtype=np.float32)
    master = voice_bus + bg_bus

    class _FakeAudioEngine:
        sr = 44100
        _cached_sr = 44100
        _cached_voice_bus = voice_bus
        _cached_bg_bus = bg_bus
        _cached_sfx_bus = None
        _cached_amb_bus = None
        _cached_music_bus = None

        def render_full_mix(self, project: ProjectModel, export_filename: Any = None) -> Tuple[np.ndarray, np.ndarray, Dict[str, Any]]:
            return master.copy(), np.zeros_like(master), {"sr": 44100, "duration_ms": 100}

    svc = ExportService(base_dir=tmp_path, sample_rate=44100)
    res = svc.export_project(
        project=proj,
        audio_engine=_FakeAudioEngine(),
        scope=ExportScope.ENTIRE_STORY,
        delivery=ExportDelivery.FOUR_STEMS,
        audio_format=ExportFormat.WAV_24,
        export_subtitles=False,
        output_dir=tmp_path / "out",
    )
    assert res["ok"] is True


def test_bug5_vst_host_pitch_resample_studiofadeout_and_native_nan(monkeypatch: pytest.MonkeyPatch) -> None:
    vst = VstHostEngine(sample_rate=44100)
    out_single = vst._process_single_plugin(
        np.ones((1, 2), dtype=np.float32),
        PluginInstance(instance_id="inst-fade", plugin_id="studiofadeout", name="Fade", params={"fade_tail_pct": 50.0}),
    )
    assert out_single.shape == (1, 2) and np.all(np.isfinite(out_single))

    out_extreme = vst._pitch_resample(np.ones(32, dtype=np.float32), 1e6)
    assert out_extreme.shape == (32,) and np.all(np.isfinite(out_extreme))

    inst = PluginInstance(instance_id="inst-nat", plugin_id="native-bad", name="BadNative", plugin_type="VST3", native_path="dummy.vst3")
    monkeypatch.setattr(vst, "_process_single_plugin", lambda audio, _i: np.full((audio.shape[0], 2), np.nan, dtype=np.float32))
    out_chain, _ = vst.process_chain_with_auto_gain(np.full(64, 0.25, dtype=np.float32), [inst])
    assert out_chain.shape == (64,) and np.all(np.isfinite(out_chain))


def test_bug13a_dsp_analyzer_sanitizes_nan_and_inf() -> None:
    dsp = DspAnalyzer(sample_rate=44100)
    t = np.arange(44100, dtype=np.float32) / 44100.0
    clean = (0.25 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    clean_lufs = dsp.measure_integrated_lufs(clean)
    bad = clean.copy()
    bad[100], bad[101], bad[102] = np.nan, np.inf, -np.inf
    assert abs(dsp.measure_integrated_lufs(bad) - clean_lufs) < 1.0
    ms, pk, rms = dsp.detect_sync_point_ms(bad, 44100)
    assert isinstance(ms, int) and math.isfinite(pk) and math.isfinite(rms)
    assert np.all(np.isfinite(dsp.apply_eq_band_solo(bad, 1000.0)))
    assert np.all(np.isfinite(dsp.apply_eq_band_solo(np.column_stack([bad, bad]), 1000.0)))
    burst = np.zeros(44100, dtype=np.float32)
    burst[22050:26460] = 0.8 * np.sin(2.0 * np.pi * 2500.0 * t[:4410])
    burst_bad = burst.copy()
    burst_bad[100], burst_bad[101], burst_bad[102] = np.nan, np.inf, -np.inf
    assert len(dsp.analyze_semantic_xray(burst_bad, "line-1")) >= 1
    assert 0 <= dsp.find_nearest_zero_crossing(bad, 101) < len(bad)


def test_bug13b_spatial_painter_sanitizes_nan_and_inf() -> None:
    painter = SpatialPainter(sample_rate=44100)
    t = np.arange(4410, dtype=np.float32) / 44100.0
    mono = (0.2 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    mono[10], mono[20], mono[30] = np.nan, np.inf, -np.inf
    stereo = np.column_stack([mono, mono])
    for preset in SpatialPreset:
        assert np.all(np.isfinite(painter.apply_spatial_preset(stereo, preset))), preset
    voice = np.column_stack([np.full(4410, 0.3, dtype=np.float32), np.full(4410, 0.3, dtype=np.float32)])
    voice[5], voice[6] = np.nan, np.inf
    assert np.all(np.isfinite(painter.apply_spectral_auto_ducking(stereo, voice, DuckingProfile(enabled=True))))
    assert np.all(np.isfinite(painter.apply_spectral_auto_ducking(stereo, voice, DuckingProfile(enabled=False))))
