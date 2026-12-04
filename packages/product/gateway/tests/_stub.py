# 可编程桩上游（实施计划 Task 3 测试基建）：按 path 返回 JSON/SSE/5xx/中途断流，
# 并记录收到的请求（path + headers）供断言转发语义。全部内容合成，脱敏红线。
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class _StubHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # 静默
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0) or 0))
        self.server.received.append((self.path, {k.lower(): v for k, v in self.headers.items()}))
        mode = self.server.owner.behavior.get(self.path)  # 动态取，允许测试启动后整体替换 behavior
        if mode is None:
            self._send(404, b"application/json", [json.dumps({"error": "stub_no_route"}).encode()])
            return
        kind, payload = mode
        if kind == "json":
            status, body = payload
            self._send(status, b"application/json", [json.dumps(body).encode()])
        elif kind == "sse":
            self._send(200, b"text/event-stream", payload)
        elif kind == "midstream_abort":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(payload)
            self.wfile.flush()
            # 模拟上游崩溃：不留收尾地直接断开
            self.connection.shutdown(2)
            self.connection.close()
            self.close_connection = True

    def _send(self, status: int, ctype: bytes, chunks: list[bytes]):
        self.send_response(status)
        self.send_header("Content-Type", ctype.decode())
        self.send_header("Content-Length", str(sum(len(c) for c in chunks)))
        self.end_headers()
        for c in chunks:
            self.wfile.write(c)
        self.wfile.flush()


class StubUpstream:
    def __init__(self, behavior: dict | None = None):
        self.behavior = behavior or {}
        self.received: list = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def start(self, behavior: dict | None = None):
        if behavior is not None:
            self.behavior = behavior
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _StubHandler)
        self._server.owner = self
        self._server.received = self.received
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def stop(self):
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._thread.join(timeout=2)

    def header_of(self, path: str, name: str) -> str | None:
        for p, headers in self.received:
            if p == path:
                return headers.get(name.lower())
        return None

    def hits(self, path: str) -> int:
        return sum(1 for p, _ in self.received if p == path)
