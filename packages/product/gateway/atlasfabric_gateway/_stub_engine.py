# 能力包演示桩引擎（0.1.5 P3 E1）：随产品发布，供 llm.stub-echo 包装载。
# stdlib 确定性合成响应（脱敏红线）：/healthz 心跳 + chat 回 atlasfabric-pack-ok。
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._json(200, {"ok": True, "stub": "pack-engine"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        self._json(200, {
            "id": "chatcmpl-pack-stub",
            "choices": [{"message": {"role": "assistant", "content": "atlasfabric-pack-ok"}}],
            "usage": {"prompt_tokens": 2, "completion_tokens": 3},
        })


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    args = ap.parse_args()
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
