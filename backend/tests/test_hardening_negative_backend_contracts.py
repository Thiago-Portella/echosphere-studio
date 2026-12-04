# Role: test
"""Onda 2: Testes de caminhos negativos e contratos de erro do backend (DSP, SQLite, DPAPI, Parser e Serviços)."""

from __future__ import annotations

import copy
import json
import math
import sqlite3
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi import HTTPException

from backend.engine.audio.cleanup_clip_dsp_policy import (
    apply_clip_gain_to_buffer,
    attenuate_breath_markers,
    compute_clip_gain_slice,
    trim_pause_segment_zero_crossing,
)
from backend.engine.audio.waveform_splice_policy import (
    apply_fade_edges_stereo,
    build_split_monitor_buf,
    ensure_finite_stereo_f32,
    find_quiet_zero_crossing,
    resample_for_stream,
    sanitize_sample_index,
    splice_word_cut_waveform,
    synth_fallback_tone,
)
from backend.engine.audio_engine import AudioEngine
from backend.engine.dialogue_leveler_policy import (
    apply_pronunciation_lexicon,
    comp_word_range_between_takes,
    compute_dramatic_auto_level_gain,
    splice_intra_line_word_pause,
)
from backend.engine.dsp.loudness_lufs_policy import (
    measure_integrated_lufs_for_sr,
    normalize_lufs_for_sr,
)
from backend.engine.sfx_surgical_dsp_policy import (
    apply_surgical_sfx_transform,
    build_sfx_sidechain_duck_envelope,
)
from backend.engine.true_peak_limiter_policy import (
    apply_true_peak_limiter_blockwise,
    coerce_stereo_f32,
    measure_true_peak_blockwise,
)
from backend.models.project import Act, DialogueLine, ProjectModel, Scene, StemLayer, WordToken
from backend.routes import live_state as live_state_mod
from backend.routes.schemas_elevenlabs_vst import (
    AddPluginRequest,
    PluginParamUpdateRequest,
    VstBypassRequest,
    VstRemovePluginRequest,
)
from backend.routes.vst_plugins_service import (
    add_plugin_to_layer_impl,
    bypass_plugin_impl,
    remove_plugin_from_layer_impl,
    update_plugin_param_impl,
)
from backend.services.command_parser import NaturalCommandParser
from backend.services.dpapi_vault import dpapi_decrypt, load_api_key_from_config
from backend.services.project_service import ProjectStorageService
from backend.services.sfx_clipboard_service import (
    CLIPBOARD_SFX_PREFIX,
    clone_anchored_event_to_word,
    deserialize_sfx_clipboard,
    extract_audio_paths_from_text,
    import_external_sfx_to_workspace,
    paste_from_clipboard_payload,
)
from backend.services.sfx_librarian import SfxLibrarianService
from backend.storage.project_repository import SqliteProjectRepository
from backend.storage.sqlite_connection import SqliteConnectionManager


def _make_minimal_project(project_id: str = "proj-neg-test") -> ProjectModel:
    w1 = WordToken(id="w-1", text="Ola", start_ms=0, end_ms=400)
    w2 = WordToken(id="w-2", text="mundo", start_ms=600, end_ms=1100)
    line = DialogueLine(
        id="line-1",
        speaker="NARRADOR",
        text="Ola mundo",
        start_ms=0,
        end_ms=1100,
        words=[w1, w2],
    )
    scene = Scene(id="scene-1", title="Cena 1", lines=[line])
    act = Act(id="act-1", title="Ato 1", scenes=[scene])
    return ProjectModel(
        id=project_id,
        title="Projeto Negativo",
        acts=[act],
        selected_act_id="act-1",
        selected_scene_id="scene-1",
        selected_line_id="line-1",
        selected_word_id="w-1",
    )


def _poisoned_stereo(n: int = 2048) -> np.ndarray:
    t = np.linspace(0.0, 0.05, n, dtype=np.float32)
    sig = 0.3 * np.sin(2.0 * np.pi * 440.0 * t)
    buf = np.column_stack([sig, sig]).astype(np.float32)
    buf[10, 0] = np.nan
    buf[20, 1] = np.inf
    buf[30, 0] = -np.inf
    return buf


# =====================================================================
# 1. DSP & Áudio — Fronteiras, NaN/±Inf, 0 frames, mono vs 3+ canais
# =====================================================================


def test_waveform_splice_policy_sanitizes_nan_inf_empty_channels_and_inverted_cuts() -> None:
    poisoned = _poisoned_stereo(4410)
    empty = np.zeros((0, 2), dtype=np.float32)
    mono_1d = np.array([0.1, np.nan, np.inf, -np.inf, 0.2], dtype=np.float32)
    quad_4ch = np.full((128, 4), 0.25, dtype=np.float32)
    quad_4ch[5, 0] = np.nan

    assert ensure_finite_stereo_f32(mono_1d).shape == (5, 2)
    assert np.all(np.isfinite(ensure_finite_stereo_f32(mono_1d)))
    assert ensure_finite_stereo_f32(quad_4ch).shape == (128, 2)
    assert np.all(np.isfinite(ensure_finite_stereo_f32(quad_4ch)))

    faded_empty = apply_fade_edges_stereo(empty, fade_ms=10.0, sr=44100)
    assert faded_empty.shape == (0, 2)
    faded_bad = apply_fade_edges_stereo(poisoned, fade_ms=float("nan"), sr=0)
    assert np.all(np.isfinite(faded_bad))

    assert find_quiet_zero_crossing(empty, target_samp=100, sr=44100) == 0
    zc_idx = find_quiet_zero_crossing(poisoned, target_samp=999999, sr=44100, search_ms=float("inf"))
    assert 0 <= zc_idx <= poisoned.shape[0]

    assert sanitize_sample_index(float("nan"), max_index=100, default=7) == 7
    assert sanitize_sample_index(float("inf"), max_index=100, default=0) == 100
    assert sanitize_sample_index(float("-inf"), max_index=100, default=50) == 0

    res_empty = resample_for_stream(empty, src_sr=44100, dst_sr=48000)
    assert res_empty.shape == (0, 2)
    res_poison = resample_for_stream(poisoned, src_sr=44100, dst_sr=48000)
    assert res_poison.shape[1] == 2 and np.all(np.isfinite(res_poison))

    mon = build_split_monitor_buf(poisoned, src_sr=44100, dst_sr=44100)
    assert mon.shape == poisoned.shape and np.all(np.isfinite(mon))

    tone = synth_fallback_tone(sr=-1, dur_sec=float("nan"), freq_hz=float("inf"), amp=float("-inf"))
    assert tone.ndim == 2 and tone.shape[1] == 2 and np.all(np.isfinite(tone))

    spliced_empty, orig_ms, new_ms = splice_word_cut_waveform(empty, 100, 200, sr=44100)
    assert spliced_empty.shape[1] == 2 and np.all(np.isfinite(spliced_empty))
    assert orig_ms >= 50 and new_ms >= 50

    spliced_inv, _, _ = splice_word_cut_waveform(poisoned, cut_start_s=3000, cut_end_s=1000, sr=44100)
    assert spliced_inv.shape[1] == 2 and np.all(np.isfinite(spliced_inv))

    spliced_oob, _, _ = splice_word_cut_waveform(poisoned, cut_start_s=-500, cut_end_s=999999, sr=44100)
    assert spliced_oob.shape[1] == 2 and np.all(np.isfinite(spliced_oob))


def test_loudness_lufs_and_true_peak_limiter_handle_corrupt_empty_and_multichannel() -> None:
    empty = np.zeros((0, 2), dtype=np.float32)
    poisoned = _poisoned_stereo(22050)
    mono = np.sin(2.0 * np.pi * 440.0 * np.linspace(0.0, 0.5, 22050, dtype=np.float32)) * 2.5
    mono[100] = np.nan
    mono[200] = np.inf
    surround_5ch = np.full((22050, 5), 0.2, dtype=np.float32)
    surround_5ch[50, 1] = -np.inf

    assert measure_integrated_lufs_for_sr(empty, sr_default=44100) == -70.0
    lufs_poison = measure_integrated_lufs_for_sr(poisoned, sr_default=44100)
    assert math.isfinite(lufs_poison)
    lufs_5ch = measure_integrated_lufs_for_sr(surround_5ch, sr_default=44100)
    assert math.isfinite(lufs_5ch)

    norm_empty, gain_e, final_e = normalize_lufs_for_sr(empty, sr_default=44100, target_lufs=-16.0)
    assert norm_empty.size == 0 and gain_e == 0.0 and final_e == -70.0

    norm_poison, gain_p, final_p = normalize_lufs_for_sr(
        poisoned, sr_default=44100, target_lufs=float("nan"), ceiling_dbtp=float("inf")
    )
    assert np.all(np.isfinite(norm_poison)) and gain_p == 0.0 and math.isfinite(final_p)

    stereo_5ch, _, orig_ch = coerce_stereo_f32(surround_5ch)
    assert stereo_5ch.shape == (22050, 2) and orig_ch == 5 and np.all(np.isfinite(stereo_5ch))

    tp_lin_e, tp_db_e = measure_true_peak_blockwise(empty, fs=44100)
    assert tp_lin_e == 0.0 and tp_db_e == -96.0

    limited_mono = apply_true_peak_limiter_blockwise(mono, ceiling_dbtp=-1.0, fs=44100)
    assert limited_mono.ndim == 1 and np.all(np.isfinite(limited_mono))
    _, tp_after_db = measure_true_peak_blockwise(limited_mono, fs=44100)
    assert tp_after_db <= -0.9

    limited_empty = apply_true_peak_limiter_blockwise(empty, ceiling_dbtp=-1.0, fs=44100)
    assert limited_empty.shape == (0, 2)


def test_sfx_surgical_dsp_policy_rejects_nonfinite_and_inverted_trims() -> None:
    empty = np.zeros((0, 2), dtype=np.float32)
    poisoned = _poisoned_stereo(4410)
    tri_3ch = np.full((4410, 3), 0.3, dtype=np.float32)
    tri_3ch[12, 0] = np.nan

    out_empty = apply_surgical_sfx_transform(empty, sample_rate=44100)
    assert out_empty.shape == (0, 2)

    out_inv = apply_surgical_sfx_transform(
        poisoned,
        sample_rate=44100,
        trim_start_ms=80,
        trim_end_ms=20,
        reverse=True,
        speed_ratio=float("nan"),
        pitch_semitones=float("inf"),
        fade_in_ms=5000,
        fade_out_ms=5000,
        fade_curve="INVALID_CURVE",
    )
    assert out_inv.shape[1] == 2 and np.all(np.isfinite(out_inv))
    assert float(np.max(np.abs(out_inv))) <= 0.9801

    out_3ch = apply_surgical_sfx_transform(tri_3ch, sample_rate=44100, pitch_semitones=3.0, speed_ratio=1.2)
    assert out_3ch.shape[1] == 2 and np.all(np.isfinite(out_3ch))

    env_empty = build_sfx_sidechain_duck_envelope(empty, sample_rate=44100, duck_db=-6.0)
    assert env_empty.shape == (0, 1)

    env_poison = build_sfx_sidechain_duck_envelope(poisoned, sample_rate=44100, duck_db=float("nan"))
    assert env_poison.shape == (poisoned.shape[0], 1) and np.all(np.isfinite(env_poison))


def test_dialogue_leveler_and_cleanup_clip_policies_negative_boundaries() -> None:
    assert apply_pronunciation_lexicon("", {"a": "b"}) == ""
    assert apply_pronunciation_lexicon("[whispers] teste", {"whispers": "errado"}) == "[whispers] teste"

    gain = compute_dramatic_auto_level_gain(
        measured_lufs=float("nan"),
        target_lufs=float("inf"),
        text_with_tags="[whispers]",
        distance_pct=float("-inf"),
        current_gain_db=float("nan"),
    )
    assert math.isfinite(gain) and -24.0 <= gain <= 18.0

    words = [
        WordToken(id="w-1", text="Um", start_ms=0, end_ms=300),
        WordToken(id="w-2", text="Dois", start_ms=500, end_ms=800),
    ]
    empty = np.zeros((0, 2), dtype=np.float32)
    poisoned = _poisoned_stereo(44100)

    out_e, w_e, applied_e = splice_intra_line_word_pause(empty, words, 0, target_word_idx=1, delta_ms=200)
    assert out_e.shape == (0, 2) and applied_e == 0 and len(w_e) == 2

    out_oob, _, applied_oob = splice_intra_line_word_pause(poisoned, words, 0, target_word_idx=99, delta_ms=200)
    assert np.all(np.isfinite(out_oob)) and applied_oob == 0

    comp_empty, comp_w = comp_word_range_between_takes(empty, words, poisoned, words, 0, 0, 1)
    assert comp_empty.shape == (0, 2) and len(comp_w) == 2

    comp_inv, _ = comp_word_range_between_takes(poisoned, words, poisoned, words, 0, start_word_idx=5, end_word_idx=0)
    assert comp_inv.shape[1] == 2 and np.all(np.isfinite(comp_inv))

    att_empty, mod_e = attenuate_breath_markers(empty, [(10, 50)], -12.0, sr=44100)
    assert att_empty.shape == (0, 2) and mod_e is False

    att_inv, _ = attenuate_breath_markers(poisoned, [(500, 100)], attenuation_db=float("nan"), sr=44100)
    assert np.all(np.isfinite(att_inv))

    trimmed_inv, cut_ms = trim_pause_segment_zero_crossing(poisoned, cut_s_ms=500, cut_e_ms=100, sr=44100)
    assert cut_ms == 0 and np.all(np.isfinite(trimmed_inv))

    assert compute_clip_gain_slice(empty, 10, 20, sr=44100) == (0, 0, 0)
    clipped = apply_clip_gain_to_buffer(poisoned, rel_s_ms=800, rel_e_ms=200, gain_lin=float("inf"), sr=44100)
    assert clipped.shape == poisoned.shape and np.all(np.isfinite(clipped))


# =====================================================================
# 2. Persistência SQLite, Backup/Import & DPAPI
# =====================================================================


def test_project_backup_io_rejects_corrupt_json_invalid_schema_and_missing_backups(tmp_path: Path) -> None:
    svc = ProjectStorageService(base_dir=tmp_path)
    proj, _, _ = svc.create_new_project("Teste Backup Negativo")

    truncated = tmp_path / "truncated.echo.json"
    truncated.write_text('{"id": "proj-x", "title": "Incompleto"', encoding="utf-8")
    with pytest.raises(ValueError, match="corrompido ou em formato inválido"):
        svc.import_project_from_json_file(truncated)

    invalid_schema = tmp_path / "invalid_schema.echo.json"
    invalid_schema.write_text(json.dumps({"acts": "nao-eh-lista", "sample_rate": "abc"}), encoding="utf-8")
    with pytest.raises(ValueError, match="corrompido ou em formato inválido"):
        svc.import_project_from_json_file(invalid_schema)

    with pytest.raises(FileNotFoundError):
        svc.restore_backup(proj, target_backup="bkp-inexistente-9999")

    with pytest.raises(FileNotFoundError):
        svc.open_project("../../evil.echo.json")

    demo_proj, demo_path, _ = svc.open_project("demo")
    assert demo_proj.id == "proj-echosphere-demo" and demo_path is None
    assert svc.auto_save(demo_proj, force=True) is None


def test_sqlite_repository_and_connection_manager_negative_contracts(tmp_path: Path) -> None:
    db_path = tmp_path / "isolated.db"
    conn_mgr = SqliteConnectionManager(db_path)
    repo = SqliteProjectRepository(conn_mgr)

    assert repo.load_project_exact("id-inexistente") is None
    assert repo.load_project("slug-inexistente") is None
    assert repo.load_project_exact("") is None
    assert repo.project_exists_exact("id-inexistente") is False
    assert repo.delete_project("id-inexistente") is False

    corrupt_db = tmp_path / "corrupt.db"
    corrupt_db.write_bytes(b"\xde\xad\xbe\xef" * 1024 + b"NOT_A_VALID_SQLITE_FILE")
    with pytest.raises(sqlite3.DatabaseError):
        SqliteConnectionManager(corrupt_db)


def test_dpapi_vault_corrupted_ciphertexts_and_config_fail_safely(tmp_path: Path) -> None:
    assert dpapi_decrypt("") == ""
    assert dpapi_decrypt("b64:!!!not-valid-base64!!!") == ""
    assert dpapi_decrypt("dpapi:v1:!!!not-valid-base64!!!") == ""
    assert dpapi_decrypt("dpapi:v1:AAAA") == ""

    bad_json = tmp_path / "bad_creds.json"
    bad_json.write_text("{corrupt json", encoding="utf-8")
    assert load_api_key_from_config(bad_json) == ""

    non_dict = tmp_path / "list_creds.json"
    non_dict.write_text('["not", "a", "dict"]', encoding="utf-8")
    assert load_api_key_from_config(non_dict) == ""

    assert load_api_key_from_config(tmp_path / "does_not_exist.json") == ""


# =====================================================================
# 3. Parser Natural & Rotas/Serviços Mutadores
# =====================================================================


def test_command_parser_negative_inputs_do_not_mutate_project(tmp_path: Path) -> None:
    engine = AudioEngine(base_dir=tmp_path)
    librarian = SfxLibrarianService(base_dir=tmp_path)
    parser = NaturalCommandParser(audio_engine=engine, sfx_librarian=librarian, telemetry=None)
    project = _make_minimal_project()
    before_dump = project.model_dump()

    for raw_cmd in (
        "",
        "   ",
        "/",
        "/comando_completamente_inexistente_xyz",
        "/ir 999999",
        "/sfx inexistente_xyz.wav -9999s",
        "/volume +3dB PersonagemFantasma",
    ):
        res = parser.execute(raw_cmd, project)
        assert res["ok"] is False
        assert isinstance(res.get("spoken"), str) and len(res["spoken"]) > 0
        assert project.model_dump() == before_dump

    # /pausa abc em projeto sem falas selecionadas deve falhar sem mutação
    empty_proj = ProjectModel(id="proj-empty", title="Vazio", acts=[Act(id="a1", title="A1", scenes=[Scene(id="s1", title="S1", lines=[])])])
    empty_before = empty_proj.model_dump()
    res_pause = parser.execute("/pausa abc", empty_proj)
    assert res_pause["ok"] is False
    assert empty_proj.model_dump() == empty_before

    # /volume +9999dB deve respeitar estritamente o teto MAX_GAIN_DB (sem estourar)
    res_vol = parser.execute("/volume +9999dB", project)
    assert res_vol["ok"] is True
    assert res_vol["gain_db"] <= AudioEngine.MAX_GAIN_DB


def test_vst_plugins_service_negative_contracts_raise_or_reject_without_leaking_undo() -> None:
    orig_project = live_state_mod.project
    orig_path = live_state_mod.current_project_path
    orig_undo = copy.deepcopy(live_state_mod.undo_stack)
    orig_redo = copy.deepcopy(live_state_mod.redo_stack)
    try:
        live_state_mod.project = _make_minimal_project("proj-vst-neg")
        live_state_mod.current_project_path = None
        live_state_mod.undo_stack = []
        live_state_mod.redo_stack = []

        with pytest.raises(HTTPException) as exc_400:
            add_plugin_to_layer_impl(
                AddPluginRequest(plugin_id="eq_vocal", target_type="INVALID_TARGET", target_id="x")
            )
        assert exc_400.value.status_code == 400
        assert live_state_mod.undo_stack == []

        with pytest.raises(HTTPException) as exc_404:
            add_plugin_to_layer_impl(
                AddPluginRequest(plugin_id="eq_vocal", target_type="LINE", target_id="line-inexistente-999")
            )
        assert exc_404.value.status_code == 404
        assert live_state_mod.undo_stack == []

        res_upd = update_plugin_param_impl(
            PluginParamUpdateRequest(
                target_type="LINE",
                target_id="line-inexistente-999",
                instance_id="inst-x",
                param_id="gain",
                value=1.0,
            )
        )
        assert res_upd["ok"] is False

        res_byp = bypass_plugin_impl(
            VstBypassRequest(target_type="LINE", target_id="line-inexistente-999", instance_id="inst-x")
        )
        assert res_byp["ok"] is False

        res_rem = remove_plugin_from_layer_impl(
            VstRemovePluginRequest(target_type="LINE", target_id="line-inexistente-999", instance_id="inst-x")
        )
        assert res_rem["ok"] is False
        assert live_state_mod.undo_stack == []
    finally:
        live_state_mod.project = orig_project
        live_state_mod.current_project_path = orig_path
        live_state_mod.undo_stack = orig_undo
        live_state_mod.redo_stack = orig_redo


def test_sfx_clipboard_and_librarian_negative_contracts(tmp_path: Path) -> None:
    librarian = SfxLibrarianService(base_dir=tmp_path)
    engine = AudioEngine(base_dir=tmp_path)
    project = _make_minimal_project("proj-sfx-neg")

    with pytest.raises(FileNotFoundError):
        librarian.inspect_audio_file(tmp_path / "missing_sound.wav")

    bad_ext = tmp_path / "not_audio.txt"
    bad_ext.write_text("hello", encoding="utf-8")
    with pytest.raises(ValueError, match="não suportado"):
        librarian.inspect_audio_file(bad_ext)

    corrupt_wav = tmp_path / "corrupt.wav"
    corrupt_wav.write_bytes(b"RIFF\x00\x00\x00\x00CORRUPT_AUDIO_PAYLOAD")
    with pytest.raises(sf.LibsndfileError):
        librarian.inspect_audio_file(corrupt_wav)

    assert librarian.get_by_id("") is None
    assert librarian.get_by_id("sfx-id-inexistente-999") is None
    assert librarian.resolve_sfx_reference("") is None
    assert librarian.resolve_sfx_reference("som_totalmente_inexistente_xyz") is None

    with pytest.raises(FileNotFoundError):
        import_external_sfx_to_workspace(tmp_path / "missing_import.wav", tmp_path)

    with pytest.raises(ValueError, match="não suportado"):
        import_external_sfx_to_workspace(bad_ext, tmp_path)

    assert deserialize_sfx_clipboard(None) is None
    assert deserialize_sfx_clipboard(CLIPBOARD_SFX_PREFIX + "{json-quebrado") is None
    assert deserialize_sfx_clipboard(CLIPBOARD_SFX_PREFIX + json.dumps({"name": "sem_asset"})) is None
    assert extract_audio_paths_from_text(str(tmp_path / "inexistente.wav")) == []

    cloned, spoken = clone_anchored_event_to_word(project, engine, {"name": "Sem Asset"})
    assert cloned is None and ("inválido" in spoken.lower() or "não possui" in spoken.lower())

    res_paste = paste_from_clipboard_payload(
        project,
        engine,
        librarian,
        tmp_path,
        file_paths=[str(tmp_path / "nope.wav")],
        raw_text="texto comum sem audio",
        auto_preview=False,
    )
    assert res_paste["ok"] is False and res_paste["kind"] == "EMPTY"
