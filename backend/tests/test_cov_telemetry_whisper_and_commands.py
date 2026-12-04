"""Testes de cobertura para telemetria assíncrona, ponte IPC, Whisper offline e comandos de coro/pausa/camadas."""
from __future__ import annotations

import json
import socket
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import MagicMock

import numpy as np
import pytest
import soundfile as sf

from backend.engine.audio_engine import AudioEngine
from backend.models.project import Act, DialogueLine, ProjectModel, Scene, StemLayer, WordToken
from backend.services.agent_telemetry import AgentTelemetryService
from backend.services.command_parser import NaturalCommandParser
from backend.services.command_parser_policy import (
    _extract_stem_and_query,
    _parse_offset_and_entry_mode,
    extract_after_prefix,
    parse_timing_command,
    resolve_known_speaker,
    select_eq_parameter_id,
    strip_background_modifiers,
)
from backend.services.sfx_librarian import SfxLibrarianService
from backend.services.telemetry_async_writer import TelemetryAsyncWriter
from backend.services.telemetry_ipc_bridge import TelemetryIpcBridge
from backend.services.telemetry_models import (
    DiagnosticEvent,
    build_mcp_envelope,
    extract_event_spoken_text,
    mask_api_key_str,
    sanitize_secrets_in_data,
)
from backend.services.whisper_service import WhisperAlignmentService, extract_scene_header


def _write_test_wav(path: Path, sr: int = 16000, duration_sec: float = 0.25) -> None:
    n = int(sr * duration_sec)
    t = np.linspace(0.0, duration_sec, n, dtype=np.float32)
    sig = 0.2 * np.sin(2.0 * np.pi * 220.0 * t).astype(np.float32)
    sf.write(str(path), sig, sr)


def _http_roundtrip(host: str, port: int, request_bytes: bytes) -> tuple[int, Dict[str, Any]]:
    with socket.create_connection((host, port), timeout=3.0) as sock:
        sock.sendall(request_bytes)
        chunks: List[bytes] = []
        while True:
            data = sock.recv(4096)
            if not data:
                break
            chunks.append(data)
    raw = b"".join(chunks)
    head, _, body = raw.partition(b"\r\n\r\n")
    status_line = head.decode("latin-1", errors="replace").splitlines()[0]
    status_code = int(status_line.split()[1])
    return status_code, json.loads(body.decode("utf-8"))


def test_telemetry_async_writer_background_queue_flush_error_and_close(tmp_path: Path) -> None:
    db_path = tmp_path / "telemetry_async.db"
    writer = TelemetryAsyncWriter(db_path=db_path, is_test_fn=lambda: False)
    try:
        conn = writer.get_connection()
        with conn:
            conn.execute(
                "CREATE TABLE telemetry_sessions (session_id TEXT PRIMARY KEY, ended_at_ms INTEGER DEFAULT 0);"
            )
            conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, val TEXT);")
            conn.execute("INSERT INTO telemetry_sessions (session_id, ended_at_ms) VALUES ('sess-1', 0);")

        assert writer.mark_session_known("sess-1") is False
        assert writer.mark_session_known("sess-1") is True
        writer.forget_sessions()
        assert writer.mark_session_known("sess-1") is False

        # Flush antes de iniciar worker retorna limpo
        writer.flush(timeout=0.2)

        # Enfileira várias escritas em lote na thread assíncrona
        for idx in range(5):
            writer.enqueue_write(lambda c, i=idx: c.execute("INSERT INTO items (val) VALUES (?);", (f"v{i}",)))
        writer.flush(timeout=3.0)

        # Operação que lança exceção no lote assíncrono não derruba a thread worker
        def _bad_op(_c: sqlite3.Connection) -> None:
            raise RuntimeError("falha simulada no lote")

        writer.enqueue_write(_bad_op)
        writer.flush(timeout=3.0)
        writer.enqueue_write(lambda c: c.execute("INSERT INTO items (val) VALUES (?);", ("after-err",)))
        writer.flush(timeout=3.0)

        # Fecha atualizando ended_at_ms e executando wal_checkpoint(TRUNCATE)
        writer.close(session_id="sess-1", ended_at_ms=1700009999)

        # Escrita após close cai no caminho síncrono seguro
        writer.enqueue_write(lambda c: c.execute("INSERT INTO items (val) VALUES (?);", ("post-close",)))
    finally:
        writer.close()

    verify_conn = sqlite3.connect(str(db_path))
    try:
        rows = [r[0] for r in verify_conn.execute("SELECT val FROM items ORDER BY id;").fetchall()]
        ended = verify_conn.execute(
            "SELECT ended_at_ms FROM telemetry_sessions WHERE session_id = 'sess-1';"
        ).fetchone()[0]
    finally:
        verify_conn.close()

    assert rows[:5] == ["v0", "v1", "v2", "v3", "v4"]
    assert "after-err" in rows
    assert "post-close" in rows
    assert ended == 1700009999

    # Modo teste executa sincronamente e flush retorna imediatamente
    sync_writer = TelemetryAsyncWriter(db_path=tmp_path / "sync.db", is_test_fn=lambda: True)
    try:
        sync_writer.enqueue_write(lambda c: c.execute("CREATE TABLE t (x INTEGER);"))
        sync_writer.enqueue_write(lambda c: c.execute("INSERT INTO t VALUES (42);"))
        sync_writer.flush(timeout=0.5)
        val = sync_writer.get_connection().execute("SELECT x FROM t;").fetchone()[0]
        assert val == 42
    finally:
        sync_writer.close()


def test_telemetry_secret_masking_case_insensitive_and_envelope() -> None:
    sample = (
        "chaves: SK_AbCdEf123456, sk-9988776655, XI-mysecret9999, AIzaSyD1234567890, "
        "sk_123 e /chave 0123456789abcdef0123456789abcdef"
    )
    masked = mask_api_key_str(sample)
    assert "SK_AbCdEf123456" not in masked
    assert "sk-9988776655" not in masked
    assert "XI-mysecret9999" not in masked
    assert "AIzaSyD1234567890" not in masked
    assert "0123456789abcdef0123456789abcdef" not in masked
    assert "SK_A...3456" in masked
    assert "sk_...****" in masked
    assert "0123...cdef" in masked

    nested = {
        "api_key": "plain_secret_value_99",
        "short_secret": "1234",
        "word_token": "palavra_normal",
        "custom_token": "tok_super_secreto_123",
        "items": ["xi_uppercase_secret_777", {"password": "minha_senha_longa"}],
    }
    sanitized = sanitize_secrets_in_data(nested)
    assert sanitized["api_key"] == "plai...e_99"
    assert sanitized["short_secret"] == "********"
    assert sanitized["word_token"] == "palavra_normal"
    assert sanitized["custom_token"] == "tok_..._123"
    assert "xi_uppercase_secret_777" not in sanitized["items"][0]
    assert sanitized["items"][1]["password"] == "minh...onga"

    evt = DiagnosticEvent(category="TEST", summary="ok", details={"spoken_text": "fallback falado"})
    assert extract_event_spoken_text(evt) == "fallback falado"
    evt_direct = DiagnosticEvent(category="TEST", summary="ok", nvda_spoken_text="direto")
    assert extract_event_spoken_text(evt_direct) == "direto"

    env = build_mcp_envelope(
        ok=True,
        session_id="s1",
        trace_id="t1",
        summary="resumo",
        data={"xi-api-key": "sk_live_secret_8888"},
    )
    assert env["ok"] is True
    assert "sk_live_secret_8888" not in json.dumps(env)


def test_telemetry_ipc_bridge_tcp_http_routes_errors_and_port_collision() -> None:
    received: List[Dict[str, Any]] = []

    def _handler(req: Dict[str, Any]) -> Dict[str, Any]:
        received.append(req)
        if req.get("action") == "boom":
            raise ValueError("erro interno controlado")
        return {
            "ok": True,
            "echo_action": req.get("action"),
            "api_key": "sk_leak_test_99999",
            "steps_count": len(req.get("steps", [])),
        }

    bridge = TelemetryIpcBridge(host="127.0.0.1", port=0)
    assert bridge.dispatch_command({"action": "any"})["ok"] is False
    assert bridge.dispatch_json_payload("{json quebrado")["ok"] is False
    bridge.set_handler(_handler)
    assert bridge.start() is True
    assert bridge.start() is True  # idempotente quando já ativo

    try:
        # Colisão de porta com segundo bridge retorna False sem travar
        bridge2 = TelemetryIpcBridge(host="127.0.0.1", port=bridge.port)
        assert bridge2.start() is False

        # Cliente TCP JSON-Line: ping, comando normal (sanitizando segredo) e exceção no handler
        pong = bridge.send_client_request({"action": "ping"})
        assert pong["ok"] is True and pong["pong"] is True

        resp_ok = bridge.send_client_request({"action": "custom_cmd"})
        assert resp_ok["ok"] is True
        assert resp_ok["echo_action"] == "custom_cmd"
        assert "sk_leak_test_99999" not in resp_ok["api_key"]

        resp_boom = bridge.send_client_request({"action": "boom"})
        assert resp_boom["ok"] is False
        assert "erro interno controlado" in resp_boom["error"]

        # Rotas HTTP 1.1: /health, summary, timeline, snapshot, simulate (POST), clear (POST) e 404
        st, body = _http_roundtrip(bridge.host, bridge.port, b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n")
        assert st == 200 and body["status"] == "ok"

        st, body = _http_roundtrip(bridge.host, bridge.port, b"GET /agent/diagnostic/summary HTTP/1.1\r\n\r\n")
        assert st == 200 and body["echo_action"] == "http_summary"

        st, body = _http_roundtrip(
            bridge.host, bridge.port, b"GET /agent/diagnostic/timeline?last_n=15&category=KEY_PRESS HTTP/1.1\r\n\r\n"
        )
        assert st == 200 and body["echo_action"] == "http_timeline"

        st, body = _http_roundtrip(bridge.host, bridge.port, b"GET /agent/diagnostic/snapshot HTTP/1.1\r\n\r\n")
        assert st == 200 and body["echo_action"] == "http_snapshot"

        sim_payload = json.dumps({"steps": [{"type": "key", "key": "Space"}], "scenario_name": "Teste"}).encode("utf-8")
        req_sim = (
            b"POST /agent/diagnostic/simulate HTTP/1.1\r\n"
            b"Content-Type: application/json\r\n"
            + f"Content-Length: {len(sim_payload)}\r\n\r\n".encode("ascii")
            + sim_payload
        )
        st, body = _http_roundtrip(bridge.host, bridge.port, req_sim)
        assert st == 200 and body["echo_action"] == "http_simulate" and body["steps_count"] == 1

        st, body = _http_roundtrip(bridge.host, bridge.port, b"POST /agent/diagnostic/clear HTTP/1.1\r\nContent-Length: 0\r\n\r\n")
        assert st == 200 and body["echo_action"] == "http_clear"

        st, body = _http_roundtrip(bridge.host, bridge.port, b"GET /rota-inexistente HTTP/1.1\r\n\r\n")
        assert st == 404 and body["status"] == "error"
    finally:
        bridge.stop()

    # Cliente em porta fechada retorna dict com erro sem lançar exceção
    closed_res = bridge.send_client_request({"action": "ping"}, timeout=0.2)
    assert closed_res["ok"] is False


def test_whisper_service_offline_headers_empty_words_and_mocked_transcription(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    svc = WhisperAlignmentService()

    # Cabeçalhos Markdown
    assert extract_scene_header("# Cena 1: A Chegada ##") == "Cena 1: A Chegada"
    assert extract_scene_header("Texto comum") is None
    assert extract_scene_header("###   ") is None

    # Divisão em blocos de cena com comentários
    blocks = svc.split_script_into_scene_blocks(
        "# Cena 1 // nota cena\nMARA: Olá!\n# Cena 2\nPEDRO: Vamos.\n"
    )
    assert len(blocks) == 2
    assert blocks[0][0] == "Cena 1"
    assert "// nota cena" in blocks[0][1]
    assert blocks[1][0] == "Cena 2"
    assert svc.split_script_into_scene_blocks("") == [(None, "")]

    # Parsing de roteiro com notas pendentes, comentários finais e detecção de personagens
    detected: List[str] = []
    lines = svc.parse_raw_script_into_lines(
        "// nota inicial\n# ignorar cabecalho // nota cabecalho\nMARA: [whispers] Olá mundo // nota inline\nContinuação da fala\n// nota final",
        known_speakers=["MARA"],
        detected_speakers_out=detected,
    )
    assert len(lines) == 2
    assert lines[0].speaker == "MARA"
    assert "nota inicial" in lines[0].editor_notes
    assert "nota inline" in lines[0].editor_notes
    assert "nota final" in lines[-1].editor_notes
    assert "MARA" in detected

    # Alinhamento com texto vazio ou apenas tags retorna lista vazia
    assert svc.align_text_to_words("ln-empty", "   [sad]   // só comentário") == []
    # Assinatura legada com Path no 3º argumento
    legacy_words = svc.align_text_to_words("ln-leg", "Alpha Beta", Path("fake.wav"), 500, 800)
    assert len(legacy_words) == 2
    assert legacy_words[0].start_ms == 500

    # Transcrição / alinhamento offline com áudio real existente e inexistente
    wav_path = tmp_path / "fala.wav"
    _write_test_wav(wav_path)
    import backend.services.whisper_service as ws_mod

    monkeypatch.setattr(ws_mod, "HAS_FASTER_WHISPER", False)
    line_offline = svc.transcribe_or_align_audio(str(wav_path), fallback_text="Olá universo", speaker="MARA", start_ms=100)
    assert line_offline.audio_path == str(wav_path)
    assert [w.text for w in line_offline.words] == ["Olá", "universo"]
    assert line_offline.start_ms == 100

    missing_line = svc.transcribe_or_align_audio(str(tmp_path / "inexistente.wav"), fallback_text="", speaker="LOCUTOR")
    assert missing_line.audio_path is None
    assert "Gravação de LOCUTOR" in missing_line.text

    # Caminho com faster-whisper simulado (sucesso e fallback em erro)
    fake_seg = SimpleNamespace(
        text="Teste falado",
        words=[
            SimpleNamespace(word="Teste", start=0.0, end=0.1, probability=0.98),
            SimpleNamespace(word="falado", start=0.1, end=0.22, probability=0.92),
        ],
    )
    fake_model = MagicMock()
    fake_model.transcribe.return_value = ([fake_seg], None)
    monkeypatch.setattr(ws_mod, "HAS_FASTER_WHISPER", True)
    monkeypatch.setattr(ws_mod, "WhisperModel", lambda *a, **kw: fake_model)
    svc._model = None

    line_whisper = svc.transcribe_or_align_audio(str(wav_path), fallback_text="", speaker="MARA", prefer_transcription=True)
    assert line_whisper.text == "Teste falado"
    assert [w.text for w in line_whisper.words] == ["Teste", "falado"]

    fake_model.transcribe.side_effect = RuntimeError("erro whisper")
    line_fallback = svc.transcribe_or_align_audio(str(wav_path), fallback_text="Fallback texto", prefer_transcription=True)
    assert line_fallback.text == "Fallback texto"


def test_commands_chorus_timing_stems_and_nfkd_policy(tmp_path: Path) -> None:
    # Políticas puras NFKD, offsets, timing e EQ
    assert extract_after_prefix("  MÚSICA   chuvosa  ", ("musica",)) == "chuvosa"
    assert extract_after_prefix("", ("musica",)) is None
    assert _parse_offset_and_entry_mode("trovão -1,5s sobrepor") == (-1500, "OVERLAP", "trovão")
    assert _parse_offset_and_entry_mode("porta 500ms antes ripple") == (-500, "RIPPLE", "porta")
    assert _parse_offset_and_entry_mode("sino 2s depois") == (2000, "RIPPLE", "sino")
    assert strip_background_modifiers("Chuva Forte -12,5db cena atual auto-ducking", strip_scene=True, strip_ducking=True) == "Chuva Forte"
    assert _extract_stem_and_query("trilha sonora épica") == (StemLayer.MUSIC, "épica")
    assert _extract_stem_and_query("efeitos trovão") == (StemLayer.SFX, "trovão")
    assert _extract_stem_and_query("") == (StemLayer.VOICES, "")
    assert resolve_known_speaker("joao", ["MARA", "JOÃO"]) == "JOÃO"
    assert resolve_known_speaker("mar", ["MARA", "JOÃO"]) == "MARA"
    assert resolve_known_speaker("", ["MARA"]) is None
    assert parse_timing_command("pausa +500ms") == (500, None)
    assert parse_timing_command("pausa 1.2s") == (None, 1200)
    assert parse_timing_command("interromper 300ms") == (-300, None)
    assert parse_timing_command("interromper") == (-200, None)
    assert parse_timing_command("pausa") == (200, None)
    assert select_eq_parameter_id(80.0) == "low_cut_hz"
    assert select_eq_parameter_id(400.0) == "mud_cut_db"
    assert select_eq_parameter_id(3500.0) == "presence_boost_db"

    # Parser completo exercitando coro, /pausa, /interromper e solo/mute de camadas
    audio_engine = AudioEngine(base_dir=tmp_path, sample_rate=44100)
    audio_engine.align_multi_track_chorus = MagicMock(return_value={"ok": True, "spoken": "Coro alinhado."})  # type: ignore[method-assign]
    audio_engine.adjust_line_dramatic_pause = MagicMock(return_value={"ok": True, "spoken": "Pausa ajustada."})  # type: ignore[method-assign]
    audio_engine.invalidate_mix_cache = MagicMock()  # type: ignore[method-assign]

    telemetry = AgentTelemetryService(base_dir=tmp_path)
    librarian = SfxLibrarianService(base_dir=tmp_path)
    parser = NaturalCommandParser(audio_engine=audio_engine, sfx_librarian=librarian, telemetry=telemetry)

    from backend.models.project import StemBusConfig

    line = DialogueLine(
        id="ln-cmd-1",
        speaker="MARA",
        speakers=["MARA", "PEDRO"],
        text="Vamos juntos!",
        start_ms=0,
        end_ms=900,
        words=[WordToken(id="w-c1", text="Vamos", start_ms=0, end_ms=450)],
    )
    project = ProjectModel(
        id="proj-cmd",
        name="Comandos",
        selected_line_id="ln-cmd-1",
        acts=[Act(id="a1", title="Ato 1", scenes=[Scene(id="s1", title="Cena 1", lines=[line])])],
        stems={
            StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes"),
            StemLayer.SFX: StemBusConfig(layer=StemLayer.SFX, name="Efeitos"),
            StemLayer.AMBIENCE: StemBusConfig(layer=StemLayer.AMBIENCE, name="Ambiente"),
            StemLayer.MUSIC: StemBusConfig(layer=StemLayer.MUSIC, name="Música"),
        },
    )

    # Comandos de alinhamento de coro (técnicas SUBBLOCKS, PHRASES, ORIGINAL e padrão)
    assert parser.execute("/alinhar sub-bloco", project)["action"] == "CHORUS_ALIGNED"
    assert audio_engine.align_multi_track_chorus.call_args.kwargs["technique"] == "SUBBLOCKS"  # type: ignore[attr-defined]
    assert parser.execute("/alinhar frase", project)["action"] == "CHORUS_ALIGNED"
    assert audio_engine.align_multi_track_chorus.call_args.kwargs["technique"] == "PHRASES"  # type: ignore[attr-defined]
    assert parser.execute("/alinhar original", project)["action"] == "CHORUS_ALIGNED"
    assert audio_engine.align_multi_track_chorus.call_args.kwargs["technique"] == "ORIGINAL"  # type: ignore[attr-defined]
    assert parser.execute("/sincronizar coro", project)["action"] == "CHORUS_ALIGNED"

    # Comandos de pausa e sobreposição com NFKD (acentos + vírgula decimal)
    res_pause = parser.execute("/pausa +0,5s", project)
    assert res_pause["ok"] is True and res_pause["action"] == "TIMING_ADJUSTED"
    assert audio_engine.adjust_line_dramatic_pause.call_args.kwargs["delta_ms"] == 500  # type: ignore[attr-defined]

    res_ov = parser.execute("/sobreposição de fala 250ms", project)
    assert res_ov["ok"] is True and res_ov["action"] == "TIMING_ADJUSTED"
    assert audio_engine.adjust_line_dramatic_pause.call_args.kwargs["delta_ms"] == -250  # type: ignore[attr-defined]

    # Comandos de solo / mute / desmutar com NFKD
    r_solo_on = parser.execute("/solo música on", project)
    assert r_solo_on["ok"] is True and r_solo_on["solo"] is True
    r_solo_off = parser.execute("/solo música desligar", project)
    assert r_solo_off["ok"] is True and r_solo_off["solo"] is False
    r_solo_tog = parser.execute("/solo música", project)
    assert r_solo_tog["solo"] is True

    r_mute_on = parser.execute("/silenciar ambiente ligar", project)
    assert r_mute_on["ok"] is True and r_mute_on["muted"] is True
    r_unmute = parser.execute("/desmutar ambiente", project)
    assert r_unmute["ok"] is True and r_unmute["muted"] is False
    r_mute_tog = parser.execute("/mudo ambiente", project)
    assert r_mute_tog["muted"] is True

    # Projeto vazio retorna erro amigável para coro e pausa
    empty_proj = ProjectModel(id="proj-empty", name="Vazio", acts=[])
    assert parser.execute("/alinhar", empty_proj)["ok"] is False
    assert parser.execute("/pausa +200ms", empty_proj)["ok"] is False
    assert parser.execute("   ", empty_proj)["ok"] is False
    assert parser.execute("/comando-desconhecido-xyz", empty_proj)["ok"] is False


def _build_command_test_project() -> ProjectModel:
    from backend.models.project import StemBusConfig, VoiceCastMember, VoiceTrack

    w1 = WordToken(id="w-1", text="Ola", start_ms=0, end_ms=400)
    w2 = WordToken(id="w-2", text="mundo", start_ms=400, end_ms=900)
    line1 = DialogueLine(
        id="line-1",
        speaker="ANA",
        speakers=["ANA"],
        text="Ola mundo",
        start_ms=0,
        end_ms=900,
        words=[w1, w2],
        gain_db=0.0,
        editor_notes=["Falar com calma"],
        voice_tracks=[VoiceTrack(id="trk-1", speaker="ANA", gain_db=0.0)],
    )
    line2 = DialogueLine(
        id="line-2",
        speaker="ANA, BETO",
        speakers=["ANA", "BETO"],
        text="Juntos agora",
        start_ms=1200,
        end_ms=2200,
        words=[WordToken(id="w-3", text="Juntos", start_ms=1200, end_ms=1700)],
        gain_db=0.0,
        voice_tracks=[
            VoiceTrack(id="trk-a", speaker="ANA", gain_db=-1.0),
            VoiceTrack(id="trk-b", speaker="BETO", gain_db=1.0),
        ],
    )
    proj = ProjectModel(
        id="proj-cmd-extra",
        title="Projeto Extra",
        acts=[Act(id="act-1", title="Ato 1", scenes=[Scene(id="sc-1", title="Cena 1", lines=[line1, line2])])],
        selected_scene_id="sc-1",
        selected_line_id="line-1",
        selected_word_id="w-1",
        stems={
            StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes"),
            StemLayer.SFX: StemBusConfig(layer=StemLayer.SFX, name="Efeitos"),
            StemLayer.AMBIENCE: StemBusConfig(layer=StemLayer.AMBIENCE, name="Ambiente"),
            StemLayer.MUSIC: StemBusConfig(layer=StemLayer.MUSIC, name="Música"),
        },
    )
    proj.voice_cast["ANA"] = VoiceCastMember(speaker="ANA", voice_id="v-ana", voice_name="Ana", gain_db=0.0)
    proj.voice_cast["BETO"] = VoiceCastMember(speaker="BETO", voice_id="v-beto", voice_name="Beto", gain_db=0.0)
    return proj


def _build_stub_parser(tmp_path: Path, project: ProjectModel, sfx_item: Any = None, app_state: Any = None) -> Any:
    from backend.models.project import AnchoredEvent, SpatialPreset

    class _FakeParam:
        def __init__(self, pid: str, val: float = 0.0, lo: float = -18.0, hi: float = 18.0) -> None:
            self.id, self.value, self.min_value, self.max_value = pid, val, lo, hi

    class _FakePlugin:
        def __init__(self, plugin_id: str) -> None:
            self.plugin_id = plugin_id
            self.parameters = [
                _FakeParam("low_cut_hz", 80.0, 20.0, 300.0),
                _FakeParam("mud_cut_db", 0.0, -18.0, 18.0),
                _FakeParam("presence_boost_db", 0.0, -18.0, 18.0),
            ]

    class _FakeEngine:
        def __init__(self) -> None:
            self.base_dir = tmp_path
            self.vst_host = SimpleNamespace(create_plugin_instance=lambda pid: _FakePlugin(pid))
            self.painter = SimpleNamespace(PRESET_DESCRIPTIONS={sp: sp.value for sp in SpatialPreset})
            self.fail_mp3 = False

        def invalidate_mix_cache(self) -> None:
            pass

        def refresh_active_playback_or_preview(self, *_a: Any, **_kw: Any) -> None:
            pass

        def delete_word_or_selection_with_ripple(self, _proj: ProjectModel) -> Dict[str, Any]:
            return {"ok": True, "spoken": "Corte ripple executado."}

        def anchor_sfx_to_word(
            self,
            proj: ProjectModel,
            best: Dict[str, Any],
            word_id: Any,
            layer: StemLayer = StemLayer.SFX,
            gain_db: float = 0.0,
            offset_ms: int = 0,
            entry_mode: str = "RIPPLE",
            loop_scene: bool = False,
        ) -> AnchoredEvent:
            pushed = abs(offset_ms) if (offset_ms < 0 and entry_mode != "OVERLAP") else 0
            evt = AnchoredEvent(
                id="evt-1",
                name=best["name"],
                asset_path=best.get("file_path", "sfx.wav"),
                layer=layer,
                anchor_word_id=word_id,
                gain_db=gain_db,
                offset_ms=offset_ms,
                pushed_ripple_ms=pushed,
                entry_mode=entry_mode,
                loop_scene=loop_scene,
            )
            proj.acts[0].scenes[0].scene_events.append(evt)
            return evt

        def find_word_by_id(self, proj: ProjectModel, word_id: Any) -> tuple[Any, Any, Any]:
            for act in proj.acts:
                for sc in act.scenes:
                    for ln in sc.lines:
                        for w in ln.words:
                            if w.id == word_id:
                                return sc, ln, w
            return None, None, None

        def batch_cleanup(self, _proj: ProjectModel, **kw: Any) -> Dict[str, Any]:
            return {"ok": True, "spoken": f"Limpeza {kw.get('action')} concluida."}

        def render_full_mix(self, _proj: ProjectModel, export_filename: str = "historia_masterizada.wav") -> tuple[Any, int, Dict[str, Any]]:
            if self.fail_mp3 and export_filename.endswith(".mp3"):
                raise RuntimeError("Codec MP3 ausente")
            return None, 44100, {"exported_path": str(tmp_path / export_filename), "status_spoken": "Exportado."}

    def _resolve_context(proj: ProjectModel) -> tuple[Any, Any, Any]:
        if not proj.acts or not proj.acts[0].scenes:
            return None, None, None
        sc = proj.acts[0].scenes[0]
        ln = next((l for l in sc.lines if l.id == proj.selected_line_id), sc.lines[0] if sc.lines else None)
        w = next((tk for tk in (ln.words if ln else []) if tk.id == proj.selected_word_id), ln.words[0] if (ln and ln.words) else None)
        return sc, ln, w

    librarian = SimpleNamespace(
        resolve_sfx_reference=lambda _q: sfx_item,
        search=lambda _q, limit=1: ([sfx_item] if sfx_item else [])[:limit],
    )
    telemetry = SimpleNamespace(
        set_enabled=lambda en, reason="": {"enabled": en, "reason": reason},
        flag_user_bug=lambda **_kw: SimpleNamespace(event_id="bug-99"),
        record_event=lambda _payload: None,
    )
    return SimpleNamespace(
        audio_engine=_FakeEngine(),
        sfx_librarian=librarian,
        telemetry=telemetry,
        app_state=app_state,
        _resolve_context=_resolve_context,
    )


def test_commands_cut_eq_sfx_cleanup_and_ambience_music(tmp_path: Path) -> None:
    from backend.services.commands.ambience_music_commands import handle_ambience_music_command
    from backend.services.commands.cut_eq_commands import handle_cut_eq_command
    from backend.services.commands.sfx_cleanup_commands import handle_sfx_cleanup_command

    proj = _build_command_test_project()
    sfx_item = {"name": "Trovao", "file_path": "trovao.wav", "sync_point_ms": 120}
    parser = _build_stub_parser(tmp_path, proj, sfx_item=sfx_item)

    r_cut = handle_cut_eq_command(parser, "cortar 300ms", "cortar 300ms", proj)
    assert r_cut is not None and r_cut["action"] == "RIPPLE_CUT"
    assert proj.selection_start_ms == 600 and proj.selection_end_ms == 900

    r_eq_hp = handle_cut_eq_command(parser, "eq voz cortar 100hz 4db", "eq voz cortar 100hz 4db", proj)
    assert r_eq_hp is not None and "High-Pass" in r_eq_hp["spoken"]
    r_eq_boost = handle_cut_eq_command(parser, "eq musica 3khz 3db", "eq musica 3khz 3db", proj)
    assert r_eq_boost is not None and r_eq_boost["layer"] == StemLayer.MUSIC.value and r_eq_boost["gain_db"] == 3.0
    assert handle_cut_eq_command(parser, "outro", "outro", proj) is None

    r_sfx_pre = handle_sfx_cleanup_command(parser, "sfx trovao -1.5s pan -0.8 -> 0.8", "sfx trovao -1.5s pan -0.8 -> 0.8", proj)
    assert r_sfx_pre is not None and r_sfx_pre["ok"] is True and r_sfx_pre["offset_ms"] == -1500
    assert r_sfx_pre["event"]["pan"] == -0.8 and r_sfx_pre["event"]["pan_end"] == 0.8
    r_sfx_post = handle_sfx_cleanup_command(parser, "sfx trovao +1s", "sfx trovao +1s", proj)
    assert r_sfx_post is not None and r_sfx_post["offset_ms"] == 1000
    r_sfx_zero = handle_sfx_cleanup_command(parser, "efeito trovao", "efeito trovao", proj)
    assert r_sfx_zero is not None and r_sfx_zero["offset_ms"] == 0

    parser_empty_lib = _build_stub_parser(tmp_path, proj, sfx_item=None)
    assert handle_sfx_cleanup_command(parser_empty_lib, "sfx nada", "sfx nada", proj)["ok"] is False

    assert handle_sfx_cleanup_command(parser, "atenuar respiracoes 10db", "atenuar respiracoes 10db", proj)["action"] == "BATCH_CLEANUP"
    assert handle_sfx_cleanup_command(parser, "cortar silencio 350ms", "cortar silencio 350ms", proj)["action"] == "BATCH_CLEANUP"

    r_amb = handle_ambience_music_command(parser, "ambiente chuva -18db -2s", "ambiente chuva -18db -2s", proj)
    assert r_amb is not None and r_amb["action"] == "AMBIENCE_SET" and r_amb["gain_db"] == -18.0
    r_amb_ov = handle_ambience_music_command(parser, "ambiente chuva sobrepor", "ambiente chuva sobrepor", proj)
    assert r_amb_ov is not None and r_amb_ov["entry_mode"] == "OVERLAP"
    r_mus = handle_ambience_music_command(parser, "musica suspense 12db -3s", "musica suspense 12db -3s", proj)
    assert r_mus is not None and r_mus["action"] == "MUSIC_SET" and r_mus["ducking_db"] == -12.0


def test_commands_discovery_volume_spatial_project_and_studio_pro(tmp_path: Path) -> None:
    from backend.models.project import SpatialPreset
    from backend.services.commands.discovery_telemetry_commands import handle_discovery_telemetry_command
    from backend.services.commands.project_backup_commands import handle_project_backup_command
    from backend.services.commands.spatial_mix_commands import _resolve_spatial_presets, handle_spatial_mix_command
    from backend.services.commands.studio_pro_scene_commands import handle_studio_pro_scene_command
    from backend.services.commands.volume_commands import handle_volume_command

    proj = _build_command_test_project()
    ps_stub = SimpleNamespace(
        get_autosave_status=lambda _p, active_panel="": {"mode": "INTERVAL_30S", "spoken": "Autosave 30s."},
        update_autosave_config=lambda _p, mode="CYCLE", direction=0, active_panel="": {"mode": mode, "spoken": "Ok."},
        list_backups=lambda _p: [{"backup_id": "bkp-1", "scene_count": 1, "line_count": 2}],
    )
    app_state = SimpleNamespace(
        project=proj,
        project_service=ps_stub,
        undo_stack=[],
        redo_stack=[],
        auto_save=lambda: None,
        create_new_project=lambda title: (proj, tmp_path / "novo.json", f"Criado {title}"),
        save_project=lambda _t: (tmp_path / "salvo.json", "Salvo"),
        list_projects=lambda: [{"id": "p1", "title": "Taverna"}],
        open_project=lambda target: (proj, tmp_path / f"{target}.json", f"Aberto {target}"),
        restore_backup=lambda **_kw: (proj, tmp_path / "rest.json", "Restaurado"),
    )
    parser = _build_stub_parser(tmp_path, proj, app_state=app_state)

    assert handle_discovery_telemetry_command(parser, "emocao triste", "emocao triste", proj)["action"] == "ELEVENLABS_EMOTION_REMOVED"
    assert handle_discovery_telemetry_command(parser, "ajuda", "ajuda", proj)["action"] == "HELP"
    assert handle_discovery_telemetry_command(parser, "versao", "versao", proj)["action"] == "APP_VERSION"
    assert handle_discovery_telemetry_command(parser, "manual mixer", "manual mixer", proj)["action"] == "OPEN_USER_MANUAL"
    assert handle_discovery_telemetry_command(parser, "comentario", "comentario", proj)["action"] == "LINE_COMMENT_READ"
    assert handle_discovery_telemetry_command(parser, "telemetria ligar", "telemetria ligar", proj)["action"] == "TELEMETRY_ON"
    assert handle_discovery_telemetry_command(parser, "telemetria desligar", "telemetria desligar", proj)["action"] == "TELEMETRY_OFF"
    assert handle_discovery_telemetry_command(parser, "marcar bug som baixo", "marcar bug som baixo", proj)["event_id"] == "bug-99"

    r_vl = handle_volume_command(parser, "volume fala +3db", "volume fala +3db", proj)
    assert r_vl is not None and r_vl["scope"] == "SINGLE_LINE" and r_vl["gain_db"] == 3.0
    r_vc = handle_volume_command(parser, "diminuir volume ana 2db", "diminuir volume ana 2db", proj)
    assert r_vc is not None and r_vc["scope"] == "CHARACTER" and r_vc["modified_solo_lines"] == 1 and r_vc["modified_chorus_tracks"] == 1
    assert handle_volume_command(parser, "volume inexistente +2db", "volume inexistente +2db", proj)["action"] == "VOLUME_SPEAKER_NOT_FOUND"

    assert SpatialPreset.MOVE_LEFT_TO_RIGHT in _resolve_spatial_presets("mover esquerda para direita")
    assert SpatialPreset.CAVE_ECHO in _resolve_spatial_presets("espacializar caverna telefone")
    assert _resolve_spatial_presets("mover centro") == [SpatialPreset.CENTER_CLOSE]
    assert handle_spatial_mix_command(parser, "mover esquerda para direita 3s", "mover esquerda para direita 3s", proj)["action"] == "SPATIAL_PRESET_APPLIED"
    assert handle_spatial_mix_command(parser, "mover centro", "mover centro", proj)["preset"] == SpatialPreset.CENTER_CLOSE.value
    assert handle_spatial_mix_command(parser, "ducking 15db", "ducking 15db", proj)["action"] == "DUCKING_UPDATED"
    assert handle_spatial_mix_command(parser, "normalizar 14 lufs", "normalizar 14 lufs", proj)["action"] == "NORMALIZE_LUFS"
    parser.audio_engine.fail_mp3 = True
    assert handle_spatial_mix_command(parser, "exportar mp3", "exportar mp3", proj)["format"] == "wav"

    assert handle_project_backup_command(parser, "novo projeto Conto", "novo projeto conto", proj)["action"] == "PROJECT_CREATED"
    assert handle_project_backup_command(parser, "salvar", "salvar", proj)["action"] == "PROJECT_SAVED"
    assert handle_project_backup_command(parser, "projetos", "projetos", proj)["action"] == "PROJECT_LISTED"
    assert handle_project_backup_command(parser, "abrir", "abrir", proj)["ok"] is False
    assert handle_project_backup_command(parser, "abrir Taverna", "abrir taverna", proj)["action"] == "PROJECT_OPENED"
    assert handle_project_backup_command(parser, "autosave", "autosave", proj)["action"] == "AUTOSAVE_STATUS"
    assert handle_project_backup_command(parser, "autosave 60", "autosave 60", proj)["mode"] == "INTERVAL_60S"
    assert handle_project_backup_command(parser, "autosave off", "autosave off", proj)["mode"] == "OFF"
    assert handle_project_backup_command(parser, "backups", "backups", proj)["count"] == 1
    assert handle_project_backup_command(parser, "restaurar backup", "restaurar backup", proj)["action"] == "PROJECT_BACKUP_RESTORED"

    assert handle_studio_pro_scene_command(parser, "cena renomear", "cena renomear", proj)["ok"] is False
    assert handle_studio_pro_scene_command(parser, "cena renomear A Emboscada", "cena renomear a emboscada", proj)["ok"] is True
    assert proj.acts[0].scenes[0].title == "A Emboscada"
    assert handle_studio_pro_scene_command(parser, "roomtone desligar", "roomtone desligar", proj)["ok"] is True
    assert proj.settings.auto_room_tone_enabled is False
    assert handle_studio_pro_scene_command(parser, 'ficha autor="Joao" ano=2026', 'ficha autor="joao" ano=2026', proj)["action"] == "METADATA_UPDATED"
