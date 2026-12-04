import io
import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Dict, Any

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import (
    ProjectModel,
    StemLayer,
    StemBusConfig,
    Act,
    Scene,
    DialogueLine,
    WordToken,
    AnchoredEvent,
    PluginInstance,
    PluginParameter,
    VoiceCastMember,
)
from backend.engine.dsp_analyzer import (
    get_k_weighting_filters,
    measure_integrated_lufs,
    measure_true_peak,
    apply_true_peak_limiter,
    normalize_lufs,
    measure_mix_health,
)
from backend.engine.export_service import (
    ExportService,
    ExportScope,
    ExportDelivery,
    ExportFormat,
    LufsPreset,
    generate_subtitles_srt,
    generate_subtitles_vtt,
    generate_script_txt,
)


@pytest.fixture
def client():
    return TestClient(app)


def test_itu_r_bs1770_4_k_weighting_and_gated_lufs():
    """Valida filtros K-weighting BS.1770-4, medição de LUFS integrado e True-Peak."""
    sr = 48000
    (b_pre, a_pre), (b_rlb, a_rlb) = get_k_weighting_filters(sr)
    assert len(b_pre) == 3 and len(a_pre) == 3
    assert len(b_rlb) == 3 and len(a_rlb) == 3

    # Silêncio deve retornar <= -70.0 LKFS
    silence = np.zeros((sr * 2, 2), dtype=np.float32)
    lufs_silence = measure_integrated_lufs(silence, sr)
    assert lufs_silence <= -70.0

    # Sinal senoidal de 1kHz a -20 dBFS por 3 segundos
    t = np.linspace(0, 3.0, int(sr * 3.0), endpoint=False)
    amplitude = 10.0 ** (-20.0 / 20.0)
    sine = (amplitude * np.sin(2 * np.pi * 1000.0 * t)).astype(np.float32)
    stereo_sine = np.column_stack([sine, sine])

    lufs_sine = measure_integrated_lufs(stereo_sine, sr)
    # 1kHz senóide a -20 dBFS com filtros K-weighting cai tipicamente em -17 a -20 LUFS
    assert -22.0 <= lufs_sine <= -16.0

    # True-peak de sinal senoidal a -20 dBFS deve ser próximo a -20 dBTP (+/- 0.5 dB)
    _, tp_db = measure_true_peak(stereo_sine, sr)
    assert -20.5 <= tp_db <= -19.5


def test_true_peak_limiter_and_lufs_normalization():
    """Valida limiter True-Peak com sobre-amostragem e normalização LUFS."""
    sr = 48000
    t = np.linspace(0, 2.0, int(sr * 2.0), endpoint=False)
    # Sinal com picos altos passando de 0 dBFS
    audio = (1.5 * np.sin(2 * np.pi * 440.0 * t)).astype(np.float32)
    stereo = np.column_stack([audio, audio])

    # Aplicar True-Peak Limiter com teto de -1.0 dBTP
    limited = apply_true_peak_limiter(stereo, fs=sr, ceiling_dbtp=-1.0)
    _, tp_limited = measure_true_peak(limited, sr)
    assert tp_limited <= -0.95  # Não pode cruzar o teto

    # Normalizar para -16.0 LUFS (Podcast)
    normalized_16, gain_applied, final_lufs = normalize_lufs(limited, target_lufs=-16.0, ceiling_dbtp=-1.0, fs=sr)
    measured_16 = measure_integrated_lufs(normalized_16, sr)
    assert abs(measured_16 - (-16.0)) <= 0.6
    _, tp_norm = measure_true_peak(normalized_16, sr)
    assert tp_norm <= -0.95

    # Bypass não altera áudio
    bypassed, gain_bypass, _ = normalize_lufs(limited, target_lufs=None, fs=sr)
    assert np.allclose(bypassed, limited)
    assert gain_bypass == 0.0


def test_anchored_event_end_anchor_word_and_cosine_envelopes():
    """Valida clamping por end_anchor_word_id e envelopes de fade cosseno."""
    scene = Scene(id="scene-test-clamp", title="Cena de Teste Clamping")
    act = Act(id="act-test-clamp", title="Ato de Teste", scenes=[scene])
    project = ProjectModel(acts=[act])

    # Criar fala com palavras
    words = [
        WordToken(id="w1", text="Primeira", start_ms=0, end_ms=500),
        WordToken(id="w2", text="segunda", start_ms=500, end_ms=1000),
        WordToken(id="w3", text="terceira", start_ms=1000, end_ms=1500),
        WordToken(id="w4", text="quarta", start_ms=1500, end_ms=2000),
    ]
    line = DialogueLine(id="line-test-anchors", speaker="TESTER", text="Primeira segunda terceira quarta", words=words)
    scene.lines = [line]

    # Evento ancorado de w1 até w3 (duração total esperada = 1500ms)
    event = AnchoredEvent(
        id="evt-clamp",
        name="Chuva",
        asset_path="assets/sfx/rain.wav",
        anchor_word_id="w1",
        end_anchor_word_id="w3",
        duration_ms=5000,  # SFX original tem 5s, mas deve ser grampeado em 1.5s
        fade_in_ms=300,
        fade_out_ms=300,
    )
    scene.scene_events = [event]

    start_ms, end_ms = state.audio_engine.resolve_event_timeline_window(project, event)
    assert start_ms == 0
    assert end_ms == 1500
    duration_ms = end_ms - start_ms
    assert duration_ms == 1500  # Clamped to end_word.end_ms!

    # Testar matemática dos envelopes cosseno levantado
    f_in = 1000
    in_env = 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, f_in, dtype=np.float32)))
    assert in_env[0] == 0.0
    assert abs(in_env[f_in // 2] - 0.5) < 0.01
    assert abs(in_env[-1] - 1.0) < 0.01

    f_out = 1000
    out_env = 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, f_out, dtype=np.float32)))
    assert abs(out_env[0] - 1.0) < 0.01
    assert abs(out_env[f_out // 2] - 0.5) < 0.01
    assert abs(out_env[-1] - 0.0) < 0.01

    # Testar update_anchored_event com end_anchor_word_id
    res_up = state.audio_engine.update_anchored_event(
        project,
        event_id=event.id,
        end_anchor_word_id="w2",
    )
    assert res_up["ok"] is True
    assert event.end_anchor_word_id == "w2"

    # Testar remoção de end_anchor
    res_clear = state.audio_engine.update_anchored_event(
        project,
        event_id=event.id,
        clear_end_anchor=True,
    )
    assert res_clear["ok"] is True
    assert event.end_anchor_word_id is None

    # Valida clamping quando end_anchor_word_id aponta diretamente para um DialogueLine.id
    line2 = DialogueLine(id="line-test-2", speaker="TESTER", text="Segunda fala de encerramento", start_ms=2000, end_ms=4500)
    scene.lines.append(line2)

    event_line_end = AnchoredEvent(
        id="evt-line-clamp",
        name="Ambiência Noturna",
        asset_path="assets/sfx/night.wav",
        anchor_word_id="w1",
        end_anchor_word_id="line-test-2",
        duration_ms=10000,
        fade_in_ms=300,
        fade_out_ms=500,
    )
    scene.scene_events.append(event_line_end)

    st_line, end_line = state.audio_engine.resolve_event_timeline_window(project, event_line_end)
    assert st_line == 0
    assert end_line == 4500, f"Deveria ter grampeado em line2.end_ms (4500ms), mas obteve {end_line}"
    assert end_line - st_line == 4500

    # Valida update_anchored_event aceitando DialogueLine.id
    res_up_line = state.audio_engine.update_anchored_event(
        project,
        event_id=event.id,
        end_anchor_word_id="line-test-2",
    )
    assert res_up_line["ok"] is True
    assert event.end_anchor_word_id == "line-test-2"
    assert event.end_line_id == "line-test-2"
    _, end_up = state.audio_engine.resolve_event_timeline_window(project, event)
    assert end_up == 4500


def test_4_level_dsp_pipeline_and_multi_target_vst(client):
    """Valida pipeline DSP float32 de 4 níveis (Line -> Character -> Bus -> Master) e rotas multi-target."""
    project = state.project

    # Configurar personagem TEST_NARRATOR
    spk = "TEST_NARRATOR"
    cast = VoiceCastMember(speaker=spk, voice_id="test-v1", voice_name="Narrador Teste")
    project.voice_cast[spk] = cast

    # Configurar fala com esse personagem
    scene = project.acts[0].scenes[0]
    line = DialogueLine(id="line-dsp-test", speaker=spk, text="Olá mundo de testes", duration_ms=1000)
    scene.lines = [line]
    project.selected_line_id = line.id

    # 1. Adicionar plugin ao MASTER (Nível 4)
    resp = client.post(
        "/api/vst/add",
        json={"target_type": "MASTER", "plugin_id": "native.studio_compressor"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert len(project.master_fx_chain) >= 1
    master_inst = project.master_fx_chain[-1]
    assert master_inst.plugin_id == "native.studio_compressor"

    # 2. Alternar bypass no MASTER
    resp_byp = client.post(
        "/api/vst/bypass",
        json={"target_type": "MASTER", "instance_id": master_inst.instance_id},
    )
    assert resp_byp.status_code == 200
    assert master_inst.bypassed is True

    # Desfazer bypass
    resp_byp2 = client.post(
        "/api/vst/bypass",
        json={"target_type": "MASTER", "instance_id": master_inst.instance_id, "bypassed": False},
    )
    assert resp_byp2.status_code == 200
    assert master_inst.bypassed is False

    # 3. Atualizar parâmetro no MASTER
    resp_param = client.post(
        "/api/vst/param",
        json={
            "target_type": "MASTER",
            "instance_id": master_inst.instance_id,
            "param_id": "threshold_db",
            "value": -14.5,
        },
    )
    assert resp_param.status_code == 200
    assert any(p.id == "threshold_db" and p.value == -14.5 for p in master_inst.parameters)

    # 4. Adicionar plugin ao CHARACTER (Nível 2)
    resp_char = client.post(
        "/api/vst/add",
        json={"target_type": "CHARACTER", "target_id": spk, "plugin_id": "native.vocal_clarity_eq"},
    )
    assert resp_char.status_code == 200
    assert len(cast.fx_chain) >= 1
    assert cast.fx_chain[-1].plugin_id == "native.vocal_clarity_eq"

    # 5. Adicionar plugin à LINE (Nível 1)
    resp_line = client.post(
        "/api/vst/add",
        json={"target_type": "LINE", "target_id": line.id, "plugin_id": "native.noise_gate_debreath"},
    )
    assert resp_line.status_code == 200
    assert len(line.fx_chain) >= 1
    assert line.fx_chain[-1].plugin_id == "native.noise_gate_debreath"

    # 6. Salvar e aplicar preset de cadeia no MASTER
    resp_save_preset = client.post(
        "/api/vst/presets/save",
        json={"name": "Preset Master Teste", "target_type": "MASTER"},
    )
    assert resp_save_preset.status_code == 200
    preset_data = resp_save_preset.json()
    assert preset_data["ok"] is True
    preset_id = preset_data["preset"]["id"]

    # Aplicar preset salvo
    resp_apply_preset = client.post(
        "/api/vst/presets/apply",
        json={"target_type": "MASTER", "preset_id": preset_id, "replace_existing": True},
    )
    assert resp_apply_preset.status_code == 200
    assert len(project.master_fx_chain) == 1

    # 7. Renderizar mixagem com os 4 níveis ativos e verificar estabilidade float32
    sr, full_mix, report = state.audio_engine.render_full_mix(project)
    assert full_mix is not None
    assert np.isfinite(full_mix).all()
    assert "integrated_lufs" in report

    # 8. Rejeição com HTTP 400 em caso de target_type inválido / desconhecido
    initial_voices_plugins = len(project.stems[StemLayer.VOICES].fx_chain)

    resp_invalid = client.post(
        "/api/vst/add",
        json={"target_type": "UNKNOWN_TARGET", "plugin_id": "native.studio_compressor"},
    )
    assert resp_invalid.status_code == 400, (
        f"Esperava HTTP 400 para target_type inválido, obteve {resp_invalid.status_code}: {resp_invalid.text}"
    )
    assert "Invalid target_type" in resp_invalid.json().get("detail", "")

    # Rejeição de erro de digitação (typo)
    resp_typo = client.post(
        "/api/vst/add",
        json={"target_type": "CHRACTER", "plugin_id": "native.studio_compressor"},
    )
    assert resp_typo.status_code == 400

    # Garantir que o bus VOICES não sofreu mutação silenciosa
    assert len(project.stems[StemLayer.VOICES].fx_chain) == initial_voices_plugins

    # Limpar plugins adicionados no teste
    project.master_fx_chain.clear()
    cast.fx_chain.clear()
    line.fx_chain.clear()


def test_export_engine_scopes_deliveries_formats_and_subtitles(tmp_path):
    """Valida o motor de exportação em múltiplos escopos, deliveries, formatos e legendas."""
    scene1 = Scene(id="scene-exp-1", title="Cena 1 - O Começo")
    act = Act(id="act-exp-1", title="Ato 1", scenes=[scene1])
    project = ProjectModel(title="História de Exportação Teste", acts=[act])

    # Criar um arquivo WAV sintético para uma fala
    wav_file = tmp_path / "take_test_voice.wav"
    sr = 44100
    t = np.linspace(0, 1.5, int(sr * 1.5), endpoint=False)
    sine = (0.3 * np.sin(2 * np.pi * 300.0 * t)).astype(np.float32)
    stereo = np.column_stack([sine, sine])
    sf.write(str(wav_file), stereo, sr)

    line1 = DialogueLine(
        id="line-exp-1",
        speaker="ALICE",
        text="A jornada comeca agora nesta floresta.",
        audio_file_path=str(wav_file),
        start_ms=0,
        end_ms=1500,
        duration_ms=1500,
        words=[
            WordToken(id="w1", text="A", start_ms=0, end_ms=200),
            WordToken(id="w2", text="jornada", start_ms=200, end_ms=600),
            WordToken(id="w3", text="comeca", start_ms=600, end_ms=1000),
            WordToken(id="w4", text="agora.", start_ms=1000, end_ms=1500),
        ],
    )
    scene1.lines = [line1]

    export_service = ExportService(base_dir=tmp_path)

    # 1. Testar legendas SRT, VTT e TXT
    srt_content = generate_subtitles_srt(project)
    assert "00:00:00,000 --> 00:00:01,500" in srt_content
    assert "[ALICE]: A jornada comeca agora nesta floresta." in srt_content

    vtt_content = generate_subtitles_vtt(project)
    assert "WEBVTT" in vtt_content
    assert "00:00:00.000 --> 00:00:01.500" in vtt_content

    txt_content = generate_script_txt(project)
    assert "CENA: Cena 1 - O Começo" in txt_content
    assert "ALICE: A jornada comeca agora nesta floresta." in txt_content

    # 2. Testar exportação Master nos formatos suportados (WAV 24, Float, FLAC, MP3)
    res_wav = export_service.export_project(
        project,
        audio_engine=state.audio_engine,
        scope=ExportScope.ENTIRE_STORY,
        delivery=ExportDelivery.MASTER_STEREO,
        audio_format=ExportFormat.WAV_24,
        lufs_preset=LufsPreset.PODCAST_16,
    )
    assert res_wav["ok"] is True
    assert len(res_wav["files"]) >= 1
    assert len(res_wav["subtitles"]) >= 2

    # Validar arquivo WAV 24 bits
    audio_path = Path(res_wav["files"][0]["path"])
    assert audio_path.exists()
    data, read_sr = sf.read(str(audio_path), dtype="float32")
    assert read_sr == 44100
    assert data.ndim == 2

    # 3. Testar exportação de 4 Stems em FLAC
    res_stems = export_service.export_project(
        project,
        audio_engine=state.audio_engine,
        scope=ExportScope.CURRENT_SCENE,
        delivery=ExportDelivery.FOUR_STEMS,
        audio_format=ExportFormat.FLAC,
        scene_id=scene1.id,
    )
    assert res_stems["ok"] is True
    created_names = [f["filename"] for f in res_stems["files"]]
    assert any("voices" in n.lower() for n in created_names)
    assert any("sfx" in n.lower() for n in created_names)
    assert any("ambience" in n.lower() for n in created_names)
    assert any("music" in n.lower() for n in created_names)


def test_export_endpoint_and_telemetry(client):
    """Valida o endpoint POST /api/export e o evento de telemetria EXPORT_PROJECT."""
    exp_dir: Path | None = None
    try:
        resp = client.post(
            "/api/export",
            json={
                "scope": "CURRENT_SCENE",
                "delivery": "MASTER_STEREO",
                "format": "WAV_FLOAT",
                "lufs_preset": "BYPASS",
                "export_subtitles": True,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        if "export_dir" in data:
            exp_dir = Path(data["export_dir"])
        assert data["ok"] is True
        assert "files" in data
        assert len(data["files"]) >= 1
        assert "spoken" in data

        wav_files = [
            Path(f["path"] if isinstance(f, dict) else f)
            for f in data["files"]
            if str(f["path"] if isinstance(f, dict) else f).lower().endswith(".wav")
        ]
        assert len(wav_files) >= 1
        for wav_path in wav_files:
            assert wav_path.exists()
            info = sf.info(str(wav_path))
            assert info.frames > 0
            assert info.channels == 2
    finally:
        if exp_dir is not None and exp_dir.exists() and (
            "test" in str(exp_dir).lower()
            or "demo" in str(exp_dir).lower()
            or "historia" in str(exp_dir).lower()
            or "projeto" in str(exp_dir).lower()
        ):
            shutil.rmtree(exp_dir, ignore_errors=True)


def test_elevenlabs_sfx_translation_and_procedural_fallback(client, tmp_path):
    """Valida tradução acústica PT->EN e fallback procedural do ElevenLabs SFX."""
    # Testar tradução de prompts comuns e plurais
    assert "rain" in state.elevenlabs.adapt_sfx_prompt_to_english("chuva forte na janela")
    assert "footsteps" in state.elevenlabs.adapt_sfx_prompt_to_english("passos lentos na madeira")
    assert "door" in state.elevenlabs.adapt_sfx_prompt_to_english("porta rangendo e batendo")
    assert "explosion" in state.elevenlabs.adapt_sfx_prompt_to_english("explosão distante")
    assert "distant" in state.elevenlabs.adapt_sfx_prompt_to_english("explosão distante")
    assert "thunder" in state.elevenlabs.adapt_sfx_prompt_to_english("trovões distantes na montanha")
    assert "distant" in state.elevenlabs.adapt_sfx_prompt_to_english("trovões distantes na montanha")
    assert "mountain" in state.elevenlabs.adapt_sfx_prompt_to_english("trovões distantes na montanha")

    # Testar gerador procedural offline
    sr = 44100
    rain_audio = state.elevenlabs._generate_procedural_sfx("heavy rain on window", duration_sec=1.5)
    assert rain_audio.shape == (int(sr * 1.5), 2)
    assert np.isfinite(rain_audio).all()
    assert not np.all(rain_audio == 0)

    file_path: Path | None = None
    direct_path: Path | None = None
    try:
        # Testar endpoint POST /api/sfx/generate com fallback procedural
        resp = client.post(
            "/api/sfx/generate",
            json={
                "prompt": "vento uivando na floresta",
                "duration_seconds": 2.0,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data.get("file_path") is not None
        assert "cache_hash" in data
        assert data.get("asset_meta") is not None, "SFX gerado via API deve retornar asset_meta indexado!"
        file_path = Path(data["file_path"])
        assert file_path.exists()

        # Valida que o asset foi auto-indexado no SQLite FTS e é retornado por search()
        search_hits = state.sfx_librarian.search("vento uivando")
        assert len(search_hits) >= 1, "SFX gerado não foi encontrado pelo search() no SQLite FTS"

        # Valida chamada direta a generate_sound_effect com sfx_librarian
        res_direct = state.elevenlabs.generate_sound_effect(
            prompt="trovao estrondoso",
            duration_seconds=1.5,
            sfx_librarian=state.sfx_librarian,
        )
        assert res_direct["ok"] is True
        assert res_direct.get("asset_meta") is not None, "asset_meta não deve ser None após a geração"
        direct_path = Path(res_direct["file_path"])
        assert direct_path.exists()

        direct_hits = state.sfx_librarian.search("trovao")
        assert any(Path(h["file_path"]).resolve() == direct_path.resolve() for h in direct_hits)
    finally:
        if file_path is not None:
            file_path.unlink(missing_ok=True)
        if direct_path is not None:
            direct_path.unlink(missing_ok=True)


def test_disk_hygiene_and_sfx_config_retention():
    """Garante que data/sfx_config.json preserva a biblioteca do usuário e não há projetos sujos."""
    config_file = Path("data/sfx_config.json")
    if config_file.exists():
        cfg = json.loads(config_file.read_text(encoding="utf-8"))
        folder = cfg.get("primary_folder") or cfg.get("sfx_library_folder") or (cfg.get("sfx_library_folders") or [""])[0]
        assert folder == r"G:\Meu Drive\coisas do thiago\midias"

    # Verificar que não deixamos arquivos de teste soltos em projects/
    proj_dir = Path("projects")
    if proj_dir.exists():
        from backend.tests.conftest import CANONICAL_PROJECTS
        rogue_files = [p for p in proj_dir.glob("*.echo.json") if p.name not in CANONICAL_PROJECTS]
        assert len(rogue_files) == 0, f"Arquivos temporários não canônicos encontrados em projects/: {rogue_files}"
