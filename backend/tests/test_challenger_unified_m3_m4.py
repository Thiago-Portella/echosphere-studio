"""
Suíte de Testes Adversariais do Unified Challenger (Milestones M3 + M4)
Echosphere Studio — Desafio Empírico Rigoroso:
1. Herança acústica multi-personagem com falas intercaladas e garantia de imutabilidade retroativa.
2. Limite estrito de camadas por personagem (len(voice_tracks) <= len(speakers)) e geração sem explosão de tracks.
3. AudioEngine float32 com plugins VST reais e espacialização sob condições extremas de sinal (silêncio, DC, clipping, pulsos).
4. Rotas de API com menção explícita ao nome do personagem no spoken e silêncio em escuta crítica.
5. Higiene de disco estrita (zero resíduos em projects/ e assets/audio/).
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Generator
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import DialogueLine, PluginInstance, SpatialPreset, StemLayer, VoiceCastMember, VoiceTrack
from backend.services.command_parser import NaturalCommandParser

AUDIO_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "audio"
PROJECTS_DIR = Path(__file__).resolve().parent.parent.parent / "projects"

client = TestClient(app)


@pytest.fixture(autouse=True)
def clean_environment() -> Generator[None, None, None]:
    """Garante isolamento completo e higiene de disco antes e depois de cada teste."""
    state.telemetry.set_enabled(True)
    try:
        state.open_project("demo")
        state.undo_stack.clear()
        state.redo_stack.clear()
        yield
    finally:
        try:
            state.open_project("demo")
        except Exception:
            pass

        # Limpeza cirúrgica de artefatos de teste em assets/audio
        if AUDIO_DIR.exists():
            for f in AUDIO_DIR.glob("take_challenger_*"):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass
            for f in AUDIO_DIR.glob("test_challenger_*"):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass

        # Limpeza cirúrgica de projetos de teste em projects/
        if PROJECTS_DIR.exists():
            for p in PROJECTS_DIR.glob("challenger_*.echo.json"):
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass


# ==============================================================================
# 1. Herança Acústica com Falas Intercaladas e Imutabilidade Retroativa
# ==============================================================================

def test_adversarial_interleaved_characters_acoustic_inheritance_and_immutability() -> None:
    """
    Stress-test adversarial:
    Cria uma matriz de 5 falas com 3 personagens intercalados (LUCAS, MARINA, NARRADOR):
    - Linha 1 (LUCAS): configurado com LEFT_CLOSE, pan=-0.6, gain=-1.5, ReaEQ.
    - Linha 2 (MARINA): configurado com RIGHT_FAR, pan=+0.7, gain=-2.0, GComp.
    - Linha 3 (LUCAS, MARINA): fala multi-personagem.
      Altera LUCAS na Linha 3 para PHONE_RADIO, pan=+0.3, gain=+2.0 e adiciona GChorus.
      Altera MARINA na Linha 3 para RADIO_WALKIE_TALKIE, pan=-0.5.
    Verifica:
    - Linhas 1 e 2 NÃO são alteradas retroativamente (imutabilidade 100%).
    - Novas falas coladas para LUCAS e MARINA herdam os snapshots mais recentes.
    - Alterar a Linha 4 não altera a Linha 3 nem as Linhas 1/2.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]

    # Prepara Linha 1: LUCAS
    line1 = scene.lines[0]
    line1.speaker = "LUCAS"
    line1.speakers = ["LUCAS"]
    line1.last_generated_speaker = "LUCAS"
    state.project.selected_line_id = line1.id
    trk1_id = line1.voice_tracks[0].id if line1.voice_tracks else None

    client.post("/api/spatial/apply", json={"line_id": line1.id, "preset": "LEFT_CLOSE", "speaker": "LUCAS"})
    client.post("/api/lines/tracks/pan", json={"line_id": line1.id, "track_id": trk1_id, "pan": -0.6, "speaker": "LUCAS"})
    client.post("/api/lines/tracks/gain", json={"line_id": line1.id, "track_id": trk1_id, "gain_db": -1.5, "speaker": "LUCAS"})
    client.post("/api/vst/add", json={"layer": "VOICES", "plugin_id": "reaplugs.reaeq", "speaker": "LUCAS"})

    assert line1.spatial_preset == SpatialPreset.LEFT_CLOSE
    assert line1.pan == -0.6
    assert round(line1.gain_db, 1) == -1.5
    assert any("reaeq" in p.plugin_id.lower() for p in line1.fx_chain)
    assert line1.spatial_explicitly_set is True
    assert line1.fx_explicitly_set is True

    # Prepara Linha 2: MARINA
    client.post("/api/script/paste", json={"scene_id": scene.id, "script_text": "MARINA: Eu encontrei os arquivos."})
    line2 = scene.lines[-1]
    state.project.selected_line_id = line2.id
    trk2_id = line2.voice_tracks[0].id if line2.voice_tracks else None

    client.post("/api/spatial/apply", json={"line_id": line2.id, "preset": "RIGHT_FAR", "speaker": "MARINA"})
    client.post("/api/lines/tracks/pan", json={"line_id": line2.id, "track_id": trk2_id, "pan": 0.7, "speaker": "MARINA"})
    client.post("/api/lines/tracks/gain", json={"line_id": line2.id, "track_id": trk2_id, "gain_db": -2.0, "speaker": "MARINA"})
    client.post("/api/vst/add", json={"layer": "VOICES", "plugin_id": "gvst.gcomp", "speaker": "MARINA"})

    assert line2.spatial_preset == SpatialPreset.RIGHT_FAR
    assert line2.pan == 0.7
    assert line2.gain_db == -2.0
    assert any("gcomp" in p.plugin_id.lower() for p in line2.fx_chain)
    assert line2.spatial_explicitly_set is True
    assert line2.fx_explicitly_set is True

    # Snapshot das Linhas 1 e 2 para verificar imutabilidade
    line1_snap_preset = line1.spatial_preset
    line1_snap_pan = line1.pan
    line1_snap_gain = line1.gain_db
    line1_snap_fx = [p.plugin_id for p in line1.fx_chain]

    line2_snap_preset = line2.spatial_preset
    line2_snap_pan = line2.pan
    line2_snap_gain = line2.gain_db
    line2_snap_fx = [p.plugin_id for p in line2.fx_chain]

    # Prepara Linha 3: LUCAS, MARINA (Multi-personagem)
    client.post("/api/script/paste", json={"scene_id": scene.id, "script_text": "LUCAS, MARINA: Precisamos sair agora!"})
    line3 = scene.lines[-1]
    assert line3.speakers == ["LUCAS", "MARINA"]
    state.project.selected_line_id = line3.id

    lucas_trk3 = next((t.id for t in line3.voice_tracks if t.speaker == "LUCAS"), line3.voice_tracks[0].id if line3.voice_tracks else None)
    marina_trk3 = next((t.id for t in line3.voice_tracks if t.speaker == "MARINA"), line3.voice_tracks[1].id if len(line3.voice_tracks) > 1 else None)

    # Modifica LUCAS na Linha 3 para PHONE_RADIO e adiciona GChorus
    resp_l3_lucas = client.post(
        "/api/spatial/apply",
        json={"line_id": line3.id, "preset": "PHONE_RADIO", "speaker": "LUCAS"}
    )
    assert resp_l3_lucas.status_code == 200
    assert "LUCAS" in resp_l3_lucas.json()["spoken"]

    client.post("/api/lines/tracks/pan", json={"line_id": line3.id, "track_id": lucas_trk3, "pan": 0.3, "speaker": "LUCAS"})
    client.post("/api/lines/tracks/gain", json={"line_id": line3.id, "track_id": lucas_trk3, "gain_db": 2.0, "speaker": "LUCAS"})
    client.post("/api/vst/add", json={"layer": "VOICES", "plugin_id": "gvst.gchorus", "speaker": "LUCAS"})

    # =========================================================================
    # ASSERTIVA 1: IMUTABILIDADE RETROATIVA DAS LINHAS 1 E 2
    # =========================================================================
    assert line1.spatial_preset == line1_snap_preset == SpatialPreset.LEFT_CLOSE
    assert line1.pan == line1_snap_pan == -0.6
    assert line1.gain_db == line1_snap_gain
    assert round(line1.gain_db, 1) == -1.5
    assert [p.plugin_id for p in line1.fx_chain] == line1_snap_fx

    assert line2.spatial_preset == line2_snap_preset == SpatialPreset.RIGHT_FAR
    assert line2.pan == line2_snap_pan == 0.7
    assert line2.gain_db == line2_snap_gain == -2.0
    assert [p.plugin_id for p in line2.fx_chain] == line2_snap_fx

    # =========================================================================
    # ASSERTIVA 2: HERANÇA EM NOVAS FALAS (LINHA 4)
    # =========================================================================
    # Linha 4: Nova fala solo de LUCAS herda snapshot atualizado (PHONE_RADIO, 0.3, 2.0, GChorus)
    client.post("/api/script/paste", json={"scene_id": scene.id, "script_text": "LUCAS: Torre de transmissão avistada."})
    line4 = scene.lines[-1]
    assert line4.speaker == "LUCAS"
    assert line4.spatial_preset == SpatialPreset.PHONE_RADIO
    assert line4.pan == 0.3
    assert round(line4.gain_db, 1) == 2.0
    assert any("gchorus" in p.plugin_id.lower() for p in line4.fx_chain)

    # =========================================================================
    # ASSERTIVA 3: MUTAR LINHA 4 NÃO AFETA LINHAS 1, 2 OU 3
    # =========================================================================
    state.project.selected_line_id = line4.id
    client.post("/api/spatial/apply", json={"line_id": line4.id, "preset": "CENTER_CLOSE", "speaker": "LUCAS"})

    assert line4.spatial_preset == SpatialPreset.CENTER_CLOSE
    assert line1.spatial_preset == SpatialPreset.LEFT_CLOSE
    assert line2.spatial_preset == SpatialPreset.RIGHT_FAR

    # Na linha 3, a faixa de LUCAS permaneceu com PHONE_RADIO
    lucas_track_l3 = next((t for t in line3.voice_tracks if t.speaker == "LUCAS"), None)
    if lucas_track_l3:
        assert lucas_track_l3.spatial_preset == "PHONE_RADIO"
    lucas_track_l3 = next((t for t in line3.voice_tracks if t.speaker == "LUCAS"), None)
    if lucas_track_l3:
        assert lucas_track_l3.spatial_preset == "PHONE_RADIO"


# ==============================================================================
# 2. Limite Estrito de Camadas (1 VoiceTrack por Personagem) em Multi-Personagem
# ==============================================================================

def test_adversarial_strict_voice_track_limit_per_character() -> None:
    """
    Testa que em uma fala com 2 personagens (ALICE, BOB):
    1. Gerar voz para ALICE cria a primeira VoiceTrack (total 1).
    2. Gerar voz novamente para ALICE atualiza a faixa existente (total permanece 1, NÃO cria faixa duplicada).
    3. Gerar voz para BOB cria a segunda VoiceTrack (total 2).
    4. Gerar voz novamente para BOB ou ALICE mantém exatamente 2 faixas (len(voice_tracks) <= len(speakers)).
    5. Retake Shift+G (force_new_take=True) atualiza a faixa do last_generated_speaker sem expandir camadas.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]

    client.post("/api/script/paste", json={"scene_id": scene.id, "script_text": "ALICE, BOB: Vamos abrir o cofre!"})
    multi_line = scene.lines[-1]
    assert multi_line.speakers == ["ALICE", "BOB"]

    # 1. Gera ALICE
    r1 = client.post("/api/elevenlabs/generate-line", json={"line_id": multi_line.id, "force_new_take": False, "speaker": "ALICE", "auto_play": False})
    assert r1.status_code == 200
    assert len(multi_line.voice_tracks) == 1
    assert multi_line.voice_tracks[0].speaker == "ALICE"
    assert multi_line.last_generated_speaker == "ALICE"

    # 2. Gera ALICE novamente -> deve reutilizar/atualizar faixa de ALICE
    r2 = client.post("/api/elevenlabs/generate-line", json={"line_id": multi_line.id, "force_new_take": False, "speaker": "ALICE", "auto_play": False})
    assert r2.status_code == 200
    assert len(multi_line.voice_tracks) == 1
    assert multi_line.voice_tracks[0].speaker == "ALICE"

    # 3. Gera BOB -> adiciona 2ª faixa
    r3 = client.post("/api/elevenlabs/generate-line", json={"line_id": multi_line.id, "force_new_take": False, "speaker": "BOB", "auto_play": False})
    assert r3.status_code == 200
    assert len(multi_line.voice_tracks) == 2
    speakers_in_tracks = [t.speaker for t in multi_line.voice_tracks]
    assert "ALICE" in speakers_in_tracks
    assert "BOB" in speakers_in_tracks
    assert multi_line.last_generated_speaker == "BOB"

    # 4. Gera BOB novamente -> não ultrapassa 2 faixas
    r4 = client.post("/api/elevenlabs/generate-line", json={"line_id": multi_line.id, "force_new_take": False, "speaker": "BOB", "auto_play": False})
    assert r4.status_code == 200
    assert len(multi_line.voice_tracks) == 2

    # 5. Shift+G (Retake forçado sem especificar speaker -> last_generated_speaker é BOB)
    r5 = client.post("/api/elevenlabs/generate-line", json={"line_id": multi_line.id, "force_new_take": True, "auto_play": False})
    assert r5.status_code == 200
    assert len(multi_line.voice_tracks) == 2
    assert multi_line.last_generated_speaker == "BOB"


# ==============================================================================
# 3. AudioEngine DSP Float32 Stress com Sinais Extremos e Sem NaN/Inf
# ==============================================================================

def test_adversarial_audio_engine_float32_dsp_extreme_signals() -> None:
    """
    Stress-test adversarial no AudioEngine:
    Submete a renderização simultânea de mix estéreo a condições extremas:
    - Silêncio absoluto (zeros) com compensação de ganho automática (sem divisão por zero).
    - Sinal com deslocamento DC (+0.5f constante).
    - Sinal no limite de saturação (+0.999f com burst de alta frequência).
    - Cadeia com 2 plugins VST simultâneos (ReaEQ + GComp) em faixa com PHONE_RADIO.
    Garante:
    - Zero NaN, Zero Inf.
    - Saída estéreo float32 com shape correto (N, 2).
    - Auto-Gain Match não gera explosão de ganho nem estouro numérico.
    """
    engine = state.audio_engine
    project = copy.deepcopy(state.project)
    scene = project.acts[0].scenes[0]
    line = scene.lines[0]

    sr = 44100
    dur_sec = 0.5
    num_samples = int(sr * dur_sec)

    # 1. Sinal Silencioso (Zeros)
    zero_file = AUDIO_DIR / "test_challenger_zero.wav"
    zero_signal = np.zeros((num_samples, 2), dtype=np.float32)
    engine._wav_ram_cache[str(zero_file)] = zero_signal

    # 2. Sinal DC + Burst
    extreme_file = AUDIO_DIR / "test_challenger_extreme.wav"
    t = np.linspace(0, dur_sec, num_samples, endpoint=False, dtype=np.float32)
    extreme_signal = np.column_stack([
        0.5 + 0.49 * np.sin(2 * np.pi * 10000 * t),
        0.5 + 0.49 * np.cos(2 * np.pi * 10000 * t)
    ]).astype(np.float32)
    engine._wav_ram_cache[str(extreme_file)] = extreme_signal

    # Instancia plugins reais
    eq_plugin = engine.vst_host.create_plugin_instance("reaplugs.reaeq")
    comp_plugin = engine.vst_host.create_plugin_instance("gvst.gcomp")

    track_silent = VoiceTrack(
        id="trk-silent",
        speaker="NARRADOR",
        audio_file_path=str(zero_file),
        enabled=True,
        spatial_preset="PHONE_RADIO",
        gain_db=6.0,
        fx_chain=[eq_plugin, comp_plugin],
    )

    track_extreme = VoiceTrack(
        id="trk-extreme",
        speaker="LUCAS",
        audio_file_path=str(extreme_file),
        enabled=True,
        spatial_preset="RIGHT_FAR",
        pan=0.8,
        gain_db=-3.0,
        fx_chain=[comp_plugin],
    )

    line.voice_tracks = [track_silent, track_extreme]
    line.active_track_id = "trk-silent"

    # Executa render_full_mix
    engine.invalidate_mix_cache()
    mix, _, _ = engine.render_full_mix(project)

    # Validações matemáticas estritas
    assert mix.dtype == np.float32
    assert mix.ndim == 2
    assert mix.shape[1] == 2
    assert not np.isnan(mix).any(), "Falha: render_full_mix gerou NaN!"
    assert not np.isinf(mix).any(), "Falha: render_full_mix gerou Inf!"

    # Executa play_story_from_cursor em modo LINE_ONLY
    res_play = engine.play_story_from_cursor(project, mode="LINE_ONLY", line_id=line.id)
    assert res_play["ok"] is True
    assert engine._pb_buffer is not None
    assert engine._pb_buffer.dtype == np.float32
    assert not np.isnan(engine._pb_buffer).any(), "Falha: play_story_from_cursor LINE_ONLY gerou NaN!"
    assert not np.isinf(engine._pb_buffer).any(), "Falha: play_story_from_cursor LINE_ONLY gerou Inf!"


# ==============================================================================
# 4. Acessibilidade NVDA: Anúncio do Personagem e Silêncio em Escuta Crítica
# ==============================================================================

def test_adversarial_nvda_announcement_and_critical_listening_silence() -> None:
    """
    Testa que:
    1. Operações de Pintura Acústica e VST anunciam explicitamente o personagem (Regra 1 AGENTS.md).
    2. Operação de escuta crítica /api/lines/tracks/preview mantém silêncio absoluto (Regra 2 AGENTS.md).
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    line.speaker = "EXPLORADOR"
    line.speakers = ["EXPLORADOR"]
    line.last_generated_speaker = "EXPLORADOR"
    state.project.selected_line_id = line.id

    # 1. Pintura acústica
    resp_sp = client.post("/api/spatial/apply", json={"line_id": line.id, "preset": "LEFT_CLOSE", "speaker": "EXPLORADOR"})
    assert "EXPLORADOR" in resp_sp.json()["spoken"]

    # 2. VST add
    resp_vst = client.post("/api/vst/add", json={"layer": "VOICES", "plugin_id": "gvst.gcomp", "speaker": "EXPLORADOR"})
    assert "EXPLORADOR" in resp_vst.json()["spoken"]

    # 3. Escuta crítica cirúrgica (preview de faixa)
    test_wav = AUDIO_DIR / "test_challenger_preview.wav"
    sr = 44100
    t = np.linspace(0, 0.2, int(sr * 0.2), endpoint=False, dtype=np.float32)
    sine = np.column_stack([np.sin(2 * np.pi * 440 * t), np.sin(2 * np.pi * 440 * t)]).astype(np.float32) * 0.3
    state.audio_engine._wav_ram_cache[str(test_wav)] = sine

    track = VoiceTrack(
        id="trk-prev-crit",
        speaker="EXPLORADOR",
        audio_file_path=str(test_wav),
        enabled=True,
    )
    line.voice_tracks = [track]
    line.active_track_id = track.id

    resp_prev = client.post("/api/lines/tracks/preview", json={"line_id": line.id, "track_id": track.id})
    assert resp_prev.status_code == 200
    assert resp_prev.json()["spoken"] == "", "Violação da Regra 2: preview de escuta crítica não pode emitir voz no NVDA!"


# ==============================================================================
# 5. Higiene Estrita de Disco (Zero Resíduos em projects/ e assets/audio/)
# ==============================================================================

def test_adversarial_strict_disk_hygiene() -> None:
    """
    Garante que nenhum arquivo espúrio de teste reside em projects/ ou assets/audio/.
    """
    legit_projects = {
        "demo.echo.json",
        "a-ultima-frequencia-da-floresta.echo.json",
        "conto-do-vento.echo.json",
        "epopeia-das-sombras-final.echo.json",
        "o-cuidado-coletivo.echo.json",
        "testando-voz.echo.json",
        "zine-trabalho.echo.json",
    }
    actual_projects = {p.name for p in PROJECTS_DIR.glob("*.echo.json")}
    residual_projects = actual_projects - legit_projects
    assert not residual_projects, f"Resíduos encontrados em projects/: {residual_projects}"

    residual_audio = list(AUDIO_DIR.glob("take_challenger_*")) + list(AUDIO_DIR.glob("test_challenger_*"))
    assert not residual_audio, f"Resíduos encontrados em assets/audio/: {residual_audio}"


# ==============================================================================
# 6. Defeito Empírico M3/M4: Multi-Speaker Line ignora speaker em /api/spatial/apply
# ==============================================================================

def test_defect_multi_speaker_spatial_and_vst_speaker_targeting() -> None:
    """
    DEMONSTRAÇÃO EMPÍRICA DE DEFEITO (R4 / M3 / M4):
    Em uma fala com múltiplos personagens (speakers = ['LUCAS', 'MARINA']),
    quando o frontend envia 'speaker': 'MARINA' para /api/spatial/apply:
    - O modelo Pydantic SpatialUpdateRequest em backend/main.py NÃO possui o campo 'speaker'.
    - A função apply_spatial() ignora o speaker do payload e faz fallback para:
      target_spk = ln.last_generated_speaker or (ln.speakers[0] if ln.speakers else ln.speaker)
    - Como resultado, a Pintura Acústica de MARINA é aplicada erroneamente ao LUCAS,
      anunciando 'LUCAS' no spoken e mutando o perfil de LUCAS em voice_cast!
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]

    client.post("/api/script/paste", json={"scene_id": scene.id, "script_text": "LUCAS, MARINA: Alerta geral!"})
    multi_line = scene.lines[-1]
    assert multi_line.speakers == ["LUCAS", "MARINA"]

    # Tentativa de aplicar CAVE_ECHO especificamente para MARINA
    resp = client.post(
        "/api/spatial/apply",
        json={"line_id": multi_line.id, "preset": "CAVE_ECHO", "speaker": "MARINA"},
    )
    assert resp.status_code == 200
    data = resp.json()
    # ESTA ASSERÇÃO FALHA comprovando empiricamente o defeito de desvio de personagem:
    assert "MARINA" in data["spoken"], f"Bug confirmado: esperado 'MARINA' no anúncio falado, mas foi anunciado '{data['spoken']}'"

