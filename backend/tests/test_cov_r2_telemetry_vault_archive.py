# Role: test
"""Testes unitários de cobertura (R2) para telemetria IPC/simulador, DPAPI vault,
detecção de speaker, empacotamento .echopack e SfxLibrarianService."""

from __future__ import annotations

import base64
import ctypes
import json
import logging
import socket
import sys
import types
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import numpy as np
import pytest
import soundfile as sf

from backend.models.project import (
    Act,
    AnchoredEvent,
    DialogueLine,
    PluginInstance,
    ProjectModel,
    Scene,
    StemBusConfig,
    StemLayer,
    VoiceCastMember,
    VoiceTrack,
    WordToken,
)
from backend.services import dpapi_vault
from backend.services.echopack_archive_service import (
    export_portable_echopack,
    handle_lexicon_or_preroll_command,
    import_cast_bible_from_project,
    import_portable_echopack,
    record_pro_mutation,
    toggle_ab_comparison_impl,
)
from backend.services.sfx_librarian import SfxLibrarianService
from backend.services.speaker_detection import (
    collect_known_speakers,
    detect_speaker_prefix,
    sanitize_dialogue_text,
)
from backend.services.telemetry_ipc_bridge import TelemetryIpcBridge
from backend.services.telemetry_simulator_cmds import TelemetrySimulatorCmds
from backend.services.telemetry_simulator_keys import TelemetrySimulatorKeys


# ---------------------------------------------------------------------------
# Helpers locais de fixtures sintéticas
# ---------------------------------------------------------------------------


def _make_sample_project(project_id: str = "proj-cov-r2") -> ProjectModel:
    w1 = WordToken(id="w1", text="Olá", start_ms=0, end_ms=300)
    w2 = WordToken(id="w2", text="mundo", start_ms=300, end_ms=700)
    w3 = WordToken(id="w3", text="adeus", start_ms=1000, end_ms=1400)
    ln1 = DialogueLine(
        id="l1",
        speaker="ANA",
        speakers=["ANA"],
        text="[calm] Olá mundo",
        start_ms=0,
        end_ms=700,
        words=[w1, w2],
        gain_db=1.5,
    )
    ln2 = DialogueLine(
        id="l2",
        speaker="BRUNO",
        speakers=["BRUNO"],
        text="adeus",
        start_ms=1000,
        end_ms=1400,
        words=[w3],
    )
    ev1 = AnchoredEvent(
        id="ev1",
        name="Chuva",
        layer=StemLayer.AMBIENCE,
        anchor_word_id="w1",
        asset_path="assets/sfx/chuva.wav",
        gain_db=-3.0,
    )
    ev2 = AnchoredEvent(
        id="ev2",
        name="Vento",
        layer=StemLayer.AMBIENCE,
        anchor_word_id=None,
        asset_path="assets/sfx/vento.wav",
        gain_db=-6.0,
    )
    sc1 = Scene(id="sc1", title="Cena 1", lines=[ln1], scene_events=[ev1, ev2])
    sc2 = Scene(id="sc2", title="Cena 2", lines=[ln2], scene_events=[])
    act = Act(id="act1", title="Ato 1", scenes=[sc1, sc2])
    proj = ProjectModel(
        id=project_id,
        title="Teste R2",
        acts=[act],
        selected_scene_id="sc1",
        selected_line_id="l1",
        selected_word_id="w1",
        voice_cast={
            "ANA": VoiceCastMember(
                speaker="ANA",
                voice_id="v-ana",
                voice_name="Voz Ana",
            )
        },
        stems={
            StemLayer.VOICES: StemBusConfig(layer=StemLayer.VOICES, name="Vozes"),
            StemLayer.AMBIENCE: StemBusConfig(layer=StemLayer.AMBIENCE, name="Ambiente"),
        },
    )
    return proj


def _write_wav(path: Path, sr: int = 16000, duration_s: float = 0.08) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(sr * duration_s)
    t = np.linspace(0.0, duration_s, n, endpoint=False, dtype=np.float32)
    sig = (0.3 * np.sin(2.0 * np.pi * 440.0 * t)).astype(np.float32)
    sf.write(str(path), sig, sr)
    return path


class _FakeConn:
    """Socket sintético para exercitar leituras fragmentadas e encerramentos."""

    def __init__(self, chunks: List[bytes], raise_on_recv: Optional[Exception] = None) -> None:
        self._chunks = list(chunks)
        self._raise_on_recv = raise_on_recv
        self.sent = bytearray()
        self.timeout: Optional[float] = None
        self.closed = False

    def __enter__(self) -> "_FakeConn":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.closed = True

    def settimeout(self, t: float) -> None:
        self.timeout = t

    def recv(self, _n: int) -> bytes:
        if self._chunks:
            return self._chunks.pop(0)
        if self._raise_on_recv is not None:
            raise self._raise_on_recv
        return b""

    def sendall(self, data: bytes) -> None:
        self.sent.extend(data)


# ===========================================================================
# 1. backend/services/telemetry_ipc_bridge.py
# ===========================================================================


class TestTelemetryIpcBridgeCoverage:
    def test_is_port_listening_oserror_returns_false(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bridge = TelemetryIpcBridge(host="127.0.0.1", port=0)

        def _boom(*_a: Any, **_kw: Any) -> Any:
            raise OSError("socket falhou")

        monkeypatch.setattr(socket, "socket", _boom)
        assert bridge._is_port_listening() is False

    def test_start_retries_and_handles_close_error_and_busy_port(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bridge = TelemetryIpcBridge(host="127.0.0.1", port=49999)
        monkeypatch.setattr("backend.services.telemetry_ipc_bridge.time.sleep", lambda _s: None)

        class _FailingSock:
            def setsockopt(self, *_a: Any) -> None:
                pass

            def bind(self, *_a: Any) -> None:
                raise OSError("addr in use")

            def close(self) -> None:
                raise OSError("close failed")

        probe_calls = {"n": 0}

        def _probe_busy() -> bool:
            probe_calls["n"] += 1
            return probe_calls["n"] > 1

        monkeypatch.setattr(bridge, "_is_port_listening", _probe_busy)
        monkeypatch.setattr(socket, "socket", lambda *_a, **_kw: _FailingSock())
        assert bridge.start() is False

        monkeypatch.setattr(bridge, "_is_port_listening", lambda: False)
        assert bridge.start() is False

    def test_stop_handles_close_oserror(self) -> None:
        bridge = TelemetryIpcBridge(host="127.0.0.1", port=0)

        class _BadCloseSock:
            def close(self) -> None:
                raise OSError("close err")

        bridge._server_socket = _BadCloseSock()  # type: ignore[assignment]
        bridge._running = True
        bridge.stop()
        assert bridge._running is False
        assert bridge._server_socket is None

    def test_handle_client_json_multiline_empty_line_stop_and_timeout(self) -> None:
        bridge = TelemetryIpcBridge(host="127.0.0.1", port=0)
        bridge._running = True
        bridge.set_handler(lambda req: {"ok": True, "echo": req.get("v")})

        conn = _FakeConn(
            [b"\n{\"action\": \"ping\"}\n{\"action\": \"x\", ", b"\"v\": 7}\n"],
            raise_on_recv=socket.timeout("timed out"),
        )
        bridge._handle_client(conn)  # type: ignore[arg-type]
        lines = [ln for ln in conn.sent.decode("utf-8").splitlines() if ln.strip()]
        assert len(lines) == 2
        assert json.loads(lines[0])["pong"] is True
        assert json.loads(lines[1])["echo"] == 7

        bridge._running = False
        conn2 = _FakeConn([b"{\"action\": \"ping\"}\n", b"{\"action\": \"ping\"}\n"])
        bridge._handle_client(conn2)  # type: ignore[arg-type]
        assert len(conn2.sent.decode("utf-8").splitlines()) == 1

    def test_handle_http_request_fragmented_headers_bad_content_length_and_bad_json(self) -> None:
        bridge = TelemetryIpcBridge(host="127.0.0.1", port=8766)
        bridge.set_handler(lambda req: {"ok": True, "received": req})

        conn1 = _FakeConn([b"Content-Length: nao_numero\r\n\r\n"])
        bridge._handle_http_request(conn1, b"GET /health HTTP/1.1\r\n")  # type: ignore[arg-type]
        resp1 = conn1.sent.decode("utf-8")
        assert "HTTP/1.1 200 OK" in resp1
        assert "echosphere-agent-diagnostic" in resp1

        conn2 = _FakeConn([b""])
        bridge._handle_http_request(conn2, b"GET /health HTTP/1.1\r\n")  # type: ignore[arg-type]
        assert "HTTP/1.1 200 OK" in conn2.sent.decode("utf-8")

        conn3 = _FakeConn([b"{invalido", b""])
        bridge._handle_http_request(
            conn3,
            b"POST /agent/diagnostic/simulate HTTP/1.1\r\nContent-Length: 50\r\n\r\n",
        )  # type: ignore[arg-type]
        resp3 = conn3.sent.decode("utf-8")
        assert "HTTP/1.1 200 OK" in resp3
        assert '"action": "http_simulate"' in resp3

    def test_dispatch_command_with_wx_mainloop_and_fallback_and_importerror(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        bridge = TelemetryIpcBridge(host="127.0.0.1", port=0)
        bridge.set_handler(lambda req: {"ok": True, "cmd": req.get("action")})

        fake_wx = types.ModuleType("wx")
        fake_app = SimpleNamespace(IsMainLoopRunning=lambda: True)
        fake_wx.GetApp = lambda: fake_app  # type: ignore[attr-defined]
        fake_wx.CallAfter = lambda fn: fn()  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "wx", fake_wx)

        assert bridge._get_active_wx_app() is fake_app
        res_ok = bridge.dispatch_command({"action": "status"})
        assert res_ok == {"ok": True, "cmd": "status"}

        def _fail_call_after(_fn: Any) -> None:
            raise RuntimeError("wx loop indisponível")

        fake_wx.CallAfter = _fail_call_after  # type: ignore[attr-defined]
        res_fb = bridge.dispatch_command({"action": "fallback"})
        assert res_fb == {"ok": True, "cmd": "fallback"}

        orig_import = __import__

        def _fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
            if name == "wx":
                raise ImportError("no wx")
            return orig_import(name, *args, **kwargs)

        monkeypatch.delitem(sys.modules, "wx", raising=False)
        monkeypatch.setattr("builtins.__import__", _fake_import)
        assert bridge._get_active_wx_app() is None

    def test_send_client_request_empty_response_on_eof(self, monkeypatch: pytest.MonkeyPatch) -> None:
        bridge = TelemetryIpcBridge(host="127.0.0.1", port=8766)

        class _EofClient:
            def __enter__(self) -> "_EofClient":
                return self

            def __exit__(self, *_a: Any) -> None:
                pass

            def settimeout(self, _t: float) -> None:
                pass

            def connect(self, _addr: Any) -> None:
                pass

            def sendall(self, _data: bytes) -> None:
                pass

            def recv(self, _n: int) -> bytes:
                return b""

        monkeypatch.setattr(socket, "socket", lambda *_a, **_kw: _EofClient())
        res = bridge.send_client_request({"action": "ping"})
        assert res == {"ok": False, "error": "Resposta vazia"}


# ===========================================================================
# 2. backend/services/telemetry_simulator_cmds.py
# ===========================================================================


class TestTelemetrySimulatorCmdsCoverage:
    def test_handle_alt_shortcuts_all_branches(self, monkeypatch: pytest.MonkeyPatch) -> None:
        proj = _make_sample_project()
        fake_engine = SimpleNamespace(
            find_line_by_id=lambda p, lid: (p.acts[0].scenes[0], p.acts[0].scenes[0].lines[0])
            if lid == "l1"
            else (None, None)
        )

        assert TelemetrySimulatorCmds.handle_alt_shortcuts(
            "space", "SCRIPT", proj, fake_engine, None, None, None, None, None
        ) == (False, "", "SCRIPT", "")

        ok, spoken, panel, focus = TelemetrySimulatorCmds.handle_alt_shortcuts(
            "alt+c", "SCRIPT", proj, fake_engine, None, None, None, None, None
        )
        assert ok is True
        assert "Gerenciador de Cenas" in spoken
        assert focus == "scene-manager-list"

        captured_vol: List[Any] = []
        import backend.main as backend_main

        def _fake_adjust_vol(req: Any) -> Dict[str, Any]:
            captured_vol.append(req)
            return {"hit_limit": True, "limit_spoken": "Limite máximo."}

        monkeypatch.setattr(backend_main, "adjust_script_volume", _fake_adjust_vol)
        ok, spoken, _, _ = TelemetrySimulatorCmds.handle_alt_shortcuts(
            "alt+shift+arrowup", "SCRIPT", proj, fake_engine, 0, 1, None, None, None
        )
        assert ok is True
        assert spoken == "Limite máximo."
        assert captured_vol[-1].selection_kind == "lines"
        assert captured_vol[-1].line_ids == ["l1", "l2"]
        assert captured_vol[-1].delta_db == 3.0

        monkeypatch.setattr(
            backend_main, "adjust_script_volume", lambda req: (captured_vol.append(req) or {"hit_limit": False})
        )
        ok, spoken, _, _ = TelemetrySimulatorCmds.handle_alt_shortcuts(
            "alt+arrowdown", "SCRIPT", proj, fake_engine, None, None, 0, 1, "l1"
        )
        assert ok is True
        assert spoken == ""
        assert captured_vol[-1].selection_kind == "words"
        assert captured_vol[-1].start_word_id == "w1"
        assert captured_vol[-1].end_word_id == "w2"
        assert captured_vol[-1].delta_db == -1.0

        captured_timing: List[Any] = []

        def _fake_adjust_timing(req: Any) -> Dict[str, Any]:
            captured_timing.append(req)
            return {"hit_limit": True, "limit_spoken": "Limite de pausa."}

        monkeypatch.setattr(backend_main, "adjust_script_timing", _fake_adjust_timing)
        ok, spoken, _, _ = TelemetrySimulatorCmds.handle_alt_shortcuts(
            "alt+shift+arrowleft", "SCRIPT", proj, fake_engine, None, None, None, None, None
        )
        assert ok is True
        assert spoken == "Limite de pausa."
        assert captured_timing[-1].delta_ms == -500

        ok, _, _, _ = TelemetrySimulatorCmds.handle_alt_shortcuts(
            "alt+arrowright", "SCRIPT", proj, fake_engine, None, None, None, None, None
        )
        assert ok is True
        assert captured_timing[-1].delta_ms == 100

    def test_handle_deletions_all_branches(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import backend.main as backend_main

        proj = _make_sample_project()
        p1 = PluginInstance(instance_id="pi1", plugin_id="eq", name="EQ")
        p2 = PluginInstance(instance_id="pi2", plugin_id="comp", name="Comp")
        proj.stems[StemLayer.VOICES].fx_chain = [p1, p2]

        removed: List[str] = []

        def _fake_remove_plugin(req: Any) -> Dict[str, Any]:
            removed.append(req.instance_id)
            return {"spoken": f"Removido {req.instance_id}"}

        monkeypatch.setattr(backend_main, "remove_plugin_from_layer", _fake_remove_plugin)

        ok, spoken, _, _ = TelemetrySimulatorCmds.handle_deletions(
            "ctrl+delete", proj, None, None, "VST_RACK", None, None
        )
        assert ok is True
        assert "2 plugins removidos" in spoken
        assert removed == ["pi2", "pi1"]

        removed.clear()
        ok, spoken, _, _ = TelemetrySimulatorCmds.handle_deletions(
            "delete", proj, None, None, "VST_RACK", None, None
        )
        assert ok is True
        assert spoken == "Removido pi1"

        undo_labels: List[str] = []
        app_state = SimpleNamespace(push_undo=lambda lbl: undo_labels.append(lbl))
        monkeypatch.setattr(
            backend_main,
            "delete_lines_from_project",
            lambda p, ids, eng: {"spoken": f"Apagadas {len(ids)} falas."},
        )
        ok, spoken, a, f = TelemetrySimulatorCmds.handle_deletions(
            "delete", proj, None, app_state, "SCRIPT", 0, 1
        )
        assert ok is True
        assert spoken == "Apagadas 2 falas."
        assert undo_labels == ["Exclusão de 2 falas"]
        assert a is None and f is None

        monkeypatch.setattr(
            backend_main,
            "remove_anchored_sfx",
            lambda req: {"spoken": f"SFX removido em {req.word_id}"},
        )
        ok, spoken, _, _ = TelemetrySimulatorCmds.handle_deletions(
            "shift+delete", proj, None, app_state, "SCRIPT", None, None
        )
        assert ok is True
        assert spoken == "SFX removido em w1"

        fake_eng = SimpleNamespace(
            delete_word_or_selection_with_ripple=lambda p: {"spoken": "Palavra cortada."}
        )
        ok, spoken, _, _ = TelemetrySimulatorCmds.handle_deletions(
            "delete", proj, fake_eng, app_state, "SCRIPT", None, None
        )
        assert ok is True
        assert spoken == "Palavra cortada."

        ok, spoken, _, _ = TelemetrySimulatorCmds.handle_deletions(
            "x", proj, fake_eng, app_state, "SCRIPT", None, None
        )
        assert ok is False and spoken == ""

    def test_handle_shift_arrows_and_inspect_line_info_edge_cases(self) -> None:
        proj = _make_sample_project()
        eng_fallback = SimpleNamespace(
            find_word_by_id=lambda p, wid: (None, None, None),
            find_line_by_id=lambda p, lid: (p.acts[0].scenes[0], p.acts[0].scenes[0].lines[0]),
        )
        ok, spoken, _, _, wa, wf, wlid = TelemetrySimulatorCmds.handle_shift_arrows(
            "shift+arrowright", eng_fallback, proj, None, None, None, None, None
        )
        assert ok is True
        assert "Olá mundo" in spoken
        assert (wa, wf, wlid) == (0, 1, "l1")

        ok, spoken, *_ = TelemetrySimulatorCmds.handle_shift_arrows(
            "shift+arrowleft", None, proj, None, None, None, None, None
        )
        assert ok is True
        assert spoken == "Seleção de palavras estendida."

        ok, spoken, *_ = TelemetrySimulatorCmds.handle_shift_arrows(
            "enter", eng_fallback, proj, None, None, None, None, None
        )
        assert ok is False and spoken == ""

        eng_none = SimpleNamespace(find_line_by_id=lambda p, lid: (None, None))
        assert TelemetrySimulatorCmds.inspect_line_info(eng_none, proj) == "Nenhuma fala selecionada."
        info = TelemetrySimulatorCmds.inspect_line_info(eng_fallback, proj)
        assert "Fala de ANA" in info and "Voz Ana" in info and "calm" in info


# ===========================================================================
# 3. backend/services/telemetry_simulator_keys.py
# ===========================================================================


class TestTelemetrySimulatorKeysCoverage:
    def test_navigation_fallbacks_and_edge_cases(self) -> None:
        proj = _make_sample_project()
        proj.selected_line_id = "inexistente"

        ok, spoken = TelemetrySimulatorKeys.handle_navigation_and_transport("arrowdown", {}, proj, None)
        assert ok is True
        assert proj.selected_line_id == "l1"
        assert "ANA" in spoken

        assert TelemetrySimulatorKeys.handle_navigation_and_transport("arrowdown", {}, None, None) == (True, "")

        proj.selected_line_id = "l1"
        assert TelemetrySimulatorKeys.handle_navigation_and_transport("arrowup", {}, proj, None) == (True, "")
        assert TelemetrySimulatorKeys.handle_navigation_and_transport("arrowup", {}, None, None) == (True, "")

        assert TelemetrySimulatorKeys.handle_navigation_and_transport("arrowright", {}, proj, None) == (True, "")

    def test_anchored_sfx_and_cycles_all_branches(self) -> None:
        proj = _make_sample_project()

        ok, spoken, focus, idx = TelemetrySimulatorKeys.handle_anchored_sfx_and_cycles(
            "tab", "voice-profile-search-input", proj, -1
        )
        assert ok is True and "Construtor de Perfil de Voz" in spoken and idx == -1

        ok, spoken, _, _ = TelemetrySimulatorKeys.handle_anchored_sfx_and_cycles(
            "tab", "vst-rack-focus-zone", proj, -1
        )
        assert ok is True and "Cadeia vazia" in spoken

        proj.stems[StemLayer.VOICES].fx_chain = [
            PluginInstance(instance_id="p1", plugin_id="eq", name="ReaEQ")
        ]
        ok, spoken, _, _ = TelemetrySimulatorKeys.handle_anchored_sfx_and_cycles(
            "tab", "panel-vst_rack-focus", proj, -1
        )
        assert ok is True and "Plugin 1 de 1: ReaEQ" in spoken

        proj.selected_scene_id = "sc2"
        ok, spoken, _, _ = TelemetrySimulatorKeys.handle_anchored_sfx_and_cycles("tab", "script-list", proj, -1)
        assert ok is True and "Nenhum efeito sonoro ancorado" in spoken

        ok, spoken, _, _ = TelemetrySimulatorKeys.handle_anchored_sfx_and_cycles("ctrl+tab", "script-list", proj, -1)
        assert ok is True and "Nenhum efeito sonoro ancorado" in spoken

        assert TelemetrySimulatorKeys.handle_anchored_sfx_and_cycles("tab", "script-list", None, -1) == (
            True, "", "script-list", -1
        )
        assert TelemetrySimulatorKeys.handle_anchored_sfx_and_cycles("ctrl+tab", "script-list", None, -1) == (
            True, "", "script-list", -1
        )

        assert TelemetrySimulatorKeys.handle_anchored_sfx_and_cycles("enter", "script-list", proj, -1) == (
            False, "", "script-list", -1
        )

    def test_undo_redo_missing_stacks_and_empty_branches(self) -> None:
        proj = _make_sample_project()
        snap = proj.model_dump()

        calls: List[str] = []
        state_no_redo = SimpleNamespace(
            project=proj,
            undo_stack=[{"label": "Edição 1", "snapshot": snap}],
            audio_engine=SimpleNamespace(invalidate_mix_cache=lambda: calls.append("inv")),
            _sync_undo_redo_to_sqlite=lambda: calls.append("sync"),
            auto_save=lambda: calls.append("save"),
        )
        ok, spoken = TelemetrySimulatorKeys.handle_undo_redo("ctrl+z", state_no_redo)
        assert ok is True and spoken == "Desfeito: Edição 1."
        assert len(state_no_redo.redo_stack) == 1
        assert calls == ["inv", "sync", "save"]

        assert TelemetrySimulatorKeys.handle_undo_redo("ctrl+z", state_no_redo) == (True, "Nada para desfazer.")

        state_no_undo = SimpleNamespace(
            project=proj,
            redo_stack=[{"label": "Edição 1", "snapshot": snap}],
            audio_engine=None,
        )
        ok, spoken = TelemetrySimulatorKeys.handle_undo_redo("ctrl+y", state_no_undo)
        assert ok is True and spoken == "Refeito: Edição 1."
        assert len(state_no_undo.undo_stack) == 1

        assert TelemetrySimulatorKeys.handle_undo_redo("ctrl+shift+z", state_no_undo) == (
            True, "Nada para refazer."
        )

        assert TelemetrySimulatorKeys.handle_undo_redo("a", state_no_undo) == (False, "")


# ===========================================================================
# 4. backend/services/dpapi_vault.py
# ===========================================================================


class TestDpapiVaultCoverage:
    def test_encrypt_decrypt_fallbacks_and_error_paths(self, monkeypatch: pytest.MonkeyPatch) -> None:
        assert dpapi_vault.dpapi_encrypt("") == ""
        assert dpapi_vault.dpapi_decrypt("") == ""
        assert dpapi_vault.dpapi_decrypt("  sk_plain_value  ") == "sk_plain_value"

        b64_tok = "b64:" + base64.b64encode(b"segredo-123").decode("ascii")
        assert dpapi_vault.dpapi_decrypt(b64_tok) == "segredo-123"
        assert dpapi_vault.dpapi_decrypt("b64:!!!nao_base64!!!") == ""

        assert dpapi_vault.dpapi_decrypt("dpapi:v1:!!!invalido!!!") == ""
        assert dpapi_vault.dpapi_decrypt("dpapi:v1:") == ""

        monkeypatch.setattr(dpapi_vault.sys, "platform", "linux")
        enc_linux = dpapi_vault.dpapi_encrypt("chave-linux")
        assert enc_linux.startswith("b64:")
        assert dpapi_vault.dpapi_decrypt(enc_linux) == "chave-linux"
        assert dpapi_vault.dpapi_decrypt("dpapi:v1:QUJD") == ""

    def test_encrypt_decrypt_win32_failure_branches(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(dpapi_vault.sys, "platform", "win32")

        class _FailFn:
            argtypes: Any = None
            restype: Any = None

            def __call__(self, *_a: Any) -> int:
                return 0

        fake_crypt32 = SimpleNamespace(
            CryptProtectData=_FailFn(),
            CryptUnprotectData=_FailFn(),
        )
        fake_kernel32 = SimpleNamespace(LocalFree=_FailFn())
        fake_windll = SimpleNamespace(crypt32=fake_crypt32, kernel32=fake_kernel32)
        monkeypatch.setattr(ctypes, "windll", fake_windll, raising=False)

        enc = dpapi_vault.dpapi_encrypt("minha-chave")
        assert enc.startswith("b64:")
        assert dpapi_vault.dpapi_decrypt(enc) == "minha-chave"
        assert dpapi_vault.dpapi_decrypt("dpapi:v1:QUJD") == ""

    def test_load_and_save_config_edge_cases(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        missing = tmp_path / "missing.json"
        assert dpapi_vault.load_api_key_from_config(missing) == ""

        corrupt = tmp_path / "corrupt.json"
        corrupt.write_text("{json invalido", encoding="utf-8")
        assert dpapi_vault.load_api_key_from_config(corrupt) == ""

        not_dict = tmp_path / "list.json"
        not_dict.write_text("[1, 2, 3]", encoding="utf-8")
        assert dpapi_vault.load_api_key_from_config(not_dict) == ""

        mixed = tmp_path / "mixed.json"
        enc = dpapi_vault.dpapi_encrypt("sk_migrated_key")
        mixed.write_text(
            json.dumps({"dpapi_encrypted_key": enc, "api_key": "sk_migrated_key"}),
            encoding="utf-8",
        )
        assert dpapi_vault.load_api_key_from_config(mixed) == "sk_migrated_key"
        rewritten = json.loads(mixed.read_text(encoding="utf-8"))
        assert "api_key" not in rewritten

        bad_path = tmp_path / "readonly.json"

        def _raise_oserror(self: Path, *_a: Any, **_kw: Any) -> int:
            raise OSError("disco cheio")

        monkeypatch.setattr(Path, "write_text", _raise_oserror)
        assert dpapi_vault.save_api_key_to_config(bad_path, "sk_fail") is None

    def test_load_api_key_from_sqlite_migrations_and_unlink_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        store: Dict[str, Any] = {}

        class _MemKv:
            def get_config(self, key: str) -> Any:
                return store.get(key)

            def set_config(self, key: str, val: Any) -> None:
                store[key] = val

        kv = _MemKv()

        enc = dpapi_vault.dpapi_encrypt("sk_db_1")
        store["elevenlabs_config"] = {"dpapi_encrypted_key": enc, "api_key": "sk_db_1"}
        assert dpapi_vault.load_api_key_from_sqlite(kv) == "sk_db_1"
        assert "api_key" not in store["elevenlabs_config"]

        store["elevenlabs_config"] = {"api_key": "sk_db_legacy"}
        assert dpapi_vault.load_api_key_from_sqlite(kv) == "sk_db_legacy"
        assert store["elevenlabs_config"]["dpapi_encrypted_key"]
        assert "api_key" not in store["elevenlabs_config"]

        store.clear()
        legacy_file = tmp_path / "legacy_el.json"
        legacy_file.write_text(json.dumps({"api_key": "sk_from_disk"}), encoding="utf-8")
        assert dpapi_vault.load_api_key_from_sqlite(kv, fallback_config_path=legacy_file) == "sk_from_disk"
        assert not legacy_file.exists()
        assert store["elevenlabs_config"]["dpapi_encrypted_key"]

        store.clear()
        legacy_file2 = tmp_path / "legacy_el2.json"
        legacy_file2.write_text(json.dumps({"api_key": "sk_from_disk_2"}), encoding="utf-8")

        def _fail_unlink(self: Path, *_a: Any, **_kw: Any) -> None:
            raise OSError("permissão negada")

        monkeypatch.setattr(Path, "unlink", _fail_unlink)
        assert dpapi_vault.load_api_key_from_sqlite(kv, fallback_config_path=legacy_file2) == "sk_from_disk_2"

        store.clear()
        assert dpapi_vault.load_api_key_from_sqlite(kv, fallback_config_path=tmp_path / "nao_existe.json") == ""


# ===========================================================================
# 5. backend/services/speaker_detection.py
# ===========================================================================


class TestSpeakerDetectionCoverage:
    def test_collect_known_speakers_none_and_detect_empty_parts(self) -> None:
        assert collect_known_speakers(None) == set()
        assert detect_speaker_prefix(", + &: olá", ["ANA"]) == (None, ", + &: olá")

    def test_sanitize_dialogue_text_all_branches(self) -> None:
        assert sanitize_dialogue_text("") == ""

        res_braces = sanitize_dialogue_text("{[whispers]}   Olá   [sighs]}  mundo", speaker=None)
        assert res_braces == "[whispers] Olá [sighs] mundo"

        res_embedded = sanitize_dialogue_text(
            "[calm] ANA: Olá! BRUNO: Tudo bem? DESCONHECIDO: Fica aqui.",
            speaker="Ana",
            known_speakers=["Bruno", "   "],
        )
        assert "ANA:" not in res_embedded
        assert "BRUNO:" not in res_embedded
        assert "DESCONHECIDO: Fica aqui." in res_embedded
        assert res_embedded == "[calm] Olá! Tudo bem? DESCONHECIDO: Fica aqui."

        res_combo = sanitize_dialogue_text(
            "Começo. ANA + BRUNO: Juntos!",
            speaker="ANA, BRUNO",
        )
        assert res_combo == "Começo. Juntos!"


# ===========================================================================
# 6. backend/services/echopack_archive_service.py
# ===========================================================================


class TestEchopackArchiveServiceCoverage:
    def test_record_pro_mutation_handles_exception(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        import backend.main as backend_main

        proj = _make_sample_project()
        bad_tel = SimpleNamespace(record_event=lambda _ev: (_ for _ in ()).throw(RuntimeError("tel boom")))
        fake_state = SimpleNamespace(project=None, telemetry=bad_tel)
        monkeypatch.setattr(backend_main, "state", fake_state)
        with caplog.at_level(logging.WARNING):
            record_pro_mutation(proj, "label", "ACT", "sum")
        assert any("tel boom" in rec.message for rec in caplog.records)

    def test_toggle_ab_comparison_mixer_stems_and_save_b(self) -> None:
        proj = _make_sample_project()
        inv_calls: List[int] = []
        eng = SimpleNamespace(invalidate_mix_cache=lambda: inv_calls.append(1))

        r1 = toggle_ab_comparison_impl(proj, eng, "MIXER", action="SAVE_B")
        assert r1["ok"] is True and r1["active_slot"] == "B"

        proj.stems[StemLayer.VOICES].gain_db = -9.0
        r2 = toggle_ab_comparison_impl(proj, eng, "MIXER", action="TOGGLE")
        assert r2["ok"] is True and r2["active_slot"] == "A"
        assert len(inv_calls) == 2

    def test_handle_lexicon_or_preroll_unknown_returns_none(self) -> None:
        proj = _make_sample_project()
        eng = SimpleNamespace(invalidate_mix_cache=lambda: None)
        assert handle_lexicon_or_preroll_command(proj, eng, "outro comando", "outro comando") is None

    def test_import_cast_bible_copies_stems_and_master_fx_chain(self) -> None:
        src = _make_sample_project("src")
        dst = _make_sample_project("dst")
        src.stems[StemLayer.AMBIENCE].gain_db = -12.0
        src.master_fx_chain = [PluginInstance(instance_id="m1", plugin_id="lim", name="Limiter")]
        src.settings.pronunciation_lexicon = {"SQL": "sequel"}

        res = import_cast_bible_from_project(dst, src)
        assert res["ok"] is True
        assert res["cast_count"] == 1
        assert res["lexicon_count"] == 1
        assert dst.stems[StemLayer.AMBIENCE].gain_db == -12.0
        assert len(dst.master_fx_chain) == 1
        assert dst.master_fx_chain[0].name == "Limiter"

    def test_export_and_import_echopack_edge_cases(self, tmp_path: Path) -> None:
        base_dir = tmp_path / "workspace"
        base_dir.mkdir()
        wav1 = _write_wav(base_dir / "assets" / "shared.wav")

        proj = _make_sample_project("proj-dup")
        ln1 = proj.acts[0].scenes[0].lines[0]
        ln1.audio_path = str(wav1)
        ln1.voice_tracks = [
            VoiceTrack(
                id="t1",
                speaker="ANA",
                audio_file_path=str(wav1),
                unaligned_audio_path=None,
            )
        ]
        proj.acts[0].scenes[1].lines[0].audio_path = None

        out_zip = tmp_path / "out.echopack"
        exp = export_portable_echopack(proj, base_dir, out_zip)
        assert exp["ok"] is True
        assert exp["media_count"] == 1

        r_missing = import_portable_echopack(tmp_path / "nao_existe.echopack", base_dir, SimpleNamespace())
        assert r_missing["ok"] is False and "não encontrado" in r_missing["spoken"]

        bad_zip = tmp_path / "sem_manifesto.echopack"
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("outro.txt", "ola")
        r_bad = import_portable_echopack(bad_zip, base_dir, SimpleNamespace())
        assert r_bad["ok"] is False and "manifesto ausente" in r_bad["spoken"]

        saved_records: List[Any] = []

        class _FakeRepo:
            def list_projects_metadata(self) -> List[Dict[str, str]]:
                return [{"id": "proj-dup"}, {"id": "proj-teste-r2"}]

            def allocate_unique_slug(self, _title: str, exclude_project_id: Optional[str] = None) -> str:
                return "teste-r2"

            def save_project(self, p: ProjectModel, slug: Optional[str] = None) -> str:
                saved_records.append((p.id, slug))
                return slug or "teste-r2"

        svc_repo = SimpleNamespace(
            project_repo=_FakeRepo(),
            current_project_path=None,
            save_last_project_pointer=lambda p, vp: saved_records.append(("ptr", p.id, vp)),
        )
        r_imp = import_portable_echopack(out_zip, base_dir, svc_repo)
        assert r_imp["ok"] is True
        assert r_imp["project"].id == "proj-teste-r2-2"

        saved_fallback: List[Any] = []
        vpath_ret = base_dir / "projects" / "fallback.echo.json"
        svc_save = SimpleNamespace(
            current_project_path="old",
            save_project=lambda p: (vpath_ret, p),
            save_last_project_pointer=lambda p, vp: saved_fallback.append((p.id, vp)),
        )
        r_fb = import_portable_echopack(out_zip, base_dir, svc_save)
        assert r_fb["ok"] is True
        assert svc_save.current_project_path == vpath_ret
        assert saved_fallback[0][1] == vpath_ret

        with pytest.raises(AttributeError):
            import_portable_echopack(out_zip, base_dir, SimpleNamespace())

        edge_zip = tmp_path / "edge.echopack"
        with zipfile.ZipFile(edge_zip, "w") as zf:
            zf.writestr("project.echo.json", json.dumps(proj.model_dump()))
            zf.writestr("media/", b"")
            zf.writestr("media/clip.wav", wav1.read_bytes())

        orig_rel = Path.relative_to

        def _raise_val_err(self: Path, *args: Any, **kwargs: Any) -> Path:
            if self.name == "clip.wav":
                raise ValueError("fora da raiz")
            return orig_rel(self, *args, **kwargs)

        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(Path, "relative_to", _raise_val_err)
            r_edge = import_portable_echopack(edge_zip, base_dir, svc_save)
            assert r_edge["ok"] is True
            assert r_edge["media_count"] == 1


# ===========================================================================
# 7. backend/services/sfx_librarian.py
# ===========================================================================


class TestSfxLibrarianCoverage:
    def test_resolve_base_dir_none_and_stat_oserror(self, tmp_path: Path) -> None:
        resolved_default = SfxLibrarianService._resolve_base_dir(None)
        assert resolved_default.is_dir()

        svc = SfxLibrarianService(base_dir=tmp_path)
        missing_wav = tmp_path / "nao_existe.wav"
        item = svc._register_metadata_only(missing_wav)
        assert item["is_analyzed"] is False
        assert item["name"] == "nao_existe"

    def test_inspect_cache_repopulate_and_custom_category(self, tmp_path: Path) -> None:
        wav = _write_wav(tmp_path / "assets" / "sfx_library" / "trovao.wav")
        svc = SfxLibrarianService(base_dir=tmp_path)

        first = svc.inspect_audio_file(wav)
        assert first["is_analyzed"] is True
        resolved = first["file_path"]

        svc._mem_items[resolved]["is_analyzed"] = False
        second = svc.inspect_audio_file(wav, category="Clima", custom_name="Trovão Forte")
        assert second["category"] == "Clima"
        assert second["name"] == "Trovão Forte"
        assert svc._mem_items[resolved]["is_analyzed"] is True

    def test_ensure_analyzed_and_get_by_id_all_branches(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wav_lib = _write_wav(tmp_path / "assets" / "sfx_library" / "passo_madeira.wav")
        wav_ext = _write_wav(tmp_path / "externo" / "porta.wav")
        svc = SfxLibrarianService(base_dir=tmp_path)

        raw_item = svc._mem_items[str(wav_lib.resolve())]
        assert raw_item["is_analyzed"] is False
        analyzed = svc.ensure_analyzed(raw_item)
        assert analyzed["is_analyzed"] is True
        assert analyzed["duration_ms"] > 0

        assert svc.get_by_id("") is None

        by_path = svc.get_by_id(str(wav_ext))
        assert by_path is not None and by_path["name"] == "porta"

        wav_new = _write_wav(tmp_path / "assets" / "sfx_library" / "sino_igreja.wav")
        by_guess = svc.get_by_id("sfx-sino_igreja", analyze_if_needed=False)
        assert by_guess is not None and by_guess["file_path"] == str(wav_new.resolve())

        assert svc.get_by_id("sfx-inexistente-xyz") is None

        wav_bad = _write_wav(tmp_path / "assets" / "sfx_library" / "quebrado.wav")
        svc._register_metadata_only(wav_bad)
        bad_id = svc._mem_items[str(wav_bad.resolve())]["id"]

        def _boom(*_a: Any, **_kw: Any) -> Dict[str, Any]:
            raise RuntimeError("falha dsp")

        monkeypatch.setattr(svc, "inspect_audio_file", _boom)
        fallback_item = svc.get_by_id(bad_id, analyze_if_needed=True)
        assert fallback_item is not None and fallback_item["is_analyzed"] is False

    def test_resolve_sfx_reference_empty_and_relative_path(self, tmp_path: Path) -> None:
        _write_wav(tmp_path / "custom" / "efeito_rel.wav")
        svc = SfxLibrarianService(base_dir=tmp_path)

        assert svc.resolve_sfx_reference("   ") is None
        found = svc.resolve_sfx_reference("custom/efeito_rel.wav")
        assert found is not None
        assert found["name"] == "efeito_rel"
        assert found["is_analyzed"] is True
