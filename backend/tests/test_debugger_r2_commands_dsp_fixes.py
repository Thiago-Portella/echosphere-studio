"""Testes TDD (Fase Red -> Fase Green) da frente R2-B: Comandos Naturais + DSP/VST/Áudio."""

from __future__ import annotations

from pathlib import Path
from typing import List

import numpy as np
import soundfile as sf

import backend.main as bm
from backend.engine.audio_engine import AudioEngine
from backend.engine.scene_bus_render_service import resolve_hierarchical_voice_params
from backend.engine.vst.vst_fx_dsp_dispatch import process_fx_dsp_plugin
from backend.engine.vst_host import VstHostEngine
from backend.models.project import (
    Act,
    DialogueLine,
    ProjectModel,
    Scene,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)


def _write_wav(path: Path, dur_s: float, sr: int = 44100, freq: float = 300.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(sr * dur_s)
    t = np.linspace(0.0, dur_s, n, endpoint=False, dtype=np.float32)
    sig = (0.35 * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
    sf.write(str(path), np.column_stack([sig, sig]), sr)
    return path


def _make_isolated_project(title: str = "Projeto Isolado R2B") -> ProjectModel:
    w1 = WordToken(id="iso-w1", text="Primeira", start_ms=0, end_ms=400)
    w2 = WordToken(id="iso-w2", text="fala", start_ms=420, end_ms=800)
    w3 = WordToken(id="iso-w3", text="Segunda", start_ms=1100, end_ms=1500)
    w4 = WordToken(id="iso-w4", text="fala", start_ms=1520, end_ms=1900)
    t1 = VoiceTrack(id="iso-t1", label="ALICE", speaker="ALICE", enabled=True, pan=0.0, gain_db=0.0)
    t2 = VoiceTrack(id="iso-t2", label="BOB", speaker="BOB", enabled=True, pan=0.0, gain_db=0.0)
    ln1 = DialogueLine(
        id="iso-ln1",
        speaker="ALICE, BOB",
        speakers=["ALICE", "BOB"],
        text="Primeira fala",
        start_ms=0,
        end_ms=800,
        words=[w1, w2],
        voice_tracks=[t1, t2],
        active_track_id="iso-t1",
    )
    ln2 = DialogueLine(
        id="iso-ln2",
        speaker="CARLA",
        speakers=["CARLA"],
        text="Segunda fala",
        start_ms=1100,
        end_ms=1900,
        words=[w3, w4],
    )
    sc1 = Scene(id="iso-sc1", title="Cena Isolada 1", lines=[ln1, ln2], scene_events=[])
    return ProjectModel(
        id="proj-iso-r2b",
        title=title,
        acts=[Act(id="iso-act1", title="Ato 1", scenes=[sc1])],
        voice_cast={
            "ALICE": VoiceCastMember(speaker="ALICE", voice_id="v1", voice_name="Alice", gain_db=0.0),
            "BOB": VoiceCastMember(speaker="BOB", voice_id="v2", voice_name="Bob", gain_db=0.0),
        },
        selected_scene_id="iso-sc1",
        selected_line_id="iso-ln1",
        selected_word_id="iso-w1",
        cursor_ms=0,
    )


def test_bug5_volume_command_character_does_not_contaminate_other_chorus_speakers():
    """Bug 5: `/volume ALICE +6db` em coro não pode contaminar o ganho efetivo de BOB."""
    proj = _make_isolated_project()
    line = proj.acts[0].scenes[0].lines[0]
    trk_alice, trk_bob = line.voice_tracks[0], line.voice_tracks[1]

    res = bm.state.cmd_parser.execute("/volume ALICE +6db", proj)
    assert res["ok"] is True
    assert res["speaker"] == "ALICE"
    assert trk_alice.gain_db == 6.0
    assert trk_bob.gain_db == 0.0
    assert line.gain_db == 0.0

    _, eff_alice = resolve_hierarchical_voice_params(proj, line, "ALICE", trk_alice)
    _, eff_bob = resolve_hierarchical_voice_params(proj, line, "BOB", trk_bob)
    assert eff_alice == 6.0
    assert eff_bob == 0.0


def test_bug6_scene_and_spread_commands_operate_on_passed_project_without_touching_global():
    """Bug 6: `/cena nova`, `/cena dividir`, `/cena fundir` e `/espalhar` devem respeitar `project`."""
    bm.state.open_project("demo")
    global_proj = bm.state.project
    global_scene_ids_before = [sc.id for act in global_proj.acts for sc in act.scenes]
    global_first_line = global_proj.acts[0].scenes[0].lines[0]
    global_pans_before = [(t.id, t.pan) for t in global_first_line.voice_tracks]

    iso = _make_isolated_project()
    iso.selected_line_id = "iso-ln2"
    iso.selected_word_id = "iso-w3"

    # 1) /cena dividir na instância isolada
    res_split = bm.state.cmd_parser.execute("/cena dividir", iso)
    assert res_split["ok"] is True
    assert len(iso.acts[0].scenes) == 2
    assert [sc.id for act in global_proj.acts for sc in act.scenes] == global_scene_ids_before

    # 2) /cena nova na instância isolada
    res_new = bm.state.cmd_parser.execute("/cena nova Cena Extra", iso)
    assert res_new["ok"] is True
    assert len(iso.acts[0].scenes) == 3
    assert any(sc.title == "Cena Extra" for sc in iso.acts[0].scenes)
    assert [sc.id for act in global_proj.acts for sc in act.scenes] == global_scene_ids_before

    # 3) /cena fundir na instância isolada
    res_merge = bm.state.cmd_parser.execute("/cena fundir", iso)
    assert res_merge["ok"] is True
    assert len(iso.acts[0].scenes) == 2
    assert [sc.id for act in global_proj.acts for sc in act.scenes] == global_scene_ids_before

    # 4) /espalhar amplo na fala coro da instância isolada
    iso.selected_scene_id = "iso-sc1"
    iso.selected_line_id = "iso-ln1"
    iso.selected_word_id = "iso-w1"
    res_spread = bm.state.cmd_parser.execute("/espalhar amplo", iso)
    assert res_spread["ok"] is True
    coro_line = iso.acts[0].scenes[0].lines[0]
    assert coro_line.voice_tracks[0].pan == -0.75
    assert coro_line.voice_tracks[1].pan == 0.75
    assert [(t.id, t.pan) for t in global_first_line.voice_tracks] == global_pans_before


def test_bug7_surf_oxy_extreme_nyquist_and_gstereo_negative_side_signal():
    """Bug 7: `surf-oxy` mantém (lo, hi) dentro de (20, sr*0.45) e `gstereo` preserva sinal estéreo com side <= 0."""
    stereo = np.zeros((2048, 2), dtype=np.float32)
    stereo[:, 0] = 0.25 * np.sin(np.linspace(0.0, 20.0, 2048, dtype=np.float32))
    stereo[:, 1] = 0.25 * np.cos(np.linspace(0.0, 20.0, 2048, dtype=np.float32))

    # (a) surf-oxy com wind_sweep_hz extremo em sr=22050 e sr=44100 (espiona Wn passado a _safe_butter)
    for sr_val in (22050, 44100):
        host = VstHostEngine(sample_rate=sr_val)
        captured_wn: List[object] = []
        orig_butter = host._safe_butter

        def _spy_butter(n: int, wn: object, btype: str = "lowpass") -> np.ndarray:
            captured_wn.append((wn, btype))
            return orig_butter(n, wn, btype=btype)

        host._safe_butter = _spy_butter  # type: ignore[method-assign]
        out_surf = process_fx_dsp_plugin(
            host,
            stereo,
            "surf-oxy",
            {"wind_sweep_hz": 20000.0, "surf_level_db": -6.0, "stereo_spread_pct": 100.0, "mix_pct": 50.0},
            was_mono=False,
        )
        assert out_surf.shape == stereo.shape
        assert np.all(np.isfinite(out_surf))
        assert len(captured_wn) == 1
        (lo_hz, hi_hz), btype = captured_wn[0]
        assert btype == "bandpass"
        assert 20.0 < lo_hz < hi_hz < float(sr_val) * 0.45 + 1e-6

    # (b) gstereo / widener quando L - R <= 0 com ao menos uma amostra 0.0 (side.max() == 0.0 mas |side| > 0)
    host_low_sr = VstHostEngine(sample_rate=22050)
    left = np.full(512, 0.1, dtype=np.float32)
    right = np.full(512, 0.5, dtype=np.float32)
    left[0] = 0.2
    right[0] = 0.2
    neg_side_stereo = np.column_stack([left, right])
    expected_mid = 0.5 * (neg_side_stereo[:, 0] + neg_side_stereo[:, 1])
    expected_side = 0.5 * (neg_side_stereo[:, 0] - neg_side_stereo[:, 1]) * 1.5
    expected_out = np.column_stack([expected_mid + expected_side, expected_mid - expected_side])

    for key in ("gstereo", "widener"):
        out_w = process_fx_dsp_plugin(
            host_low_sr,
            neg_side_stereo,
            key,
            {"width_pct": 150.0},
            was_mono=False,
        )
        assert np.all(np.isfinite(out_w))
        assert np.allclose(out_w, expected_out, atol=1e-5)


def test_bug8_multitrack_word_cut_beyond_primary_track_returns_zero_ripple(tmp_path: Path):
    """Bug 8: corte além do fim da faixa primária não pode gerar ripple falso de 20 ms."""
    engine = AudioEngine(base_dir=tmp_path)
    p_short = _write_wav(tmp_path / "prim_short.wav", dur_s=0.3, sr=engine.sr, freq=300.0)
    p_long = _write_wav(tmp_path / "sec_long.wav", dur_s=1.5, sr=engine.sr, freq=420.0)

    w1 = WordToken(id="w-c1", text="Curta", start_ms=0, end_ms=250)
    w2 = WordToken(id="w-c2", text="Estendida", start_ms=600, end_ms=1100)
    w_next = WordToken(id="w-n1", text="Proxima", start_ms=2000, end_ms=2500)

    trk_prim = VoiceTrack(
        id="trk-prim",
        label="ALICE",
        speaker="ALICE",
        enabled=True,
        audio_file_path=str(p_short),
        audio_path=str(p_short),
        duration_ms=300,
        words=[w1.model_copy(deep=True), w2.model_copy(deep=True)],
    )
    trk_sec = VoiceTrack(
        id="trk-sec",
        label="BOB",
        speaker="BOB",
        enabled=True,
        audio_file_path=str(p_long),
        audio_path=str(p_long),
        duration_ms=1500,
        words=[w1.model_copy(deep=True), w2.model_copy(deep=True)],
    )
    ln1 = DialogueLine(
        id="ln-c1",
        speaker="ALICE, BOB",
        speakers=["ALICE", "BOB"],
        text="Curta Estendida",
        start_ms=0,
        end_ms=1500,
        audio_path=str(p_short),
        words=[w1, w2],
        voice_tracks=[trk_prim, trk_sec],
        active_track_id="trk-prim",
    )
    ln2 = DialogueLine(
        id="ln-c2",
        speaker="CARLA",
        speakers=["CARLA"],
        text="Proxima",
        start_ms=2000,
        end_ms=2500,
        words=[w_next],
    )
    proj = ProjectModel(
        id="proj-bug8",
        title="Bug 8",
        acts=[Act(id="a1", title="Ato 1", scenes=[Scene(id="s1", title="Cena 1", lines=[ln1, ln2])])],
        selected_scene_id="s1",
        selected_line_id="ln-c1",
        selected_word_id="w-c2",
    )

    res = engine.delete_word_or_selection_with_ripple(proj, word_id="w-c2")
    assert res["ok"] is True
    assert res["ripple_shift_ms"] == 0
    assert ln2.start_ms == 2000


def test_bug9_restore_original_chorus_takes_restores_audio_path_even_when_words_empty(tmp_path: Path):
    """Bug 9: `_restore_original_chorus_takes` deve restaurar `line.audio_path` mesmo com `active_trk.words == []`."""
    engine = AudioEngine(base_dir=tmp_path)
    orig_p1 = _write_wav(tmp_path / "orig_alice.wav", dur_s=0.6, sr=engine.sr, freq=260.0)
    orig_p2 = _write_wav(tmp_path / "orig_bob.wav", dur_s=0.6, sr=engine.sr, freq=330.0)
    aligned_p1 = _write_wav(tmp_path / "aligned_alice.wav", dur_s=0.6, sr=engine.sr, freq=260.0)
    aligned_p2 = _write_wav(tmp_path / "aligned_bob.wav", dur_s=0.6, sr=engine.sr, freq=330.0)

    w1 = WordToken(id="w-r1", text="Todos", start_ms=0, end_ms=300)
    w2 = WordToken(id="w-r2", text="juntos", start_ms=320, end_ms=600)
    trk1 = VoiceTrack(
        id="t-r1",
        label="ALICE",
        speaker="ALICE",
        enabled=True,
        audio_file_path=str(aligned_p1),
        audio_path=str(aligned_p1),
        unaligned_audio_path=str(orig_p1),
        unaligned_duration_ms=600,
        duration_ms=600,
        words=[],
        unaligned_words=[],
    )
    trk2 = VoiceTrack(
        id="t-r2",
        label="BOB",
        speaker="BOB",
        enabled=True,
        audio_file_path=str(aligned_p2),
        audio_path=str(aligned_p2),
        unaligned_audio_path=str(orig_p2),
        unaligned_duration_ms=600,
        duration_ms=600,
        words=[],
        unaligned_words=[],
    )
    ln = DialogueLine(
        id="ln-r1",
        speaker="ALICE, BOB",
        speakers=["ALICE", "BOB"],
        text="Todos juntos",
        start_ms=0,
        end_ms=600,
        audio_path=str(aligned_p1),
        words=[w1, w2],
        voice_tracks=[trk1, trk2],
        active_track_id="t-r1",
        chorus_alignment_mode="PHRASES",
    )
    proj = ProjectModel(
        id="proj-bug9",
        title="Bug 9",
        acts=[Act(id="a1", title="Ato 1", scenes=[Scene(id="s1", title="Cena 1", lines=[ln])])],
        selected_scene_id="s1",
        selected_line_id="ln-r1",
        selected_word_id="w-r1",
    )

    # Zera explicitamente words após o validador do modelo para simular faixas sem tokens alinhados
    trk1.words = []
    trk1.unaligned_words = []
    trk2.words = []
    trk2.unaligned_words = []

    res = engine._restore_original_chorus_takes(
        proj, ln, [trk1, trk2], list(ln.words), old_end_ms=600, auto_play=False
    )
    assert res["ok"] is True
    assert ln.audio_path == str(orig_p1)
    assert [w.text for w in ln.words] == ["Todos", "juntos"]
