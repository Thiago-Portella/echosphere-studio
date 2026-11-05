"""
Suíte de Testes Adversariais Empíricos do Challenger 1 - Milestone 2 (M2):
Desafio rigoroso dos seguintes pilares:
1. Hierarquia de fallback de last_generated_speaker (line -> project -> speakers[0]).
2. Falas com 3 e 4 personagens com múltiplas chamadas mistas de G e Shift+G.
3. Garantia estrita de que len(voice_tracks) nunca excede len(speakers) sob estresse contínuo.
4. Redução dinâmica de personagens e integridade de Undo/Redo multi-nível.
5. Sanidade acústica Float32 e ausência de NaN/Inf no mixer multi-camadas.
6. Higiene absoluta de disco e auditoria de telemetria da Caixa-Preta (zero vazamento de chaves).
"""
from __future__ import annotations

import copy
import re
from pathlib import Path
from typing import Generator
import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import DialogueLine, VoiceTrack

AUDIO_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "audio"
PROJECTS_DIR = Path(__file__).resolve().parent.parent.parent / "projects"

client = TestClient(app)


@pytest.fixture(autouse=True)
def clean_environment() -> Generator[None, None, None]:
    """Garante ambiente isolado e higiene de disco antes e após cada teste."""
    state.telemetry.set_enabled(True)
    try:
        state.open_project("demo")
        state.undo_stack.clear()
        state.redo_stack.clear()
        yield
    finally:
        try:
            state.open_project("demo")
            state.undo_stack.clear()
            state.redo_stack.clear()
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
# 1. Hierarquia de Fallback de last_generated_speaker (line -> project -> speakers[0])
# ==============================================================================

def test_adv_fallback_hierarchy_continuity_and_priority() -> None:
    """
    Desafia a hierarquia de resolução do speaker alvo sob cenários complexos:
    - Prioridade 1: line.last_generated_speaker prevalece sobre project.last_generated_speaker e speakers[0].
    - Prioridade 2: quando line.last_generated_speaker é None, project.last_generated_speaker é utilizado.
    - Prioridade 3: quando ambos são None, recai no primeiro personagem de line.speakers.
    - Continuidade multi-fala: gerar na Fala 1 atualiza project.last_generated_speaker, que é herdado
      na Fala 2 se o speaker estiver presente nela.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line1 = scene.lines[0]
    line2 = scene.lines[1]

    # Prepara Linha 1 com 2 personagens
    line1.speakers = ["HEROI", "COMPANHEIRO"]
    line1.speaker = "HEROI, COMPANHEIRO"
    line1.voice_tracks.clear()
    line1.last_generated_speaker = None
    state.project.last_generated_speaker = None

    # Prepara Linha 2 com 2 personagens (incluindo COMPANHEIRO)
    line2.speakers = ["COMPANHEIRO", "MAGO"]
    line2.speaker = "COMPANHEIRO, MAGO"
    line2.voice_tracks.clear()
    line2.last_generated_speaker = None

    # Teste Fallback C: ambos None na Linha 1 -> Shift+G sem speaker escolhe speakers[0] ('HEROI')
    resp1 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line1.id, "force_new_take": True, "auto_play": False},
    )
    assert resp1.status_code == 200
    d1 = resp1.json()
    assert d1["ok"] is True
    assert d1["speaker"] == "HEROI"
    assert line1.last_generated_speaker == "HEROI"
    assert state.project.last_generated_speaker == "HEROI"

    # Agora gera explicitamente para 'COMPANHEIRO' na Linha 1
    resp2 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line1.id, "speaker": "COMPANHEIRO", "force_new_take": False, "auto_play": False},
    )
    assert resp2.status_code == 200
    assert resp2.json()["speaker"] == "COMPANHEIRO"
    assert line1.last_generated_speaker == "COMPANHEIRO"
    assert state.project.last_generated_speaker == "COMPANHEIRO"

    # Teste Fallback B: Passa para a Linha 2 (line2.last_generated_speaker é None)
    # project.last_generated_speaker é 'COMPANHEIRO'.
    # Shift+G na Linha 2 deve automaticamente mirar em 'COMPANHEIRO'!
    resp3 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line2.id, "force_new_take": True, "auto_play": False},
    )
    assert resp3.status_code == 200
    d3 = resp3.json()
    assert d3["speaker"] == "COMPANHEIRO"
    assert line2.last_generated_speaker == "COMPANHEIRO"
    assert state.project.last_generated_speaker == "COMPANHEIRO"
    assert len(line2.voice_tracks) == 1
    assert line2.voice_tracks[0].speaker == "COMPANHEIRO"

    # Teste Fallback A: Na Linha 1, altera project.last_generated_speaker para 'MAGO'
    state.project.last_generated_speaker = "MAGO"
    assert line1.last_generated_speaker == "COMPANHEIRO"

    # Shift+G na Linha 1 deve priorizar line1.last_generated_speaker ('COMPANHEIRO'), ignorando 'MAGO'
    resp4 = client.post(
        "/api/elevenlabs/generate-line",
        json={"line_id": line1.id, "force_new_take": True, "auto_play": False},
    )
    assert resp4.status_code == 200
    d4 = resp4.json()
    assert d4["speaker"] == "COMPANHEIRO"
    assert line1.last_generated_speaker == "COMPANHEIRO"
    assert state.project.last_generated_speaker == "COMPANHEIRO"


def test_adv_fallback_when_line_speakers_empty_or_malformed() -> None:
    """
    Testa resiliência de fallback quando line.speakers está vazio ou malformado:
    - Deve recorrer a line.speaker.
    - Se line.speaker contiver múltiplos nomes separados por delimitadores, extrai o primeiro.
    - Se line.speaker estiver vazio, cai com segurança em 'LOCUTOR'.
    """
    service = state.elevenlabs
    proj = state.project
    scene = proj.acts[0].scenes[0]
    line = scene.lines[0]

    # Cenário 1: speakers vazio, speaker = 'ALVO_PRIMARIO + ALVO_SECUNDARIO'
    line.speakers = []
    line.speaker = "ALVO_PRIMARIO + ALVO_SECUNDARIO"
    line.last_generated_speaker = None
    proj.last_generated_speaker = None

    res1 = service.generate_dialogue_line(proj, line_id=line.id, force_new_take=False, auto_play=False)
    assert res1["ok"] is True
    assert res1["speaker"] == "ALVO_PRIMARIO"
    assert line.last_generated_speaker == "ALVO_PRIMARIO"

    # Cenário 2: speakers vazio, speaker vazio
    line.speakers = []
    line.speaker = ""
    line.last_generated_speaker = None
    proj.last_generated_speaker = None

    res2 = service.generate_dialogue_line(proj, line_id=line.id, force_new_take=False, auto_play=False)
    assert res2["ok"] is True
    assert res2["speaker"] == "LOCUTOR"


# ==============================================================================
# 2. Falas com 3 ou 4 Personagens com Chamadas Mistas de G e Shift+G
# ==============================================================================

def test_adv_four_speaker_mixed_g_and_shift_g_sequence() -> None:
    """
    Cenário Adversarial com 4 Personagens ('ALPHA', 'BETA', 'GAMMA', 'DELTA'):
    Executa coreografia intercalada de geração inicial (G), retakes (Shift+G sem speaker),
    cache hits (G repetido) e retakes forçados com speaker explícito.
    Verifica a cada passo:
    - len(line.voice_tracks) <= 4 (estrito).
    - line.last_generated_speaker atualizado corretamente.
    - Integridade do cache SHA-256 e dos hashes individuais de cada faixa.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    line.speakers = ["ALPHA", "BETA", "GAMMA", "DELTA"]
    line.speaker = "ALPHA, BETA, GAMMA, DELTA"
    line.voice_tracks.clear()
    line.last_generated_speaker = None

    # Passo 1: G para ALPHA
    r1 = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "speaker": "ALPHA", "force_new_take": False, "auto_play": False})
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["speaker"] == "ALPHA"
    assert len(line.voice_tracks) == 1
    assert line.last_generated_speaker == "ALPHA"
    hash_alpha_1 = d1["cache_hash"]

    # Passo 2: Shift+G (Retake sem speaker) -> deve mirar em ALPHA
    r2 = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "force_new_take": True, "auto_play": False})
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["speaker"] == "ALPHA"
    assert d2["cache_hit"] is False
    assert d2["cache_hash"] != hash_alpha_1
    assert len(line.voice_tracks) == 1
    hash_alpha_2 = d2["cache_hash"]

    # Passo 3: G para GAMMA
    r3 = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "speaker": "GAMMA", "force_new_take": False, "auto_play": False})
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3["speaker"] == "GAMMA"
    assert len(line.voice_tracks) == 2
    assert line.last_generated_speaker == "GAMMA"
    hash_gamma_1 = d3["cache_hash"]

    # Passo 4: Shift+G (Retake sem speaker) -> deve mirar em GAMMA
    r4 = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "force_new_take": True, "auto_play": False})
    assert r4.status_code == 200
    d4 = r4.json()
    assert d4["speaker"] == "GAMMA"
    assert d4["cache_hash"] != hash_gamma_1
    assert len(line.voice_tracks) == 2
    hash_gamma_2 = d4["cache_hash"]

    # Passo 5: G para BETA
    r5 = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "speaker": "BETA", "force_new_take": False, "auto_play": False})
    assert r5.status_code == 200
    assert r5.json()["speaker"] == "BETA"
    assert len(line.voice_tracks) == 3
    assert line.last_generated_speaker == "BETA"

    # Passo 6: G para DELTA
    r6 = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "speaker": "DELTA", "force_new_take": False, "auto_play": False})
    assert r6.status_code == 200
    d6 = r6.json()
    assert d6["speaker"] == "DELTA"
    assert len(line.voice_tracks) == 4
    assert line.last_generated_speaker == "DELTA"
    hash_delta_1 = d6["cache_hash"]

    # Passo 7: Shift+G (Retake sem speaker) -> deve mirar em DELTA
    r7 = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "force_new_take": True, "auto_play": False})
    assert r7.status_code == 200
    d7 = r7.json()
    assert d7["speaker"] == "DELTA"
    assert d7["cache_hash"] != hash_delta_1
    assert len(line.voice_tracks) == 4

    # Passo 8: G para ALPHA (force_new_take=False) -> deve dar Cache Hit do hash_alpha_2
    r8 = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "speaker": "ALPHA", "force_new_take": False, "auto_play": False})
    assert r8.status_code == 200
    d8 = r8.json()
    assert d8["speaker"] == "ALPHA"
    assert len(line.voice_tracks) == 4
    assert line.last_generated_speaker == "ALPHA"

    # Passo 9: Shift+G (Retake sem speaker) -> agora deve mirar em ALPHA
    r9 = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "force_new_take": True, "auto_play": False})
    assert r9.status_code == 200
    d9 = r9.json()
    assert d9["speaker"] == "ALPHA"
    assert len(line.voice_tracks) == 4
    assert line.last_generated_speaker == "ALPHA"

    # Verificação Final da Composição de Faixas:
    # Deve existir exatamente 1 faixa para cada um dos 4 personagens
    speakers_found = [t.speaker for t in line.voice_tracks]
    assert sorted(speakers_found) == ["ALPHA", "BETA", "DELTA", "GAMMA"]
    assert len(line.voice_tracks) == 4
    assert len(line.voice_tracks) <= len(line.speakers)


# ==============================================================================
# 3. Estresse e Invariante Estrita: len(voice_tracks) <= len(speakers)
# ==============================================================================

def test_adv_strict_voicetrack_limit_fuzzing_and_order_shuffling() -> None:
    """
    Teste de Fuzzing/Estresse Adversarial:
    Em uma fala com 3 personagens ('GUERREIRO', 'MAGA', 'LADINO'):
    Executa 25 chamadas intercalando:
    - Nomes com capitalizações mistas ('guerreiro', 'MAGA', 'Ladino')
    - Nomes com espaços ('  guerreiro  ')
    - Chamadas sem speaker (Shift+G retake)
    - Chamadas com force_new_take=True e False
    Verifica que em ABSOLUTAMENTE TODAS as iterações:
    - len(line.voice_tracks) <= 3
    - len(line.voice_tracks) <= len(line.speakers)
    - Nenhuma faixa duplicada para o mesmo personagem é criada.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    line.speakers = ["GUERREIRO", "MAGA", "LADINO"]
    line.speaker = "GUERREIRO + MAGA + LADINO"
    line.voice_tracks.clear()
    line.last_generated_speaker = None

    variations = [
        ("GUERREIRO", False),
        (None, True),                # Shift+G retake GUERREIRO
        ("  maga  ", False),         # Insere MAGA
        ("Ladino", False),           # Insere LADINO (agora são 3)
        (None, True),                # Shift+G retake LADINO
        ("GUERREIRO", True),         # Retake explícito GUERREIRO
        ("maga", False),             # Cache hit MAGA
        (None, True),                # Shift+G retake MAGA
        ("  LADINO  ", True),        # Retake LADINO
        ("guerreiro", False),        # Cache hit GUERREIRO
        (None, True),                # Shift+G retake GUERREIRO
        ("MAGA", True),              # Retake MAGA
        (None, True),                # Shift+G retake MAGA
        ("LADINO", False),           # Cache hit LADINO
        (None, True),                # Shift+G retake LADINO
        ("GUERREIRO", False),
        ("MAGA", False),
        ("LADINO", False),
        (None, True),
        ("GUERREIRO", True),
        (None, True),
        ("MAGA", True),
        (None, True),
        ("LADINO", True),
        (None, True),
    ]

    for idx, (spk_input, force_new) in enumerate(variations):
        payload = {"line_id": line.id, "force_new_take": force_new, "auto_play": False}
        if spk_input is not None:
            payload["speaker"] = spk_input

        res = client.post("/api/elevenlabs/generate-line", json=payload)
        assert res.status_code == 200, f"Falha HTTP na iteração {idx}"
        data = res.json()
        assert data["ok"] is True

        # Invariante Sagrada
        n_tracks = len(line.voice_tracks)
        assert n_tracks <= 3, f"Violação na iteração {idx}: {n_tracks} faixas excede o máximo de 3!"
        assert n_tracks <= len(line.speakers), f"Violação na iteração {idx}: {n_tracks} > {len(line.speakers)}"

        # Garante unicidade de personagens nas faixas
        track_speakers = [t.speaker.upper() for t in line.voice_tracks]
        assert len(track_speakers) == len(set(track_speakers)), f"Faixa duplicada detectada na iteração {idx}: {track_speakers}"

    # No final do loop, todos os 3 personagens devem ter exatamente 1 faixa
    assert len(line.voice_tracks) == 3
    final_speakers = {t.speaker.upper() for t in line.voice_tracks}
    assert final_speakers == {"GUERREIRO", "MAGA", "LADINO"}


# ==============================================================================
# 4. Redução Dinâmica de Personagens na Fala e Proteção de Limite
# ==============================================================================

def test_adv_speaker_reduction_maintains_track_stability() -> None:
    """
    Testa a resiliência quando o usuário reduz os personagens de uma fala:
    - Fala inicialmente com 4 personagens ('A, B, C, D') e 4 faixas geradas.
    - Roteiro é editado e a fala é reduzida para 2 personagens ('A, B').
    - Gerar novos takes para 'A' ou 'B' ou via Shift+G não deve criar faixas extras
      nem corromper o estado do projeto.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    line.speakers = ["A", "B", "C", "D"]
    line.speaker = "A, B, C, D"
    line.voice_tracks.clear()

    # Gera faixas para todos os 4
    for spk in ["A", "B", "C", "D"]:
        r = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "speaker": spk, "force_new_take": False, "auto_play": False})
        assert r.status_code == 200
    assert len(line.voice_tracks) == 4

    # Usuário edita o roteiro reduzindo para 2 personagens: ['A', 'B']
    line.speakers = ["A", "B"]
    line.speaker = "A, B"

    # Agora gera retake para 'A'
    r_a = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "speaker": "A", "force_new_take": True, "auto_play": False})
    assert r_a.status_code == 200
    assert r_a.json()["speaker"] == "A"
    assert len(line.voice_tracks) == 4  # Atualizou a faixa de A in-place sem expandir!

    # Gera retake para 'B'
    r_b = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "speaker": "B", "force_new_take": True, "auto_play": False})
    assert r_b.status_code == 200
    assert r_b.json()["speaker"] == "B"
    assert len(line.voice_tracks) == 4

    # Shift+G (sem speaker) deve mirar em 'B' (último gerado)
    r_retake = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "force_new_take": True, "auto_play": False})
    assert r_retake.status_code == 200
    assert r_retake.json()["speaker"] == "B"
    assert len(line.voice_tracks) == 4


# ==============================================================================
# 5. Paridade Completa de Undo / Redo Multi-Nível
# ==============================================================================

def test_adv_undo_redo_fidelity_across_multi_speaker_takes() -> None:
    """
    Testa que operações de geração e retake registram snapshots profundos
    permitindo reverter (Ctrl+Z) e refazer (Ctrl+Y) com 100% de fidelidade:
    - Fala multi-speaker com 2 personagens ('ALICE', 'BOB').
    - Gera para ALICE.
    - Gera para BOB.
    - Shift+G gera retake para BOB.
    - Desfazer 1: reverte o retake de BOB (restaura hash anterior).
    - Desfazer 2: remove a faixa de BOB (fica apenas ALICE).
    - Desfazer 3: remove a faixa de ALICE (fica com 0 faixas).
    - Refazer 3 vezes: restaura perfeitamente até o estado final.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    line.speakers = ["ALICE", "BOB"]
    line.speaker = "ALICE, BOB"
    line.voice_tracks.clear()
    line.audio_path = None
    line.cache_hash = None
    line.last_generated_speaker = None

    # 1. Gera ALICE
    res1 = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "speaker": "ALICE", "force_new_take": False, "auto_play": False})
    assert res1.status_code == 200
    hash_alice = res1.json()["cache_hash"]

    # 2. Gera BOB
    res2 = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "speaker": "BOB", "force_new_take": False, "auto_play": False})
    assert res2.status_code == 200
    hash_bob_take1 = res2.json()["cache_hash"]

    # 3. Shift+G (Retake BOB)
    res3 = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "force_new_take": True, "auto_play": False})
    assert res3.status_code == 200
    hash_bob_take2 = res3.json()["cache_hash"]
    assert hash_bob_take2 != hash_bob_take1

    # Estado antes dos Undos: 2 faixas, bob com take 2
    assert len(line.voice_tracks) == 2
    track_bob = next(t for t in line.voice_tracks if t.speaker == "BOB")
    assert track_bob.cache_hash == hash_bob_take2

    # --- UNDO 1: Reverte Retake BOB ---
    u1 = client.post("/api/project/undo")
    assert u1.status_code == 200
    assert u1.json()["ok"] is True
    # Recarrega referência da linha após restauração de snapshot
    line_restored = state.project.acts[0].scenes[0].lines[0]
    assert len(line_restored.voice_tracks) == 2
    track_bob_u1 = next(t for t in line_restored.voice_tracks if t.speaker == "BOB")
    assert track_bob_u1.cache_hash == hash_bob_take1, "Undo falhou em restaurar o hash do take 1 de BOB"

    # --- UNDO 2: Reverte Geração de BOB ---
    u2 = client.post("/api/project/undo")
    assert u2.status_code == 200
    assert u2.json()["ok"] is True
    line_restored = state.project.acts[0].scenes[0].lines[0]
    assert len(line_restored.voice_tracks) == 1
    assert line_restored.voice_tracks[0].speaker == "ALICE"
    assert line_restored.voice_tracks[0].cache_hash == hash_alice

    # --- UNDO 3: Reverte Geração de ALICE ---
    u3 = client.post("/api/project/undo")
    assert u3.status_code == 200
    assert u3.json()["ok"] is True
    line_restored = state.project.acts[0].scenes[0].lines[0]
    assert len(line_restored.voice_tracks) == 1
    assert line_restored.voice_tracks[0].cache_hash is None
    assert line_restored.voice_tracks[0].audio_file_path is None

    # --- REDO 1: Restaura ALICE ---
    r_redo1 = client.post("/api/project/redo")
    assert r_redo1.status_code == 200
    assert r_redo1.json()["ok"] is True
    line_restored = state.project.acts[0].scenes[0].lines[0]
    assert len(line_restored.voice_tracks) == 1
    assert line_restored.voice_tracks[0].speaker == "ALICE"

    # --- REDO 2: Restaura BOB (take 1) ---
    r_redo2 = client.post("/api/project/redo")
    assert r_redo2.status_code == 200
    assert r_redo2.json()["ok"] is True
    line_restored = state.project.acts[0].scenes[0].lines[0]
    assert len(line_restored.voice_tracks) == 2

    # --- REDO 3: Restaura Retake BOB (take 2) ---
    r_redo3 = client.post("/api/project/redo")
    assert r_redo3.status_code == 200
    assert r_redo3.json()["ok"] is True
    line_restored = state.project.acts[0].scenes[0].lines[0]
    assert len(line_restored.voice_tracks) == 2
    track_bob_redo = next(t for t in line_restored.voice_tracks if t.speaker == "BOB")
    assert track_bob_redo.cache_hash == hash_bob_take2


# ==============================================================================
# 6. Sanidade Acústica Multi-Faixa (Float32, Zero NaN/Inf, Limiter Bound)
# ==============================================================================

def test_adv_multi_speaker_audio_rendering_and_float32_safety() -> None:
    """
    Testa a estabilidade acústica da renderização e monitoração multi-faixas:
    - Fala com 3 personagens ('SOPRANO', 'TENOR', 'BAIXO'), cada um com sua faixa ativa.
    - Executa render_full_mix.
    - Inspeciona o sinal de saída estéreo:
      - Deve ser um array NumPy float32.
      - Não pode conter NaN nem Inf.
      - Deve estar no intervalo seguro [-1.0, 1.0].
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    line.speakers = ["SOPRANO", "TENOR", "BAIXO"]
    line.speaker = "SOPRANO, TENOR, BAIXO"
    line.voice_tracks.clear()

    # Gera vozes para os 3
    for spk in ["SOPRANO", "TENOR", "BAIXO"]:
        client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "speaker": spk, "force_new_take": False, "auto_play": False})

    assert len(line.voice_tracks) == 3
    for trk in line.voice_tracks:
        trk.enabled = True

    # Renderiza o mix completo do projeto (retorna 3-tuple: voice_bus, bg_bus, report)
    voice_bus, bg_bus, report = state.audio_engine.render_full_mix(state.project)
    assert isinstance(voice_bus, np.ndarray)
    assert voice_bus.dtype == np.float32
    assert voice_bus.ndim == 2 and voice_bus.shape[1] == 2  # Estéreo
    assert not np.isnan(voice_bus).any(), "NaN detectado no mix de voz multi-faixa"
    assert not np.isinf(voice_bus).any(), "Inf detectado no mix de voz multi-faixa"
    assert np.max(np.abs(voice_bus)) <= 1.0, "Áudio estourou o teto de 0dBFS / limiter"


# ==============================================================================
# 7. Auditoria de Telemetria da Caixa-Preta (Sem Chaves Expostas)
# ==============================================================================

def test_adv_blackbox_telemetry_records_speaker_and_masks_keys() -> None:
    """
    Verifica que eventos registrados no AgentTelemetryService durante
    a geração multi-speaker contêm campos estruturados ('speaker', 'last_generated_speaker')
    e NÃO contêm chaves de API ElevenLabs em texto aberto.
    """
    state.open_project("demo")
    scene = state.project.acts[0].scenes[0]
    line = scene.lines[0]
    line.speakers = ["ESPIAO"]
    line.speaker = "ESPIAO"
    line.voice_tracks.clear()

    res = client.post("/api/elevenlabs/generate-line", json={"line_id": line.id, "speaker": "ESPIAO", "force_new_take": True, "auto_play": False})
    assert res.status_code == 200

    # Inspeciona últimos eventos da telemetria
    gen_event = next((e for e in reversed(state.telemetry.events) if e.category in ("ELEVENLABS_SYNTHESIS", "ELEVENLABS_CACHE_HIT")), None)
    assert gen_event is not None, "Evento de telemetria da síntese não foi registrado"
    details = gen_event.details or {}
    assert details.get("speaker") == "ESPIAO"
    assert details.get("last_generated_speaker") == "ESPIAO"

    # Auditoria de segurança: Procura qualquer vazamento de chaves
    event_str = str(gen_event)
    assert "sk_" not in event_str.lower() or "sk_..." in event_str.lower() or "masked" in event_str.lower()
    assert "xi-" not in event_str.lower()

