"""
Suíte de Testes Adversariais Empíricos do Challenger 2 (Milestone 2 - M2):
Validação adversarial estrita de:
1. Cache SHA-256 no G: chamadas sucessivas sem force_new_take garantem cache_hit=True,
   0 créditos consumidos e ZERO arquivos adicionais gerados em assets/elevenlabs_cache/.
2. Novo take no Shift+G: cada chamada com force_new_take=True gera novo take seed,
   atualiza a mesma faixa do personagem in-place, sem criar faixas adicionais (len <= len(speakers)),
   com isolamento estrito entre faixas em falas multi-speaker e suporte a Undo/Redo.
3. Auto-registro de novos personagens no VoiceCast mantendo integridade 1:1,
   resolução case-insensitive sem duplicatas e herança de parâmetros acústicos default.
4. Higiene rigorosa de disco no teardown (assets/audio e projects limpos).
"""
from __future__ import annotations

import copy
import os
import time
from pathlib import Path
from typing import Generator, List, Set
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import DialogueLine, SpatialPreset, VoiceCastMember, VoiceTrack

client = TestClient(app)

AUDIO_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "audio"
CACHE_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "elevenlabs_cache"
PROJECTS_DIR = Path(__file__).resolve().parent.parent.parent / "projects"
DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"

CANONICAL_PROJECTS = {
    "a-ultima-frequencia-da-floresta.echo.json",
    "conto-do-vento.echo.json",
    "epopeia-das-sombras-final.echo.json",
}


@pytest.fixture(autouse=True)
def clean_environment() -> Generator[None, None, None]:
    """Garante ambiente limpo antes e depois de cada teste adversarial."""
    state.telemetry.set_enabled(True)
    state.undo_stack.clear()
    state.redo_stack.clear()
    try:
        state.open_project("demo")
        yield
    finally:
        try:
            state.open_project("demo")
        except Exception:
            pass
        state.undo_stack.clear()
        state.redo_stack.clear()

        # Limpeza rigorosa de áudios de teste
        if AUDIO_DIR.exists():
            for f in list(AUDIO_DIR.glob("take_*")) + list(AUDIO_DIR.glob("test_*")):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass

        # Limpeza rigorosa de projetos temporários
        if PROJECTS_DIR.exists():
            for p in PROJECTS_DIR.glob("*.echo.json"):
                if p.name not in CANONICAL_PROJECTS:
                    try:
                        p.unlink(missing_ok=True)
                    except Exception:
                        pass

        # Garante ponteiro de último projeto apontando para demo
        try:
            state.projects.save_last_project_pointer(state.project, None)
        except Exception:
            pass


# ==============================================================================
# 1. Desafio Adversarial: Cache SHA-256 no G (Zero Arquivos Extras e Cache Hit)
# ==============================================================================

class TestCacheSha256Adversarial:
    def test_massive_consecutive_g_cache_hits_zero_new_files(self) -> None:
        """
        Adversarial: Executa 20 chamadas sucessivas com force_new_take=False.
        Verifica:
        - Chamada 1: gera o arquivo em cache.
        - Chamadas 2 a 20: 100% de cache hit, 0 créditos cobrados.
        - A contagem de arquivos em assets/elevenlabs_cache/ NÃO aumenta em nenhuma chamada subsequente.
        - O arquivo .wav em cache permanece inalterado (mesmo tamanho e mtime).
        """
        state.open_project("demo")
        scene = state.project.acts[0].scenes[0]
        line = scene.lines[0]
        line.speakers = ["NARRADOR"]
        line.speaker = "NARRADOR"
        line.voice_tracks.clear()

        cache_dir = state.elevenlabs.cache_dir
        cache_dir.mkdir(parents=True, exist_ok=True)

        # 1ª chamada (síntese ou recuperação inicial)
        resp1 = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": line.id, "force_new_take": False, "auto_play": False},
        )
        assert resp1.status_code == 200
        data1 = resp1.json()
        assert data1["ok"] is True
        initial_hash = data1["cache_hash"]
        assert initial_hash is not None and len(initial_hash) > 0

        # Snapshot do cache após a primeira geração
        cached_wav_files_before = {f.name: f.stat().st_size for f in cache_dir.glob("*.wav")}
        cached_json_files_before = {f.name: f.stat().st_size for f in cache_dir.glob("*.json")}
        total_files_before = len(cached_wav_files_before) + len(cached_json_files_before)

        matching_wavs = list(cache_dir.glob(f"*{initial_hash}.wav"))
        assert len(matching_wavs) >= 1, f"Arquivo .wav para o hash {initial_hash} não encontrado em {cache_dir}"
        initial_wav_stat = matching_wavs[0].stat()

        # 20 chamadas consecutivas com force_new_take=False
        for i in range(20):
            resp = client.post(
                "/api/elevenlabs/generate-line",
                json={"line_id": line.id, "force_new_take": False, "auto_play": False},
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["ok"] is True
            assert data["cache_hit"] is True, f"Falha na iteração {i}: esperava cache_hit=True"
            assert data["cache_hash"] == initial_hash, f"Hash divergiu na iteração {i}"
            assert data["credits_charged"] == 0.0
            assert data["char_cost"] == 0
            assert len(line.voice_tracks) == 1
            assert line.voice_tracks[0].cache_hash == initial_hash

        # Verificação rigorosa no disco: NENHUM arquivo a mais foi criado
        cached_wav_files_after = {f.name: f.stat().st_size for f in cache_dir.glob("*.wav")}
        cached_json_files_after = {f.name: f.stat().st_size for f in cache_dir.glob("*.json")}
        total_files_after = len(cached_wav_files_after) + len(cached_json_files_after)

        assert total_files_after == total_files_before, (
            f"Vazamento de cache detectado! Arquivos antes: {total_files_before}, arquivos depois: {total_files_after}"
        )

        # O arquivo original não sofreu mutação in-place
        current_wav_stat = matching_wavs[0].stat()
        assert current_wav_stat.st_size == initial_wav_stat.st_size

    def test_cache_hash_determinism_with_unicode_and_punctuation(self) -> None:
        """
        Adversarial: Verifica determinismo do hash SHA-256 sob strings com acentuação,
        pontuação dramática, espaços nas bordas e rubricas de emoção.
        """
        service = state.elevenlabs
        text_with_spaces = "   Olá, nobre viajante! O vento uiva lá fora...   "
        hash_a = service.compute_line_cache_hash(
            voice_id="JBFqnCBsd6RMkjVDRZzb",
            model_id="eleven_flash_v2_5",
            text=text_with_spaces,
            emotion_cue="[sussurrando com cautela]",
            stability=0.55,
            similarity_boost=0.80,
            style=0.30,
            take_seed=0,
        )
        hash_b = service.compute_line_cache_hash(
            voice_id="JBFqnCBsd6RMkjVDRZzb",
            model_id="eleven_flash_v2_5",
            text=text_with_spaces.strip(),
            emotion_cue="[sussurrando com cautela]",
            stability=0.55,
            similarity_boost=0.80,
            style=0.30,
            take_seed=0,
        )
        # Espaços externos não devem mudar o hash devido a .strip()
        assert hash_a == hash_b

        # Ciclagem de emoção removida: emotion_cue é ignorado no hash (sempre "NEUTRO")...
        hash_c = service.compute_line_cache_hash(
            voice_id="JBFqnCBsd6RMkjVDRZzb",
            model_id="eleven_flash_v2_5",
            text=text_with_spaces,
            emotion_cue="[gritando de terror]",
            stability=0.55,
            similarity_boost=0.80,
            style=0.30,
            take_seed=0,
        )
        assert hash_a == hash_c
        # ...e a direção de atuação agora vive em tags inline no texto, que alteram o hash
        hash_tag = service.compute_line_cache_hash(
            voice_id="JBFqnCBsd6RMkjVDRZzb",
            model_id="eleven_flash_v2_5",
            text="[shouting] " + text_with_spaces.strip(),
            stability=0.55,
            similarity_boost=0.80,
            style=0.30,
            take_seed=0,
        )
        assert hash_a != hash_tag

        # Mudança no seed DEVE alterar o hash
        hash_d = service.compute_line_cache_hash(
            voice_id="JBFqnCBsd6RMkjVDRZzb",
            model_id="eleven_flash_v2_5",
            text=text_with_spaces,
            emotion_cue="[sussurrando com cautela]",
            stability=0.55,
            similarity_boost=0.80,
            style=0.30,
            take_seed=42,
        )
        assert hash_a != hash_d


# ==============================================================================
# 2. Desafio Adversarial: Novo Take no Shift+G (Retake In-Place e Isolamento)
# ==============================================================================

class TestShiftGRetakeAdversarial:
    def test_consecutive_shift_g_takes_generate_unique_seeds_in_place(self) -> None:
        """
        Adversarial: Executa 6 retakes consecutivos (force_new_take=True) na mesma fala:
        - Cada retake deve produzir um cache_hash único (take_seed distinto).
        - len(line.voice_tracks) DEVE permanecer estritamente 1 (in-place update).
        - O ID da faixa (target_track.id) deve permanecer estável (sem recriação de objeto).
        - O label da faixa passa a refletir 'Take (...)'.
        - cache_hit é sempre False em force_new_take=True.
        """
        state.open_project("demo")
        scene = state.project.acts[0].scenes[0]
        line = scene.lines[0]
        line.speakers = ["NARRADOR"]
        line.speaker = "NARRADOR"
        line.voice_tracks.clear()

        # Take inicial
        resp_init = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": line.id, "force_new_take": False, "auto_play": False},
        )
        assert resp_init.status_code == 200
        assert len(line.voice_tracks) == 1
        initial_track_id = line.voice_tracks[0].id
        initial_hash = resp_init.json()["cache_hash"]

        seen_hashes: List[str] = [initial_hash]

        for i in range(6):
            # Pequena pausa para garantir avanço de timestamp de milissegundo no seed
            time.sleep(0.015)
            resp = client.post(
                "/api/elevenlabs/generate-line",
                json={"line_id": line.id, "force_new_take": True, "auto_play": False},
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["ok"] is True
            assert data["cache_hit"] is False
            assert "Novo take de interpretação gerado para a fala de NARRADOR." in data["spoken"]

            current_hash = data["cache_hash"]
            assert current_hash not in seen_hashes, f"Seed colidiu na iteração {i}: {current_hash}"
            seen_hashes.append(current_hash)

            # Invariante estrita: exatamente 1 faixa mantida in-place
            assert len(line.voice_tracks) == 1
            assert line.voice_tracks[0].id == initial_track_id
            assert line.voice_tracks[0].cache_hash == current_hash
            assert "Take (" in line.voice_tracks[0].label
            assert line.last_generated_speaker == "NARRADOR"

        # Todos os 7 hashes (1 inicial + 6 retakes) devem ser distintos
        assert len(set(seen_hashes)) == 7

    def test_multi_speaker_interleaved_shift_g_isolation(self) -> None:
        """
        Adversarial: Fala com múltiplos personagens ['GUILHERME', 'BEATRIZ'].
        - Gera voz para GUILHERME -> cria faixa 1.
        - Gera voz para BEATRIZ -> cria faixa 2.
        - Pressionar Shift+G (sem especificar speaker):
          - Deve retakear automaticamente BEATRIZ (last_generated_speaker).
          - Faixa de GUILHERME DEVE permanecer 100% INTOCADA (mesmo hash, mesmo áudio).
          - len(voice_tracks) permanece exatamente 2.
        - Gera voz com G para GUILHERME:
          - last_generated_speaker passa a ser GUILHERME.
        - Pressionar Shift+G novamente:
          - Deve retakear automaticamente GUILHERME.
          - Faixa de BEATRIZ DEVE permanecer 100% INTOCADA.
          - len(voice_tracks) permanece exatamente 2.
        """
        state.open_project("demo")
        scene = state.project.acts[0].scenes[0]
        line = scene.lines[1]
        line.speaker = "GUILHERME, BEATRIZ"
        line.speakers = ["GUILHERME", "BEATRIZ"]
        line.voice_tracks.clear()
        line.last_generated_speaker = None

        # 1. Gera para GUILHERME
        r_g = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": line.id, "speaker": "GUILHERME", "force_new_take": False, "auto_play": False},
        )
        assert r_g.status_code == 200
        hash_g1 = r_g.json()["cache_hash"]
        assert len(line.voice_tracks) == 1
        track_guilherme = line.voice_tracks[0]

        # 2. Gera para BEATRIZ
        r_b = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": line.id, "speaker": "BEATRIZ", "force_new_take": False, "auto_play": False},
        )
        assert r_b.status_code == 200
        hash_b1 = r_b.json()["cache_hash"]
        assert len(line.voice_tracks) == 2
        assert line.last_generated_speaker == "BEATRIZ"
        track_beatriz = next(t for t in line.voice_tracks if t.speaker == "BEATRIZ")

        # Snapshot do estado de GUILHERME antes do Shift+G
        g_audio_before = track_guilherme.audio_file_path
        g_hash_before = track_guilherme.cache_hash

        # 3. Shift+G (sem speaker): deve atingir BEATRIZ
        time.sleep(0.015)
        r_retake_b = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": line.id, "force_new_take": True, "auto_play": False},
        )
        assert r_retake_b.status_code == 200
        data_rb = r_retake_b.json()
        assert data_rb["speaker"] == "BEATRIZ"
        hash_b2 = data_rb["cache_hash"]
        assert hash_b2 != hash_b1
        assert len(line.voice_tracks) == 2

        # Verifica isolamento: GUILHERME permaneceu intocado!
        assert track_guilherme.audio_file_path == g_audio_before
        assert track_guilherme.cache_hash == g_hash_before

        # 4. G para GUILHERME (alternando o foco para GUILHERME)
        r_g2 = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": line.id, "speaker": "GUILHERME", "force_new_take": False, "auto_play": False},
        )
        assert r_g2.status_code == 200
        assert line.last_generated_speaker == "GUILHERME"

        # Snapshot do estado de BEATRIZ antes do Shift+G em GUILHERME
        b_audio_before = track_beatriz.audio_file_path
        b_hash_before = track_beatriz.cache_hash

        # 5. Shift+G (sem speaker): deve atingir GUILHERME agora
        time.sleep(0.015)
        r_retake_g = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": line.id, "force_new_take": True, "auto_play": False},
        )
        assert r_retake_g.status_code == 200
        data_rg = r_retake_g.json()
        assert data_rg["speaker"] == "GUILHERME"
        hash_g2 = data_rg["cache_hash"]
        assert hash_g2 != hash_g1
        assert len(line.voice_tracks) == 2

        # Verifica isolamento: BEATRIZ permaneceu intocada!
        assert track_beatriz.audio_file_path == b_audio_before
        assert track_beatriz.cache_hash == b_hash_before

    def test_shift_g_undo_redo_preserves_audio_and_metadata_state(self) -> None:
        """
        Adversarial: Verifica que gerar um novo take com Shift+G cria snapshot no undo stack
        e que chamar POST /api/project/undo restaura o hash e o áudio anterior da faixa.
        """
        state.open_project("demo")
        scene = state.project.acts[0].scenes[0]
        line = scene.lines[0]
        line.speakers = ["NARRADOR"]
        line.speaker = "NARRADOR"
        line.voice_tracks.clear()

        # 1. G inicial
        r1 = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": line.id, "force_new_take": False, "auto_play": False},
        )
        hash_take1 = r1.json()["cache_hash"]
        audio_take1 = line.voice_tracks[0].audio_file_path

        # 2. Shift+G (novo take)
        time.sleep(0.015)
        r2 = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": line.id, "force_new_take": True, "auto_play": False},
        )
        hash_take2 = r2.json()["cache_hash"]
        assert hash_take2 != hash_take1
        assert line.voice_tracks[0].cache_hash == hash_take2

        # 3. Undo
        r_undo = client.post("/api/project/undo")
        assert r_undo.status_code == 200
        assert r_undo.json()["ok"] is True

        # Localiza linha no estado restaurado
        _, line_restored = state.elevenlabs._find_line_and_scene(state.project, line.id)
        assert line_restored.voice_tracks[0].cache_hash == hash_take1
        assert line_restored.voice_tracks[0].audio_file_path == audio_take1

        # 4. Redo
        r_redo = client.post("/api/project/redo")
        assert r_redo.status_code == 200
        assert r_redo.json()["ok"] is True

        _, line_redone = state.elevenlabs._find_line_and_scene(state.project, line.id)
        assert line_redone.voice_tracks[0].cache_hash == hash_take2


# ==============================================================================
# 3. Desafio Adversarial: Auto-Registro no VoiceCast Mantendo Identidade 1:1
# ==============================================================================

class TestVoiceCastAutoRegistrationAdversarial:
    def test_voicecast_auto_registration_1_to_1_integrity(self) -> None:
        """
        Adversarial: Personagem inexistente 'DRUIDA_ANCESTRAL' gerado pela primeira vez:
        - É registrado automaticamente em project.voice_cast com voz default válida.
        - Possui parâmetros acústicos default válidos (spatial_preset, pan=0.0, gain_db=0.0, fx_chain=[]).
        - Chamadas com variações de caixa ('druida_ancestral', 'Druida_Ancestral') NÃO criam chaves duplicadas.
        """
        state.open_project("demo")
        novel_spk = "DRUIDA_ANCESTRAL"
        assert novel_spk not in state.project.voice_cast

        scene = state.project.acts[0].scenes[0]
        line = scene.lines[0]

        # 1ª chamada: auto-registro
        resp = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": line.id, "speaker": novel_spk, "force_new_take": False, "auto_play": False},
        )
        assert resp.status_code == 200
        assert novel_spk in state.project.voice_cast

        member: VoiceCastMember = state.project.voice_cast[novel_spk]
        assert member.speaker == novel_spk
        assert member.voice_id is not None and len(member.voice_id) > 0
        assert member.voice_name is not None and len(member.voice_name) > 0
        assert member.pan == 0.0
        assert member.gain_db == 0.0
        assert member.fx_chain == []
        assert member.spatial_preset in (SpatialPreset.CENTER_CLOSE, "CENTER_CLOSE")

        initial_cast_count = len(state.project.voice_cast)

        # Chamadas subsequentes com variações de caixa
        for variation in ["druida_ancestral", "Druida_Ancestral", "  DRUIDA_ANCESTRAL  "]:
            r = client.post(
                "/api/elevenlabs/generate-line",
                json={"line_id": line.id, "speaker": variation, "force_new_take": False, "auto_play": False},
            )
            assert r.status_code == 200
            assert r.json()["speaker"] == novel_spk

        # NENHUMA entrada duplicada criada no elenco
        matching_keys = [k for k in state.project.voice_cast if k.upper() == novel_spk]
        assert len(matching_keys) == 1
        assert len(state.project.voice_cast) == initial_cast_count

    def test_voicecast_batch_multi_speaker_auto_registration(self) -> None:
        """
        Adversarial: Fala com múltiplos personagens novos simultâneos ('ALQUIMISTA, FADA, GOLEM'):
        - Nenhum existe previamente no voice_cast.
        - Geração para cada um auto-registra 3 membros distintos sem colisões.
        - Cada faixa recebe o voice_id e speaker correspondentes.
        - len(voice_tracks) cresce até 3 e nunca excede 3.
        """
        state.open_project("demo")
        new_speakers = ["ALQUIMISTA", "FADA", "GOLEM"]
        for s in new_speakers:
            state.project.voice_cast.pop(s, None)

        scene = state.project.acts[0].scenes[0]
        line = scene.lines[2]
        line.speaker = "ALQUIMISTA, FADA, GOLEM"
        line.speakers = new_speakers
        line.voice_tracks.clear()

        for idx, spk in enumerate(new_speakers, start=1):
            r = client.post(
                "/api/elevenlabs/generate-line",
                json={"line_id": line.id, "speaker": spk, "force_new_take": False, "auto_play": False},
            )
            assert r.status_code == 200
            assert r.json()["speaker"] == spk
            assert spk in state.project.voice_cast
            assert len(line.voice_tracks) == idx
            assert len(line.voice_tracks) <= len(line.speakers)

        speakers_in_tracks = [t.speaker for t in line.voice_tracks]
        assert speakers_in_tracks == new_speakers

    def test_voicecast_voice_update_reflects_in_subsequent_takes(self) -> None:
        """
        Adversarial: Altera a voz do personagem auto-registrado no elenco.
        Verifica que futuras gerações (G e Shift+G) usam a nova voz atualizada
        mantendo a identidade 1:1 do personagem.
        """
        state.open_project("demo")
        speaker = "ARQUEIRO_EXPLORADOR"
        scene = state.project.acts[0].scenes[0]
        line = scene.lines[0]
        line.speakers = [speaker]
        line.speaker = speaker
        line.voice_tracks.clear()

        # 1. Geração inicial -> auto-registra com voz default (George)
        r1 = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": line.id, "speaker": speaker, "force_new_take": False, "auto_play": False},
        )
        assert r1.status_code == 200
        assert speaker in state.project.voice_cast
        orig_voice_id = state.project.voice_cast[speaker].voice_id

        # 2. Altera a voz do personagem no voice_cast para Callum (Taverneiro)
        new_voice_id = "N2lVS1w4EtoT3dr4eOWO"
        new_voice_name = "Callum (Taverneiro Grave e Rústico)"
        state.project.voice_cast[speaker].voice_id = new_voice_id
        state.project.voice_cast[speaker].voice_name = new_voice_name

        # 3. Retake com Shift+G (force_new_take=True)
        time.sleep(0.015)
        r2 = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": line.id, "force_new_take": True, "auto_play": False},
        )
        assert r2.status_code == 200
        assert r2.json()["voice_id"] == new_voice_id

        # A faixa atual reflete a nova voz
        track = line.voice_tracks[0]
        assert track.voice_id == new_voice_id
        assert track.voice_name == new_voice_name
        assert "Callum" in track.label
        assert state.project.voice_cast[speaker].speaker == speaker
