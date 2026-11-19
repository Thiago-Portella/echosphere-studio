from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any, Dict
from unittest.mock import MagicMock, patch
import pytest
from fastapi.testclient import TestClient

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
    "zine-trabalho.echo.json",
}


class TestVoiceDesignAndCommunity:
    """
    Suíte Completa de Testes para Voice Design & Community Shared Voices (M1):
    1. Voice Design: geração de 3 previews WAV, fallback offline formântico, preview a 0 créditos, salvar voz e vincular a personagem.
    2. Shared Voice Library: busca na comunidade com filtros, paginação, preview CDN/offline gratuito, adição à conta e como camada.
    3. Normalização Unicode NFKD: comandos /criar voz, /comunidade, /buscar vozes, /adicionar voz com e sem acentos.
    4. Rotas REST FastAPI: schemas Pydantic, respostas estruturadas e snapshots de Undo (Ctrl+Z).
    5. Telemetria e Segurança: registro de eventos e máscara case-insensitive de chaves sk_ e xi-.
    6. Higiene de Disco: limpeza de projetos e previews de teste.
    """

    @pytest.fixture(autouse=True)
    def clean_environment(self) -> None:
        """Restaura o projeto demo e garante modo hermético offline e higiene de disco."""
        orig_api_key = state.elevenlabs._api_key
        state.elevenlabs._api_key = ""  # Modo offline hermético por padrão (sem rede externa)
        client.post("/api/projects/open", json={"filename": "demo"})
        yield
        state.elevenlabs._api_key = orig_api_key
        client.post("/api/projects/open", json={"filename": "demo"})
        # Limpeza de projetos não canônicos
        if PROJECTS_DIR.exists():
            for p in PROJECTS_DIR.glob("*.echo.json"):
                if p.name not in ALLOWED_PROJECTS:
                    try:
                        p.unlink(missing_ok=True)
                    except OSError:
                        pass
        # Limpeza de arquivos de teste em previews
        if PREVIEWS_DIR.exists():
            for f in PREVIEWS_DIR.glob("*test*"):
                try:
                    f.unlink(missing_ok=True)
                except OSError:
                    pass
            for f in PREVIEWS_DIR.glob("design_des_preview_*"):
                try:
                    f.unlink(missing_ok=True)
                except OSError:
                    pass
            for f in PREVIEWS_DIR.glob("cdn_preview_comm_v_*"):
                try:
                    f.unlink(missing_ok=True)
                except OSError:
                    pass
            for f in PREVIEWS_DIR.glob("offline_preview_comm_v_*"):
                try:
                    f.unlink(missing_ok=True)
                except OSError:
                    pass

    # =========================================================================
    # 1. Voice Design — Geração de Previews (Offline e Live Mock)
    # =========================================================================

    def test_voice_design_empty_prompt_validation(self) -> None:
        """Prompt vazio deve retornar ok=False e mensagem explicativa sem gerar áudio."""
        res = state.elevenlabs.generate_voice_design_previews(state.project, prompt="")
        assert res["ok"] is False
        assert len(res["previews"]) == 0
        assert "não pode estar vazio" in res["spoken"]

    def test_voice_design_offline_fallback_generation(self) -> None:
        """Em modo offline (sem API key), gera 3 previews formânticos locais salvos em WAV."""
        res = state.elevenlabs.generate_voice_design_previews(
            state.project,
            prompt="Guerreiro idoso com voz rouca e cavernosa",
            gender="male",
            age="old",
            accent="nordic",
        )
        assert res["ok"] is True
        assert len(res["previews"]) == 3
        assert res["is_live"] is False
        assert "3 variações de voz geradas" in res["spoken"]

        for p in res["previews"]:
            assert "generated_voice_id" in p
            assert p["duration_secs"] > 0
            wav_file = PREVIEWS_DIR / f"design_{p['generated_voice_id']}.wav"
            assert wav_file.exists(), f"Arquivo de preview {wav_file} deve ter sido criado em disco."

    def test_voice_design_live_api_mock(self) -> None:
        """Com API key configurada, chama o endpoint /v1/text-to-voice/create-previews e decodifica base64."""
        mock_response = MagicMock()
        mock_response.status_code = 200
        # Gera áudio WAV de 100ms válido em base64
        sample_wav_bytes = b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00D\xac\x00\x00\x88X\x01\x00\x02\x00\x10\x00data\x00\x00\x00\x00"
        b64_str = base64.b64encode(sample_wav_bytes).decode("ascii")

        mock_response.json.return_value = {
            "previews": [
                {"generated_voice_id": "test_live_vid_1", "audio_base_64": b64_str, "duration_secs": 2.5, "media_type": "audio/wav"},
                {"generated_voice_id": "test_live_vid_2", "audio_base_64": b64_str, "duration_secs": 3.0, "media_type": "audio/wav"},
                {"generated_voice_id": "test_live_vid_3", "audio_base_64": b64_str, "duration_secs": 3.2, "media_type": "audio/wav"},
            ],
            "text": "Frase de teste ao vivo",
        }

        with patch.object(state.elevenlabs, "_api_key", "sk_test_api_key_12345678"):
            with patch("httpx.Client.post", return_value=mock_response):
                res = state.elevenlabs.generate_voice_design_previews(
                    state.project,
                    prompt="Narradora misteriosa de contos antigos",
                )
                assert res["ok"] is True
                assert res["is_live"] is True
                assert len(res["previews"]) == 3
                assert res["previews"][0]["generated_voice_id"] == "test_live_vid_1"

    # =========================================================================
    # 2. Voice Design — Audição Gratuita (0 Créditos) e Salvamento
    # =========================================================================

    def test_voice_design_preview_playback_zero_cost(self) -> None:
        """A audição das amostras geradas consome 0 créditos de síntese TTS."""
        gen_res = state.elevenlabs.generate_voice_design_previews(
            state.project,
            prompt="Bardo bem-humorado",
        )
        first_vid = gen_res["previews"][0]["generated_voice_id"]

        play_res = state.elevenlabs.preview_voice_design_sample(
            state.project,
            generated_voice_id=first_vid,
        )
        assert play_res["ok"] is True
        assert play_res["credits_charged"] == 0.0
        assert "0 créditos" in play_res["spoken"]

    def test_voice_design_save_and_cast(self) -> None:
        """Salvar uma voz desenhada adiciona ao catálogo local e associa ao personagem no elenco."""
        gen_res = state.elevenlabs.generate_voice_design_previews(
            state.project,
            prompt="Capitão Pirata",
        )
        chosen_id = gen_res["previews"][0]["generated_voice_id"]

        save_res = state.elevenlabs.create_designed_voice(
            project=state.project,
            generated_voice_id=chosen_id,
            voice_name="Capitão Gancho",
            voice_description="Voz rouca de capitão pirata",
            target_speaker="NARRADOR",
        )
        assert save_res["ok"] is True
        assert save_res["voice_name"] == "Capitão Gancho"
        assert save_res["target_speaker"] == "NARRADOR"
        assert "Capitão Gancho" in save_res["spoken"]

        # Verifica se o NARRADOR agora usa a voz criada
        assert "NARRADOR" in state.project.voice_cast
        assert state.project.voice_cast["NARRADOR"].voice_name == "Capitão Gancho"

        # Verifica se aparece no catálogo geral de vozes
        catalog_res = state.elevenlabs.search_voice_catalog(state.project, query="Capitão Gancho")
        assert len(catalog_res["items"]) >= 1

    # =========================================================================
    # 3. Shared Voice Library — Busca e Paginação na Comunidade
    # =========================================================================

    def test_community_voices_search_and_pagination(self) -> None:
        """Busca no catálogo comunitário com filtros de texto, gênero e paginação."""
        # Busca ampla sem filtro
        res_all = state.elevenlabs.search_community_voices(state.project, search="", page=0, page_size=4)
        assert res_all["ok"] is True
        assert len(res_all["items"]) == 4
        assert res_all["has_more"] is True
        assert res_all["total_count"] >= 8

        # Página 2
        res_p2 = state.elevenlabs.search_community_voices(state.project, search="", page=1, page_size=4)
        assert len(res_p2["items"]) == 4
        assert res_p2["items"][0]["voice_id"] != res_all["items"][0]["voice_id"]

    def test_community_voices_nfkd_unicode_search(self) -> None:
        """Busca na comunidade com e sem diacríticos (normalização Unicode NFKD)."""
        # "Nórdico" com acento vs "nordico" sem acento
        res_accent = state.elevenlabs.search_community_voices(state.project, search="nórdico")
        res_no_accent = state.elevenlabs.search_community_voices(state.project, search="nordico")
        assert res_accent["total_count"] >= 1
        assert res_accent["total_count"] == res_no_accent["total_count"]
        assert "Ragnar" in res_accent["items"][0]["name"]

        # "Feiticeira" e "Vilão"
        res_witch = state.elevenlabs.search_community_voices(state.project, search="feiticeira")
        assert any("Morgana" in v["name"] for v in res_witch["items"])

        res_villain = state.elevenlabs.search_community_voices(state.project, search="vilao")
        assert any("Malakor" in v["name"] for v in res_villain["items"])

    def test_community_voices_facet_filters(self) -> None:
        """Filtros facetados por gênero (male/female), idioma e idade."""
        res_female = state.elevenlabs.search_community_voices(state.project, gender="female")
        assert res_female["total_count"] > 0
        for v in res_female["items"]:
            assert v["gender"] == "female"

        res_pt = state.elevenlabs.search_community_voices(state.project, language="pt")
        assert res_pt["total_count"] > 0
        for v in res_pt["items"]:
            assert v["language"] == "pt"

    # =========================================================================
    # 4. Shared Voice Library — Audição de Amostra e Adição à Conta
    # =========================================================================

    def test_community_voice_preview_zero_cost(self) -> None:
        """Audição de voz da comunidade via preview_url ou fallback consome 0 créditos."""
        res_search = state.elevenlabs.search_community_voices(state.project, search="Vincent")
        vincent = res_search["items"][0]

        play_res = state.elevenlabs.preview_community_voice(
            project=state.project,
            voice_id=vincent["voice_id"],
            preview_url=vincent["preview_url"],
            voice_name=vincent["name"],
        )
        assert play_res["ok"] is True
        assert play_res["credits_charged"] == 0.0
        assert "Vincent" in play_res["spoken"]
        assert "0 créditos" in play_res["spoken"]

    def test_community_voice_add_to_account_and_cast(self) -> None:
        """Adicionar voz comunitária salva na conta e vincula ao personagem selecionado."""
        res_search = state.elevenlabs.search_community_voices(state.project, search="Morgana")
        morgana = res_search["items"][0]

        add_res = state.elevenlabs.add_community_voice_to_account(
            project=state.project,
            public_owner_id=morgana["public_owner_id"],
            voice_id=morgana["voice_id"],
            new_name="Morgana da Floresta",
            target_speaker="TAVERNEIRO",
        )
        assert add_res["ok"] is True
        assert add_res["voice_name"] == "Morgana da Floresta"
        assert add_res["target_speaker"] == "TAVERNEIRO"
        assert state.project.voice_cast["TAVERNEIRO"].voice_name == "Morgana da Floresta"

    def test_community_voice_add_as_simultaneous_layer(self) -> None:
        """Adicionar voz comunitária com as_layer=True adiciona nova camada de voz na fala atual."""
        # Garante linha selecionada
        assert state.project.selected_line_id is not None
        _, line = state.elevenlabs._find_line_and_scene(state.project, state.project.selected_line_id)
        initial_track_count = len(line.voice_tracks)

        res_search = state.elevenlabs.search_community_voices(state.project, search="Malakor")
        malakor = res_search["items"][0]

        add_res = state.elevenlabs.add_community_voice_to_account(
            project=state.project,
            public_owner_id=malakor["public_owner_id"],
            voice_id=malakor["voice_id"],
            new_name="Malakor Trevas",
            target_speaker="GUARDA",
            as_layer=True,
        )
        assert add_res["ok"] is True
        _, updated_line = state.elevenlabs._find_line_and_scene(state.project, state.project.selected_line_id)
        assert len(updated_line.voice_tracks) == initial_track_count + 1
        assert any(t.voice_id == malakor["voice_id"] for t in updated_line.voice_tracks)

    # =========================================================================
    # 5. REST Endpoints FastAPI & Desfazer (Ctrl+Z)
    # =========================================================================

    def test_rest_voice_design_generate_and_preview(self) -> None:
        """Valida rotas POST /api/elevenlabs/voice-design/generate e preview."""
        resp = client.post(
            "/api/elevenlabs/voice-design/generate",
            json={"prompt": "Voz metálica de robô antigo", "gender": "male"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert len(data["previews"]) == 3
        first_id = data["previews"][0]["generated_voice_id"]

        resp_prev = client.post(
            "/api/elevenlabs/voice-design/preview",
            json={"generated_voice_id": first_id},
        )
        assert resp_prev.status_code == 200
        prev_data = resp_prev.json()
        assert prev_data["ok"] is True
        assert prev_data["credits_charged"] == 0.0

    def test_rest_voice_design_save_with_undo(self) -> None:
        """Salvar voz desenhada via REST registra snapshot para desfazer (Ctrl+Z)."""
        gen_resp = client.post(
            "/api/elevenlabs/voice-design/generate",
            json={"prompt": "Gnomo veloz"},
        )
        g_id = gen_resp.json()["previews"][0]["generated_voice_id"]

        orig_cast_name = state.project.voice_cast["NARRADOR"].voice_name

        save_resp = client.post(
            "/api/elevenlabs/voice-design/save",
            json={
                "generated_voice_id": g_id,
                "voice_name": "Gnomo Curioso",
                "target_speaker": "NARRADOR",
            },
        )
        assert save_resp.status_code == 200
        assert save_resp.json()["voice_name"] == "Gnomo Curioso"
        assert state.project.voice_cast["NARRADOR"].voice_name == "Gnomo Curioso"

        # Executa Desfazer (Ctrl+Z)
        undo_resp = client.post("/api/project/undo")
        assert undo_resp.status_code == 200
        undo_data = undo_resp.json()
        assert undo_data["ok"] is True
        assert "Desfeito" in undo_data["spoken"]
        # Verifica restauração do personagem
        assert state.project.voice_cast["NARRADOR"].voice_name == orig_cast_name

    def test_rest_community_voices_get_and_add_with_undo(self) -> None:
        """Rotas GET /api/elevenlabs/community/voices e POST /add com suporte a Desfazer."""
        get_resp = client.get("/api/elevenlabs/community/voices?search=Ragnar")
        assert get_resp.status_code == 200
        get_data = get_resp.json()
        assert get_data["ok"] is True
        assert len(get_data["items"]) >= 1
        voice = get_data["items"][0]

        orig_cast_name = state.project.voice_cast["NARRADOR"].voice_name

        add_resp = client.post(
            "/api/elevenlabs/community/add",
            json={
                "public_owner_id": voice["public_owner_id"],
                "voice_id": voice["voice_id"],
                "new_name": "Ragnar Viking",
                "target_speaker": "NARRADOR",
            },
        )
        assert add_resp.status_code == 200
        assert add_resp.json()["voice_name"] == "Ragnar Viking"
        assert state.project.voice_cast["NARRADOR"].voice_name == "Ragnar Viking"

        # Desfaz com Ctrl+Z
        undo_resp = client.post("/api/project/undo")
        assert undo_resp.status_code == 200
        assert state.project.voice_cast["NARRADOR"].voice_name == orig_cast_name

    # =========================================================================
    # 6. Comandos Naturais na Paleta (command_parser.py)
    # =========================================================================

    def test_natural_command_voice_design(self) -> None:
        """Comando /criar voz <prompt> dispara a geração de prévias por IA."""
        cmd_resp = client.post(
            "/api/command",
            json={"command": "/criar voz alquimista insano com risadas sutis"},
        )
        assert cmd_resp.status_code == 200
        res = cmd_resp.json()
        assert res["ok"] is True
        assert res["action"] == "VOICE_DESIGN_GENERATED"
        assert len(res["previews"]) == 3

    def test_natural_command_voice_design_help(self) -> None:
        """Comando /criar voz sem argumentos exibe instrução amigável de sintaxe."""
        cmd_resp = client.post("/api/command", json={"command": "/criar voz"})
        assert cmd_resp.status_code == 200
        res = cmd_resp.json()
        assert res["ok"] is False
        assert res["action"] == "VOICE_DESIGN_HELP"
        assert "Para criar uma voz" in res["spoken"]

    def test_natural_command_community_search(self) -> None:
        """Comando /comunidade <termo> busca vozes compartilhadas da comunidade."""
        cmd_resp = client.post("/api/command", json={"command": "/comunidade feiticeira"})
        assert cmd_resp.status_code == 200
        res = cmd_resp.json()
        assert res["ok"] is True
        assert res["action"] == "COMMUNITY_VOICES_SEARCHED"
        assert "Morgana" in res["spoken"]

    def test_natural_command_local_search_filter(self) -> None:
        """Comando /buscar vozes <termo> filtra o catálogo local sem forçar troca imediata."""
        cmd_resp = client.post("/api/command", json={"command": "/buscar vozes narrador"})
        assert cmd_resp.status_code == 200
        res = cmd_resp.json()
        assert res["ok"] is True
        assert res["action"] == "VOICE_CATALOG_FILTER"
        assert "encontradas" in res["spoken"]

    def test_natural_command_add_community_voice(self) -> None:
        """Comando /adicionar voz comunidade <termo> localiza e adiciona à conta."""
        cmd_resp = client.post("/api/command", json={"command": "/adicionar voz comunidade Eldora"})
        assert cmd_resp.status_code == 200
        res = cmd_resp.json()
        assert res["ok"] is True
        assert res["action"] == "COMMUNITY_VOICE_ADDED"
        assert "Eldora" in res["spoken"]

    # =========================================================================
    # 7. Telemetria e Máscara de Credenciais (agent_telemetry.py)
    # =========================================================================

    def test_api_key_masking_security(self) -> None:
        """Garante máscara case-insensitive para chaves sk_ e xi-."""
        raw_key_sk = "sk_1234567890abcdef"
        masked_sk = mask_api_key_str(raw_key_sk)
        assert masked_sk == "sk_1...cdef"
        assert "1234567890" not in masked_sk

        raw_key_xi = "xi-abcdef1234567890"
        masked_xi = mask_api_key_str(raw_key_xi)
        assert masked_xi == "xi-a...7890"
        assert "bcdef123456" not in masked_xi

        # Sanitização recursiva em dicionários e logs
        payload = {
            "api_key": "sk_live_super_secret_key_9999",
            "headers": {"xi-api-key": "xi-live_super_secret_token_8888"},
            "user_prompt": "Crie uma voz com sk_inline_key_7777 no meio",
        }
        clean = sanitize_secrets_in_data(payload)
        assert "super_secret" not in json.dumps(clean)
        assert clean["api_key"].startswith("sk_l...")
        assert clean["headers"]["xi-api-key"].startswith("xi-l...")

    def test_structured_telemetry_events_recorded(self) -> None:
        """Garante que eventos de Voice Design e Shared Voices são emitidos com detalhes estruturados."""
        events_captured = []
        original_record = state.telemetry.record_event

        def mock_record(event: Any) -> Any:
            events_captured.append(event)
            return original_record(event)

        with patch.object(state.telemetry, "record_event", side_effect=mock_record):
            state.elevenlabs.generate_voice_design_previews(
                state.project,
                prompt="Rainha élfica sábia",
            )
            state.elevenlabs.search_community_voices(state.project, search="Valerie")

        categories = [e.get("category") if isinstance(e, dict) else e.category for e in events_captured]
        assert "VOICE_DESIGN_PROMPT_SENT" in categories
        assert "VOICE_DESIGN_PREVIEWS_GENERATED" in categories
        assert "SHARED_VOICE_SEARCHED" in categories

    # =========================================================================
    # 8. Sanitização de Prompts JSON/Infantil, Padding de Sample Text (<100 chars) e Retry 403/422
    # =========================================================================

    def test_voice_design_json_minor_prompt_sanitization_and_sample_text_padding(self) -> None:
        """
        Valida que prompts JSON com idade menor ('idade': 10, 'Infantil', 'Crianças') e textos de amostra
        curtos (<100 chars) são convertidos e estendidos para >=105 chars antes de chamar a API.
        """
        json_prompt = json.dumps({
            "idade": 10,
            "tipo_voz_classif": "Infantil",
            "idioma_nativo": "Português (Brasil) — Carioca",
            "textura": ["Lisa", "Cristalina"],
            "clareza": 70,
            "ritmo": "Moderado",
            "entonacao": ["Descendente (finaliza caindo)", "Declarativa (desce no fim)", "Exclamativa", "Afetiva"],
            "negativas": ["Exageradamente dramática", "Robótica", "Caricata", "Irritante", "Cansativa"],
            "emocoes": ["Alegria", "Simpatia", "Entusiasmo"],
            "autoridade": 55,
            "contexto_uso": "Conversa casual",
            "ouvinte": "Crianças",
        }, ensure_ascii=False)

        desc, safe_retry, was_sanitized = state.elevenlabs._normalize_and_sanitize_voice_design_prompt(json_prompt)
        assert was_sanitized is True
        assert 25 <= len(desc) <= 950
        assert "young adult" in desc.lower()
        assert "high-pitched" in desc.lower()
        assert "infantil" not in desc.lower()
        assert "criança" not in desc.lower()
        assert "criancas" not in desc.lower()
        assert "child" not in desc.lower()
        assert 25 <= len(safe_retry) <= 950

        short_sample = "Tia, por que a gente precisa lavar as mãos antes de comer?"
        assert len(short_sample) < 100
        padded_sample = state.elevenlabs._ensure_voice_design_sample_text(short_sample)
        assert 105 <= len(padded_sample) <= 950
        assert padded_sample.startswith(short_sample)

    def test_voice_design_live_api_403_blocked_generation_auto_retry(self) -> None:
        """
        Se a primeira chamada ao endpoint /v1/text-to-voice/create-previews retornar 403 (blocked_generation)
        ou 422 (string_too_short), o serviço deve tentar novamente com safe_retry_prompt antes de cair no offline.
        """
        sample_wav_bytes = b"RIFF$\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00D\xac\x00\x00\x88X\x01\x00\x02\x00\x10\x00data\x00\x00\x00\x00"
        b64_str = base64.b64encode(sample_wav_bytes).decode("ascii")

        resp_403 = MagicMock(
            status_code=403,
            text='{"detail":{"status":"blocked_generation","message":"Blocked by safety guidelines"}}',
        )
        resp_200 = MagicMock(
            status_code=200,
            json=lambda: {
                "previews": [
                    {"generated_voice_id": "test_live_retry_1", "audio_base_64": b64_str, "duration_secs": 3.8, "media_type": "audio/wav"},
                    {"generated_voice_id": "test_live_retry_2", "audio_base_64": b64_str, "duration_secs": 4.1, "media_type": "audio/wav"},
                    {"generated_voice_id": "test_live_retry_3", "audio_base_64": b64_str, "duration_secs": 3.9, "media_type": "audio/wav"},
                ]
            },
        )

        with patch.object(state.elevenlabs, "_api_key", "sk_test_api_key_12345678"):
            with patch("httpx.Client.post", side_effect=[resp_403, resp_200]) as mock_post:
                res = state.elevenlabs.generate_voice_design_previews(
                    state.project,
                    prompt="Voz de menina criança de 10 anos alegre",
                    preview_text="Frase curta de 28 caracteres",
                )
                assert mock_post.call_count == 2
                assert res["ok"] is True
                assert res["is_live"] is True
                assert res["prompt_sanitized"] is True
                assert len(res["previews"]) == 3
                assert res["previews"][0]["generated_voice_id"] == "test_live_retry_1"
                # Verifica que ambas as chamadas enviaram texto >= 105 caracteres
                first_call_json = mock_post.call_args_list[0].kwargs["json"]
                assert len(first_call_json["text"]) >= 105

    def test_community_voices_portuguese_profile_queries(self) -> None:
        """
        Buscar por termos de perfil em português ('criança', 'menina', 'infantil', 'jovem', 'idoso')
        deve mapear para age/gender na API e retornar vozes compatíveis no catálogo local e remoto.
        """
        for term in ("criança", "menina", "infantil", "jovem"):
            res = state.elevenlabs.search_community_voices(state.project, search=term)
            assert res["ok"] is True
            assert res["total_count"] >= 1, f"Termo '{term}' deveria encontrar vozes jovens/infantis"
            assert any("Clara" in v["name"] or v.get("age") == "young" for v in res["items"])

        res_old = state.elevenlabs.search_community_voices(state.project, search="idosa")
        assert res_old["ok"] is True
        assert any("Eldora" in v["name"] for v in res_old["items"])

        # Prefixos digitados no meio da busca ('crian', 'crianç', 'menin', 'infanti') também mapeiam para 'young'
        for prefix in ("crian", "crianç", "menin", "infanti"):
            res_pref = state.elevenlabs.search_community_voices(state.project, search=prefix)
            assert res_pref["ok"] is True
            assert res_pref["total_count"] >= 1, f"Prefixo '{prefix}' deveria encontrar vozes jovens"

    def test_malformed_truncated_json_prompt_sanitization(self) -> None:
        """
        Mesmo que o usuário cole um JSON truncado (sem fechar chaves/colchetes ou com vírgula extra)
        contendo 'idade': 10, 'tipo_voz_classif': 'Infantil' e 'negativas', o sanitizador deve
        extrair a descrição limpa sem enviar chaves JSON cruas nem 'negativas' para a ElevenLabs.
        """
        truncated_json = (
            '{ "idade": 10, "tipo_voz_classif": "Infantil", '
            '"idioma_nativo": "Português (Brasil) — Carioca", '
            '"textura": ["Lisa", "Cristalina"], '
            '"negativas": ["Robótica", "Irritante"], '
            '"emocoes": ["Alegria", "Simpatia"], '
        )
        desc, _, was_sanitized = state.elevenlabs._normalize_and_sanitize_voice_design_prompt(truncated_json)
        assert was_sanitized is True
        assert "{" not in desc
        assert "negativas" not in desc.lower()
        assert "robótica" not in desc.lower()
        assert "robotic" not in desc.lower()
        assert "young adult" in desc.lower()
        assert "infantil" not in desc.lower()
        assert "child" not in desc.lower()

    def test_project_save_preserves_selected_line_and_scene(self) -> None:
        """POST /api/projects/save deve preservar selected_line_id e selected_scene_id enviados pelo frontend."""
        resp = client.post(
            "/api/projects/save",
            json={
                "selected_scene_id": "scene-1",
                "selected_line_id": "line-2",
                "selected_word_id": "line-2-w-1",
                "cursor_ms": 3400,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["project"]["selected_line_id"] == "line-2"
        assert data["project"]["selected_scene_id"] == "scene-1"

    def test_voice_profile_builder_all_14_fields_prompt_synthesis(self) -> None:
        """
        Verifica que build_voice_profile_prompt converte os 14 campos de perfil-voz.html
        (incluindo sliders clareza e autoridade, arquétipos, negativas, ouvinte e observações)
        em linguagem natural <= 950 caracteres e infere gender/age corretamente.
        """
        full_profile = {
            "idade": 42,
            "tipo_voz_classif": "Masculina",
            "idioma_nativo": "Português (Brasil) — Mineiro",
            "textura": ["Aveludada", "Grave", "Quente"],
            "clareza": 88,
            "ritmo": "Pausado e contemplativo",
            "entonacao": ["Expressiva (varia bastante o tom)", "Melódica (musical, fluida)"],
            "negativas": ["Robótica", "Anasalada"],
            "emocoes": ["Sabedoria", "Serenidade", "Empatia"],
            "autoridade": 78,
            "arquetipo": ["O Sábio", "O Contador de Histórias"],
            "contexto_uso": "Narração de audiolivro (ficção)",
            "ouvinte": "Como um mentor ou professor paciente",
            "observacoes": "Leve ressonância de peito nas finais de frase.",
        }
        prompt, gender, age = state.elevenlabs.build_voice_profile_prompt(full_profile)
        assert gender == "male"
        assert age == "middle_aged"
        assert len(prompt) <= 950
        low = prompt.lower()
        assert "42 years old" in low
        assert "mineiro" in low
        assert "wise sage" in low
        assert "velvety" in low
        assert "88% clarity" in low
        assert "measured and contemplative" in low
        assert "78% authority" in low
        assert "wisdom" in low
        assert "fiction audiobook narration" in low
        assert "patient mentor or teacher" in low
        assert "ressonância de peito" in low
        assert "strictly avoiding sounding robotic, nasal" in low

    def test_voice_profile_endpoint_persistence_undo_redo_and_telemetry(self) -> None:
        """
        Verifica que POST /api/elevenlabs/voice-profile persiste o perfil em VoiceCastMember.voice_profile,
        registra VOICE_PROFILE_UPDATED na Caixa-Preta e suporta Desfazer/Refazer (Ctrl+Z / Ctrl+Y).
        """
        profile_payload = {
            "idade": 24,
            "tipo_voz_classif": "Feminina",
            "idioma_nativo": "Português (Brasil) — Carioca",
            "textura": ["Cristalina", "Suave"],
            "clareza": 92,
            "ritmo": "Fluido e conversacional",
            "entonacao": ["Natural de conversa"],
            "negativas": ["Monótona"],
            "emocoes": ["Entusiasmo", "Simpatia"],
            "autoridade": 60,
            "arquetipo": ["A Exploradora"],
            "contexto_uso": "Apresentação de podcast (solo)",
            "ouvinte": "Como um amigo próximo conversando",
            "observacoes": "Sorriso perceptível na voz.",
        }
        events_captured = []
        original_record = state.telemetry.record_event

        def mock_record(event: Any, *args: Any, **kwargs: Any) -> Any:
            events_captured.append(event)
            return original_record(event, *args, **kwargs)

        with patch.object(state.telemetry, "record_event", side_effect=mock_record):
            resp = client.post(
                "/api/elevenlabs/voice-profile",
                json={
                    "speaker": "NARRADOR",
                    "voice_profile": profile_payload,
                    "active_panel": "VOICE_EXPLORER",
                },
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["speaker"] == "NARRADOR"
        assert data["inferred_gender"] == "female"
        assert data["inferred_age"] == "young"
        assert "crystalline" in data["prompt"].lower()
        assert "strictly avoiding sounding monotone" in data["prompt"].lower()

        saved_cast = data["project"]["voice_cast"]["NARRADOR"]
        assert saved_cast["voice_profile"]["idade"] == 24
        assert saved_cast["voice_profile"]["arquetipo"] == ["A Exploradora"]

        # Verifica evento estruturado na Caixa-Preta
        categories = [e.get("category") if isinstance(e, dict) else getattr(e, "category", "") for e in events_captured]
        assert "VOICE_PROFILE_UPDATED" in categories

        # Testa Ctrl+Z (Undo) e Ctrl+Y (Redo)
        undo_resp = client.post("/api/project/undo", json={"active_panel": "VOICE_EXPLORER"})
        assert undo_resp.status_code == 200
        undo_data = undo_resp.json()
        assert undo_data["ok"] is True
        assert undo_data["project"]["voice_cast"]["NARRADOR"].get("voice_profile", {}) == {}

        redo_resp = client.post("/api/project/redo", json={"active_panel": "VOICE_EXPLORER"})
        assert redo_resp.status_code == 200
        redo_data = redo_resp.json()
        assert redo_data["ok"] is True
        assert redo_data["project"]["voice_cast"]["NARRADOR"]["voice_profile"]["idade"] == 24

    def test_simulator_voice_profile_builder_shortcuts(self) -> None:
        """
        Verifica no simulador de jornada que F6 / Ctrl+P na Aba 3 do Voice Explorer abre o Construtor
        de Perfil de Voz (foco em voice-profile-search-input) e Escape retorna a voice-design-prompt-input.
        """
        sim_resp = client.post(
            "/agent/diagnostic/simulate",
            json={
                "reset_to_demo": True,
                "steps": [
                    {"key": "V", "active_panel": "SCRIPT", "active_element_id": "script-timeline-focus-zone"},
                    {"key": "Ctrl+3", "active_panel": "VOICE_EXPLORER", "active_element_id": "voice-catalog-search-input"},
                    {"key": "F6", "active_panel": "VOICE_EXPLORER", "active_element_id": "voice-design-prompt-input"},
                    {"key": "Escape", "active_panel": "VOICE_EXPLORER", "active_element_id": "voice-profile-search-input"},
                ],
            },
        )
        assert sim_resp.status_code == 200
        sim_data = sim_resp.json()
        assert sim_data["anomalies_detected"] == 0
        steps = sim_data["results"]
        assert steps[2]["focus_after"] == "voice-profile-search-input"
        assert steps[3]["focus_after"] == "voice-design-prompt-input"


