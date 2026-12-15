#!/usr/bin/env python3
"""P0-3 parity 记录桩上游（拆分对拍专用，独立于 e2e stub-upstream.py——不动共享资产）。
- 记录每个请求的 {method, path, body} 到 --record JSONL（body 原文，比对器归一）；
- 确定性合成响应（全部内容合成，脱敏红线）：
  GET  /v1/models                → {"data":[{"id":"stub-model-a"},{"id":"stub-model-b"}]}
  POST /v1/chat/completions      → stream=true: OpenAI chunk SSE 三块+[DONE]；
                                   否则 JSON choices 形；
  POST /v1/messages              → anthropic message 形 msg-parity-1；
  其余                            → 200 {"ok":true,"stub":"parity"}。
用法：p03-parity-stub.py --port N --record FILE.jsonl
"""
import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODELS = {"data": [{"id": "stub-model-a"}, {"id": "stub-model-b"}]}
CHAT_OK = {"id": "stub-chat-parity", "object": "chat.completion",
           "choices": [{"index": 0, "message": {"role": "assistant",
                                                "content": "parity-ok"},
                        "finish_reason": "stop"}],
           "usage": {"prompt_tokens": 3, "completion_tokens": 2,
                     "total_tokens": 5}}
MSG_OK = {"id": "msg-parity-1", "type": "message", "role": "assistant",
          "model": "stub-model-a", "content": [{"type": "text",
                                                "text": "parity-msg-ok"}],
          "stop_reason": "end_turn"}


def sse_chunks(model_id):
    """OpenAI chunk 形三块（确定性 id 序列）+[DONE]——与 stub-upstream 同构。"""
    lines = []
    for i, delta in enumerate([{"role": "assistant", "content": "parity-"},
                               {"content": "sse-ok"}, {}]):
        chunk = {"id": "stub-chunk-parity-%d" % i, "object": "chat.completion.chunk",
                 "choices": [{"index": 0, "delta": delta,
                              "finish_reason": "stop" if i == 2 else None}]}
        if i == 2:
            chunk["usage"] = {"prompt_tokens": 3, "completion_tokens": 2,
                              "total_tokens": 5}
        lines.append("data: " + json.dumps(chunk) + "\n\n")
    lines.append("data: [DONE]\n\n")
    return "".join(lines)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _record(self, body: bytes):
        with open(self.server.record_path, "a") as f:
            f.write(json.dumps({"method": self.command, "path": self.path,
                                "body": body.decode("utf-8", "replace")}) + "\n")

    def _send(self, code, obj, content_type="application/json", raw=None):
        b = raw if raw is not None else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._record(b"")
        if self.path.rstrip("/").endswith("/models") or "/v1/models" in self.path:
            self._send(200, MODELS)
        else:
            self._send(200, {"ok": True, "stub": "parity"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        self._record(body)
        if "/v1/messages" in self.path:
            self._send(200, MSG_OK)
            return
        if "/chat/completions" in self.path:
            try:
                payload = json.loads(body) if body else {}
            except ValueError:
                payload = {}
            if payload.get("stream"):
                self._send(200, None, content_type="text/event-stream",
                           raw=sse_chunks(payload.get("model", "")).encode())
            else:
                self._send(200, CHAT_OK)
            return
        self._send(200, {"ok": True, "stub": "parity"})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--record", required=True)
    args = ap.parse_args()
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    httpd.record_path = args.record
    open(args.record, "w").close()
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    print("parity-stub ready on %d" % args.port, flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
