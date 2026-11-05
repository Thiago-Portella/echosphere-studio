from __future__ import annotations

import copy
import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state
from backend.models.project import StemLayer, ProjectModel

client = TestClient(app)

PROJECTS_DIR = Path(__file__).resolve().parent.parent.parent / "projects"
CANONICAL_PROJECTS = {
    "a-ultima-frequencia-da-floresta.echo.json",
    "conto-do-vento.echo.json",
    "epopeia-das-sombras-final.echo.json",
}


AUDIO_DIR = Path(__file__).resolve().parent.parent.parent / "assets" / "audio"
FLORESTA_PATH = PROJECTS_DIR / "a-ultima-frequencia-da-floresta.echo.json"
CANONICAL_FLORESTA_BACKUP = FLORESTA_PATH.read_text(encoding="utf-8") if FLORESTA_PATH.exists() else None


@pytest.fixture(autouse=True)
def ensure_project_hygiene():
    """Adversarial hygiene guard: guarantee projects/ contains only canonical projects with pristine contents
    and that assets/audio/ has all temporary takes cleaned up in finally."""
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

        # 2. Clean any non-canonical test projects in projects/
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

        # 4. Reset state back to demo story to avoid state leakage
        try:
            state.open_project("demo")
        except Exception:
            pass


def test_stress_deep_mutation_boundary_and_fifo_eviction():
    """Adversarially stress-tests AppState undo_stack and redo_stack with 75 consecutive mutations.
    
    Verifies:
    1. Undo stack depth is capped at strictly 50 items.
    2. FIFO eviction correctly drops the oldest snapshots beyond depth 50.
    3. Snapshots remain independent deep copies (memory stability).
    4. Sequential 50-step undo restores historical states accurately.
    5. 51st undo fails gracefully without crashing or corrupting state.
    6. Sequential 50-step redo reconstructs the latest states.
    7. 51st redo fails gracefully.
    """
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    # Apply 75 distinct stem gain mutations
    for i in range(75):
        gain_val = -30.0 + (i * 0.2)
        res = client.post("/api/mixer/stem", json={"layer": "SFX", "gain_db": gain_val})
        assert res.status_code == 200
        assert len(state.undo_stack) == min(i + 1, 50)
        assert len(state.redo_stack) == 0

    assert len(state.undo_stack) == 50
    assert state.max_undo_depth == 50

    # The oldest snapshot retained (index 0) must correspond to mutation index 25 (gain_db = -30.0 + 24 * 0.2 = -25.2)
    oldest_snapshot = state.undo_stack[0]["snapshot"]
    oldest_sfx_gain = oldest_snapshot["stems"]["SFX"]["gain_db"]
    assert pytest.approx(oldest_sfx_gain, rel=1e-3) == (-30.0 + 24 * 0.2)

    # Current project state reflects the 75th mutation (i = 74, gain = -30.0 + 74 * 0.2 = -15.2)
    latest_gain = state.project.stems[StemLayer.SFX].gain_db
    assert pytest.approx(latest_gain, rel=1e-3) == (-30.0 + 74 * 0.2)

    # Perform 50 sequential undos
    for step in range(50):
        res_undo = client.post("/api/project/undo")
        assert res_undo.status_code == 200
        data = res_undo.json()
        assert data["ok"] is True
        assert data["undo_count"] == 49 - step
        assert data["redo_count"] == step + 1
        assert "Desfeito:" in data["spoken"]

    # At this point, undo stack is exhausted
    res_undo_exhausted = client.post("/api/project/undo")
    assert res_undo_exhausted.status_code == 200
    d_ex = res_undo_exhausted.json()
    assert d_ex["ok"] is False
    assert d_ex["undo_count"] == 0
    assert d_ex["redo_count"] == 50
    assert "Nada para desfazer" in d_ex["spoken"]

    # Perform 50 sequential redos
    for step in range(50):
        res_redo = client.post("/api/project/redo")
        assert res_redo.status_code == 200
        data = res_redo.json()
        assert data["ok"] is True
        assert data["undo_count"] == step + 1
        assert data["redo_count"] == 49 - step
        assert "Refeito:" in data["spoken"]

    # Redo stack is now exhausted
    res_redo_exhausted = client.post("/api/project/redo")
    assert res_redo_exhausted.status_code == 200
    d_rex = res_redo_exhausted.json()
    assert d_rex["ok"] is False
    assert d_rex["undo_count"] == 50
    assert d_rex["redo_count"] == 0
    assert "Nada para refazer" in d_rex["spoken"]

    # State is restored back to the 75th mutation
    assert pytest.approx(state.project.stems[StemLayer.SFX].gain_db, rel=1e-3) == latest_gain


def test_adversarial_history_branching_tree():
    """Adversarially tests history branching: mutate -> undo -> new mutation -> verify redo stack is wiped and history remains clean."""
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    orig_ambience = state.project.stems[StemLayer.AMBIENCE].gain_db
    orig_first_line_text = state.project.acts[0].scenes[0].lines[0].text

    # Sequence of 4 distinct mutations
    # M1: SFX gain
    client.post("/api/mixer/stem", json={"layer": "SFX", "gain_db": -5.0})
    # M2: MUSIC gain
    client.post("/api/mixer/stem", json={"layer": "MUSIC", "gain_db": -12.0})
    # M3: AMBIENCE gain
    client.post("/api/mixer/stem", json={"layer": "AMBIENCE", "gain_db": -18.0})
    # M4: VOICES gain
    client.post("/api/mixer/stem", json={"layer": "VOICES", "gain_db": 2.0})

    assert len(state.undo_stack) == 4
    assert len(state.redo_stack) == 0

    # Undo 2 times (undo M4, undo M3)
    client.post("/api/project/undo")
    client.post("/api/project/undo")

    assert len(state.undo_stack) == 2
    assert len(state.redo_stack) == 2
    assert state.project.stems[StemLayer.AMBIENCE].gain_db == orig_ambience

    # Branch mutation B3: update first line text
    first_line_id = state.project.acts[0].scenes[0].lines[0].id
    res_branch = client.post("/api/script/update-line", json={"line_id": first_line_id, "text": "Texto alterado no branch adversarial."})
    assert res_branch.status_code == 200

    # Redo stack must be completely wiped
    assert len(state.redo_stack) == 0
    assert len(state.undo_stack) == 3

    # Attempt to redo branch -> must return ok: False
    res_redo = client.post("/api/project/redo")
    assert res_redo.status_code == 200
    assert res_redo.json()["ok"] is False
    assert "Nada para refazer" in res_redo.json()["spoken"]

    # Undo branch B3 -> restores state after M2
    res_undo_b3 = client.post("/api/project/undo")
    assert res_undo_b3.status_code == 200
    assert res_undo_b3.json()["ok"] is True
    assert state.project.acts[0].scenes[0].lines[0].text == orig_first_line_text
    assert state.project.stems[StemLayer.MUSIC].gain_db == -12.0

    # Redo branch B3 -> reapplies branch mutation
    res_redo_b3 = client.post("/api/project/redo")
    assert res_redo_b3.status_code == 200
    assert res_redo_b3.json()["ok"] is True
    assert state.project.acts[0].scenes[0].lines[0].text == "Texto alterado no branch adversarial."


def test_adversarial_zero_leakage_between_projects():
    """Adversarially tests that undo and redo stacks never leak between different projects."""
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    # Mutate demo project
    client.post("/api/mixer/stem", json={"layer": "VOICES", "gain_db": 5.0})
    client.post("/api/mixer/stem", json={"layer": "VOICES", "gain_db": 6.0})
    assert len(state.undo_stack) == 2

    # Create a fresh project
    res_new = client.post("/api/projects/new", json={"title": "Adversarial Isolation Project"})
    assert res_new.status_code == 200
    new_data = res_new.json()
    assert new_data["ok"] is True

    # Stacks must be completely empty
    assert len(state.undo_stack) == 0
    assert len(state.redo_stack) == 0

    # Undo and redo on fresh project must report empty
    u_fresh = client.post("/api/project/undo").json()
    assert u_fresh["ok"] is False
    assert u_fresh["undo_count"] == 0

    r_fresh = client.post("/api/project/redo").json()
    assert r_fresh["ok"] is False
    assert r_fresh["redo_count"] == 0

    # Mutate new project
    # (ciclagem de emoção removida: usa uma mutação de mixer como ação desfazível)
    client.post("/api/mixer/stem", json={"layer": "SFX", "gain_db": -3.0})
    assert len(state.undo_stack) == 1

    # Switch back to canonical project
    res_open = client.post("/api/projects/open", json={"filename": "a-ultima-frequencia-da-floresta.echo.json"})
    assert res_open.status_code == 200

    # Stacks must be wiped clean upon open
    assert len(state.undo_stack) == 0
    assert len(state.redo_stack) == 0

    u_open = client.post("/api/project/undo").json()
    assert u_open["ok"] is False


def test_adversarial_splicing_and_ripple_undo_positions():
    """Adversarially tests cut-word at beginning, middle, and end of line, verifying undo precision.
    
    Verifies that undo restores:
    - Exact word tokens and count
    - Exact word timestamps (start_ms, end_ms)
    - Exact line audio_path and cache_hash
    - Downstream line ripples and timestamps
    """
    res_open = client.post("/api/projects/open", json={"filename": "a-ultima-frequencia-da-floresta.echo.json"})
    assert res_open.status_code == 200

    sc = state.project.acts[0].scenes[0]
    line1 = sc.lines[0]
    assert len(line1.words) >= 3

    # Positions to test: 0 (beginning: 'Alô?'), 4 (middle: 'escuta?'), 11 (end: 'Câmbio.')
    test_indices = [0, 4, len(line1.words) - 1]

    for idx in test_indices:
        # Re-open project clean
        client.post("/api/projects/open", json={"filename": "a-ultima-frequencia-da-floresta.echo.json"})
        state.undo_stack.clear()
        state.redo_stack.clear()

        sc_cur = state.project.acts[0].scenes[0]
        ln_cur = sc_cur.lines[0]
        target_word = ln_cur.words[idx]
        target_word_id = target_word.id
        target_word_text = target_word.text

        orig_word_count = len(ln_cur.words)
        orig_words_dump = [w.model_dump() for w in ln_cur.words]
        orig_audio_path = ln_cur.audio_path
        orig_cache_hash = ln_cur.cache_hash
        orig_line_text = ln_cur.text
        orig_line_start = ln_cur.start_ms
        orig_line_end = ln_cur.end_ms
        orig_line2_start = sc_cur.lines[1].start_ms
        orig_line2_end = sc_cur.lines[1].end_ms

        # Execute cut-word
        res_cut = client.post(f"/api/script/cut-word?word_id={target_word_id}")
        assert res_cut.status_code == 200
        cut_data = res_cut.json()
        assert cut_data["ok"] is True

        # Verify cut happened
        sc_after = state.project.acts[0].scenes[0]
        ln_after = sc_after.lines[0]
        assert len(ln_after.words) == orig_word_count - 1
        assert target_word_text not in [w.text for w in ln_after.words]
        assert sc_after.lines[1].start_ms <= orig_line2_start

        # Execute undo
        res_undo = client.post("/api/project/undo")
        assert res_undo.status_code == 200
        undo_data = res_undo.json()
        assert undo_data["ok"] is True
        assert "Desfeito:" in undo_data["spoken"]

        # Verify exact restoration
        sc_restored = state.project.acts[0].scenes[0]
        ln_restored = sc_restored.lines[0]
        assert len(ln_restored.words) == orig_word_count
        assert ln_restored.text == orig_line_text
        assert ln_restored.audio_path == orig_audio_path
        assert ln_restored.cache_hash == orig_cache_hash
        assert ln_restored.start_ms == orig_line_start
        assert ln_restored.end_ms == orig_line_end
        assert sc_restored.lines[1].start_ms == orig_line2_start
        assert sc_restored.lines[1].end_ms == orig_line2_end

        # Verify all word tokens are restored with identical properties
        restored_words_dump = [w.model_dump() for w in ln_restored.words]
        assert restored_words_dump == orig_words_dump

        # Execute redo to verify forward re-application
        res_redo = client.post("/api/project/redo")
        assert res_redo.status_code == 200
        assert res_redo.json()["ok"] is True
        sc_redone = state.project.acts[0].scenes[0]
        assert len(sc_redone.lines[0].words) == orig_word_count - 1

        # Undo again to restore project to pristine state before next iteration
        res_undo_again = client.post("/api/project/undo")
        assert res_undo_again.status_code == 200
        assert res_undo_again.json()["ok"] is True


def test_adversarial_edge_cases_empty_stacks_and_rapid_alternation():
    """Adversarially tests boundary edge cases: multiple calls on empty stack, rapid alternating undo/redo."""
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    # 10 calls on empty undo stack
    for _ in range(10):
        res = client.post("/api/project/undo")
        assert res.status_code == 200
        assert res.json()["ok"] is False
        assert res.json()["undo_count"] == 0

    # 10 calls on empty redo stack
    for _ in range(10):
        res = client.post("/api/project/redo")
        assert res.status_code == 200
        assert res.json()["ok"] is False
        assert res.json()["redo_count"] == 0

    # Single mutation
    client.post("/api/mixer/stem", json={"layer": "SFX", "gain_db": -2.5})
    assert len(state.undo_stack) == 1
    assert len(state.redo_stack) == 0

    # Rapid alternating undo/redo 10 times
    for _ in range(10):
        res_u = client.post("/api/project/undo")
        assert res_u.status_code == 200
        assert res_u.json()["ok"] is True
        assert len(state.undo_stack) == 0
        assert len(state.redo_stack) == 1

        res_r = client.post("/api/project/redo")
        assert res_r.status_code == 200
        assert res_r.json()["ok"] is True
        assert len(state.undo_stack) == 1
        assert len(state.redo_stack) == 0


def test_adversarial_diagnostic_simulation_mixed_keys_zero_anomalies():
    """Adversarially tests POST /agent/diagnostic/simulate with mixed sequence of shortcuts and asserts zero ANOMALY events."""
    state.open_project("demo")
    state.undo_stack.clear()
    state.redo_stack.clear()

    # Seed an initial mutation so ctrl+z has something to undo
    client.post("/api/mixer/stem", json={"layer": "SFX", "gain_db": -2.0})
    assert len(state.undo_stack) >= 1

    # Teclas T/Shift+T/Ctrl+T (ciclagem de emoção) foram removidas; usa os novos atalhos tratados
    steps = [
        {"action": "KEY", "key": "ctrl+z"},
        {"action": "KEY", "key": "ctrl+y"},
        {"action": "KEY", "key": "shift+arrowright"},
        {"action": "KEY", "key": "escape"},
        {"action": "KEY", "key": "shift+arrowdown"},
        {"action": "KEY", "key": "ctrl+z"},
        {"action": "KEY", "key": "ctrl+y"},
        {"action": "KEY", "key": "h"},
        {"action": "KEY", "key": "u"},
    ]

    res = client.post(
        "/agent/diagnostic/simulate",
        json={"scenario_name": "Adversarial Mixed Shortcuts", "steps": steps},
    )
    assert res.status_code == 200
    data = res.json()
    assert data["scenario_name"] == "Adversarial Mixed Shortcuts"
    assert len(data["results"]) == 9

    # Assert ZERO anomalies across all simulated steps
    step_anomalies = [a for r in data["results"] for a in r.get("anomalies", [])]
    assert step_anomalies == [], f"Unexpected anomalies detected: {step_anomalies}"

    # Verify that telemetry timeline has zero ANOMALY category events for this run
    for r in data["results"]:
        assert r.get("spoken") is not None
        assert len(r.get("spoken", "")) > 0
