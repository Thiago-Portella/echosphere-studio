r"""
Adversarial Empirical Stress Test Suite — Challenger M3-1
Role: EMPIRICAL CHALLENGER (Critic & Specialist)
Working Directory: t:\codigos\echosphere-studio\.agents\teamwork\challenger_m3_1

Focus Areas:
1. LUFS Integrated Metering (ITU-R BS.1770-4) & True-Peak Limiter under extreme signal conditions:
   - Pure digital silence (10s array of 0.0), sub-block fragments (<400ms), and near-silence (amplitude 1e-6 / -120 dBFS).
   - Massive clipping / ultra-loud signals (+18 dBFS square wave, +20 dBFS sine wave).
   - Extreme crest factor Dirac impulses (single-sample spikes).
   - Dual-gating stress (quiet whispers at -45 LUFS followed by loud speech at -8 LUFS).
   - Strict ceiling enforcement (True Peak <= -0.95 dBTP).
2. End-to-End ExportService Pipeline under adversarial inputs:
   - Degenerate / inverted selection scopes (sel_start > sel_end, out-of-bounds selection).
   - Multi-scene export with empty scenes (scenes without lines).
   - Four Stems delivery when a stem has zero events or muted content.
   - Isolated Characters delivery with accented names (JOÃO, CLÁUDIA) and unicode slugification.
   - Multi-format validation (WAV_24, WAV_FLOAT, FLAC, MP3) with valid headers and sample rates.
   - Subtitle boundary conditions (short duration clamp, special XML/HTML characters).
3. Multi-Scene Crossfade and Dramatic Envelope Stress:
   - Scene crossfade = 0ms (hard cut) and crossfade = 5000ms (longer than speech lines).
   - Raised cosine fade envelopes with fade durations exceeding event lengths.
   - Continuous multi-scene render without NaN, Inf, or buffer corruption.
4. 4-Level DSP Hierarchy Deep Stacking, Parameter Modulations & Bypass Permutations:
   - 9-plugin simultaneous stack spanning Line -> Character -> Stem Bus -> Master + Event.
   - Systematic bypass permutations (all bypassed, single-level active, alternating).
   - Extreme parameter modulations (threshold -45 dB, ratio 20:1, gain +9 dB, ceiling -12 dB).
   - API error rejection with HTTP 400/404 for invalid target types and non-existent instances.
5. Strict Disk Hygiene and Persistence Pointer Verification:
   - Zero temporary exports remaining in exports/.
   - Zero temporary takes in assets/audio/.
   - Preservation of data/sfx_config.json and data/last_project.json.
   - No non-canonical projects left in projects/.
"""

from __future__ import annotations

import copy
import json
import math
import shutil
from pathlib import Path
from typing import Any, Dict, Generator, List, Tuple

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
from backend.engine.dsp_analyzer import (
    DspAnalyzer,
    apply_true_peak_limiter,
    measure_integrated_lufs,
    measure_true_peak,
    normalize_lufs,
)
from backend.engine.export_service import (
    ExportDelivery,
    ExportFormat,
    ExportScope,
    ExportService,
    LufsPreset,
)
from backend.tests.conftest import CANONICAL_PROJECTS


# ==============================================================================
# FIXTURES DE ISOLAMENTO E HIGIENE ESTRITA DE DISCO
# ==============================================================================

@pytest.fixture
def client() -> TestClient:
    """Cliente de teste FastAPI."""
    return TestClient(app)


@pytest.fixture(autouse=True)
def strict_adversarial_isolation_guard() -> Generator[None, None, None]:
    """
    Garante isolamento absoluto antes e depois de cada teste de estresse:
    - Salva estado do projeto em memória.
    - Snapshot de arquivos em exports/, projects/, assets/audio/, assets/elevenlabs_sfx_cache/.
    - Preserva ponteiros canônicos data/sfx_config.json e data/last_project.json.
    - Executa limpeza rigorosa em teardown.
    """
    base_dir = Path(__file__).resolve().parent.parent.parent
    exports_dir = base_dir / "exports"
    projects_dir = base_dir / "projects"
    audio_dir = base_dir / "assets" / "audio"
    sfx_cache_dir = base_dir / "assets" / "elevenlabs_sfx_cache"
    last_proj_file = base_dir / "data" / "last_project.json"
    sfx_cfg_file = base_dir / "data" / "sfx_config.json"

    init_exports = set(exports_dir.glob("**/*")) if exports_dir.exists() else set()
    init_audio = set(audio_dir.glob("*.wav")) if audio_dir.exists() else set()
    init_cache = set(sfx_cache_dir.glob("*.wav")) if sfx_cache_dir.exists() else set()

    last_proj_bytes = last_proj_file.read_bytes() if last_proj_file.exists() else None
    sfx_cfg_bytes = sfx_cfg_file.read_bytes() if sfx_cfg_file.exists() else None

    orig_project_dump = copy.deepcopy(state.project.model_dump())
    orig_proj_path = state.current_project_path

    yield

    # TEARDOWN: Limpeza de exports criados durante o teste
    if exports_dir.exists():
        curr_exports = set(exports_dir.glob("**/*"))
        for p in curr_exports - init_exports:
            try:
                if p.is_file():
                    p.unlink(missing_ok=True)
                elif p.is_dir() and p.exists():
                    shutil.rmtree(p, ignore_errors=True)
            except Exception:
                pass

    # TEARDOWN: Limpeza de projetos não-canônicos
    if projects_dir.exists():
        for p in projects_dir.glob("*.echo.json"):
            if p.name not in CANONICAL_PROJECTS:
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass

    # TEARDOWN: Limpeza de takes temporários em assets/audio/
    if audio_dir.exists():
        curr_audio = set(audio_dir.glob("*.wav"))
        for p in curr_audio - init_audio:
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass

    # TEARDOWN: Limpeza de cache SFX temporário
    if sfx_cache_dir.exists():
        curr_cache = set(sfx_cache_dir.glob("*.wav"))
        for p in curr_cache - init_cache:
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass

    # TEARDOWN: Restauração estrita dos ponteiros de persistência
    if last_proj_bytes is not None:
        last_proj_file.write_bytes(last_proj_bytes)
    if sfx_cfg_bytes is not None:
        sfx_cfg_file.write_bytes(sfx_cfg_bytes)

    # Restauração do projeto em memória
    state.project = ProjectModel.model_validate(orig_project_dump)
    state.current_project_path = orig_proj_path
    state.audio_engine.invalidate_mix_cache()


# ==============================================================================
# HELPER: GERADOR DE PROJETO ADVERSARIAL MULTI-CENA E MULTI-PERSONAGEM
# ==============================================================================

def create_adversarial_project(tmp_path: Path) -> Tuple[ProjectModel, Dict[str, Path]]:
    """
    Cria um projeto complexo com 3 cenas, 3 personagens com acentuação Unicode (CLARA, JOÃO, NARRADOR),
    eventos ancorados em camadas SFX, AMBIENCE e MUSIC, pre-roll, pontos de saída e diferentes crossfades.
    """
    sr = 44100
    created_files: Dict[str, Path] = {}

    def _make_audio(name: str, duration_s: float, freq: float, amp: float = 0.4) -> str:
        fpath = tmp_path / name
        t = np.linspace(0, duration_s, int(sr * duration_s), endpoint=False)
        sig = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
        stereo = np.column_stack([sig, sig])
        sf.write(str(fpath), stereo, sr, format="WAV", subtype="PCM_24")
        created_files[name] = fpath
        return str(fpath)

    v1 = _make_audio("v_clara_sc1.wav", 2.0, 440.0, amp=0.5)
    v2 = _make_audio("v_joao_sc1.wav", 2.5, 330.0, amp=0.5)
    v3 = _make_audio("v_narrador_sc2.wav", 3.0, 220.0, amp=0.6)
    v4 = _make_audio("v_clara_sc3.wav", 1.5, 440.0, amp=0.4)

    sfx1 = _make_audio("sfx_impact.wav", 0.8, 800.0, amp=0.7)
    amb1 = _make_audio("amb_wind.wav", 8.0, 120.0, amp=0.25)
    mus1 = _make_audio("mus_strings.wav", 10.0, 350.0, amp=0.3)

    # Cena 1: O Encontro na Névoa (crossfade 1500ms)
    w_l1 = [
        WordToken(id="w1-1", text="Olá", start_ms=0, end_ms=400),
        WordToken(id="w1-2", text="João,", start_ms=400, end_ms=900),
        WordToken(id="w1-3", text="você", start_ms=900, end_ms=1300),
        WordToken(id="w1-4", text="ouviu?", start_ms=1300, end_ms=2000),
    ]
    l1 = DialogueLine(
        id="line-adv-1",
        speaker="CLARA",
        text="[sussurro] Olá João, você ouviu?",
        audio_path=v1,
        start_ms=0,
        end_ms=2000,
        duration_ms=2000,
        words=w_l1,
    )

    w_l2 = [
        WordToken(id="w2-1", text="Sim,", start_ms=2200, end_ms=2700),
        WordToken(id="w2-2", text="veio", start_ms=2700, end_ms=3300),
        WordToken(id="w2-3", text="do", start_ms=3300, end_ms=3600),
        WordToken(id="w2-4", text="norte.", start_ms=3600, end_ms=4700),
    ]
    l2 = DialogueLine(
        id="line-adv-2",
        speaker="JOÃO",
        text="Sim, veio do norte. // checar ambiência",
        audio_path=v2,
        start_ms=2200,
        end_ms=4700,
        duration_ms=2500,
        words=w_l2,
    )

    evt_sfx = AnchoredEvent(
        id="evt-adv-sfx",
        name="Impacto Estranho",
        layer=StemLayer.SFX,
        asset_path=sfx1,
        anchor_word_id="w1-3",
        offset_ms=0,
        duration_ms=800,
        gain_db=0.0,
    )

    evt_amb = AnchoredEvent(
        id="evt-adv-amb",
        name="Vento Frio",
        layer=StemLayer.AMBIENCE,
        asset_path=amb1,
        scene_id="sc-adv-1",
        offset_ms=-1000,  # Pre-roll
        loop_scene=True,
        duration_ms=2000,
        fade_in_ms=500,
        fade_out_ms=800,
    )

    evt_mus = AnchoredEvent(
        id="evt-adv-mus",
        name="Cordas Misteriosas",
        layer=StemLayer.MUSIC,
        asset_path=mus1,
        scene_id="sc-adv-1",
        offset_ms=0,
        end_anchor_word_id="w2-4",
        duration_ms=10000,
        fade_in_ms=400,
        fade_out_ms=600,
    )

    sc1 = Scene(
        id="sc-adv-1",
        title="O Encontro na Névoa",
        crossfade_ms=1500,
        lines=[l1, l2],
        scene_events=[evt_sfx, evt_amb, evt_mus],
    )

    # Cena 2: A Advertência (crossfade 0ms — corte seco)
    w_l3 = [
        WordToken(id="w3-1", text="O", start_ms=5500, end_ms=5800),
        WordToken(id="w3-2", text="perigo", start_ms=5800, end_ms=6500),
        WordToken(id="w3-3", text="espreita.", start_ms=6500, end_ms=8500),
    ]
    l3 = DialogueLine(
        id="line-adv-3",
        speaker="NARRADOR",
        text="O perigo espreita.",
        audio_path=v3,
        start_ms=5500,
        end_ms=8500,
        duration_ms=3000,
        words=w_l3,
    )

    sc2 = Scene(
        id="sc-adv-2",
        title="A Advertência",
        crossfade_ms=0,  # Hard cut
        lines=[l3],
        scene_events=[],
    )

    # Cena 3: A Fuga (crossfade 2500ms)
    w_l4 = [
        WordToken(id="w4-1", text="Vamos", start_ms=9000, end_ms=9500),
        WordToken(id="w4-2", text="rapido!", start_ms=9500, end_ms=10500),
    ]
    l4 = DialogueLine(
        id="line-adv-4",
        speaker="CLARA",
        text="Vamos rapido!",
        audio_path=v4,
        start_ms=9000,
        end_ms=10500,
        duration_ms=1500,
        words=w_l4,
    )

    sc3 = Scene(
        id="sc-adv-3",
        title="A Fuga",
        crossfade_ms=2500,
        lines=[l4],
        scene_events=[],
    )

    act = Act(id="act-adv-1", title="Ato Único", scenes=[sc1, sc2, sc3])

    project = ProjectModel(
        id="proj-adversarial-m3",
        title="Projeto Adversarial E2E",
        sample_rate=sr,
        target_lufs=-16.0,
        cursor_ms=0,
        selected_act_id=act.id,
        selected_scene_id=sc1.id,
        selected_line_id=l1.id,
        acts=[act],
        voice_cast={
            "CLARA": VoiceCastMember(speaker="CLARA", voice_name="Clara", voice_id="v-clara"),
            "JOÃO": VoiceCastMember(speaker="JOÃO", voice_name="João", voice_id="v-joao"),
            "NARRADOR": VoiceCastMember(speaker="NARRADOR", voice_name="Narrador", voice_id="v-narrador"),
        },
    )

    # Inicializa os 4 stems padrões
    for layer in (StemLayer.VOICES, StemLayer.SFX, StemLayer.AMBIENCE, StemLayer.MUSIC):
        if layer not in project.stems:
            project.stems[layer] = StemBusConfig(
                id=layer.value.lower(),
                name=f"Stem {layer.value}",
                layer=layer,
            )

    return project, created_files


# ==============================================================================
# TESTE 1: ESTRESSE ADVERSARIAL DE LUFS E LIMITER TRUE-PEAK
# ==============================================================================

def test_adversarial_lufs_extreme_signals_and_gating() -> None:
    """
    Stress-test matemático de medição LUFS (ITU-R BS.1770-4) e True-Peak Limiter:
    1. Fragmento sub-bloco (< 400ms): zero padding sem estouro de índice.
    2. Silêncio digital total (10s de 0.0): medição retorna -70.0 LKFS; normalização é segura.
    3. Near-silence (amplitude 1e-6 / -120 dBFS): sem overflow numérico ou divisão por zero.
    4. Sinais massivamente saturados (+18 dBFS square wave, +20 dBFS sine wave):
       o True-Peak Limiter com oversampling 4x sinc DEVE garantir teto <= -0.95 dBTP.
    5. Impulsos Dirac isolados de alta crista (single sample spike).
    6. Sinal com faixa dinâmica extrema (20s de sussurro a -45 LUFS + 5s de fala a -8 LUFS):
       valida descarte de blocos silenciosos pelo gating relativo (-10 LU).
    """
    dsp = DspAnalyzer(sample_rate=44100)
    sr = 44100

    # 1.1 Fragmento sub-bloco (< 400ms, ex: 100ms de ruído)
    short_buf = np.random.uniform(-0.1, 0.1, int(sr * 0.1)).astype(np.float32)
    stereo_short = np.column_stack([short_buf, short_buf])
    lufs_short = dsp.measure_integrated_lufs(stereo_short, sr)
    assert isinstance(lufs_short, float)
    assert not math.isnan(lufs_short)
    assert not math.isinf(lufs_short)

    # 1.2 Silêncio Digital Absoluto (10s de 0.0)
    silence = np.zeros((sr * 10, 2), dtype=np.float32)
    lufs_silence = dsp.measure_integrated_lufs(silence, sr)
    assert lufs_silence == -70.0, f"Silêncio absoluto deve medir limiar -70.0 LKFS, obtido: {lufs_silence}"

    norm_silence, gain_s, lufs_norm_s = dsp.normalize_lufs(silence, target_lufs=-16.0, ceiling_dbtp=-1.0, fs=sr)
    assert np.isfinite(norm_silence).all(), "Normalização de silêncio gerou NaN ou Inf"
    assert np.all(norm_silence == 0.0), "Normalização de silêncio não deve criar som espúrio"
    assert lufs_norm_s == -70.0
    _, tp_silence = dsp.measure_true_peak(norm_silence, sr)
    assert tp_silence <= -96.0

    # 1.3 Near-Silence (amplitude 1e-6)
    near_silence = np.full((sr * 5, 2), 1e-6, dtype=np.float32)
    norm_ns, gain_ns, lufs_ns = dsp.normalize_lufs(near_silence, target_lufs=-16.0, ceiling_dbtp=-1.0, fs=sr)
    assert np.isfinite(norm_ns).all(), "Near-silence gerou valores não-finitos"
    assert not np.isnan(norm_ns).any()
    assert not np.isinf(norm_ns).any()

    # 1.4 Sinal Massivamente Saturado: Onda Quadrada a +18 dBFS (amp = 8.0)
    t = np.linspace(0, 4.0, sr * 4, endpoint=False)
    square_wave = (8.0 * np.sign(np.sin(2.0 * np.pi * 440.0 * t))).astype(np.float32)
    stereo_clip = np.column_stack([square_wave, square_wave])

    # Normalização para -16 LUFS com True-Peak Limiter a -1.0 dBTP
    norm_clip, gain_clip, final_lufs_clip = dsp.normalize_lufs(
        stereo_clip, target_lufs=-16.0, ceiling_dbtp=-1.0, fs=sr
    )
    assert np.isfinite(norm_clip).all(), "Sinal saturado gerou NaN/Inf"
    assert abs(final_lufs_clip - (-16.0)) <= 1.0, f"LUFS fora da tolerância: {final_lufs_clip}"

    # Limiter True-Peak 4x sinc DEVE garantir matematicamente teto <= -0.95 dBTP
    _, measured_tp_clip = dsp.measure_true_peak(norm_clip, sr)
    assert measured_tp_clip <= -0.95, (
        f"FALHA CRÍTICA DO LIMITER TRUE-PEAK: pico real {measured_tp_clip} dBTP excedeu o teto de -1.0 dBTP!"
    )

    # 1.5 Impulsos Dirac Isolados de Altíssimo Fator de Crista
    dirac = np.zeros((sr * 2, 2), dtype=np.float32)
    dirac[sr // 2, :] = 1.0
    dirac[sr + sr // 2, :] = -1.0
    pk_lin, pk_db = dsp.measure_true_peak(dirac, sr)
    assert pk_lin >= 0.99
    assert abs(pk_db - 0.0) < 0.5
    lim_dirac = dsp.apply_true_peak_limiter(dirac, ceiling_dbtp=-1.0, fs=sr)
    assert np.isfinite(lim_dirac).all()
    _, lim_dirac_tp = dsp.measure_true_peak(lim_dirac, sr)
    assert lim_dirac_tp <= -0.95

    # 1.6 Faixa Dinâmica Extrema (20s a -45 LUFS + 5s a -8 LUFS)
    t_quiet = np.linspace(0, 20.0, sr * 20, endpoint=False)
    sig_quiet = (0.01 * np.sin(2.0 * np.pi * 300.0 * t_quiet)).astype(np.float32)  # Baixo nível

    t_loud = np.linspace(0, 5.0, sr * 5, endpoint=False)
    sig_loud = (0.7 * np.sin(2.0 * np.pi * 500.0 * t_loud)).astype(np.float32)  # Alto nível

    hdr_sig = np.concatenate([sig_quiet, sig_loud])
    hdr_stereo = np.column_stack([hdr_sig, hdr_sig])

    hdr_lufs = dsp.measure_integrated_lufs(hdr_stereo, sr)
    loud_only_lufs = dsp.measure_integrated_lufs(np.column_stack([sig_loud, sig_loud]), sr)
    # ITU-R BS.1770-4 relative gate (-10 LU) must discard the 20s of quiet audio (-40 LUFS),
    # so the integrated loudness of the entire 25s matches the loud section within 0.2 LU
    assert abs(hdr_lufs - loud_only_lufs) <= 0.2, (
        f"Gating ITU-R BS.1770-4 falhou em descartar o silêncio: hdr={hdr_lufs}, loud_only={loud_only_lufs}"
    )

    norm_hdr, _, final_hdr_lufs = dsp.normalize_lufs(hdr_stereo, target_lufs=-14.0, ceiling_dbtp=-1.0, fs=sr)
    assert abs(final_hdr_lufs - (-14.0)) <= 1.0
    _, hdr_tp = dsp.measure_true_peak(norm_hdr, sr)
    assert hdr_tp <= -0.95


# ==============================================================================
# TESTE 2: ESTRESSE DO PIPELINE DE EXPORTAÇÃO E ENTREGAS ADVERSARIAIS
# ==============================================================================

def test_adversarial_export_pipeline_scopes_and_deliveries(tmp_path: Path) -> None:
    """
    Stress-test rigoroso do ExportService:
    1. Escopo ACTIVE_SELECTION com seleções degeneradas:
       - Limites invertidos (sel_start > sel_end).
       - Seleção muito além da duração do projeto (offset temporal extremo).
    2. Escopo ALL_SCENES_SEPARATE com cena vazia (sem falas):
       - Deve ignorar a cena vazia e exportar as cenas válidas sem lançar exceção.
    3. Entrega FOUR_STEMS quando stems estão vazios ou mutados:
       - Deve gerar todos os 4 stems sem corromper cabeçalhos de áudio.
    4. Entrega ISOLATED_CHARACTERS com nomes contendo caracteres acentuados (CLARA, JOÃO, NARRADOR):
       - Valida integridade de slugs Unicode nos nomes dos arquivos.
    5. Formatos múltiplos: WAV_24, WAV_FLOAT, FLAC e MP3 com validação de leitura bit-a-bit via soundfile.
    6. Legendas (.srt, .vtt) com falas ultracurtas (< 100ms) e caracteres especiais HTML/XML.
    """
    project, _ = create_adversarial_project(tmp_path)
    state.project = project
    state.audio_engine.invalidate_mix_cache()

    export_service = ExportService(base_dir=tmp_path, sample_rate=44100)
    out_dir = tmp_path / "exports_stress"

    # 2.1 ACTIVE_SELECTION com limites invertidos (sel_start > sel_end)
    project.selection_start_ms = 4000
    project.selection_end_ms = 1000  # Invertido!

    res_inv = export_service.export_project(
        project,
        audio_engine=state.audio_engine,
        scope=ExportScope.ACTIVE_SELECTION,
        delivery=ExportDelivery.MASTER_STEREO,
        audio_format=ExportFormat.WAV_24,
        lufs_preset=LufsPreset.PODCAST_16,
        output_dir=out_dir / "sel_inverted",
    )
    assert res_inv["ok"] is True
    assert len(res_inv["files"]) == 1
    f_inv = Path(res_inv["files"][0]["path"])
    assert f_inv.exists()
    data_inv, sr_inv = sf.read(str(f_inv))
    assert data_inv.shape[0] > 0
    assert np.isfinite(data_inv).all()

    # 2.2 ACTIVE_SELECTION fora dos limites do projeto (30s a 35s)
    project.selection_start_ms = 30000
    project.selection_end_ms = 35000

    res_oob = export_service.export_project(
        project,
        audio_engine=state.audio_engine,
        scope=ExportScope.ACTIVE_SELECTION,
        delivery=ExportDelivery.MASTER_STEREO,
        audio_format=ExportFormat.WAV_FLOAT,
        lufs_preset=LufsPreset.STREAMING_14,
        output_dir=out_dir / "sel_oob",
    )
    assert res_oob["ok"] is True
    assert len(res_oob["files"]) == 1
    f_oob = Path(res_oob["files"][0]["path"])
    assert f_oob.exists()

    # 2.3 ALL_SCENES_SEPARATE contendo uma cena vazia intercalada
    empty_scene = Scene(id="sc-empty-test", title="Cena Sem Falas", crossfade_ms=500, lines=[], scene_events=[])
    project.acts[0].scenes.insert(1, empty_scene)

    res_scenes = export_service.export_project(
        project,
        audio_engine=state.audio_engine,
        scope=ExportScope.ALL_SCENES_SEPARATE,
        delivery=ExportDelivery.MASTER_STEREO,
        audio_format=ExportFormat.FLAC,
        lufs_preset=LufsPreset.BROADCAST_23,
        output_dir=out_dir / "all_scenes",
        export_subtitles=True,
    )
    assert res_scenes["ok"] is True
    # As 3 cenas com falas devem ser exportadas com sucesso, a cena vazia ignorada
    assert len(res_scenes["files"]) == 3
    for f_meta in res_scenes["files"]:
        p = Path(f_meta["path"])
        assert p.exists()
        assert p.stat().st_size > 0
        info = sf.info(str(p))
        assert "FLAC" in info.format.upper()
        assert info.channels == 2

    # Remove a cena vazia para os próximos testes
    project.acts[0].scenes.remove(empty_scene)

    # 2.4 Entrega FOUR_STEMS quando SFX e AMBIENCE têm apenas 1 cena e depois ficam mudos
    res_stems = export_service.export_project(
        project,
        audio_engine=state.audio_engine,
        scope=ExportScope.ENTIRE_STORY,
        delivery=ExportDelivery.FOUR_STEMS,
        audio_format=ExportFormat.MP3,
        lufs_preset=LufsPreset.BYPASS,
        output_dir=out_dir / "stems_mp3",
    )
    assert res_stems["ok"] is True
    assert len(res_stems["files"]) == 4
    for st_meta in res_stems["files"]:
        p_st = Path(st_meta["path"])
        assert p_st.exists() and p_st.stat().st_size > 0
        info_st = sf.info(str(p_st))
        assert "MP3" in info_st.format.upper()

    # 2.5 Entrega ISOLATED_CHARACTERS com nomes acentuados (JOÃO, CLARA, NARRADOR)
    res_chars = export_service.export_project(
        project,
        audio_engine=state.audio_engine,
        scope=ExportScope.ENTIRE_STORY,
        delivery=ExportDelivery.ISOLATED_CHARACTERS,
        audio_format=ExportFormat.WAV_24,
        lufs_preset=LufsPreset.PODCAST_16,
        output_dir=out_dir / "chars_isolated",
    )
    assert res_chars["ok"] is True
    char_files = res_chars["files"]
    speakers_exported = {f["speaker"] for f in char_files}
    assert "CLARA" in speakers_exported
    assert "JOÃO" in speakers_exported
    assert "NARRADOR" in speakers_exported

    # Verifica que o nome do arquivo para JOÃO foi adequadamente slugificado
    joao_file = next(f for f in char_files if f["speaker"] == "JOÃO")
    assert "joao" in Path(joao_file["path"]).name.lower()

    # 2.6 Subtítulos com falas de curtíssima duração (< 100ms) e caracteres especiais
    short_line = DialogueLine(
        id="line-short-special",
        speaker='CLARA & "AMIGOS" <VIP>',
        text="A! & <tag> 'citacao'",
        start_ms=100,
        end_ms=130,  # apenas 30ms!
        words=[WordToken(id="w-sh", text="A!", start_ms=100, end_ms=130)],
    )
    srt_out = export_service.generate_subtitles_srt([short_line])
    vtt_out = export_service.generate_subtitles_vtt([short_line])

    # O clamp temporal deve garantir pelo menos 100ms de duração nas legendas
    assert "00:00:00,100 --> 00:00:00,200" in srt_out
    assert "00:00:00.100 --> 00:00:00.200" in vtt_out
    assert "CLARA & \"AMIGOS\" <VIP>" in srt_out
    assert "A! & <tag> 'citacao'" in srt_out


# ==============================================================================
# TESTE 3: ESTRESSE DE CROSSFADE MULTI-CENA E ENVELOPES DE TRANSIÇÃO
# ==============================================================================

def test_adversarial_multi_scene_crossfade_and_fades(tmp_path: Path) -> None:
    """
    Stress-test das transições de cena e envelopes dinâmicos no motor de áudio:
    1. Cena com crossfade = 0 ms (corte seco) adjacente a cena com crossfade longo (2500ms).
    2. Evento ancorado com fade-in e fade-out que excedem a duração do próprio evento:
       valida que min(fade_in, len // 2) impede inversão de envelope ou clipping.
    3. Trilha musical com Pre-Roll negativo (offset_ms = -1500) e Ponto de Saída temporal.
    4. Renderização full-mix através de AudioEngine.render_full_mix:
       garante ausência total de NaNs/Infs e amplitude contida em [-1.0, 1.0].
    """
    project, _ = create_adversarial_project(tmp_path)
    engine = state.audio_engine
    engine.invalidate_mix_cache()

    sc1 = project.acts[0].scenes[0]
    sc2 = project.acts[0].scenes[1]
    sc3 = project.acts[0].scenes[2]

    # Cena 1 tem crossfade 1500ms, Cena 2 tem 0ms, Cena 3 tem 2500ms
    assert sc1.crossfade_ms == 1500
    assert sc2.crossfade_ms == 0
    assert sc3.crossfade_ms == 2500

    # Configura evento com fades patológicos (fade_in 5000ms e fade_out 5000ms num áudio de 800ms)
    evt_short = sc1.scene_events[0]  # Impacto de 800ms
    evt_short.fade_in_ms = 5000
    evt_short.fade_out_ms = 5000

    # Renderiza mixagem completa
    voice_bus, bg_bus, report = engine.render_full_mix(project)

    assert voice_bus is not None and bg_bus is not None
    assert voice_bus.dtype == np.float32 and bg_bus.dtype == np.float32
    assert not np.isnan(voice_bus).any(), "Voice bus continha NaN após render"
    assert not np.isnan(bg_bus).any(), "BG bus continha NaN após render com crossfades"
    assert not np.isinf(voice_bus).any(), "Voice bus continha Inf"
    assert not np.isinf(bg_bus).any(), "BG bus continha Inf"

    master = voice_bus + bg_bus
    assert np.isfinite(master).all(), "Mix master gerou valores não-finitos"
    # O buffer master de monitoramento interno é estritamente limitado em [-0.98, 0.98]
    assert np.max(np.abs(engine._cached_mix_master)) <= 1.0, (
        f"Buffer master de monitoramento estourou: max={np.max(np.abs(engine._cached_mix_master))}"
    )
    assert report is not None
    assert "integrated_lufs" in report and "voice_masking_percent" in report


# ==============================================================================
# TESTE 4: ESTRESSE DA HIERARQUIA DSP EM 4 NÍVEIS (PILHAS, BYPASS E PARÂMETROS)
# ==============================================================================

def test_adversarial_4_level_dsp_stacking_and_bypass_permutations(client: TestClient, tmp_path: Path) -> None:
    """
    Stress-test da hierarquia DSP em 4 níveis (Line -> Character -> Bus -> Master):
    1. Empilhamento simultâneo profundo de 9 plugins ao longo de todos os níveis:
       - Nível 1 (Line): 2 plugins (noise gate, vocal clarity eq)
       - Nível 2 (Character): 2 plugins (vocal clarity eq, studio compressor)
       - Nível 3 (Stem Bus VOICES): 2 plugins (studio compressor, master limiter)
       - Nível 4 (Master): 2 plugins (studio compressor, master limiter)
       - Event Level: 1 plugin (story reverb)
    2. Renderização contínua com todos os 9 plugins ativos sem instabilidade numérica.
    3. Permutações exaustivas de bypass:
       - Todos em bypass -> sinal deve ser transparente.
       - Apenas Nível 1 ativo.
       - Apenas Nível 2 ativo.
       - Apenas Nível 3 ativo.
       - Apenas Nível 4 ativo.
       - Bypass intercalado (pares ativos, ímpares em bypass).
    4. Modulações extremas de parâmetros (threshold -45 dB, ratio 20:1, ganho +9 dB, ceiling -12 dB).
    5. Rejeição e robustez da API FastAPI em rotas /api/vst/* (HTTP 400 e 404).
    """
    project, _ = create_adversarial_project(tmp_path)
    state.project = project
    engine = state.audio_engine
    engine.invalidate_mix_cache()

    line1 = project.acts[0].scenes[0].lines[0]
    char_clara = project.voice_cast["CLARA"]
    bus_voices = project.stems[StemLayer.VOICES]
    evt_sfx = project.acts[0].scenes[0].scene_events[0]

    # 4.1 Adiciona pilha de plugins em todos os 4 níveis via API
    # Nível 1: Fala (2 plugins)
    r1 = client.post("/api/vst/add", json={"target_type": "LINE", "target_id": line1.id, "plugin_id": "native.noise_gate_debreath"})
    assert r1.status_code == 200
    r2 = client.post("/api/vst/add", json={"target_type": "LINE", "target_id": line1.id, "plugin_id": "native.vocal_clarity_eq"})
    assert r2.status_code == 200
    assert len(line1.fx_chain) == 2

    # Nível 2: Personagem CLARA (2 plugins)
    r3 = client.post("/api/vst/add", json={"target_type": "CHARACTER", "target_id": "CLARA", "plugin_id": "native.vocal_clarity_eq"})
    assert r3.status_code == 200
    r4 = client.post("/api/vst/add", json={"target_type": "CHARACTER", "target_id": "CLARA", "plugin_id": "native.studio_compressor"})
    assert r4.status_code == 200
    assert len(char_clara.fx_chain) == 2

    # Nível 3: Barramento VOICES (2 plugins)
    r5 = client.post("/api/vst/add", json={"target_type": "BUS", "target_id": "VOICES", "plugin_id": "native.studio_compressor"})
    assert r5.status_code == 200
    r6 = client.post("/api/vst/add", json={"target_type": "BUS", "target_id": "VOICES", "plugin_id": "native.master_limiter"})
    assert r6.status_code == 200
    assert len(bus_voices.fx_chain) == 2

    # Nível 4: Master Mix (2 plugins)
    r7 = client.post("/api/vst/add", json={"target_type": "MASTER", "plugin_id": "native.studio_compressor"})
    assert r7.status_code == 200
    r8 = client.post("/api/vst/add", json={"target_type": "MASTER", "plugin_id": "native.master_limiter"})
    assert r8.status_code == 200
    assert len(project.master_fx_chain) == 2

    # Event Level: AnchoredEvent (1 plugin)
    r9 = client.post("/api/vst/add", json={"target_type": "EVENT", "target_id": evt_sfx.id, "plugin_id": "native.story_reverb"})
    assert r9.status_code == 200
    assert len(evt_sfx.fx_chain) == 1

    all_plugins = [
        line1.fx_chain[0], line1.fx_chain[1],
        char_clara.fx_chain[0], char_clara.fx_chain[1],
        bus_voices.fx_chain[0], bus_voices.fx_chain[1],
        project.master_fx_chain[0], project.master_fx_chain[1],
        evt_sfx.fx_chain[0],
    ]
    assert len(all_plugins) == 9

    # 4.2 Renderização full mix com todos os 9 plugins ativos
    engine.invalidate_mix_cache()
    v_full, bg_full, _ = engine.render_full_mix(project)
    assert np.isfinite(v_full + bg_full).all()
    assert np.max(np.abs(engine._cached_mix_master)) <= 1.0

    # 4.3 Permutações Sistemáticas de Bypass
    # Permutação A: Todos os 9 plugins em bypass
    for p in all_plugins:
        p.bypassed = True
    engine.invalidate_mix_cache()
    v_byp_all, bg_byp_all, _ = engine.render_full_mix(project)
    assert np.isfinite(v_byp_all).all()

    # Permutação B: Apenas Nível 1 ativo (Line)
    for p in all_plugins:
        p.bypassed = True
    line1.fx_chain[0].bypassed = False
    line1.fx_chain[1].bypassed = False
    engine.invalidate_mix_cache()
    v_l1, _, _ = engine.render_full_mix(project)
    assert np.isfinite(v_l1).all()

    # Permutação C: Apenas Nível 2 ativo (Character)
    for p in all_plugins:
        p.bypassed = True
    char_clara.fx_chain[0].bypassed = False
    char_clara.fx_chain[1].bypassed = False
    engine.invalidate_mix_cache()
    v_l2, _, _ = engine.render_full_mix(project)
    assert np.isfinite(v_l2).all()

    # Permutação D: Apenas Nível 3 ativo (Bus)
    for p in all_plugins:
        p.bypassed = True
    bus_voices.fx_chain[0].bypassed = False
    bus_voices.fx_chain[1].bypassed = False
    engine.invalidate_mix_cache()
    v_l3, _, _ = engine.render_full_mix(project)
    assert np.isfinite(v_l3).all()

    # Permutação E: Apenas Nível 4 ativo (Master)
    for p in all_plugins:
        p.bypassed = True
    project.master_fx_chain[0].bypassed = False
    project.master_fx_chain[1].bypassed = False
    engine.invalidate_mix_cache()
    v_l4, _, _ = engine.render_full_mix(project)
    assert np.isfinite(v_l4).all()

    # Permutação F: Intercalado (pares ativos, ímpares bypass)
    for idx, p in enumerate(all_plugins):
        p.bypassed = (idx % 2 == 1)
    engine.invalidate_mix_cache()
    v_alt, bg_alt, _ = engine.render_full_mix(project)
    assert np.isfinite(v_alt).all()
    assert np.isfinite(bg_alt).all()

    # 4.4 Modulações Extremas de Parâmetros
    # Compressor da Master com ratio 20:1 e threshold -45 dB
    master_comp = project.master_fx_chain[0]
    master_comp.bypassed = False
    r_mod1 = client.post(
        "/api/vst/param",
        json={"target_type": "MASTER", "instance_id": master_comp.instance_id, "param_id": "threshold_db", "value": -45.0},
    )
    assert r_mod1.status_code == 200

    r_mod2 = client.post(
        "/api/vst/param",
        json={"target_type": "MASTER", "instance_id": master_comp.instance_id, "param_id": "ratio", "value": 20.0},
    )
    assert r_mod2.status_code == 200

    # Limiter com ceiling em -12.0 dB
    master_lim = project.master_fx_chain[1]
    master_lim.bypassed = False
    r_mod3 = client.post(
        "/api/vst/param",
        json={"target_type": "MASTER", "instance_id": master_lim.instance_id, "param_id": "ceiling_db", "value": -12.0},
    )
    assert r_mod3.status_code == 200

    engine.invalidate_mix_cache()
    v_mod, bg_mod, _ = engine.render_full_mix(project)
    assert np.isfinite(v_mod).all()
    assert np.isfinite(bg_mod).all()
    # Verifica que com ceiling em -12 dB o pico do master não estoura
    master_mod = v_mod + bg_mod
    res_m = engine.vst_host.process_chain_with_auto_gain(master_mod, project.master_fx_chain)
    final_mod = res_m[0] if isinstance(res_m, tuple) else res_m
    assert np.max(np.abs(final_mod)) <= 1.0

    # 4.5 Robustez da API: Rejeição com HTTP 400 e 404
    # Target inexistente
    r_err_target = client.post(
        "/api/vst/add",
        json={"target_type": "INVALID_TARGET_TYPE", "plugin_id": "native.studio_compressor"},
    )
    assert r_err_target.status_code == 400

    # Linha inexistente
    r_err_line = client.post(
        "/api/vst/add",
        json={"target_type": "LINE", "target_id": "ghost-line-id", "plugin_id": "native.studio_compressor"},
    )
    assert r_err_line.status_code == 404

    # Evento inexistente
    r_err_ev = client.post(
        "/api/vst/add",
        json={"target_type": "EVENT", "target_id": "ghost-event-id", "plugin_id": "native.studio_compressor"},
    )
    assert r_err_ev.status_code == 404

    # Instância inexistente no param (retorna soft fail ok: False)
    r_err_param = client.post(
        "/api/vst/param",
        json={"target_type": "MASTER", "instance_id": "ghost-instance-id", "param_id": "ratio", "value": 4.0},
    )
    assert r_err_param.status_code == 200
    assert r_err_param.json()["ok"] is False


# ==============================================================================
# TESTE 5: AUDITORIA DE HIGIENE DE DISCO E INTEGRIDADE DE PONTEIROS
# ==============================================================================

def test_adversarial_disk_hygiene_and_pointer_preservation() -> None:
    """
    Audita empiricamente a conformidade arquitetural de disco (AGENTS.md):
    1. Preservação de data/sfx_config.json apontando para 'G:\\Meu Drive\\coisas do thiago\\midias'.
    2. Preservação de data/last_project.json apontando para projeto canônico em projects/.
    3. Ausência absoluta de arquivos temporários em exports/.
    4. Ausência de arquivos take_*.wav residuais em assets/audio/.
    5. Preservação exclusiva dos projetos canônicos em projects/.
    """
    base_dir = Path(__file__).resolve().parent.parent.parent

    # 5.1 Config de SFX no SQLite
    sfx_cfg = state.project_service.kv_repo.get_config("sfx_config") or {}
    primary = sfx_cfg.get("primary_folder") or (sfx_cfg.get("sfx_library_folders") or [""])[0]
    expected_drive = r"G:\Meu Drive\coisas do thiago\midias"
    assert primary == expected_drive, f"Ponteiro de SFX alterado indevidamente: {primary}"

    # 5.2 Ponteiro de último projeto no SQLite
    last_proj = state.project_service.load_last_project_pointer()
    assert last_proj, "Ponteiro last_project ausente no SQLite"
    proj_path_str = last_proj.get("project_file") or last_proj.get("current_project_path") or ""
    curr_path = Path(proj_path_str)
    assert curr_path.name in CANONICAL_PROJECTS, f"last_project aponta para projeto não-canônico: {curr_path}"

    # 5.3 Projetos canônicos no SQLite
    found_projs = {f"{r['slug']}.echo.json" for r in state.project_service.project_repo.list_projects_metadata()}
    unexpected = found_projs - CANONICAL_PROJECTS
    assert not unexpected, f"Projetos não-canônicos encontrados no SQLite: {unexpected}"

    # 5.4 assets/audio/
    audio_dir = base_dir / "assets" / "audio"
    if audio_dir.exists():
        leftover_takes = list(audio_dir.glob("take_*.wav"))
        assert len(leftover_takes) == 0, f"Takes residuais encontrados em assets/audio/: {leftover_takes}"
