from __future__ import annotations

from pathlib import Path
import json
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import SpatialPreset, StemLayer


client = TestClient(app)


def test_demo_project_and_assets_generated() -> None:
    res = client.get("/api/project")
    assert res.status_code == 200
    data = res.json()
    proj = data["project"]
    assert proj["title"].startswith("O Mistério da Taverna")
    assert len(proj["acts"]) >= 1
    assert len(proj["acts"][0]["scenes"]) >= 2
    first_scene = proj["acts"][0]["scenes"][0]
    assert len(first_scene["lines"]) >= 3
    assert len(first_scene["scene_events"]) >= 4
    assert all(len(ln.get("acoustic_markers", [])) == 0 for ln in first_scene["lines"])


def test_sfx_librarian_fts5_search_and_sync_point() -> None:
    res = client.get("/api/sfx/search?q=trovao")
    assert res.status_code == 200
    data = res.json()
    assert data["count"] >= 1
    first = data["items"][0]
    assert "sync_point_ms" in first
    assert first["sync_point_ms"] >= 0
    assert Path(first["file_path"]).exists()


def test_audition_in_place_and_anchor_sfx_to_word() -> None:
    sfx_res = client.get("/api/sfx/search?q=espada").json()
    assert sfx_res["count"] >= 1
    sword = sfx_res["items"][0]

    aud_res = client.post(
        "/api/sfx/audition",
        json={"sfx_id": sword["id"], "word_id": "line-1-w-5"},
    )
    assert aud_res.status_code == 200
    assert aud_res.json()["ok"] is True

    anchor_res = client.post(
        "/api/sfx/anchor",
        json={
            "sfx_id": sword["id"],
            "word_id": "line-1-w-5",
            "layer": StemLayer.SFX.value,
            "spatial_preset": SpatialPreset.LEFT_CLOSE.value,
            "gain_db": -1.5,
        },
    )
    assert anchor_res.status_code == 200
    body = anchor_res.json()
    assert body["ok"] is True
    assert body["event"]["anchor_word_id"] == "line-1-w-5"
    assert "ancorado na palavra" in body["spoken"]


def test_zero_crossing_preview_and_ripple_cut_sync() -> None:
    # Verifica posição inicial de um evento ancorado na cena 1
    scene1 = state.project.acts[0].scenes[0]
    door_evt = next(e for e in scene1.scene_events if e.id == "evt-sfx-door")
    initial_start, _ = state.audio_engine.resolve_event_timeline_window(state.project, door_evt)

    # Faz preview de fronteira Zero-Crossing na primeira palavra ("A")
    prev_res = client.post("/api/script/preview-cut?word_id=line-1-w-1")
    assert prev_res.status_code == 200
    assert prev_res.json()["ok"] is True

    # Corta a primeira palavra ("A") e verifica se o efeito da porta lá na frente recuou em sincronia (Ripple!)
    cut_res = client.post("/api/script/cut-word?word_id=line-1-w-1")
    assert cut_res.status_code == 200
    cut_data = cut_res.json()
    assert cut_data["ok"] is True
    shift = cut_data["ripple_shift_ms"]
    assert shift > 0

    new_start, _ = state.audio_engine.resolve_event_timeline_window(state.project, door_evt)
    assert new_start == initial_start - shift


def test_vst_host_semantic_categories_and_auto_gain_match() -> None:
    add_res = client.post(
        "/api/vst/add",
        json={"layer": "VOICES", "plugin_id": "native.story_reverb"},
    )
    assert add_res.status_code == 200
    inst = add_res.json()["instance"]
    categories = {p["category"] for p in inst["parameters"]}
    assert categories.issubset({"Principais", "Dinâmica", "Frequências", "Espaço"})

    # Testa atualização de parâmetro
    param_id = inst["parameters"][0]["id"]
    upd_res = client.post(
        "/api/vst/param",
        json={
            "layer": "VOICES",
            "instance_id": inst["instance_id"],
            "param_id": param_id,
            "value": 65.0,
        },
    )
    assert upd_res.status_code == 200
    assert upd_res.json()["ok"] is True


def test_mix_health_and_vertical_inspection() -> None:
    insp = client.get("/api/inspect?cursor_ms=500")
    assert insp.status_code == 200
    assert "Inspeção" in insp.json()["spoken"]

    mix = client.get("/api/mix/summary")
    assert mix.status_code == 200
    mix_data = mix.json()
    assert "integrated_lufs" in mix_data
    assert "voice_masking_percent" in mix_data
    assert "Resumo de Mixagem" in mix_data["status_spoken"]


def test_natural_command_palette_and_agent_diagnostic_bridge() -> None:
    # 1. Liga a Porta de Diagnóstico para Agente IA via Paleta de Comandos (/)
    cmd_on = client.post("/api/command", json={"command": "/telemetria ligar"})
    assert cmd_on.status_code == 200
    assert cmd_on.json()["ok"] is True
    assert state.telemetry.enabled is True

    # 2. Simula eventos vindos do Frontend (Tecla -> Foco -> Anúncio NVDA)
    client.post(
        "/agent/diagnostic/event",
        json={
            "category": "KEY_PRESS",
            "source": "FRONTEND",
            "active_panel": "SCRIPT",
            "active_element_id": "script-timeline-focus-zone",
            "key_combo": "ArrowRight",
            "cursor_ms": 680,
            "summary": "Tecla ArrowRight pressionada",
        },
    )
    client.post(
        "/agent/diagnostic/event",
        json={
            "category": "SCREEN_READER_OUTPUT",
            "source": "FRONTEND",
            "active_panel": "SCRIPT",
            "key_combo": "ArrowRight",
            "nvda_spoken_text": 'Palavra "estrada" (0.68s)',
            "aria_politeness": "assertive",
            "cursor_ms": 680,
            "summary": 'NVDA anunciou: Palavra "estrada"',
        },
    )

    # 3. Simula usuário apertando F12 para reportar um problema
    bug_res = client.post(
        "/agent/diagnostic/flag-bug",
        json={"note": "O efeito de trovão pareceu 1 dB baixo demais", "active_panel": "SCRIPT"},
    )
    assert bug_res.status_code == 200
    assert bug_res.json()["ok"] is True

    # 4. O Agente de IA consulta a Porta de Observabilidade (/agent/diagnostic/summary)
    summary_res = client.get("/agent/diagnostic/summary")
    assert summary_res.status_code == 200
    summary = summary_res.json()
    assert summary["telemetry_enabled"] is True
    assert summary["user_bug_markers_count"] >= 1
    assert any(
        'Palavra "estrada"' in item["nvda_text"]
        for item in summary["last_20_nvda_announcements"]
    )
    assert Path(summary["log_file_path"]).exists()

    # 5. Desliga a telemetria
    cmd_off = client.post("/api/command", json={"command": "/telemetria desligar"})
    assert cmd_off.status_code == 200
    assert state.telemetry.enabled is False


def test_elevenlabs_dialogue_integration_cache_and_debug_telemetry() -> None:
    orig_api_key = state.elevenlabs._api_key
    state.elevenlabs._api_key = ""
    try:
        # 1. Ativa a Porta de Diagnóstico (Caixa-Preta JSONL) para garantir cobertura total de log
        client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Teste de integração ElevenLabs"})
        assert state.telemetry.enabled is True

        # 2. Consulta saldo e estimativa de custo (Tecla C / /api/elevenlabs/status)
        status_res = client.get("/api/elevenlabs/status?line_id=line-2&active_panel=SCRIPT")
        assert status_res.status_code == 200
        st_data = status_res.json()
        assert st_data["ok"] is True
        assert st_data["current_line_chars"] > 10
        assert "créditos disponíveis" in st_data["spoken"]

        # 3. Alterna Modo Rascunho Flash (0.5x) <-> Modo Estúdio Dramático (1.0x) (Tecla Q)
        mode_res = client.post("/api/elevenlabs/config", json={"quality_mode": "STUDIO_V3", "active_panel": "SCRIPT"})
        assert mode_res.status_code == 200
        assert mode_res.json()["quality_mode"] == "STUDIO_V3"
        assert mode_res.json()["credit_multiplier"] == 1.0

        # Volta para DRAFT_FLASH (0.5x crédito)
        mode_flash = client.post("/api/elevenlabs/config", json={"quality_mode": "DRAFT_FLASH", "active_panel": "SCRIPT"})
        assert mode_flash.status_code == 200
        assert mode_flash.json()["credit_multiplier"] == 0.5

        # 4. Explora o Catálogo de Vozes (GET /api/elevenlabs/voices) e ouve Amostra Gratuita (0 créditos!)
        voices_res = client.get("/api/elevenlabs/voices?q=feminino&active_panel=VOICE_EXPLORER")
        assert voices_res.status_code == 200
        v_data = voices_res.json()
        assert v_data["ok"] is True
        assert v_data["credits_charged"] == 0.0
        assert v_data["count"] >= 2
        first_voice_id = v_data["items"][0]["voice_id"]

        prev_voice_res = client.post(
            "/api/elevenlabs/voices/preview",
            json={"voice_id": first_voice_id, "active_panel": "VOICE_EXPLORER"},
        )
        assert prev_voice_res.status_code == 200
        pv_data = prev_voice_res.json()
        assert pv_data["ok"] is True
        assert pv_data["credits_charged"] == 0.0
        assert "0 créditos" in pv_data["spoken"]

        # 5. Troca a voz do personagem TAVERNEIRO no elenco (Tecla V / Shift+V)
        cast_res = client.post("/api/elevenlabs/cast", json={"speaker": "TAVERNEIRO", "active_panel": "SCRIPT"})
        assert cast_res.status_code == 200
        cast_data = cast_res.json()
        assert cast_data["ok"] is True
        assert cast_data["speaker"] == "TAVERNEIRO"
        assert "Elenco de TAVERNEIRO alterado" in cast_data["spoken"]

        # 5. Ciclagem de emoção (Tecla T) removida: a rota não existe mais (atuação via tags inline no texto)
        emo_res = client.post("/api/elevenlabs/emotion", json={"line_id": "line-2", "active_panel": "SCRIPT"})
        assert emo_res.status_code in (404, 405)

        # 6. Gera voz da fala line-2 pela primeira vez (Tecla G)
        # Limpa apenas arquivos offline_ de teste para preservar qualquer cache real da API
        for old_f in state.elevenlabs.cache_dir.glob("offline_*"):
            old_f.unlink(missing_ok=True)

        # Verifica antes que o efeito de trovão ("evt-sfx-thunder") está ancorado numa palavra da line-2
        scene1 = state.project.acts[0].scenes[0]
        thunder_evt = next(e for e in scene1.scene_events if e.id == "evt-sfx-thunder")
        anchored_word_id_before = thunder_evt.anchor_word_id

        gen1 = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": "line-2", "force_new_take": False, "auto_play": False, "active_panel": "SCRIPT"},
        )
        assert gen1.status_code == 200
        g1_data = gen1.json()
        assert g1_data["ok"] is True
        assert g1_data["cache_hit"] is False
        hash1 = g1_data["cache_hash"]

        # Verifica que a palavra ancorada ("trovão") preservou seu ID após o realinhamento de timestamps!
        line2_after = next(ln for ln in state.project.acts[0].scenes[0].lines if ln.id == "line-2")
        word_ids_after = {w.id for w in line2_after.words}
        assert anchored_word_id_before in word_ids_after

        # 7. Gera novamente a MESMA fala (Tecla G) -> Deve dar CACHE HIT (0 créditos e mesmo hash SHA-256!)
        gen2 = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": "line-2", "force_new_take": False, "auto_play": False, "active_panel": "SCRIPT"},
        )
        assert gen2.status_code == 200
        g2_data = gen2.json()
        assert g2_data["ok"] is True
        assert g2_data["cache_hit"] is True
        assert g2_data["cache_hash"] == hash1
        assert g2_data["credits_charged"] == 0.0

        # 8. Força um Novo Take (Shift+G) -> Deve ignorar o cache e gerar novo hash!
        gen3 = client.post(
            "/api/elevenlabs/generate-line",
            json={"line_id": "line-2", "force_new_take": True, "auto_play": False, "active_panel": "SCRIPT"},
        )
        assert gen3.status_code == 200
        g3_data = gen3.json()
        assert g3_data["ok"] is True
        assert g3_data["cache_hit"] is False
        assert g3_data["cache_hash"] != hash1

        # 9. Edita o texto da fala (Tecla F)
        upd_line = client.post(
            "/api/script/update-line",
            json={
                "line_id": "line-2",
                "text": "Quem ousa entrar nesta noite de trovão e ventania?",
                "synthesize_now": False,
                "active_panel": "SCRIPT",
            },
        )
        assert upd_line.status_code == 200
        assert upd_line.json()["ok"] is True

        # 10. Audita a Caixa-Preta (AgentTelemetryService) para comprovar que TODAS as novas operações foram gravadas
        summary = client.get("/agent/diagnostic/summary").json()
        assert summary["elevenlabs_events_count"] >= 8
        recorded_categories = {ev["category"] for ev in summary["recent_elevenlabs_events"]}
        assert "ELEVENLABS_QUOTA_CHECK" in recorded_categories
        assert "ELEVENLABS_CONFIG" in recorded_categories
        assert "ELEVENLABS_VOICE_SEARCH" in recorded_categories
        assert "ELEVENLABS_VOICE_PREVIEW" in recorded_categories
        assert "ELEVENLABS_CAST_CHANGE" in recorded_categories
        assert "ELEVENLABS_EMOTION_CHANGE" not in recorded_categories
        assert "ELEVENLABS_SYNTHESIS" in recorded_categories
        assert "ELEVENLABS_CACHE_HIT" in recorded_categories

        # Desliga telemetria ao final do teste
        client.post("/agent/diagnostic/toggle", json={"enabled": False, "reason": "Fim do teste ElevenLabs"})
    finally:
        state.elevenlabs._api_key = orig_api_key


def test_token_aware_playback_line_only_vs_continuous_and_debug_mode() -> None:
    # 1. Testa ativação do Modo Debug via comando '/debug ligar'
    dbg_on = client.post("/api/command", json={"command": "/debug ligar"})
    assert dbg_on.status_code == 200
    assert dbg_on.json()["ok"] is True
    assert "Modo Debug ativado" in dbg_on.json()["spoken"]
    assert state.telemetry.enabled is True

    # 2. Obtém line-1 e line-2 para validar fronteiras de reprodução
    scene1 = state.project.acts[0].scenes[0]
    line1 = scene1.lines[0]
    line2 = scene1.lines[1]
    assert len(line1.words) >= 4
    first_word = line1.words[0]
    mid_word = line1.words[len(line1.words) // 2]

    # 3. Espaço (mode="LINE_ONLY") na 1ª palavra da fala -> Toca a fala inteira, parando antes da line-2
    res_full_line = client.post(
        "/api/transport/play",
        json={
            "mode": "LINE_ONLY",
            "line_id": line1.id,
            "word_id": first_word.id,
            "cursor_ms": first_word.start_ms,
        },
    )
    assert res_full_line.status_code == 200
    data_full = res_full_line.json()
    assert data_full["ok"] is True
    assert data_full["mode"] == "LINE_ONLY"
    full_line_dur = data_full["played_duration_ms"]
    assert full_line_dur > 500
    assert data_full["cursor_ms"] + full_line_dur <= line2.start_ms

    # 4. Espaço (mode="LINE_ONLY") numa palavra do meio da fala -> Começa naquela palavra e para no fim da line-1!
    res_mid_line = client.post(
        "/api/transport/play",
        json={
            "mode": "LINE_ONLY",
            "line_id": line1.id,
            "word_id": mid_word.id,
            "cursor_ms": mid_word.start_ms,
        },
    )
    assert res_mid_line.status_code == 200
    data_mid = res_mid_line.json()
    assert data_mid["ok"] is True
    assert data_mid["mode"] == "LINE_ONLY"
    assert data_mid["word_id"] == mid_word.id
    assert data_mid["cursor_ms"] == mid_word.start_ms
    mid_line_dur = data_mid["played_duration_ms"]
    assert mid_line_dur < full_line_dur
    # Garante que jamais vaza para a próxima fala (line-2)
    assert data_mid["cursor_ms"] + mid_line_dur <= line2.start_ms

    # 5. Ctrl+Espaço (mode="CONTINUOUS") na palavra do meio -> Toca da palavra atual até o fim da história!
    res_cont = client.post(
        "/api/transport/play",
        json={
            "mode": "CONTINUOUS",
            "line_id": line1.id,
            "word_id": mid_word.id,
            "cursor_ms": mid_word.start_ms,
        },
    )
    assert res_cont.status_code == 200
    data_cont = res_cont.json()
    assert data_cont["ok"] is True
    assert data_cont["mode"] == "CONTINUOUS"
    assert data_cont["word_id"] == mid_word.id
    assert data_cont["cursor_ms"] == mid_word.start_ms
    assert data_cont["played_duration_ms"] > full_line_dur + 2000

    # Para reprodução e desliga Modo Debug
    client.post("/api/transport/stop")
    dbg_off = client.post("/api/command", json={"command": "/debug desligar"})
    assert dbg_off.status_code == 200
    assert "Modo Debug desativado" in dbg_off.json()["spoken"]


def test_project_management_creation_autosave_open_and_palette() -> None:
    from backend.main import BASE_DIR
    for f in (BASE_DIR / "projects").glob("o-enigma-das-montanhas*.echo.json"):
        f.unlink(missing_ok=True)
    for f in (BASE_DIR / "projects").glob("cronicas-de-aetheria*.echo.json"):
        f.unlink(missing_ok=True)

    # 1. Ativa Modo Debug para observabilidade completa dos testes
    dbg = client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Teste de Gerenciamento de Projetos"})
    assert dbg.status_code == 200

    # 2. Criação de Novo Projeto via POST /api/projects/new (somente título)
    proj_title = "O Enigma das Montanhas"
    create_res = client.post("/api/projects/new", json={"title": proj_title})
    assert create_res.status_code == 200
    c_data = create_res.json()
    assert c_data["ok"] is True
    assert c_data["project"]["title"] == proj_title

    # Verifica estrutura inicial: Ato I, Cena 1, Fala 1 ("NARRADOR") pronta para F ou N
    p = c_data["project"]
    assert len(p["acts"]) == 1
    assert p["acts"][0]["title"] == "Ato I"
    assert len(p["acts"][0]["scenes"]) == 1
    scene1 = p["acts"][0]["scenes"][0]
    assert scene1["title"] == "Cena 1"
    assert len(scene1["lines"]) == 1
    line1 = scene1["lines"][0]
    assert line1["speaker"] == "NARRADOR"
    assert len(line1["words"]) >= 1

    # Ponteiros devem estar na primeira palavra da Fala 1
    assert p["selected_line_id"] == "line-1"
    assert p["selected_word_id"] == line1["words"][0]["id"]
    assert "Cena 1, Fala 1 pronta para edição" in c_data["spoken"]

    # Verifica projeto persistido no banco SQLite e rastreado no ponteiro last_project
    loaded_enigma = state.project_service.project_repo.load_project("o-enigma-das-montanhas")
    assert loaded_enigma is not None
    last_ptr = state.project_service.load_last_project_pointer()
    assert last_ptr is not None

    # 3. Auto-Save em Mutação: edita o texto da fala (simulando Tecla F)
    new_text = "Nas montanhas congeladas, o vento sussurrava segredos antigos."
    upd_res = client.post(
        "/api/script/update-line",
        json={"line_id": "line-1", "text": new_text, "synthesize_now": False, "active_panel": "SCRIPT"},
    )
    assert upd_res.status_code == 200
    assert upd_res.json()["ok"] is True

    # Verifica que o projeto no banco SQLite foi automaticamente salvo com o novo texto!
    loaded_after_upd = state.project_service.project_repo.load_project("o-enigma-das-montanhas")
    assert loaded_after_upd is not None
    disk_content = loaded_after_upd[0].model_dump_json()
    assert new_text in disk_content

    # 4. Auto-Save em Mutação: adiciona novas falas (simulando Tecla N)
    paste_res = client.post(
        "/api/script/paste",
        json={
            "script_text": "EXPLORADOR: Precisamos encontrar abrigo antes do anoitecer!",
            "scene_id": "scene-1",
        },
    )
    assert paste_res.status_code == 200
    assert paste_res.json()["ok"] is True

    # Verifica que o projeto no banco SQLite possui agora 2 falas!
    loaded_after_paste = state.project_service.project_repo.load_project("o-enigma-das-montanhas")
    assert loaded_after_paste is not None
    disk_content_after_paste = loaded_after_paste[0].model_dump_json()
    assert "EXPLORADOR" in disk_content_after_paste

    # 5. Salva explicitamente renomeando o projeto (POST /api/projects/save)
    renamed_title = "O Enigma das Montanhas Geladas"
    save_res = client.post("/api/projects/save", json={"title": renamed_title})
    assert save_res.status_code == 200
    s_data = save_res.json()
    assert s_data["ok"] is True
    assert s_data["project"]["title"] == renamed_title
    assert state.project_service.project_repo.load_project("o-enigma-das-montanhas-geladas") is not None

    # 6. Listagem de projetos (GET /api/projects): deve conter o novo projeto E a História Demo
    list_res = client.get("/api/projects")
    assert list_res.status_code == 200
    l_data = list_res.json()
    assert l_data["ok"] is True
    project_titles = [item["title"] for item in l_data["projects"]]
    assert any("Montanhas Geladas" in t for t in project_titles)
    assert any("Taverna do Corvo" in t for t in project_titles)

    # 7. Alterna de volta para a História Demo via POST /api/projects/open
    open_demo = client.post("/api/projects/open", json={"filename": "demo"})
    assert open_demo.status_code == 200
    assert "Taverna do Corvo" in open_demo.json()["project"]["title"]

    # 8. Paleta de Comandos Natural: /abrir Montanhas
    cmd_open = client.post("/api/command", json={"command": "/abrir Montanhas"})
    assert cmd_open.status_code == 200
    assert cmd_open.json()["action"] == "PROJECT_OPENED"
    assert "Montanhas Geladas" in cmd_open.json()["project"]["title"]

    # 9. Paleta de Comandos: /salvar
    cmd_save = client.post("/api/command", json={"command": "/salvar"})
    assert cmd_save.status_code == 200
    assert cmd_save.json()["action"] == "PROJECT_SAVED"

    # 10. Paleta de Comandos: /projetos
    cmd_list = client.post("/api/command", json={"command": "/projetos"})
    assert cmd_list.status_code == 200
    assert cmd_list.json()["action"] == "PROJECT_LISTED"
    assert "projetos disponíveis" in cmd_list.json()["spoken"]

    # 11. Paleta de Comandos: /novo projeto Crônicas de Aetheria
    cmd_new = client.post("/api/command", json={"command": "/novo projeto Crônicas de Aetheria"})
    assert cmd_new.status_code == 200
    assert cmd_new.json()["action"] == "PROJECT_CREATED"
    assert "Crônicas de Aetheria" in cmd_new.json()["project"]["title"]
    assert state.project_service.project_repo.load_project("cronicas-de-aetheria") is not None


def test_project_management_telemetry_and_startup_restoration() -> None:
    from backend.main import AppState, BASE_DIR, state

    client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Teste de Projeto e Telemetria"})
    client.post("/api/command", json={"command": "/novo projeto Crônicas de Aetheria"})
    client.post("/api/command", json={"command": "/salvar"})
    client.post("/api/command", json={"command": "/projetos"})

    try:
        # 1. Startup Restoration: Nova instância do AppState restaura automaticamente o último projeto ativo
        fresh_state = AppState(BASE_DIR)
        assert fresh_state.project.title == "Crônicas de Aetheria"
        assert fresh_state.current_project_path is not None
        assert "cronicas-de-aetheria" in fresh_state.current_project_path.name

        # A História Demo continua listada e acessível para chaveamento
        projects = fresh_state.list_projects()
        assert any("Taverna do Corvo" in p["title"] for p in projects)

        # Chaveia de volta para a História Demo
        demo_proj, _, spoken = fresh_state.open_project("demo")
        assert "Taverna do Corvo" in demo_proj.title
        assert "aberto com sucesso" in spoken
        fresh_state.close()

        # 2. Modo Debug Telemetria: Verifica eventos diagnósticos estruturados registrados
        summary = client.get("/agent/diagnostic/summary").json()
        assert summary["project_events_count"] >= 4
        categories = {ev["category"] for ev in summary["recent_project_events"]}
        assert "PROJECT_CREATED" in categories
        assert "PROJECT_SAVED" in categories
        assert "PROJECT_OPENED" in categories
        assert "PROJECT_LISTED" in categories

        # 3. Validação de Foco Sem Anomalias: simula eventos FOCUS_CHANGE dos modais de projeto
        summary_before = client.get("/agent/diagnostic/summary").json()
        anomalies_before = summary_before.get("detected_anomalies_count", 0)
        fc_new = client.post(
            "/agent/diagnostic/event",
            json={
                "category": "FOCUS_CHANGE",
                "source": "FRONTEND",
                "active_panel": "SCRIPT",
                "active_element_id": "new-project-title-input",
                "summary": "Foco movido para new-project-title-input",
            },
        )
        assert fc_new.status_code == 200

        fc_list = client.post(
            "/agent/diagnostic/event",
            json={
                "category": "FOCUS_CHANGE",
                "source": "FRONTEND",
                "active_panel": "SCRIPT",
                "active_element_id": "open-project-list-zone",
                "summary": "Foco movido para open-project-list-zone",
            },
        )
        assert fc_list.status_code == 200

        fc_back = client.post(
            "/agent/diagnostic/event",
            json={
                "category": "FOCUS_CHANGE",
                "source": "FRONTEND",
                "active_panel": "SCRIPT",
                "active_element_id": "script-timeline-focus-zone",
                "summary": "Foco devolvido para script-timeline-focus-zone",
            },
        )
        assert fc_back.status_code == 200

        # Comprova que NENHUMA anomalia de foco órfão (document.body) foi gerada pelos modais
        summary_after = client.get("/agent/diagnostic/summary").json()
        assert summary_after["detected_anomalies_count"] == anomalies_before
    finally:
        # 4. Limpeza de projetos de teste e restauração da História Demo como ativa
        client.post("/api/projects/open", json={"filename": "demo"})
        for test_slug in ["o-enigma-das-montanhas", "o-enigma-das-montanhas-geladas", "cronicas-de-aetheria"]:
            loaded_t = state.project_service.project_repo.load_project(test_slug)
            if loaded_t is not None:
                state.project_service.project_repo.delete_project(loaded_t[0].id)

        state.project_service.save_last_project_pointer(
            state.project_service.demo_gen.ensure_demo_assets_and_project(), None
        )
        client.post("/agent/diagnostic/toggle", json={"enabled": False, "reason": "Fim dos testes de projeto"})


def test_project_management_adversarial_edge_cases_and_stem_autosave() -> None:
    # 1. Teste de Abertura de Arquivo Corrompido
    corrupt_file = Path("projects/teste_corrompido.echo.json")
    corrupt_file.write_text("{arquivo_invalido: true", encoding="utf-8")
    try:
        res = client.post("/api/projects/open", json={"filename": "teste_corrompido.echo.json"})
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is False
        assert "corrompido" in data["spoken"].lower() or "inválido" in data["spoken"].lower() or "encontrado" in data["spoken"].lower()

        # Paleta de comandos tentando abrir o corrompido
        cmd_res = client.post("/api/command", json={"command": "/abrir teste_corrompido"})
        assert cmd_res.status_code == 200
        assert cmd_res.json()["ok"] is False
    finally:
        corrupt_file.unlink(missing_ok=True)

    # 2. Paleta de comandos /abrir sem argumento
    res_abrir_vazio = client.post("/api/command", json={"command": "/abrir"})
    assert res_abrir_vazio.status_code == 200
    assert res_abrir_vazio.json()["ok"] is False
    assert "Especifique o nome do projeto" in res_abrir_vazio.json()["spoken"]

    # 3. Prevenção de Sobrescrita / Colisão ao Renomear Projeto
    try:
        # Cria Alpha e Beta
        c_alpha = client.post("/api/projects/new", json={"title": "Projeto Alpha Test"}).json()
        assert c_alpha["ok"] is True
        assert state.project_service.project_repo.load_project("projeto-alpha-test") is not None

        c_beta = client.post("/api/projects/new", json={"title": "Projeto Beta Test"}).json()
        assert c_beta["ok"] is True
        assert state.project_service.project_repo.load_project("projeto-beta-test") is not None

        # Tenta salvar Beta com o título do Alpha (renomeação conflitante)
        save_conflict = client.post("/api/projects/save", json={"title": "Projeto Alpha Test"}).json()
        assert save_conflict["ok"] is True
        # O projeto original Alpha NÃO pode ser destruído!
        assert state.project_service.project_repo.load_project("projeto-alpha-test") is not None
        # Um slug com sufixo -2 deve ser gerado para acomodar o projeto renomeado sem colisões!
        assert state.project_service.project_repo.load_project("projeto-alpha-test-2") is not None
    finally:
        for s in ["projeto-alpha-test", "projeto-beta-test", "projeto-alpha-test-2"]:
            ld = state.project_service.project_repo.load_project(s)
            if ld is not None:
                state.project_service.project_repo.delete_project(ld[0].id)

    # 4. Mutação de Parâmetros de Stem (/api/mixer/stem) e Auto-Save
    try:
        client.post("/api/projects/new", json={"title": "Projeto Mix Auto Save"})
        assert state.project_service.project_repo.load_project("projeto-mix-auto-save") is not None

        # Atualiza Ganho e Ducking da camada de MÚSICA
        stem_res = client.post(
            "/api/mixer/stem",
            json={"layer": "MUSIC", "gain_db": -7.5, "ducking_enabled": True},
        )
        assert stem_res.status_code == 200
        assert stem_res.json()["ok"] is True

        # Verifica se o registro no banco SQLite foi automaticamente salvo com o novo ganho de -7.5 dB
        loaded_mix = state.project_service.project_repo.load_project("projeto-mix-auto-save")
        assert loaded_mix is not None
        saved_disk = loaded_mix[0].model_dump()
        assert saved_disk["stems"]["MUSIC"]["gain_db"] == -7.5
        assert saved_disk["stems"]["MUSIC"]["ducking"]["enabled"] is True
    finally:
        ld_mix = state.project_service.project_repo.load_project("projeto-mix-auto-save")
        if ld_mix is not None:
            state.project_service.project_repo.delete_project(ld_mix[0].id)

    # 5. Offset Dinâmico de Fala ao Colar no Roteiro
    try:
        new_proj = client.post("/api/projects/new", json={"title": "Projeto Dynamic Offset"}).json()["project"]
        fala1_end = new_proj["acts"][0]["scenes"][0]["lines"][0]["end_ms"]  # 1300 ms

        paste_res = client.post(
            "/api/script/paste",
            json={"script_text": "ATOR: Primeira réplica.", "scene_id": "scene-1"},
        ).json()
        assert paste_res["ok"] is True
        pasted_line = paste_res["project"]["acts"][0]["scenes"][0]["lines"][1]
        assert pasted_line["start_ms"] == fala1_end + 300
    finally:
        ld_dyn = state.project_service.project_repo.load_project("projeto-dynamic-offset")
        if ld_dyn is not None:
            state.project_service.project_repo.delete_project(ld_dyn[0].id)

    # Restaura História Demo como ativa ao final
    client.post("/api/projects/open", json={"filename": "demo"})


def test_project_management_round_2_adversarial_deep_verification() -> None:
    from backend.main import AppState, BASE_DIR

    try:
        # 1. Resiliência do Startup contra corrupção em last_project (faz fallback para o último projeto real editado no SQLite)
        for bad_payload in [{"project_file": 123}, {"project_id": "proj-inexistente", "project_file": "projects/inexistente.echo.json"}]:
            state.project_service.kv_repo.set_config("last_project", bad_payload)
            boot_state = AppState(BASE_DIR)
            assert boot_state.current_project_path is not None
            assert boot_state.project.id != "proj-echosphere-demo"
            boot_state.close()

        # 2. Desambiguação de Projetos do Usuário com 'Taverna' no Título
        try:
            c_res = client.post("/api/projects/new", json={"title": "A Taverna Abandonada"}).json()
            assert c_res["ok"] is True
            assert state.project_service.project_repo.load_project("a-taverna-abandonada") is not None

            # Na listagem, o projeto do usuário NÃO pode ser is_demo=True e a História Demo built-in DEVE permanecer
            l_res = client.post("/api/command", json={"command": "/projetos"}).json()
            assert l_res["ok"] is True
            projects = l_res["projects"]
            user_item = next(p for p in projects if p["id"] == "proj-a-taverna-abandonada")
            assert user_item["is_demo"] is False
            demo_item = next(p for p in projects if p["id"] == "proj-echosphere-demo")
            assert demo_item["is_demo"] is True

            # Abrir pelo filename via REST
            open_by_file = client.post("/api/projects/open", json={"filename": "a-taverna-abandonada.echo.json"}).json()
            assert open_by_file["ok"] is True
            assert open_by_file["project"]["title"] == "A Taverna Abandonada"
            assert open_by_file["project"]["id"] != "proj-echosphere-demo"

            # Abrir via comando palette /abrir com termo taverna
            cmd_open_taverna = client.post("/api/command", json={"command": "/abrir a taverna abandonada"}).json()
            assert cmd_open_taverna["ok"] is True
            assert cmd_open_taverna["project"]["title"] == "A Taverna Abandonada"

            # Abrir demo explicitamente
            cmd_open_demo = client.post("/api/command", json={"command": "/abrir demo"}).json()
            assert cmd_open_demo["ok"] is True
            assert "Taverna do Corvo" in cmd_open_demo["project"]["title"]
        finally:
            ld_tav = state.project_service.project_repo.load_project("a-taverna-abandonada")
            if ld_tav is not None:
                state.project_service.project_repo.delete_project(ld_tav[0].id)

        # 3. Chaveamento de ID ao Salvar História Demo com Novo Título
        try:
            # Assegura que está na demo
            client.post("/api/projects/open", json={"filename": "demo"})
            # Salva renomeando
            save_ramo = client.post("/api/projects/save", json={"title": "Minha Versão Própria"}).json()
            assert save_ramo["ok"] is True
            assert save_ramo["project"]["title"] == "Minha Versão Própria"
            assert save_ramo["project"]["id"] != "proj-echosphere-demo"
            assert "minha-versao-propria" in save_ramo["project"]["id"]
            assert state.project_service.project_repo.load_project("minha-versao-propria") is not None
        finally:
            ld_ramo = state.project_service.project_repo.load_project("minha-versao-propria")
            if ld_ramo is not None:
                state.project_service.project_repo.delete_project(ld_ramo[0].id)

        # 4. Ergonomia da Paleta de Comandos: /salvar como ..., /abrir projeto ..., /novo, /projeto
        try:
            # /novo
            res_novo = client.post("/api/command", json={"command": "/novo"}).json()
            assert res_novo["ok"] is True
            assert res_novo["action"] == "PROJECT_CREATED"

            # /salvar como Contos do Crepúsculo
            res_salvar_como = client.post("/api/command", json={"command": "/salvar como Contos do Crepúsculo"}).json()
            assert res_salvar_como["ok"] is True
            assert res_salvar_como["project"]["title"] == "Contos do Crepúsculo"
            assert state.project_service.project_repo.load_project("contos-do-crepusculo") is not None

            # Volta pra demo
            client.post("/api/projects/open", json={"filename": "demo"})

            # /abrir projeto Contos do Crepúsculo
            res_abrir_proj = client.post("/api/command", json={"command": "/abrir projeto Contos do Crepúsculo"}).json()
            assert res_abrir_proj["ok"] is True
            assert res_abrir_proj["project"]["title"] == "Contos do Crepúsculo"

            # /projeto (alias singular)
            res_alias_projeto = client.post("/api/command", json={"command": "/projeto"}).json()
            assert res_alias_projeto["ok"] is True
            assert res_alias_projeto["action"] == "PROJECT_LISTED"
        finally:
            client.post("/api/projects/open", json={"filename": "demo"})
            for s_del in ["contos-do-crepusculo", "novo-projeto"]:
                ld_c = state.project_service.project_repo.load_project(s_del)
                if ld_c is not None:
                    state.project_service.project_repo.delete_project(ld_c[0].id)

        # 5. Telemetria de Modo Debug para Eventos do Frontend (PROJECT_CREATED, PROJECT_OPENED, PROJECT_LISTED)
        client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Teste Telemetria R2"})
        client.post(
            "/agent/diagnostic/event",
            json={
                "category": "PROJECT_CREATED",
                "source": "FRONTEND",
                "active_panel": "SCRIPT",
                "summary": "Novo projeto 'Teste Frontend' criado.",
                "details": {"title": "Teste Frontend"},
            },
        )
        client.post(
            "/agent/diagnostic/event",
            json={
                "category": "PROJECT_OPENED",
                "source": "FRONTEND",
                "active_panel": "SCRIPT",
                "active_element_id": "open-project-list-zone",
                "summary": "Projeto 'Teste Frontend' aberto com sucesso.",
                "details": {"title": "Teste Frontend"},
            },
        )
        client.post(
            "/agent/diagnostic/event",
            json={
                "category": "PROJECT_LISTED",
                "source": "FRONTEND",
                "active_panel": "SCRIPT",
                "summary": "5 projetos listados",
                "details": {"count": 5},
            },
        )
        summary = client.get("/agent/diagnostic/summary").json()
        categories = {e["category"] for e in summary["recent_project_events"]}
        assert "PROJECT_CREATED" in categories
        assert "PROJECT_OPENED" in categories
        assert "PROJECT_LISTED" in categories
    finally:
        client.post("/api/projects/open", json={"filename": "demo"})
        for s_del in ["contos-do-crepusculo", "novo-projeto"]:
            ld_c = state.project_service.project_repo.load_project(s_del)
            if ld_c is not None:
                state.project_service.project_repo.delete_project(ld_c[0].id)
        state.project_service.save_last_project_pointer(
            state.project_service.demo_gen.ensure_demo_assets_and_project(), None
        )
        client.post("/agent/diagnostic/toggle", json={"enabled": False, "reason": "Fim do teste R2"})


def test_project_management_round_3_concurrency_security_and_disambiguation() -> None:
    import threading
    from backend.main import AppState, BASE_DIR

    # 1. Thread Safety e Concorrência Real: Múltiplas threads salvando simultaneamente no SQLite WAL
    try:
        new_res = client.post("/api/projects/new", json={"title": "Projeto Concorrente"}).json()
        assert new_res["ok"] is True
        assert state.project_service.project_repo.load_project("projeto-concorrente") is not None

        errors = []
        def worker(thread_idx: int):
            for i in range(15):
                try:
                    res = client.post(
                        "/api/mixer/stem",
                        json={"layer": "MUSIC", "gain_db": round(-10.0 + (i % 5), 1), "ducking_enabled": True},
                    )
                    assert res.status_code == 200
                except Exception as e:
                    errors.append(e)

        threads = [threading.Thread(target=worker, args=(t,)) for t in range(4)]
        for t in threads: t.start()
        for t in threads: t.join()

        assert len(errors) == 0, f"Erros concorrentes detectados: {errors}"
        assert state.project_service.project_repo.load_project("projeto-concorrente") is not None
    finally:
        ld_conc = state.project_service.project_repo.load_project("projeto-concorrente")
        if ld_conc is not None:
            state.project_service.project_repo.delete_project(ld_conc[0].id)

    # 2. Desambiguação de Projeto com Título 'demo' vs História Demo built-in
    try:
        # Cria projeto chamado 'demo'
        c_demo = client.post("/api/projects/new", json={"title": "demo"}).json()
        assert c_demo["ok"] is True
        assert state.project_service.project_repo.load_project("demo") is not None

        # Abre via /api/projects/open com o arquivo explícito 'demo.echo.json': deve abrir o projeto do usuário!
        open_user_demo = client.post("/api/projects/open", json={"filename": "demo.echo.json"}).json()
        assert open_user_demo["ok"] is True
        assert open_user_demo["project"]["title"] == "demo"
        assert open_user_demo["filename"] == "demo.echo.json"

        # Abre com 'demo': a História Demo built-in tem prioridade total e jamais é sequestrada!
        open_demo = client.post("/api/projects/open", json={"filename": "demo"}).json()
        assert open_demo["ok"] is True
        assert "Taverna do Corvo" in open_demo["project"]["title"]

        # Abre via paleta /abrir demo: deve abrir a História Demo built-in protegida!
        cmd_user_demo = client.post("/api/command", json={"command": "/abrir demo"}).json()
        assert cmd_user_demo["ok"] is True
        assert "Taverna do Corvo" in cmd_user_demo["project"]["title"]

        # Explicitamente abrindo com proj-echosphere-demo deve sempre carregar a História Demo
        open_explicit = client.post("/api/projects/open", json={"project_id": "proj-echosphere-demo"}).json()
        assert open_explicit["ok"] is True
        assert "Taverna do Corvo" in open_explicit["project"]["title"]
    finally:
        ld_dm = state.project_service.project_repo.load_project("demo")
        if ld_dm is not None:
            state.project_service.project_repo.delete_project(ld_dm[0].id)
        state.project_service.save_last_project_pointer(
            state.project_service.demo_gen.ensure_demo_assets_and_project(), None
        )

    # Agora que o registro demo do usuário não existe mais, /abrir demo deve carregar a História Demo built-in
    cmd_fallback_demo = client.post("/api/command", json={"command": "/abrir demo"}).json()
    assert cmd_fallback_demo["ok"] is True
    assert "Taverna do Corvo" in cmd_fallback_demo["project"]["title"]

    # 3. Segurança contra Path Traversal em /api/projects/open
    open_traversal = client.post("/api/projects/open", json={"filename": "../package.json"}).json()
    assert open_traversal["ok"] is False
    assert "não encontrado" in open_traversal["spoken"].lower()

    # 4. Desambiguação de Título Exato vs Substring de Stem
    try:
        c1 = client.post("/api/projects/new", json={"title": "Meu Projeto Especial"}).json()
        assert c1["ok"] is True
        c2 = client.post("/api/projects/new", json={"title": "Projeto"}).json()
        assert c2["ok"] is True

        # /abrir Projeto deve abrir exatamente 'Projeto' e não 'Meu Projeto Especial'
        cmd_open_simples = client.post("/api/command", json={"command": "/abrir Projeto"}).json()
        assert cmd_open_simples["ok"] is True
        assert cmd_open_simples["project"]["title"] == "Projeto"

        # /abrir Especial deve abrir 'Meu Projeto Especial'
        cmd_open_especial = client.post("/api/command", json={"command": "/abrir Especial"}).json()
        assert cmd_open_especial["ok"] is True
        assert cmd_open_especial["project"]["title"] == "Meu Projeto Especial"
    finally:
        for s_del in ["meu-projeto-especial", "projeto"]:
            ld_p = state.project_service.project_repo.load_project(s_del)
            if ld_p is not None:
                state.project_service.project_repo.delete_project(ld_p[0].id)

    # 5. Segurança contra Path Traversal em last_project (rejeita traversal e abre o último projeto real no SQLite)
    try:
        state.project_service.kv_repo.set_config("last_project", {"project_file": "../../package.json"})
        safe_boot = AppState(BASE_DIR)
        assert safe_boot.current_project_path is not None
        assert safe_boot.project.id != "proj-echosphere-demo"
        safe_boot.close()
    finally:
        client.post("/api/projects/open", json={"filename": "demo"})


def test_milestone_1_audio_split_monitoring_earcons_and_diagnostic_simulation() -> None:
    import json
    import time
    import urllib.request
    import numpy as np

    # 1. Test GET /api/audio/devices
    res = client.get("/api/audio/devices")
    assert res.status_code == 200
    data = res.json()
    assert "devices" in data
    assert len(data["devices"]) >= 1

    # 2. Test POST /api/audio/split-monitoring
    split_res = client.post(
        "/api/audio/split-monitoring",
        json={
            "enabled": True,
            "main_device_id": 0,
            "monitor_device_id": 1 if len(data["devices"]) > 1 else 0,
        },
    )
    assert split_res.status_code == 200
    assert split_res.json()["split_monitoring_enabled"] is True
    assert state.audio_engine.split_monitoring_enabled is True

    # 3. Earcons synthesis and playback wiring
    marker_buf = state.audio_engine.synthesize_earcon("marker")
    boundary_buf = state.audio_engine.synthesize_earcon("boundary")
    clipping_buf = state.audio_engine.synthesize_earcon("clipping")
    assert marker_buf.shape[0] == int(state.audio_engine.sr * 0.03)
    assert boundary_buf.shape == marker_buf.shape
    assert clipping_buf.shape == marker_buf.shape
    played = state.audio_engine.play_earcon("clipping")
    assert played.shape == clipping_buf.shape

    # 4. Simulation endpoint & Rule 2: silent P key micro-listening
    sim_res = client.post(
        "/agent/diagnostic/simulate",
        json={
            "steps": [
                {"action": "KEY", "key": "ArrowDown", "active_panel": "SCRIPT"},
                {"action": "KEY", "key": "P", "active_panel": "SCRIPT"},
                {"action": "FOCUS", "target_id": "document.body", "active_panel": "SCRIPT"},
                {"action": "KEY", "key": "UnrecognizedKey999", "active_panel": "SCRIPT"},
            ],
            "record_in_flight_recorder": True,
        },
    )
    assert sim_res.status_code == 200
    sim_data = sim_res.json()
    assert sim_data["ok"] is True
    assert sim_data["total_steps"] == 4
    # Rule 2: P key is silent
    assert sim_data["results"][1]["spoken"] == ""
    # Orphan focus anomaly
    assert any("FOCO ÓRFÃO" in a for a in sim_data["results"][2]["anomalies"])
    # Unhandled key anomaly
    assert any("não tratada" in a for a in sim_data["results"][3]["anomalies"])

    # 5. API key masking in JSONL session logs
    client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Teste de mascaramento"})
    raw_key = "sk_live_verysecretkey_12345678"
    client.post(
        "/agent/diagnostic/event",
        json={
            "category": "AUTH",
            "source": "FRONTEND",
            "active_panel": "SETTINGS",
            "summary": f"Configurada chave {raw_key}",
            "details": {"api_key": raw_key},
        },
    )
    summary = client.get("/agent/diagnostic/summary").json()
    assert Path(summary["log_file_path"]).exists()
    log_txt = state.telemetry.get_session_log_text()
    assert raw_key not in log_txt
    assert "sk_l...5678" in log_txt

    # 6. Secondary port 8766 inspection daemon lifecycle
    toggle_on = client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Teste 8766"})
    assert toggle_on.status_code == 200
    time.sleep(0.1)
    req = urllib.request.Request("http://127.0.0.1:8766/health")
    with urllib.request.urlopen(req, timeout=3.0) as resp:
        assert resp.status == 200
        assert json.loads(resp.read().decode("utf-8"))["port"] == 8766

    toggle_off = client.post("/agent/diagnostic/toggle", json={"enabled": False, "reason": "Fim do teste"})
    assert toggle_off.status_code == 200
    time.sleep(0.1)





