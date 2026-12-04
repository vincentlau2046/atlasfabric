#!/usr/bin/env python3
"""e2e 桩引擎（③-2 Task 7）：确定性合成响应，全部内容合成（脱敏红线）。
用法：python3 stub-engine.py --port N --mode healthy|hang|sleepy
- healthy: /health、/v1/models 200；POST /v1/chat/completions → JSON
  content=atlasfabric-e2e-engine-ok
- hang:    永不监听（就绪超时 / Switch Guard 注入用）
- sleepy:  healthy + POST /sleep?level=2 → 200（睡眠/唤醒链路用）"""
import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

parser = argparse.ArgumentParser()
parser.add_argument("--port", type=int, required=True)
parser.add_argument("--mode", default="healthy")
args = parser.parse_args()

MODE = args.mode


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _json(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/health", "/v1/models"):
            self._json(200, {"ok": True, "models": []})
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def do_POST(self):
        if MODE == "sleepy" and self.path.startswith("/sleep"):
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path in ("/v1/chat/completions", "/v1/messages"):
            self._json(200, {"choices": [{"message": {"content": "atlasfabric-e2e-engine-ok"}}]})
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()


if MODE == "hang":
    print("stub-engine hanging (never listens)", flush=True)
    time.sleep(600)
    raise SystemExit(0)

server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
print(f"stub-engine ready on {args.port}", flush=True)
server.serve_forever()
