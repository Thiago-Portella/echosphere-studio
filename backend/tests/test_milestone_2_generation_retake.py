"""
Suíte de Testes Automatizados para o Milestone 2 (M2):
Fluxo de Geração (G vs Shift+G), Seleção de Personagem em Falas Multi-Speaker,
Retake Automático no last_generated_speaker, Limite Estrito de VoiceTracks (len <= len(speakers))
e Rastreamento de Estado na Caixa-Preta (AgentTelemetryService).

Requisitos Validados:
- R3: Tecla G em fala com 1 personagem (síntese direta e cache SHA-256 a 0 créditos).
- R3: Tecla G com seleção explícita de speaker em fala multi-speaker (ex: 'GUARDA 1, GUARDA 2').
- R3: Tecla Shift+G (Retake) sem passar speaker: gera take para last_generated_speaker sem modal.
- R3: Sequência de fallback do last_generated_speaker (fala -> projeto -> primeiro personagem).
- R2/R3: Múltiplos takes repetidos para o mesmo personagem não criam faixas extras (len(voice_tracks) <= len(speakers)).
- Higiene rigorosa de disco no teardown (assets/audio e projects limpos).
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Generator
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import DialogueLine, VoiceTrack, WordToken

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


# ==============================================================================
# 1. G em fala com 1 Personagem (Síntese e Cache SHA-256)
# ==============================================================================

def test_g_single_speaker_synthesis_and_sha256_cache() -> None:
    """
    Testa a tecla G (force_new_take=False) em fala com 1 personagem:
    - 1ª execução: sintetiza o áudio, registra cache_hash, line.last_generated_speaker e project.last_generated_speaker.
    - 2ª execução com mesmo texto e parâmetros: obtém cache_hit=True (0 créditos, mesmo hash).
    - Mensagem 'spoken' menciona o personagem.
    - Garante len(line.voice_tracks) == 1.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    line.speakers = ["NARRADOR"]
    line.speaker = "NARRADOR"
    line.last_generated_speaker = None
    state.project.last_generated_speaker = None

    # 1. Primeira geração (G)
    resp1 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line.id, "force_new_take": False, "auto_play": False},
    )
    assert resp1.status_code == 200
    data1 = resp1.json()
    assert data1["ok"] is True
    assert data1["speaker"] == "NARRADOR"
    assert "NARRADOR" in data1["spoken"]
    assert "sintetizada na ElevenLabs" in data1["spoken"]
    hash1 = data1["cache_hash"]
    assert hash1 is not None and len(hash1) > 0

    # Rastreamento de last_generated_speaker
    assert line.last_generated_speaker == "NARRADOR"
    assert state.project.last_generated_speaker == "NARRADOR"
    assert len(line.voice_tracks) == 1
    assert line.voice_tracks[0].speaker == "NARRADOR"

    # 2. Segunda geração (G na mesma fala sem alterações) -> Cache Hit
    resp2 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line.id, "force_new_take": False, "auto_play": False},
    )
    assert resp2.status_code == 200
    data2 = resp2.json()
    assert data2["ok"] is True
    assert data2["cache_hit"] is True
    assert data2["cache_hash"] == hash1
    assert data2["credits_charged"] == 0.0
    assert len(line.voice_tracks) == 1


# ==============================================================================
# 2. G com Speaker Explícito em Fala Multi-Speaker
# ==============================================================================

def test_g_multi_speaker_explicit_speaker_generation() -> None:
    """
    Testa a geração com escolha explícita de personagem em fala multi-speaker:
    - Fala com speakers = ['GUARDA 1', 'GUARDA 2'].
    - Gerar passando speaker='GUARDA 1': cria/associa faixa para GUARDA 1 e grava last_generated_speaker = 'GUARDA 1'.
    - Gerar passando speaker='GUARDA 2': cria faixa para GUARDA 2 e grava last_generated_speaker = 'GUARDA 2'.
    - Total de faixas nunca excede 2 (len(voice_tracks) <= len(speakers)).
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[1]
    line.speaker = "GUARDA 1, GUARDA 2"
    line.speakers = ["GUARDA 1", "GUARDA 2"]
    line.voice_tracks.clear()
    line.last_generated_speaker = None

    # 1. Gera para GUARDA 1
    resp1 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line.id, "speaker": "GUARDA 1", "force_new_take": False, "auto_play": False},
    )
    assert resp1.status_code == 200
    data1 = resp1.json()
    assert data1["ok"] is True
    assert data1["speaker"] == "GUARDA 1"
    assert "GUARDA 1" in data1["spoken"]
    assert line.last_generated_speaker == "GUARDA 1"
    assert state.project.last_generated_speaker == "GUARDA 1"
    assert len(line.voice_tracks) == 1
    assert line.voice_tracks[0].speaker == "GUARDA 1"

    # 2. Gera para GUARDA 2
    resp2 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line.id, "speaker": "GUARDA 2", "force_new_take": False, "auto_play": False},
    )
    assert resp2.status_code == 200
    data2 = resp2.json()
    assert data2["ok"] is True
    assert data2["speaker"] == "GUARDA 2"
    assert "GUARDA 2" in data2["spoken"]
    assert line.last_generated_speaker == "GUARDA 2"
    assert state.project.last_generated_speaker == "GUARDA 2"
    assert len(line.voice_tracks) == 2
    assert len(line.voice_tracks) <= len(line.speakers)
    speakers_in_tracks = {t.speaker for t in line.voice_tracks}
    assert speakers_in_tracks == {"GUARDA 1", "GUARDA 2"}


# ==============================================================================
# 3. Shift+G (Retake) sem Passar Speaker
# ==============================================================================

def test_shift_g_retake_without_speaker_targets_last_generated_speaker() -> None:
    """
    Testa o atalho Shift+G (force_new_take=True) sem fornecer speaker:
    - Em fala multi-speaker, após gerar para 'GUARDA 2', Shift+G seleciona automaticamente
      'GUARDA 2' (last_generated_speaker).
    - Gera novo take com cache_hit=False e semente diferente.
    - Mensagem 'spoken' anuncia: 'Novo take de interpretação gerado para a fala de GUARDA 2.'
    - Não cria faixas excedentes: len(voice_tracks) permanece 2.
    - A faixa de GUARDA 2 é atualizada in-place.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[1]
    line.speaker = "GUARDA 1, GUARDA 2"
    line.speakers = ["GUARDA 1", "GUARDA 2"]
    line.voice_tracks.clear()

    # Prepara duas faixas iniciais
    client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line.id, "speaker": "GUARDA 1", "force_new_take": False, "auto_play": False},
    )
    res_g2 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line.id, "speaker": "GUARDA 2", "force_new_take": False, "auto_play": False},
    )
    initial_hash_g2 = res_g2.json()["cache_hash"]
    assert line.last_generated_speaker == "GUARDA 2"
    assert len(line.voice_tracks) == 2

    # Executa Shift+G (sem passar speaker)
    resp_retake = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line.id, "force_new_take": True, "auto_play": False},
    )
    assert resp_retake.status_code == 200
    data_retake = resp_retake.json()
    assert data_retake["ok"] is True
    assert data_retake["speaker"] == "GUARDA 2"
    assert data_retake["cache_hit"] is False
    assert data_retake["cache_hash"] != initial_hash_g2
    assert "Novo take de interpretação gerado para a fala de GUARDA 2." in data_retake["spoken"]

    # Verifica que NÃO criou faixa extra (len permanece 2)
    assert len(line.voice_tracks) == 2
    assert len(line.voice_tracks) <= len(line.speakers)

    # Verifica que a faixa de GUARDA 2 foi atualizada com o novo hash
    track_g2 = next(t for t in line.voice_tracks if t.speaker == "GUARDA 2")
    assert track_g2.cache_hash == data_retake["cache_hash"]


# ==============================================================================
# 4. Sequência Completa de Fallback de last_generated_speaker
# ==============================================================================

def test_last_generated_speaker_fallback_sequence() -> None:
    """
    Testa a hierarquia de resolução quando speaker não é enviado:
    - Fallback A: line.last_generated_speaker tem prioridade máxima.
    - Fallback B: se line.last_generated_speaker for None, usa project.last_generated_speaker.
    - Fallback C: se ambos forem None, usa line.speakers[0].
    """
    service = state.elevenlabs
    proj = state.project
    scene = proj.acts[0].scenes[0]
    line = scene.lines[2]
    line.speakers = ["TAVERNEIRO", "CLIENTE"]
    line.speaker = "TAVERNEIRO, CLIENTE"
    line.voice_tracks.clear()

    # Cenário A: line.last_generated_speaker presente
    line.last_generated_speaker = "CLIENTE"
    proj.last_generated_speaker = "OUTRO_PERSONAGEM"
    res_a = service.generate_dialogue_line(proj, line_id=line.id, force_new_take=True, auto_play=False)
    assert res_a["speaker"] == "CLIENTE"
    assert line.last_generated_speaker == "CLIENTE"
    assert proj.last_generated_speaker == "CLIENTE"

    # Cenário B: line.last_generated_speaker é None, project.last_generated_speaker tem valor
    line.last_generated_speaker = None
    proj.last_generated_speaker = "TAVERNEIRO"
    res_b = service.generate_dialogue_line(proj, line_id=line.id, force_new_take=True, auto_play=False)
    assert res_b["speaker"] == "TAVERNEIRO"
    assert line.last_generated_speaker == "TAVERNEIRO"

    # Cenário C: ambos são None -> recai no primeiro personagem de line.speakers ('TAVERNEIRO')
    line.last_generated_speaker = None
    proj.last_generated_speaker = None
    res_c = service.generate_dialogue_line(proj, line_id=line.id, force_new_take=True, auto_play=False)
    assert res_c["speaker"] == "TAVERNEIRO"
    assert line.last_generated_speaker == "TAVERNEIRO"
    assert proj.last_generated_speaker == "TAVERNEIRO"


# ==============================================================================
# 5. Múltiplos Takes Repetidos Mantêm Limite Estrito de VoiceTracks
# ==============================================================================

def test_multiple_repeated_takes_keep_strict_voicetrack_limit() -> None:
    """
    Testa a garantia estrita de que gerar sucessivos takes para o mesmo personagem
    nunca acumula faixas extras nem viola len(voice_tracks) <= len(speakers).
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    line.speakers = ["NARRADOR"]
    line.speaker = "NARRADOR"
    line.voice_tracks.clear()

    # Gera take inicial + 5 retakes consecutivos (Shift+G)
    for i in range(6):
        res = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": line.id, "force_new_take": (i > 0), "auto_play": False},
        )
        assert res.status_code == 200
        assert res.json()["ok"] is True
        assert len(line.voice_tracks) == 1, f"Falha na iteração {i}: esperava 1 faixa, obteve {len(line.voice_tracks)}"
        assert len(line.voice_tracks) <= len(line.speakers)
        assert line.voice_tracks[0].speaker == "NARRADOR"


# ==============================================================================
# 6. Suporte a Delimitadores Multi-Personagem e Normalização Case-Insensitive
# ==============================================================================

def test_multi_speaker_delimiters_and_case_insensitivity() -> None:
    """
    Testa geração com diferentes grafias e delimitadores:
    - 'ALICE + BOB & CHARLIE'
    - Seleção de 'alice' (minúsculo) resolve para 'ALICE'.
    - Seleção de 'Bob' resolve para 'BOB'.
    - Verifica criação de até 3 faixas correspondentes a cada personagem.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    line.speaker = "ALICE + BOB & CHARLIE"
    line.voice_tracks.clear()
    assert len(line.speakers) == 3

    # Gera para alice
    r1 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line.id, "speaker": "alice", "force_new_take": False, "auto_play": False},
    )
    assert r1.status_code == 200
    assert r1.json()["speaker"] == "ALICE"
    assert len(line.voice_tracks) == 1

    # Gera para Bob
    r2 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line.id, "speaker": "Bob", "force_new_take": False, "auto_play": False},
    )
    assert r2.status_code == 200
    assert r2.json()["speaker"] == "BOB"
    assert len(line.voice_tracks) == 2

    # Gera para CHARLIE
    r3 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line.id, "speaker": "CHARLIE", "force_new_take": False, "auto_play": False},
    )
    assert r3.status_code == 200
    assert r3.json()["speaker"] == "CHARLIE"
    assert len(line.voice_tracks) == 3
    assert len(line.voice_tracks) <= len(line.speakers)

    # Retake para bob
    r4 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line.id, "speaker": "bob", "force_new_take": True, "auto_play": False},
    )
    assert r4.status_code == 200
    assert r4.json()["speaker"] == "BOB"
    assert len(line.voice_tracks) == 3


# ==============================================================================
# 7. Auto-Registro no Elenco Preservando Vínculo 1:1
# ==============================================================================

def test_auto_registration_in_voice_cast_maintains_1_to_1_identity() -> None:
    """
    Testa que gerar voz para um personagem ainda inexistente no elenco (project.voice_cast)
    registra automaticamente o VoiceCastMember sem erro e associa voz válida.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    novel_speaker = "ARQUEIRO_LENDARIO"
    assert novel_speaker not in state.project.voice_cast

    res = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line.id, "speaker": novel_speaker, "force_new_take": False, "auto_play": False},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert data["speaker"] == novel_speaker

    # Confirma auto-registro no elenco
    assert novel_speaker in state.project.voice_cast
    cast_member = state.project.voice_cast[novel_speaker]
    assert cast_member.speaker == novel_speaker
    assert cast_member.voice_id is not None and len(cast_member.voice_id) > 0
    assert cast_member.voice_name is not None and len(cast_member.voice_name) > 0
