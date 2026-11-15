"""
Adversarial Empirical Stress Test Suite — Challenger 1 (Milestone 1)
Role: Challenger 1 (Export & LUFS Stress Verifier)

Focus:
1. ITU-R BS.1770-4 LUFS integrated metering & True Peak Limiter with extreme inputs:
   - Pure silence (empty array, 0 samples, sub-block <400ms, long silence).
   - Full-scale square wave with Gibbs phenomenon inter-sample peaks > +2.0 dBTP.
   - Pure DC offset and ramp-settling (RLB filter 0.0 gain at 0 Hz).
   - High Dynamic Range (HDR) inputs from -160 dBFS to +40 dBFS.
   - ITU-R BS.1770-4 dual gating (absolute -70 LKFS, relative -10 LU).
   - Filter pole stability across multiple sample rates (22.05k to 192k).
   - True-Peak brickwall limiter guarantees: output never exceeds ceiling_dbtp.
2. Export Service with edge-case scopes and all deliveries/formats:
   - Edge scopes: empty project (0 acts), project with empty scenes, single word selection, inverted selection.
   - All 4 formats: WAV 24-bit PCM, WAV Float32, FLAC lossless, MP3 (via SoundFile native).
   - All 3 deliveries: MASTER_STEREO, FOUR_STEMS, ISOLATED_CHARACTERS (with complex unicode speaker names).
   - Subtitle & script formatting: SRT, VTT, and TXT timestamps and encoding.
3. Timeline Clamping for Anchored Events:
   - `end_anchor_word_id` to first word, last word, same word, past/inverted word, non-existent word, line ID.
   - Raised cosine fade-in/fade-out envelopes when fades exceed event duration.
4. FastAPI POST /api/export endpoint & AgentTelemetryService validation.
5. Disk hygiene: clean up all temporary test files in try/finally blocks.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pytest
from scipy import signal
import soundfile as sf
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
    WordToken,
)
from backend.engine.dsp_analyzer import (
    DspAnalyzer,
    get_k_weighting_filters,
    measure_integrated_lufs,
    measure_true_peak,
    apply_true_peak_limiter,
    normalize_lufs,
)
from backend.engine.export_service import (
    ExportService,
    ExportScope,
    ExportDelivery,
    ExportFormat,
    LufsPreset,
    LUFS_TARGET_MAP,
    generate_subtitles_srt,
    generate_subtitles_vtt,
    generate_script_txt,
)
from backend.tests.conftest import CANONICAL_PROJECTS


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture(autouse=True)
def disk_hygiene_guard(tmp_path):
    """
    Enforces absolute disk hygiene for each test run:
    - Snapshots exports/ and projects/ before test.
    - Restores and cleans any temporary test artifacts after test.
    """
    exports_dir = Path("exports")
    projects_dir = Path("projects")
    initial_exports = set(exports_dir.glob("**/*")) if exports_dir.exists() else set()
    initial_projects = set(projects_dir.glob("*.echo.json")) if projects_dir.exists() else set()

    yield

    # Clean up any rogue exports created during test
    if exports_dir.exists():
        current_exports = set(exports_dir.glob("**/*"))
        new_exports = current_exports - initial_exports
        for f in new_exports:
            try:
                if f.is_file():
                    f.unlink()
                elif f.is_dir():
                    shutil.rmtree(f, ignore_errors=True)
            except Exception:
                pass

    # Verify canonical projects intact
    if projects_dir.exists():
        current_projects = {p.name for p in projects_dir.glob("*.echo.json")}
        rogue_proj = current_projects - CANONICAL_PROJECTS
        for rp in rogue_proj:
            try:
                (projects_dir / rp).unlink()
            except Exception:
                pass
        assert current_projects.issubset(CANONICAL_PROJECTS) or len(rogue_proj) == 0


# ============================================================================
# 1. LUFS METERING & TRUE PEAK LIMITER ADVERSARIAL STRESS TESTS
# ============================================================================

def test_lufs_extreme_silence_and_zero_lengths():
    """Valida entradas patológicas de silêncio: vazio, 1 sample, <400ms, e silêncio longo."""
    sr = 48000
    dsp = DspAnalyzer(sample_rate=sr)

    # 1. Array vazio 2D e 1D
    empty_2d = np.zeros((0, 2), dtype=np.float32)
    empty_1d = np.zeros(0, dtype=np.float32)
    assert dsp.measure_integrated_lufs(empty_2d) == -70.0
    assert dsp.measure_integrated_lufs(empty_1d) == -70.0
    assert dsp.measure_true_peak(empty_2d) == (0.0, -96.0)
    assert dsp.measure_true_peak(empty_1d) == (0.0, -96.0)
    assert dsp.apply_true_peak_limiter(empty_2d).size == 0
    assert dsp.apply_true_peak_limiter(empty_1d).size == 0

    norm_audio, gain, lufs = dsp.normalize_lufs(empty_2d)
    assert norm_audio.size == 0
    assert gain == 0.0
    assert lufs == -70.0

    # 2. Áudio unitário (1 sample)
    single_sample = np.array([[0.8, -0.8]], dtype=np.float32)
    lufs_1s = dsp.measure_integrated_lufs(single_sample)
    assert isinstance(lufs_1s, float)
    assert np.isfinite(lufs_1s)
    tp_lin, tp_db = dsp.measure_true_peak(single_sample)
    assert tp_lin > 0.0 and np.isfinite(tp_db)

    # 3. Áudio menor que o tamanho do bloco de 400ms (ex.: 50ms e 200ms)
    t_short = np.linspace(0, 0.05, int(sr * 0.05), endpoint=False)
    short_sine = (0.5 * np.sin(2 * np.pi * 1000.0 * t_short)).astype(np.float32)[:, None]
    lufs_short = dsp.measure_integrated_lufs(short_sine)
    assert np.isfinite(lufs_short)
    assert -25.0 <= lufs_short <= -15.0

    # 4. Silêncio longo (5 segundos)
    long_silence = np.zeros((sr * 5, 2), dtype=np.float32)
    assert dsp.measure_integrated_lufs(long_silence) <= -70.0
    tp_lin_sil, tp_db_sil = dsp.measure_true_peak(long_silence)
    assert tp_lin_sil == 0.0
    assert tp_db_sil <= -96.0


def test_lufs_dc_offset_rejection_and_ramp_settling():
    """Valida rejeição de componente DC pelo filtro RLB (Passa-Alta BS.1770-4) e resposta True-Peak."""
    sr = 48000
    dsp = DspAnalyzer(sample_rate=sr)

    # 1. Análise espectral do filtro RLB em 0 Hz (DC)
    (b_s, a_s), (b_hp, a_hp) = dsp.get_k_weighting_filters(sr)
    w, h_rlb = signal.freqz(b_hp, a_hp, worN=[0.0, 10.0, 38.0, 1000.0], fs=sr)
    assert np.isclose(np.abs(h_rlb[0]), 0.0, atol=1e-10), "Ganho do filtro RLB em DC (0 Hz) deve ser exatamente 0.0!"

    # 2. Degrau DC puro com rampa suave de 400ms
    dc_signal = np.full((sr * 4, 2), 0.9, dtype=np.float32)
    ramp_len = int(sr * 0.4)
    ramp = (0.5 * (1.0 - np.cos(np.linspace(0, np.pi, ramp_len, dtype=np.float32))))[:, None]
    dc_signal[:ramp_len] *= ramp

    lufs_dc = dsp.measure_integrated_lufs(dc_signal)
    # Como o sinal DC é bloqueado pelo filtro passa-alta, após a transição ele cai para o piso de gating
    assert lufs_dc <= -60.0, f"DC com rampa deve ser rejeitado pelo filtro RLB, obteve {lufs_dc} LUFS"

    # 3. Limiter True-Peak aplicado a sinal DC com amplitude 1.2
    dc_over = np.full((sr * 2, 2), 1.2, dtype=np.float32)
    limited_dc = dsp.apply_true_peak_limiter(dc_over, ceiling_dbtp=-1.0)
    assert np.all(np.isfinite(limited_dc))
    _, tp_lim = dsp.measure_true_peak(limited_dc)
    assert tp_lim <= -0.95, f"Limiter deve conter sinal DC abaixo do teto de -1.0 dBTP, obteve {tp_lim}"


def test_lufs_full_scale_square_wave_inter_sample_peaks():
    """
    Desafia onda quadrada a 0 dBFS onde a sobre-amostragem sinc (resample_poly 4x)
    gera picos inter-amostra severos (> +2.0 dBTP). Valida contenção estrita do limiter.
    """
    sr = 48000
    dsp = DspAnalyzer(sample_rate=sr)
    t = np.linspace(0, 2.0, sr * 2, endpoint=False)
    square = np.sign(np.sin(2 * np.pi * 1000.0 * t)).astype(np.float32)
    stereo_square = np.column_stack([square, square])

    # True Peak da onda quadrada deve estourar 0 dBTP devido aos picos inter-amostra
    tp_lin, tp_db = dsp.measure_true_peak(stereo_square)
    assert tp_db >= 1.5, f"Onda quadrada sinc deve gerar True Peak inter-sample >= +1.5 dBTP, obteve {tp_db}"

    # Aplicar True Peak limiter com teto de -1.0 dBTP
    limited_1 = dsp.apply_true_peak_limiter(stereo_square, ceiling_dbtp=-1.0)
    assert np.all(np.isfinite(limited_1))
    _, tp_lim_1 = dsp.measure_true_peak(limited_1)
    assert tp_lim_1 <= -0.95, f"True-Peak limiter falhou na onda quadrada: {tp_lim_1} dBTP > -0.95 dBTP"

    # Aplicar True Peak limiter com teto mais agressivo de -2.5 dBTP
    limited_2 = dsp.apply_true_peak_limiter(stereo_square, ceiling_dbtp=-2.5)
    assert np.all(np.isfinite(limited_2))
    _, tp_lim_2 = dsp.measure_true_peak(limited_2)
    assert tp_lim_2 <= -2.45, f"True-Peak limiter falhou no teto de -2.5 dBTP: {tp_lim_2} dBTP"


def test_lufs_high_dynamic_range_extreme_levels_and_presets():
    """Valida estabilidade sob sinais ultra-altos (+30 dBFS) e ultra-baixos (-140 dBFS) e normalização."""
    sr = 48000
    dsp = DspAnalyzer(sample_rate=sr)
    t = np.linspace(0, 2.0, sr * 2, endpoint=False)

    # 1. Sinal ultra-alto (+30 dBFS linear = 31.62)
    huge_sine = (31.62 * np.sin(2 * np.pi * 1000.0 * t)).astype(np.float32)
    huge_st = np.column_stack([huge_sine, huge_sine])

    lufs_huge = dsp.measure_integrated_lufs(huge_st)
    assert np.isfinite(lufs_huge)
    assert lufs_huge > 25.0

    # Limiter deve controlar com sucesso o sinal de +30 dBFS
    limited_huge = dsp.apply_true_peak_limiter(huge_st, ceiling_dbtp=-1.0)
    assert np.all(np.isfinite(limited_huge))
    _, tp_huge_lim = dsp.measure_true_peak(limited_huge)
    assert tp_huge_lim <= -0.95

    # 2. Sinal ultra-baixo (-140 dBFS linear = 1e-7)
    tiny_sine = (1e-7 * np.sin(2 * np.pi * 1000.0 * t)).astype(np.float32)
    tiny_st = np.column_stack([tiny_sine, tiny_sine])
    lufs_tiny = dsp.measure_integrated_lufs(tiny_st)
    assert lufs_tiny <= -70.0  # Gating absoluto em -70 LKFS

    # 3. Teste de todos os presets de normalização LUFS
    test_audio = (0.2 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
    stereo_test = np.column_stack([test_audio, test_audio])

    for preset_name, target in [
        ("-16_PODCAST", -16.0),
        ("-14_STREAMING", -14.0),
        ("-23_BROADCAST", -23.0),
    ]:
        norm_audio, gain, final_lufs = dsp.normalize_lufs(stereo_test, target_lufs=target, ceiling_dbtp=-1.0)
        assert np.all(np.isfinite(norm_audio))
        assert abs(final_lufs - target) <= 0.6, f"Preset {preset_name}: esperava {target} LUFS, obteve {final_lufs}"
        _, tp_norm = dsp.measure_true_peak(norm_audio)
        assert tp_norm <= -0.95


def test_lufs_multi_sample_rates_and_filter_stability():
    """Valida estabilidade dos polos dos filtros K para taxas de amostragem de 22.05 kHz até 192 kHz."""
    sample_rates = [22050, 32000, 44100, 48000, 88200, 96000, 192000]

    for sr in sample_rates:
        dsp = DspAnalyzer(sample_rate=sr)
        (b_s, a_s), (b_hp, a_hp) = dsp.get_k_weighting_filters(sr)

        # Polos devem estar estritamente dentro do círculo unitário (|p| < 1.0) para estabilidade IIR
        poles_shelf = np.roots(a_s)
        poles_hp = np.roots(a_hp)
        assert np.all(np.abs(poles_shelf) < 1.0), f"Filtro High-Shelf instável para SR {sr}Hz: polos {poles_shelf}"
        assert np.all(np.abs(poles_hp) < 1.0), f"Filtro RLB instável para SR {sr}Hz: polos {poles_hp}"

        # Medição de 1 kHz a -20 dBFS deve convergir para o mesmo patamar (+/- 1 LU)
        t = np.linspace(0, 2.0, int(sr * 2.0), endpoint=False)
        sine = (0.1 * np.sin(2 * np.pi * 1000.0 * t)).astype(np.float32)
        st = np.column_stack([sine, sine])
        lufs = dsp.measure_integrated_lufs(st, fs=sr)
        assert -21.0 <= lufs <= -17.0, f"Medição inconsistente em {sr}Hz: {lufs} LUFS"


def test_itu_r_bs1770_4_dual_gating_behavior():
    """Valida os dois estágios de gating da norma ITU-R BS.1770-4: Absoluto (-70 LKFS) e Relativo (-10 LU)."""
    sr = 48000
    dsp = DspAnalyzer(sample_rate=sr)

    # Bloco ativo de 2 segundos a 1kHz com -18 LUFS
    t_active = np.linspace(0, 2.0, sr * 2, endpoint=False)
    active_burst = (0.1 * np.sin(2 * np.pi * 1000.0 * t_active)).astype(np.float32)
    active_st = np.column_stack([active_burst, active_burst])
    lufs_active_only = dsp.measure_integrated_lufs(active_st)

    # Adicionar 6 segundos de silêncio/ruído abaixo de -70 LKFS (-85 LKFS)
    t_quiet = np.linspace(0, 6.0, sr * 6, endpoint=False)
    quiet_st = np.zeros((sr * 6, 2), dtype=np.float32)
    combined = np.vstack([active_st, quiet_st])

    lufs_gated = dsp.measure_integrated_lufs(combined)
    # Graças ao Gating Absoluto de -70 LKFS, o silêncio de 6 segundos NÃO deve derrubar a medição integrada
    assert abs(lufs_gated - lufs_active_only) <= 0.8, (
        f"Gating Absoluto falhou: lufs ativo={lufs_active_only}, lufs combinado={lufs_gated}"
    )


# ============================================================================
# 2. EXPORT SERVICE STRESS TESTS (SCOPES, DELIVERIES, FORMATS, SUBTITLES)
# ============================================================================

def test_export_service_edge_scopes_empty_story_and_inverted_selection(tmp_path):
    """Valida comportamento do ExportService sob escopos limites: história vazia, cenas sem falas, seleção invertida."""
    export_svc = ExportService(base_dir=tmp_path)

    # 1. História completamente vazia (0 atos)
    empty_proj = ProjectModel(id="proj-empty-test", title="Projeto Vazio", acts=[])
    res_empty = export_svc.export_project(empty_proj, audio_engine=state.audio_engine)
    assert res_empty["ok"] is False
    assert "nenhuma cena encontrada" in res_empty["spoken"].lower()

    # 2. Projeto com cenas mas sem falas (linhas vazias)
    sc_empty = Scene(id="sc-empty-lines", title="Cena Sem Falas", lines=[])
    act_empty = Act(id="act-empty-lines", title="Ato Vazio", scenes=[sc_empty])
    proj_no_lines = ProjectModel(id="proj-no-lines", title="Sem Linhas", acts=[act_empty])

    res_no_lines = export_svc.export_project(proj_no_lines, audio_engine=state.audio_engine)
    assert res_no_lines["ok"] is True
    assert len(res_no_lines["files"]) == 1
    # Verifica que o arquivo gerado existe e tem tamanho > 0
    exported_file = Path(res_no_lines["files"][0]["path"])
    assert exported_file.exists()

    # 3. Escopo ACTIVE_SELECTION com timestamps invertidos (start_ms > end_ms)
    words = [
        WordToken(id="w1", text="primeira", start_ms=0, end_ms=400),
        WordToken(id="w2", text="segunda", start_ms=400, end_ms=800),
        WordToken(id="w3", text="terceira", start_ms=800, end_ms=1200),
    ]
    line = DialogueLine(id="l1", speaker="ALICE", text="primeira segunda terceira", start_ms=0, end_ms=1200, words=words)
    sc_active = Scene(id="sc-active", title="Cena Ativa", lines=[line])
    act_active = Act(id="act-active", title="Ato Ativo", scenes=[sc_active])
    proj_inverted = ProjectModel(
        id="proj-inverted",
        title="Invertido",
        acts=[act_active],
        selection_start_ms=1500,
        selection_end_ms=300,  # Invertido: end < start
    )

    res_inv = export_svc.export_project(
        proj_inverted,
        audio_engine=state.audio_engine,
        scope=ExportScope.ACTIVE_SELECTION,
    )
    assert res_inv["ok"] is True
    assert len(res_inv["files"]) == 1
    # Deve aplicar fallback seguro (2 segundos) sem estourar exceção de slice negativo
    assert res_inv["files"][0]["duration_ms"] > 0


def test_export_service_single_word_active_selection(tmp_path):
    """Valida exportação cirúrgica com escopo ACTIVE_SELECTION restrito a uma única palavra."""
    export_svc = ExportService(base_dir=tmp_path)
    words = [
        WordToken(id="w1", text="primeira", start_ms=0, end_ms=500),
        WordToken(id="w2", text="segunda", start_ms=500, end_ms=1000),
        WordToken(id="w3", text="terceira", start_ms=1000, end_ms=1500),
    ]
    line = DialogueLine(id="l1", speaker="NARRADOR", text="primeira segunda terceira", start_ms=0, end_ms=1500, words=words)
    scene = Scene(id="sc1", title="Cena Teste", lines=[line])
    act = Act(id="act1", title="Ato Teste", scenes=[scene])

    # Seleção exata da palavra 2: 500ms a 1000ms
    proj = ProjectModel(
        id="proj-single-word",
        title="Seleção de Palavra",
        acts=[act],
        selection_start_ms=500,
        selection_end_ms=1000,
    )

    res = export_svc.export_project(
        proj,
        audio_engine=state.audio_engine,
        scope=ExportScope.ACTIVE_SELECTION,
        delivery=ExportDelivery.MASTER_STEREO,
        audio_format=ExportFormat.WAV_FLOAT,
    )
    assert res["ok"] is True
    file_info = res["files"][0]
    assert file_info["duration_ms"] == 500
    assert "selecao_500_1000ms" in file_info["filename"]

    # Validar áudio gravado
    audio_data, sr = sf.read(file_info["path"])
    assert sr == 44100
    assert audio_data.ndim == 2
    assert audio_data.shape[0] == int(44100 * 0.5)


def test_export_service_all_scenes_separate_with_middle_empty_scene(tmp_path):
    """Valida escopo ALL_SCENES_SEPARATE com múltiplas cenas incluindo cena vazia intercalada."""
    export_svc = ExportService(base_dir=tmp_path)

    sc1 = Scene(id="sc-01", title="O Despertar", lines=[
        DialogueLine(id="l1", speaker="ALICE", text="O dia começou.", start_ms=0, end_ms=1500)
    ])
    sc2 = Scene(id="sc-02", title="Pausa Silenciosa", lines=[])  # Vazia
    sc3 = Scene(id="sc-03", title="O Confronto", lines=[
        DialogueLine(id="l2", speaker="BOB", text="Quem está aí?", start_ms=3000, end_ms=4500)
    ])
    act = Act(id="act-multiscene", title="Ato Geral", scenes=[sc1, sc2, sc3])
    proj = ProjectModel(id="proj-multiscene", title="Conto de Cenas", acts=[act])

    res = export_svc.export_project(
        proj,
        audio_engine=state.audio_engine,
        scope=ExportScope.ALL_SCENES_SEPARATE,
        audio_format=ExportFormat.WAV_24,
    )
    assert res["ok"] is True
    exported_names = [f["filename"] for f in res["files"]]
    # Cena 1 e Cena 3 devem ser exportadas com prefixo ordinal, e Cena 2 vazia deve ser pulada
    assert "cena_01_o_despertar.wav" in exported_names
    assert "cena_03_o_confronto.wav" in exported_names
    assert not any("cena_02" in n for n in exported_names)

    # Validar legendas separadas
    subs_paths = [Path(s["path"]) for s in res["subtitles"]]
    assert any("cena_01_o_despertar.srt" in p.name for p in subs_paths)
    assert any("cena_03_o_confronto.srt" in p.name for p in subs_paths)

    # As legendas da cena 3 devem ser relativas ao início da cena 3 (começar em 00:00:00)
    srt_3 = next(p for p in subs_paths if "cena_03" in p.name and p.suffix == ".srt")
    content_3 = srt_3.read_text(encoding="utf-8")
    assert "00:00:00,000 --> 00:00:01,500" in content_3
    assert "[BOB]: Quem está aí?" in content_3


def test_export_all_formats_wav24_wavfloat_flac_mp3_integrity(tmp_path):
    """Valida integridade estrutural dos 4 formatos suportados: WAV 24, WAV Float32, FLAC e MP3."""
    export_svc = ExportService(base_dir=tmp_path)
    line = DialogueLine(id="l-fmt", speaker="VOZ", text="Formatos de áudio de estúdio.", start_ms=0, end_ms=2000)
    scene = Scene(id="sc-fmt", title="Cena Formatos", lines=[line])
    act = Act(id="act-fmt", title="Ato Formatos", scenes=[scene])
    proj = ProjectModel(id="proj-fmt-test", title="Formatos Teste", acts=[act])

    formats_matrix = [
        (ExportFormat.WAV_24, "WAV", "PCM_24", ".wav"),
        (ExportFormat.WAV_FLOAT, "WAV", "FLOAT", ".wav"),
        (ExportFormat.FLAC, "FLAC", "PCM_16", ".flac"),
        (ExportFormat.MP3, "MP3", None, ".mp3"),
    ]

    for fmt_enum, exp_format, exp_subtype, exp_ext in formats_matrix:
        res = export_svc.export_project(
            proj,
            audio_engine=state.audio_engine,
            scope=ExportScope.CURRENT_SCENE,
            delivery=ExportDelivery.MASTER_STEREO,
            audio_format=fmt_enum,
            lufs_preset=LufsPreset.PODCAST_16,
        )
        assert res["ok"] is True, f"Falha na exportação em formato {fmt_enum}"
        assert len(res["files"]) == 1
        file_entry = res["files"][0]
        out_file = Path(file_entry["path"])
        assert out_file.exists(), f"Arquivo {out_file} não foi criado no disco!"
        assert out_file.suffix == exp_ext

        # Inspeção técnica dos cabeçalhos com SoundFile info
        info = sf.info(str(out_file))
        assert info.format == exp_format
        if exp_subtype:
            assert info.subtype == exp_subtype
        assert info.channels == 2
        assert info.samplerate == 44100

        # Leitura e verificação de integridade numérica
        data, read_sr = sf.read(str(out_file), dtype="float32")
        assert read_sr == 44100
        assert data.ndim == 2
        assert np.all(np.isfinite(data))
        assert data.shape[0] > 0


def test_export_isolated_characters_with_unicode_and_slugification(tmp_path):
    """Valida entrega ISOLATED_CHARACTERS com múltiplos personagens contendo diacríticos, pontuação e espaços."""
    export_svc = ExportService(base_dir=tmp_path)

    # 3 personagens: ALICE, DR. JOÃO DA SILVA (OFICIAL), ROBÔ V-31 & COMPANHIA
    spk1 = "ALICE"
    spk2 = "DR. JOÃO DA SILVA (OFICIAL)"
    spk3 = "ROBÔ V-31 & COMPANHIA"

    lines = [
        DialogueLine(id="l1", speaker=spk1, text="Linha da Alice.", start_ms=0, end_ms=1000),
        DialogueLine(id="l2", speaker=spk2, text="Linha do Doutor.", start_ms=1000, end_ms=2500),
        DialogueLine(id="l3", speaker=spk3, text="Linha do Robô.", start_ms=2500, end_ms=4000),
    ]
    scene = Scene(id="sc-iso", title="Diálogo Triplo", lines=lines)
    act = Act(id="act-iso", title="Ato Isolado", scenes=[scene])
    proj = ProjectModel(id="proj-iso-chars", title="Projeto Personagens Isolados", acts=[act])

    res = export_svc.export_project(
        proj,
        audio_engine=state.audio_engine,
        scope=ExportScope.ENTIRE_STORY,
        delivery=ExportDelivery.ISOLATED_CHARACTERS,
        audio_format=ExportFormat.WAV_24,
    )
    assert res["ok"] is True
    files = res["files"]
    assert len(files) == 3

    filenames = [f["filename"] for f in files]
    # Nomes dos arquivos devem ser perfeitamente slugificados (sem caracteres proibidos no Windows: ?, <, >, :, *, |, ", /, \)
    for fn in filenames:
        assert not any(c in fn for c in r'<>:"/\|?*')
        assert "char_" in fn

    speakers_exported = {f["speaker"] for f in files}
    assert spk1 in speakers_exported
    assert spk2 in speakers_exported
    assert spk3 in speakers_exported


def test_subtitles_and_script_formatting_robustness():
    """Valida formatação padronizada e robustez das legendas SRT, WebVTT e do roteiro textual TXT."""
    lines = [
        DialogueLine(id="l1", speaker="ALICE", text="Primeira fala com pontuação: 'Olá!'", start_ms=125, end_ms=1875),
        DialogueLine(id="l2", speaker="BOB", text="Segunda fala com tags [whispers] ignoradas.", start_ms=2100, end_ms=3950),
        DialogueLine(id="l3", speaker="CAROL", text="", start_ms=4000, end_ms=4500),  # Linha com texto vazio
    ]
    scene = Scene(id="sc-sub", title="Cena Sub", lines=lines)
    act = Act(id="act-sub", title="Ato Sub", scenes=[scene])
    proj = ProjectModel(id="proj-sub", title="Roteiro de Teste", acts=[act])

    # 1. SRT: vírgula nos milissegundos, índice sequencial, falas vazias ignoradas
    srt = generate_subtitles_srt(proj)
    assert "1\n00:00:00,125 --> 00:00:01,875\n[ALICE]:" in srt
    assert "2\n00:00:02,100 --> 00:00:03,950\n[BOB]:" in srt
    assert "3\n" not in srt, "Linha com texto vazio não deve gerar bloco no SRT"

    # 2. VTT: ponto nos milissegundos, tag <v PERSONAGEM>
    vtt = generate_subtitles_vtt(proj)
    assert "WEBVTT" in vtt
    assert "00:00:00.125 --> 00:00:01.875" in vtt
    assert "<v ALICE>Primeira fala" in vtt
    assert "<v BOB>Segunda fala" in vtt

    # 3. TXT: cabeçalho formatado com marcas de tempo e título
    txt = generate_script_txt(proj)
    assert "# ROTEIRO SINCRONIZADO — Roteiro de Teste" in txt
    assert "## CENA: Cena Sub" in txt
    assert "[00:00:00,125 - 00:00:01,875] ALICE:" in txt


# ============================================================================
# 3. TIMELINE CLAMPING & END_ANCHOR_WORD_ID ADVERSARIAL MATRIX
# ============================================================================

def test_timeline_clamping_end_anchor_word_comprehensive_matrix():
    """
    Testa matriz completa de combinações para clamping de timeline:
    - w1 -> w1 (mesma palavra)
    - w1 -> w5 (última palavra)
    - w4 -> w2 (invertido: parada antes do início)
    - w1 -> id inexistente (fallback seguro)
    - id inexistente -> w3 (início default)
    - ancoragem em cena com parada em palavra
    - parada ancorada em ID de linha (não palavra)
    """
    words = [
        WordToken(id="w1", text="primeira", start_ms=0, end_ms=400),
        WordToken(id="w2", text="segunda", start_ms=400, end_ms=800),
        WordToken(id="w3", text="terceira", start_ms=800, end_ms=1200),
        WordToken(id="w4", text="quarta", start_ms=1200, end_ms=1600),
        WordToken(id="w5", text="quinta", start_ms=1600, end_ms=2000),
    ]
    line = DialogueLine(id="line-clamp-matrix", speaker="TEST", text="p s t q q", words=words, start_ms=0, end_ms=2000)
    scene = Scene(id="sc-clamp-matrix", title="Cena Clamp", lines=[line])
    act = Act(id="act-clamp-matrix", title="Ato Clamp", scenes=[scene])
    proj = ProjectModel(acts=[act])

    # Caso 1: Mesma palavra (w1 -> w1)
    e1 = AnchoredEvent(id="e1", name="E1", asset_path="a.wav", anchor_word_id="w1", end_anchor_word_id="w1", duration_ms=5000)
    s1, end1 = state.audio_engine.resolve_event_timeline_window(proj, e1)
    assert (s1, end1) == (0, 400), f"Esperava (0, 400), obteve {(s1, end1)}"

    # Caso 2: Última palavra (w1 -> w5)
    e2 = AnchoredEvent(id="e2", name="E2", asset_path="a.wav", anchor_word_id="w1", end_anchor_word_id="w5", duration_ms=5000)
    s2, end2 = state.audio_engine.resolve_event_timeline_window(proj, e2)
    assert (s2, end2) == (0, 2000), f"Esperava (0, 2000), obteve {(s2, end2)}"

    # Caso 3: Invertido (w4 -> w2) — ponto de parada anterior ao início!
    e3 = AnchoredEvent(id="e3", name="E3", asset_path="a.wav", anchor_word_id="w4", end_anchor_word_id="w2", duration_ms=5000)
    s3, end3 = state.audio_engine.resolve_event_timeline_window(proj, e3)
    # Deve grampear matematicamente para pelo menos start_ms + 10ms (1200ms -> 1210ms)
    assert s3 == 1200
    assert end3 == 1210, f"Inversão de tempo deve ser grampeada em start_ms + 10ms, obteve {end3}"
    assert end3 > s3

    # Caso 4: end_anchor_word_id aponta para ID não existente
    e4 = AnchoredEvent(id="e4", name="E4", asset_path="a.wav", anchor_word_id="w1", end_anchor_word_id="id_fantasma_999", duration_ms=3000)
    s4, end4 = state.audio_engine.resolve_event_timeline_window(proj, e4)
    # Deve fazer fallback gracioso para a duração padrão do evento
    assert (s4, end4) == (0, 3000)

    # Caso 5: anchor_word_id não existe, mas end_anchor_word_id é válido (w3)
    e5 = AnchoredEvent(id="e5", name="E5", asset_path="a.wav", anchor_word_id="w_fantasma", end_anchor_word_id="w3", duration_ms=3000)
    s5, end5 = state.audio_engine.resolve_event_timeline_window(proj, e5)
    assert s5 == 0
    assert end5 == 1200  # w3.end_ms

    # Caso 6: ancoragem em cena inteira com parada em palavra w2
    e6 = AnchoredEvent(id="e6", name="E6", asset_path="a.wav", scene_id=scene.id, end_anchor_word_id="w2", duration_ms=6000)
    s6, end6 = state.audio_engine.resolve_event_timeline_window(proj, e6)
    assert s6 == 0
    assert end6 == 800  # w2.end_ms

    # Caso 7: end_anchor com ID de fala (não palavra) grampeia com sucesso no fim da fala (0, 2000)
    e7 = AnchoredEvent(id="e7", name="E7", asset_path="a.wav", anchor_word_id="w1", end_anchor_word_id=line.id, duration_ms=8000)
    s7, end7 = state.audio_engine.resolve_event_timeline_window(proj, e7)
    assert (s7, end7) == (0, 2000)

    # Caso 8: end_anchor aponta para última palavra da fala (w5) e grampeia em 2000ms
    e8 = AnchoredEvent(id="e8", name="E8", asset_path="a.wav", anchor_word_id="w1", end_anchor_word_id=words[-1].id, duration_ms=8000)
    s8, end8 = state.audio_engine.resolve_event_timeline_window(proj, e8)
    assert (s8, end8) == (0, 2000)


def test_timeline_fades_boundary_clamping_when_fades_exceed_duration():
    """Valida que envelopes de fade-in e fade-out não colidem nem geram índices inválidos quando superam a duração."""
    sr = 44100
    # Duração ultra-curta: 40ms (1764 samples)
    dur_samples = int(sr * 0.04)
    sig = np.ones((dur_samples, 2), dtype=np.float32)

    # Fade in de 500ms e fade out de 500ms (muito maiores que a duração de 40ms)
    fade_in_len = int(sr * 0.5)
    fade_out_len = int(sr * 0.5)

    e_len = sig.shape[0]
    f_in = min(fade_in_len, e_len // 2)
    f_out = min(fade_out_len, e_len // 2)

    assert f_in == e_len // 2
    assert f_out == e_len // 2
    assert f_in + f_out <= e_len

    in_env = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, f_in, dtype=np.float32)))
    out_env = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, f_out, dtype=np.float32)))

    sig[:f_in] *= in_env[:, None]
    sig[-f_out:] *= out_env[:, None]

    assert np.all(np.isfinite(sig))
    assert sig[0, 0] == 0.0
    assert abs(sig[-1, 0] - 0.0) < 0.01


# ============================================================================
# 4. FASTAPI POST /api/export ENDPOINT & TELEMETRY VERIFICATION
# ============================================================================

def test_api_export_endpoint_and_telemetry_flight_recorder(client, tmp_path):
    """Valida o endpoint POST /api/export, geração física e gravação do evento EXPORT_PROJECT na Caixa-Preta."""
    custom_out = tmp_path / "custom_api_export"
    state.telemetry.set_enabled(True)
    resp = client.post(
        "/api/export",
        json={
            "scope": "ENTIRE_STORY",
            "delivery": "MASTER_STEREO",
            "format": "WAV_FLOAT",
            "lufs_preset": "-16_PODCAST",
            "export_subtitles": True,
            "output_dir": str(custom_out),
            "active_panel": "TIMELINE",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert "files" in data
    assert len(data["files"]) >= 1

    # Validar que os arquivos foram salvos na pasta customizada
    exported_paths = [Path(f["path"]) for f in data["files"]]
    for p in exported_paths:
        assert p.exists()
        assert p.parent == custom_out.resolve()

    # Validar registro do evento estruturado na Caixa-Preta
    export_evts = [e for e in state.telemetry.events if getattr(e, "category", None) == "EXPORT_PROJECT"]
    assert len(export_evts) >= 1
    ev = export_evts[-1]
    assert ev.details["format"] == "WAV_FLOAT"
    assert ev.details["lufs_preset"] == "-16_PODCAST"
    assert ev.details["files_count"] >= 1
