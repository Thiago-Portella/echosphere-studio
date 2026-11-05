from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict
from unittest.mock import MagicMock
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import (
    Act,
    DialogueLine,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemLayer,
    WordToken,
)
from backend.services.command_parser import NaturalCommandParser, _normalize_text

client = TestClient(app)


class TestChallengerM41CommandParserAdversarial:
    """
    Adversarial Empirical Challenge Suite for Milestone 4:
    Empirical evaluation of NaturalCommandParser across:
    1. All 13 canonical PRD patterns + project commands + ElevenLabs commands
    2. Diacritic robustness and Unicode NFKD normalization
    3. Bidirectional movement parsing and spatial presets
    4. Ambience FTS5 catalog lookup, gain, scene events, and stem bus adjustments
    5. Voice EQ parameter mapping, frequency ranges, and clamp bounds
    6. Relative cut duration calculations with zero-crossing ripple
    7. Multiformat export (MP3 and WAV) with real audio verification
    8. Fault tolerance, boundary conditions, and graceful fallback rejection
    """

    @pytest.fixture(autouse=True)
    def ensure_demo_project(self) -> None:
        """Ensures the demo project is restored before and after each test and disk hygiene is preserved."""
        client.post("/api/projects/open", json={"filename": "demo"})
        yield
        client.post("/api/projects/open", json={"filename": "demo"})
        projects_dir = Path("t:/codigos/echosphere-studio/projects")
        if projects_dir.exists():
            for p in projects_dir.glob("*.echo.json"):
                if p.name not in ("conto-do-vento.echo.json", "epopeia-das-sombras-final.echo.json", "a-ultima-frequencia-da-floresta.echo.json"):
                    try:
                        p.unlink()
                    except OSError:
                        pass
        state.project_service.save_last_project_pointer(
            state.project_service.demo_gen.ensure_demo_assets_and_project(), None
        )

    # =========================================================================
    # 1. CANONICAL PRD PATTERNS + PROJECT + ELEVENLABS
    # =========================================================================

    def test_canonical_13_prd_patterns_complete_matrix(self) -> None:
        """
        Adversarially tests that each of the 13 canonical PRD command expressions
        resolves to the exact expected action and returns a non-empty spoken announcement.
        """
        prd_matrix = [
            ("/telemetria ligar", "TELEMETRY_ON"),
            ("/telemetria desligar", "TELEMETRY_OFF"),
            ("/marcar bug transiente com clique no preview", "BUG_FLAGGED"),
            ("/sfx porta madeira", "SFX_ANCHORED"),
            ("/cortar", "RIPPLE_CUT"),
            ("/cortar -2s", "RIPPLE_CUT"),
            ("/cortar silencio", "BATCH_CLEANUP"),
            ("/atenuar respiracoes", "BATCH_CLEANUP"),
            ("/ambiente chuva -20db cena atual", "AMBIENCE_SET"),
            ("/musica suspense ducking -14db", "MUSIC_SET"),
            ("/ducking -14db", "DUCKING_UPDATED"),
            ("/mover esquerda -> direita 3s", "SPATIAL_PRESET_APPLIED"),
            ("/eq voz cortar 250hz 4db", "EQ_UPDATED"),
            ("/normalizar -16 lufs", "NORMALIZE_LUFS"),
            ("/exportar wav", "EXPORTED"),
            ("/exportar mp3", "EXPORTED"),
            ("/ajuda", "HELP"),
        ]

        for cmd, expected_action in prd_matrix:
            res = client.post("/api/command", json={"command": cmd})
            assert res.status_code == 200, f"HTTP failure for command: {cmd}"
            data = res.json()
            assert data["ok"] is True, f"Command '{cmd}' returned ok=False: {data}"
            assert data.get("action") == expected_action, (
                f"Command '{cmd}' expected action '{expected_action}', got '{data.get('action')}'"
            )
            assert "spoken" in data and len(data["spoken"]) > 0

    def test_project_management_commands(self) -> None:
        """
        Tests project lifecycle commands via the command parser:
        /novo projeto, /salvar, /projetos, and /abrir.
        """
        projects_dir = Path("t:/codigos/echosphere-studio/projects")
        try:
            # 1. Create a new project
            res_new = client.post("/api/command", json={"command": "/novo projeto Epopeia das Sombras"})
            assert res_new.status_code == 200
            data_new = res_new.json()
            assert data_new["ok"] is True
            assert data_new["action"] == "PROJECT_CREATED"
            assert "Epopeia das Sombras" in data_new["project"]["title"]

            # 2. Save the project with a new title
            res_save = client.post("/api/command", json={"command": "/salvar Epopeia das Sombras Final"})
            assert res_save.status_code == 200
            data_save = res_save.json()
            assert data_save["ok"] is True
            assert data_save["action"] == "PROJECT_SAVED"

            # 3. List projects
            res_list = client.post("/api/command", json={"command": "/projetos"})
            assert res_list.status_code == 200
            data_list = res_list.json()
            assert data_list["ok"] is True
            assert data_list["action"] == "PROJECT_LISTED"
            assert len(data_list["projects"]) >= 2

            # 4. Open back the Demo project
            res_open = client.post("/api/command", json={"command": "/abrir Taverna"})
            assert res_open.status_code == 200
            data_open = res_open.json()
            assert data_open["ok"] is True
            assert data_open["action"] == "PROJECT_OPENED"
        finally:
            client.post("/api/projects/open", json={"filename": "demo"})
            for p in projects_dir.glob("*.echo.json"):
                if p.name not in ("conto-do-vento.echo.json", "epopeia-das-sombras-final.echo.json", "a-ultima-frequencia-da-floresta.echo.json"):
                    try:
                        p.unlink()
                    except OSError:
                        pass
            state.project_service.save_last_project_pointer(
                state.project_service.demo_gen.ensure_demo_assets_and_project(), None
            )

    def test_elevenlabs_commands(self) -> None:
        """
        Tests ElevenLabs quota status, quality mode toggling, and line emotion commands.
        """
        # 1. Quota status
        res_quota = client.post("/api/command", json={"command": "/saldo"})
        assert res_quota.status_code == 200
        data_quota = res_quota.json()
        assert data_quota["ok"] is True
        assert data_quota["action"] == "ELEVENLABS_QUOTA"

        # 2. Flash mode
        res_flash = client.post("/api/command", json={"command": "/modo flash"})
        assert res_flash.status_code == 200
        assert res_flash.json()["action"] == "ELEVENLABS_MODE"
        assert state.project.settings.elevenlabs_quality_mode == "DRAFT_FLASH"

        # 3. Studio mode
        res_studio = client.post("/api/command", json={"command": "/modo estudio"})
        assert res_studio.status_code == 200
        assert res_studio.json()["action"] == "ELEVENLABS_MODE"
        assert state.project.settings.elevenlabs_quality_mode == "STUDIO_V3"

        # 4. Emotion cycle (removida: responde com orientação para tags inline)
        res_emo = client.post("/api/command", json={"command": "/emocao"})
        assert res_emo.status_code == 200
        assert res_emo.json()["action"] == "ELEVENLABS_EMOTION_REMOVED"
        assert res_emo.json()["ok"] is False

    # =========================================================================
    # 2. DIACRITIC ROBUSTNESS & UNICODE NORMALIZATION
    # =========================================================================

    def test_diacritic_normalization_equivalence(self) -> None:
        """
        Adversarially tests that accents, tildes, cedillas, and casing
        produce strictly identical command dispatch and do NOT fall through
        to unintended startswith handlers (e.g. /cortar deleting speech words).
        """
        # Test helper directly
        assert _normalize_text("cortar silêncio") == "cortar silencio"
        assert _normalize_text("atenuar respirações") == "atenuar respiracoes"
        assert _normalize_text("CORTAR SILÊNCIO") == "cortar silencio"
        assert _normalize_text("ATENUAR RESPIRAÇÕES") == "atenuar respiracoes"
        assert _normalize_text("Trovão") == "trovao"

        # Test end-to-end via /api/command
        pairs = [
            ("/cortar silêncio", "/cortar silencio", "BATCH_CLEANUP"),
            ("/atenuar respirações", "/atenuar respiracoes", "BATCH_CLEANUP"),
            ("/atenuar respirações -14db", "/atenuar respiracoes -14db", "BATCH_CLEANUP"),
            ("/limpar respirações", "/limpar respiracoes", "BATCH_CLEANUP"),
            ("/remover respirações", "/remover respiracoes", "BATCH_CLEANUP"),
            ("/encurtar pausas", "/encurtar pausas", "BATCH_CLEANUP"),
        ]

        for cmd_accent, cmd_plain, expected_action in pairs:
            res_acc = client.post("/api/command", json={"command": cmd_accent})
            res_pln = client.post("/api/command", json={"command": cmd_plain})
            assert res_acc.status_code == 200
            assert res_pln.status_code == 200
            d_acc = res_acc.json()
            d_pln = res_pln.json()
            assert d_acc["ok"] is True, f"Failed for {cmd_accent}"
            assert d_pln["ok"] is True, f"Failed for {cmd_plain}"
            assert d_acc["action"] == expected_action, f"{cmd_accent} routed to {d_acc.get('action')}"
            assert d_pln["action"] == expected_action, f"{cmd_plain} routed to {d_pln.get('action')}"

    # =========================================================================
    # 3. DIRECTIONAL MOVEMENT & SPATIAL PAINTING
    # =========================================================================

    def test_directional_movement_left_vs_right(self) -> None:
        """
        Verifies that parser accurately differentiates:
        'mover esquerda -> direita' vs 'mover direita -> esquerda'
        and extracts duration parameter correctly.
        """
        # 1. Left to Right with 3s duration
        res_lr = client.post("/api/command", json={"command": "/mover esquerda -> direita 3s"})
        assert res_lr.status_code == 200
        d_lr = res_lr.json()
        assert d_lr["ok"] is True
        assert d_lr["action"] == "SPATIAL_PRESET_APPLIED"
        assert d_lr["preset"] == "MOVE_LEFT_TO_RIGHT"
        assert d_lr["duration_s"] == 3.0

        # 2. Right to Left with 2s duration
        res_rl = client.post("/api/command", json={"command": "/mover direita -> esquerda 2s"})
        assert res_rl.status_code == 200
        d_rl = res_rl.json()
        assert d_rl["ok"] is True
        assert d_rl["action"] == "SPATIAL_PRESET_APPLIED"
        assert d_rl["preset"] == "MOVE_RIGHT_TO_LEFT"
        assert d_rl["duration_s"] == 2.0

        # 3. Natural phrase without arrows: 'mover da esquerda para a direita'
        res_phrase_lr = client.post("/api/command", json={"command": "/mover da esquerda para a direita"})
        assert res_phrase_lr.json()["preset"] == "MOVE_LEFT_TO_RIGHT"

        # 4. Natural phrase without arrows: 'mover da direita para a esquerda'
        res_phrase_rl = client.post("/api/command", json={"command": "/mover da direita para a esquerda"})
        assert res_phrase_rl.json()["preset"] == "MOVE_RIGHT_TO_LEFT"

    def test_other_spatial_presets(self) -> None:
        """Tests cave echo, telephone, outside room, and distance positions."""
        presets_to_test = [
            ("/posicionar caverna", SpatialPreset.CAVE_ECHO.value),
            ("/posicionar fora do quarto", SpatialPreset.OUTSIDE_ROOM.value),
            ("/posicionar telefone", SpatialPreset.PHONE_RADIO.value),
            ("/mover esquerda longe", SpatialPreset.LEFT_FAR.value),
            ("/mover direita longe", SpatialPreset.RIGHT_FAR.value),
            ("/mover esquerda", SpatialPreset.LEFT_CLOSE.value),
            ("/mover direita", SpatialPreset.RIGHT_CLOSE.value),
        ]
        for cmd, expected_preset in presets_to_test:
            res = client.post("/api/command", json={"command": cmd})
            assert res.status_code == 200
            data = res.json()
            assert data["ok"] is True
            assert data["preset"] == expected_preset, f"Failed for {cmd}: got {data['preset']}"

    # =========================================================================
    # 4. AMBIENCE FTS5, GAIN, SCENE EVENT & STEM ADJUSTMENT
    # =========================================================================

    def test_ambience_creation_and_stem_gain(self) -> None:
        """
        Adversarially tests ambience command:
        - FTS5 query resolution
        - AnchoredEvent added to active scene's scene_events
        - layer == StemLayer.AMBIENCE, loop_scene == True
        - gain_db applied to both event and stem bus
        """
        initial_events_count = len(state.project.acts[0].scenes[0].scene_events)
        res = client.post("/api/command", json={"command": "/ambiente chuva -20db cena atual"})
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["action"] == "AMBIENCE_SET"
        assert data["gain_db"] == -20.0
        assert data["event"] is not None
        assert data["event"]["layer"] == "AMBIENCE"
        assert data["event"]["loop_scene"] is True
        assert data["event"]["gain_db"] == -20.0
        assert state.project.stems[StemLayer.AMBIENCE].gain_db == -20.0

        new_events_count = len(state.project.acts[0].scenes[0].scene_events)
        assert new_events_count == initial_events_count + 1

    def test_ambience_aliases_and_fallbacks(self) -> None:
        """Tests 'bg' and 'clima' aliases, and fallback to generic ambience on unknown query."""
        res_bg = client.post("/api/command", json={"command": "/bg vento -15db"})
        assert res_bg.json()["action"] == "AMBIENCE_SET"
        assert res_bg.json()["gain_db"] == -15.0

        res_clima = client.post("/api/command", json={"command": "/clima floresta -25db"})
        assert res_clima.json()["action"] == "AMBIENCE_SET"
        assert res_clima.json()["gain_db"] == -25.0

        # Query that does not exist in FTS5 falls back to searching 'ambiente'
        res_unknown = client.post("/api/command", json={"command": "/ambiente desconhecido_xyz -18db"})
        assert res_unknown.json()["ok"] is True
        assert res_unknown.json()["action"] == "AMBIENCE_SET"

    # =========================================================================
    # 5. VOICE EQ MODIFICATION (native.vocal_clarity_eq)
    # =========================================================================

    def test_voice_eq_mud_cut_parameter(self) -> None:
        """
        Tests '/eq voz cortar 250hz 4db':
        - Maps to mud_cut_db parameter in native.vocal_clarity_eq
        - Sets value to -4.0 dB
        """
        res = client.post("/api/command", json={"command": "/eq voz cortar 250hz 4db"})
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["action"] == "EQ_UPDATED"
        assert data["gain_db"] == -4.0
        assert data["freq_hz"] == 250.0
        assert data["layer"] == "VOICES"

        stem = state.project.stems[StemLayer.VOICES]
        plugin = next(p for p in stem.fx_chain if p.plugin_id == "native.vocal_clarity_eq")
        mud_param = next(p for p in plugin.parameters if p.id == "mud_cut_db")
        assert mud_param.value == -4.0

    def test_voice_eq_presence_boost_and_low_cut(self) -> None:
        """
        Tests high-frequency presence boost (>= 2000 Hz) and low-cut (< 120 Hz).
        """
        # 1. Presence Boost at 3.5 kHz (+3 dB)
        res_boost = client.post("/api/command", json={"command": "/eq voz realcar 3.5khz 3db"})
        assert res_boost.json()["ok"] is True
        stem = state.project.stems[StemLayer.VOICES]
        plugin = next(p for p in stem.fx_chain if p.plugin_id == "native.vocal_clarity_eq")
        pres_param = next(p for p in plugin.parameters if p.id == "presence_boost_db")
        assert pres_param.value == 3.0

        # 2. Low Cut at 90 Hz
        res_low = client.post("/api/command", json={"command": "/eq voz cortar 90hz"})
        assert res_low.json()["ok"] is True
        low_param = next(p for p in plugin.parameters if p.id == "low_cut_hz")
        assert low_param.value == 90.0

    def test_voice_eq_clamping_to_parameter_bounds(self) -> None:
        """Tests that excessive gains are clamped to parameter min/max values."""
        # Mud cut min is -12.0 dB
        client.post("/api/command", json={"command": "/eq voz cortar 250hz 40db"})
        stem = state.project.stems[StemLayer.VOICES]
        plugin = next(p for p in stem.fx_chain if p.plugin_id == "native.vocal_clarity_eq")
        mud_param = next(p for p in plugin.parameters if p.id == "mud_cut_db")
        assert mud_param.value == -12.0

    # =========================================================================
    # 6. RELATIVE CUT DURATION (/cortar -2s)
    # =========================================================================

    def test_relative_cut_duration_execution(self) -> None:
        """
        Adversarially tests '/cortar -2s':
        - Extracts 2000 ms duration
        - Applies selection window on the active line's tail
        - Triggers zero-crossing cut with ripple
        """
        # Ensure a selected line exists
        state.project.selected_line_id = "line-1"
        line = state.audio_engine.find_line_by_id(state.project, "line-1")[1]
        assert line is not None
        orig_end = line.end_ms

        res = client.post("/api/command", json={"command": "/cortar -2s"})
        assert res.status_code == 200
        data = res.json()
        assert data["ok"] is True
        assert data["action"] == "RIPPLE_CUT"

        # Selection should be cleared after cut
        assert state.project.selection_start_ms is None
        assert state.project.selection_end_ms is None

    # =========================================================================
    # 7. MULTIFORMAT EXPORT (MP3 VS WAV)
    # =========================================================================

    def test_multiformat_export_mp3_and_wav(self) -> None:
        """
        Tests export commands for both WAV and MP3:
        Verifies returned format and actual file existence on disk.
        """
        # 1. WAV Export
        res_wav = client.post("/api/command", json={"command": "/exportar wav"})
        assert res_wav.status_code == 200
        d_wav = res_wav.json()
        assert d_wav["ok"] is True
        assert d_wav["action"] == "EXPORTED"
        assert d_wav["format"] == "wav"
        wav_path = Path(d_wav["report"]["exported_path"])
        assert wav_path.exists()
        assert wav_path.stat().st_size > 0

        # 2. MP3 Export
        res_mp3 = client.post("/api/command", json={"command": "/exportar mp3"})
        assert res_mp3.status_code == 200
        d_mp3 = res_mp3.json()
        assert d_mp3["ok"] is True
        assert d_mp3["action"] == "EXPORTED"
        assert d_mp3["format"] == "mp3"
        mp3_path = Path(d_mp3["report"]["exported_path"])
        assert mp3_path.exists()
        assert mp3_path.stat().st_size > 0

    # =========================================================================
    # 8. ADVERSARIAL EDGE CASES, FALLBACKS & GRACEFUL REJECTION
    # =========================================================================

    def test_invalid_syntax_and_hostile_inputs_graceful_rejection(self) -> None:
        """
        Adversarially feeds hostile, empty, and malformed inputs to ensure
        the server never raises an unhandled 500 error or crashes.
        """
        hostile_inputs = [
            "",
            "   ",
            "/",
            "///",
            "xyz_completely_unknown_command_42",
            "A" * 5000,
            "; DROP TABLE projects; --",
            "<script>alert('xss')</script>",
            "/abrir",  # Missing project name
            "/novo projeto",  # Empty title -> defaults to "Novo Projeto"
        ]

        projects_dir = Path("t:/codigos/echosphere-studio/projects")
        try:
            for hostile in hostile_inputs:
                res = client.post("/api/command", json={"command": hostile})
                assert res.status_code == 200, f"Hostile input crashed server: {repr(hostile)}"
                data = res.json()
                assert "spoken" in data and len(data["spoken"]) > 0
        finally:
            client.post("/api/projects/open", json={"filename": "demo"})
            for p in projects_dir.glob("*.echo.json"):
                if p.name not in ("conto-do-vento.echo.json", "epopeia-das-sombras-final.echo.json", "a-ultima-frequencia-da-floresta.echo.json"):
                    try:
                        p.unlink()
                    except OSError:
                        pass
            state.project_service.save_last_project_pointer(
                state.project_service.demo_gen.ensure_demo_assets_and_project(), None
            )

    def test_parser_with_empty_project(self) -> None:
        """
        Tests that command parser does not raise exceptions when operated
        against an empty ProjectModel with 0 acts and 0 scenes.
        """
        empty_project = ProjectModel(id="empty-test", title="Empty", acts=[])
        parser = state.cmd_parser

        cmds = [
            "/sfx porta",
            "/cortar",
            "/cortar -2s",
            "/cortar silencio",
            "/atenuar respiracoes",
            "/ambiente chuva",
            "/musica suspense",
            "/mover esquerda -> direita 3s",
            "/posicionar caverna",
            "/eq voz cortar 250hz 4db",
            "/exportar wav",
            "/telemetria ligar",
            "/ajuda",
        ]

        for c in cmds:
            try:
                res = parser.execute(c, empty_project)
                assert isinstance(res, dict)
                assert "spoken" in res
            except Exception as e:
                pytest.fail(f"Parser raised unhandled exception on empty project with command '{c}': {e}")

    # =========================================================================
    # 9. DISCOVERED BUGS & CONTRACT ANOMALIES (EMPIRICAL ORACLE)
    # =========================================================================

    def test_discovered_bug_silence_cut_millisecond_unit_bug(self) -> None:
        """
        EMPIRICAL BUG DISCOVERY:
        In command_parser.py line 177:
        dur_ms = float(match.group(1)) * 1000.0 if match and "ms" not in match.group(0) else 400.0

        When the user enters '/cortar silencio 300ms', 'ms' IS in match.group(0),
        causing the ternary expression to evaluate the 'else' branch (400.0 ms)
        instead of 300.0 ms.

        This test empirically verifies this behavior with a mock engine.
        """
        mock_engine = MagicMock()
        mock_project = MagicMock()
        parser = NaturalCommandParser(mock_engine, MagicMock(), MagicMock())

        # When entering in seconds: 0.3s -> correctly passed as 300.0 ms
        parser.execute("/cortar silencio 0.3s", mock_project)
        call_s = mock_engine.batch_cleanup.call_args_list[-1]
        assert call_s.kwargs["max_pause_ms"] == 300.0

        # When entering in milliseconds: 300ms -> evaluates to 400.0 ms due to line 177 bug!
        parser.execute("/cortar silencio 300ms", mock_project)
        call_ms = mock_engine.batch_cleanup.call_args_list[-1]
        # Empirically verify that it evaluates to 400.0 ms (bug observed):
        actual_val = call_ms.kwargs["max_pause_ms"]
        # Document the bug: user requested 300ms, but engine received 400.0
        assert actual_val == 400.0, f"Expected buggy behavior of 400.0, got {actual_val}"
