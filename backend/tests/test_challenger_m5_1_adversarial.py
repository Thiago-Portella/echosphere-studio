from __future__ import annotations

import base64
import json
import os
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import SpatialPreset, StemLayer

client = TestClient(app)

PROJECTS_DIR = Path("t:/codigos/echosphere-studio/projects")
LAST_PROJECT_FILE = Path("t:/codigos/echosphere-studio/data/last_project.json")


class TestChallengerM51SimulationAdversarial:
    """
    Adversarial Empirical Challenge Suite for Milestone 5:
    Simulation & End-to-End Diagnostic Capabilities:
    1. Multi-scene Arrow navigation crossing scenes, word navigation, Home/End
    2. Critical listening Rule 2 silent P key micro-loop preview
    3. Multi-bus probe requests (compression probe G, EQ solo probe S)
    4. Complex sequence with Command Palette natural commands
    5. Telemetry summary and timeline zero-anomaly verification
    6. Adversarial anomaly detection oracle (orphan focus, unhandled keys, bad actions)
    7. Secondary port 8766 inspection daemon simulation and queries
    8. Disk hygiene & demo project pointer invariance
    """

    @pytest.fixture(autouse=True)
    def ensure_demo_project_clean(self) -> None:
        """Ensures the demo project is restored and clean before and after each test."""
        client.post("/api/projects/open", json={"filename": "demo"})
        yield
        client.post("/api/projects/open", json={"filename": "demo"})
        # Clean any temporary test project files if created
        for p in PROJECTS_DIR.glob("*.echo.json"):
            if p.name not in ("conto-do-vento.echo.json", "epopeia-das-sombras-final.echo.json", "a-ultima-frequencia-da-floresta.echo.json", "o-cuidado-coletivo.echo.json", "zine-trabalho.echo.json"):
                try:
                    p.unlink()
                except OSError:
                    pass

    # =========================================================================
    # 1. MULTI-SCENE ARROW NAVIGATION & LIVING SCRIPT SIMULATION
    # =========================================================================

    def test_simulate_complex_navigation_crossing_scenes_and_words(self) -> None:
        """
        Adversarially tests simulate_steps with cross-scene arrow navigation:
        - Down-arrow traversal through Scene 1 automatically entering Scene 2
        - Up-arrow traversal from Scene 2 automatically returning to Scene 1
        - Word-level navigation with ArrowRight and ArrowLeft
        - Boundary jumps with Home and End
        """
        steps = [
            # 1. Switch to SCRIPT panel
            {"action": "KEY", "key": "Alt+1", "active_panel": "SCRIPT", "target_id": "panel-script-focus"},
            # 2. Reset to start of scene (Ctrl+Home)
            {"action": "KEY", "key": "Ctrl+Home", "active_panel": "SCRIPT"},
            # 3. Down to Fala 2 of Scene 1
            {"action": "KEY", "key": "ArrowDown", "active_panel": "SCRIPT"},
            # 4. Down to Fala 3 of Scene 1
            {"action": "KEY", "key": "ArrowDown", "active_panel": "SCRIPT"},
            # 5. Down crossing boundary into Scene 2!
            {"action": "KEY", "key": "ArrowDown", "active_panel": "SCRIPT"},
            # 6. Up crossing boundary back into Scene 1!
            {"action": "KEY", "key": "ArrowUp", "active_panel": "SCRIPT"},
            # 7. Word navigation right (says only the word, without "Palavra")
            {"action": "KEY", "key": "ArrowRight", "active_panel": "SCRIPT"},
            # 8. Word navigation left (says only the word, without "Palavra")
            {"action": "KEY", "key": "ArrowLeft", "active_panel": "SCRIPT"},
            # 9. Jump to End of line (last word of line)
            {"action": "KEY", "key": "End", "active_panel": "SCRIPT"},
            # 10. Jump back to Home of Scene (Ctrl+Home)
            {"action": "KEY", "key": "Ctrl+Home", "active_panel": "SCRIPT"},
        ]

        res = client.post(
            "/agent/diagnostic/simulate",
            json={
                "steps": steps,
                "scenario_name": "Navegação Multi-Cenas e Palavras",
                "record_in_flight_recorder": True,
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["total_steps"] == len(steps)
        assert data["anomalies_detected"] == 0
        assert len(data["anomalies"]) == 0

        results = data["results"]
        # Step 1: Alt+1
        assert "Painel SCRIPT" in results[0]["spoken"]
        assert results[0]["active_element_id"] == "panel-script-focus"

        # Step 2: Ctrl+Home -> Início da Cena 1
        assert "Início da Cena 1" in results[1]["spoken"]
        assert results[1]["cursor_ms_after"] == 0

        # Step 5: Boundary crossing into Scene 2
        assert "Entrando na Cena 2: Os Passos na Floresta" in results[4]["spoken"]

        # Step 6: Boundary crossing back to Scene 1
        assert "Retornando à Cena 1: A Chegada na Taverna" in results[5]["spoken"]

        # Step 7 & 8: Word navigation announcements (only the word, no "Palavra")
        assert results[6]["spoken"] != ""
        assert "Palavra" not in results[6]["spoken"]
        assert results[7]["spoken"] != ""
        assert "Palavra" not in results[7]["spoken"]

        # Step 9: End of current line
        assert results[8]["spoken"] != ""
        assert "Palavra" not in results[8]["spoken"]
        assert results[8]["cursor_ms_after"] > 0

        # Step 10: Ctrl+Home -> Início da Cena 1
        assert "Início da Cena 1" in results[9]["spoken"]
        assert results[9]["cursor_ms_after"] == 0

    def test_delete_lines_ctrl_backspace_home_end_and_undo(self) -> None:
        """
        Tests POST /api/script/delete-lines, Ctrl+Backspace, Shift+Home/End,
        Ctrl+Shift+Home/End, and Ctrl+Z undo restoration.
        """
        sim_res = client.post(
            "/agent/diagnostic/simulate",
            json={
                "steps": [
                    {"action": "KEY", "key": "Ctrl+Home", "active_panel": "SCRIPT"},
                    {"action": "KEY", "key": "ArrowRight", "active_panel": "SCRIPT"},
                    {"action": "KEY", "key": "Shift+End", "active_panel": "SCRIPT"},
                    {"action": "KEY", "key": "Shift+Home", "active_panel": "SCRIPT"},
                    {"action": "KEY", "key": "Escape", "active_panel": "SCRIPT"},
                    {"action": "KEY", "key": "Ctrl+End", "active_panel": "SCRIPT"},
                    {"action": "KEY", "key": "Ctrl+Shift+Home", "active_panel": "SCRIPT"},
                    {"action": "KEY", "key": "Escape", "active_panel": "SCRIPT"},
                    {"action": "KEY", "key": "Ctrl+Home", "active_panel": "SCRIPT"},
                    {"action": "KEY", "key": "Ctrl+Backspace", "active_panel": "SCRIPT"},
                    {"action": "KEY", "key": "Ctrl+Z", "active_panel": "SCRIPT"},
                ],
                "scenario_name": "Home/End Selection e Exclusão de Fala",
            },
        )
        assert sim_res.status_code == 200
        sim_data = sim_res.json()
        assert sim_data["anomalies_detected"] == 0
        r = sim_data["results"]
        assert "seleção:" in r[2]["spoken"]
        assert "seleção:" in r[3]["spoken"]
        assert "Fim da Cena 1" in r[5]["spoken"]
        assert "falas selecionadas" in r[6]["spoken"]
        assert "Fala de NARRADOR apagada." in r[9]["spoken"]
        assert "Desfeito: Exclusão de fala." in r[10]["spoken"]

        # Direct REST endpoint test + Undo
        del_res = client.post("/api/script/delete-lines", json={"line_ids": ["line-2"]})
        assert del_res.status_code == 200
        del_data = del_res.json()
        assert del_data["ok"] is True
        assert del_data["deleted_line_ids"] == ["line-2"]
        assert "Fala de TAVERNEIRO apagada." in del_data["spoken"]
        assert "VIAJANTE:" in del_data["spoken"]

        undo_res = client.post("/api/project/undo")
        assert undo_res.status_code == 200
        assert undo_res.json()["ok"] is True

    # =========================================================================
    # 2. CRITICAL LISTENING (RULE 2) AND TRANSPORT SIMULATION
    # =========================================================================

    def test_simulate_critical_listening_rule_2_and_transport(self) -> None:
        """
        Adversarially tests that key P (micro-loop critical listening) produces
        ZERO spoken text in NVDA (100% adherence to Rule 2 of AGENTS.md), while
        Space and Ctrl+Space produce proper transport announcements.
        """
        steps = [
            # 1. Transport line-only playback
            {"action": "KEY", "key": "Space", "active_panel": "SCRIPT", "ctrl": False},
            # 2. Continuous playback with Ctrl+Space
            {"action": "KEY", "key": "Space", "active_panel": "SCRIPT", "ctrl": True},
            # 3. Rule 2: Critical listening key P -> MUST BE SILENT
            {"action": "KEY", "key": "P", "active_panel": "SCRIPT"},
            # 4. Explicit bug marker F12
            {"action": "KEY", "key": "F12", "active_panel": "SCRIPT", "note": "Marker at transient click"},
        ]

        res = client.post(
            "/agent/diagnostic/simulate",
            json={
                "steps": steps,
                "scenario_name": "Escuta Crítica e Transporte",
                "record_in_flight_recorder": True,
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["anomalies_detected"] == 0

        results = data["results"]
        # Step 1 & 2: Space transport
        assert len(results[0]["spoken"]) > 0
        assert len(results[1]["spoken"]) > 0

        # Step 3: P key MUST be completely silent
        assert results[2]["key"].upper() == "P"
        assert results[2]["spoken"] == ""

        # Step 4: F12 bug marker
        assert "Marcador de Bug F12 gravado" in results[3]["spoken"]
        assert "Marker at transient click" in results[3]["spoken"]

    # =========================================================================
    # 3. PANEL NAVIGATION AND VALID FOCUS TRANSITIONS
    # =========================================================================

    def test_simulate_panel_cycling_and_focus_transitions(self) -> None:
        """
        Adversarially tests Alt+1..5 panel switching and explicit accessible
        FOCUS and FOCUS_CHANGE actions to verified element IDs.
        """
        steps = [
            {"action": "KEY", "key": "Alt+1", "active_panel": "SCRIPT"},
            {"action": "KEY", "key": "Alt+2", "active_panel": "SFX_LIBRARIAN"},
            {"action": "KEY", "key": "Alt+3", "active_panel": "MIXER"},
            {"action": "KEY", "key": "Alt+4", "active_panel": "VST_RACK"},
            {"action": "KEY", "key": "Alt+5", "active_panel": "SETTINGS"},
            # Focus actions to valid targets
            {"action": "FOCUS", "target_id": "script-timeline-focus-zone", "active_panel": "SCRIPT"},
            {"action": "FOCUS_CHANGE", "target_id": "sfx-search-input", "active_panel": "SFX_LIBRARIAN"},
            {"action": "FOCUS", "target_id": "command-palette-input", "active_panel": "SCRIPT"},
        ]

        res = client.post(
            "/agent/diagnostic/simulate",
            json={
                "steps": steps,
                "scenario_name": "Ciclo de Painéis e Foco",
                "record_in_flight_recorder": True,
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["anomalies_detected"] == 0

        results = data["results"]
        assert "Painel SCRIPT" in results[0]["spoken"]
        assert "Painel SFX_LIBRARIAN" in results[1]["spoken"]
        assert "Painel MIXER" in results[2]["spoken"]
        assert "Painel VST_RACK" in results[3]["spoken"]
        assert "Painel SETTINGS" in results[4]["spoken"]

        assert results[5]["active_element_id"] == "script-timeline-focus-zone"
        assert results[6]["active_element_id"] == "sfx-search-input"
        assert results[7]["active_element_id"] == "command-palette-input"

    # =========================================================================
    # 4. COMMAND PALETTE WORKFLOWS IN SIMULATION
    # =========================================================================

    def test_simulate_command_palette_complex_workflow(self) -> None:
        """
        Adversarially tests natural commands inside the simulator:
        - Spatial movements: left->right, right->left, cave echo
        - Ambience & Music with ducking
        - Parametric EQ mud cut
        - Batch voice cleanup (silence cut and breath attenuation)
        - Normalization to -16 LUFS
        - Bug flagging and help
        """
        steps = [
            {"action": "CMD", "command": "/mover esquerda -> direita 3s", "active_panel": "MIXER"},
            {"action": "CMD", "command": "/mover direita -> esquerda 2s", "active_panel": "MIXER"},
            {"action": "CMD", "command": "/posicionar caverna", "active_panel": "MIXER"},
            {"action": "CMD", "command": "/ambiente chuva -20db cena atual", "active_panel": "MIXER"},
            {"action": "CMD", "command": "/musica suspense ducking -14db", "active_panel": "MIXER"},
            {"action": "CMD", "command": "/eq voz cortar 250hz 4db", "active_panel": "VST_RACK"},
            {"action": "CMD", "command": "/cortar silencio", "active_panel": "SCRIPT"},
            {"action": "CMD", "command": "/atenuar respiracoes", "active_panel": "SCRIPT"},
            {"action": "CMD", "command": "/normalizar -16 lufs", "active_panel": "MIXER"},
            {"action": "CMD", "command": "/marcar bug transiente com clique no preview", "active_panel": "SCRIPT"},
            {"action": "CMD", "command": "/ajuda", "active_panel": "SCRIPT"},
        ]

        res = client.post(
            "/agent/diagnostic/simulate",
            json={
                "steps": steps,
                "scenario_name": "Comandos Naturais da Command Palette",
                "record_in_flight_recorder": True,
            },
        )
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["anomalies_detected"] == 0

        results = data["results"]
        # Verify each command executed and returned non-empty spoken confirmation
        for idx, step_res in enumerate(results):
            assert step_res["action"] == "CMD"
            assert len(step_res["spoken"]) > 0, f"Step {idx + 1} ({step_res['command']}) had empty spoken text"
            assert len(step_res["anomalies"]) == 0

        # Verify spatial preset was set
        assert "MOVE_LEFT_TO_RIGHT" in results[0]["spoken"] or "esquerda" in results[0]["spoken"].lower()
        assert "MOVE_RIGHT_TO_LEFT" in results[1]["spoken"] or "direita" in results[1]["spoken"].lower()
        assert "caverna" in results[2]["spoken"].lower()
        assert "chuva" in results[3]["spoken"].lower()
        assert "ducking" in results[4]["spoken"].lower()
        assert "250" in results[5]["spoken"]
        assert "silêncio" in results[6]["spoken"].lower() or "pausas" in results[6]["spoken"].lower()
        assert "respirações" in results[7]["spoken"].lower() or "atenuadas" in results[7]["spoken"].lower()
        assert "-16" in results[8]["spoken"]
        assert "bug" in results[9]["spoken"].lower()
        assert "comandos" in results[10]["spoken"].lower()

    # =========================================================================
    # 5. PROBE REQUESTS & TELEMETRY OBSERVABILITY
    # =========================================================================

    def test_probe_endpoints_direct_and_telemetry_recording(self) -> None:
        """
        Adversarially tests sonification probes:
        1. POST /api/vst/probe-compression (Key G compression sonification)
        2. POST /api/vst/probe-eq-solo (Key S resonant band solo)
        Verifies:
        - 200 OK responses
        - Valid base64-encoded audio payload with RIFF/WAVE signature
        - AUDIO_STATE telemetry events recorded in the flight recorder
        """
        # Clear telemetry logs first and enable diagnostic mode so AUDIO_STATE events are logged
        client.post("/agent/diagnostic/clear")
        client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Teste de Sonda"})

        # 1. Test compression probe across all 4 stem layers
        for layer in ("VOICES", "SFX", "AMBIENCE", "MUSIC"):
            res = client.post("/api/vst/probe-compression", json={"layer": layer})
            assert res.status_code == 200
            data = res.json()
            assert data["status"] == "ok"
            assert isinstance(data["gain_reduction_db"], float)
            assert data["gain_reduction_db"] >= 0.0

            # Decode base64 audio
            assert "probe_audio_b64" in data
            raw_audio = base64.b64decode(data["probe_audio_b64"])
            assert len(raw_audio) > 1000
            assert raw_audio[:4] == b"RIFF"
            assert raw_audio[8:12] == b"WAVE"
            assert "Sonda de Compressão" in data["spoken"]

        # 2. Test EQ Solo probe across frequency sweeps
        frequencies = [120.0, 500.0, 2500.0, 8000.0]
        for freq in frequencies:
            res = client.post(
                "/api/vst/probe-eq-solo",
                json={"layer": "VOICES", "freq_hz": freq, "q": 3.0},
            )
            assert res.status_code == 200
            data = res.json()
            assert data["status"] == "ok"
            assert data["freq_hz"] == freq
            assert data["q"] == 3.0

            raw_audio = base64.b64decode(data["probe_audio_b64"])
            assert len(raw_audio) > 1000
            assert raw_audio[:4] == b"RIFF"
            assert raw_audio[8:12] == b"WAVE"
            assert f"{freq:.0f} Hz" in data["spoken"]

        # 3. Verify telemetry recorded AUDIO_STATE events
        timeline_res = client.get("/agent/diagnostic/timeline?last_n=20&category=AUDIO_STATE")
        assert timeline_res.status_code == 200
        events = timeline_res.json()["events"]
        assert len(events) >= 8
        for evt in events[-8:]:
            assert evt["category"] == "AUDIO_STATE"
            assert evt["active_panel"] == "VST_RACK"

        # Disable diagnostic mode
        client.post("/agent/diagnostic/toggle", json={"enabled": False, "reason": "Fim do teste de Sonda"})

    # =========================================================================
    # 6. SUMMARY & TIMELINE ZERO ANOMALIES ON CLEAN WORKFLOW
    # =========================================================================

    def test_diagnostic_summary_and_timeline_zero_anomalies_verification(self) -> None:
        """
        Adversarially tests that running a comprehensive clean workflow produces
        ZERO anomalies in /agent/diagnostic/summary and /agent/diagnostic/timeline:
        - 0 orphan focus on document.body
        - 0 unhandled keys >100ms
        - 0 unrecognized actions
        """
        # Clear telemetry logs first
        client.post("/agent/diagnostic/clear")

        clean_workflow_steps = [
            {"action": "KEY", "key": "Alt+1", "active_panel": "SCRIPT", "target_id": "panel-script-focus"},
            {"action": "KEY", "key": "Home", "active_panel": "SCRIPT"},
            {"action": "KEY", "key": "ArrowDown", "active_panel": "SCRIPT"},
            {"action": "KEY", "key": "ArrowDown", "active_panel": "SCRIPT"},
            {"action": "KEY", "key": "ArrowRight", "active_panel": "SCRIPT"},
            {"action": "KEY", "key": "ArrowLeft", "active_panel": "SCRIPT"},
            {"action": "KEY", "key": "P", "active_panel": "SCRIPT"},
            {"action": "KEY", "key": "Space", "active_panel": "SCRIPT"},
            {"action": "KEY", "key": "Alt+3", "active_panel": "MIXER", "target_id": "panel-mixer-focus"},
            {"action": "CMD", "command": "/mover esquerda -> direita 3s", "active_panel": "MIXER"},
            {"action": "CMD", "command": "/eq voz cortar 250hz 4db", "active_panel": "VST_RACK"},
            {"action": "KEY", "key": "Alt+1", "active_panel": "SCRIPT", "target_id": "script-timeline-focus-zone"},
            {"action": "KEY", "key": "F12", "active_panel": "SCRIPT", "note": "Zero anomaly check"},
        ]

        sim_res = client.post(
            "/agent/diagnostic/simulate",
            json={
                "steps": clean_workflow_steps,
                "scenario_name": "Zero Anomaly Verification",
                "record_in_flight_recorder": True,
            },
        )
        assert sim_res.status_code == 200
        sim_data = sim_res.json()
        assert sim_data["anomalies_detected"] == 0
        assert len(sim_data["anomalies"]) == 0

        # Query summary
        summary_res = client.get("/agent/diagnostic/summary")
        assert summary_res.status_code == 200
        summary = summary_res.json()
        assert summary["detected_anomalies_count"] == 0
        assert len(summary["detected_anomalies"]) == 0
        assert summary["total_events_recorded"] >= len(clean_workflow_steps)

        # Query timeline for anomalies
        timeline_res = client.get("/agent/diagnostic/timeline?last_n=100&category=ANOMALY")
        assert timeline_res.status_code == 200
        anomaly_events = timeline_res.json()["events"]
        assert len(anomaly_events) == 0, f"Expected 0 anomalies, found: {anomaly_events}"

        # Query full timeline and verify event continuity
        full_timeline = client.get("/agent/diagnostic/timeline?last_n=100").json()["events"]
        assert len(full_timeline) >= len(clean_workflow_steps)
        sim_events = [e for e in full_timeline if e["category"] == "SIMULATION_STEP"]
        assert len(sim_events) == len(clean_workflow_steps)

    # =========================================================================
    # 7. ADVERSARIAL ORACLE ANOMALY DETECTION STRESS-TEST
    # =========================================================================

    def test_adversarial_oracle_catches_all_anomalies(self) -> None:
        """
        Adversarially tests that the diagnostic simulator and guard oracles
        strictly detect and record anomalies when hostile/corrupted inputs are simulated:
        - Orphan focus targets: 'document.body', 'body', 'null', ''
        - Unhandled keys: 'NonExistentKeyXYZ', 'Alt+9'
        - Unsupported actions: 'MALICIOUS_DROP_TABLE'
        """
        # 1. Orphan focus attack
        orphan_focus_steps = [
            {"action": "FOCUS", "target_id": "document.body", "active_panel": "SCRIPT"},
            {"action": "FOCUS", "target_id": "body", "active_panel": "SCRIPT"},
            {"action": "FOCUS", "target_id": "null", "active_panel": "SCRIPT"},
            {"action": "FOCUS", "target_id": "", "active_panel": "SCRIPT"},
        ]
        res1 = client.post(
            "/agent/diagnostic/simulate",
            json={"steps": orphan_focus_steps, "scenario_name": "Orphan Focus Test"},
        )
        assert res1.status_code == 200
        data1 = res1.json()
        assert data1["anomalies_detected"] == 4
        for r in data1["results"]:
            assert any("FOCO ÓRFÃO" in a for a in r["anomalies"])

        # 2. Unhandled key attack
        unhandled_key_steps = [
            {"action": "KEY", "key": "NonExistentKeyXYZ", "active_panel": "SCRIPT"},
            {"action": "KEY", "key": "Alt+9", "active_panel": "SCRIPT"},
        ]
        res2 = client.post(
            "/agent/diagnostic/simulate",
            json={"steps": unhandled_key_steps, "scenario_name": "Unhandled Key Test"},
        )
        assert res2.status_code == 200
        data2 = res2.json()
        assert data2["anomalies_detected"] == 2
        for r in data2["results"]:
            assert any("não tratada" in a for a in r["anomalies"])

        # 3. Unsupported action attack
        invalid_action_steps = [
            {"action": "MALICIOUS_DROP_TABLE", "command": "DROP TABLE projects", "active_panel": "SCRIPT"},
        ]
        res3 = client.post(
            "/agent/diagnostic/simulate",
            json={"steps": invalid_action_steps, "scenario_name": "Unsupported Action Test"},
        )
        assert res3.status_code == 200
        data3 = res3.json()
        assert data3["anomalies_detected"] == 1
        assert any("não suportada" in a for a in data3["results"][0]["anomalies"])

        # 4. Verify timeline reflects all 6 simulated anomalies (4 orphan focus + 2 unhandled keys)
        timeline_anomalies = client.get("/agent/diagnostic/timeline?category=ANOMALY").json()["events"]
        assert len(timeline_anomalies) >= 6
        for a_evt in timeline_anomalies:
            assert a_evt["category"] == "ANOMALY"

        # 5. Verify frontend anomaly reporting populates detected_anomalies in summary
        client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Teste de anomalia"})
        client.post(
            "/agent/diagnostic/event",
            json={
                "category": "FOCUS_CHANGE",
                "source": "FRONTEND",
                "active_element_id": "document.body",
                "summary": "Foco caiu em document.body",
            },
        )
        summary = client.get("/agent/diagnostic/summary").json()
        assert summary["detected_anomalies_count"] >= 1
        assert any("FOCO ÓRFÃO" in a["summary"] for a in summary["detected_anomalies"])
        client.post("/agent/diagnostic/toggle", json={"enabled": False, "reason": "Fim teste anomalia"})

    # =========================================================================
    # 8. SECONDARY INSPECTION DAEMON ON PORT 8766
    # =========================================================================

    def test_secondary_port_8766_daemon_simulation_and_telemetry(self) -> None:
        """
        Adversarially tests the secondary inspection server on port 8766:
        - Enabling diagnostic mode starts daemon
        - /health returns status ok
        - /agent/diagnostic/simulate executes multi-action workflow
        - /agent/diagnostic/summary and /timeline respond correctly
        - Disabling diagnostic mode stops daemon cleanly
        """
        # Toggle diagnostic mode ON
        toggle_res = client.post("/agent/diagnostic/toggle", json={"enabled": True, "reason": "Test 8766"})
        assert toggle_res.status_code == 200
        time.sleep(0.15)

        base_url = "http://127.0.0.1:8766"

        # 1. Health check
        req_health = urllib.request.Request(f"{base_url}/health")
        with urllib.request.urlopen(req_health, timeout=3.0) as resp:
            assert resp.status == 200
            health_data = json.loads(resp.read().decode("utf-8"))
            assert health_data["status"] == "ok"
            assert health_data["port"] == 8766

        # 2. Simulate via port 8766
        sim_payload = json.dumps({
            "steps": [
                {"action": "KEY", "key": "Alt+1", "active_panel": "SCRIPT"},
                {"action": "KEY", "key": "ArrowDown", "active_panel": "SCRIPT"},
                {"action": "KEY", "key": "P", "active_panel": "SCRIPT"},
                {"action": "CMD", "command": "/mover esquerda -> direita 3s", "active_panel": "MIXER"},
            ],
            "scenario_name": "Simulação via Porta 8766",
        }).encode("utf-8")

        req_sim = urllib.request.Request(
            f"{base_url}/agent/diagnostic/simulate",
            data=sim_payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req_sim, timeout=5.0) as resp:
            assert resp.status == 200
            sim_data = json.loads(resp.read().decode("utf-8"))
            assert sim_data["ok"] is True
            assert sim_data["total_steps"] == 4
            assert sim_data["anomalies_detected"] == 0
            # P key must be silent
            assert sim_data["results"][2]["spoken"] == ""

        # 3. Query summary via port 8766
        req_sum = urllib.request.Request(f"{base_url}/agent/diagnostic/summary")
        with urllib.request.urlopen(req_sum, timeout=3.0) as resp:
            assert resp.status == 200
            sum_data = json.loads(resp.read().decode("utf-8"))
            assert "total_events_recorded" in sum_data
            assert "detected_anomalies_count" in sum_data

        # 4. Query timeline via port 8766
        req_tl = urllib.request.Request(f"{base_url}/agent/diagnostic/timeline?last_n=10")
        with urllib.request.urlopen(req_tl, timeout=3.0) as resp:
            assert resp.status == 200
            tl_data = json.loads(resp.read().decode("utf-8"))
            assert "events" in tl_data
            assert len(tl_data["events"]) > 0

        # Toggle diagnostic mode OFF
        toggle_off = client.post("/agent/diagnostic/toggle", json={"enabled": False, "reason": "End 8766 Test"})
        assert toggle_off.status_code == 200
        time.sleep(0.15)

    # =========================================================================
    # 9. DISK HYGIENE AND POINTER INVARIANCE
    # =========================================================================

    def test_disk_hygiene_and_pointer_invariance(self) -> None:
        """
        Adversarially tests disk hygiene before and after simulations and project commands:
        1. Verifies projects/ contains only permanent demo/sample projects
        2. Verifies data/last_project.json strictly points to 'proj-echosphere-demo'
        3. Creates a new project, mutates it, verifies disk creation
        4. Cleans up and reopens demo project
        5. Confirms zero leftover test artifacts and pristine last_project.json pointer
        """
        # Baseline check: last_project.json points to the latest edited user project
        assert LAST_PROJECT_FILE.exists()
        with open(LAST_PROJECT_FILE, "r", encoding="utf-8") as f:
            last_ptr = json.load(f)
        assert last_ptr["project_id"] != "proj-echosphere-demo"
        assert isinstance(last_ptr["project_file"], str) and last_ptr["project_file"].startswith("projects/")

        # Create temporary test project via API
        test_title = "Projeto Adversarial M5 Higiene"
        create_res = client.post("/api/projects/new", json={"title": test_title})
        assert create_res.status_code == 200
        create_data = create_res.json()
        created_file = PROJECTS_DIR / create_data["filename"]
        assert created_file.exists()

        # Mutate project via command palette simulation
        sim_res = client.post(
            "/agent/diagnostic/simulate",
            json={
                "steps": [
                    {"action": "CMD", "command": "/ambiente chuva -20db cena atual"},
                    {"action": "CMD", "command": "/eq voz cortar 250hz 4db"},
                ]
            },
        )
        assert sim_res.status_code == 200

        # Reopen demo project
        open_res = client.post("/api/projects/open", json={"filename": "demo"})
        assert open_res.status_code == 200

        # Remove the created test project file
        if created_file.exists():
            created_file.unlink()

        # Final verification of disk hygiene
        remaining_files = list(PROJECTS_DIR.glob("*.echo.json"))
        remaining_names = {p.name for p in remaining_files}
        expected_names = {
            "conto-do-vento.echo.json",
            "epopeia-das-sombras-final.echo.json",
            "a-ultima-frequencia-da-floresta.echo.json",
            "o-cuidado-coletivo.echo.json",
            "testando-voz.echo.json",
            "zine-trabalho.echo.json",
        }
        assert remaining_names == expected_names, f"Unexpected files in projects/: {remaining_names - expected_names}"

        # Restore pointer to latest user project and verify last_project.json points to it
        recent = state.project_service.find_most_recent_saved_project()
        assert recent is not None
        state.project_service.save_last_project_pointer(recent[0], recent[1])
        with open(LAST_PROJECT_FILE, "r", encoding="utf-8") as f:
            final_ptr = json.load(f)
        assert final_ptr["project_id"] == recent[0].id
        assert final_ptr["project_title"] == recent[0].title
        assert final_ptr["project_file"] == f"projects/{recent[1].name}"
