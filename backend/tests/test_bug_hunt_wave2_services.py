# Role: policy
"""Testes de regressão (Wave 2 Bug Hunt — Serviços, Aligner, Telemetria, Consolidação e Parser)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

import backend.tests.conftest as test_conftest
from backend.models.project import Act, DialogueLine, ProjectModel, Scene, VoiceCastMember, VoiceTrack
from backend.services.acoustic_forced_aligner import AcousticForcedAligner
from backend.services.agent_telemetry import AgentTelemetryService
from backend.services.command_parser import NaturalCommandParser, _parse_offset_and_entry_mode
from backend.services.media_consolidator import MediaConsolidator
from backend.services.telemetry_models import mask_api_key_str, sanitize_secrets_in_data
from backend.services.telemetry_sqlite_store import TelemetrySqliteStore


def _make_sample_project(wav_a: str = "a.wav", wav_b: str = "b.wav") -> ProjectModel:
    trk1 = VoiceTrack(id="trk-1", speaker="NARRADOR", audio_file_path=wav_a, enabled=True)
    trk2 = VoiceTrack(id="trk-2", speaker="NARRADOR", audio_file_path=wav_b, enabled=False)
    line = DialogueLine(
        id="line-1",
        speaker="NARRADOR",
        text="Fala de teste",
        start_ms=0,
        end_ms=500,
        voice_tracks=[trk1, trk2],
        active_track_id="trk-1",
    )
    scene = Scene(id="scene-1", title="Cena 1", environment_preset="Quarto Neutro", lines=[line])
    return ProjectModel(
        id="proj-bug-hunt-svc",
        title="Bug Hunt Services",
        acts=[Act(id="act-1", title="Ato 1", scenes=[scene])],
        voice_cast={"NARRADOR": VoiceCastMember(speaker="NARRADOR", voice_id="v1", voice_name="Voz 1")},
    )


def test_bug6_forced_aligner_short_audio_below_frame_len() -> None:
    islands = AcousticForcedAligner().detect_speech_islands(np.zeros(20, dtype=np.float32), 44100)
    assert isinstance(islands, list) and islands == [(0, 100)]


def test_bug7a_telemetry_short_secret_masking() -> None:
    masked = mask_api_key_str("token sk-12 e xi-ab")
    assert "sk-12" not in masked and "xi-ab" not in masked
    sanitized = sanitize_secrets_in_data({"api_key": "sk-12", "nested": {"secret": "xi_ab"}})
    assert sanitized["api_key"] != "sk-12" and sanitized["nested"]["secret"] != "xi_ab"


def test_bug7b_telemetry_chronological_anomalies_and_memory_sanitization(tmp_path: Path) -> None:
    tel = AgentTelemetryService(tmp_path)
    tel.set_enabled(True, reason="test")
    try:
        tel.record_event({
            "category": "KEY_PRESS",
            "source": "WX_UI",
            "active_panel": "SCRIPT",
            "active_element_id": "body",
            "key_combo": "K",
            "summary": "Key with sk-supersecret999",
            "details": {"api_key": "sk-supersecret999"},
        })
        timeline = tel.get_timeline(last_n=10)
        cats = [e["category"] for e in timeline if e["category"] in ("KEY_PRESS", "ANOMALY")]
        assert cats == ["KEY_PRESS", "ANOMALY"]
        assert "sk-supersecret999" not in str(tel.get_agent_summary())
        assert "sk-supersecret999" not in str(timeline)
    finally:
        tel.close()


def test_bug8_telemetry_sqlite_store_tmp_logs_path_not_ephemeral(tmp_path: Path) -> None:
    store = TelemetrySqliteStore(tmp_path / "logs" / "telemetry.db")
    try:
        store.ensure_session("sess-keep")
        store.insert_event("sess-keep", 1000, "CLIENT_ACTION", "WX_UI", {"summary": "ok"})
        assert store.enforce_retention() == 0
    finally:
        store.close()


def test_bug9_media_consolidator_disambiguates_basename_collisions(tmp_path: Path) -> None:
    dir_a, dir_b, proj_dir = tmp_path / "dir_a", tmp_path / "dir_b", tmp_path / "proj"
    dir_a.mkdir()
    dir_b.mkdir()
    wav_a, wav_b = dir_a / "take.wav", dir_b / "take.wav"
    sf.write(str(wav_a), np.full((2205, 2), 0.2, dtype=np.float32), 44100)
    sf.write(str(wav_b), np.full((2205, 2), -0.6, dtype=np.float32), 44100)

    proj = _make_sample_project(str(wav_a), str(wav_b))
    proj.acts[0].scenes[0].lines[0].voice_tracks[1].enabled = True
    MediaConsolidator(base_dir=tmp_path).consolidate_project_media(proj, target_media_dir=proj_dir / "media")
    trks = proj.acts[0].scenes[0].lines[0].voice_tracks
    assert trks[0].audio_file_path != trks[1].audio_file_path
    data0, _ = sf.read(trks[0].audio_file_path, dtype="float32")
    data1, _ = sf.read(trks[1].audio_file_path, dtype="float32")
    assert float(np.mean(data0)) > 0.1 and float(np.mean(data1)) < -0.4


def test_bug10_command_parser_volume_prefixes_modes_and_empty_rename() -> None:
    assert _parse_offset_and_entry_mode("-2s SOBREPOR")[1] == "OVERLAP"
    assert _parse_offset_and_entry_mode("abrir espaço -1s") == (-1000, "RIPPLE", "")

    proj = _make_sample_project()
    parser = NaturalCommandParser(
        test_conftest.state.audio_engine,
        test_conftest.state.sfx_librarian,
        test_conftest.state.telemetry,
    )

    r1 = parser.execute("/volume +3db fala", proj)
    assert r1["ok"] is True and abs(proj.acts[0].scenes[0].lines[0].gain_db - 3.0) < 0.05

    r2 = parser.execute("/volume -2db NARRADOR", proj)
    assert r2["ok"] is True and abs(proj.voice_cast["NARRADOR"].gain_db - 1.0) < 0.05

    proj.voice_cast["GUARDA 2"] = VoiceCastMember(speaker="GUARDA 2", voice_id="v2", voice_name="Voz 2")
    r3 = parser.execute("/volume guarda 2 +4db", proj)
    assert r3["ok"] is True and abs(proj.voice_cast["GUARDA 2"].gain_db - 4.0) < 0.05

    before_scenes = len(proj.acts[0].scenes)
    r4 = parser.execute("/cena renomear", proj)
    assert r4["ok"] is False and len(proj.acts[0].scenes) == before_scenes


def test_bug14_telemetry_test_isolation_and_fk_integrity(tmp_path: Path) -> None:
    import contextlib, sqlite3
    from backend.version import resolve_base_dir
    from mcp.telemetry_server.sqlite_repository import TelemetrySqliteRepository

    root_dir = resolve_base_dir()
    assert test_conftest.state.telemetry.db_path.resolve() != (root_dir / "logs" / "telemetry.db").resolve()
    assert TelemetrySqliteRepository(root_dir).db_path.resolve() != (root_dir / "logs" / "telemetry.db").resolve()
    root_tel = AgentTelemetryService(root_dir)
    try:
        assert root_tel.db_path.resolve() != (root_dir / "logs" / "telemetry.db").resolve()
    finally:
        root_tel.close()

    tel = AgentTelemetryService(tmp_path)
    try:
        tel.set_enabled(True, reason="fk_check")
        tel.record_event({"category": "KEY_PRESS", "source": "WX_UI", "active_panel": "SCRIPT", "summary": "k"})
        tel.sqlite_store.insert_perf_sample(tel.session_id, {"tick_ms": 1.2})
        tel.sqlite_store.record_mcp_command(tel.session_id, "list_sessions", {}, {"ok": True}, 2.0)
        tel.sqlite_store.enforce_retention(max_sessions=0)
        with contextlib.closing(sqlite3.connect(str(tel.db_path))) as conn:
            assert conn.execute("PRAGMA foreign_key_check;").fetchall() == []
    finally:
        tel.close()


def test_bug15_doctor_rejects_fk_orphans_sidecars_and_audio_leaks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import contextlib, sqlite3
    import tools.dev as dev_tool

    for d in ("backend", "ui_wx", "specs", "docs", "data", "logs", "assets/audio"):
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    for spec in (
        "specs/0001-sqlite-persistence-proposal.md", "specs/0001-sqlite-persistence-behaviour.md",
        "specs/0001-sqlite-persistence-tech.md", "specs/0001-wave1-audio-dsp-scalability.md",
        "specs/0002-wave2-forced-alignment-and-media-consolidation.md", "specs/0003-wave3-dpapi-and-modular-slicing.md",
        "specs/0004-mcp-telemetry-proposal.md", "specs/0004-mcp-telemetry-behaviour.md",
        "specs/0004-mcp-telemetry-tech.md", "specs/0005-sqlite-persistence-and-mcp-unification-proposal.md",
        "specs/0005-sqlite-persistence-and-mcp-unification-behaviour.md", "specs/0005-sqlite-persistence-and-mcp-unification-tech.md",
        "specs/0007-direct-sfx-workflow-and-dual-sqlite-proposal.md", "specs/0007-direct-sfx-workflow-and-dual-sqlite-behaviour.md",
        "specs/0007-direct-sfx-workflow-and-dual-sqlite-tech.md", "docs/ARCHITECTURE.md",
    ):
        (tmp_path / spec).write_text("ok", encoding="utf-8")
    with contextlib.closing(sqlite3.connect(str(tmp_path / "data" / "echosphere.db"))) as c:
        c.execute("CREATE TABLE ok (id INTEGER PRIMARY KEY);")
    store = TelemetrySqliteStore(tmp_path / "logs" / "telemetry.db")
    store.close()
    monkeypatch.setattr(dev_tool, "ROOT_DIR", tmp_path)
    assert dev_tool.check_doctor() == []

    leak = tmp_path / "assets" / "audio" / "test_stress_leak.wav"
    leak.write_bytes(b"")
    assert any("assets/audio" in e for e in dev_tool.check_doctor())
    leak.unlink()

    wal = tmp_path / "data" / "echosphere.db-wal"
    wal.write_bytes(b"1234")
    assert any("WAL não checkpointado" in e for e in dev_tool.check_doctor())
    wal.write_bytes(b"")
    assert any("Sidecar SQLite órfão" in e for e in dev_tool.check_doctor())
    wal.unlink()

    with contextlib.closing(sqlite3.connect(str(tmp_path / "logs" / "telemetry.db"))) as c:
        c.execute("PRAGMA foreign_keys=OFF;")
        c.execute("INSERT INTO telemetry_events (session_id, timestamp_ms, category, source, payload) VALUES ('orphan', 1, 'X', 'Y', '{}');")
        c.commit()
    assert any("Violações de FK" in e for e in dev_tool.check_doctor())
