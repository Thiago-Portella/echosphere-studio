"""
Suíte de Testes Automatizados para o Milestone 3 (M3):
Herança Acústica por Personagem (R4), Imutabilidade do Passado,
Renderização de track.fx_chain com Auto-Gain no AudioEngine,
Endpoints de API com Anúncio do Personagem e Higiene de Disco Rigorosa.

Requisitos Validados:
- R4.1: Estado Acústico Persistente no Personagem (VoiceCastMember com spatial_preset, pan, gain_db, fx_chain).
- R4.2: Imutabilidade Passada: alteração acústica na fala atual marca explicitly_set=True e atualiza
        project.voice_cast[speaker] para falas futuras sem mutação retroativa em falas anteriores já geradas.
- R4.2: Herança Acústica em Novas Falas (via script paste) e no G/Shift+G quando explicitly_set=False.
- R4.2: Preservação de override explícito (explicitly_set=True) contra sobrescrita indevida.
- R4.3: AudioEngine: processa track.fx_chain via vst_host.process_chain_with_auto_gain antes de
        painter.apply_spatial_preset em render_full_mix, play_story_from_cursor e preview_voice_track.
- R4.4: Rotas /api/spatial/apply, /api/vst/*, /api/lines/tracks/gain e /api/lines/tracks/pan:
        atualizam VoiceTrack e voice_cast, retornando spoken mencionando o nome do personagem.
- R4.4: NaturalCommandParser (/posicionar e /plugin): sincroniza perfil de voice_cast e anuncia personagem.
- Higiene Rigorosa de Disco (assets/audio e projects limpos no teardown).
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
    """Garante ambiente limpo antes e depois de cada teste (Higiene de Disco)."""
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

        if AUDIO_DIR.exists():
            for f in AUDIO_DIR.glob("take_*"):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass
            for f in AUDIO_DIR.glob("test_*"):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass
            for f in AUDIO_DIR.glob("offline_*"):
                pass  # preserva cache offline padrão se existir


# ==============================================================================
# 1. Linha 1: Preset e Plugin Salvos no Perfil do Personagem (VoiceCastMember)
# ==============================================================================

def test_line1_preset_and_plugin_saved_to_voice_cast() -> None:
    """
    Testa que configurar a Fala 1 com espacialização RIGHT_CLOSE e um plugin VST
    aplica o efeito na Fala 1 e salva no perfil atual de voice_cast[speaker],
    com o NVDA anunciando explicitamente o nome do personagem.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line1 = scene.lines[0]
    line1.speaker = "VIAJANTE"
    line1.speakers = ["VIAJANTE"]
    line1.last_generated_speaker = "VIAJANTE"
    state.project.selected_line_id = line1.id

    # 1. Aplica Pintura Acústica RIGHT_CLOSE na Fala 1
    resp_spatial = client.post(
        "/api/spatial/apply",
        json={"line_id": line1.id, "preset": "RIGHT_CLOSE"},
    )
    assert resp_spatial.status_code == 200
    data_spatial = resp_spatial.json()
    assert data_spatial["ok"] is True
    assert "VIAJANTE" in data_spatial["spoken"]
    assert "Direita Perto" in data_spatial["spoken"]

    # Verifica estado da Linha 1 e VoiceTrack
    assert line1.spatial_preset == SpatialPreset.RIGHT_CLOSE
    assert line1.spatial_explicitly_set is True
    if line1.voice_tracks:
        assert line1.voice_tracks[0].spatial_preset == "RIGHT_CLOSE"
        assert line1.voice_tracks[0].spatial_explicitly_set is True

    # Verifica que salvou no perfil do personagem em voice_cast
    assert "VIAJANTE" in state.project.voice_cast
    cast_member = state.project.voice_cast["VIAJANTE"]
    assert cast_member.spatial_preset == SpatialPreset.RIGHT_CLOSE

    # 2. Adiciona Plugin na camada VOICES
    resp_vst = client.post(
        "/api/vst/add",
        json={"layer": "VOICES", "plugin_id": "gvst.gcomp"},
    )
    assert resp_vst.status_code == 200
    data_vst = resp_vst.json()
    assert data_vst["ok"] is True
    assert "VIAJANTE" in data_vst["spoken"]
    assert "GComp" in data_vst["spoken"]

    # Verifica que o plugin foi adicionado à Linha 1 e ao VoiceCastMember
    assert line1.fx_explicitly_set is True
    assert any("gcomp" in p.plugin_id.lower() for p in line1.fx_chain)
    assert any("gcomp" in p.plugin_id.lower() for p in cast_member.fx_chain)


# ==============================================================================
# 2. Nova Linha 2: Herança Acústica Automática em Script Paste e Geração (G)
# ==============================================================================

def test_new_line2_inherits_preset_and_fx_chain_automatically() -> None:
    """
    Testa que ao colar uma nova fala (POST /api/script/paste) ou gerar a voz com G,
    a nova fala herda automaticamente o preset e a cadeia de efeitos do personagem
    sem override explícito (spatial_explicitly_set=False, fx_explicitly_set=False).
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]

    # Prepara perfil de VIAJANTE no voice_cast
    cast_member = VoiceCastMember(
        speaker="VIAJANTE",
        voice_id="eleven-voice-1",
        voice_name="Adam",
        spatial_preset=SpatialPreset.RIGHT_FAR,
        pan=0.8,
        gain_db=-2.0,
        fx_chain=[state.audio_engine.vst_host.create_plugin_instance("gvst.gcomp")],
    )
    state.project.voice_cast["VIAJANTE"] = cast_member

    # Cola uma nova fala de VIAJANTE
    paste_resp = client.post(
        "/api/script/paste",
        json={"scene_id": scene.id, "script_text": "VIAJANTE: Olá, alguém na escuta?"},
    )
    assert paste_resp.status_code == 200
    data_paste = paste_resp.json()
    assert data_paste["ok"] is True

    # Localiza a fala colada
    line2 = scene.lines[-1]
    assert line2.speaker == "VIAJANTE"
    # Herdou automaticamente na criação do roteiro
    assert line2.spatial_preset == SpatialPreset.RIGHT_FAR
    assert line2.pan == 0.8
    assert line2.gain_db == -2.0
    assert any("gcomp" in p.plugin_id.lower() for p in line2.fx_chain)
    assert line2.spatial_explicitly_set is False
    assert line2.fx_explicitly_set is False

    # Sintetiza com tecla G (force_new_take=False)
    gen_resp = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line2.id, "force_new_take": False, "auto_play": False},
    )
    assert gen_resp.status_code == 200
    assert gen_resp.json()["ok"] is True

    # VoiceTrack gerada herda o snapshot do personagem
    assert len(line2.voice_tracks) >= 1
    track = line2.voice_tracks[0]
    assert track.spatial_preset == "RIGHT_FAR"
    assert track.pan == 0.8
    assert round(track.gain_db, 1) == -2.0
    assert any("gcomp" in p.plugin_id.lower() for p in track.fx_chain)
    assert track.spatial_explicitly_set is False
    assert track.fx_explicitly_set is False


# ==============================================================================
# 3. Imutabilidade do Passado: Linha 3 Não Altera Linhas 1 e 2 Retroativamente
# ==============================================================================

def test_modifying_line3_does_not_retroactively_mutate_line1_or_line2() -> None:
    """
    Testa que ao alterar o preset ou efeitos do personagem na Linha 3 (ex: para CENTER_CLOSE),
    apenas a Linha 3 e o perfil futuro do personagem em voice_cast mudam;
    as Linhas 1 e 2 permanecem intactas com o preset RIGHT_CLOSE original.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]

    # Configura Linha 1 com RIGHT_CLOSE
    line1 = scene.lines[0]
    line1.speaker = "VIAJANTE"
    line1.speakers = ["VIAJANTE"]
    line1.last_generated_speaker = "VIAJANTE"
    line1.spatial_preset = SpatialPreset.RIGHT_CLOSE
    line1.spatial_explicitly_set = True
    track1 = VoiceTrack(
        id="trk-1",
        speaker="VIAJANTE",
        spatial_preset="RIGHT_CLOSE",
        spatial_explicitly_set=True,
    )
    line1.voice_tracks = [track1]
    line1.active_track_id = track1.id

    # Configura perfil no voice_cast com RIGHT_CLOSE
    state.project.voice_cast["VIAJANTE"] = VoiceCastMember(
        speaker="VIAJANTE",
        voice_id="eleven-voice-1",
        voice_name="Adam",
        spatial_preset=SpatialPreset.RIGHT_CLOSE,
    )

    # Cria Linha 2 de VIAJANTE (herda RIGHT_CLOSE)
    line2 = DialogueLine(
        id="line-2-test",
        speaker="VIAJANTE",
        speakers=["VIAJANTE"],
        text="Fala número 2",
        start_ms=1000,
        end_ms=2000,
        spatial_preset=SpatialPreset.RIGHT_CLOSE,
        spatial_explicitly_set=False,
        voice_tracks=[
            VoiceTrack(
                id="trk-2",
                speaker="VIAJANTE",
                spatial_preset="RIGHT_CLOSE",
                spatial_explicitly_set=False,
            )
        ],
    )
    line2.active_track_id = "trk-2"
    scene.lines.append(line2)

    # Cria Linha 3 de VIAJANTE
    line3 = DialogueLine(
        id="line-3-test",
        speaker="VIAJANTE",
        speakers=["VIAJANTE"],
        text="Fala número 3",
        start_ms=2500,
        end_ms=3500,
        spatial_preset=SpatialPreset.RIGHT_CLOSE,
        spatial_explicitly_set=False,
        voice_tracks=[
            VoiceTrack(
                id="trk-3",
                speaker="VIAJANTE",
                spatial_preset="RIGHT_CLOSE",
                spatial_explicitly_set=False,
            )
        ],
    )
    line3.active_track_id = "trk-3"
    scene.lines.append(line3)

    # Altera a Linha 3 para CENTER_CLOSE
    state.project.selected_line_id = line3.id
    resp = client.post(
        "/api/spatial/apply",
        json={"line_id": line3.id, "preset": "CENTER_CLOSE"},
    )
    assert resp.status_code == 200
    assert resp.json()["ok"] is True

    # Linha 3 agora é CENTER_CLOSE
    assert line3.spatial_preset == SpatialPreset.CENTER_CLOSE
    assert line3.spatial_explicitly_set is True
    assert line3.voice_tracks[0].spatial_preset == "CENTER_CLOSE"
    assert line3.voice_tracks[0].spatial_explicitly_set is True

    # voice_cast agora aponta para CENTER_CLOSE para falas futuras
    assert state.project.voice_cast["VIAJANTE"].spatial_preset == SpatialPreset.CENTER_CLOSE

    # REGRA DE OURO (IMUTABILIDADE DO PASSADO):
    # Linha 1 e Linha 2 NÃO foram alteradas retroativamente!
    assert line1.spatial_preset == SpatialPreset.RIGHT_CLOSE
    assert line1.voice_tracks[0].spatial_preset == "RIGHT_CLOSE"
    assert line2.spatial_preset == SpatialPreset.RIGHT_CLOSE
    assert line2.voice_tracks[0].spatial_preset == "RIGHT_CLOSE"


# ==============================================================================
# 4. Preservação de Override Explícito contra Sobrescrita Indevida
# ==============================================================================

def test_explicit_override_on_line_preserved_across_takes() -> None:
    """
    Testa que se o usuário definir manualmente um override explícito em uma fala
    (spatial_explicitly_set=True), gerar novos takes com G ou Shift+G não sobrescreve
    com o perfil de voice_cast.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    line.speaker = "VIAJANTE"
    line.speakers = ["VIAJANTE"]
    line.last_generated_speaker = "VIAJANTE"

    # Perfil no cast é CENTER_CLOSE
    state.project.voice_cast["VIAJANTE"] = VoiceCastMember(
        speaker="VIAJANTE",
        voice_id="eleven-voice-1",
        voice_name="Adam",
        spatial_preset=SpatialPreset.CENTER_CLOSE,
    )

    # Linha tem override manual para LEFT_FAR
    line.spatial_preset = SpatialPreset.LEFT_FAR
    line.spatial_explicitly_set = True

    # Gera take com G
    resp = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line.id, "force_new_take": False, "auto_play": False},
    )
    assert resp.status_code == 200
    assert resp.json()["ok"] is True

    # Preservou LEFT_FAR por causa de spatial_explicitly_set=True
    assert line.spatial_preset == SpatialPreset.LEFT_FAR
    assert line.voice_tracks[0].spatial_preset == "LEFT_FAR"


# ==============================================================================
# 5. AudioEngine: Renderização de track.fx_chain com Auto-Gain no render_full_mix
# ==============================================================================

def test_audio_engine_renders_track_fx_chain_with_auto_gain() -> None:
    """
    Testa que o AudioEngine processa a cadeia track.fx_chain através de
    vst_host.process_chain_with_auto_gain antes de aplicar a pintura acústica,
    gerando transformação matemática real em float32 sem NaN nem Inf.
    """
    engine = state.audio_engine
    project = copy.deepcopy(state.project)
    scene = project.acts[0].scenes[0]
    line = scene.lines[0]

    # Prepara sinal de áudio sintético no RAM cache
    test_wav = AUDIO_DIR / "test_synth_sine.wav"
    sr = 44100
    dur_sec = 1.0
    t = np.linspace(0, dur_sec, int(sr * dur_sec), endpoint=False, dtype=np.float32)
    sine_stereo = np.column_stack([np.sin(2 * np.pi * 440 * t), np.sin(2 * np.pi * 440 * t)]).astype(np.float32) * 0.5
    engine._wav_ram_cache[str(test_wav)] = sine_stereo

    # Faixa sem plugins
    track_raw = VoiceTrack(
        id="t-raw",
        speaker="VIAJANTE",
        audio_file_path=str(test_wav),
        enabled=True,
        spatial_preset="CENTER_CLOSE",
    )
    line.voice_tracks = [track_raw]
    line.active_track_id = "t-raw"
    engine.invalidate_mix_cache()
    mix_raw, _, _ = engine.render_full_mix(project)

    # Faixa com plugin ativo (GComp)
    plugin_inst = engine.vst_host.create_plugin_instance("gvst.gcomp")
    track_fx = VoiceTrack(
        id="t-fx",
        speaker="VIAJANTE",
        audio_file_path=str(test_wav),
        enabled=True,
        spatial_preset="CENTER_CLOSE",
        fx_chain=[plugin_inst],
    )
    line.voice_tracks = [track_fx]
    line.active_track_id = "t-fx"
    engine.invalidate_mix_cache()
    mix_fx, _, _ = engine.render_full_mix(project)

    # Verificações DSP matemáticas
    assert not np.isnan(mix_fx).any()
    assert not np.isinf(mix_fx).any()
    assert mix_raw.shape == mix_fx.shape
    # O processamento DSP com Auto-Gain alterou o sinal matematicamente
    assert not np.allclose(mix_raw, mix_fx, atol=1e-5)


# ==============================================================================
# 6. AudioEngine: Preview de VoiceTrack com fx_chain
# ==============================================================================

def test_preview_voice_track_processes_fx_chain() -> None:
    """
    Testa o endpoint POST /api/lines/tracks/preview com uma faixa que possui fx_chain.
    O processamento ocorre com silêncio do leitor de telas (Regra 2 de AGENTS.md).
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]

    test_wav = AUDIO_DIR / "test_preview_sine.wav"
    sr = 44100
    t = np.linspace(0, 0.5, int(sr * 0.5), endpoint=False, dtype=np.float32)
    sine = np.column_stack([np.sin(2 * np.pi * 880 * t), np.sin(2 * np.pi * 880 * t)]).astype(np.float32) * 0.4
    state.audio_engine._wav_ram_cache[str(test_wav)] = sine

    track = VoiceTrack(
        id="trk-preview-1",
        speaker="VIAJANTE",
        audio_file_path=str(test_wav),
        enabled=True,
        spatial_preset="RIGHT_CLOSE",
        fx_chain=[state.audio_engine.vst_host.create_plugin_instance("gvst.gcomp")],
    )
    line.voice_tracks = [track]
    line.active_track_id = track.id

    resp = client.post(
        "/api/lines/tracks/preview",
        json={"line_id": line.id, "track_id": track.id},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["playing"] is True
    # Silêncio obrigatório no leitor de telas (Regra 2 AGENTS.md)
    assert data["spoken"] == ""


# ==============================================================================
# 7. Sincronização de Ganho e Pan com o Personagem
# ==============================================================================

def test_track_gain_and_pan_syncs_with_character_profile() -> None:
    """
    Testa que ajustar volume e pan da faixa sincroniza com a fala atual
    e com o perfil de voice_cast[speaker], anunciando o nome do personagem.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    line.speaker = "LUCAS"
    line.speakers = ["LUCAS"]
    line.last_generated_speaker = "LUCAS"

    track = VoiceTrack(
        id="trk-lucas-1",
        speaker="LUCAS",
        enabled=True,
    )
    line.voice_tracks = [track]
    line.active_track_id = track.id

    state.project.voice_cast["LUCAS"] = VoiceCastMember(
        speaker="LUCAS",
        voice_id="eleven-voice-1",
        voice_name="Adam",
    )

    # 1. Ajuste de Ganho
    resp_gain = client.post(
        "/api/lines/tracks/gain",
        json={"line_id": line.id, "track_id": track.id, "gain_db": -4.5},
    )
    assert resp_gain.status_code == 200
    data_gain = resp_gain.json()
    assert data_gain["ok"] is True
    assert "LUCAS" in data_gain["spoken"]
    assert "-4.5 dB" in data_gain["spoken"]
    assert line.gain_db == -4.5
    assert line.spatial_explicitly_set is True
    assert state.project.voice_cast["LUCAS"].gain_db == -4.5

    # 2. Ajuste de Pan
    resp_pan = client.post(
        "/api/lines/tracks/pan",
        json={"line_id": line.id, "track_id": track.id, "pan": -0.75},
    )
    assert resp_pan.status_code == 200
    data_pan = resp_pan.json()
    assert data_pan["ok"] is True
    assert "LUCAS" in data_pan["spoken"]
    assert "-0.75" in data_pan["spoken"]
    assert line.pan == -0.75
    assert state.project.voice_cast["LUCAS"].pan == -0.75


# ==============================================================================
# 8. NaturalCommandParser: /posicionar e /plugin com Herança de Personagem
# ==============================================================================

def test_natural_command_parser_spatial_and_vst_with_character() -> None:
    """
    Testa que a Paleta de Comandos ('/') atualiza a fala atual e o perfil
    do personagem em voice_cast ao usar comandos naturais.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    line.speaker = "VIAJANTE"
    line.speakers = ["VIAJANTE"]
    line.last_generated_speaker = "VIAJANTE"
    state.project.selected_line_id = line.id

    parser = NaturalCommandParser(
        audio_engine=state.audio_engine,
        sfx_librarian=state.sfx_librarian,
        telemetry=state.telemetry,
        elevenlabs=state.elevenlabs,
        app_state=state,
    )

    # 1. Comando natural de Pintura Acústica
    res_pos = parser.execute("/posicionar esquerda", state.project)
    assert res_pos["ok"] is True
    assert "VIAJANTE" in res_pos["spoken"]
    assert "Esquerda Perto" in res_pos["spoken"]
    assert line.spatial_preset == SpatialPreset.LEFT_CLOSE
    assert state.project.voice_cast["VIAJANTE"].spatial_preset == SpatialPreset.LEFT_CLOSE

    # 2. Comando natural de Plugin na camada de vozes
    res_plug = parser.execute("/plugin vozes gcomp", state.project)
    assert res_plug["ok"] is True
    assert "VIAJANTE" in res_plug["spoken"]
    assert any("gcomp" in p.plugin_id.lower() for p in state.project.voice_cast["VIAJANTE"].fx_chain)


# ==============================================================================
# 9. Higiene Rigorosa de Disco (Regra 7 de AGENTS.md)
# ==============================================================================

def test_disk_hygiene_guard() -> None:
    """
    Garante que nenhum arquivo temporário (.echo.json ou take_*.wav)
    permaneça no disco após os testes.
    """
    state.open_project("demo")
    # Apenas projetos canônicos permitidos em projects/
    canonical_projects = {
        "a-ultima-frequencia-da-floresta.echo.json",
        "conto-do-vento.echo.json",
        "epopeia-das-sombras-final.echo.json",
        "o-cuidado-coletivo.echo.json",
        "testando-voz.echo.json",
        "zine-trabalho.echo.json",
    }
    if PROJECTS_DIR.exists():
        existing = {f.name for f in PROJECTS_DIR.glob("*.echo.json")}
        unexpected = existing - canonical_projects
        assert not unexpected, f"Projetos residuais inesperados encontrados: {unexpected}"

    # Nenhum take temporário solto
    if AUDIO_DIR.exists():
        residual_takes = list(AUDIO_DIR.glob("take_*"))
        assert len(residual_takes) == 0, f"Takes residuais em assets/audio: {residual_takes}"
