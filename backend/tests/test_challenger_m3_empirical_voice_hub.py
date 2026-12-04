from __future__ import annotations

import base64
import json
import unicodedata
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch
import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient
import httpx

from backend.main import BASE_DIR, app, state
from backend.models.project import DialogueLine, ProjectModel, VoiceTrack
from backend.services.agent_telemetry import (
    AgentTelemetryService,
    mask_api_key_str,
    sanitize_secrets_in_data,
)

client = TestClient(app)
PROJECTS_DIR = BASE_DIR / "projects"
PREVIEWS_DIR = BASE_DIR / "assets" / "elevenlabs_previews"
ALLOWED_PROJECTS = {
    "conto-do-vento.echo.json",
    "epopeia-das-sombras-final.echo.json",
    "a-ultima-frequencia-da-floresta.echo.json",
    "o-cuidado-coletivo.echo.json",
    "testando-voz.echo.json",
    "zine-trabalho.echo.json",
}


class TestChallengerM3EmpiricalVoiceHub:
    """
    Suíte Adversarial Empírica e Teste de Estresse para Voice Design e Shared Voice Library:
    - Casos limites e inputs hostis em Voice Design (prompts vazios, caracteres estranhos, injeções, API failures).
    - Casos limites e inputs hostis em Shared Voices (Unicode NFKD/NFC/NFD, diacríticos, filtros compostos, paginação extrema).
    - Prevenção de colisão e isolamento de trilhas em append_voice_layer.
    - Robustez de comandos naturais com e sem acentos.
    - Segurança de chaves em telemetria (sk-, sk_, xi-, xi_ em minúsculas e maiúsculas).
    - Integridade de Undo/Redo e Higiene de Disco Estrita.
    """

    @pytest.fixture(autouse=True)
    def clean_environment(self) -> None:
        """Garante isolamento hermético offline e higiene de disco antes e após cada teste."""
        orig_api_key = state.elevenlabs._api_key
        state.elevenlabs._api_key = ""  # Modo offline hermético
        client.post("/api/projects/open", json={"filename": "demo"})
        yield
        state.elevenlabs._api_key = orig_api_key
        client.post("/api/projects/open", json={"filename": "demo"})
        # Limpeza rigorosa de projetos de teste
        if PROJECTS_DIR.exists():
            for p in PROJECTS_DIR.glob("*.echo.json"):
                if p.name not in ALLOWED_PROJECTS:
                    try:
                        p.unlink(missing_ok=True)
                    except OSError:
                        pass
        # Limpeza de previews criados em testes
        if PREVIEWS_DIR.exists():
            for f in PREVIEWS_DIR.glob("*adv_test*"):
                try:
                    f.unlink(missing_ok=True)
                except OSError:
                    pass
            for f in PREVIEWS_DIR.glob("design_des_preview_*"):
                try:
                    f.unlink(missing_ok=True)
                except OSError:
                    pass
            for f in PREVIEWS_DIR.glob("cdn_preview_adv_*"):
                try:
                    f.unlink(missing_ok=True)
                except OSError:
                    pass
            for f in PREVIEWS_DIR.glob("offline_preview_adv_*"):
                try:
                    f.unlink(missing_ok=True)
                except OSError:
                    pass
            for f in PREVIEWS_DIR.glob("offline_preview_comm_adv_*"):
                try:
                    f.unlink(missing_ok=True)
                except OSError:
                    pass

    # =========================================================================
    # 1. Voice Design — Inputs Hostis, Edge Cases e Resiliência
    # =========================================================================

    @pytest.mark.parametrize("hostile_prompt", [
        "",
        "   ",
        "\t\n\r  \t",
        None,
    ])
    def test_voice_design_empty_and_whitespace_prompts(self, hostile_prompt: Any) -> None:
        """Prompts vazios ou contendo apenas espaços/tabs/newlines devem falhar graciosamente com ok=False."""
        res = state.elevenlabs.generate_voice_design_previews(state.project, prompt=hostile_prompt)
        assert res["ok"] is False
        assert len(res["previews"]) == 0
        assert "não pode estar vazio" in res["spoken"]

    def test_voice_design_extreme_and_malicious_prompts(self) -> None:
        """Prompts com HTML, caracteres de escape, injeção de script e tamanho massivo não quebram o gerador."""
        malicious_prompt = "<script>alert('xss');</script> && ' OR 1=1 -- \\x00 🧙‍♂️🐉 " + ("Voz Épica Cavernosa " * 50)
        res = state.elevenlabs.generate_voice_design_previews(
            state.project,
            prompt=malicious_prompt,
            gender="masculino",
            age="ancião",
            accent="nórdico",
        )
        assert res["ok"] is True
        assert len(res["previews"]) == 3
        for p in res["previews"]:
            assert p["generated_voice_id"].startswith("des_preview_")
            assert p["duration_secs"] > 0
            wav_path = state.elevenlabs.preview_cache_dir / f"design_{p['generated_voice_id']}.wav"
            assert wav_path.exists()

    def test_voice_design_sample_text_fallback_without_selected_line(self) -> None:
        """Sem linha selecionada no projeto, o gerador deve injetar frase de amostra padrão sem falhar."""
        orig_sel = state.project.selected_line_id
        try:
            state.project.selected_line_id = ""
            res = state.elevenlabs.generate_voice_design_previews(
                state.project,
                prompt="Narrador solene de ficção científica",
            )
            assert res["ok"] is True
            assert len(res["previews"]) == 3
            assert len(res["text"].strip()) >= 20
            valid_previews = 0
            for p in res["previews"]:
                wav_path = state.elevenlabs.preview_cache_dir / f"design_{p['generated_voice_id']}.wav"
                if wav_path.exists():
                    audio, _sr = sf.read(str(wav_path), dtype="float32")
                    assert audio.size > 0
                    assert np.isfinite(audio).all()
                    assert float(np.max(np.abs(audio))) > 0.0
                    valid_previews += 1
            assert valid_previews >= 1
        finally:
            state.project.selected_line_id = orig_sel

    def test_voice_design_live_api_failure_fallbacks(self) -> None:
        """Quando a API remota falha (HTTP 500, timeout, payload vazio), o backend cai graciosamente no fallback offline."""
        state.elevenlabs._api_key = "sk_mock_live_key_12345"
        with patch("httpx.Client.post") as mock_post:
            # Cenário 1: HTTP 500 Internal Server Error
            mock_post.return_value = MagicMock(status_code=500, text="Internal Server Error")
            res_500 = state.elevenlabs.generate_voice_design_previews(
                state.project,
                prompt="Monstro do pântano",
            )
            assert res_500["ok"] is True
            assert res_500["is_live"] is False
            assert len(res_500["previews"]) == 3

            # Cenário 2: Exceção de rede (Timeout)
            mock_post.side_effect = httpx.ConnectTimeout("Network unreachable")
            res_timeout = state.elevenlabs.generate_voice_design_previews(
                state.project,
                prompt="Criatura sombria",
            )
            assert res_timeout["ok"] is True
            assert res_timeout["is_live"] is False
            assert len(res_timeout["previews"]) == 3

            # Cenário 3: Resposta 200 com lista de previews vazia
            mock_post.side_effect = None
            mock_post.return_value = MagicMock(status_code=200, json=lambda: {"previews": []})
            res_empty_live = state.elevenlabs.generate_voice_design_previews(
                state.project,
                prompt="Voz sem previews retornados",
            )
            assert res_empty_live["ok"] is True
            assert len(res_empty_live["previews"]) == 3

    def test_voice_design_preview_playback_safety_and_zero_cost(self) -> None:
        """Reprodução de amostras geradas garante 0 créditos cobrados e trata IDs inexistentes sem crash."""
        # Amostra com ID aleatório não existente deve auto-gerar take local e tocar
        unknown_id = "des_adv_test_unknown_9999"
        res = state.elevenlabs.preview_voice_design_sample(state.project, generated_voice_id=unknown_id)
        assert res["ok"] is True
        assert res["credits_charged"] == 0.0
        assert "0 créditos" in res["spoken"]
        # Verifica se o arquivo foi criado com segurança
        wav_path = state.elevenlabs.preview_cache_dir / f"design_{unknown_id}.wav"
        assert wav_path.exists()
        wav_path.unlink(missing_ok=True)

    def test_voice_design_save_validation_and_quota_error(self) -> None:
        """Validação de nome e tratamento de limite de vozes atingido."""
        # 1. Nome vazio
        res_empty = state.elevenlabs.create_designed_voice(state.project, "des_123", "")
        assert res_empty["ok"] is False
        assert "não pode estar vazio" in res_empty["spoken"]

        # 2. Limite de vozes da conta atingido (HTTP 400 voice_limit_reached)
        state.elevenlabs._api_key = "sk_mock_live_key_12345"
        with patch("httpx.Client.post") as mock_post:
            mock_post.return_value = MagicMock(
                status_code=400,
                text='{"detail":{"status":"voice_limit_reached","message":"Voice limit reached"}}',
            )
            res_limit = state.elevenlabs.create_designed_voice(
                state.project,
                generated_voice_id="des_sample_1",
                voice_name="Voz Excedente",
            )
            assert res_limit["ok"] is False
            assert "Limite de vozes" in res_limit["spoken"]
            assert res_limit.get("error") == "voice_limit_reached"

    # =========================================================================
    # 2. Shared Voice Library — Unicode NFKD, Diacríticos, Filtros e Paginação
    # =========================================================================

    def test_community_search_nfkd_nfc_nfd_equivalence(self) -> None:
        """Busca na biblioteca deve encontrar vozes independentemente de decomposição Unicode ou acentuação."""
        # Malakor tem "Vilão" e "sombria" na descrição
        queries = [
            "vilao",                                     # sem acento minúsculo
            "VILAO",                                     # sem acento maiúsculo
            "vilão",                                     # pré-composto NFC
            "VILÃO",                                     # pré-composto NFC maiúsculo
            unicodedata.normalize("NFD", "vilão"),       # decomposto NFD
            unicodedata.normalize("NFD", "VILÃO"),       # decomposto NFD maiúsculo
            "  vilão  ",                                 # espaços extras
        ]
        for q in queries:
            res = state.elevenlabs.search_community_voices(state.project, search=q)
            assert res["ok"] is True
            assert res["total_count"] >= 1, f"Falha na busca para query: {repr(q)}"
            found_malakor = any("Malakor" in v["name"] for v in res["items"])
            assert found_malakor, f"Malakor não encontrado para query: {repr(q)}"

    def test_community_facet_filters_combinations_and_empty_matches(self) -> None:
        """Filtros facetados combinados devem filtrar com precisão e lidar com 0 matches graciosamente."""
        # Filtro com valor inexistente
        res_alien = state.elevenlabs.search_community_voices(state.project, gender="extraterrestre")
        assert res_alien["ok"] is True
        assert res_alien["total_count"] == 0
        assert len(res_alien["items"]) == 0
        assert res_alien["has_more"] is False

        # Filtro case-insensitive
        res_old = state.elevenlabs.search_community_voices(state.project, age="OLD")
        res_old_lower = state.elevenlabs.search_community_voices(state.project, age="old")
        assert res_old["total_count"] >= 1
        assert res_old["total_count"] == res_old_lower["total_count"]

    def test_community_pagination_stress_and_bounds(self) -> None:
        """Paginação extrema (página negativa, página gigante, page_size=1) deve ser resiliente."""
        # 1. page_size = 1: iterar todas as páginas e coletar todos os IDs sem duplicidade
        total_items = []
        page = 0
        has_more = True
        while has_more and page < 20:
            res = state.elevenlabs.search_community_voices(state.project, page=page, page_size=1)
            assert res["ok"] is True
            if res["items"]:
                total_items.append(res["items"][0]["voice_id"])
            has_more = res["has_more"]
            page += 1

        assert len(total_items) == len(set(total_items)), "IDs de vozes duplicados entre páginas"
        assert len(total_items) >= 5, "Menos vozes coletadas do que o esperado no catálogo"

        # 2. Página muito além do total
        res_out = state.elevenlabs.search_community_voices(state.project, page=9999, page_size=10)
        assert res_out["ok"] is True
        assert len(res_out["items"]) == 0
        assert res_out["has_more"] is False

    def test_community_preview_cdn_failure_fallback_and_zero_cost(self) -> None:
        """Falha de download da CDN deve acionar síntese local offline transparente a 0 créditos."""
        bad_url = "https://cdn.invalid-elevenlabs-domain.fake/sample.mp3"
        res = state.elevenlabs.preview_community_voice(
            state.project,
            voice_id="comm_adv_fail_1",
            preview_url=bad_url,
            voice_name="Voz Falha CDN",
        )
        assert res["ok"] is True
        assert res["credits_charged"] == 0.0
        assert "0 créditos" in res["spoken"]

    # =========================================================================
    # 3. Track Isolation & Prevenção de Colisão em append_voice_layer
    # =========================================================================

    def test_append_voice_layer_isolation_and_no_collision(self) -> None:
        """Adição sucessiva de camadas na mesma fala deve isolar IDs, labels e speakers sem colisão."""
        act = state.project.acts[0]
        scene = act.scenes[0]
        line = scene.lines[0]
        orig_track_count = len(line.voice_tracks)
        orig_speakers = list(line.speakers)

        # Adiciona Camada 1
        res1 = state.elevenlabs.append_voice_layer(
            project=state.project,
            line_id=line.id,
            voice_id="comm_adv_v1",
            voice_name="Eldrin Guardião",
            speaker=None,  # Nenhum speaker especificado explicitamente
        )
        assert res1["ok"] is True
        assert len(line.voice_tracks) == orig_track_count + 1
        t1 = line.voice_tracks[-1]
        assert t1.id.startswith("track-")
        assert t1.speaker != ""

        # Adiciona Camada 2 na mesma fala
        res2 = state.elevenlabs.append_voice_layer(
            project=state.project,
            line_id=line.id,
            voice_id="comm_adv_v2",
            voice_name="Valeria Feiticeira",
            speaker=None,
        )
        assert res2["ok"] is True
        assert len(line.voice_tracks) == orig_track_count + 2
        t2 = line.voice_tracks[-1]
        assert t2.id.startswith("track-")
        assert t2.id != t1.id, "Colisão de IDs de trilha detectada!"

        # Verifica se todos os IDs de trilhas na fala são estritamente únicos
        track_ids = [t.id for t in line.voice_tracks]
        assert len(track_ids) == len(set(track_ids)), "Trilhas com IDs duplicados na fala!"

        # Verifica se line.speakers registrou as camadas
        assert len(line.speakers) >= 2
        assert any("Eldrin" in s for s in line.speakers)
        assert any("Valeria" in s for s in line.speakers)

    def test_append_voice_layer_nonexistent_line(self) -> None:
        """Adicionar camada a fala inexistente retorna ok=False sem crash."""
        res = state.elevenlabs.append_voice_layer(
            project=state.project,
            line_id="line-inexistente-9999",
            voice_id="voice-1",
            voice_name="Voz Teste",
        )
        assert res["ok"] is False
        assert "não encontrada" in res["spoken"]

    # =========================================================================
    # 4. Comandos Naturais — Robustez de Sintaxe, Acentos e Fallbacks
    # =========================================================================

    def test_natural_commands_syntax_and_accents_stress(self) -> None:
        """Comandos naturais via /api/command devem tratar variações de maiúsculas/minúsculas e acentos."""
        # 1. /criar voz com acentos e maiúsculas
        r1 = client.post("/api/command", json={"command": "/críar vóz Voz épica de trailer de cinema"})
        assert r1.status_code == 200
        res1 = r1.json()
        assert res1["action"] == "VOICE_DESIGN_GENERATED"
        assert res1["ok"] is True
        assert len(res1["previews"]) == 3

        # 2. /criar voz sozinho com espaços no final
        r2 = client.post("/api/command", json={"command": "/criar voz    "})
        assert r2.status_code == 200
        res2 = r2.json()
        assert res2["action"] == "VOICE_DESIGN_HELP"
        assert res2["ok"] is False

        # 3. /comunidade com acento
        r3 = client.post("/api/command", json={"command": "/comunidade vilão"})
        assert r3.status_code == 200
        res3 = r3.json()
        assert res3["action"] == "COMMUNITY_VOICES_SEARCHED"
        assert res3["ok"] is True
        assert "Malakor" in res3["spoken"]

        # 4. /buscar vozes
        r4 = client.post("/api/command", json={"command": "/buscar vozes narrador"})
        assert r4.status_code == 200
        res4 = r4.json()
        assert res4["action"] == "VOICE_CATALOG_FILTER"
        assert res4["ok"] is True

        # 5. /adicionar voz comunidade
        r5 = client.post("/api/command", json={"command": "/adicionar voz comunidade Eldora"})
        assert r5.status_code == 200
        res5 = r5.json()
        assert res5["action"] == "COMMUNITY_VOICE_ADDED"
        assert res5["ok"] is True
        assert "Eldora" in res5["spoken"]

    # =========================================================================
    # 5. Segurança & Mascaramento Estrito de Chaves de API
    # =========================================================================

    @pytest.mark.parametrize("secret_key", [
        "sk-1234567890abcdef",
        "sk_1234567890abcdef",
        "SK-1234567890ABCDEF",
        "SK_1234567890ABCDEF",
        "xi-1234567890abcdef",
        "xi_1234567890abcdef",
        "XI-1234567890ABCDEF",
        "XI_1234567890ABCDEF",
        "sk-proj-9876543210zyxwv",
    ])
    def test_strict_api_key_masking_variants(self, secret_key: str) -> None:
        """Todas as variações de prefixo de chaves (sk-, sk_, xi-, xi_) e casings devem ser mascaradas."""
        raw_text = f"Erro na requisição com authorization bearer {secret_key} ao conectar."
        masked = mask_api_key_str(raw_text)
        secret_core = "9876543210" if "9876543210" in secret_key else "1234567890"
        assert secret_key not in masked, f"Vazamento da chave secreta {secret_key} no texto!"
        assert secret_core not in masked, f"Vazamento do miolo secreto {secret_core} no texto!"
        assert "..." in masked or "[MASKED" in masked

        raw_dict = {
            "api_key": secret_key,
            "nested": {"token": f"prefix_{secret_key}"},
            "list": [secret_key, "normal_value"],
        }
        sanitized = sanitize_secrets_in_data(raw_dict)
        sanitized_str = json.dumps(sanitized)
        assert secret_key not in sanitized_str, f"Vazamento da chave {secret_key} na estrutura de dados!"
        assert secret_core not in sanitized_str, f"Vazamento do miolo secreto {secret_core} na estrutura sanitizada!"

    # =========================================================================
    # 6. Integridade de Undo/Redo Multi-Nível
    # =========================================================================

    def test_undo_redo_on_voice_design_save_and_community_add(self) -> None:
        """Operações de salvar voz desenhada e adicionar voz da comunidade suportam Ctrl+Z."""
        prev_corvo = state.project.voice_cast.get("CORVO")
        prev_corvo_vid = prev_corvo.voice_id if prev_corvo is not None else None

        # 1. Salvar voz desenhada via API com Undo
        r1 = client.post("/api/elevenlabs/voice-design/save", json={
            "generated_voice_id": "des_adv_undo_1",
            "voice_name": "Voz Efêmera",
            "target_speaker": "CORVO",
        })
        assert r1.status_code == 200
        assert state.project.voice_cast.get("CORVO") is not None
        saved_vid = state.project.voice_cast["CORVO"].voice_id
        assert saved_vid != prev_corvo_vid

        # Desfazer (Undo)
        r_undo = client.post("/api/project/undo")
        assert r_undo.status_code == 200
        corvo_cast = state.project.voice_cast.get("CORVO")
        if prev_corvo_vid is None:
            assert corvo_cast is None
        else:
            assert corvo_cast is not None
            assert corvo_cast.voice_id == prev_corvo_vid

        # Refazer (Redo)
        r_redo = client.post("/api/project/redo")
        assert r_redo.status_code == 200
        corvo_after_redo = state.project.voice_cast.get("CORVO")
        assert corvo_after_redo is not None
        assert corvo_after_redo.voice_id == saved_vid

    # =========================================================================
    # 7. Higiene de Disco Estrita
    # =========================================================================

    def test_disk_hygiene_strictly_maintained(self) -> None:
        """Garante que o banco SQLite contém estritamente os projetos canônicos e last_project aponta para o último projeto editado."""
        from backend.tests.conftest import CANONICAL_PROJECTS
        project_files = {f"{r['slug']}.echo.json" for r in state.project_service.project_repo.list_projects_metadata()}
        assert project_files <= CANONICAL_PROJECTS, f"Projetos não canônicos no SQLite: {project_files - CANONICAL_PROJECTS}"

        last_data = state.project_service.load_last_project_pointer()
        assert last_data is not None
        assert last_data.get("project_id") != "proj-echosphere-demo"
        assert isinstance(last_data.get("project_file"), str) and last_data["project_file"].startswith("projects/")
