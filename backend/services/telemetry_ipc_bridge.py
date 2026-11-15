# Role: adapter
from __future__ import annotations

import json
import socket
import threading
import time
from typing import Any, Callable, Dict, Optional
from urllib.parse import parse_qs, urlparse
from backend.services.telemetry_models import sanitize_secrets_in_data


class TelemetryIpcBridge:
    """Ponte local híbrida (TCP JSON-Line + HTTP 1.1) na porta 8766 para controle e diagnóstico."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8766,
        command_handler: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
    ) -> None:
        self.host = host
        self.port = port
        self.command_handler = command_handler
        self._server_socket: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._lock = threading.Lock()

    def set_handler(self, handler: Callable[[Dict[str, Any]], Dict[str, Any]]) -> None:
        with self._lock:
            self.command_handler = handler

    def start(self) -> bool:
        with self._lock:
            if self._running and self._server_socket is not None:
                return True
            for _ in range(10):
                try:
                    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    srv.bind((self.host, self.port))
                    srv.listen(32)
                    srv.settimeout(0.2)
                    self._server_socket = srv
                    self._running = True
                    self._thread = threading.Thread(target=self._serve_loop, daemon=True)
                    self._thread.start()
                    return True
                except OSError:
                    try:
                        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                            probe.settimeout(0.1)
                            if probe.connect_ex((self.host, self.port)) == 0:
                                return True
                    except OSError:
                        pass
                    time.sleep(0.03)
            return False

    def stop(self) -> None:
        with self._lock:
            self._running = False
            srv = self._server_socket
            self._server_socket = None
            if srv:
                try:
                    srv.close()
                except OSError:
                    pass
            th = self._thread
            self._thread = None
        if th and th.is_alive():
            th.join(timeout=0.5)

    def _serve_loop(self) -> None:
        while self._running:
            srv = self._server_socket
            if not srv:
                break
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(3.0)
            try:
                first_chunk = conn.recv(8192)
                if not first_chunk:
                    return
                text = first_chunk.decode("utf-8", errors="replace")
                if text.startswith(("GET ", "POST ", "HEAD ", "OPTIONS ")):
                    self._handle_http_request(conn, text)
                    return
                buffer = text
                while True:
                    while "\n" in buffer:
                        line, buffer = buffer.split("\n", 1)
                        line = line.strip()
                        if not line:
                            continue
                        resp = self.dispatch_json_payload(line)
                        conn.sendall((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
                    if not self._running:
                        break
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    buffer += chunk.decode("utf-8", errors="replace")
            except (socket.timeout, OSError):
                return

    def _handle_http_request(self, conn: socket.socket, raw_req: str) -> None:
        while "\r\n\r\n" not in raw_req:
            more = conn.recv(4096)
            if not more:
                break
            raw_req += more.decode("utf-8", errors="replace")
        head, _, body = raw_req.partition("\r\n\r\n")
        lines = head.splitlines()
        req_line = lines[0] if lines else "GET /health HTTP/1.1"
        parts = req_line.split()
        method = parts[0].upper() if parts else "GET"
        raw_target = parts[1] if len(parts) > 1 else "/health"
        content_len = 0
        for h_line in lines[1:]:
            if h_line.lower().startswith("content-length:"):
                try:
                    content_len = int(h_line.split(":", 1)[1].strip())
                except ValueError:
                    content_len = 0
        body_bytes = body.encode("utf-8")
        while len(body_bytes) < content_len:
            chunk = conn.recv(4096)
            if not chunk:
                break
            body_bytes += chunk
        parsed = urlparse(raw_target)
        qs = parse_qs(parsed.query)
        json_body: Dict[str, Any] = {}
        if body_bytes:
            try:
                json_body = json.loads(body_bytes.decode("utf-8", errors="replace"))
            except Exception:
                json_body = {}
        payload = self._route_http_to_command(method, parsed.path, qs, json_body)
        status_code = 200 if payload.get("_http_status", 200) == 200 else int(payload.pop("_http_status", 200))
        payload.pop("_http_status", None)
        resp_body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        http_resp = (
            f"HTTP/1.1 {status_code} OK\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            f"Content-Length: {len(resp_body)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("utf-8") + resp_body
        conn.sendall(http_resp)

    def _route_http_to_command(self, method: str, path: str, qs: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
        if path == "/health":
            return {"status": "ok", "service": "echosphere-agent-diagnostic", "port": self.port}
        if path == "/agent/diagnostic/summary":
            return self.dispatch_command({"action": "http_summary"})
        if path == "/agent/diagnostic/timeline":
            last_n = int((qs.get("last_n") or ["100"])[0])
            cat = (qs.get("category") or [None])[0]
            return self.dispatch_command({"action": "http_timeline", "last_n": last_n, "category": cat})
        if path == "/agent/diagnostic/snapshot":
            return self.dispatch_command({"action": "http_snapshot"})
        if path == "/agent/diagnostic/simulate" and method == "POST":
            return self.dispatch_command({"action": "http_simulate", "steps": body.get("steps", []), "scenario_name": body.get("scenario_name", "Simulação de Diagnóstico")})
        if path == "/agent/diagnostic/clear" and method == "POST":
            return self.dispatch_command({"action": "http_clear"})
        return {"status": "error", "error": f"Rota desconhecida: {path}", "_http_status": 404}

    def dispatch_json_payload(self, raw_line: str) -> Dict[str, Any]:
        try:
            req = json.loads(raw_line)
        except json.JSONDecodeError as err:
            return {"ok": False, "status": "error", "error": f"JSON inválido: {str(err)}"}
        return self.dispatch_command(req)

    def dispatch_command(self, req: Dict[str, Any]) -> Dict[str, Any]:
        action = str(req.get("action") or req.get("command") or "").lower()
        if action == "ping":
            return {"ok": True, "status": "ok", "action": "ping", "pong": True, "timestamp_ms": int(time.time() * 1000)}
        handler = self.command_handler
        if not handler:
            return {"ok": False, "status": "error", "error": "Nenhum despachante registrado na ponte"}
        result_holder: Dict[str, Any] = {}
        done_evt = threading.Event()

        def _runner() -> None:
            try:
                result_holder["res"] = handler(req)
            except Exception as ex:
                result_holder["res"] = {"ok": False, "status": "error", "error": str(ex)}
            finally:
                done_evt.set()

        wx_app = self._get_active_wx_app()
        if wx_app is not None and getattr(wx_app, "IsMainLoopRunning", lambda: False)():
            try:
                import wx
                wx.CallAfter(_runner)
                done_evt.wait(timeout=5.0)
                return sanitize_secrets_in_data(result_holder.get("res", {"ok": False, "status": "timeout"}))
            except Exception:
                _runner()
                return sanitize_secrets_in_data(result_holder.get("res", {}))
        _runner()
        return sanitize_secrets_in_data(result_holder.get("res", {}))

    def _get_active_wx_app(self) -> Any:
        try:
            import wx
            return wx.GetApp()
        except Exception:
            return None

    def send_client_request(self, payload: Dict[str, Any], timeout: float = 3.0) -> Dict[str, Any]:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
                client.settimeout(timeout)
                client.connect((self.host, self.port))
                client.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
                buffer = ""
                while "\n" not in buffer:
                    chunk = client.recv(4096)
                    if not chunk:
                        break
                    buffer += chunk.decode("utf-8", errors="replace")
                return json.loads(buffer.strip()) if buffer else {"ok": False, "error": "Resposta vazia"}
        except Exception as ex:
            return {"ok": False, "error": str(ex)}
