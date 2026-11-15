# Role: adapter
from __future__ import annotations

import gc
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
import pytest

from mcp.telemetry_server.server import TelemetryMcpServer


def test_mcp_server_protocol_tools_resources_and_prompts() -> None:
    tmp_dir = tempfile.mkdtemp()
    try:
        base_dir = Path(tmp_dir)
        server = TelemetryMcpServer(base_dir)

        # 1. Inicialização
        init_res = server.dispatch({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert init_res is not None
        assert init_res["result"]["serverInfo"]["name"] == "echosphere-telemetry"

        notif_res = server.dispatch({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        assert notif_res is None

        # 2. Tools List (12 tools)
        tools_res = server.dispatch({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools = tools_res["result"]["tools"]
        assert len(tools) == 12
        tool_names = [t["name"] for t in tools]
        expected_tools = [
            "list_sessions", "get_trace_timeline", "query_events",
            "audit_accessibility_tts", "audit_acoustic_packs", "reconstruct_bug_marker",
            "get_perf_lod_profile", "inspect_cartridge_state", "inspect_save_state",
            "inject_input_and_await_trace", "execute_olc_command", "manage_engine_process",
        ]
        for exp in expected_tools:
            assert exp in tool_names, f"Ferramenta esperada {exp} não encontrada"

        # 3. Resources List (5 resources) e Read
        res_list = server.dispatch({"jsonrpc": "2.0", "id": 3, "method": "resources/list", "params": {}})
        resources = res_list["result"]["resources"]
        assert len(resources) == 5
        for r in resources:
            r_read = server.dispatch({"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": r["uri"]}})
            assert r_read is not None
            assert "contents" in r_read["result"]
            assert len(r_read["result"]["contents"]) >= 1

        # 4. Prompts List (4 prompts) e Get
        p_list = server.dispatch({"jsonrpc": "2.0", "id": 5, "method": "prompts/list", "params": {}})
        prompts = p_list["result"]["prompts"]
        assert len(prompts) == 4
        for p in prompts:
            p_get = server.dispatch({"jsonrpc": "2.0", "id": 6, "method": "prompts/get", "params": {"name": p["name"]}})
            assert p_get is not None
            assert "messages" in p_get["result"]

        # 5. Execução de todas as 12 Tools via tools/call
        for t_name in expected_tools:
            args = {}
            if t_name == "inject_input_and_await_trace":
                args = {"key": "space"}
            elif t_name == "execute_olc_command":
                args = {"command_text": "/ajuda"}
            call_res = server.dispatch({
                "jsonrpc": "2.0",
                "id": 100,
                "method": "tools/call",
                "params": {"name": t_name, "arguments": args},
            })
            assert call_res is not None
            assert "result" in call_res
            assert "structuredContent" in call_res["result"]
            assert call_res["result"]["structuredContent"]["ok"] is True

    finally:
        gc.collect()
        shutil.rmtree(tmp_dir, ignore_errors=True)


def test_mcp_server_external_subprocess_execution() -> None:
    # Executa o servidor como subprocesso stdio a partir de um diretório temporário fora da raiz
    server_script = Path("t:/codigos/echosphere-studio/mcp/telemetry_server/server.py").resolve()
    assert server_script.exists()

    tmp_external = tempfile.mkdtemp()
    try:
        proc = subprocess.Popen(
            [sys.executable, str(server_script)],
            cwd=tmp_external,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )

        req_init = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}) + "\n"
        proc.stdin.write(req_init)
        proc.stdin.flush()

        resp_line = proc.stdout.readline()
        assert resp_line
        resp = json.loads(resp_line.strip())
        assert resp["result"]["serverInfo"]["name"] == "echosphere-telemetry"

        req_call = json.dumps({
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "manage_engine_process", "arguments": {}},
        }) + "\n"
        proc.stdin.write(req_call)
        proc.stdin.flush()

        call_line = proc.stdout.readline()
        assert call_line
        call_resp = json.loads(call_line.strip())
        assert call_resp["result"]["structuredContent"]["ok"] is True

        proc.stdin.close()
        proc.terminate()
        proc.wait(timeout=2.0)
    finally:
        gc.collect()
        shutil.rmtree(tmp_external, ignore_errors=True)


def test_plugin_registered_exclusively_in_workspace() -> None:
    # 1. Valida existência dos manifestos locais no projeto
    workspace_plugin_dir = Path("t:/codigos/echosphere-studio/.agents/plugins/echosphere-telemetry")
    plugin_json = workspace_plugin_dir / "plugin.json"
    mcp_config = workspace_plugin_dir / "mcp_config.json"
    readme = workspace_plugin_dir / "README.md"
    logo = workspace_plugin_dir / "assets" / "logo.svg"

    assert plugin_json.exists(), "plugin.json deve existir no diretório local do projeto"
    assert mcp_config.exists(), "mcp_config.json deve existir no diretório local do projeto"
    assert readme.exists(), "README.md deve existir no diretório local do projeto"
    assert logo.exists(), "logo.svg deve existir no diretório local do projeto"

    # 2. Garante que NÃO existe instalação externa no perfil do usuário
    user_plugin_dir = Path(os.path.expanduser("~/.gemini/config/plugins/echosphere-telemetry"))
    assert not user_plugin_dir.exists(), "Plugin não deve estar presente no diretório global do usuário"
