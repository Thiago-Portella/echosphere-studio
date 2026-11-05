from __future__ import annotations

import copy
import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import StemLayer

client = TestClient(app)

PROJECTS_DIR = Path(__file__).resolve().parent.parent.parent / "projects"
CANONICAL_PROJECTS = {
    "a-ultima-frequencia-da-floresta.echo.json",
    "conto-do-vento.echo.json",
    "epopeia-das-sombras-final.echo.json",
    "o-cuidado-coletivo.echo.json",
    "zine-trabalho.echo.json",
}


AUDIO_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "audio"
FLORESTA_PATH = PROJECTS_DIR / "a-ultima-frequencia-da-floresta.echo.json"
CANONICAL_FLORESTA_BACKUP = FLORESTA_PATH.read_text(encoding="utf-8") if FLORESTA_PATH.exists() else None


@pytest.fixture(autouse=True)
def ensure_project_hygiene():
    """Ensure projects directory and assets/audio/ are clean and floresta remains pristine before and after every test."""
    # Pre-test check: guarantee canonical floresta before test begins
    if CANONICAL_FLORESTA_BACKUP and FLORESTA_PATH.exists():
        try:
            if FLORESTA_PATH.read_text(encoding="utf-8") != CANONICAL_FLORESTA_BACKUP:
                FLORESTA_PATH.write_text(CANONICAL_FLORESTA_BACKUP, encoding="utf-8")
        except Exception:
            pass

    try:
        yield
    finally:
        # 1. Restore canonical floresta content if modified by auto_save during test
        if CANONICAL_FLORESTA_BACKUP and FLORESTA_PATH.exists():
            try:
                if FLORESTA_PATH.read_text(encoding="utf-8") != CANONICAL_FLORESTA_BACKUP:
                    FLORESTA_PATH.write_text(CANONICAL_FLORESTA_BACKUP, encoding="utf-8")
            except Exception:
                pass

        # 2. Cleanup any non-canonical project files created during tests
        if PROJECTS_DIR.exists():
            for p in PROJECTS_DIR.glob("*.echo.json"):
                if p.name not in CANONICAL_PROJECTS:
                    try:
                        p.unlink(missing_ok=True)
                    except Exception:
                        pass

        # 3. Clean any temporary audio takes created during tests in assets/audio/
        if AUDIO_DIR.exists():
            for f in AUDIO_DIR.glob("*.wav"):
                if f.name.startswith("take_") or f.name.startswith("import_"):
                    try:
                        f.unlink(missing_ok=True)
                    except Exception:
                        pass

        # 4. Reset back to demo story to avoid state leakage between tests
        try:
            state.open_project("demo")
        except Exception:
            pass


def test_emotion_cycling_removed_route_and_payload():
    """A ciclagem de emoção (T / Shift+T / Ctrl+T) foi removida: rota inexistente e sem presets na API."""
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    line_id = state.project.acts[0].scenes[0].lines[0].id
    res = client.post("/api/elevenlabs/emotion", json={"line_id": line_id, "direction": 1})
    assert res.status_code in (404, 405)
    assert len(state.undo_stack) == 0

    proj = client.get("/api/project").json()
    assert "elevenlabs_emotions" not in proj
    assert all(ln.emotion_cue == "NEUTRO" for a in state.project.acts for sc in a.scenes for ln in sc.lines)


def test_voice_cast_cycling_and_direct_selection():
    """Tests voice cast cycling (+1 forward, -1 backward wrap-around) and direct selection."""
    state.open_project("demo")
    speaker = "NARRADOR"

    # Direct voice selection
    all_voices = state.elevenlabs._get_merged_voice_catalog()
    assert len(all_voices) >= 2
    first_vid = all_voices[0]["voice_id"]
    second_vid = all_voices[1]["voice_id"]

    res_direct = client.post("/api/elevenlabs/cast", json={"speaker": speaker, "voice_id": first_vid})
    assert res_direct.status_code == 200
    d = res_direct.json()
    assert d["ok"] is True
    assert d["voice_id"] == first_vid
    assert d["character_name"] == speaker

    # Forward cycle (+1)
    res_fwd = client.post("/api/elevenlabs/cast", json={"speaker": speaker, "direction": 1})
    assert res_fwd.status_code == 200
    assert res_fwd.json()["voice_id"] == second_vid

    # Reverse cycle (-1) returns to first voice
    res_rev = client.post("/api/elevenlabs/cast", json={"speaker": speaker, "direction": -1})
    assert res_rev.status_code == 200
    assert res_rev.json()["voice_id"] == first_vid

    # Reverse cycle again wraps around to last voice
    res_wrap = client.post("/api/elevenlabs/cast", json={"speaker": speaker, "direction": -1})
    assert res_wrap.status_code == 200
    last_vid = all_voices[-1]["voice_id"]
    assert res_wrap.json()["voice_id"] == last_vid


def test_quality_mode_toggle_and_cycling():
    """Tests cycling (+1 / -1) and direct selection of ElevenLabs quality mode."""
    state.open_project("demo")

    # Direct set to DRAFT_FLASH
    res1 = client.post("/api/elevenlabs/config", json={"quality_mode": "DRAFT_FLASH"})
    assert res1.status_code == 200
    assert res1.json()["quality_mode"] == "DRAFT_FLASH"

    # Cycle +1 to STUDIO_V3
    res2 = client.post("/api/elevenlabs/config", json={"direction": 1})
    assert res2.status_code == 200
    assert res2.json()["quality_mode"] == "STUDIO_V3"

    # Cycle -1 back to DRAFT_FLASH
    res3 = client.post("/api/elevenlabs/config", json={"direction": -1})
    assert res3.status_code == 200
    assert res3.json()["quality_mode"] == "DRAFT_FLASH"

    # Direct set to STUDIO_V3
    res4 = client.post("/api/elevenlabs/config", json={"quality_mode": "STUDIO_V3"})
    assert res4.status_code == 200
    assert res4.json()["quality_mode"] == "STUDIO_V3"


def test_undo_redo_empty_stack_and_single_step():
    """Tests that undo/redo handle empty stacks gracefully and correctly invert a single mutation."""
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    # Empty stack undo
    res_undo_empty = client.post("/api/project/undo")
    assert res_undo_empty.status_code == 200
    d_ue = res_undo_empty.json()
    assert d_ue["ok"] is False
    assert "Nada para desfazer" in d_ue["spoken"]
    assert d_ue["undo_count"] == 0

    # Empty stack redo
    res_redo_empty = client.post("/api/project/redo")
    assert res_redo_empty.status_code == 200
    d_re = res_redo_empty.json()
    assert d_re["ok"] is False
    assert "Nada para refazer" in d_re["spoken"]
    assert d_re["redo_count"] == 0

    # Perform a mutation (Stem adjustment on VOICES)
    orig_gain = state.project.stems[StemLayer.VOICES].gain_db
    target_gain = orig_gain + 3.0
    res_mut = client.post("/api/mixer/stem", json={"layer": "VOICES", "gain_db": target_gain})
    assert res_mut.status_code == 200
    assert state.project.stems[StemLayer.VOICES].gain_db == target_gain
    assert len(state.undo_stack) == 1
    assert len(state.redo_stack) == 0

    # Undo mutation
    res_undo = client.post("/api/project/undo")
    assert res_undo.status_code == 200
    d_u = res_undo.json()
    assert d_u["ok"] is True
    assert "Desfeito:" in d_u["spoken"]
    assert d_u["undo_count"] == 0
    assert d_u["redo_count"] == 1
    assert state.project.stems[StemLayer.VOICES].gain_db == orig_gain

    # Redo mutation
    res_redo = client.post("/api/project/redo")
    assert res_redo.status_code == 200
    d_r = res_redo.json()
    assert d_r["ok"] is True
    assert "Refeito:" in d_r["spoken"]
    assert d_r["undo_count"] == 1
    assert d_r["redo_count"] == 0
    assert state.project.stems[StemLayer.VOICES].gain_db == target_gain


def test_undo_redo_multi_level_and_stack_depth_limit():
    """Tests multi-level undo stack with up to 55 operations, ensuring max depth 50 is maintained."""
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    # Apply 55 consecutive mutations
    for i in range(55):
        client.post("/api/mixer/stem", json={"layer": "SFX", "gain_db": -20.0 + (i * 0.1)})

    assert len(state.undo_stack) == 50
    assert state.max_undo_depth == 50

    # Undo all 50 operations sequentially
    for step in range(50):
        res = client.post("/api/project/undo")
        assert res.status_code == 200
        assert res.json()["ok"] is True
        assert res.json()["undo_count"] == 49 - step

    # 51st undo should report empty stack
    res_empty = client.post("/api/project/undo")
    assert res_empty.status_code == 200
    assert res_empty.json()["ok"] is False
    assert res_empty.json()["undo_count"] == 0
    assert len(state.redo_stack) == 50


def test_undo_redo_branching_clears_redo():
    """Tests that pushing a new mutation after undo clears the redo stack (branching history)."""
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    # Perform 3 mutations
    client.post("/api/mixer/stem", json={"layer": "MUSIC", "gain_db": -6.0})
    client.post("/api/mixer/stem", json={"layer": "MUSIC", "gain_db": -8.0})
    client.post("/api/mixer/stem", json={"layer": "MUSIC", "gain_db": -10.0})
    assert len(state.undo_stack) == 3

    # Undo 2 times -> redo stack should have 2 items
    client.post("/api/project/undo")
    client.post("/api/project/undo")
    assert len(state.undo_stack) == 1
    assert len(state.redo_stack) == 2

    # New mutation: change spatial preset
    first_line_id = state.project.acts[0].scenes[0].lines[0].id
    client.post("/api/spatial/apply", json={"line_id": first_line_id, "preset": "CAVE_ECHO"})

    # Redo stack must be cleared
    assert len(state.undo_stack) == 2
    assert len(state.redo_stack) == 0

    res_redo = client.post("/api/project/redo")
    assert res_redo.status_code == 200
    assert res_redo.json()["ok"] is False


def test_undo_redo_cleared_on_project_switch():
    """Tests that undo and redo stacks are cleared when opening a new or existing project."""
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    # Mutate demo project
    client.post("/api/mixer/stem", json={"layer": "AMBIENCE", "gain_db": -14.0})
    assert len(state.undo_stack) == 1

    # Open story project
    res_open = client.post("/api/projects/open", json={"filename": "a-ultima-frequencia-da-floresta.echo.json"})
    assert res_open.status_code == 200
    assert len(state.undo_stack) == 0
    assert len(state.redo_stack) == 0


def test_undo_cut_word_restores_text_tokens_and_audio():
    """Tests that undoing a cut-word operation restores the word, word tokens, ripple, and original cache audio."""
    # Open Lucas Story project
    res_open = client.post("/api/projects/open", json={"filename": "a-ultima-frequencia-da-floresta.echo.json"})
    assert res_open.status_code == 200

    sc = state.project.acts[0].scenes[0]
    line1 = sc.lines[0]
    assert line1.id == "line-1"
    assert "escuta?" in line1.text
    assert len(line1.words) == 12
    orig_audio = line1.audio_path
    orig_hash = line1.cache_hash
    orig_end_ms = line1.end_ms
    orig_line2_start = sc.lines[1].start_ms
    orig_w5_start = line1.words[4].start_ms
    orig_w5_end = line1.words[4].end_ms

    # Cut word 5 ("escuta?")
    w5_id = line1.words[4].id
    res_cut = client.post(f"/api/script/cut-word?word_id={w5_id}")
    assert res_cut.status_code == 200

    sc_after = state.project.acts[0].scenes[0]
    l1_after = sc_after.lines[0]
    assert len(l1_after.words) == 11
    assert "escuta?" not in l1_after.text
    assert sc_after.lines[1].start_ms < orig_line2_start

    # Undo the cut
    res_undo = client.post("/api/project/undo")
    assert res_undo.status_code == 200
    assert res_undo.json()["ok"] is True

    # Verification: restored state
    sc_restored = state.project.acts[0].scenes[0]
    l1_restored = sc_restored.lines[0]
    assert "escuta?" in l1_restored.text
    assert len(l1_restored.words) == 12
    assert l1_restored.audio_path == orig_audio
    assert l1_restored.cache_hash == orig_hash
    assert l1_restored.end_ms == orig_end_ms
    assert sc_restored.lines[1].start_ms == orig_line2_start

    # Check word 5 is back in place
    restored_w5 = l1_restored.words[4]
    assert restored_w5.text == "escuta?"
    assert restored_w5.start_ms == orig_w5_start
    assert restored_w5.end_ms == orig_w5_end


def test_diagnostic_simulation_shortcuts():
    """Tests POST /agent/diagnostic/simulate with ctrl+z, ctrl+y, insert and h (T/Shift+T/Ctrl+T removidos)."""
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    # Pre-populate an undo entry
    client.post("/api/mixer/stem", json={"layer": "SFX", "gain_db": -4.0})
    assert len(state.undo_stack) >= 1

    steps = [
        {"action": "KEY", "key": "ctrl+z"},
        {"action": "KEY", "key": "ctrl+y"},
        {"action": "KEY", "key": "insert"},
        {"action": "KEY", "key": "h"},
    ]

    res = client.post(
        "/agent/diagnostic/simulate",
        json={"scenario_name": "Test Shortcuts Undo Cycling", "steps": steps},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["scenario_name"] == "Test Shortcuts Undo Cycling"
    assert len(data["results"]) == 4

    # Assert zero unhandled key anomalies
    step_anomalies = [a for r in data["results"] for a in r.get("anomalies", [])]
    assert step_anomalies == [], f"Unexpected anomalies: {step_anomalies}"

    # Verify spoken contents
    results = data["results"]
    assert "Desfeito:" in results[0]["spoken"]
    assert "Refeito:" in results[1]["spoken"]
    assert "Inserir falas depois" in results[2]["spoken"]
    assert results[2]["active_element_id"] == "insert-lines-textarea"
    assert "Tags de instrução" in results[3]["spoken"]
    assert results[3]["active_element_id"] == "script-timeline-focus-zone"
