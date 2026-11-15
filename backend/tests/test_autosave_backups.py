from __future__ import annotations

import json
import shutil
from pathlib import Path
from fastapi.testclient import TestClient

from backend.main import BASE_DIR, app, state

client = TestClient(app)


def _cleanup_test_artifacts(slugs: list[str]) -> None:
    for slug in slugs:
        loaded = state.project_service.project_repo.load_project(slug)
        if loaded is not None:
            state.project_service.project_repo.delete_project(loaded[0].id)
    client.post("/api/projects/open", json={"filename": "demo"})
    state.project_service._prune_orphan_backups()


def test_autosave_modes_cycling_status_and_silent_cursor_sync() -> None:
    slug = "teste-autosave-ciclo-cursor"
    _cleanup_test_artifacts([slug])
    client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Teste de Auto-Save e Backups"})
    try:
        # 1. Cria novo projeto salvo no banco SQLite
        res_new = client.post("/api/projects/new", json={"title": "Teste Autosave Ciclo Cursor"})
        assert res_new.status_code == 200
        assert res_new.json()["ok"] is True
        loaded_initial = state.project_service.project_repo.load_project(slug)
        assert loaded_initial is not None

        # 2. Consulta status inicial do auto-save (IMMEDIATE por padrão)
        st_res = client.get("/api/projects/autosave/status")
        assert st_res.status_code == 200
        st_data = st_res.json()
        assert st_data["ok"] is True
        assert st_data["enabled"] is True
        assert st_data["interval_sec"] == 0
        assert st_data["mode"] == "IMMEDIATE"

        # 3. Cicla modos para frente (+1) e para trás (-1)
        cyc_fwd = client.post("/api/projects/autosave/config", json={"direction": 1, "active_panel": "SETTINGS"})
        assert cyc_fwd.status_code == 200
        assert cyc_fwd.json()["mode"] == "INTERVAL_15S"
        assert cyc_fwd.json()["interval_sec"] == 15
        assert cyc_fwd.json()["enabled"] is True

        cyc_bwd = client.post("/api/projects/autosave/config", json={"direction": -1, "active_panel": "SETTINGS"})
        assert cyc_bwd.status_code == 200
        assert cyc_bwd.json()["mode"] == "IMMEDIATE"
        assert cyc_bwd.json()["interval_sec"] == 0

        # 4. Sincronização silenciosa de cursor e preferências (POST /api/projects/autosave-state)
        # Não deve falar nada no NVDA (spoken == "") nem poluir a pilha de Ctrl+Z!
        undo_before = len(state.undo_stack)
        sync_res = client.post(
            "/api/projects/autosave-state",
            json={
                "selected_scene_id": "scene-1",
                "selected_line_id": "line-1",
                "selected_word_id": "line-1-w-1",
                "cursor_ms": 1450,
                "smart_ducking_announcements": False,
                "web_speech_fallback": True,
                "earcons_enabled": False,
                "active_panel": "SCRIPT",
            },
        )
        assert sync_res.status_code == 200
        sync_data = sync_res.json()
        assert sync_data["ok"] is True
        assert sync_data["saved"] is True
        assert sync_data["spoken"] == ""
        assert len(state.undo_stack) == undo_before

        # Verifica que o registro no banco SQLite reflete cursor_ms e preferências
        loaded_sync = state.project_service.project_repo.load_project(slug)
        assert loaded_sync is not None
        disk_payload = loaded_sync[0].model_dump()
        assert disk_payload["cursor_ms"] == 1450
        assert disk_payload["settings"]["smart_ducking_announcements"] is False
        assert disk_payload["settings"]["web_speech_fallback"] is True
        assert disk_payload["settings"]["earcons_enabled"] is False

        # 5. Desativa auto-save (modo OFF) e verifica que mutações não sobrescrevem o banco automaticamente
        off_res = client.post("/api/projects/autosave/config", json={"mode": "OFF", "active_panel": "SETTINGS"})
        assert off_res.status_code == 200
        assert off_res.json()["enabled"] is False

        upd_res = client.post(
            "/api/script/update-line",
            json={"line_id": "line-1", "text": "Texto apenas em memória sem auto-save.", "synthesize_now": False},
        )
        assert upd_res.status_code == 200
        loaded_off = state.project_service.project_repo.load_project(slug)
        assert loaded_off is not None
        disk_after_off = loaded_off[0].model_dump_json()
        assert "Texto apenas em memória sem auto-save." not in disk_after_off

        # E o autosave-state também respeita auto_save_enabled=False
        sync_off = client.post("/api/projects/autosave-state", json={"cursor_ms": 9999})
        assert sync_off.status_code == 200
        assert sync_off.json()["saved"] is False

        # 6. Reativa auto-save contínuo: deve persistir imediatamente o estado atual no banco
        on_res = client.post("/api/projects/autosave/config", json={"mode": "IMMEDIATE", "active_panel": "SETTINGS"})
        assert on_res.status_code == 200
        assert on_res.json()["enabled"] is True
        loaded_on = state.project_service.project_repo.load_project(slug)
        assert loaded_on is not None
        disk_after_on = loaded_on[0].model_dump_json()
        assert "Texto apenas em memória sem auto-save." in disk_after_on
    finally:
        client.post("/agent/diagnostic/toggle", json={"enabled": False, "reason": "Fim do teste"})
        _cleanup_test_artifacts([slug])


def test_rotational_backups_restore_undo_and_palette_commands() -> None:
    slug = "teste-backups-rotativos"
    _cleanup_test_artifacts([slug])
    client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Teste de Backups Rotativos"})
    try:
        res_new = client.post("/api/projects/new", json={"title": "Teste Backups Rotativos"})
        assert res_new.status_code == 200

        # Configura limite de 3 backups rotativos para testar poda automática
        cfg_res = client.post(
            "/api/projects/autosave/config",
            json={"mode": "IMMEDIATE", "max_backups": 3, "active_panel": "SETTINGS"},
        )
        assert cfg_res.status_code == 200
        assert cfg_res.json()["max_backups"] == 3

        # Realiza 5 mutações estruturais distintas (cada mutação arquiva a versão anterior em data/autosave_backups/<slug>/)
        versions = [
            "Versão Alfa da primeira fala.",
            "Versão Beta da primeira fala.",
            "Versão Gama da primeira fala.",
            "Versão Delta da primeira fala.",
            "Versão Épsilon final da primeira fala.",
        ]
        for txt in versions:
            r = client.post(
                "/api/script/update-line",
                json={"line_id": "line-1", "text": txt, "synthesize_now": False},
            )
            assert r.status_code == 200

        # Lista backups: deve conter exatamente 3 pontos de restauração (poda rotativa respeitada: Épsilon, Delta, Gama)
        bkp_res = client.get("/api/projects/backups")
        assert bkp_res.status_code == 200
        bkp_data = bkp_res.json()
        assert bkp_data["ok"] is True
        backups = bkp_data["backups"]
        assert len(backups) == 3

        # Restaura o ponto anterior (índice 1 -> "Versão Delta...")
        prev_bkp_id = backups[1]["backup_id"]
        restore_res = client.post(
            "/api/projects/backups/restore",
            json={"backup_id": prev_bkp_id, "active_panel": "SETTINGS"},
        )
        assert restore_res.status_code == 200
        r_data = restore_res.json()
        assert r_data["ok"] is True
        restored_line_text = r_data["project"]["acts"][0]["scenes"][0]["lines"][0]["text"]
        assert restored_line_text == "Versão Delta da primeira fala."

        # Desfaz a restauração de backup com Ctrl+Z (POST /api/project/undo) -> volta para "Versão Épsilon..."
        undo_res = client.post("/api/project/undo", json={"active_panel": "SETTINGS"})
        assert undo_res.status_code == 200
        u_data = undo_res.json()
        assert u_data["ok"] is True
        after_undo_text = u_data["project"]["acts"][0]["scenes"][0]["lines"][0]["text"]
        assert after_undo_text == "Versão Épsilon final da primeira fala."

        # Testa comandos naturais da Paleta (/autosave, /backups, /restaurar backup 1) com e sem acentos
        cmd_30s = client.post("/api/command", json={"command": "/salvamento automático 30s"})
        assert cmd_30s.status_code == 200
        assert cmd_30s.json()["action"] == "AUTOSAVE_CONFIG"
        assert cmd_30s.json()["project"]["settings"]["auto_save_interval_sec"] == 30

        cmd_cont = client.post("/api/command", json={"command": "/autosave contínuo"})
        assert cmd_cont.status_code == 200
        assert cmd_cont.json()["action"] == "AUTOSAVE_CONFIG"
        assert cmd_cont.json()["project"]["settings"]["auto_save_interval_sec"] == 0

        cmd_status = client.post("/api/command", json={"command": "/autosave"})
        assert cmd_status.status_code == 200
        assert cmd_status.json()["action"] == "AUTOSAVE_STATUS"
        assert "Salvamento Automático" in cmd_status.json()["spoken"]

        cmd_bkps = client.post("/api/command", json={"command": "/pontos de restauração"})
        assert cmd_bkps.status_code == 200
        assert cmd_bkps.json()["action"] == "PROJECT_BACKUPS_LISTED"
        assert "ponto(s) de restauração" in cmd_bkps.json()["spoken"]

        cmd_rest = client.post("/api/command", json={"command": "/restaurar backup 2"})
        assert cmd_rest.status_code == 200
        assert cmd_rest.json()["action"] == "PROJECT_BACKUP_RESTORED"
    finally:
        client.post("/agent/diagnostic/toggle", json={"enabled": False, "reason": "Fim do teste"})
        _cleanup_test_artifacts([slug])
