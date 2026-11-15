# Role: adapter
from __future__ import annotations

import gc
import json
import shutil
import sqlite3
import tempfile
from pathlib import Path
import pytest

from backend.services.telemetry_models import (
    DiagnosticEvent,
    build_mcp_envelope,
    mask_api_key_str,
    sanitize_secrets_in_data,
)
from backend.services.telemetry_sqlite_store import TelemetrySqliteStore
from backend.services.telemetry_ipc_bridge import TelemetryIpcBridge
from backend.services.agent_telemetry import AgentTelemetryService, DiagnosticInspectionDaemon


def test_module_line_limits_and_roles() -> None:
    services_dir = Path("t:/codigos/echosphere-studio/backend/services")
    target_files = [
        "telemetry_models.py",
        "telemetry_sqlite_store.py",
        "telemetry_ipc_bridge.py",
        "telemetry_simulator_keys.py",
        "telemetry_simulator_cmds.py",
        "telemetry_simulator.py",
        "agent_telemetry.py",
    ]
    for name in target_files:
        path = services_dir / name
        assert path.exists(), f"Arquivo {name} não foi encontrado!"
        lines = path.read_text(encoding="utf-8").splitlines()
        assert len(lines) <= 250, f"Arquivo {name} excedeu 250 linhas (tem {len(lines)})"
        top_lines = lines[:5]
        assert any(l.strip().startswith("# Role:") for l in top_lines), f"Arquivo {name} sem declaração # Role: no topo"


def test_masking_secrets_variations() -> None:
    raw = "Bearer sk_1234567890abcdef and xi-9876543210zyxw and xi_testtoken1234 and sk-secretkey999"
    masked = mask_api_key_str(raw)
    assert "sk_1...cdef" in masked
    assert "xi-9...zyxw" in masked
    assert "xi_t...1234" in masked
    assert "sk-s...y999" in masked

    data = {
        "api_key": "sk_supersecretkey123456",
        "xi-api-key": "xi_anothertoken98765",
        "nested": {"authorization": "sk-bearerpassword999"},
        "normal": "texto comum",
    }
    clean = sanitize_secrets_in_data(data)
    assert "sk_s...3456" in clean["api_key"]
    assert "xi_a...8765" in clean["xi-api-key"]
    assert "sk-b...d999" in clean["nested"]["authorization"]
    assert clean["normal"] == "texto comum"


def test_sqlite_store_schema_and_dual_write() -> None:
    tmp_dir = tempfile.mkdtemp()
    try:
        base_path = Path(tmp_dir)
        service = AgentTelemetryService(base_path)
        service.set_enabled(True)

        evt = service.record_event({
            "category": "KEY_PRESS",
            "source": "FRONTEND",
            "active_panel": "SCRIPT",
            "active_element_id": "script-timeline-focus-zone",
            "key_combo": "space",
            "summary": "Pressionou espaço",
            "details": {"api_key": "sk_testkeyinpayload123"},
        })
        assert evt is not None

        # Validação da persistência 100% SQLite WAL pura (Spec 0005)
        log_text = service.get_session_log_text()
        assert log_text
        lines = log_text.strip().splitlines()
        assert len(lines) >= 1
        last_json = json.loads(lines[-1])
        assert last_json["summary"] == "Pressionou espaço"
        assert "sk_t...d123" in last_json["details"]["api_key"]

        db_file = base_path / "logs" / "telemetry.db"
        assert db_file.exists()
        conn = sqlite3.connect(str(db_file))
        cursor = conn.cursor()

        journal_mode = cursor.execute("PRAGMA journal_mode;").fetchone()[0]
        assert journal_mode.lower() == "wal"

        tables = [r[0] for r in cursor.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()]
        expected_tables = [
            "telemetry_sessions",
            "telemetry_events",
            "telemetry_perf_samples",
            "telemetry_bug_snapshots",
            "telemetry_mcp_commands",
        ]
        for tbl in expected_tables:
            assert tbl in tables, f"Tabela esperada {tbl} ausente no banco"

        indices = [r[0] for r in cursor.execute("SELECT name FROM sqlite_master WHERE type='index';").fetchall()]
        expected_indices = [
            "idx_events_session_trace",
            "idx_events_session_cat",
            "idx_perf_session_tick",
            "idx_bugs_session_seq",
        ]
        for idx in expected_indices:
            assert idx in indices, f"Índice esperado {idx} ausente no banco"

        ev_rows = cursor.execute("SELECT payload FROM telemetry_events WHERE category='KEY_PRESS';").fetchall()
        assert len(ev_rows) >= 1
        payload = json.loads(ev_rows[0][0])
        assert "sk_t...d123" in payload["details"]["api_key"]
        conn.close()
    finally:
        gc.collect()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_f12_retention_protection() -> None:
    tmp_dir = tempfile.mkdtemp()
    try:
        db_file = Path(tmp_dir) / "test_retention.db"
        store = TelemetrySqliteStore(db_file)

        for i in range(1, 6):
            sid = f"session_normal_{i}"
            store.ensure_session(sid, started_at_ms=1000 + i)

        sid_bug = "session_with_f12"
        store.ensure_session(sid_bug, started_at_ms=2000)
        store.insert_bug_snapshot(
            marker_id="marker_f12_1",
            session_id=sid_bug,
            note="Falha acústica",
            cartridge_state={"scene": "cena 1"},
        )

        sid_pinned = "session_pinned"
        store.ensure_session(sid_pinned, started_at_ms=3000, is_pinned=1)

        deleted = store.enforce_retention(max_sessions=2)
        assert deleted == 3

        conn = sqlite3.connect(str(db_file))
        remaining = [r[0] for r in conn.execute("SELECT session_id FROM telemetry_sessions;").fetchall()]
        conn.close()

        assert sid_bug in remaining
        assert sid_pinned in remaining
    finally:
        gc.collect()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_mcp_envelope_format() -> None:
    env = build_mcp_envelope(
        ok=True,
        session_id="sess_123",
        trace_id="trace_abc",
        summary="Operação de teste",
        data={"sk": "sk_testtoken12345"},
        diagnostics=[{"code": "OK"}],
        suggested_actions=["próximo_passo"],
    )
    assert env["ok"] is True
    assert env["session_id"] == "sess_123"
    assert env["trace_id"] == "trace_abc"
    assert "sk_t...2345" in env["data"]["sk"]
    assert env["diagnostics"] == [{"code": "OK"}]
    assert env["suggested_actions"] == ["próximo_passo"]


def test_simulator_basic_flow() -> None:
    tmp_dir = tempfile.mkdtemp()
    try:
        service = AgentTelemetryService(Path(tmp_dir))
        res = service.simulate_steps(
            project=None,
            audio_engine=None,
            command_parser=None,
            steps=[
                {"action": "KEY", "key": "space"},
                {"action": "KEY", "key": "u"},
                {"action": "FOCUS", "target_id": "timeline-scrub"},
                {"action": "KEY", "key": "f12", "note": "Teste do marcador F12"},
            ],
            scenario_name="Fluxo Simulado",
        )
        assert res["ok"] is True
        assert res["total_steps"] == 4
        assert len(res["results"]) == 4
        assert any("Reproduzindo" in r["spoken"] for r in res["results"])
        assert any("Marcador de Bug F12" in r["spoken"] for r in res["results"])
    finally:
        gc.collect()
        shutil.rmtree(tmp_dir, ignore_errors=True)
