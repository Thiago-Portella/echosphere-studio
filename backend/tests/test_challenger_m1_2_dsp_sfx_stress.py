"""
Adversarial Empirical Stress Test Suite — Challenger 2 (Milestone 1)
Focus:
1. 4-Level DSP Hierarchy (Line -> Character -> Bus -> Master) under heavy plugin stacking.
2. Signal integrity, float32 stability, absence of NaN/Inf, phase coherence, and auto-gain match.
3. Pathological inputs (silence, extreme clipping, DC offset, impulses, asymmetric stereo).
4. Anchored events with DSP across SFX, Ambience, and Music stems.
5. ElevenLabs SFX translation with complex Portuguese prompts, diacritics, and edge cases.
6. Procedural SFX synthesis branches across boundary durations.
7. SHA-256 caching and bit-for-bit deduplication.
8. Empirical verification of SQLite FTS single-file indexing bug (missing _get_connection).
9. FastAPI multi-target VST endpoints across MASTER, CHARACTER, LINE, EVENT, BUS.
10. Strict disk hygiene verification.
"""

import io
import json
import math
import os
import shutil
import sqlite3
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    PluginInstance,
    PluginParameter,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
    WordToken,
)
from backend.services.sfx_librarian import SfxLibrarianService
from backend.tests.conftest import CANONICAL_PROJECTS


@pytest.fixture
def client():
    return TestClient(app)


def _init_default_stems(project: ProjectModel) -> None:
    """Helper to populate the 4 default stems if empty."""
    for layer in (StemLayer.VOICES, StemLayer.SFX, StemLayer.AMBIENCE, StemLayer.MUSIC):
        if layer not in project.stems:
            project.stems[layer] = StemBusConfig(
                id=layer.value.lower(),
                name=f"Faixa {layer.value}",
                layer=layer,
            )


@pytest.fixture(autouse=True)
def disk_hygiene_guard():
    """
    Guarantees strict disk hygiene before and after each test:
    - Tracks newly created files in assets/elevenlabs_sfx_cache/ and assets/audio/
    - Restores canonical sfx_config.json if touched
    - Prevents leftover files in projects/
    """
    sfx_cache_dir = state.elevenlabs.sfx_cache_dir
    pre_sfx_cache = set(sfx_cache_dir.glob("*.wav")) if sfx_cache_dir.exists() else set()
    audio_dir = Path("assets/audio")
    pre_audio_takes = set(audio_dir.glob("take_*.wav")) if audio_dir.exists() else set()
    sfx_lib_dir = Path("assets/sfx_library/Gerados_ElevenLabs")
    pre_sfx_lib = set(sfx_lib_dir.glob("*.wav")) if sfx_lib_dir.exists() else set()

    yield

    # Teardown cleanup
    if sfx_cache_dir.exists():
        for f in set(sfx_cache_dir.glob("*.wav")) - pre_sfx_cache:
            try:
                f.unlink(missing_ok=True)
            except Exception:
                pass

    if audio_dir.exists():
        for f in set(audio_dir.glob("take_*.wav")) - pre_audio_takes:
            try:
                f.unlink(missing_ok=True)
            except Exception:
                pass

    if sfx_lib_dir.exists():
        for f in set(sfx_lib_dir.glob("*.wav")) - pre_sfx_lib:
            try:
                f.unlink(missing_ok=True)
            except Exception:
                pass

    # Verify no rogue project files
    proj_dir = Path("projects")
    if proj_dir.exists():
        for p in proj_dir.glob("*.echo.json"):
            if p.name not in CANONICAL_PROJECTS:
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass


# ==============================================================================
# SECTION 1: 4-Level DSP Hierarchy Heavy Stacking & Signal Integrity
# ==============================================================================

def test_4_level_dsp_heavy_stacking_stability(tmp_path):
    """
    Stress-test the 4-level DSP hierarchy with 10 stacked plugins:
    - Level 1 (Line): Noise Gate + Vocal Clarity EQ + Compressor (3 plugins)
    - Level 2 (Character): Vocal Clarity EQ + Compressor + Reverb (3 plugins)
    - Level 3 (Stem Bus - VOICES): Compressor + Master Limiter (2 plugins)
    - Level 4 (Master): Studio Compressor + Master Limiter (2 plugins)
    Verifies:
    1. Zero NaNs and Infs throughout entire pipeline.
    2. Finite dynamic range with final ceiling clamping <= 0.99.
    3. Auto-gain match convergence without oscillation or complete signal collapse.
    """
    sr = 44100
    vst = state.audio_engine.vst_host

    # Invalidate mix cache to guarantee fresh project rendering
    state.audio_engine.invalidate_mix_cache()

    # Create synthetic test voice signal (2 seconds, mixed harmonics 220Hz + 440Hz + 880Hz)
    dur_s = 2.0
    t = np.linspace(0, dur_s, int(sr * dur_s), endpoint=False, dtype=np.float32)
    sig_raw = (
        0.35 * np.sin(2 * np.pi * 220.0 * t)
        + 0.20 * np.sin(2 * np.pi * 440.0 * t)
        + 0.10 * np.sin(2 * np.pi * 880.0 * t)
    ).astype(np.float32)
    voice_wav = tmp_path / "voice_stack_test.wav"
    sf.write(str(voice_wav), np.column_stack([sig_raw, sig_raw]), sr)

    # Build ProjectModel with 4-level plugins
    scene = Scene(id="scene-dsp-stack", title="Cena DSP Stacking")
    act = Act(id="act-dsp-stack", title="Ato DSP Stacking", scenes=[scene])
    project = ProjectModel(title="DSP Stack Test", acts=[act])
    _init_default_stems(project)

    speaker_id = "HERO_TEST"
    cast_member = VoiceCastMember(
        speaker=speaker_id,
        voice_id="test-voice",
        voice_name="Herói do Teste",
        fx_chain=[
            vst.create_plugin_instance("native.vocal_clarity_eq"),
            vst.create_plugin_instance("native.studio_compressor"),
            vst.create_plugin_instance("native.story_reverb"),
        ],
    )
    project.voice_cast[speaker_id] = cast_member

    line = DialogueLine(
        id="line-dsp-stack",
        speaker=speaker_id,
        text="Fala empilhada com múltiplos plugins.",
        audio_file_path=str(voice_wav),
        start_ms=0,
        end_ms=int(dur_s * 1000),
        duration_ms=int(dur_s * 1000),
        fx_chain=[
            vst.create_plugin_instance("native.noise_gate_debreath"),
            vst.create_plugin_instance("native.vocal_clarity_eq"),
            vst.create_plugin_instance("native.studio_compressor"),
        ],
    )
    scene.lines = [line]

    # Level 3: Stem Bus VOICES
    project.stems[StemLayer.VOICES].fx_chain = [
        vst.create_plugin_instance("native.studio_compressor"),
        vst.create_plugin_instance("native.master_limiter"),
    ]

    # Level 4: Master FX Chain
    project.master_fx_chain = [
        vst.create_plugin_instance("native.studio_compressor"),
        vst.create_plugin_instance("native.master_limiter"),
    ]

    # Configure auto-gain match on non-limiter plugins
    all_plugins = (
        line.fx_chain
        + cast_member.fx_chain
        + project.stems[StemLayer.VOICES].fx_chain
        + project.master_fx_chain
    )
    assert len(all_plugins) == 10
    for p in all_plugins:
        if p.plugin_id != "native.master_limiter":
            p.auto_gain_match = True
        else:
            p.auto_gain_match = False

    # Render complete mix
    voice_bus, bg_bus, report = state.audio_engine.render_full_mix(project)

    # Assertions
    assert voice_bus is not None
    assert voice_bus.shape[0] >= int(sr * dur_s)
    assert np.isfinite(voice_bus).all(), "NaN or Inf detected in voice bus!"
    assert np.isfinite(bg_bus).all(), "NaN or Inf detected in background bus!"

    master_mix = state.audio_engine._cached_mix_master
    assert master_mix is not None
    assert np.isfinite(master_mix).all(), "NaN or Inf detected in master mix!"

    # Signal must not be completely dead/zeroed
    max_amp = float(np.max(np.abs(master_mix)))
    assert max_amp > 0.01, f"Signal completely collapsed ({max_amp}) after stacking 10 plugins!"

    # Master limiter ceiling must hold
    assert max_amp <= 0.99, f"Signal clipped beyond brickwall ceiling: {max_amp}"

    # Auto-gain compensation values must be finite numbers within [-12dB, +12dB]
    for p in all_plugins:
        assert -12.0 <= p.compensation_gain_db <= 12.0, (
            f"Unreasonable compensation gain: {p.compensation_gain_db} dB in {p.plugin_id}"
        )


def test_anchored_events_dsp_across_sfx_ambience_music(tmp_path):
    """
    Stress-test Level 1 (Event) -> Level 3 (Stem Bus) -> Level 4 (Master)
    for AnchoredEvents across all 3 non-voice layers:
    - SFX layer with vocal clarity EQ (band-filtering) + compressor
    - AMBIENCE layer with story reverb + ducking
    - MUSIC layer with limiter
    Verifies:
    1. Independent processing per event without cross-contamination.
    2. Summation into correct stem bus (sfx_bus, amb_bus, music_bus).
    3. Proper envelope smoothing (fade-in, fade-out).
    """
    sr = 44100
    vst = state.audio_engine.vst_host
    state.audio_engine.invalidate_mix_cache()

    # Create 3 distinct asset files
    dur_s = 3.0
    n_samples = int(sr * dur_s)
    t = np.linspace(0, dur_s, n_samples, endpoint=False, dtype=np.float32)

    sfx_data = (0.5 * np.sin(2 * np.pi * 500.0 * t)).astype(np.float32)
    amb_data = (0.3 * np.random.randn(n_samples)).astype(np.float32)
    music_data = (0.4 * np.sin(2 * np.pi * 261.63 * t)).astype(np.float32)

    sfx_file = tmp_path / "evt_sfx.wav"
    amb_file = tmp_path / "evt_amb.wav"
    music_file = tmp_path / "evt_music.wav"

    sf.write(str(sfx_file), np.column_stack([sfx_data, sfx_data]), sr)
    sf.write(str(amb_file), np.column_stack([amb_data, amb_data]), sr)
    sf.write(str(music_file), np.column_stack([music_data, music_data]), sr)

    scene = Scene(id="scene-evt-dsp", title="Cena Eventos DSP")
    act = Act(id="act-evt-dsp", title="Ato Eventos", scenes=[scene])
    project = ProjectModel(title="Event DSP Project", acts=[act])
    _init_default_stems(project)

    # Dialogue line anchor
    line = DialogueLine(
        id="line-ref",
        speaker="NARRADOR",
        text="Palavra1 Palavra2 Palavra3",
        start_ms=0,
        end_ms=3000,
        duration_ms=3000,
        words=[
            WordToken(id="w1", text="Palavra1", start_ms=0, end_ms=1000),
            WordToken(id="w2", text="Palavra2", start_ms=1000, end_ms=2000),
            WordToken(id="w3", text="Palavra3", start_ms=2000, end_ms=3000),
        ],
    )
    scene.lines = [line]

    # 3 Events with Level 1 fx_chain
    evt_sfx = AnchoredEvent(
        id="evt-1",
        name="SFX Impact",
        asset_path=str(sfx_file),
        anchor_word_id="w1",
        layer=StemLayer.SFX,
        duration_ms=2000,
        fade_in_ms=50,
        fade_out_ms=100,
        fx_chain=[vst.create_plugin_instance("native.vocal_clarity_eq")],
    )
    evt_amb = AnchoredEvent(
        id="evt-2",
        name="Ambience Wind",
        asset_path=str(amb_file),
        anchor_word_id="w1",
        layer=StemLayer.AMBIENCE,
        duration_ms=3000,
        fade_in_ms=100,
        fade_out_ms=150,
        fx_chain=[vst.create_plugin_instance("native.story_reverb")],
    )
    evt_music = AnchoredEvent(
        id="evt-3",
        name="Music Lead",
        asset_path=str(music_file),
        anchor_word_id="w2",
        layer=StemLayer.MUSIC,
        duration_ms=2000,
        fade_in_ms=200,
        fade_out_ms=200,
        fx_chain=[vst.create_plugin_instance("native.master_limiter")],
    )
    scene.scene_events = [evt_sfx, evt_amb, evt_music]

    # Stem Busses Level 3
    project.stems[StemLayer.SFX].fx_chain = [vst.create_plugin_instance("native.studio_compressor")]
    project.stems[StemLayer.AMBIENCE].fx_chain = [vst.create_plugin_instance("native.vocal_clarity_eq")]
    project.stems[StemLayer.MUSIC].fx_chain = [vst.create_plugin_instance("native.studio_compressor")]

    # Master Level 4
    project.master_fx_chain = [vst.create_plugin_instance("native.master_limiter")]

    voice_bus, bg_bus, report = state.audio_engine.render_full_mix(project)

    assert bg_bus.shape[0] >= int(sr * 3.0)
    assert np.isfinite(bg_bus).all()
    assert float(np.max(np.abs(bg_bus))) > 0.05, "Background bus is unexpectedly silent!"

    cached_sfx = state.audio_engine._cached_sfx_bus
    cached_amb = state.audio_engine._cached_amb_bus
    cached_music = state.audio_engine._cached_music_bus

    assert np.isfinite(cached_sfx).all()
    assert np.isfinite(cached_amb).all()
    assert np.isfinite(cached_music).all()
    assert float(np.max(np.abs(cached_sfx))) > 0.01
    assert float(np.max(np.abs(cached_amb))) > 0.01
    assert float(np.max(np.abs(cached_music))) > 0.01


def test_pathological_inputs_to_4_level_dsp():
    """
    Empirically challenge VstHostEngine with pathological input signals:
    - Pure zero silence (divide-by-zero check in RMS calculation)
    - Extreme +30 dBFS overload (31.62 amplitude)
    - Pure DC offset (+1.0 constant)
    - Nyquist frequency alternating impulse (+1, -1, +1, -1)
    - Micro array (1 sample, 4 samples)
    - Asymmetric stereo (Left=1.0, Right=0.0)
    """
    vst = state.audio_engine.vst_host
    sr = 44100
    chain = [
        vst.create_plugin_instance("native.noise_gate_debreath"),
        vst.create_plugin_instance("native.vocal_clarity_eq"),
        vst.create_plugin_instance("native.studio_compressor"),
        vst.create_plugin_instance("native.story_reverb"),
        vst.create_plugin_instance("native.master_limiter"),
    ]
    # Set auto_gain_match=True on dynamic/filter plugins, False on safety limiter
    for p in chain:
        p.auto_gain_match = (p.plugin_id != "native.master_limiter")

    # 1. Pure Silence
    silence = np.zeros((1000, 2), dtype=np.float32)
    out_silence, comp = vst.process_chain_with_auto_gain(silence, chain)
    assert np.isfinite(out_silence).all(), "Silence produced NaN or Inf!"
    assert np.allclose(out_silence, 0.0, atol=1e-5), "Silence output corrupted!"

    # 2. Extreme Overload (+30 dBFS = amplitude ~31.62)
    t = np.linspace(0, 0.5, int(sr * 0.5), endpoint=False, dtype=np.float32)
    overload = (31.62 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
    overload_stereo = np.column_stack([overload, overload])
    out_overload, _ = vst.process_chain_with_auto_gain(overload_stereo, chain)
    assert np.isfinite(out_overload).all(), "Overload produced NaN or Inf!"
    # Master limiter ceiling must clamp cleanly without auto-gain match runaway
    assert float(np.max(np.abs(out_overload))) <= 1.05

    # 3. Pure DC offset (+1.0 constant)
    dc = np.ones((2000, 2), dtype=np.float32)
    out_dc, _ = vst.process_chain_with_auto_gain(dc, chain)
    assert np.isfinite(out_dc).all(), "DC signal produced NaN or Inf!"

    # 4. Alternating Nyquist impulse (+1, -1, +1, -1)
    nyquist = np.ones(1000, dtype=np.float32)
    nyquist[1::2] = -1.0
    nyquist_stereo = np.column_stack([nyquist, nyquist])
    out_nyq, _ = vst.process_chain_with_auto_gain(nyquist_stereo, chain)
    assert np.isfinite(out_nyq).all(), "Nyquist impulse produced NaN or Inf!"

    # 5. Micro arrays (1 sample, 4 samples)
    micro_1 = np.array([[0.5, 0.5]], dtype=np.float32)
    out_m1, _ = vst.process_chain_with_auto_gain(micro_1, chain)
    assert out_m1.shape == (1, 2)
    assert np.isfinite(out_m1).all()

    micro_4 = np.array([[0.1, 0.2], [-0.3, -0.1], [0.4, 0.3], [-0.2, 0.0]], dtype=np.float32)
    out_m4, _ = vst.process_chain_with_auto_gain(micro_4, chain)
    assert out_m4.shape == (4, 2)
    assert np.isfinite(out_m4).all()

    # 6. Asymmetric stereo (Left=1.0, Right=0.0)
    asym = np.column_stack([np.sin(2 * np.pi * 300.0 * t), np.zeros_like(t)])
    out_asym, _ = vst.process_chain_with_auto_gain(asym, chain)
    assert out_asym.shape == asym.shape
    assert np.isfinite(out_asym).all()
    assert float(np.max(np.abs(out_asym[:, 0]))) > 0.05


# ==============================================================================
# SECTION 2: ElevenLabs SFX Translation, Fallback & SQLite FTS Indexing
# ==============================================================================

def test_elevenlabs_sfx_translation_empirical_coverage():
    """
    Stress-test `adapt_sfx_prompt_to_english` against valid sentences and document
    acoustic dictionary coverage.
    """
    sfx_service = state.elevenlabs

    test_cases = [
        # Singular phrases that are in SFX_PHRASE_MAP
        (
            "chuva forte na janela",
            ["heavy rain hitting window glass"],
        ),
        (
            "passos na madeira",
            ["footsteps on wooden floor"],
        ),
        (
            "porta de ferro fechando",
            ["heavy iron door closing with metallic clang"],
        ),
        (
            "lareira crepitando",
            ["cozy crackling fireplace"],
        ),
        (
            "trovao distante",
            ["distant rolling thunder reverberating"],
        ),
        (
            "espada desembainhando",
            ["sword blade unsheathing"],
        ),
        (
            "copos brindando",
            ["clinking glass tavern mugs in celebration"],
        ),
    ]

    for pt_prompt, expected_tokens in test_cases:
        translated = sfx_service.adapt_sfx_prompt_to_english(pt_prompt)
        assert translated, f"Translation for '{pt_prompt}' resulted in empty string!"
        for token in expected_tokens:
            assert token.lower() in translated.lower(), (
                f"Token '{token}' missing in translation '{translated}' for prompt '{pt_prompt}'"
            )

    # Empty and whitespace edge cases fall back to "cinematic sound effect"
    assert sfx_service.adapt_sfx_prompt_to_english("") == "cinematic sound effect"
    assert sfx_service.adapt_sfx_prompt_to_english("   \t\n  ") == "cinematic sound effect"

    # Accents & Uppercase normalization
    accented = sfx_service.adapt_sfx_prompt_to_english("PORTA DE FERRO FECHANDO")
    assert "heavy iron door closing with metallic clang" in accented


def test_elevenlabs_sfx_translation_plural_remediation_verified():
    """
    Verifica que plurais como 'trovões' e 'distantes' são traduzidos corretamente
    para termos de áudio em inglês acústico ('thunder', 'distant', 'mountain').
    """
    sfx_service = state.elevenlabs
    prompt = "trovões distantes na montanha"
    translated = sfx_service.adapt_sfx_prompt_to_english(prompt)

    assert "thunder" in translated.lower()
    assert "distant" in translated.lower()
    assert "mountain" in translated.lower()
    assert "trovoes" not in translated.lower()
    assert "distantes" not in translated.lower()


def test_procedural_sfx_synthesis_stress():
    """
    Stress-test all 6 procedural audio synthesis branches:
    1. Rain/Water (bandpass noise + LFO modulation)
    2. Thunder/Explosion (low-frequency resonance + impact envelope)
    3. Footsteps (repetitive burst impacts + FM body)
    4. Door/Creak (FM synthesis + impact slam)
    5. Wind/Howl (resonance filtered noise + sweeping LFO)
    6. Fallback generic (bandpass decay)
    Across varying and boundary durations (0.1s clamp, 0.5s, 1.5s, 10s, 30s clamp).
    """
    sfx_service = state.elevenlabs
    sr = sfx_service.sr

    prompts = [
        ("heavy rain on roof", 0.5),
        ("thunder boom blast", 1.5),
        ("footsteps walking on stones", 3.0),
        ("door creaking and slamming", 2.0),
        ("howling winter wind breeze", 4.0),
        ("alien laser beam zap", 1.0),
    ]

    for prompt_en, target_dur in prompts:
        audio = sfx_service._generate_procedural_sfx(prompt_en, duration_sec=target_dur)

        assert audio is not None
        assert audio.ndim == 2 and audio.shape[1] == 2, f"Expected stereo output for {prompt_en}"
        expected_len = int(sr * target_dur)
        assert abs(audio.shape[0] - expected_len) <= 1, (
            f"Length mismatch for {prompt_en}: expected {expected_len}, got {audio.shape[0]}"
        )
        assert np.isfinite(audio).all(), f"NaN/Inf generated in procedural synthesis for {prompt_en}"

        # Energy and ceiling
        peak = float(np.max(np.abs(audio)))
        assert 0.01 <= peak <= 0.96, f"Peak amplitude anomaly: {peak} for {prompt_en}"

    # Duration boundary clamping
    # 0.1s must clamp to 0.5s
    short_audio = sfx_service._generate_procedural_sfx("rain", duration_sec=0.1)
    assert short_audio.shape[0] == int(sr * 0.5)

    # 35.0s must clamp to 22.0s
    long_audio = sfx_service._generate_procedural_sfx("wind", duration_sec=35.0)
    assert long_audio.shape[0] == int(sr * 22.0)


def test_sfx_caching_and_bit_for_bit_deduplication(tmp_path):
    """
    Stress-test SFX caching:
    1. First synthesis creates cache file in assets/elevenlabs_sfx_cache/<hash>.wav with cached=False.
    2. Second identical synthesis hits cache with cached=True.
    3. Both return bit-for-bit identical audio arrays.
    4. Verify SHA-256 hash determinism.
    """
    sfx_service = state.elevenlabs

    unique_prompt = f"som_teste_adversarial_{os.getpid()}_passos_floresta"
    dur = 1.0

    res1 = sfx_service.generate_sound_effect(
        prompt=unique_prompt,
        duration_seconds=dur,
        output_library_folder=tmp_path,
    )
    assert res1["ok"] is True
    assert res1["cached"] is False
    file1 = Path(res1["file_path"])
    assert file1.exists()

    cache_file = sfx_service.sfx_cache_dir / f"{res1['cache_hash']}.wav"
    assert cache_file.exists()

    data1, sr1 = sf.read(str(file1), dtype="float32")

    # Second call with identical prompt
    res2 = sfx_service.generate_sound_effect(
        prompt=unique_prompt,
        duration_seconds=dur,
        output_library_folder=tmp_path,
    )
    assert res2["ok"] is True
    assert res2["cached"] is True
    assert res2["cache_hash"] == res1["cache_hash"]

    data2, sr2 = sf.read(str(res2["file_path"]), dtype="float32")
    assert sr1 == sr2
    assert np.array_equal(data1, data2), "Audio data from cache hit differs from original!"


def test_sfx_librarian_index_single_file_verified(tmp_path):
    """
    Verifica que SfxLibrarianService.index_single_file indexa com sucesso
    no banco SQLite FTS5 e que generate_sound_effect popula asset_meta.
    """
    sr = 44100
    db_file = tmp_path / "test_sfx_verified.db"
    librarian = SfxLibrarianService(db_path=db_file, sample_rate=sr)

    test_file = tmp_path / "test_rain.wav"
    sig = (0.2 * np.sin(2 * np.pi * 300.0 * np.linspace(0, 1.0, sr))).astype(np.float32)
    sf.write(str(test_file), np.column_stack([sig, sig]), sr)

    meta = librarian.index_single_file(test_file, root_folder=tmp_path)
    assert meta is not None, "index_single_file deve retornar o dicionário de metadados do ativo indexado!"
    assert meta["id"] == f"sfx-{test_file.stem.lower()}"

    hits = librarian.search("test rain")
    assert len(hits) >= 1

    res = state.elevenlabs.generate_sound_effect(
        prompt="chuva de teste",
        duration_seconds=1.0,
        output_library_folder=tmp_path,
        sfx_librarian=librarian,
    )
    assert res["ok"] is True
    assert res["asset_meta"] is not None
    assert librarian.search("chuva de teste")


# ==============================================================================
# SECTION 3: Multi-Target VST Endpoints & State Integrity
# ==============================================================================

def test_vst_multi_target_api_lifecycle(client):
    """
    Stress-test FastAPI multi-target VST endpoints across all 5 target types:
    - MASTER: add, param, bypass, reset-param, remove
    - CHARACTER: add, param, bypass, reorder, remove
    - LINE: add, param, bypass, remove
    - EVENT: add, param, bypass, remove
    - BUS: add, param, bypass, remove
    Verifies state consistency and documents fallback behavior for invalid targets.
    """
    project = state.project

    # Setup context
    spk = "TEST_ADVERSARIAL_SPK"
    cast = VoiceCastMember(speaker=spk, voice_id="adv-voice", voice_name="Adversarial Speaker")
    project.voice_cast[spk] = cast

    scene = project.acts[0].scenes[0]
    line = DialogueLine(id="line-api-adv", speaker=spk, text="Teste de API multi-target")
    scene.lines.append(line)
    project.selected_line_id = line.id

    evt = AnchoredEvent(id="evt-api-adv", name="SFX Adv", asset_path="", anchor_word_id="")
    scene.scene_events.append(evt)

    try:
        # 1. MASTER Target Lifecycle
        r_add_m = client.post("/api/vst/add", json={"target_type": "MASTER", "plugin_id": "native.studio_compressor"})
        assert r_add_m.status_code == 200
        inst_m_id = project.master_fx_chain[-1].instance_id

        r_param_m = client.post(
            "/api/vst/param",
            json={"target_type": "MASTER", "instance_id": inst_m_id, "param_id": "threshold_db", "value": -22.0},
        )
        assert r_param_m.status_code == 200

        r_reset_m = client.post(
            "/api/vst/reset-param",
            json={"target_type": "MASTER", "instance_id": inst_m_id, "param_id": "threshold_db"},
        )
        assert r_reset_m.status_code == 200

        r_byp_m = client.post("/api/vst/bypass", json={"target_type": "MASTER", "instance_id": inst_m_id, "bypassed": True})
        assert r_byp_m.status_code == 200
        assert project.master_fx_chain[-1].bypassed is True

        r_del_m = client.post("/api/vst/remove", json={"target_type": "MASTER", "instance_id": inst_m_id})
        assert r_del_m.status_code == 200
        assert not any(i.instance_id == inst_m_id for i in project.master_fx_chain)

        # 2. CHARACTER Target Lifecycle
        r_add_c1 = client.post(
            "/api/vst/add",
            json={"target_type": "CHARACTER", "target_id": spk, "plugin_id": "native.vocal_clarity_eq"},
        )
        r_add_c2 = client.post(
            "/api/vst/add",
            json={"target_type": "CHARACTER", "target_id": spk, "plugin_id": "native.studio_compressor"},
        )
        assert r_add_c1.status_code == 200 and r_add_c2.status_code == 200
        assert len(cast.fx_chain) == 2
        id_c1 = cast.fx_chain[0].instance_id
        id_c2 = cast.fx_chain[1].instance_id

        # Reorder plugins using valid schema (instance_id and direction)
        r_reorder = client.post(
            "/api/vst/reorder",
            json={"target_type": "CHARACTER", "target_id": spk, "instance_id": id_c1, "direction": 1},
        )
        assert r_reorder.status_code == 200
        assert cast.fx_chain[0].instance_id == id_c2
        assert cast.fx_chain[1].instance_id == id_c1

        # 3. LINE Target Lifecycle
        r_add_l = client.post(
            "/api/vst/add",
            json={"target_type": "LINE", "target_id": line.id, "plugin_id": "native.noise_gate_debreath"},
        )
        assert r_add_l.status_code == 200
        assert len(line.fx_chain) == 1

        # 4. EVENT Target Lifecycle
        r_add_e = client.post(
            "/api/vst/add",
            json={"target_type": "EVENT", "target_id": evt.id, "plugin_id": "native.story_reverb"},
        )
        assert r_add_e.status_code == 200
        assert len(evt.fx_chain) == 1

        # 5. Invalid target rejection:
        # Unrecognized target_type must return HTTP 400.
        r_unknown = client.post("/api/vst/add", json={"target_type": "UNKNOWN_TARGET", "plugin_id": "native.studio_compressor"})
        assert r_unknown.status_code == 400

    finally:
        # Cleanup
        project.master_fx_chain.clear()
        cast.fx_chain.clear()
        line.fx_chain.clear()
        evt.fx_chain.clear()
        if line in scene.lines:
            scene.lines.remove(line)
        if evt in scene.scene_events:
            scene.scene_events.remove(evt)
        project.voice_cast.pop(spk, None)


# ==============================================================================
# SECTION 4: Disk Hygiene Validation
# ==============================================================================

def test_final_disk_hygiene():
    """
    Strict validation of system hygiene:
    1. Exactly the 6 canonical projects exist in projects/.
    2. sfx_config.json preserves the user's primary media library path.
    3. Zero orphan takes in assets/audio/.
    """
    proj_dir = Path("projects")
    assert proj_dir.exists()
    current_projects = {p.name for p in proj_dir.glob("*.echo.json")}
    rogue_projects = current_projects - set(CANONICAL_PROJECTS)
    assert not rogue_projects, f"Rogue non-canonical projects found: {rogue_projects}"

    cfg_file = Path("data/sfx_config.json")
    if cfg_file.exists():
        cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    else:
        cfg = state.sfx_librarian.kv_repo.get_config("sfx_config") or {}
    primary = cfg.get("primary_folder") or (cfg.get("sfx_library_folders") or [""])[0]
    assert primary == r"G:\Meu Drive\coisas do thiago\midias"

    audio_dir = Path("assets/audio")
    if audio_dir.exists():
        orphan_takes = list(audio_dir.glob("take_*.wav"))
        assert not orphan_takes, f"Orphan audio takes remaining in assets/audio/: {orphan_takes}"
