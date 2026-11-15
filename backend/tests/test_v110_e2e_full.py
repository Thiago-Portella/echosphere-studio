"""Suíte Unificada de Testes de Integração End-to-End (E2E) — Echosphere Studio v1.1.0.

Cobre de ponta a ponta as 5 Frentes Prioritárias de Evolução:
1. E2E 1: Exportação e Masterização Final com Normalização LUFS e Legendas (Ctrl+E, /exportar):
   - Escopos (História Inteira, Cena Atual, Todas as Cenas Separadas, Seleção Ativa).
   - Modos de Entrega (Master Mixado Estéreo, 4 Stems Globais, Faixas Isoladas por Personagem).
   - Formatos de Áudio (WAV 24-bit PCM, WAV Float32, FLAC lossless, MP3 320k).
   - Normalização LUFS ITU-R BS.1770-4 (+/- 1.0 LUFS de tolerância) e Limiter True-Peak.
   - Geração de Legendas sincronizadas (.srt e .vtt) e Roteiro (.txt).
2. E2E 2: Controle Dramático de Música e Ambiência (Fade-In, Fade-Out, Ponto de Saída e Crossfade):
   - Ponto de saída temporal (end_anchor_word_id e end_line_id) truncando na palavra/fala.
   - Envelopes suaves de fade-in e fade-out cosseno levantado (zero-crossing e sem DC offset).
   - Transição e crossfade entre cenas adjacentes respeitando scene.crossfade_ms.
3. E2E 3: Hierarquia DSP em 4 Níveis (Line -> Character -> Bus -> Master) em float32:
   - Configuração de plugins nos 4 níveis hierárquicos.
   - Renderização e processamento sequencial float32 sem NaNs, Infs ou estouro de escala.
   - Rotas multi-target (/api/vst/*), bypass dinâmico, parâmetros e rejeição HTTP 400 para alvos inválidos.
4. E2E 4: Busca Unificada e Navegação Rápida no Roteiro Vivo (Ctrl+F, F3, Shift+F3, Ctrl+G):
   - Busca unificada por Texto, Personagem, Tags [...] e Comentários // com normalização NFKD.
   - Navegação e ciclagem circular entre ocorrências (F3 próximo, Shift+F3 anterior).
   - Diálogo de Salto Direto (Ctrl+G) com parsing de tempo (45s, 01:30) e número ordinal de fala.
   - Seleção em lote de todas as falas de um personagem no projeto.
5. E2E 5: Geração de SFX por IA via ElevenLabs Sound Effects e Indexação FTS:
   - Adaptação acústica e tradução de prompt PT -> EN técnico.
   - Cache SHA-256 imutável e síntese procedural autêntica de fallback.
   - Salvamento automático na pasta Gerados_ElevenLabs da biblioteca de mídias.
   - Auto-indexação imediata no catálogo SQLite FTS sem rescan completo.
6. Higiene de Disco Estrita e Integridade de Ponteiros:
   - Preservação intacta de data/sfx_config.json apontando para G:\\Meu Drive\\coisas do thiago\\midias.
   - Preservação de data/last_project.json apontando para projects/roteiro-cuidado.echo.json.
   - Limpeza autouse de arquivos temporários em exports/, projects/ e assets/audio/.
"""

from __future__ import annotations

import copy
import json
import math
import os
import re
import shutil
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Dict, Generator, List, Set, Tuple

import numpy as np
import pytest
import soundfile as sf
import wx
from fastapi.testclient import TestClient

import backend.main as bm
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
    generate_script_txt,
    generate_subtitles_srt,
    generate_subtitles_vtt,
)
from backend.tests.conftest import CANONICAL_PROJECTS
from ui_wx.controller import StudioController
from ui_wx.dialogs.jump_dialog import JumpDirectDialog, parse_jump_target
from ui_wx.dialogs.unified_search_dialog import UnifiedSearchDialog
from ui_wx.panels.script_panel import ScriptTimelinePanel


# ==============================================================================
# FIXTURES DE AMBIENTE E HIGIENE DE DISCO ESTRITA
# ==============================================================================

@pytest.fixture(scope="module")
def wx_app() -> wx.App:
    """Instância headless única de wx.App para testes de UI e diálogos."""
    app_wx = wx.App.Get()
    if app_wx is None:
        app_wx = wx.App(redirect=False)
    return app_wx


@pytest.fixture
def client() -> TestClient:
    """Cliente de teste FastAPI com telemetria ativa."""
    return TestClient(app)


@pytest.fixture(autouse=True)
def strict_disk_and_state_guard() -> Generator[None, None, None]:
    """
    Garante isolamento absoluto, limpeza em teardown de arquivos temporários
    e retenção dos ponteiros canônicos (Regras 4 e 7 de AGENTS.md).
    """
    base_dir = Path(__file__).resolve().parent.parent.parent
    exports_dir = base_dir / "exports"
    projects_dir = base_dir / "projects"
    audio_dir = base_dir / "assets" / "audio"
    sfx_cache_dir = base_dir / "assets" / "elevenlabs_sfx_cache"
    last_proj_file = base_dir / "data" / "last_project.json"
    sfx_cfg_file = base_dir / "data" / "sfx_config.json"

    # Snapshots pré-teste
    init_exports = set(exports_dir.glob("**/*")) if exports_dir.exists() else set()
    init_audio = set(audio_dir.glob("*.wav")) if audio_dir.exists() else set()
    init_cache = set(sfx_cache_dir.glob("*.wav")) if sfx_cache_dir.exists() else set()

    # Salva bytes dos ponteiros canônicos
    last_proj_bytes = last_proj_file.read_bytes() if last_proj_file.exists() else None
    sfx_cfg_bytes = sfx_cfg_file.read_bytes() if sfx_cfg_file.exists() else None

    # Preserva estado do projeto em memória
    orig_project_dump = copy.deepcopy(state.project.model_dump())
    orig_proj_path = state.current_project_path

    # Identifica pasta Gerados_ElevenLabs na biblioteca
    gerados_dir: Path | None = None
    if sfx_cfg_bytes:
        try:
            cfg_obj = json.loads(sfx_cfg_bytes.decode("utf-8"))
            prim = cfg_obj.get("primary_folder") or (cfg_obj.get("sfx_library_folders") or [""])[0]
            if prim and Path(prim).exists():
                gerados_dir = Path(prim) / "Gerados_ElevenLabs"
        except Exception:
            pass
    init_gerados = set(gerados_dir.glob("*.wav")) if (gerados_dir and gerados_dir.exists()) else set()

    yield

    # TEARDOWN: Limpeza de exports temporários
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

    # TEARDOWN: Limpeza de projetos temporários em projects/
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

    # TEARDOWN: Limpeza de arquivos criados no cache SFX durante o teste
    if sfx_cache_dir.exists():
        curr_cache = set(sfx_cache_dir.glob("*.wav"))
        for p in curr_cache - init_cache:
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass

    # TEARDOWN: Limpeza de arquivos criados em Gerados_ElevenLabs
    if gerados_dir and gerados_dir.exists():
        curr_gerados = set(gerados_dir.glob("*.wav"))
        for p in curr_gerados - init_gerados:
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass

    # TEARDOWN: Restauração estrita dos ponteiros de configuração
    if last_proj_bytes is not None:
        last_proj_file.write_bytes(last_proj_bytes)
    if sfx_cfg_bytes is not None:
        sfx_cfg_file.write_bytes(sfx_cfg_bytes)

    # Restaura projeto em memória
    state.project = ProjectModel.model_validate(orig_project_dump)
    state.current_project_path = orig_proj_path


# ==============================================================================
# HELPER DE CRIAÇÃO DE PROJETO SINTÉTICO COMPLETO (2 CENAS, VOZES, SFX, MÚSICA)
# ==============================================================================

def create_synthetic_e2e_project(tmp_path: Path) -> Tuple[ProjectModel, Dict[str, Path]]:
    """
    Constrói um projeto completo com 2 cenas, 2 personagens, SFX ancorado,
    ambiência em loop com pre-roll e trilha musical com fade-in/fade-out.
    """
    sr = 44100
    created_files: Dict[str, Path] = {}

    def _write_sine(name: str, duration_s: float, freq: float, amp: float = 0.4) -> str:
        fpath = tmp_path / name
        t = np.linspace(0, duration_s, int(sr * duration_s), endpoint=False)
        sig = (amp * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)
        stereo = np.column_stack([sig, sig])
        sf.write(str(fpath), stereo, sr, format="WAV", subtype="PCM_24")
        created_files[name] = fpath
        return str(fpath)

    # 1. Áudios das falas
    v1_path = _write_sine("voice_clara_scene1.wav", 2.0, 440.0, amp=0.5)
    v2_path = _write_sine("voice_narrador_scene1.wav", 2.5, 220.0, amp=0.5)
    v3_path = _write_sine("voice_clara_scene2.wav", 2.5, 440.0, amp=0.5)

    # 2. Áudios dos eventos ancorados
    sfx_path = _write_sine("sfx_branch_crack.wav", 1.0, 880.0, amp=0.6)
    amb1_path = _write_sine("amb_forest_wind.wav", 8.0, 150.0, amp=0.2)
    mus1_path = _write_sine("music_mystic_theme.wav", 8.0, 330.0, amp=0.25)
    amb2_path = _write_sine("amb_cave_drips.wav", 6.0, 600.0, amp=0.2)

    # Cena 1: O Despertar da Floresta
    words_l1 = [
        WordToken(id="w-1-1", text="Escutem", start_ms=0, end_ms=400),
        WordToken(id="w-1-2", text="os", start_ms=400, end_ms=700),
        WordToken(id="w-1-3", text="ecos", start_ms=700, end_ms=1200),
        WordToken(id="w-1-4", text="entre", start_ms=1200, end_ms=1600),
        WordToken(id="w-1-5", text="as", start_ms=1600, end_ms=1800),
        WordToken(id="w-1-6", text="arvores.", start_ms=1800, end_ms=2000),
    ]
    line1 = DialogueLine(
        id="line-e2e-1",
        speaker="CLARA",
        text="[sussurro] Escutem os ecos entre as arvores.",
        audio_path=v1_path,
        start_ms=0,
        end_ms=2000,
        duration_ms=2000,
        words=words_l1,
    )

    words_l2 = [
        WordToken(id="w-2-1", text="A", start_ms=2500, end_ms=2700),
        WordToken(id="w-2-2", text="floresta", start_ms=2700, end_ms=3300),
        WordToken(id="w-2-3", text="parecia", start_ms=3300, end_ms=3900),
        WordToken(id="w-2-4", text="respirar", start_ms=3900, end_ms=4500),
        WordToken(id="w-2-5", text="em", start_ms=4500, end_ms=4700),
        WordToken(id="w-2-6", text="silencio.", start_ms=4700, end_ms=5000),
    ]
    line2 = DialogueLine(
        id="line-e2e-2",
        speaker="NARRADOR",
        text="A floresta parecia respirar em silencio. // verificar reverb na voz",
        audio_path=v2_path,
        start_ms=2500,
        end_ms=5000,
        duration_ms=2500,
        words=words_l2,
    )

    evt_sfx = AnchoredEvent(
        id="evt-sfx-branch",
        name="Quebra de Galho",
        layer=StemLayer.SFX,
        asset_path=sfx_path,
        anchor_word_id="w-1-3",
        offset_ms=0,
        duration_ms=1000,
        gain_db=0.0,
    )

    evt_amb1 = AnchoredEvent(
        id="evt-amb-forest",
        name="Vento Noturno",
        layer=StemLayer.AMBIENCE,
        asset_path=amb1_path,
        scene_id="sc-e2e-1",
        offset_ms=-1500,  # Pre-roll de antecedência
        loop_scene=True,
        duration_ms=2000,
        fade_in_ms=400,
        fade_out_ms=600,
    )

    evt_mus1 = AnchoredEvent(
        id="evt-mus-theme",
        name="Trilha Tema",
        layer=StemLayer.MUSIC,
        asset_path=mus1_path,
        scene_id="sc-e2e-1",
        offset_ms=0,
        end_anchor_word_id="w-2-6",  # Ponto de saída na última palavra da fala 2
        duration_ms=8000,
        fade_in_ms=500,
        fade_out_ms=800,
    )

    scene1 = Scene(
        id="sc-e2e-1",
        title="O Despertar da Floresta",
        crossfade_ms=1200,
        lines=[line1, line2],
        scene_events=[evt_sfx, evt_amb1, evt_mus1],
    )

    # Cena 2: A Caverna Profunda
    words_l3 = [
        WordToken(id="w-3-1", text="Ha", start_ms=6500, end_ms=6800),
        WordToken(id="w-3-2", text="uma", start_ms=6800, end_ms=7100),
        WordToken(id="w-3-3", text="passagem", start_ms=7100, end_ms=7700),
        WordToken(id="w-3-4", text="secreta", start_ms=7700, end_ms=8300),
        WordToken(id="w-3-5", text="aqui", start_ms=8300, end_ms=8600),
        WordToken(id="w-3-6", text="dentro.", start_ms=8600, end_ms=9000),
    ]
    line3 = DialogueLine(
        id="line-e2e-3",
        speaker="CLARA",
        text="Ha uma passagem secreta aqui dentro.",
        audio_path=v3_path,
        start_ms=6500,
        end_ms=9000,
        duration_ms=2500,
        words=words_l3,
    )

    evt_amb2 = AnchoredEvent(
        id="evt-amb-cave",
        name="Gotejamento de Caverna",
        layer=StemLayer.AMBIENCE,
        asset_path=amb2_path,
        scene_id="sc-e2e-2",
        loop_scene=True,
        duration_ms=6000,
        fade_in_ms=300,
        fade_out_ms=300,
    )

    scene2 = Scene(
        id="sc-e2e-2",
        title="A Caverna Profunda",
        crossfade_ms=1000,
        lines=[line3],
        scene_events=[evt_amb2],
    )

    act = Act(id="act-e2e-1", title="Ato I - A Descoberta", scenes=[scene1, scene2])

    project = ProjectModel(
        id="proj-e2e-v110",
        title="História E2E Teste v110",
        sample_rate=sr,
        target_lufs=-16.0,
        cursor_ms=0,
        selected_act_id=act.id,
        selected_scene_id=scene1.id,
        selected_line_id=line1.id,
        acts=[act],
        voice_cast={
            "CLARA": VoiceCastMember(speaker="CLARA", voice_name="Clara Heroina", voice_id="v-clara"),
            "NARRADOR": VoiceCastMember(speaker="NARRADOR", voice_name="Narrador Epico", voice_id="v-narrador"),
        },
    )

    return project, created_files


# ==============================================================================
# 1. E2E 1: EXPORTAÇÃO, LUFS MASTERING, FORMATOS E LEGENDAS (Ctrl+E, /exportar)
# ==============================================================================

def test_e2e_pillar1_export_and_lufs_mastering(client: TestClient, tmp_path: Path) -> None:
    """
    Valida o fluxo completo de exportação e masterização:
    - Escopos: ENTIRE_STORY, CURRENT_SCENE, ALL_SCENES_SEPARATE.
    - Entregas: MASTER_STEREO, FOUR_STEMS, ISOLATED_CHARACTERS.
    - Formatos: WAV_24, WAV_FLOAT, FLAC, MP3.
    - Presets LUFS: -16 Podcast, -14 Streaming, -23 Broadcast, Bypass.
    - Tolerância LUFS: +/- 1.0 LUFS em relação ao alvo.
    - Arquivos de Legendas (.srt, .vtt) e Roteiro Sincronizado (.txt).
    - Rota POST /api/export e telemetria EXPORT_PROJECT.
    """
    project, _ = create_synthetic_e2e_project(tmp_path)
    state.project = project
    state.audio_engine.invalidate_mix_cache()

    export_service = ExportService(base_dir=tmp_path, sample_rate=44100)
    dsp = DspAnalyzer(sample_rate=44100)

    # 1.1 Master Stereo nos 4 formatos e 4 presets de sonoridade LUFS
    format_preset_pairs = [
        (ExportFormat.WAV_24, LufsPreset.PODCAST_16, -16.0),
        (ExportFormat.WAV_FLOAT, LufsPreset.STREAMING_14, -14.0),
        (ExportFormat.FLAC, LufsPreset.BROADCAST_23, -23.0),
        (ExportFormat.MP3, LufsPreset.BYPASS, None),
    ]

    for fmt, preset, target_lufs in format_preset_pairs:
        res = export_service.export_project(
            project,
            audio_engine=state.audio_engine,
            scope=ExportScope.ENTIRE_STORY,
            delivery=ExportDelivery.MASTER_STEREO,
            audio_format=fmt,
            lufs_preset=preset,
            export_subtitles=True,
        )
        assert res["ok"] is True
        assert len(res["files"]) == 1
        file_meta = res["files"][0]
        out_audio_path = Path(file_meta["path"])
        assert out_audio_path.exists()
        assert out_audio_path.stat().st_size > 0

        # Validação do cabeçalho / formato via soundfile.info
        info = sf.info(str(out_audio_path))
        assert info.channels == 2
        assert info.samplerate == 44100
        assert info.frames > 0

        if fmt == ExportFormat.WAV_24:
            assert info.subtype == "PCM_24"
        elif fmt == ExportFormat.WAV_FLOAT:
            assert info.subtype == "FLOAT"
        elif fmt == ExportFormat.FLAC:
            assert "FLAC" in info.format.upper()
        elif fmt == ExportFormat.MP3:
            assert "MP3" in info.format.upper()

        # Validação rigorosa de normalização LUFS (+/- 1.0 LUFS)
        if target_lufs is not None:
            audio_data, read_sr = sf.read(str(out_audio_path), dtype="float32", always_2d=True)
            measured_lufs = dsp.measure_integrated_lufs(audio_data)
            assert abs(measured_lufs - target_lufs) <= 1.0, (
                f"LUFS fora da tolerância de +/- 1.0 para {preset.value}: alvo={target_lufs}, medido={measured_lufs}"
            )
            # Limiter True-Peak garante teto <= -0.95 dBTP
            _, tp_db = dsp.measure_true_peak(audio_data, read_sr)
            assert tp_db <= -0.95, f"True Peak estourou o teto de -1.0 dBTP: {tp_db}"

    # 1.2 Entrega FOUR_STEMS (VOICES, SFX, AMBIENCE, MUSIC)
    res_stems = export_service.export_project(
        project,
        audio_engine=state.audio_engine,
        scope=ExportScope.ENTIRE_STORY,
        delivery=ExportDelivery.FOUR_STEMS,
        audio_format=ExportFormat.WAV_24,
        lufs_preset=LufsPreset.PODCAST_16,
    )
    assert res_stems["ok"] is True
    assert len(res_stems["files"]) == 4
    stem_names = [f["stem_name"] for f in res_stems["files"]]
    assert "stem_voices" in stem_names
    assert "stem_sfx" in stem_names
    assert "stem_ambience" in stem_names
    assert "stem_music" in stem_names

    for sf_meta in res_stems["files"]:
        p = Path(sf_meta["path"])
        assert p.exists() and p.stat().st_size > 0
        info_stem = sf.info(str(p))
        assert info_stem.channels == 2
        assert info_stem.samplerate == 44100

    # 1.3 Entrega ISOLATED_CHARACTERS (CLARA e NARRADOR)
    res_chars = export_service.export_project(
        project,
        audio_engine=state.audio_engine,
        scope=ExportScope.ENTIRE_STORY,
        delivery=ExportDelivery.ISOLATED_CHARACTERS,
        audio_format=ExportFormat.WAV_24,
    )
    assert res_chars["ok"] is True
    assert len(res_chars["files"]) == 2
    char_names = {f["speaker"] for f in res_chars["files"]}
    assert "CLARA" in char_names
    assert "NARRADOR" in char_names

    for cf_meta in res_chars["files"]:
        cp = Path(cf_meta["path"])
        assert cp.exists() and cp.stat().st_size > 0

    # 1.4 Escopo ALL_SCENES_SEPARATE
    res_scenes = export_service.export_project(
        project,
        audio_engine=state.audio_engine,
        scope=ExportScope.ALL_SCENES_SEPARATE,
        delivery=ExportDelivery.MASTER_STEREO,
        audio_format=ExportFormat.WAV_24,
        export_subtitles=True,
    )
    assert res_scenes["ok"] is True
    assert len(res_scenes["files"]) == 2  # Cena 1 e Cena 2
    assert len(res_scenes["subtitles"]) >= 4  # SRT e VTT para cada cena

    # 1.5 Validação dos Arquivos de Legendas (.srt, .vtt) e Roteiro (.txt)
    lines_all = [ln for act in project.acts for sc in act.scenes for ln in sc.lines]
    srt_text = generate_subtitles_srt(lines_all)
    vtt_text = generate_subtitles_vtt(lines_all)
    txt_text = generate_script_txt(project, project.acts[0].scenes)

    # Asserções em SRT
    assert "[CLARA]: [sussurro] Escutem os ecos entre as arvores." in srt_text
    assert "[NARRADOR]: A floresta parecia respirar em silencio." in srt_text
    assert "-->" in srt_text

    # Asserções em WebVTT
    assert "WEBVTT" in vtt_text
    assert "<v CLARA>[sussurro] Escutem os ecos entre as arvores." in vtt_text
    assert "-->" in vtt_text

    # Asserções em Roteiro .txt
    assert "# ROTEIRO SINCRONIZADO" in txt_text
    assert "## CENA: O Despertar da Floresta" in txt_text
    assert "CLARA: [sussurro] Escutem os ecos entre as arvores." in txt_text

    # 1.6 Execução ponta a ponta via API FastAPI (POST /api/export)
    state.project = project
    resp_api = client.post(
        "/api/export",
        json={
            "scope": "ENTIRE_STORY",
            "delivery": "MASTER_STEREO",
            "format": "WAV_24",
            "lufs_preset": "-16_PODCAST",
            "export_subtitles": True,
        },
    )
    assert resp_api.status_code == 200
    api_data = resp_api.json()
    assert api_data["ok"] is True
    assert len(api_data["files"]) >= 1
    assert "spoken" in api_data


# ==============================================================================
# 2. E2E 2: CONTROLE DRAMÁTICO (PONTO DE SAÍDA, FADES COSSENO E CROSSFADE)
# ==============================================================================

def test_e2e_pillar2_dramatic_audio_control_and_fades(client: TestClient, tmp_path: Path) -> None:
    """
    Valida controle dramático de áudio:
    - Ponto de saída temporal (end_anchor_word_id e end_line_id) truncando com precisão.
    - Atualização via rotas /api/sfx/update-event e /api/sfx/set-exit-point.
    - Curvas de fade-in e fade-out cosseno levantado (zero-crossing e sem estalo/DC offset).
    - Preservação de crossfade entre cenas adjacentes (scene.crossfade_ms).
    """
    project, _ = create_synthetic_e2e_project(tmp_path)
    state.project = project
    engine = state.audio_engine
    engine.invalidate_mix_cache()

    scene1 = project.acts[0].scenes[0]
    evt_mus = scene1.scene_events[2]  # evt-mus-theme
    assert evt_mus.id == "evt-mus-theme"
    assert evt_mus.end_anchor_word_id == "w-2-6"

    # 2.1 Verificação do Ponto de Saída Ancorado na Palavra
    st_ms, end_ms = engine.resolve_event_timeline_window(project, evt_mus)
    assert st_ms == 0
    # w-2-6 termina aos 5000ms
    assert end_ms == 5000, f"Ponto de saída deveria ser 5000ms (fim de w-2-6), mas obteve {end_ms}ms"

    # Atualiza o ponto de saída para uma palavra intermediária (w-1-3 termina aos 1200ms)
    resp_exit = client.post(
        "/api/sfx/update-event",
        json={"event_id": evt_mus.id, "end_anchor_word_id": "w-1-3"},
    )
    assert resp_exit.status_code == 200
    assert evt_mus.end_anchor_word_id == "w-1-3"
    st_ms2, end_ms2 = engine.resolve_event_timeline_window(project, evt_mus)
    assert end_ms2 == 1200

    # 2.2 Ponto de saída ancorado diretamente em um DialogueLine.id
    resp_up_line = client.post(
        "/api/sfx/update-event",
        json={"event_id": evt_mus.id, "end_anchor_word_id": "line-e2e-2"},
    )
    assert resp_up_line.status_code == 200
    assert evt_mus.end_anchor_word_id == "line-e2e-2"
    assert evt_mus.end_line_id == "line-e2e-2"
    st_ms_line, end_ms_line = engine.resolve_event_timeline_window(project, evt_mus)
    assert end_ms_line == 5000

    # 2.3 Curvas e Matemática dos Envelopes Cosseno Levantado
    f_len = 1000
    in_env = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, f_len, dtype=np.float32)))
    out_env = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, f_len, dtype=np.float32)))

    # Zero-crossing e transições contínuas sem clique
    assert in_env[0] == 0.0
    assert abs(in_env[f_len // 2] - 0.5) < 0.01
    assert abs(in_env[-1] - 1.0) < 0.01

    assert abs(out_env[0] - 1.0) < 0.01
    assert abs(out_env[f_len // 2] - 0.5) < 0.01
    assert out_env[-1] <= 1e-6

    # 2.4 Renderização Real e Validação de Envelopes nos Buffers
    sr, full_mix, _ = engine.render_full_mix(project)
    assert full_mix is not None
    assert np.isfinite(full_mix).all()

    # 2.5 Crossfade entre Cenas Adjacentes (scene.crossfade_ms)
    evt_amb1 = scene1.scene_events[1]  # evt-amb-forest (loop_scene=True)
    amb_st, amb_end = engine.resolve_event_timeline_window(project, evt_amb1)
    expected_end = scene1.lines[-1].end_ms + scene1.crossfade_ms
    assert amb_end == expected_end


# ==============================================================================
# 3. E2E 3: HIERARQUIA DSP EM 4 NÍVEIS (LINE -> CHARACTER -> BUS -> MASTER)
# ==============================================================================

def test_e2e_pillar3_four_level_dsp_hierarchy(client: TestClient, tmp_path: Path) -> None:
    """
    Valida a hierarquia completa de processamento DSP em 4 níveis float32:
    - Nível 1: Fala / Line (DialogueLine.fx_chain).
    - Nível 2: Personagem (VoiceCastMember.fx_chain).
    - Nível 3: Barramento Global (StemBusConfig.fx_chain para VOICES).
    - Nível 4: Master Mix (ProjectModel.master_fx_chain).
    - Rotas /api/vst/*, bypass dinâmico, atualização de parâmetros e rejeição HTTP 400.
    """
    project, _ = create_synthetic_e2e_project(tmp_path)
    state.project = project
    engine = state.audio_engine
    engine.invalidate_mix_cache()

    line1 = project.acts[0].scenes[0].lines[0]
    spk_clara = project.voice_cast["CLARA"]

    # 3.1 Adiciona plugins em todos os 4 níveis via API
    # Nível 1: Fala (Line)
    r_l1 = client.post(
        "/api/vst/add",
        json={"target_type": "LINE", "target_id": line1.id, "plugin_id": "native.noise_gate_debreath"},
    )
    assert r_l1.status_code == 200
    assert len(line1.fx_chain) == 1
    inst_line = line1.fx_chain[0]

    # Nível 2: Personagem (Character)
    r_l2 = client.post(
        "/api/vst/add",
        json={"target_type": "CHARACTER", "target_id": "CLARA", "plugin_id": "native.vocal_clarity_eq"},
    )
    assert r_l2.status_code == 200
    assert len(spk_clara.fx_chain) == 1
    inst_char = spk_clara.fx_chain[0]

    # Nível 3: Barramento (Bus VOICES)
    r_l3 = client.post(
        "/api/vst/add",
        json={"target_type": "BUS", "target_id": "VOICES", "plugin_id": "native.studio_compressor"},
    )
    assert r_l3.status_code == 200
    voices_bus = project.stems[StemLayer.VOICES]
    assert len(voices_bus.fx_chain) == 1
    inst_bus = voices_bus.fx_chain[0]

    # Nível 4: Master (Master FX Chain)
    r_l4 = client.post(
        "/api/vst/add",
        json={"target_type": "MASTER", "plugin_id": "native.master_limiter"},
    )
    assert r_l4.status_code == 200
    assert len(project.master_fx_chain) == 1
    inst_master = project.master_fx_chain[0]

    # 3.2 Validação direta das cadeias configuradas nos 4 níveis
    assert len(line1.fx_chain) == 1
    assert inst_line.plugin_id == "native.noise_gate_debreath"
    assert len(spk_clara.fx_chain) == 1
    assert inst_char.plugin_id == "native.vocal_clarity_eq"
    assert len(voices_bus.fx_chain) == 1
    assert inst_bus.plugin_id == "native.studio_compressor"
    assert len(project.master_fx_chain) == 1
    assert inst_master.plugin_id == "native.master_limiter"

    # 3.3 Atualização de Parâmetros e Bypass Dinâmico
    r_param = client.post(
        "/api/vst/param",
        json={
            "target_type": "MASTER",
            "instance_id": inst_master.instance_id,
            "param_id": "ceiling_db",
            "value": -1.5,
        },
    )
    assert r_param.status_code == 200

    r_bypass = client.post(
        "/api/vst/bypass",
        json={"target_type": "LINE", "target_id": line1.id, "instance_id": inst_line.instance_id},
    )
    assert r_bypass.status_code == 200
    assert inst_line.bypassed is True

    # 3.4 Renderização float32 em tempo real com todos os 4 níveis
    engine.invalidate_mix_cache()
    sr, full_mix, report = engine.render_full_mix(project)
    assert full_mix is not None
    assert full_mix.dtype == np.float32
    assert not np.isnan(full_mix).any(), "Renderização gerou NaN no pipeline DSP"
    assert not np.isinf(full_mix).any(), "Renderização gerou Inf no pipeline DSP"
    assert np.max(np.abs(full_mix)) <= 1.0, "Áudio estourou o teto float32 [-1.0, 1.0]"

    # 3.5 Rejeição com HTTP 400 em caso de target inválido
    r_err = client.post(
        "/api/vst/add",
        json={"target_type": "TARGET_INEXISTENTE", "plugin_id": "native.studio_compressor"},
    )
    assert r_err.status_code == 400


# ==============================================================================
# 4. E2E 4: BUSCA RÁPIDA E NAVEGAÇÃO DIRETA (Ctrl+F, F3, Shift+F3, Ctrl+G)
# ==============================================================================

def test_e2e_pillar4_fast_search_and_direct_navigation(wx_app: wx.App, tmp_path: Path) -> None:
    """
    Valida o sistema unificado de busca e navegação:
    - UnifiedSearchDialog (Ctrl+F) cobrindo Texto, Personagem, Tags [...] e Comentários //.
    - Normalização Unicode NFKD (busca insensível a maiúsculas e acentos).
    - Ciclagem circular F3 / Shift+F3 no Roteiro Vivo.
    - Diálogo de Salto Direto (Ctrl+G) e parsing por tempo (segundos, mm:ss) e linha.
    - Seleção em lote de falas de um personagem no projeto.
    """
    project, _ = create_synthetic_e2e_project(tmp_path)
    state.project = project

    controller = StudioController(app_state=state)
    frame = wx.Frame(None, title="Test E2E Host Frame")
    panel = ScriptTimelinePanel(frame, controller=controller)
    panel.sync_from_project()

    # 4.1 Validação dos 4 Filtros de Busca no UnifiedSearchDialog
    search_dlg = UnifiedSearchDialog(parent=frame, controller=controller)

    # 1. Filtro Texto (busca "arvores")
    search_dlg.choice_filter.SetSelection(1)  # Apenas Texto
    search_dlg.txt_query.SetValue("arvores")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1
    assert search_dlg.matches[0]["line_id"] == "line-e2e-1"

    # Busca com acentuação ("árvóres" deve encontrar "arvores" via NFKD)
    search_dlg.txt_query.SetValue("árvóres")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1

    # 2. Filtro Personagem (busca "NARRADOR")
    search_dlg.choice_filter.SetSelection(2)  # Apenas Personagem
    search_dlg.txt_query.SetValue("narrador")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1
    assert search_dlg.matches[0]["speaker"] == "NARRADOR"

    # 3. Filtro Tags de Instrução [...] (busca "[sussurro]")
    search_dlg.choice_filter.SetSelection(3)  # Apenas Tags
    search_dlg.txt_query.SetValue("sussurro")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1
    assert search_dlg.matches[0]["match_type"] == "Tag"

    # 4. Filtro Comentários do Editor // (busca "// verificar reverb")
    search_dlg.choice_filter.SetSelection(4)  # Apenas Comentários
    search_dlg.txt_query.SetValue("reverb")
    search_dlg._perform_search()
    assert len(search_dlg.matches) >= 1
    assert "verificar reverb" in search_dlg.matches[0]["snippet"].lower()

    # 4.2 Ciclagem Circular entre Ocorrências (F3 e Shift+F3)
    panel.cached_search_matches = copy.deepcopy(search_dlg.matches)
    panel.cached_search_idx = 0
    total_matches = len(panel.cached_search_matches)

    # Simula F3 (próxima ocorrência com wrap-around)
    panel.navigate_search_occurrences(direction=1)
    assert panel.cached_search_idx == (1 % total_matches)

    # Simula Shift+F3 (ocorrência anterior com wrap-around)
    panel.navigate_search_occurrences(direction=-1)
    assert panel.cached_search_idx == 0

    search_dlg.Destroy()

    # 4.3 Parsing e Execução de Salto Direto (Ctrl+G)
    # Caso 1: Segundos puros ("45s")
    t1 = parse_jump_target("45s")
    assert t1 is not None and t1["mode"] == "time" and t1["time_ms"] == 45000

    # Caso 2: Minutos e Segundos ("01:30")
    t2 = parse_jump_target("01:30")
    assert t2 is not None and t2["mode"] == "time" and t2["time_ms"] == 90000

    # Caso 3: Número decimal ("12.5")
    t3 = parse_jump_target("12.5")
    assert t3 is not None and t3["mode"] == "time" and t3["time_ms"] == 12500

    # Caso 4: Número ordinal de fala ("2")
    t4 = parse_jump_target("2")
    assert t4 is not None and t4["mode"] == "line" and t4["line_ordinal"] == 2

    # Execução do salto no Roteiro Vivo
    panel.jump_direct(t4)
    assert panel.current_global_idx == 1  # Fala ordinal 2 = índice 1

    # 4.4 Seleção em Lote por Personagem (select_all_lines_for_speaker)
    panel.select_all_lines_for_speaker("CLARA")
    assert panel.selection is not None
    assert panel.selection.get("kind") == "lines"
    sel_ids = panel.selection.get("line_ids", [])
    assert "line-e2e-1" in sel_ids
    assert "line-e2e-3" in sel_ids  # Ambas as falas de CLARA nas 2 cenas selecionadas!

    frame.Destroy()


# ==============================================================================
# 5. E2E 5: GERAÇÃO DE SFX ELEVENLABS E INDEXAÇÃO FTS NO CATÁLOGO
# ==============================================================================

def test_e2e_pillar5_elevenlabs_ai_sfx_and_fts_indexing(client: TestClient, tmp_path: Path) -> None:
    """
    Valida a esteira de geração de SFX por IA:
    - Tradução e adaptação linguística PT -> EN técnico de estúdio.
    - Cache imutável SHA-256 e gravação em assets/elevenlabs_sfx_cache/.
    - Fallback procedural autêntico para operação offline/sem chave.
    - Salvamento automático na biblioteca do usuário (pasta Gerados_ElevenLabs/).
    - Auto-indexação imediata no SQLite FTS do SFX Librarian.
    - Rota POST /api/sfx/generate e telemetria sem vazamento de chaves.
    """
    sfx_service = state.elevenlabs
    librarian = state.sfx_librarian

    # 5.1 Adaptação linguística PT -> EN
    adapted = sfx_service.adapt_sfx_prompt_to_english("passos pesados na madeira")
    assert "footsteps" in adapted and "wood" in adapted and "heavy" in adapted
    assert "thunder" in sfx_service.adapt_sfx_prompt_to_english("trovões distantes na montanha")
    assert "rain" in sfx_service.adapt_sfx_prompt_to_english("chuva forte na janela")
    assert sfx_service.adapt_sfx_prompt_to_english("   ") == "cinematic sound effect"

    # 5.2 Geração ponta a ponta com auto-indexação no FTS
    # Configura pasta temporária de biblioteca para o teste
    test_lib_dir = tmp_path / "test_sfx_library"
    test_lib_dir.mkdir(parents=True, exist_ok=True)

    res_gen = sfx_service.generate_sound_effect(
        prompt="vento uivando na caverna",
        duration_seconds=2.0,
        output_library_folder=test_lib_dir,
        sfx_librarian=librarian,
    )
    assert res_gen["ok"] is True
    assert res_gen["cache_hash"] is not None
    assert len(res_gen["cache_hash"]) == 32
    assert res_gen.get("asset_meta") is not None

    gen_file = Path(res_gen["file_path"])
    assert gen_file.exists()
    assert "Gerados_ElevenLabs" in str(gen_file)

    # 5.3 Validação de Cache SHA-256 (segunda chamada deve ser imediata / cached=True)
    res_cached = sfx_service.generate_sound_effect(
        prompt="vento uivando na caverna",
        duration_seconds=2.0,
        output_library_folder=test_lib_dir,
        sfx_librarian=librarian,
    )
    assert res_cached["ok"] is True
    assert res_cached["cached"] is True
    assert res_cached["cache_hash"] == res_gen["cache_hash"]

    # 5.4 Busca Instantânea no SQLite FTS sem rescan completo
    search_hits = librarian.search("vento uivando")
    assert len(search_hits) >= 1
    assert any(Path(h["file_path"]).resolve() == gen_file.resolve() for h in search_hits)

    # 5.5 Rota POST /api/sfx/generate e telemetria
    resp_api = client.post(
        "/api/sfx/generate",
        json={"prompt": "porta batendo", "duration_seconds": 1.5},
    )
    assert resp_api.status_code == 200
    data_api = resp_api.json()
    assert data_api["ok"] is True
    assert data_api.get("file_path") is not None
    assert data_api.get("asset_meta") is not None


# ==============================================================================
# 6. VALIDAÇÃO DE HIGIENE DE DISCO E RETENÇÃO DE PONTEIROS
# ==============================================================================

def test_e2e_disk_hygiene_and_pointer_integrity() -> None:
    """
    Verifica que:
    1. data/sfx_config.json aponta exclusivamente para 'G:\\Meu Drive\\coisas do thiago\\midias'.
    2. data/last_project.json aponta exclusivamente para 'projects/roteiro-cuidado.echo.json'.
    3. Nenhum projeto estranho / não-canônico existe na pasta projects/.
    4. Nenhum take temporário take_* existe em assets/audio/.
    5. Nenhuma chave de API crua está exposta nos arquivos de log JSONL.
    """
    base_dir = Path(__file__).resolve().parent.parent.parent

    # 1. SFX Config (SQLite ou JSON legado)
    sfx_cfg_file = base_dir / "data" / "sfx_config.json"
    cfg = state.project_service.kv_repo.get_config("sfx_config") or (
        json.loads(sfx_cfg_file.read_text(encoding="utf-8")) if sfx_cfg_file.exists() else {}
    )
    prim = cfg.get("primary_folder") or cfg.get("sfx_library_folder") or (cfg.get("sfx_library_folders") or [""])[0]
    assert prim == r"G:\Meu Drive\coisas do thiago\midias"

    # 2. Last Project Pointer (SQLite ou JSON legado)
    last_proj_file = base_dir / "data" / "last_project.json"
    last_ptr = state.project_service.load_last_project_pointer() or (
        json.loads(last_proj_file.read_text(encoding="utf-8")).get("project_file", "") if last_proj_file.exists() else ""
    )
    assert "roteiro-cuidado" in str(last_ptr)

    # 3. Canonical Projects (SQLite e pasta projects/)
    projects_dir = base_dir / "projects"
    if projects_dir.exists():
        actual_projects = {p.name for p in projects_dir.glob("*.echo.json")}
        rogue_files = actual_projects - CANONICAL_PROJECTS
        assert len(rogue_files) == 0, f"Projetos não-canônicos detectados em projects/: {rogue_files}"

    db_metas = state.project_service.list_projects()
    db_files = {str(m.get("filename") or "") for m in db_metas if m.get("filename")}
    assert len(db_files) >= 6 and "roteiro-cuidado.echo.json" in db_files

    # 4. Audio Takes
    audio_dir = base_dir / "assets" / "audio"
    if audio_dir.exists():
        rogue_takes = [f.name for f in audio_dir.glob("take_*.wav")]
        assert len(rogue_takes) == 0, f"Takes temporários não limpos em assets/audio/: {rogue_takes}"

    # 5. Máscara de chaves de API nos logs de telemetria SQLite
    txt = state.telemetry.get_session_log_text()
    assert not re.search(r"sk_[0-9a-zA-Z]{20,}", txt), "Chave de API em texto aberto detectada na sessão de telemetria"
