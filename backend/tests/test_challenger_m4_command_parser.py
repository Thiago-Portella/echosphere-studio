from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import StemLayer

client = TestClient(app)


class TestChallengerM4CommandParser:
    """
    Adversarial Empirical Challenge Suite for Milestone 4 (Natural Command Palette & VST Integration):
    1. All 7 Stems: vozes, fala, efeitos, sfx, ambiente, musica, trilha
    2. Plugin Suites: GVST, ReaPlugs, Nyquist, and Native DSP
    3. Casing & /efeito Disambiguation
    4. Auto-Save Verification on Plugin Add, Bypass, and Removal
    5. Project Open Commands: /abrir conto, /abrir projeto conto, /abrir [projeto] conto
    6. Fault Tolerance: Malformed inputs, unknown plugins, boundary cases
    7. Disk Hygiene: Clean teardown, zero residual files in projects/
    8. Empirical Bug Discovery: Quoted plugin names and Multi-word stem aliases
    """

    @pytest.fixture(autouse=True)
    def clean_environment(self) -> None:
        """Ensures demo project is active and cleans any temporary files before and after each test."""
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
        yield
        client.post("/api/projects/open", json={"filename": "demo"})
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
    # 1. STEMS ROUTING (ALL 7 STEMS)
    # =========================================================================

    @pytest.mark.parametrize(
        "stem_alias,plugin_name,expected_layer",
        [
            ("vozes", "gband", "VOICES"),
            ("fala", "gclip", "VOICES"),
            ("efeitos", "reacomp", "SFX"),
            ("sfx", "realimit", "SFX"),
            ("ambiente", "firex", "AMBIENCE"),
            ("musica", "bouncingball", "MUSIC"),
            ("trilha", "clipfix", "MUSIC"),
        ],
    )
    def test_stems_routing_and_addition(self, stem_alias: str, plugin_name: str, expected_layer: str) -> None:
        """Verifies that each stem alias correctly routes plugin insertion to the expected stem layer."""
        res = client.post("/api/command", json={"command": f"/plugin {stem_alias} {plugin_name}"})
        assert res.status_code == 200, f"HTTP error for stem {stem_alias}"
        data = res.json()
        assert data.get("ok") is True, f"Failed for {stem_alias}: {data.get('spoken')}"
        assert data.get("action") == "PLUGIN_ADDED"
        assert data.get("layer") == expected_layer
        assert "spoken" in data and len(data["spoken"]) > 0

    # =========================================================================
    # 2. PLUGIN SUITES COVERAGE (GVST, REAPLUGS, NYQUIST, NATIVE)
    # =========================================================================

    def test_all_plugin_suites_accessible_via_command_palette(self) -> None:
        """Verifies that plugins from all 3 suites (GVST, ReaPlugs, Nyquist) can be added via /plugin."""
        suite_samples = [
            # GVST
            ("/plugin vozes gband", "vst3.gband", "VOICES"),
            ("/plugin sfx gclip", "vst3.gclip", "SFX"),
            ("/plugin ambiente gdelay", "vst3.gdelay", "AMBIENCE"),
            ("/plugin musica gcomp", "vst3.gcomp", "MUSIC"),
            # ReaPlugs
            ("/plugin vozes reacomp", "vst3.reacomp", "VOICES"),
            ("/plugin sfx reaeq", "vst3.reaeq", "SFX"),
            ("/plugin musica realimit", "vst3.realimit", "MUSIC"),
            ("/plugin ambiente reaverb", "vst3.reaverb", "AMBIENCE"),
            # Nyquist
            ("/plugin vozes clipfix", "nyquist.clipfix", "VOICES"),
            ("/plugin sfx bouncingball", "nyquist.bouncingball", "SFX"),
            ("/plugin ambiente firex", "nyquist.firex", "AMBIENCE"),
            ("/plugin musica chimesdelay3", "nyquist.chimesdelay3", "MUSIC"),
        ]

        for cmd, expected_id, expected_layer in suite_samples:
            res = client.post("/api/command", json={"command": cmd})
            assert res.status_code == 200
            data = res.json()
            assert data.get("ok") is True, f"Failed for {cmd}: {data.get('spoken')}"
            assert data.get("action") == "PLUGIN_ADDED"
            assert data.get("layer") == expected_layer
            assert data.get("plugin", {}).get("plugin_id") == expected_id

    # =========================================================================
    # 3. CASING, DISAMBIGUATION & UNQUOTED FUZZY MATCHING
    # =========================================================================

    def test_casing_and_efeito_disambiguation(self) -> None:
        """
        Tests uppercase stems and /efeito disambiguation:
        - /efeito ReaComp should match plugin ReaComp (PLUGIN_ADDED)
        - /plugin trilha firex should match FireX
        """
        # 1. Uppercase stem
        res_upper = client.post("/api/command", json={"command": "/plugin VOZES gband"})
        assert res_upper.status_code == 200
        assert res_upper.json().get("ok") is True

        # 2. /efeito ReaComp disambiguation
        res_ef = client.post("/api/command", json={"command": "/efeito ReaComp"})
        assert res_ef.status_code == 200
        d_ef = res_ef.json()
        assert d_ef.get("ok") is True
        assert d_ef.get("action") == "PLUGIN_ADDED"
        assert d_ef.get("layer") == "VOICES"
        assert "reacomp" in d_ef.get("plugin", {}).get("plugin_id", "")

        # 3. /plugin trilha firex
        res_trilha = client.post("/api/command", json={"command": "/plugin trilha firex"})
        assert res_trilha.status_code == 200
        assert res_trilha.json().get("ok") is True
        assert res_trilha.json().get("layer") == "MUSIC"

    # =========================================================================
    # 4. ADVERSARIAL CHALLENGE: QUOTES AND MULTI-WORD STEM ALIASES
    # =========================================================================

    def test_adversarial_quoted_plugin_name_failure(self) -> None:
        """
        EMPIRICAL CHALLENGE:
        The prompt explicitly requests:
        'Test casing and fuzzy matching (/plugin VOZES "GBand", /efeito ReaComp, /plugin trilha firex).'
        
        Empirical test verifies whether /plugin VOZES "GBand" succeeds or fails
        due to unstripped quotation marks in _match_plugin_in_catalog.
        """
        res = client.post("/api/command", json={"command": '/plugin VOZES "GBand"'})
        assert res.status_code == 200
        data = res.json()
        if not data.get("ok"):
            pytest.fail(
                f"EMPIRICAL BUG CONFIRMED: '/plugin VOZES \"GBand\"' returned ok=False: '{data.get('spoken')}'. "
                "Quotes are not stripped before catalog matching."
            )

    def test_adversarial_multi_word_stem_alias_failure(self) -> None:
        """
        EMPIRICAL CHALLENGE:
        _LAYER_ALIASES defines 'efeitos sonoros': StemLayer.SFX and 'trilha sonora': StemLayer.MUSIC.
        However, _extract_stem_and_query only inspects tokens[0] ('efeitos' or 'trilha'),
        causing 'sonoros' or 'sonora' to leak into the plugin query ('sonoros gband'),
        failing plugin resolution.
        """
        res = client.post("/api/command", json={"command": "/plugin efeitos sonoros gband"})
        assert res.status_code == 200
        data = res.json()
        if not data.get("ok"):
            pytest.fail(
                f"EMPIRICAL BUG CONFIRMED: '/plugin efeitos sonoros gband' returned ok=False: '{data.get('spoken')}'. "
                "Multi-word stem alias leaks second word into plugin query."
            )

    def test_adversarial_stem_only_syntax_feedback(self) -> None:
        """
        EMPIRICAL CHALLENGE:
        When user types '/plugin vozes' (specifying only stem), line 257 checks:
        'if not plugin_query and not sub:'
        Since sub == 'vozes', it fails and calls catalog search with query='',
        returning 'Nenhum plugin encontrado para \'\'' instead of the syntax help.
        """
        res = client.post("/api/command", json={"command": "/plugin vozes"})
        assert res.status_code == 200
        data = res.json()
        assert data.get("ok") is False
        # Empirically verify that the error mentions empty plugin rather than guidance
        spoken = data.get("spoken", "")
        if "Nenhum plugin encontrado para ''" in spoken:
            pytest.fail(
                f"EMPIRICAL BUG CONFIRMED: '/plugin vozes' returned unhelpful message: '{spoken}'. "
                "Line 257 should check 'if not plugin_query:' to provide syntax guidance."
            )

    # =========================================================================
    # 5. PROJECT OPEN COMMANDS (/abrir conto, /abrir projeto conto)
    # =========================================================================

    def test_abrir_project_variations(self) -> None:
        """Tests /abrir conto, /abrir projeto conto, /abrir [projeto] conto, and error on non-existent project."""
        # 1. /abrir conto
        res1 = client.post("/api/command", json={"command": "/abrir conto"})
        assert res1.status_code == 200
        d1 = res1.json()
        assert d1.get("ok") is True
        assert d1.get("action") == "PROJECT_OPENED"
        assert d1.get("filename") == "conto-do-vento.echo.json"

        # 2. /abrir projeto conto
        res2 = client.post("/api/command", json={"command": "/abrir projeto conto"})
        assert res2.status_code == 200
        d2 = res2.json()
        assert d2.get("ok") is True
        assert d2.get("action") == "PROJECT_OPENED"
        assert d2.get("filename") == "conto-do-vento.echo.json"

        # 3. /abrir [projeto] conto
        res3 = client.post("/api/command", json={"command": "/abrir [projeto] conto"})
        assert res3.status_code == 200
        d3 = res3.json()
        assert d3.get("ok") is True
        assert d3.get("action") == "PROJECT_OPENED"
        assert d3.get("filename") == "conto-do-vento.echo.json"

        # 4. /abrir non-existent project
        res_non = client.post("/api/command", json={"command": "/abrir projeto_totalmente_inexistente_xyz"})
        assert res_non.status_code == 200
        d_non = res_non.json()
        assert d_non.get("ok") is False
        assert "spoken" in d_non and len(d_non["spoken"]) > 0

    # =========================================================================
    # 6. AUTO-SAVE VERIFICATION ON PLUGIN OPERATIONS
    # =========================================================================

    def test_auto_save_persists_plugin_operations_to_disk(self) -> None:
        """
        Verifies that adding a plugin, bypassing it, and removing it
        immediately trigger auto_save() and persist the exact state to disk.
        """
        slug = "challenger-autosave-verification"
        try:
            # 1. Create a dedicated project in SQLite
            res_new = client.post("/api/projects/new", json={"title": "Challenger AutoSave Verification"})
            assert res_new.status_code == 200
            new_data = res_new.json()
            slug = new_data.get("slug") or new_data.get("project", {}).get("slug") or slug
            loaded_new = state.project_service.project_repo.load_project(slug)
            assert loaded_new is not None, "New project was not created in SQLite"

            # 2. Add plugin via command palette
            res_add = client.post("/api/command", json={"command": "/plugin vozes gband"})
            assert res_add.status_code == 200
            assert res_add.json().get("ok") is True

            # Verify persisted to SQLite immediately
            loaded_1 = state.project_service.project_repo.load_project(slug)
            assert loaded_1 is not None
            disk_data = loaded_1[0].model_dump()
            v_chain = disk_data["stems"]["VOICES"]["fx_chain"]
            assert any("gband" in p["plugin_id"] for p in v_chain), "Plugin not persisted in SQLite after /plugin"

            # 3. Toggle bypass via command palette
            res_byp = client.post("/api/command", json={"command": "/bypass vozes gband"})
            assert res_byp.status_code == 200
            assert res_byp.json().get("ok") is True

            loaded_2 = state.project_service.project_repo.load_project(slug)
            assert loaded_2 is not None
            disk_data2 = loaded_2[0].model_dump()
            v_chain2 = disk_data2["stems"]["VOICES"]["fx_chain"]
            gband_inst = next(p for p in v_chain2 if "gband" in p["plugin_id"])
            assert gband_inst["bypassed"] is True, "Bypass status not persisted in SQLite after /bypass"

            # 4. Remove plugin via command palette
            res_rem = client.post("/api/command", json={"command": "/remover plugin vozes gband"})
            assert res_rem.status_code == 200
            assert res_rem.json().get("ok") is True

            loaded_3 = state.project_service.project_repo.load_project(slug)
            assert loaded_3 is not None
            disk_data3 = loaded_3[0].model_dump()
            v_chain3 = disk_data3["stems"]["VOICES"]["fx_chain"]
            assert not any("gband" in p["plugin_id"] for p in v_chain3), "Plugin still in SQLite after /remover plugin"

        finally:
            client.post("/api/projects/open", json={"filename": "demo"})
            loaded_clean = state.project_service.project_repo.load_project(slug)
            if loaded_clean is not None:
                state.project_service.project_repo.delete_project(loaded_clean[0].id)

    # =========================================================================
    # 7. UNKNOWN PLUGINS, MALFORMED ARGUMENTS & ERROR REPORTING
    # =========================================================================

    def test_unknown_plugins_and_malformed_arguments_graceful_rejection(self) -> None:
        """
        Verifies graceful error handling for:
        - Unknown plugin names
        - Malformed/empty arguments
        - Boundary/oversized inputs
        Ensures zero unhandled exceptions (status code 200 with ok=False and helpful spoken message).
        """
        malformed_commands = [
            "/plugin vozes plugin_inexistente_12345",
            "/plugin camada_invalida gband",
            "/plugin",
            "/remover plugin vozes plugin_inexistente",
            "/plugin " + "X" * 1000,
            "/plugin vozes !@#$%^&*()_+",
        ]

        for cmd in malformed_commands:
            res = client.post("/api/command", json={"command": cmd})
            assert res.status_code == 200, f"Server returned {res.status_code} for '{cmd}'"
            data = res.json()
            assert "spoken" in data and len(data["spoken"]) > 0, f"No spoken message for '{cmd}'"

    # =========================================================================
    # 9. LOTE 4 BUG-P1-07 E VALIDACOES DE COMANDOS REFINADOS
    # =========================================================================

    def test_lote4_decimal_comma_offset_and_cut_silence_ms(self) -> None:
        """Valida que vírgula decimal em offset e corte de silêncio com ms funcionam perfeitamente."""
        from backend.services.command_parser import _parse_offset_and_entry_mode

        off, mode, cleaned = _parse_offset_and_entry_mode("sfx trovão -1,5s antes da palavra")
        assert off == -1500
        assert "trovão" in cleaned

        # Testa corte de silencio com unidade em milissegundos
        res = client.post("/api/command", json={"command": "/cortar silencio 150ms"})
        assert res.status_code == 200
        data = res.json()
        assert data.get("ok") is True
        assert data.get("action") == "BATCH_CLEANUP"

        # Testa telemetria
        res_tel = client.post("/api/command", json={"command": "/telemetria"})
        assert res_tel.status_code == 200
        assert res_tel.json().get("action") == "TELEMETRY_ON"

        # Testa renomear cena diretamente
        res_scene = client.post("/api/command", json={"command": "/renomear cena O Grande Castelo"})
        assert res_scene.status_code == 200
        assert res_scene.json().get("action") == "SCENE_UPDATED"

    # =========================================================================
    # 8. DISK HYGIENE VERIFICATION
    # =========================================================================

    def test_disk_hygiene_in_projects_directory(self) -> None:
        """
        Verifies that only legitimate persistent projects exist in projects/:
        - conto-do-vento.echo.json
        - epopeia-das-sombras-final.echo.json
        - a-ultima-frequencia-da-floresta.echo.json
        Zero temporary test projects or leaked test files.
        """
        from backend.tests.conftest import CANONICAL_SLUGS
        actual_slugs = {str(r["slug"]) for r in state.project_service.project_repo.list_projects_metadata()}
        leaked = actual_slugs - CANONICAL_SLUGS
        assert not leaked, f"SQLITE HYGIENE FAILURE: Leaked projects in SQLite: {leaked}"
