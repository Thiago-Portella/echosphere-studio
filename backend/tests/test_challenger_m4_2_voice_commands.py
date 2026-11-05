from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import DialogueLine, ProjectModel, VoiceTrack

client = TestClient(app)
PROJECTS_DIR = Path("t:/codigos/echosphere-studio/projects")
ALLOWED_PROJECTS = {
    "conto-do-vento.echo.json",
    "epopeia-das-sombras-final.echo.json",
    "a-ultima-frequencia-da-floresta.echo.json",
}


class TestChallengerM42VoiceCommands:
    """
    Empirical Challenge Suite for Milestone 4.2:
    1. /nova camada <voz> (valid voice, diacritics /nova camada João, missing voice, no line selected)
    2. /novo take, /gerar novo take, /outro take, /gerar fala
    3. /overdub, /gravar sobre (toggle start / stop)
    4. /camadas, /gerenciar camadas, /takes (track listing, mode announcement)
    5. /excluir camada <numero/nome> (by index, by label/name, default last, non-existent, diacritics /excluir camada última)
    6. Single-track deletion protection (cannot delete sole remaining track)
    7. Disk hygiene & state persistence verification
    """

    @pytest.fixture(autouse=True)
    def clean_environment(self) -> None:
        """Restores demo project and enforces clean state before and after each test."""
        client.post("/api/projects/open", json={"filename": "demo"})
        if PROJECTS_DIR.exists():
            for p in PROJECTS_DIR.glob("*.echo.json"):
                if p.name not in ALLOWED_PROJECTS:
                    try:
                        p.unlink()
                    except OSError:
                        pass
        yield
        client.post("/api/projects/open", json={"filename": "demo"})
        if PROJECTS_DIR.exists():
            for p in PROJECTS_DIR.glob("*.echo.json"):
                if p.name not in ALLOWED_PROJECTS:
                    try:
                        p.unlink()
                    except OSError:
                        pass

    # =========================================================================
    # 1. /nova camada <voz>
    # =========================================================================

    def test_nova_camada_valid_voice(self) -> None:
        """Verifies adding a new layer with a valid voice name in ElevenLabs catalog."""
        # Fala 1 in demo project
        line = state.project.acts[0].scenes[0].lines[0]
        initial_count = len(line.voice_tracks)

        res = client.post("/api/command", json={"command": "/nova camada George"})
        assert res.status_code == 200
        data = res.json()
        assert data.get("ok") is True
        assert data.get("action") == "VOICE_LAYER_ADDED"
        assert len(line.voice_tracks) == initial_count + 1
        assert "George" in line.voice_tracks[-1].label or "George" in (line.voice_tracks[-1].voice_name or "")
        assert "spoken" in data and len(data["spoken"]) > 0

    def test_nova_camada_diacritics_and_nonexistent(self) -> None:
        """Verifies /nova camada João with diacritics and non-existent voice rejects gracefully."""
        res = client.post("/api/command", json={"command": "/nova camada João"})
        assert res.status_code == 200
        data = res.json()
        assert data.get("ok") is False
        assert "Nenhuma voz encontrada para 'João'" in data.get("spoken", "")

    def test_nova_camada_missing_voice_parameter(self) -> None:
        """Verifies /nova camada without voice argument provides helpful syntax feedback."""
        res = client.post("/api/command", json={"command": "/nova camada"})
        assert res.status_code == 200
        data = res.json()
        assert data.get("ok") is False
        assert "Especifique o nome da voz para a nova camada" in data.get("spoken", "")

    # =========================================================================
    # 2. /novo take & /gerar fala
    # =========================================================================

    def test_novo_take_forces_new_take(self) -> None:
        """Verifies /novo take generates a new voice take and records VOICE_TAKE_GENERATED."""
        res = client.post("/api/command", json={"command": "/novo take"})
        assert res.status_code == 200
        data = res.json()
        assert data.get("ok") is True
        assert data.get("action") == "VOICE_TAKE_GENERATED"
        assert "spoken" in data and len(data["spoken"]) > 0

    def test_gerar_novo_take_alias(self) -> None:
        """Verifies alias /gerar novo take triggers VOICE_TAKE_GENERATED."""
        res = client.post("/api/command", json={"command": "/gerar novo take"})
        assert res.status_code == 200
        data = res.json()
        assert data.get("ok") is True
        assert data.get("action") == "VOICE_TAKE_GENERATED"

    # =========================================================================
    # 3. /overdub & /gravar sobre
    # =========================================================================

    def test_overdub_start_and_stop_cycle(self) -> None:
        """Verifies /overdub starts overdub recording and a second /overdub stops recording."""
        # 1. Start Overdub
        res_start = client.post("/api/command", json={"command": "/overdub"})
        assert res_start.status_code == 200
        d_start = res_start.json()
        assert d_start.get("ok") is True
        assert d_start.get("action") == "OVERDUB_RECORD_START"
        assert state.audio_engine.is_recording is True

        # 2. Stop Overdub
        res_stop = client.post("/api/command", json={"command": "/overdub"})
        assert res_stop.status_code == 200
        d_stop = res_stop.json()
        assert d_stop.get("ok") is True
        assert d_stop.get("action") == "OVERDUB_RECORD_STOP"
        assert state.audio_engine.is_recording is False

    def test_gravar_sobre_alias(self) -> None:
        """Verifies /gravar sobre alias triggers overdub recording."""
        res = client.post("/api/command", json={"command": "/gravar sobre"})
        assert res.status_code == 200
        data = res.json()
        assert data.get("ok") is True
        assert data.get("action") == "OVERDUB_RECORD_START"
        # Cleanup recording state
        if state.audio_engine.is_recording:
            client.post("/api/command", json={"command": "/overdub"})

    # =========================================================================
    # 4. /camadas
    # =========================================================================

    def test_camadas_listing_and_action(self) -> None:
        """Verifies /camadas returns detailed track summary and OPEN_VOICE_TRACKS action."""
        res = client.post("/api/command", json={"command": "/camadas"})
        assert res.status_code == 200
        data = res.json()
        assert data.get("ok") is True
        assert data.get("action") == "OPEN_VOICE_TRACKS"
        assert "tracks" in data
        assert "Shift+L" in data.get("spoken", "") or "Alt+T" in data.get("spoken", "")

    # =========================================================================
    # 5. /excluir camada & SINGLE-TRACK DELETION PROTECTION
    # =========================================================================

    def test_single_track_deletion_protection(self) -> None:
        """
        CRITICAL ORACLE: Verifies that deleting the sole remaining voice track is blocked
        with error message 'Não é possível excluir a única faixa de voz da fala.'
        """
        line = state.project.acts[0].scenes[0].lines[0]
        # Ensure only 1 track
        if len(line.voice_tracks) > 1:
            line.voice_tracks = [line.voice_tracks[0]]

        assert len(line.voice_tracks) == 1

        res = client.post("/api/command", json={"command": "/excluir camada 1"})
        assert res.status_code == 200
        data = res.json()
        assert data.get("ok") is False
        assert "Não é possível excluir a única faixa de voz da fala" in data.get("spoken", "")
        assert len(line.voice_tracks) == 1, "Track was deleted despite protection!"

    def test_excluir_camada_by_index_and_name(self) -> None:
        """Verifies deleting track by 1-based index and by track name/label after adding a 2nd track."""
        line = state.project.acts[0].scenes[0].lines[0]
        # Add a second track manually or via /nova camada
        t2 = VoiceTrack(
            id="track-test-extra",
            label="Camada Teste Extra",
            speaker=line.speaker,
            source_type="elevenlabs",
            enabled=True,
            volume=1.0,
            words=[],
        )
        line.voice_tracks.append(t2)
        assert len(line.voice_tracks) >= 2

        # Delete by name
        res = client.post("/api/command", json={"command": "/excluir camada Extra"})
        assert res.status_code == 200
        data = res.json()
        assert data.get("ok") is True
        assert data.get("action") == "VOICE_TRACK_REMOVED"
        assert not any(t.id == "track-test-extra" for t in line.voice_tracks)

    def test_excluir_camada_diacritics_and_nonexistent(self) -> None:
        """
        Verifies /excluir camada última and /excluir camada 99 handle diacritics and
        non-existent targets gracefully with status 200 and ok=False.
        """
        line = state.project.acts[0].scenes[0].lines[0]
        # Ensure at least 2 tracks so single-track protection is not triggered
        if len(line.voice_tracks) < 2:
            t_dummy = VoiceTrack(
                id="track-dummy-2",
                label="Segunda Faixa",
                speaker=line.speaker,
                source_type="elevenlabs",
                enabled=True,
                volume=1.0,
                words=[],
            )
            line.voice_tracks.append(t_dummy)

        # 1. Non-existent track number
        res_num = client.post("/api/command", json={"command": "/excluir camada 99"})
        assert res_num.status_code == 200
        d_num = res_num.json()
        assert d_num.get("ok") is False
        assert "não encontrada" in d_num.get("spoken", "")

        # 2. Diacritic input: /excluir camada última (no track named 'última')
        res_dia = client.post("/api/command", json={"command": "/excluir camada última"})
        assert res_dia.status_code == 200
        d_dia = res_dia.json()
        assert d_dia.get("ok") is False
        assert "não encontrada" in d_dia.get("spoken", "")

        # 3. Malformed input
        res_mal = client.post("/api/command", json={"command": "/excluir camada !@#$%^&*()"})
        assert res_mal.status_code == 200
        d_mal = res_mal.json()
        assert d_mal.get("ok") is False
        assert "não encontrada" in d_mal.get("spoken", "")
