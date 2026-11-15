# Role: controller
from __future__ import annotations

import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

_ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

from backend.services.telemetry_models import build_mcp_envelope, sanitize_secrets_in_data
from mcp.telemetry_server.sqlite_repository import TelemetrySqliteRepository
from mcp.telemetry_server.engine_bridge import StudioEngineBridge
from mcp.telemetry_server.diagnostics_policy import (
    evaluate_accessibility_tts,
    evaluate_acoustic_and_vault,
    evaluate_perf_profile,
    get_diagnostics_catalog,
)
from mcp.telemetry_server.mcp_catalog import (
    PROMPTS_DEFINITIONS,
    RESOURCES_DEFINITIONS,
    TOOLS_DEFINITIONS,
)


class TelemetryMcpServer:
    """Controlador MCP JSON-RPC 2.0 via stdio para telemetria, diagnóstico e controle do estúdio."""

    def __init__(self, base_dir: Optional[Path] = None) -> None:
        self.base_dir = Path(base_dir or _ROOT_DIR)
        self.repo = TelemetrySqliteRepository(self.base_dir)
        self.bridge = StudioEngineBridge(self.base_dir)

    def dispatch(self, req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        method = req.get("method")
        msg_id = req.get("id")
        params = req.get("params") or {}

        if method == "initialize":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}, "resources": {}, "prompts": {}}, "serverInfo": {"name": "echosphere-telemetry", "version": "1.0.0"}}}
        if method == "notifications/initialized":
            return None
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS_DEFINITIONS}}
        if method == "resources/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"resources": RESOURCES_DEFINITIONS}}
        if method == "prompts/list":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {"prompts": PROMPTS_DEFINITIONS}}
        if method == "prompts/get":
            return self._handle_prompt_get(msg_id, params)
        if method == "resources/read":
            return self._handle_resource_read(msg_id, params)
        if method == "tools/call":
            return self._handle_tool_call(msg_id, params)
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Método não encontrado: {method}"}}

    def _handle_tool_call(self, msg_id: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        name = params.get("name", "")
        args = params.get("arguments") or {}
        sid = args.get("session_id") or self.repo.get_latest_session_id()
        t_id = args.get("trace_id") or str(uuid.uuid4())[:8]
        start_ts = time.time()
        ok, summary, data, diags = True, "", {}, []

        if name == "list_sessions":
            data = {"sessions": self.repo.list_sessions(limit=args.get("limit", 20), only_bugs=args.get("only_bugs", False))}
            summary = f"Listadas {len(data['sessions'])} sessões de telemetria."
        elif name == "get_trace_timeline":
            data = {"timeline": self.repo.get_trace_timeline(session_id=sid, trace_id=args.get("trace_id"), limit=args.get("limit", 100))}
            summary = f"Timeline reconstruída com {len(data['timeline'])} eventos."
        elif name == "query_events":
            data = {"events": self.repo.query_events(session_id=sid, category=args.get("category"), source=args.get("source"), context=args.get("context"), text_query=args.get("text_query"), limit=args.get("limit", 100))}
            summary = f"Consulta retornou {len(data['events'])} eventos."
        elif name == "audit_accessibility_tts":
            evts = self.repo.query_events(session_id=sid, limit=args.get("limit", 100))
            data = evaluate_accessibility_tts(evts)
            diags = data.get("violations", [])
            summary = f"Auditoria de Acessibilidade: {data.get('total_violations', 0)} violações."
        elif name == "audit_acoustic_packs":
            evts = self.repo.query_events(session_id=sid, limit=100)
            insp = self.repo.inspect_project_and_saves_readonly()
            p_state = self.bridge.inspect_cartridge_state()
            data = evaluate_acoustic_and_vault(evts, insp.get("vault_status", {}), project_state=p_state)
            diags = data.get("violations", [])
            summary = f"Auditoria Acústica: {data.get('total_violations', 0)} violações."
        elif name == "reconstruct_bug_marker":
            data = self.repo.reconstruct_bug_marker(session_id=sid, marker_id=args.get("marker_id"))
            summary = f"Reconstrução de bug: {'encontrado' if data.get('found') else 'não encontrado'}."
        elif name == "get_perf_lod_profile":
            samples = self.repo.get_perf_samples(session_id=sid, limit=args.get("limit", 100))
            evts = self.repo.query_events(session_id=sid, limit=100)
            data = evaluate_perf_profile(evts, samples)
            summary = f"Perfil de Performance: {data.get('total_violations', 0)} anomalias."
        elif name == "inspect_cartridge_state":
            data = self.bridge.inspect_cartridge_state()
            summary = "Estado do cartucho/projeto inspecionado."
        elif name == "inspect_save_state":
            data = self.repo.inspect_project_and_saves_readonly()
            summary = "Projetos e cofre inspecionados em modo somente-leitura."
        elif name == "inject_input_and_await_trace":
            data = self.bridge.inject_input_and_await_trace(key=args.get("key", ""), panel=args.get("panel", "SCRIPT"), trace_id=t_id)
            summary = f"Tecla '{args.get('key')}' injetada."
        elif name == "execute_olc_command":
            data = self.bridge.execute_olc_command(command_text=args.get("command_text", ""), trace_id=t_id)
            summary = f"Comando '{args.get('command_text')}' executado."
        elif name == "manage_engine_process":
            data = self.bridge.manage_engine_process(op=args.get("operation", "status"))
            summary = f"Processo do estúdio: {'ativo' if data.get('is_alive') else 'offline'}."
        else:
            ok, summary, data = False, f"Ferramenta desconhecida: {name}", {}

        lat_ms = (time.time() - start_ts) * 1000.0
        env = build_mcp_envelope(ok=ok, session_id=sid, trace_id=t_id, summary=summary, data=data, diagnostics=diags)
        audit_sid = str(sid or "").strip() or self.repo.get_latest_session_id() or "mcp-audit"
        self.repo.record_mcp_audit(session_id=audit_sid, trace_id=t_id, tool_name=name, request_data=args, response_data=env, latency_ms=lat_ms, status="OK" if ok else "ERROR")
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"content": [{"type": "text", "text": json.dumps(env, ensure_ascii=False)}], "structuredContent": env}}

    def _handle_resource_read(self, msg_id: Any, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        direct_call = params is None and isinstance(msg_id, str)
        uri = str(msg_id if direct_call else (params or {}).get("uri") or "")
        sid = self.repo.get_latest_session_id()
        data: Dict[str, Any] = {}
        if uri.endswith("/summary"):
            data = {"latest_session_id": sid, "sessions_count": len(self.repo.list_sessions(limit=50))}
        elif uri.endswith("/anomalies"):
            evts = self.repo.query_events(session_id=sid, category="ANOMALY", limit=50)
            data = {"session_id": sid, "anomalies": evts}
        elif uri.endswith("/bug_markers"):
            data = {"session_id": sid, "markers": self.repo.list_bug_snapshots(session_id=sid, limit=20)}
        elif uri.endswith("/project_state"):
            data = self.bridge.inspect_cartridge_state()
        elif uri.endswith("/diagnostics_catalog"):
            data = {"catalog": get_diagnostics_catalog()}
        else:
            if direct_call:
                return {"error": f"Resource não encontrado: {uri}"}
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": f"Resource não encontrado: {uri}"}}
        if direct_call:
            return sanitize_secrets_in_data(data)
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"contents": [{"uri": uri, "mimeType": "application/json", "text": json.dumps(sanitize_secrets_in_data(data), ensure_ascii=False)}]}}

    def _handle_prompt_get(self, msg_id: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        p_name = str(params.get("name") or "")
        guides = {
            "investigate_f12_bug": "Reconstrua o contexto do marcador F12 usando reconstruct_bug_marker e analise os 15 eventos causais.",
            "audit_nvda_silent_commands": "Verifique a regra de silêncio cirúrgico (Regra 2) com audit_accessibility_tts garantindo ausência de fala.",
            "diagnose_timeline_ripple_drift": "Audite deriva de cursor e alinhamento multi-pista via audit_acoustic_packs e query_events.",
            "full_studio_health_check": "Execute auditoria completa unindo inspect_save_state, get_perf_lod_profile e audit_accessibility_tts.",
        }
        guide = guides.get(p_name, f"Executar análise diagnóstica guiada para {p_name}.")
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"description": guide, "messages": [{"role": "user", "content": {"type": "text", "text": guide}}]}}

    def run_stdio(self) -> None:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
                resp = self.dispatch(req)
                if resp is not None:
                    sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                    sys.stdout.flush()
            except Exception as ex:
                err_resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Erro de parsing ou execução: {str(ex)}"}}
                sys.stdout.write(json.dumps(err_resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()


EchosphereTelemetryMcpServer = TelemetryMcpServer


def main() -> None:
    server = TelemetryMcpServer()
    server.run_stdio()


if __name__ == "__main__":
    main()
