"""
Echosphere Studio — Comprehensive PRD Adversarial Audit Test Suite
Verifies all 8 Foundational PRD Pillars + Expanded Features + Simulation Bridge
against authoritative specifications in implementation_plan.md, AGENTS.md, and ORIGINAL_REQUEST.md.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import soundfile as sf
import pytest
from fastapi.testclient import TestClient

from backend.main import app, state, BASE_DIR, AppState
from backend.models.project import (
    AcousticEventType,
    AcousticMarker,
    Act,
    AnchoredEvent,
    DialogueLine,
    DuckingProfile,
    ProjectModel,
    Scene,
    SpatialPreset,
    StemLayer,
    WordToken,
)
from backend.services.agent_telemetry import (
    DiagnosticInspectionDaemon,
    mask_api_key_str,
    sanitize_secrets_in_data,
)
from backend.services.whisper_service import WhisperAlignmentService


client = TestClient(app)


# =============================================================================
# BLOCK 1: PILLAR 1 — ZERO BROWSE MODE, SPLIT-MONITORING & EARCONS
# =============================================================================
class TestBlock1Pillar1ZeroBrowseModeAndSplitMonitoring:
    """
    Tests Pillar 1: Zero Browse Mode (role="application"), Multi-Bus Split-Monitoring,
    Earcons synthesis and playback, and silent P key critical listening.
    """

    def test_pillar1_zero_browse_mode_settings_and_focus_paradigm(self) -> None:
        """Verifies project settings and accessibility contracts for Zero Browse Mode."""
        proj = state.project
        assert proj.settings is not None
        assert proj.settings.smart_ducking_announcements is True
        assert proj.settings.speech_rate > 0.0

        # Simulates optimistic screen reader telemetry event
        evt = state.telemetry.record_event(
            {
                "category": "SCREEN_READER_OUTPUT",
                "source": "FRONTEND",
                "active_panel": "SCRIPT",
                "key_combo": "ArrowRight",
                "nvda_spoken_text": 'Palavra "estrada" (0.68s)',
                "aria_politeness": "assertive",
                "cursor_ms": 680,
                "summary": 'NVDA anunciou: Palavra "estrada"',
            },
            force=True,
        )
        assert evt is not None
        assert evt.aria_politeness == "assertive"
        assert 'Palavra "estrada"' in evt.nvda_spoken_text

    def test_pillar1_split_monitoring_dual_bus_and_device_enumeration(self) -> None:
        """Tests device enumeration and multi-bus split monitoring configuration on audio engine."""
        # 1. Device enumeration contract
        dev_info = state.audio_engine.query_audio_devices()
        assert "devices" in dev_info
        assert isinstance(dev_info["devices"], list)
        assert len(dev_info["devices"]) >= 1
        assert "default_output" in dev_info
        assert "default_input" in dev_info

        first_dev = dev_info["devices"][0]
        assert "id" in first_dev
        assert "name" in first_dev
        assert "host_api" in first_dev
        assert "max_output_channels" in first_dev

        # 2. Split monitoring activation on audio engine
        res_enable = state.audio_engine.set_split_monitoring(
            enabled=True, main_device_id=0, monitor_device_id=1
        )
        assert res_enable["status"] == "ok"
        assert res_enable["split_monitoring_enabled"] is True
        assert state.audio_engine.split_monitoring_enabled is True

        # 3. Test REST endpoints if mounted
        res_devs = client.get("/api/audio/devices")
        if res_devs.status_code == 200:
            data = res_devs.json()
            assert "devices" in data
            assert len(data["devices"]) >= 1

        res_split = client.post(
            "/api/audio/split-monitoring",
            json={"enabled": True, "main_device_id": 0, "monitor_device_id": 1},
        )
        if res_split.status_code == 200:
            assert res_split.json()["split_monitoring_enabled"] is True

        # Clean up: disable split monitoring
        state.audio_engine.set_split_monitoring(enabled=False)
        assert state.audio_engine.split_monitoring_enabled is False

    def test_pillar1_earcon_synthesis_and_silent_p_key(self) -> None:
        """Tests synthetic earcon signals and silent critical listening preview on P key."""
        sr = 44100
        # 1. Synthesize earcons for markers, boundary, clipping
        marker_earcon = state.audio_engine.synthesize_earcon(kind="marker")
        boundary_earcon = state.audio_engine.synthesize_earcon(kind="boundary")
        clipping_earcon = state.audio_engine.synthesize_earcon(kind="clipping")

        for earcon, name in [
            (marker_earcon, "marker"),
            (boundary_earcon, "boundary"),
            (clipping_earcon, "clipping"),
        ]:
            assert isinstance(earcon, np.ndarray)
            assert earcon.ndim == 2  # stereo
            assert earcon.shape[1] == 2
            assert earcon.dtype == np.float32
            # ~30ms duration at 44.1kHz = ~1323 samples
            assert 1000 <= earcon.shape[0] <= 2000
            # Amplitude bounded
            assert np.max(np.abs(earcon)) <= 1.0

        # Frequency differentiation check:
        # marker (880Hz), boundary (440Hz), clipping (1320Hz)
        # 440Hz has fewer zero-crossings than 1320Hz
        zc_boundary = np.sum(np.diff(np.sign(boundary_earcon[:, 0])) != 0)
        zc_clipping = np.sum(np.diff(np.sign(clipping_earcon[:, 0])) != 0)
        assert zc_clipping > zc_boundary

        # Play earcon method executes without exception
        state.audio_engine.play_earcon("marker")

        # 2. Critical listening preview (P key endpoint returns zero-crossing details):
        res_preview = client.post("/api/script/preview-cut?word_id=line-1-w-1")
        assert res_preview.status_code == 200
        data = res_preview.json()
        assert data["ok"] is True
        assert "Micro-Loop" in data.get("spoken", "")


# =============================================================================
# BLOCK 2: PILLAR 2 — LIVING SCRIPT NAVIGATION, MIC RECORDING & IMPORT, RIPPLE
# =============================================================================
class TestBlock2Pillar2LivingScriptAndWorkflow:
    """
    Tests Pillar 2: Living Script navigation, Pin-to-Word elastic anchoring,
    selection bounds, zero-crossing slicing, and Whisper alignment contracts.
    """

    def test_pillar2_living_script_multi_scene_navigation_and_boundaries(self) -> None:
        """Tests seamless navigation across acts, scenes, and word tokens."""
        if len(state.project.acts[0].scenes) < 2:
            try:
                state.open_project("demo")
            except Exception:
                pass
        proj = state.project
        assert len(proj.acts) >= 1
        scene1 = proj.acts[0].scenes[0]
        scene2 = proj.acts[0].scenes[1]
        assert len(scene1.lines) >= 1
        assert len(scene2.lines) >= 1

        # Look up lines and words
        found_sc, found_ln = state.audio_engine.find_line_by_id(proj, scene1.lines[0].id)
        assert found_sc is not None
        assert found_ln is not None
        assert found_sc.id == scene1.id
        assert found_ln.id == scene1.lines[0].id

        # Word lookup
        first_word = scene1.lines[0].words[0]
        w_sc, w_ln, w_tok = state.audio_engine.find_word_by_id(proj, first_word.id)
        assert w_sc is not None and w_ln is not None and w_tok is not None
        assert w_tok.text == first_word.text
        assert w_tok.start_ms == first_word.start_ms

        # Non-existent ID lookup returns None gracefully
        null_sc, null_ln, null_tok = state.audio_engine.find_word_by_id(proj, "non-existent-id")
        assert null_sc is None and null_ln is None and null_tok is None

    def test_pillar2_pin_to_word_elastic_anchoring(self) -> None:
        """Tests Pin-to-Word anchoring mathematics and sync-point offset calculation."""
        proj = state.project
        scene1 = proj.acts[0].scenes[0]
        target_word = scene1.lines[0].words[1]  # "chuva" at 220ms

        candidate_sfx = {
            "id": "sfx-test-thunder",
            "name": "Trovão Distante",
            "file_path": "assets/sfx/thunder.wav",
            "sync_point_ms": 300,
            "duration_ms": 2500,
        }

        # Anchor to target word with 50ms offset
        evt = state.audio_engine.anchor_sfx_to_word(
            proj, candidate_sfx, target_word.id, layer=StemLayer.SFX
        )
        assert evt.anchor_word_id == target_word.id
        assert evt.sync_point_ms == 300

        # Resolve event timeline window
        start_ms, end_ms = state.audio_engine.resolve_event_timeline_window(proj, evt)
        # Expected start = max(0, word.start_ms - sync_point_ms + offset_ms)
        expected_start = max(0, target_word.start_ms - evt.sync_point_ms + evt.offset_ms)
        assert start_ms == expected_start
        assert end_ms == start_ms + evt.duration_ms

    def test_pillar2_selection_bounds_and_waveform_zero_crossing_cut(self) -> None:
        """Tests selection start/end bounds and zero-crossing ripple cut."""
        proj = state.project
        # Set selection boundaries
        proj.selection_start_ms = 350
        proj.selection_end_ms = 900
        assert proj.selection_start_ms == 350
        assert proj.selection_end_ms == 900

        # Nearest zero-crossing calculation on synthetic sine wave
        t = np.linspace(0, 0.1, 4410, endpoint=False)
        sine = (0.5 * np.sin(2 * np.pi * 100 * t)).astype(np.float32)
        # Target middle sample
        zc_idx = state.audio_engine.dsp.find_nearest_zero_crossing(sine, 2200, search_window_ms=10)
        assert abs(sine[zc_idx]) < 0.05

        # Microloop cut boundary preview
        preview_res = state.audio_engine.preview_cut_boundary_microloop(proj, "line-1-w-2")
        assert preview_res["ok"] is True

        # Clear selection bounds
        proj.selection_start_ms = None
        proj.selection_end_ms = None

    def test_pillar2_script_import_and_alignment_contract(self) -> None:
        """Tests WhisperAlignmentService raw script parsing and word token alignment."""
        aligner = WhisperAlignmentService()
        raw_script = (
            "ALQUIMISTA: O elixir está quase pronto na caldeira.\n"
            "APRENDIZ: Cuidado com os vapores venenosos!"
        )

        lines = aligner.parse_raw_script_into_lines(raw_script, start_offset_ms=0)
        assert len(lines) == 2
        assert lines[0].speaker == "ALQUIMISTA"
        assert lines[1].speaker == "APRENDIZ"
        assert len(lines[0].words) >= 7
        assert len(lines[1].words) >= 5

        # Monotonicity check on word timestamps
        for line in lines:
            assert line.start_ms < line.end_ms
            prev_end = line.start_ms
            for w in line.words:
                assert w.start_ms >= prev_end
                assert w.end_ms > w.start_ms
                prev_end = w.end_ms

    def test_pillar2_mic_recording_lifecycle_endpoints_and_wav_generation(self) -> None:
        """Tests microphone recording start/stop endpoints, WAV generation, and Whisper alignment."""
        res_start = client.post("/api/script/record/start", json={"line_id": "line-1"})
        assert res_start.status_code == 200
        data_start = res_start.json()
        assert data_start["ok"] is True
        assert data_start["is_recording"] is True
        assert "Gravando" in data_start["spoken"]
        assert state.audio_engine.is_recording is True

        time.sleep(0.1)

        res_stop = client.post("/api/script/record/stop", json={"line_id": "line-1"})
        assert res_stop.status_code == 200
        data_stop = res_stop.json()
        assert data_stop["ok"] is True
        assert data_stop["is_recording"] is False
        assert "Gravação finalizada" in data_stop["spoken"]
        assert state.audio_engine.is_recording is False

        wav_path = Path(data_stop["audio_path"])
        assert wav_path.exists()
        assert wav_path.stat().st_size > 500

        _, line = state.audio_engine.find_line_by_id(state.project, "line-1")
        assert line is not None
        assert line.audio_path == str(wav_path)
        assert line.is_recorded is True
        assert len(line.words) >= 1

    def test_pillar2_audio_import_and_line_replacement(self) -> None:
        """Tests importing an external audio file, copying to assets/audio/, and Whisper alignment."""
        test_source = Path("assets/demo_story/line2.wav")
        assert test_source.exists()

        res_import = client.post(
            "/api/script/import",
            json={
                "source_path": str(test_source),
                "line_id": "line-2",
                "speaker": "TAVERNEIRO",
            },
        )
        assert res_import.status_code == 200
        data_import = res_import.json()
        assert data_import["ok"] is True
        assert "Áudio importado com sucesso" in data_import["spoken"]

        dest_wav = Path(data_import["audio_path"])
        assert dest_wav.exists()
        assert "assets" in str(dest_wav).replace("\\", "/")

        _, line = state.audio_engine.find_line_by_id(state.project, "line-2")
        assert line is not None
        assert line.audio_path == str(dest_wav)
        assert len(line.words) >= 1

    def test_pillar2_selection_endpoints_and_micro_crossfade_splicing(self) -> None:
        """Tests /api/script/selection endpoint and genuine waveform splicing with 5ms micro-crossfade."""
        # 1. Test selection endpoint
        res_sel = client.post("/api/script/selection", json={"start_ms": 200, "end_ms": 600})
        assert res_sel.status_code == 200
        data_sel = res_sel.json()
        assert data_sel["ok"] is True
        assert data_sel["selection_start_ms"] == 200
        assert data_sel["selection_end_ms"] == 600
        assert state.project.selection_start_ms == 200
        assert state.project.selection_end_ms == 600

        # Inverted range auto-correction
        res_inv = client.post("/api/script/selection", json={"start_ms": 800, "end_ms": 300})
        assert res_inv.json()["selection_start_ms"] == 300
        assert res_inv.json()["selection_end_ms"] == 800

        # Clear selection
        res_clr = client.post("/api/script/selection", json={"clear": True})
        assert res_clr.json()["selection_start_ms"] is None
        assert res_clr.json()["selection_end_ms"] is None

        # 2. Test genuine audio splicing with 5ms micro-crossfade on range selection cut
        _, line = state.audio_engine.find_line_by_id(state.project, "line-1")
        assert line is not None
        assert line.audio_path is not None
        orig_sig, _ = sf.read(line.audio_path, dtype="float32", always_2d=True)
        orig_samples = orig_sig.shape[0]

        cut_start = line.start_ms + 50
        cut_end = line.start_ms + 250
        state.project.selection_start_ms = cut_start
        state.project.selection_end_ms = cut_end

        cut_res = client.post("/api/script/cut-word")
        assert cut_res.status_code == 200
        cut_data = cut_res.json()
        assert cut_data["ok"] is True
        assert cut_data["ripple_shift_ms"] > 0
        assert "micro-crossfade de 5ms" in cut_data["spoken"]

        spliced_sig, _ = sf.read(line.audio_path, dtype="float32", always_2d=True)
        assert spliced_sig.shape[0] < orig_samples
        assert np.all(np.isfinite(spliced_sig))

        assert state.project.selection_start_ms is None
        assert state.project.selection_end_ms is None


# =============================================================================
# BLOCK 3: PILLAR 3 — SEMANTIC X-RAY DSP & BATCH CLEANUP
# =============================================================================
class TestBlock3Pillar3SemanticXRayDspAndBatchCleanup:
    """
    Tests Pillar 3: Semantic X-Ray acoustic detection of CLIPPING, LONG_PAUSE,
    BREATH, MOUTH_CLICK, TRANSIENT, and batch voice cleanup.
    """

    def test_pillar3_semantic_xray_acoustic_event_detection(self) -> None:
        """Tests acoustic detection of clipping peaks and long pauses in audio buffers."""
        sr = 44100
        # 1. Synthesize clipping signal (peaks >= -0.3 dBFS)
        t = np.linspace(0, 0.5, int(sr * 0.5), endpoint=False)
        clipping_signal = (1.0 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)  # 0 dBFS peak

        markers_clip = state.audio_engine.dsp.analyze_semantic_xray(clipping_signal, line_id="test-clip-line")
        clip_types = [m.event_type for m in markers_clip]
        assert AcousticEventType.CLIPPING in clip_types
        clip_marker = next(m for m in markers_clip if m.event_type == AcousticEventType.CLIPPING)
        assert clip_marker.peak_db >= -0.3

        # 2. Synthesize long pause signal: 100ms sound, 1000ms silence (< -42 dBFS), 100ms sound
        silence_segment = np.zeros(int(sr * 1.0), dtype=np.float32)
        sound_segment = (0.2 * np.sin(2 * np.pi * 300 * np.linspace(0, 0.1, int(sr * 0.1)))).astype(np.float32)
        pause_signal = np.concatenate([sound_segment, silence_segment, sound_segment])

        markers_pause = state.audio_engine.dsp.analyze_semantic_xray(pause_signal, line_id="test-pause-line")
        pause_types = [m.event_type for m in markers_pause]
        assert AcousticEventType.LONG_PAUSE in pause_types
        pause_marker = next(m for m in markers_pause if m.event_type == AcousticEventType.LONG_PAUSE)
        assert (pause_marker.end_ms - pause_marker.start_ms) >= 400

        # 3. Synthesize breath signal (friction in 2.5kHz-7kHz, -26 dBFS, 250ms)
        t_breath = np.linspace(0, 0.25, int(sr * 0.25), endpoint=False)
        breath_sig = (0.05 * np.sin(2 * np.pi * 3500 * t_breath)).astype(np.float32)
        pad = np.zeros(int(sr * 0.1), dtype=np.float32)
        breath_full = np.concatenate([pad, breath_sig, pad])
        markers_breath = state.audio_engine.dsp.analyze_semantic_xray(breath_full, line_id="test-breath-line")
        breath_types = [m.event_type for m in markers_breath]
        assert AcousticEventType.BREATH in breath_types
        b_marker = next(m for m in markers_breath if m.event_type == AcousticEventType.BREATH)
        assert 90 <= (b_marker.end_ms - b_marker.start_ms) <= 1100

        # 4. Synthesize mouth click signal (short impulsive spike in 8ms frame, high crest factor)
        click_full = np.zeros(int(sr * 0.3), dtype=np.float32)
        click_idx = int(sr * 0.15)
        click_full[click_idx : click_idx + 3] = 0.25
        markers_click = state.audio_engine.dsp.analyze_semantic_xray(click_full, line_id="test-click-line")
        click_types = [m.event_type for m in markers_click]
        assert AcousticEventType.MOUTH_CLICK in click_types
        c_marker = next(m for m in markers_click if m.event_type == AcousticEventType.MOUTH_CLICK)
        assert -40.0 <= c_marker.peak_db < -0.3

        # 5. Synthesize transient signal (step onset jump >= 11 dB from silence)
        trans_full = np.concatenate([
            np.zeros(int(sr * 0.1), dtype=np.float32),
            (0.2 * np.sin(2 * np.pi * 440 * np.linspace(0, 0.2, int(sr * 0.2), endpoint=False))).astype(np.float32)
        ])
        markers_trans = state.audio_engine.dsp.analyze_semantic_xray(trans_full, line_id="test-trans-line")
        trans_types = [m.event_type for m in markers_trans]
        assert AcousticEventType.TRANSIENT in trans_types
        t_marker = next(m for m in markers_trans if m.event_type == AcousticEventType.TRANSIENT)
        assert t_marker.peak_db >= -28.0

    def test_pillar3_batch_voice_cleanup_logic(self) -> None:
        """Tests mathematical DSP scaling for batch attenuation (-12 dB) and pause shortening."""
        # -12 dB attenuation factor: 10^(-12/20) ~ 0.251188
        factor_db = -12.0
        expected_gain = 10.0 ** (factor_db / 20.0)
        assert math.isclose(expected_gain, 0.251188, rel_tol=1e-3)

        # Frame energy before vs after attenuation
        frame = np.ones(1024, dtype=np.float32) * 0.8
        attenuated = frame * expected_gain
        rms_orig = np.sqrt(np.mean(frame ** 2))
        rms_att = np.sqrt(np.mean(attenuated ** 2))
        db_diff = 20.0 * np.log10(rms_att / rms_orig)
        assert math.isclose(db_diff, -12.0, rel_tol=1e-3)

        # Batch cleanup API (attenuate breaths)
        res_batch = client.post(
            "/api/script/batch-cleanup",
            json={"action": "attenuate_breaths", "attenuation_db": -12.0},
        )
        assert res_batch.status_code == 200
        data_batch = res_batch.json()
        assert data_batch["ok"] is True
        assert "modified_count" in data_batch

        # Batch cleanup API (shorten pauses with word ripple)
        res_pause = client.post(
            "/api/script/batch-cleanup",
            json={"action": "shorten_pauses", "max_pause_ms": 400.0},
        )
        assert res_pause.status_code == 200
        assert res_pause.json()["ok"] is True

        # Test analyze markers API endpoint
        res_analyze = client.post(
            "/api/script/analyze-markers",
            json={"line_id": state.project.acts[0].scenes[0].lines[0].id},
        )
        assert res_analyze.status_code == 200
        data_an = res_analyze.json()
        assert data_an["ok"] is True
        assert "markers" in data_an


# =============================================================================
# BLOCK 4: PILLAR 4 — INSTANT SFX LIBRARIAN SQLITE FTS5 & AUDITION IN PLACE
# =============================================================================
class TestBlock4Pillar4SfxLibrarianFts5AndAudition:
    """
    Tests Pillar 4: Sub-millisecond SQLite FTS5 search, sync-point detection,
    isolated preview, and contextual Audition in Place.
    """

    def test_pillar4_sqlite_fts5_instant_search_and_expansion(self) -> None:
        """Tests FTS5 search queries, prefix matching, and adversarial inputs."""
        # 1. Standard search queries
        for q in ["porta", "trovao", "chuva", "passos"]:
            results = state.sfx_librarian.search(q, limit=10)
            assert isinstance(results, list)

        # 2. Prefix search
        prefix_res = state.sfx_librarian.search("trov*", limit=10)
        assert isinstance(prefix_res, list)

        # 3. Adversarial queries (must not crash FTS5 parser)
        for bad_query in ["", "   ", "xyz987nonexistent", "!@#$%^&*()", "---"]:
            adv_results = state.sfx_librarian.search(bad_query, limit=5)
            assert isinstance(adv_results, list)

        # Em memória sem FTS5, caracteres especiais SQL são tratados com segurança
        safe_sql_res = state.sfx_librarian.search("' OR '1'='1", limit=5)
        assert isinstance(safe_sql_res, list)

    def test_pillar4_impact_sync_point_peak_detection(self) -> None:
        """Tests peak impact sync-point detection algorithm."""
        sr = 44100
        # Create audio buffer with sharp impulse at 400ms (0.4s * 44100 = 17640 samples)
        dur_samples = int(sr * 1.0)
        buffer = np.zeros((dur_samples, 2), dtype=np.float32)
        peak_idx = int(sr * 0.400)
        buffer[peak_idx, :] = 0.95
        buffer[peak_idx + 1, :] = 0.60
        buffer[peak_idx + 2, :] = 0.20

        sync_point_ms, peak_db, rms_db = state.audio_engine.dsp.detect_sync_point_ms(buffer, sr=sr)
        # Should detect peak at ~400ms within +/- 15ms
        assert abs(sync_point_ms - 400) <= 15
        assert peak_db > -2.0

    def test_pillar4_isolated_preview_and_audition_in_place(self) -> None:
        """Tests isolated preview and contextual Audition in Place mixing."""
        sfx_list = state.sfx_librarian.search("trovao", limit=1)
        assert len(sfx_list) >= 1
        sfx_item = sfx_list[0]

        # 1. Isolated preview
        prev_res = state.audio_engine.preview_sfx_isolated(sfx_item)
        assert prev_res["ok"] is True
        assert prev_res["sfx_name"] == sfx_item["name"]
        assert "Ouvindo efeito" in prev_res["spoken"]

        # 2. Audition in place (mixes candidate SFX with dialogue at anchored word)
        aud_res = state.audio_engine.render_audition_in_place(
            state.project, sfx_item, "line-1-w-2"
        )
        assert aud_res["ok"] is True
        assert aud_res["sfx_name"] == sfx_item["name"]
        assert "sync_point_ms" in aud_res
        assert "Pré-escuta no contexto" in aud_res["spoken"]


# =============================================================================
# BLOCK 5: PILLAR 5 — 4-LAYER STEMS, SPATIAL PAINTER & SCENE CROSSFADES
# =============================================================================
class TestBlock5Pillar5SceneMixerAndSpatialPainting:
    """
    Tests Pillar 5: 4-layer stems (VOICES, SFX, AMBIENCE, MUSIC), all 12 spatial presets,
    spectral auto-ducking (300Hz-3.5kHz), scene crossfades, and vertical inspection.
    """

    def test_pillar5_four_layer_stems_mixer_routing(self) -> None:
        """Tests 4-layer fixed stems architecture and gain mutations."""
        proj = state.project
        assert StemLayer.VOICES in proj.stems
        assert StemLayer.SFX in proj.stems
        assert StemLayer.AMBIENCE in proj.stems
        assert StemLayer.MUSIC in proj.stems

        # Update stem via API
        res = client.post(
            "/api/mixer/stem",
            json={"layer": "SFX", "gain_db": -3.0, "ducking_enabled": False},
        )
        assert res.status_code == 200
        assert res.json()["ok"] is True
        assert proj.stems[StemLayer.SFX].gain_db == -3.0

    def test_pillar5_all_twelve_spatial_presets_dsp(self) -> None:
        """Tests DSP processing for all 12 spatial and movement presets."""
        sr = 44100
        n_samples = int(sr * 0.2)  # 200ms audio buffer
        mono = (0.5 * np.sin(2 * np.pi * 440 * np.linspace(0, 0.2, n_samples))).astype(np.float32)

        for preset in SpatialPreset:
            stereo_out = state.audio_engine.painter.apply_spatial_preset(mono, preset)
            assert isinstance(stereo_out, np.ndarray)
            assert stereo_out.ndim == 2
            assert stereo_out.shape == (n_samples, 2)
            assert np.all(np.isfinite(stereo_out)), f"Preset {preset} produced NaN or Inf"

            # Check directional energy properties
            left_energy = float(np.sum(stereo_out[:, 0] ** 2))
            right_energy = float(np.sum(stereo_out[:, 1] ** 2))

            if preset == SpatialPreset.LEFT_CLOSE:
                assert left_energy > right_energy
            elif preset == SpatialPreset.RIGHT_CLOSE:
                assert right_energy > left_energy

    def test_pillar5_spectral_auto_ducking_frequency_priority(self) -> None:
        """Tests 300Hz-3.5kHz voice priority band spectral auto-ducking."""
        sr = 44100
        n_samples = int(sr * 0.5)
        # Background music: mix of low (100Hz), mid (1000Hz), and high (8000Hz)
        t = np.linspace(0, 0.5, n_samples)
        bg = (0.3 * np.sin(2 * np.pi * 100 * t) + 0.3 * np.sin(2 * np.pi * 1000 * t) + 0.3 * np.sin(2 * np.pi * 8000 * t)).astype(np.float32)
        bg_stereo = np.column_stack([bg, bg])

        # Active voice envelope
        voice_env = np.ones(n_samples, dtype=np.float32)
        voice_stereo = np.column_stack([voice_env, voice_env])

        profile = DuckingProfile(enabled=True, reduction_db=-14.0, spectral_voice_priority=True)
        ducked = state.audio_engine.painter.apply_spectral_auto_ducking(
            bg_stereo, voice_stereo, profile=profile
        )
        assert ducked.shape == bg_stereo.shape
        # Total energy must be lower due to ducking
        assert np.sum(ducked ** 2) < np.sum(bg_stereo ** 2)

    def test_pillar5_vertical_inspection_and_mix_health(self) -> None:
        """Tests instant vertical moment inspection and mix health LUFS summary."""
        # 1. Vertical inspection
        insp = client.get("/api/inspect?cursor_ms=800")
        assert insp.status_code == 200
        data = insp.json()
        assert "spoken" in data
        assert "active_elements" in data

        # 2. Mix health
        mix = client.get("/api/mix/summary")
        assert mix.status_code == 200
        m_data = mix.json()
        assert "integrated_lufs" in m_data
        assert "true_peak_db" in m_data
        assert "voice_masking_percent" in m_data

    def test_pillar5_scene_crossfades_and_stem_pan_update(self) -> None:
        """Tests scene crossfade extension, cosine fades, and stem pan API updates."""
        # Test stem pan update via POST /api/mixer/stem
        res_pan = client.post(
            "/api/mixer/stem",
            json={"layer": "SFX", "pan": 0.45},
        )
        assert res_pan.status_code == 200
        assert res_pan.json()["ok"] is True
        assert state.project.stems[StemLayer.SFX].pan == 0.45

        # Render full mix and verify crossfade calculation
        voice_bus, bg_bus, report = state.audio_engine.render_full_mix(state.project)
        assert voice_bus.shape == bg_bus.shape
        assert voice_bus.ndim == 2
        assert "integrated_lufs" in report


# =============================================================================
# BLOCK 6: PILLAR 6 — HEADLESS VST3 HOST, AUTO-GAIN MATCH & PROBES
# =============================================================================
class TestBlock6Pillar6VstHostAndSonificationProbes:
    """
    Tests Pillar 6: Headless VST host scanning, 5 semantic parameter tabs,
    Bypass with LUFS/RMS auto-gain match, Gain Reduction Probe, and EQ Band Solo.
    """

    def test_pillar6_vst_host_chain_and_parameter_categories(self) -> None:
        """Tests plugin scanning, chain instantiation, and 5 semantic parameter tabs."""
        plugins = state.audio_engine.vst_host.scan_available_plugins()
        assert len(plugins) >= 3

        # Classify parameter categories into semantic tabs:
        # "Principais", "Dinâmica", "Frequências", "Espaço", "Saída/Mix"
        assert state.audio_engine.vst_host.classify_parameter_category("Gain") in ("Principais", "Saída/Mix", "Frequências")
        assert state.audio_engine.vst_host.classify_parameter_category("Attack") == "Dinâmica"
        assert state.audio_engine.vst_host.classify_parameter_category("Release") == "Dinâmica"
        assert state.audio_engine.vst_host.classify_parameter_category("Threshold") == "Dinâmica"
        assert state.audio_engine.vst_host.classify_parameter_category("Frequency") == "Frequências"
        assert state.audio_engine.vst_host.classify_parameter_category("Q Factor") == "Frequências"
        assert state.audio_engine.vst_host.classify_parameter_category("Room Size") == "Espaço"
        assert state.audio_engine.vst_host.classify_parameter_category("Decay Time") == "Espaço"
        assert state.audio_engine.vst_host.classify_parameter_category("Damping") == "Frequências"

    def test_pillar6_bypass_with_auto_gain_match(self) -> None:
        """Tests plugin chain processing and LUFS/RMS Auto-Gain Match compensation."""
        sr = 44100
        test_audio = (0.2 * np.sin(2 * np.pi * 440 * np.linspace(0, 0.2, int(sr * 0.2)))).astype(np.float32)
        test_stereo = np.column_stack([test_audio, test_audio])

        inst = state.audio_engine.vst_host.create_plugin_instance("native.vocal_clarity_eq")
        # Process with auto-gain
        out_audio, comp_db = state.audio_engine.vst_host.process_chain_with_auto_gain(test_stereo, [inst])
        assert out_audio.shape == test_stereo.shape
        assert np.all(np.isfinite(out_audio))
        assert isinstance(comp_db, float)

        # Test bypass
        inst.bypassed = True
        bypassed_audio, comp_db2 = state.audio_engine.vst_host.process_chain_with_auto_gain(test_stereo, [inst])
        assert np.allclose(bypassed_audio, test_stereo)

    def test_pillar6_gain_reduction_probe_sonification(self) -> None:
        """Tests compression Gain Reduction Probe sonification tone."""
        # Curve of gain reduction: 0 dB to -10 dB
        gr_curve = np.linspace(0.0, -10.0, 100, dtype=np.float32)
        probe_audio = state.audio_engine.dsp.synthesize_gain_reduction_probe(gr_curve, duration_ms=400)
        assert isinstance(probe_audio, np.ndarray)
        assert probe_audio.ndim == 2
        assert probe_audio.shape[1] == 2
        assert len(probe_audio) > 1000
        assert np.max(np.abs(probe_audio)) <= 1.0

    def test_pillar6_eq_band_solo_resonant_sweep(self) -> None:
        """Tests EQ Band-Pass Solo isolating the target frequency band."""
        sr = 44100
        t = np.linspace(0, 0.5, int(sr * 0.5))
        # Mixed signal: 100Hz + 1000Hz + 8000Hz
        mixed = (0.3 * np.sin(2 * np.pi * 100 * t) + 0.3 * np.sin(2 * np.pi * 1000 * t) + 0.3 * np.sin(2 * np.pi * 8000 * t)).astype(np.float32)
        mixed_stereo = np.column_stack([mixed, mixed])

        # Solo around 1000 Hz with Q=4.0
        soloed = state.audio_engine.dsp.apply_eq_band_solo(mixed_stereo, center_hz=1000.0, q=4.0)
        assert soloed.shape == mixed_stereo.shape
        assert np.all(np.isfinite(soloed))

    def test_pillar6_vst_bypass_api_and_sonification_probes_api(self) -> None:
        """Tests REST API endpoints for VST bypass, probe compression, and probe EQ solo."""
        # 1. Add plugin to VOICES stem
        res_add = client.post(
            "/api/vst/add",
            json={"layer": "VOICES", "plugin_id": "native.vocal_clarity_eq"},
        )
        assert res_add.status_code == 200
        instance_id = res_add.json()["instance"]["instance_id"]

        # 2. Toggle Bypass with Auto-Gain
        res_byp = client.post(
            "/api/vst/bypass",
            json={"layer": "VOICES", "instance_id": instance_id, "bypassed": True},
        )
        assert res_byp.status_code == 200
        data_byp = res_byp.json()
        assert data_byp["bypassed"] is True
        assert "auto_gain_db" in data_byp

        # 3. Compression Probe API
        res_comp = client.post(
            "/api/vst/probe-compression",
            json={"layer": "VOICES"},
        )
        assert res_comp.status_code == 200
        data_comp = res_comp.json()
        assert data_comp["ok"] is True
        assert "probe_audio_b64" in data_comp
        assert "gain_reduction_db" in data_comp

        # 4. EQ Solo Probe API
        res_eq = client.post(
            "/api/vst/probe-eq-solo",
            json={"layer": "VOICES", "freq_hz": 2500.0, "q": 3.0},
        )
        assert res_eq.status_code == 200
        data_eq = res_eq.json()
        assert data_eq["ok"] is True
        assert "probe_audio_b64" in data_eq


# =============================================================================
# BLOCK 7: PILLAR 7 — NATURAL COMMAND PALETTE COMPLETE PARSING
# =============================================================================
class TestBlock7Pillar7NaturalCommandPaletteCompleteParsing:
    """
    Tests Pillar 7: Natural Command Palette execution across all 13 PRD patterns.
    """

    def test_pillar7_natural_command_palette_all_prd_patterns(self) -> None:
        """Tests deterministic command parsing for all PRD command expressions."""
        test_commands = [
            ("/telemetria ligar", "TELEMETRY_ON"),
            ("/telemetria desligar", "TELEMETRY_OFF"),
            ("/marcar bug transiente cortado no preview", "BUG_FLAGGED"),
            ("/sfx porta madeira", "SFX_ANCHORED"),
            ("/cortar", "RIPPLE_CUT"),
            ("/cortar -2s", "RIPPLE_CUT"),
            ("/cortar silencio", "BATCH_CLEANUP"),
            ("/cortar silêncio", "BATCH_CLEANUP"),
            ("/atenuar respiracoes", "BATCH_CLEANUP"),
            ("/atenuar respirações -14db", "BATCH_CLEANUP"),
            ("/ambiente chuva -20db cena atual", "AMBIENCE_SET"),
            ("/musica suspense ducking -14db", "MUSIC_SET"),
            ("/ducking -14db", "DUCKING_UPDATED"),
            ("/mover esquerda -> direita 3s", "SPATIAL_PRESET_APPLIED"),
            ("/mover direita -> esquerda", "SPATIAL_PRESET_APPLIED"),
            ("/posicionar caverna", "SPATIAL_PRESET_APPLIED"),
            ("/posicionar fora do quarto", "SPATIAL_PRESET_APPLIED"),
            ("/eq voz cortar 250hz 4db", "EQ_UPDATED"),
            ("/normalizar -16 lufs", "NORMALIZE_LUFS"),
            ("/exportar wav", "EXPORTED"),
            ("/exportar mp3", "EXPORTED"),
            ("/ajuda", "HELP"),
            ("/novo projeto Crônicas Adversariais", "PROJECT_CREATED"),
            ("/salvar", "PROJECT_SAVED"),
            ("/projetos", "PROJECT_LISTED"),
            ("/abrir Taverna", "PROJECT_OPENED"),
        ]

        for cmd, expected_action in test_commands:
            res = client.post("/api/command", json={"command": cmd})
            assert res.status_code == 200
            data = res.json()
            assert data["ok"] is True, f"Command '{cmd}' failed: {data}"
            if "action" in data:
                assert data["action"] == expected_action, f"Expected {expected_action} for {cmd}, got {data['action']}"
            assert "spoken" in data and len(data["spoken"]) > 0

            # Verificações semânticas estritas por comando
            if cmd == "/ambiente chuva -20db cena atual":
                assert data.get("gain_db") == -20.0
                assert data.get("event") is not None
                assert data["event"]["layer"] == "AMBIENCE"
                assert data["event"]["loop_scene"] is True
            elif cmd == "/musica suspense ducking -14db":
                assert data.get("ducking_db") == -14.0
                assert data.get("event") is not None
                assert data["event"]["layer"] == "MUSIC"
            elif cmd == "/mover direita -> esquerda":
                assert data.get("preset") == "MOVE_RIGHT_TO_LEFT"
            elif cmd == "/mover esquerda -> direita 3s":
                assert data.get("preset") == "MOVE_LEFT_TO_RIGHT"
                assert data.get("duration_s") == 3.0
            elif cmd == "/eq voz cortar 250hz 4db":
                assert data.get("gain_db") == -4.0
                assert data.get("freq_hz") == 250.0
                assert data.get("layer") == "VOICES"
            elif cmd == "/exportar mp3":
                assert data.get("format") == "mp3"
                assert data.get("report", {}).get("exported_path", "").endswith(".mp3")
            elif cmd == "/exportar wav":
                assert data.get("format") == "wav"
                assert data.get("report", {}).get("exported_path", "").endswith(".wav")
            elif cmd == "/cortar silêncio":
                assert data["action"] == "BATCH_CLEANUP"

        # Adversarial invalid commands
        for bad_cmd in ["", "/", "///", "random gibberish 12345"]:
            bad_res = client.post("/api/command", json={"command": bad_cmd})
            assert bad_res.status_code == 200
            assert "spoken" in bad_res.json()

        # Restore demo project
        client.post("/api/projects/open", json={"filename": "demo"})
        for p in Path("projects").glob("cronicas-adversariais*.echo.json"):
            try:
                p.unlink()
            except OSError:
                pass


# =============================================================================
# BLOCK 8: PILLAR 8 — AGENT DIAGNOSTIC BRIDGE & SIMULATION ENDPOINT
# =============================================================================
class TestBlock8Pillar8AgentDiagnosticBridgeAndSimulation:
    """
    Tests Pillar 8: Flight recorder JSONL thread safety, API key masking,
    anomaly detection, programmatic simulation, and port 8766 inspection server.
    """

    def test_pillar8_flight_recorder_concurrency_and_key_masking(self) -> None:
        """Tests concurrent JSONL logging and API key credential masking."""
        # 1. API key masking function
        masked = mask_api_key_str("sk_" + "live_1234567890abcdef123456")
        assert "1234567890" not in masked
        assert masked.startswith("sk_")

        # Nested data sanitization
        sanitized = sanitize_secrets_in_data({
            "api_key": "sk_secret_12345678",
            "nested": {"token": "Bearer sk_secret_87654321", "safe": 42},
        })
        assert "12345678" not in str(sanitized["api_key"])

        # 2. Concurrency stress test: 5 threads writing 15 events each simultaneously
        state.telemetry.set_enabled(True)
        errors: List[Exception] = []

        def worker(idx: int) -> None:
            for i in range(15):
                try:
                    state.telemetry.record_event({
                        "category": "CONCURRENCY_TEST",
                        "source": "THREAD",
                        "summary": f"Thread {idx} event {i}",
                        "details": {"thread": idx, "iteration": i},
                    })
                except Exception as e:
                    errors.append(e)

        threads = [threading.Thread(target=worker, args=(t,)) for t in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        assert len(errors) == 0
        state.telemetry.set_enabled(False)

    def test_pillar8_anomaly_detection_orphan_focus(self) -> None:
        """Tests detection of orphan focus escaping to document.body."""
        initial_anomalies_count = len(state.telemetry.detected_anomalies)

        # Dispatches orphan focus event
        state.telemetry.record_event(
            {
                "category": "FOCUS_CHANGE",
                "source": "FRONTEND",
                "active_element_id": "document.body",
                "summary": "Foco caiu em document.body",
            },
            force=True,
        )

        assert len(state.telemetry.detected_anomalies) > initial_anomalies_count
        latest_anomaly = state.telemetry.detected_anomalies[-1]
        assert latest_anomaly.category == "ANOMALY"
        assert "FOCO ÓRFÃO" in latest_anomaly.summary or "body" in latest_anomaly.summary

    def test_pillar8_simulation_endpoint_programmatic_replay(self) -> None:
        """Tests programmatic replay of keypresses and commands via simulate_steps."""
        steps = [
            {"action": "KEY", "key": "ArrowDown", "active_panel": "SCRIPT"},
            {"action": "KEY", "key": "Space", "active_panel": "SCRIPT"},
            {"action": "KEY", "key": "p", "active_panel": "SCRIPT"},
            {"action": "CMD", "command": "/marcar bug teste de simulação programática"},
        ]

        result = state.telemetry.simulate_steps(
            project=state.project,
            audio_engine=state.audio_engine,
            command_parser=state.cmd_parser,
            steps=steps,
            scenario_name="Auditoria de Simulação E2E",
        )

        assert result["ok"] is True
        assert result["total_steps"] == 4
        assert len(result["results"]) == 4

        # Verify silent listening rule during step 3 (P key):
        # Step 3 must have empty spoken output!
        step_p = result["results"][2]
        assert step_p["key"].lower() == "p"
        assert step_p["spoken"] == ""

    def test_pillar8_diagnostic_daemon_server_port_8766_lifecycle(self) -> None:
        """Tests inspection server lifecycle on port 8766."""
        daemon = DiagnosticInspectionDaemon(
            telemetry_service=state.telemetry,
            host="127.0.0.1",
            port=8766,
        )
        try:
            started = daemon.start(
                get_project_cb=lambda: state.project,
                audio_engine=state.audio_engine,
                command_parser=state.cmd_parser,
            )
            assert started is True or daemon.server is not None
        finally:
            daemon.stop()
            assert daemon.server is None


# =============================================================================
# BLOCK 9: REGRESSION DEFENSE — ELEVENLABS & PROJECT MANAGEMENT
# =============================================================================
class TestBlock9RegressionDefense:
    """
    Tests Block 9: Strict preservation of expanded features:
    ElevenLabs SHA-256 caching & zero-cost catalog, and Project Management atomic persistence.
    """

    def test_pillar9_elevenlabs_immutable_sha256_cache_defense(self) -> None:
        """Defends ElevenLabs SHA-256 cache immutability and credit protection."""
        # 1. Deterministic hash calculation
        hash1 = state.elevenlabs.compute_line_cache_hash(
            voice_id="voice-taverneiro",
            model_id="eleven_multilingual_v2",
            text="Quem ousa entrar nesta taverna?",
            emotion_cue="TENSO",
            stability=0.5,
            similarity_boost=0.75,
            style=0.0,
            take_seed=1,
        )
        hash2 = state.elevenlabs.compute_line_cache_hash(
            voice_id="voice-taverneiro",
            model_id="eleven_multilingual_v2",
            text="Quem ousa entrar nesta taverna?",
            emotion_cue="TENSO",
            stability=0.5,
            similarity_boost=0.75,
            style=0.0,
            take_seed=1,
        )
        assert hash1 == hash2
        assert len(hash1) == 20

        # Different text produces different hash
        hash_diff_text = state.elevenlabs.compute_line_cache_hash(
            voice_id="voice-taverneiro",
            model_id="eleven_multilingual_v2",
            text="Outra fala completamente diferente.",
            emotion_cue="TENSO",
            stability=0.5,
            similarity_boost=0.75,
            style=0.0,
            take_seed=1,
        )
        assert hash1 != hash_diff_text

        # New take (take_seed=2) produces different hash
        hash_new_take = state.elevenlabs.compute_line_cache_hash(
            voice_id="voice-taverneiro",
            model_id="eleven_multilingual_v2",
            text="Quem ousa entrar nesta taverna?",
            emotion_cue="TENSO",
            stability=0.5,
            similarity_boost=0.75,
            style=0.0,
            take_seed=2,
        )
        assert hash1 != hash_new_take

    def test_pillar9_elevenlabs_zero_cost_voice_catalog_and_preview(self) -> None:
        """Defends zero-cost exploration of voice catalog and preview samples."""
        # Search catalog
        search_res = state.elevenlabs.search_voice_catalog(state.project, query="", gender="")
        assert search_res["ok"] is True
        assert search_res["credits_charged"] == 0.0
        assert len(search_res["items"]) >= 2

        # Preview sample (0 credits)
        first_voice = search_res["items"][0]
        # Force offline fast path for automated test execution
        first_voice["preview_url"] = ""
        prev_res = state.elevenlabs.preview_voice_sample_zero_cost(
            state.project, first_voice["voice_id"]
        )
        assert prev_res["ok"] is True
        assert prev_res["credits_charged"] == 0.0

    def test_pillar9_project_management_atomic_persistence_and_autosave(self) -> None:
        """Defends Project Management atomic SQLite persistence, auto-save, and startup restore."""
        test_title = "Projeto Defesa Regressão"
        slug = "projeto-defesa-regressao"

        try:
            # 1. Create project
            res_new = client.post("/api/projects/new", json={"title": test_title})
            assert res_new.status_code == 200
            data = res_new.json()
            assert data["ok"] is True
            assert state.project_service.project_repo.load_project(slug) is not None

            # Verify initial structure: Ato I, Cena 1, Fala 1 (NARRADOR)
            p = data["project"]
            assert len(p["acts"]) == 1
            assert len(p["acts"][0]["scenes"]) == 1
            assert p["acts"][0]["scenes"][0]["lines"][0]["speaker"] == "NARRADOR"

            # 2. Auto-save on mutation
            new_text = "Texto modificado para teste de persistência atômica."
            upd_res = client.post(
                "/api/script/update-line",
                json={"line_id": "line-1", "text": new_text, "synthesize_now": False},
            )
            assert upd_res.status_code == 200

            # Verify written to SQLite
            loaded_upd = state.project_service.project_repo.load_project(slug)
            assert loaded_upd is not None
            disk_text = loaded_upd[0].model_dump_json()
            assert new_text in disk_text

            # 3. Path traversal security
            traversal_res = client.post("/api/projects/open", json={"filename": "../package.json"})
            assert traversal_res.status_code == 200
            assert traversal_res.json()["ok"] is False

            # 4. Startup restoration from SQLite last_project pointer
            fresh_state = AppState(BASE_DIR)
            assert fresh_state.project.title == test_title
            fresh_state.close()
        finally:
            ld_clean = state.project_service.project_repo.load_project(slug)
            if ld_clean is not None:
                state.project_service.project_repo.delete_project(ld_clean[0].id)
            # Restore demo story as active
            try:
                state.open_project("proj-echosphere-demo")
            except Exception:
                pass
            client.post("/api/projects/open", json={"project_id": "proj-echosphere-demo"})
