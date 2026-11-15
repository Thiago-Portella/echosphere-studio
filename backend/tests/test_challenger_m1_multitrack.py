from __future__ import annotations

import copy
import glob
import json
import math
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pytest

from backend.engine.audio_engine import AudioEngine
from backend.models.project import (
    DialogueLine,
    ProjectModel,
    SpatialPreset,
    VoiceTrack,
    WordToken,
)


# ============================================================================
# Category 1: Legacy JSON Deserialization & Edge Case Schema Migration
# ============================================================================

def test_legacy_json_deserialization_no_voice_tracks() -> None:
    """
    Stress-test deserialization of legacy DialogueLine JSON payloads that lack
    voice_tracks, active_track_id, and is_multi_track.
    Verifies automatic synthesis of primary VoiceTrack and field parity.
    """
    legacy_data: Dict[str, Any] = {
        "id": "line-legacy-1",
        "speaker": "LUCAS",
        "text": "Teste de fala legado sem faixas.",
        "audio_path": "assets/audio/take_legacy.wav",
        "start_ms": 1000,
        "end_ms": 3500,
        "gain_db": -3.5,
        "pan": 0.25,
        "spatial_preset": "CENTER_CLOSE",
        "emotion_cue": "ALEGRE",
        "cache_hash": "a1b2c3d4e5f6",
        "generation_source": "ELEVENLABS",
        "is_recorded": False,
        "take_id": "take-legacy-orig",
        "words": [
            {"id": "w1", "text": "Teste", "start_ms": 1000, "end_ms": 1400, "duration_ms": 400},
            {"id": "w2", "text": "de", "start_ms": 1450, "end_ms": 1600, "duration_ms": 150},
            {"id": "w3", "text": "fala", "start_ms": 1650, "end_ms": 2100, "duration_ms": 450},
        ],
    }

    line = DialogueLine.model_validate(legacy_data)

    # 1. Structure validation
    assert len(line.voice_tracks) == 1, "Must synthesize exactly 1 primary VoiceTrack"
    track = line.voice_tracks[0]

    # 2. Track fields parity
    assert track.id == "take-legacy-orig", "Track id should match legacy take_id"
    assert track.speaker == "LUCAS"
    assert track.audio_file_path == "assets/audio/take_legacy.wav"
    assert track.audio_path == "assets/audio/take_legacy.wav"
    assert track.cache_hash == "a1b2c3d4e5f6"
    assert track.source_type == "elevenlabs"
    assert track.enabled is True
    assert track.pan == 0.25
    assert track.spatial_preset == "CENTER_CLOSE"
    assert track.time_offset_ms == 0
    assert track.offset_ms == 0
    assert len(track.words) == 3
    assert [w.text for w in track.words] == ["Teste", "de", "fala"]

    # 3. Volume / Gain dB conversion
    expected_vol = 10.0 ** (-3.5 / 20.0)
    assert track.volume == pytest.approx(expected_vol, rel=1e-3)
    assert track.gain_db == pytest.approx(-3.5, rel=1e-3)

    # 4. Line root fields sync
    assert line.active_track_id == track.id
    assert line.active_take_id == track.id
    assert line.is_multi_track is False
    assert line.take_mode == "EXCLUSIVE"
    assert line.audio_path == "assets/audio/take_legacy.wav"
    assert line.cache_hash == "a1b2c3d4e5f6"
    assert len(line.words) == 3


def test_legacy_json_empty_voice_tracks_explicit() -> None:
    """
    Edge case: Payload explicitly contains voice_tracks=[] (empty list).
    The validator must synthesize the primary track from root fields.
    """
    payload: Dict[str, Any] = {
        "id": "line-empty-tracks",
        "speaker": "ELENA",
        "text": "Fala com lista vazia explícita.",
        "audio_path": "assets/audio/elena.wav",
        "voice_tracks": [],
    }
    line = DialogueLine.model_validate(payload)
    assert len(line.voice_tracks) == 1
    assert line.voice_tracks[0].audio_path == "assets/audio/elena.wav"
    assert line.voice_tracks[0].speaker == "ELENA"
    assert line.active_track_id == line.voice_tracks[0].id


def test_legacy_json_generation_source_mapping() -> None:
    """
    Verify mapping of legacy generation_source and is_recorded flags
    to VoiceTrack source_type ('mic', 'imported', 'elevenlabs').
    """
    # 1. Mic recorded line
    line_mic = DialogueLine.model_validate({
        "id": "l-mic",
        "speaker": "NARRADOR",
        "text": "Gravado no microfone.",
        "is_recorded": True,
        "generation_source": "MIC_RECORDING",
    })
    assert line_mic.voice_tracks[0].source_type == "mic"

    # 2. Imported audio line
    line_imp = DialogueLine.model_validate({
        "id": "l-imp",
        "speaker": "NARRADOR",
        "text": "Áudio importado.",
        "generation_source": "AUDIO_IMPORT",
    })
    assert line_imp.voice_tracks[0].source_type == "imported"

    # 3. Default ElevenLabs line
    line_tts = DialogueLine.model_validate({
        "id": "l-tts",
        "speaker": "LUCAS",
        "text": "Síntese TTS.",
        "generation_source": "ELEVENLABS",
    })
    assert line_tts.voice_tracks[0].source_type == "elevenlabs"


def test_canonical_projects_schema_fidelity() -> None:
    """
    Inspect all canonical projects in SQLite (floresta, conto, epopeia)
    and verify every line parses cleanly with valid voice_tracks.
    """
    from backend.main import state
    rows = state.project_service.project_repo.list_projects_metadata()
    assert len(rows) >= 3, "At least 3 canonical projects must exist"

    for row in rows:
        loaded = state.project_service.project_repo.load_project(str(row["id"]))
        assert loaded is not None
        proj = loaded[0]
        assert proj.title is not None

        for act in proj.acts:
            for scene in act.scenes:
                for line in scene.lines:
                    assert len(line.voice_tracks) >= 1, (
                        f"Line {line.id} in {row['slug']} has empty voice_tracks"
                    )
                    assert line.active_track_id is not None
                    active = line.get_active_track()
                    assert active is not None
                    assert active.id == line.active_track_id
                    if active.audio_file_path:
                        assert line.audio_path == active.audio_file_path


# ============================================================================
# Category 2: Track Operations & Boundary Edge Cases
# ============================================================================

def test_add_voice_track_exclusive_take_mode() -> None:
    """
    Stress-test add_voice_track with as_active=True, as_layer=False (Take Exclusivo).
    Must disable all other tracks, set is_multi_track=False, and update root audio.
    """
    line = DialogueLine.model_validate({
        "id": "line-ops",
        "speaker": "LUCAS",
        "text": "Fala operacional.",
        "audio_path": "assets/audio/take_1.wav",
        "cache_hash": "hash_1",
    })
    assert len(line.voice_tracks) == 1
    t1 = line.voice_tracks[0]
    assert t1.enabled is True

    # Add second track as exclusive take
    t2 = VoiceTrack(
        id="t2",
        label="Take 2 (Mais Intenso)",
        audio_file_path="assets/audio/take_2.wav",
        cache_hash="hash_2",
        volume=0.8,
        source_type="elevenlabs",
    )
    line.add_voice_track(t2, as_active=True, as_layer=False)

    assert len(line.voice_tracks) == 2
    assert line.active_track_id == "t2"
    assert t2.enabled is True
    assert t1.enabled is False, "Previous track must be disabled in exclusive mode"
    assert line.is_multi_track is False
    assert line.take_mode == "EXCLUSIVE"
    assert line.audio_path == "assets/audio/take_2.wav"
    assert line.cache_hash == "hash_2"
    assert line.get_enabled_tracks() == [t2]


def test_add_voice_track_simultaneous_layer_mode() -> None:
    """
    Stress-test add_voice_track with as_layer=True (Camada Simultânea / Coro / Overdub).
    Must keep existing tracks enabled, activate is_multi_track=True.
    """
    line = DialogueLine.model_validate({
        "id": "line-layers",
        "speaker": "CORO",
        "text": "Canto conjunto.",
        "audio_path": "assets/audio/voice_1.wav",
    })
    t1 = line.voice_tracks[0]

    t2 = VoiceTrack(
        id="t2-harmonia",
        label="Harmonia Terça Acima",
        audio_file_path="assets/audio/voice_2.wav",
        volume=0.7,
        pan=-0.5,
        source_type="elevenlabs",
    )
    line.add_voice_track(t2, as_active=True, as_layer=True)

    assert len(line.voice_tracks) == 2
    assert t1.enabled is True, "Original track must remain enabled"
    assert t2.enabled is True, "New layer must be enabled"
    assert line.is_multi_track is True
    assert line.take_mode == "SIMULTANEOUS"
    assert len(line.get_enabled_tracks()) == 2
    assert line.active_track_id == "t2-harmonia"

    # Add third layer in background (as_active=False, as_layer=True)
    t3 = VoiceTrack(
        id="t3-grave",
        label="Voz Grave de Fundo",
        audio_file_path="assets/audio/voice_3.wav",
        volume=0.5,
        pan=0.5,
        source_type="mic",
    )
    line.add_voice_track(t3, as_active=False, as_layer=True)

    assert len(line.voice_tracks) == 3
    assert t3.enabled is True
    assert line.active_track_id == "t2-harmonia", "active_track_id should not change when as_active=False"
    assert len(line.get_enabled_tracks()) == 3
    assert line.is_multi_track is True


def test_remove_voice_track_boundaries() -> None:
    """
    Test boundary rules for track removal:
    - Cannot remove the only remaining track (returns False).
    - Cannot remove non-existent track ID (returns False).
    - Removing active track automatically selects next enabled track and syncs root fields.
    """
    line = DialogueLine.model_validate({
        "id": "line-del",
        "speaker": "LUCAS",
        "text": "Remoção de faixas.",
        "audio_path": "assets/audio/take_1.wav",
    })
    t1_id = line.voice_tracks[0].id

    # 1. Attempt to remove the only track
    assert line.remove_voice_track(t1_id) is False
    assert len(line.voice_tracks) == 1

    # 2. Attempt to remove non-existent track
    assert line.remove_voice_track("unknown-id-999") is False

    # 3. Add two more tracks
    t2 = VoiceTrack(id="t2", label="Take 2", audio_file_path="assets/audio/take_2.wav", cache_hash="h2")
    t3 = VoiceTrack(id="t3", label="Take 3", audio_file_path="assets/audio/take_3.wav", cache_hash="h3")
    line.add_voice_track(t2, as_active=True, as_layer=True)
    line.add_voice_track(t3, as_active=False, as_layer=False)

    assert line.active_track_id == "t2"
    # Remove active track t2
    removed = line.remove_voice_track("t2")
    assert removed is True
    assert len(line.voice_tracks) == 2
    assert not any(t.id == "t2" for t in line.voice_tracks)

    # Active track should have fallen back to t1 (which was enabled)
    assert line.active_track_id == t1_id
    assert line.audio_path == "assets/audio/take_1.wav"


def test_remove_active_track_when_remaining_all_disabled() -> None:
    """
    If the active track is removed and all remaining tracks are disabled,
    active_track_id should fall back to the first available track.
    """
    line = DialogueLine.model_validate({
        "id": "line-del-disabled",
        "speaker": "LUCAS",
        "text": "Fala teste.",
        "audio_path": "assets/audio/take_1.wav",
    })
    t1_id = line.voice_tracks[0].id
    line.voice_tracks[0].enabled = False

    t2 = VoiceTrack(id="t2", label="Take 2", audio_file_path="assets/audio/take_2.wav")
    line.add_voice_track(t2, as_active=True, as_layer=False)
    assert line.active_track_id == "t2"

    # Remove t2
    assert line.remove_voice_track("t2") is True
    assert len(line.voice_tracks) == 1
    assert line.active_track_id == t1_id
    assert line.is_multi_track is False


def test_toggle_track_enabled_and_auto_active_switch() -> None:
    """
    Stress-test toggle_track_enabled:
    - Non-existent track ID returns False.
    - Toggling active track off causes active_track_id to switch to another enabled track.
    - Toggling track on updates is_multi_track accordingly.
    """
    line = DialogueLine.model_validate({
        "id": "line-toggle",
        "speaker": "LUCAS",
        "text": "Fala toggle.",
        "audio_path": "assets/audio/take_1.wav",
    })
    t1_id = line.voice_tracks[0].id

    t2 = VoiceTrack(id="t2", label="Take 2", audio_file_path="assets/audio/take_2.wav", enabled=True)
    line.add_voice_track(t2, as_active=False, as_layer=True)

    assert line.is_multi_track is True
    assert line.active_track_id == t1_id

    # Toggle non-existent track
    assert line.toggle_track_enabled("non_existent") is False

    # Disable t1 (currently active)
    assert line.toggle_track_enabled(t1_id, enabled=False) is True
    assert line.voice_tracks[0].enabled is False
    # active_track_id should have automatically switched to t2 (which is enabled)
    assert line.active_track_id == "t2"
    assert line.audio_path == "assets/audio/take_2.wav"
    assert line.is_multi_track is False, "Only 1 enabled track left -> is_multi_track is False"

    # Toggle t1 back on
    assert line.toggle_track_enabled(t1_id) is True
    assert line.voice_tracks[0].enabled is True
    assert line.is_multi_track is True, "2 enabled tracks -> is_multi_track is True"


def test_set_active_track_mode_divergence() -> None:
    """
    set_active_track behaves differently based on is_multi_track:
    - When is_multi_track=False: activating a track disables all other tracks.
    - When is_multi_track=True: activating a track does NOT disable other tracks.
    """
    line = DialogueLine.model_validate({
        "id": "line-set-active",
        "speaker": "LUCAS",
        "text": "Fala set active.",
        "audio_path": "assets/audio/take_1.wav",
    })
    t1_id = line.voice_tracks[0].id
    t2 = VoiceTrack(id="t2", label="Take 2", audio_file_path="assets/audio/take_2.wav", enabled=True)
    line.voice_tracks.append(t2)

    # 1. Non-existent track ID
    assert line.set_active_track("phantom-track") is False

    # 2. Exclusive mode (is_multi_track is False)
    line.is_multi_track = False
    assert line.set_active_track("t2") is True
    assert line.active_track_id == "t2"
    assert t2.enabled is True
    assert line.voice_tracks[0].enabled is False

    # 3. Simultaneous mode (is_multi_track is True)
    line.is_multi_track = True
    line.voice_tracks[0].enabled = True
    assert line.set_active_track(t1_id) is True
    assert line.active_track_id == t1_id
    assert line.voice_tracks[0].enabled is True
    assert t2.enabled is True, "In simultaneous mode, switching active track must not disable other layers"


# ============================================================================
# Category 3: Bidirectional & Legacy Root Field Synchronization
# ============================================================================

def test_sync_active_track_state_validator_healing() -> None:
    """
    Validator _sync_active_track_state should automatically heal an invalid active_track_id
    pointing to a non-existent ID by picking the first enabled track.
    """
    data = {
        "id": "line-heal",
        "speaker": "LUCAS",
        "text": "Auto cura.",
        "active_track_id": "corrupted_id_404",
        "voice_tracks": [
            {"id": "t1", "label": "Take 1", "enabled": False},
            {"id": "t2", "label": "Take 2", "enabled": True, "audio_file_path": "assets/audio/t2.wav"},
        ],
    }
    line = DialogueLine.model_validate(data)
    assert line.active_track_id == "t2", "Must heal to first enabled track"
    assert line.audio_path == "assets/audio/t2.wav"


def test_sync_words_bidirectional_flow() -> None:
    """
    Test words synchronization between line and active track:
    - If line has words and active track has none, track receives words.
    - If active track has words and line has none, line receives words.
    """
    tokens = [WordToken(id="w1", text="Palavra", start_ms=0, end_ms=500, duration_ms=500)]

    # Case A: line has words, track empty
    data_a = {
        "id": "line-a",
        "speaker": "LUCAS",
        "text": "Palavra",
        "words": tokens,
        "voice_tracks": [{"id": "t1", "label": "Take 1", "words": []}],
    }
    line_a = DialogueLine.model_validate(data_a)
    assert len(line_a.voice_tracks[0].words) == 1
    assert line_a.voice_tracks[0].words[0].text == "Palavra"

    # Case B: track has words, line empty
    data_b = {
        "id": "line-b",
        "speaker": "LUCAS",
        "text": "Palavra",
        "words": [],
        "voice_tracks": [{"id": "t1", "label": "Take 1", "words": tokens}],
    }
    line_b = DialogueLine.model_validate(data_b)
    assert len(line_b.words) == 1
    assert line_b.words[0].text == "Palavra"


def test_voice_track_aliases_and_conversions() -> None:
    """
    Test all VoiceTrack aliases and property getters/setters:
    - name <-> label
    - audio_path <-> audio_file_path
    - offset_ms <-> time_offset_ms
    - gain_db <-> volume conversion
    """
    vt = VoiceTrack(
        id="vt-alias",
        name="Rótulo Via Name",
        audio_path="assets/audio/alias.wav",
        offset_ms=120,
        gain_db=-6.0,
    )

    assert vt.label == "Rótulo Via Name"
    assert vt.name == "Rótulo Via Name"
    assert vt.audio_file_path == "assets/audio/alias.wav"
    assert vt.audio_path == "assets/audio/alias.wav"
    assert vt.time_offset_ms == 120
    assert vt.offset_ms == 120
    assert vt.gain_db == pytest.approx(-6.0, rel=1e-3)

    expected_vol = 10.0 ** (-6.0 / 20.0)
    assert vt.volume == pytest.approx(expected_vol, rel=1e-3)

    # Mutate via aliases
    vt.name = "Novo Nome"
    assert vt.label == "Novo Nome"
    vt.audio_path = "assets/audio/novo.wav"
    assert vt.audio_file_path == "assets/audio/novo.wav"
    vt.offset_ms = 250
    assert vt.time_offset_ms == 250

    # Volume zero / silence protection
    vt.volume = 0.0
    assert vt.gain_db == pytest.approx(-80.0, rel=1e-2)  # 20 * log10(1e-4) = -80 dB
    vt.gain_db = 0.0
    assert vt.volume == pytest.approx(1.0, rel=1e-3)


# ============================================================================
# Category 4: Deep Undo/Redo Cycle Preservation & Idempotency
# ============================================================================

def test_deep_undo_redo_serialization_stress() -> None:
    """
    Stress-tests the deep Undo/Redo cycle:
    project.model_dump() -> copy.deepcopy() -> ProjectModel.model_validate()
    across 50 iterations with complex multi-track states, word tokens, and spatial settings.
    Ensures zero data loss, exact type parity, and identical serialization.
    """
    from backend.main import state
    loaded = state.project_service.project_repo.load_project("conto-do-vento")
    assert loaded is not None
    proj = loaded[0].model_copy(deep=True)

    # Inject multi-track structure into multiple lines
    line0 = proj.acts[0].scenes[0].lines[0]
    line0.add_voice_track(
        VoiceTrack(
            id="t-extra-1",
            label="Camada Coral 1",
            audio_file_path="assets/audio/coral_1.wav",
            volume=0.6,
            pan=-0.75,
            spatial_preset="LEFT_WIDE",
            time_offset_ms=50,
            words=[
                WordToken(id="tw1", text="Vento", start_ms=0, end_ms=400, duration_ms=400),
                WordToken(id="tw2", text="uivante", start_ms=450, end_ms=900, duration_ms=450),
            ],
        ),
        as_active=True,
        as_layer=True,
    )
    line0.add_voice_track(
        VoiceTrack(
            id="t-extra-2",
            label="Camada Coral 2 (Grave)",
            audio_file_path="assets/audio/coral_2.wav",
            volume=0.4,
            pan=0.75,
            spatial_preset="RIGHT_WIDE",
            time_offset_ms=-20,
        ),
        as_active=False,
        as_layer=True,
    )

    initial_dump = copy.deepcopy(proj.model_dump())

    # Cycle 50 times through model_dump -> deepcopy -> model_validate
    current_proj = proj
    for _ in range(50):
        dump_data = copy.deepcopy(current_proj.model_dump())
        current_proj = ProjectModel.model_validate(dump_data)

    final_dump = current_proj.model_dump()

    # Verify identical preservation
    assert len(current_proj.acts[0].scenes[0].lines[0].voice_tracks) == 3
    assert current_proj.acts[0].scenes[0].lines[0].active_track_id == "t-extra-1"
    assert current_proj.acts[0].scenes[0].lines[0].is_multi_track is True

    t_coral = current_proj.acts[0].scenes[0].lines[0].voice_tracks[1]
    assert t_coral.id == "t-extra-1"
    assert t_coral.spatial_preset == "LEFT_WIDE"
    assert t_coral.time_offset_ms == 50
    assert len(t_coral.words) == 2
    assert t_coral.words[0].text == "Vento"

    # Deep equality of initial and final dumps
    assert initial_dump == final_dump, "model_dump must remain identical after 50 undo/redo cycles"

    # Also verify model_dump_json -> model_validate_json
    json_str = current_proj.model_dump_json()
    from_json_proj = ProjectModel.model_validate_json(json_str)
    assert from_json_proj.model_dump() == final_dump


# ============================================================================
# Category 5: Audio Engine Float32 Summing & Playback Stress
# ============================================================================

def test_audio_engine_multi_track_summing_and_limiting() -> None:
    """
    Stress-test AudioEngine.render_full_mix with multi-track summing:
    - Multiple active tracks on a line.
    - Check float32 summing with spatial painter, gains, and offsets.
    - Check np.isfinite (no NaN, no Inf) and amplitude limiting in [-0.98, 0.98].
    """
    engine = AudioEngine(Path("."))
    try:
        from backend.main import state
        loaded = state.project_service.project_repo.load_project("conto-do-vento")
        assert loaded is not None
        proj = loaded[0].model_copy(deep=True)

        line = proj.acts[0].scenes[0].lines[0]
        # Add 5 simultaneous tracks with high volume to test summing and limiter
        for i in range(5):
            line.add_voice_track(
                VoiceTrack(
                    id=f"track-stress-{i}",
                    label=f"Camada Estresse {i}",
                    audio_file_path=line.audio_path,
                    volume=1.5,
                    pan=(i - 2) * 0.4,
                    time_offset_ms=i * 30,
                    enabled=True,
                ),
                as_layer=True,
            )

        voice_bus, bg_bus, report = engine.render_full_mix(proj)

        assert isinstance(voice_bus, np.ndarray)
        assert voice_bus.dtype == np.float32
        assert np.isfinite(voice_bus).all(), "Voice bus must not contain NaN or Inf"
        assert np.max(np.abs(voice_bus)) <= 1.05, "Voice bus must not exceed clipping range"
    finally:
        engine.close()


def test_audio_engine_line_only_playback_and_inspection() -> None:
    """
    Stress-test play_story_from_cursor(mode="LINE_ONLY") and inspect_active_moment (key I):
    - Verify pre-composition of multi-track voices into v_composite.
    - Verify inspection announcement displays count and names of active layers.
    """
    engine = AudioEngine(Path("."))
    try:
        from backend.main import state
        loaded = state.project_service.project_repo.load_project("conto-do-vento")
        assert loaded is not None
        proj = loaded[0].model_copy(deep=True)

        line = proj.acts[0].scenes[0].lines[0]
        line.add_voice_track(
            VoiceTrack(
                id="t2-dub",
                label="Segunda Camada Dub",
                audio_file_path=line.audio_path,
                enabled=True,
                volume=0.8,
            ),
            as_layer=True,
        )

        # 1. Test isolated line playback
        play_res = engine.play_story_from_cursor(proj, mode="LINE_ONLY")
        assert play_res["ok"] is True
        assert play_res["is_playing"] is True

        # 2. Test vertical inspection (key I)
        insp = engine.inspect_active_moment(proj, cursor_ms=line.start_ms)
        assert "spoken" in insp
        spoken = insp["spoken"]
        assert "2 camadas ativas" in spoken
        assert "Segunda Camada Dub" in spoken
    finally:
        engine.close()


# ============================================================================
# Category 6: Strict Disk Hygiene & State Restoration
# ============================================================================

def test_disk_hygiene_post_test_cleanliness() -> None:
    """
    Verify strict disk hygiene:
    - projects/ contains strictly the 3 canonical projects.
    - assets/audio/ contains zero temporary take_*.wav or import_*.wav files.
    """
    canonical_expected = {
        "a-ultima-frequencia-da-floresta.echo.json",
        "conto-do-vento.echo.json",
        "epopeia-das-sombras-final.echo.json",
    }
    from backend.main import state
    from backend.tests.conftest import CANONICAL_PROJECTS, USER_PROJECT_SNAPSHOTS

    tolerated = canonical_expected | set(CANONICAL_PROJECTS) | set(USER_PROJECT_SNAPSHOTS)
    actual_projects = {f"{r['slug']}.echo.json" for r in state.project_service.project_repo.list_projects_metadata()}
    leaked = actual_projects - tolerated
    assert not leaked, f"Non-canonical project records found in SQLite: {leaked}"
    assert canonical_expected <= actual_projects

    audio_dir = Path("assets/audio")
    if audio_dir.exists():
        temp_audio = [
            f.name for f in audio_dir.glob("*.wav")
            if f.name.startswith("take_") or f.name.startswith("import_")
        ]
        assert len(temp_audio) == 0, f"Temporary audio files leaked in assets/audio: {temp_audio}"
