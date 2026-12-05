#!/usr/bin/env python3
"""e2e 桩上游（实施计划 Task 7）：确定性合成响应，全部内容合成（脱敏红线）。
- POST /v1/chat/completions：body stream=true → SSE（OpenAI chunk 形，0.1.6）
  3 块 + usage + [DONE]；否则 JSON content=atlasfabric-e2e-ok；
- POST /v1/messages：JSON msg-e2e-1（native 直通路径用）。"""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        # 云端块 e2e：discover/provider-test 探针打 /models 列表端点
        if self.path.endswith("/models"):
            b = json.dumps({"data": [{"id": "discovered-e2e-model"}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)
            return
        # 其余 GET（就绪探针 GET /）回 200 心跳——HTTP/1.1 下必须应答，否则探针挂死
        self._json(200, {"ok": True, "stub": "upstream"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n)
        try:
            payload = json.loads(body)
        except Exception:
            payload = {}
        if self.path == "/v1/messages":
            self._json(200, {"id": "msg-e2e-1",
                             "content": [{"type": "text", "text": "atlasfabric-e2e-ok"}],
                             "usage": {"input_tokens": 5, "output_tokens": 2}})
            return
        if payload.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            # 0.1.6：SSE 分支升为 OpenAI chat.completion.chunk 形（桥流式转换消费
            # choices.delta；usage 块值不变——步 17 采集断言仍成立）
            for i in range(3):
                delta = {"role": "assistant"} if i == 0 else {"content": "atlasfabric-e2e-ok"}
                self.wfile.write(("data: %s\n\n" % json.dumps({
                    "id": "chatcmpl-e2e-sse", "model": payload.get("model", "demo-model"),
                    "choices": [{"index": 0, "delta": delta, "finish_reason": None}],
                })).encode())
                self.wfile.flush()
            # 终审 Important：SSE 与非流式用量取不同值——步 17 才能证明两条采集路径各自落行
            self.wfile.write(b'data: {"usage": {"prompt_tokens": 13, "completion_tokens": 5,'
                             b' "prompt_tokens_details": {"cached_tokens": 1}}}\n\n')
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            self.close_connection = True
        else:
            self._json(200, {"id": "chatcmpl-e2e-1",
                             "choices": [{"message": {"role": "assistant", "content": "atlasfabric-e2e-ok"}}],
                             "usage": {"prompt_tokens": 11, "completion_tokens": 7,
                                       "prompt_tokens_details": {"cached_tokens": 3}}})

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    args = ap.parse_args()
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
