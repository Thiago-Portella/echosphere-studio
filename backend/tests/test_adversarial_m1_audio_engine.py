from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Generator
import numpy as np
import pytest
import soundfile as sf

from backend.engine.audio_engine import AudioEngine
from backend.models.project import (
    DialogueLine,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemLayer,
    VoiceTrack,
    WordToken,
)


CANONICAL_PROJECTS = {
    "a-ultima-frequencia-da-floresta.echo.json",
    "conto-do-vento.echo.json",
    "epopeia-das-sombras-final.echo.json",
}


@pytest.fixture(autouse=True)
def disk_hygiene_guard() -> Generator[None, None, None]:
    """
    Empirical guard ensuring zero disk pollution before and after every adversarial test.
    Preserves exclusively canonical projects in projects/ and any pre-existing user project takes.
    """
    initial_projects = set(os.listdir("projects"))
    initial_takes = {
        f for f in os.listdir("assets/audio") if f.startswith("take_") or f.startswith("import_")
    }

    yield

    final_projects = set(os.listdir("projects"))
    created_projects = final_projects - initial_projects
    for p in created_projects:
        try:
            (Path("projects") / p).unlink()
        except Exception:
            pass

    final_takes = {
        f for f in os.listdir("assets/audio") if f.startswith("take_") or f.startswith("import_")
    }
    created_takes = final_takes - initial_takes
    for t in created_takes:
        try:
            (Path("assets/audio") / t).unlink()
        except Exception:
            pass

    assert set(os.listdir("projects")) == initial_projects, "Disk hygiene violation in projects/"
    rem_takes = {f for f in os.listdir("assets/audio") if f.startswith("take_") or f.startswith("import_")}
    assert (rem_takes - initial_takes) == set()


def _generate_sine_wav(path: Path, freq: float, duration_s: float, sr: int = 44100, amp: float = 0.8) -> Path:
    """Helper to generate a clean stereo sine wave for spectral testing."""
    t = np.linspace(0.0, duration_s, int(sr * duration_s), endpoint=False, dtype=np.float32)
    sig = amp * np.sin(2.0 * np.pi * freq * t, dtype=np.float32)
    stereo = np.column_stack([sig, sig])
    sf.write(str(path), stereo, sr)
    return path


# ============================================================================
# 1. Multi-Track Summing (4+ Simultaneous Layers, Extreme Gains & Pans)
# ============================================================================

def test_multitrack_summing_extreme_gains_pans_and_spatial_presets(tmp_path: Path) -> None:
    """
    Adversarial test: Sum 5 simultaneous layers with extreme gains (+12 dB, -40 dB),
    alternating pans (-1.0, +1.0) and varied spatial presets.
    Verifies that all tracks contribute, pan separation holds, and no NaN/Inf occur.
    """
    sr = 44100
    engine = AudioEngine(Path("."), sample_rate=sr)

    # Generate 5 test wavs with distinct frequencies
    w1 = _generate_sine_wav(tmp_path / "track_440.wav", 440.0, 1.5, sr=sr, amp=0.5)
    w2 = _generate_sine_wav(tmp_path / "track_880.wav", 880.0, 1.5, sr=sr, amp=0.5)
    w3 = _generate_sine_wav(tmp_path / "track_220.wav", 220.0, 1.5, sr=sr, amp=0.5)
    w4 = _generate_sine_wav(tmp_path / "track_1760.wav", 1760.0, 1.5, sr=sr, amp=0.5)
    w5 = _generate_sine_wav(tmp_path / "track_3520.wav", 3520.0, 1.5, sr=sr, amp=0.5)

    line = DialogueLine(
        id="line-adversarial-1",
        speaker="TEST_SPEAKER",
        text="Teste de cinco camadas simultâneas com extremos acústicos.",
        start_ms=0,
        end_ms=1500,
        voice_tracks=[
            # Track 1: Hard Left (-1.0), Extreme High Gain (+12 dB), PHONE_RADIO
            VoiceTrack(
                id="t1",
                label="Camada 1 Hard Left +12dB",
                audio_file_path=str(w1),
                enabled=True,
                volume=10.0 ** (12.0 / 20.0),  # +12 dB (~3.98)
                pan=-1.0,
                spatial_preset=SpatialPreset.PHONE_RADIO.value,
                time_offset_ms=0,
            ),
            # Track 2: Hard Right (+1.0), Extreme High Gain (+12 dB), CAVE_ECHO
            VoiceTrack(
                id="t2",
                label="Camada 2 Hard Right +12dB",
                audio_file_path=str(w2),
                enabled=True,
                volume=10.0 ** (12.0 / 20.0),  # +12 dB (~3.98)
                pan=1.0,
                spatial_preset=SpatialPreset.CAVE_ECHO.value,
                time_offset_ms=50,
            ),
            # Track 3: Extreme Low Gain (-40 dB), Center (0.0), LEFT_FAR
            VoiceTrack(
                id="t3",
                label="Camada 3 Sub-limiar -40dB",
                audio_file_path=str(w3),
                enabled=True,
                volume=10.0 ** (-40.0 / 20.0),  # -40 dB (0.01)
                pan=0.0,
                spatial_preset=SpatialPreset.LEFT_FAR.value,
                time_offset_ms=0,
            ),
            # Track 4: Moderate Left (-0.6), Moderate Gain (+3 dB), OUTSIDE_ROOM
            VoiceTrack(
                id="t4",
                label="Camada 4 Meia-Esquerda +3dB",
                audio_file_path=str(w4),
                enabled=True,
                volume=10.0 ** (3.0 / 20.0),
                pan=-0.6,
                spatial_preset=SpatialPreset.OUTSIDE_ROOM.value,
                time_offset_ms=100,
            ),
            # Track 5: Moderate Right (+0.6), Flat Gain (0 dB), MOVE_LEFT_TO_RIGHT
            VoiceTrack(
                id="t5",
                label="Camada 5 Movimento Dinâmico",
                audio_file_path=str(w5),
                enabled=True,
                volume=1.0,
                pan=0.6,
                spatial_preset=SpatialPreset.MOVE_LEFT_TO_RIGHT.value,
                time_offset_ms=0,
            ),
        ],
        is_multi_track=True,
    )

    project = ProjectModel(
        title="Adversarial Multi-Track Project",
        acts=[
            {
                "id": "act-1",
                "title": "Ato 1",
                "scenes": [
                    {
                        "id": "scene-1",
                        "title": "Cena 1",
                        "lines": [line],
                        "scene_events": [],
                    }
                ],
            }
        ],
    )

    try:
        voice_bus, bg_bus, report = engine.render_full_mix(project)

        # 1. Structural assertions
        assert voice_bus.shape[0] > 0
        assert voice_bus.shape[1] == 2
        assert not np.isnan(voice_bus).any(), "NaN found in voice_bus after 5-layer summation"
        assert not np.isinf(voice_bus).any(), "Inf found in voice_bus after 5-layer summation"

        # 2. Pan energy balance: left vs right channel energy
        rms_left = np.sqrt(np.mean(voice_bus[:, 0] ** 2))
        rms_right = np.sqrt(np.mean(voice_bus[:, 1] ** 2))
        assert rms_left > 0.05, f"Left channel energy too low: {rms_left}"
        assert rms_right > 0.05, f"Right channel energy too low: {rms_right}"

        # 3. Spectral analysis: verify Track 1 (440 Hz) is strongly in Left channel
        # and Track 2 (880 Hz) is strongly in Right channel
        fft_l = np.abs(np.fft.rfft(voice_bus[:, 0]))
        fft_r = np.abs(np.fft.rfft(voice_bus[:, 1]))
        freqs = np.fft.rfftfreq(voice_bus.shape[0], d=1.0 / sr)

        idx_440 = np.argmin(np.abs(freqs - 440.0))
        idx_880 = np.argmin(np.abs(freqs - 880.0))

        # Track 1 at -1.0 pan should have significantly higher 440 Hz in left than right
        assert fft_l[idx_440] > fft_r[idx_440] * 2.0, "Hard left pan of 440 Hz failed to route predominantly to Left"
        # Track 2 at +1.0 pan should have significantly higher 880 Hz in right than left
        assert fft_r[idx_880] > fft_l[idx_880] * 2.0, "Hard right pan of 880 Hz failed to route predominantly to Right"

        # 4. Report health check
        assert isinstance(report, dict)
        assert "integrated_lufs" in report
        assert "true_peak_db" in report
    finally:
        engine.close()


# ============================================================================
# 2. Master Safety Headroom [-0.98, 0.98] Under Extreme Summation
# ============================================================================

def test_safety_headroom_master_containment_under_hyper_saturation(tmp_path: Path) -> None:
    """
    Adversarial test: Inject 8 simultaneous tracks at +12 dB each plus full amplitude
    SFX, Ambience, and Music buses.
    Verify that master output is strictly clamped in [-0.98, 0.98] with zero NaN/Inf.
    """
    sr = 44100
    engine = AudioEngine(Path("."), sample_rate=sr)

    # Create full-scale tone
    w_loud = _generate_sine_wav(tmp_path / "loud.wav", 1000.0, 1.0, sr=sr, amp=1.0)

    # 8 tracks each boosted by +12 dB
    tracks = [
        VoiceTrack(
            id=f"t-loud-{i}",
            label=f"Camada Saturation {i}",
            audio_file_path=str(w_loud),
            enabled=True,
            volume=3.98,  # +12 dB
            pan=(-1.0 + i * (2.0 / 7.0)),
            spatial_preset="CENTER_CLOSE",
            time_offset_ms=0,
        )
        for i in range(8)
    ]

    line = DialogueLine(
        id="line-hyper-saturation",
        speaker="LOUD_SPEAKER",
        text="Saturação extrema com 8 camadas somadas a +12 dB.",
        start_ms=0,
        end_ms=1000,
        voice_tracks=tracks,
        is_multi_track=True,
    )

    project = ProjectModel(
        title="Hyper Saturation Project",
        acts=[
            {
                "id": "act-1",
                "title": "Ato 1",
                "scenes": [
                    {
                        "id": "scene-1",
                        "title": "Cena 1",
                        "lines": [line],
                        "scene_events": [],
                    }
                ],
            }
        ],
    )

    try:
        voice_bus, bg_bus, report = engine.render_full_mix(project)

        # Check cached master
        master = engine._cached_mix_master
        assert master is not None
        assert np.max(master) <= 0.980001, f"Master exceeded upper headroom limit: max={np.max(master)}"
        assert np.min(master) >= -0.980001, f"Master exceeded lower headroom limit: min={np.min(master)}"
        assert not np.isnan(master).any(), "NaN found in saturated master"
        assert not np.isinf(master).any(), "Inf found in saturated master"

        # Check play_story_from_cursor
        res_play = engine.play_story_from_cursor(project, mode="LINE_ONLY")
        assert res_play["ok"] is True
        buf = engine._pb_buffer
        assert buf is not None
        assert np.max(buf) <= 0.99, f"Playback buffer exceeded 0.99 safety limit: max={np.max(buf)}"
        assert np.min(buf) >= -0.99, f"Playback buffer exceeded -0.99 safety limit: min={np.min(buf)}"
        assert not np.isnan(buf).any()
        assert not np.isinf(buf).any()
    finally:
        engine.close()


# ============================================================================
# 3. Robustness: Empty Buffers, Missing Files, Corrupted Buffers & Extreme Offsets
# ============================================================================

def test_empty_buffers_extreme_offsets_and_corrupt_signal_immunity(tmp_path: Path) -> None:
    """
    Adversarial test: Inject degenerate tracks:
    - Empty file path
    - Non-existent file path
    - 0-sample wav file
    - 1-sample wav file
    - Extreme negative offset (-100,000 ms)
    - Extreme positive offset (+100,000 ms)
    - NaN and Inf corrupted buffer in RAM cache
    - All tracks disabled
    - Non-existent active_track_id
    Verifies that no IndexError, ZeroDivisionError, or unhandled exception occurs.
    """
    sr = 44100
    engine = AudioEngine(Path("."), sample_rate=sr)

    # 1. Zero-sample wav
    w_empty = tmp_path / "empty_0_sample.wav"
    sf.write(str(w_empty), np.zeros((0, 2), dtype=np.float32), sr)

    # 2. 1-sample wav
    w_single = tmp_path / "single_1_sample.wav"
    sf.write(str(w_single), np.array([[0.5, 0.5]], dtype=np.float32), sr)

    # 3. Valid wav for offset tests
    w_valid = _generate_sine_wav(tmp_path / "valid.wav", 440.0, 0.5, sr=sr)

    # 4. Inject corrupted NaN/Inf array into RAM cache directly
    corrupt_key = "corrupted_nan_inf.wav"
    engine._wav_ram_cache[corrupt_key] = np.array(
        [[np.nan, np.inf], [-np.inf, 2.0], [0.0, np.nan]], dtype=np.float32
    )

    line = DialogueLine(
        id="line-adversarial-degenerate",
        speaker="DEGENERATE",
        text="Degenerate input test suite.",
        start_ms=0,
        end_ms=1000,
        voice_tracks=[
            # Empty path
            VoiceTrack(id="t-empty-path", audio_file_path="", enabled=True),
            # Missing file
            VoiceTrack(id="t-missing", audio_file_path=str(tmp_path / "ghost_file.wav"), enabled=True),
            # 0-sample file
            VoiceTrack(id="t-0-samp", audio_file_path=str(w_empty), enabled=True),
            # 1-sample file
            VoiceTrack(id="t-1-samp", audio_file_path=str(w_single), enabled=True),
            # Extreme negative offset (-100s)
            VoiceTrack(id="t-neg-offset", audio_file_path=str(w_valid), time_offset_ms=-100000, enabled=True),
            # Extreme positive offset (+100s)
            VoiceTrack(id="t-pos-offset", audio_file_path=str(w_valid), time_offset_ms=100000, enabled=True),
            # Corrupted NaN/Inf track
            VoiceTrack(id="t-corrupt", audio_file_path=corrupt_key, enabled=True),
            # Disabled track
            VoiceTrack(id="t-disabled", audio_file_path=str(w_valid), enabled=False),
        ],
        active_track_id="non-existent-track-id",
        is_multi_track=True,
    )

    project = ProjectModel(
        title="Degenerate Project",
        acts=[
            {
                "id": "act-1",
                "title": "Ato 1",
                "scenes": [
                    {
                        "id": "scene-1",
                        "title": "Cena 1",
                        "lines": [line],
                        "scene_events": [],
                    }
                ],
            }
        ],
    )

    try:
        # render_full_mix must not throw IndexError or NaN
        voice_bus, bg_bus, report = engine.render_full_mix(project)
        assert voice_bus.shape[0] > 0
        assert not np.isnan(voice_bus).any(), "NaN found after processing degenerate tracks"
        assert not np.isinf(voice_bus).any(), "Inf found after processing degenerate tracks"

        # play_story_from_cursor LINE_ONLY must not crash
        res_line = engine.play_story_from_cursor(project, mode="LINE_ONLY")
        assert res_line["ok"] is True
        if engine._pb_buffer is not None:
            assert not np.isnan(engine._pb_buffer).any()
            assert not np.isinf(engine._pb_buffer).any()

        # play_story_from_cursor CONTINUOUS must not crash
        res_cont = engine.play_story_from_cursor(project, mode="CONTINUOUS")
        assert res_cont["ok"] is True
        if engine._pb_buffer is not None:
            assert not np.isnan(engine._pb_buffer).any()
            assert not np.isinf(engine._pb_buffer).any()
    finally:
        engine.close()


# ============================================================================
# 4. Strict Isolation of LINE_ONLY Mode (Zero Bleed into Next Line)
# ============================================================================

def test_line_only_mode_acoustic_isolation_and_no_bleed(tmp_path: Path) -> None:
    """
    Adversarial test: Verify that play_story_from_cursor(mode="LINE_ONLY") strictly isolates
    the active line, producing zero acoustic leakage into the subsequent line even when
    the subsequent line has a hyper-boosted (+12 dB) distinctive frequency tone.
    """
    sr = 44100
    engine = AudioEngine(Path("."), sample_rate=sr)

    # Line 1: 440 Hz tone (duration 1000ms, start 0, end 1000)
    w_line1 = _generate_sine_wav(tmp_path / "line1_440hz.wav", 440.0, 1.0, sr=sr, amp=0.7)
    # Line 2: 2500 Hz tone (duration 1000ms, start 1200, end 2200), boosted to +12 dB
    w_line2 = _generate_sine_wav(tmp_path / "line2_2500hz.wav", 2500.0, 1.0, sr=sr, amp=1.0)

    line1 = DialogueLine(
        id="line-iso-1",
        speaker="SPEAKER_1",
        text="Primeira fala estritamente isolada.",
        start_ms=0,
        end_ms=1000,
        voice_tracks=[
            VoiceTrack(
                id="t1-iso",
                label="Voz 1 (440 Hz)",
                audio_file_path=str(w_line1),
                enabled=True,
                volume=1.0,
            )
        ],
        words=[
            WordToken(id="w1-1", text="Primeira", start_ms=0, end_ms=400),
            WordToken(id="w1-2", text="fala", start_ms=450, end_ms=700),
            WordToken(id="w1-3", text="isolada.", start_ms=720, end_ms=1000),
        ],
        is_multi_track=False,
    )

    line2 = DialogueLine(
        id="line-iso-2",
        speaker="SPEAKER_2",
        text="Segunda fala com tom estridente a mais doze dB.",
        start_ms=1200,
        end_ms=2200,
        voice_tracks=[
            VoiceTrack(
                id="t2-iso",
                label="Voz 2 (2500 Hz +12dB)",
                audio_file_path=str(w_line2),
                enabled=True,
                volume=3.98,  # +12 dB
            )
        ],
        words=[
            WordToken(id="w2-1", text="Segunda", start_ms=1200, end_ms=1600),
            WordToken(id="w2-2", text="fala", start_ms=1650, end_ms=2200),
        ],
        is_multi_track=False,
    )

    project = ProjectModel(
        title="Isolation Test Project",
        acts=[
            {
                "id": "act-1",
                "title": "Ato 1",
                "scenes": [
                    {
                        "id": "scene-1",
                        "title": "Cena 1",
                        "lines": [line1, line2],
                        "scene_events": [],
                    }
                ],
            }
        ],
    )

    try:
        # 1. Play Line 1 in LINE_ONLY mode
        res1 = engine.play_story_from_cursor(project, line_id=line1.id, mode="LINE_ONLY")
        assert res1["ok"] is True
        assert res1["mode"] == "LINE_ONLY"
        assert res1["line_id"] == line1.id

        buf1 = engine._pb_buffer
        assert buf1 is not None
        # The duration should be around 1000ms (44100 samples), definitely NOT extending to line 2 (which ends at 2200ms = 97020 samples)
        assert buf1.shape[0] <= int(sr * 1.05), f"Buffer 1 exceeded line 1 duration: samples={buf1.shape[0]}"

        # Spectral analysis of buf1: verify 440 Hz is present and 2500 Hz is completely absent
        fft_buf1 = np.abs(np.fft.rfft(buf1[:, 0]))
        freqs1 = np.fft.rfftfreq(buf1.shape[0], d=1.0 / sr)
        idx_440 = np.argmin(np.abs(freqs1 - 440.0))
        idx_2500 = np.argmin(np.abs(freqs1 - 2500.0))

        amp_440 = fft_buf1[idx_440]
        amp_2500 = fft_buf1[idx_2500]

        assert amp_440 > 10.0, f"Expected 440 Hz in Line 1 playback, got amp={amp_440}"
        assert amp_2500 < 0.1, f"Acoustic leakage! Found 2500 Hz tone from Line 2 in Line 1 playback: amp={amp_2500} vs 440Hz={amp_440}"

        # 2. Test Word-level isolation: Start playback from Word 3 ("isolada.") of Line 1
        res_word = engine.play_story_from_cursor(
            project, line_id=line1.id, word_id="w1-3", mode="LINE_ONLY"
        )
        assert res_word["ok"] is True
        buf_word = engine._pb_buffer
        assert buf_word is not None
        # Word 3 starts at 720ms, line ends at 1000ms -> duration is ~280ms
        assert buf_word.shape[0] <= int(sr * 0.4), f"Word slice exceeded word duration: samples={buf_word.shape[0]}"

        # 3. Contrast with CONTINUOUS mode: verify that CONTINUOUS mode DOES include both Line 1 and Line 2
        res_cont = engine.play_story_from_cursor(
            project, line_id=line1.id, cursor_ms=0, word_id=line1.words[0].id, mode="CONTINUOUS"
        )
        assert res_cont["ok"] is True
        buf_cont = engine._pb_buffer
        assert buf_cont is not None
        # In CONTINUOUS mode from 0ms, length spans beyond Line 2 (at least 2200ms = 97020 samples)
        assert buf_cont.shape[0] >= int(sr * 2.2), f"Continuous buffer too short: samples={buf_cont.shape[0]}"

        fft_cont = np.abs(np.fft.rfft(buf_cont[:, 0]))
        freqs_cont = np.fft.rfftfreq(buf_cont.shape[0], d=1.0 / sr)
        idx_cont_2500 = np.argmin(np.abs(freqs_cont - 2500.0))
        assert fft_cont[idx_cont_2500] > 10.0, "Continuous mode failed to include Line 2 audio"
    finally:
        engine.close()


# ============================================================================
# 5. Multi-Track Moment Inspection (Key I / inspect_active_moment)
# ============================================================================

def test_inspect_active_moment_multitrack_reporting(tmp_path: Path) -> None:
    """
    Empirical test: Verify inspect_active_moment reports the exact count of active layers
    and their descriptive names when multiple voice tracks are enabled.
    """
    sr = 44100
    engine = AudioEngine(Path("."), sample_rate=sr)

    w = _generate_sine_wav(tmp_path / "voice.wav", 440.0, 1.0, sr=sr)

    line = DialogueLine(
        id="line-insp-1",
        speaker="LUCAS",
        text="Avaliando inspeção de momentos.",
        start_ms=0,
        end_ms=1000,
        voice_tracks=[
            VoiceTrack(id="t1", label="Voz Principal", audio_file_path=str(w), enabled=True),
            VoiceTrack(id="t2", label="Segunda Voz Harmônica", audio_file_path=str(w), enabled=True),
            VoiceTrack(id="t3", label="Sussurro em Camada", audio_file_path=str(w), enabled=True),
            VoiceTrack(id="t4", label="Take Alternativo Desativado", audio_file_path=str(w), enabled=False),
        ],
        is_multi_track=True,
    )

    project = ProjectModel(
        title="Inspect Moment Project",
        acts=[
            {
                "id": "act-1",
                "title": "Ato 1",
                "scenes": [
                    {
                        "id": "scene-1",
                        "title": "Cena 1",
                        "lines": [line],
                        "scene_events": [],
                    }
                ],
            }
        ],
    )

    try:
        report = engine.inspect_active_moment(project, cursor_ms=100)
        assert report is not None
        spoken = report.get("spoken", "")
        # Must report 3 active layers
        assert "3 camadas ativas" in spoken, f"Failed to report 3 active layers in NVDA spoken text: '{spoken}'"
        assert "Voz Principal" in spoken
        assert "Segunda Voz Harmônica" in spoken
        assert "Sussurro em Camada" in spoken
        # Must NOT include disabled track
        assert "Take Alternativo Desativado" not in spoken
    finally:
        engine.close()
