#!/usr/bin/env python3
"""e2e 桩上游（实施计划 Task 7）：确定性合成响应，全部内容合成（脱敏红线）。
- POST /v1/chat/completions：body stream=true → SSE（OpenAI chunk 形，0.1.6）
  3 块 + usage + [DONE]；否则 JSON content=atlasfabric-e2e-ok；
- POST /v1/messages：JSON msg-e2e-1（native 直通路径用）。"""
import argparse
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


# 块4 T8：池动作表故障模式（全局开关，仅池步骤的新实例使用；
# healthy 缺省 = 既有步骤零改动）。请求计数供 e2e 断言「未改投」。
REQUEST_COUNT = {"n": 0}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    mode = "healthy"  # healthy | always-429 | always-400 | ratelimit

    # 块10 O4 S7 步 35（ratelimit 模式）：合成限流响应头（全部合成值）。
    # 两族并存验优先级与丢弃纪律：anthropic 族数值入账；x-ratelimit 同规范
    # 字段被 anthropic 族遮蔽；reset 形 anthropic 非数值丢弃、x 族数值兜底。
    RATELIMIT_HEADERS = {
        "anthropic-ratelimit-requests-limit": "50",
        "anthropic-ratelimit-requests-remaining": "49",
        "anthropic-ratelimit-requests-reset": "2026-12-11T00:00:00Z",
        "anthropic-ratelimit-tokens-limit": "30000",
        "anthropic-ratelimit-tokens-remaining": "29500",
        "x-ratelimit-limit-requests": "100",
        "x-ratelimit-remaining-requests": "98",
        "x-ratelimit-reset-requests": "60",
        "x-ratelimit-limit-tokens": "40000",
        "x-ratelimit-remaining-tokens": "39500",
    }

    def log_message(self, *args):
        pass

    def _maybe_fail(self):
        """故障模式注入：429 带 Retry-After（池同目标重试语义）；400 终止类
        （池不回落语义）。healthy 恒 False——既有步骤零改动。"""
        REQUEST_COUNT["n"] += 1
        if self.mode == "always-429":
            self._json(429, {"error": {"message": "stub rate-limited",
                                       "type": "rate_limit_error"}},
                       extra_headers={"Retry-After": "1"})
            return True
        if self.mode == "always-400":
            self._json(400, {"error": {"message": "stub bad request",
                                       "type": "invalid_request_error"}})
            return True
        return False

    def do_GET(self):
        # 块4 T8：池改投断言读请求计数（e2e 断言「未改投」）
        if self.path == "/__count":
            self._json(200, {"requests": REQUEST_COUNT["n"]})
            return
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
        if self._maybe_fail():
            return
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
                                       "prompt_tokens_details": {"cached_tokens": 3}}},
                     extra_headers=(self.RATELIMIT_HEADERS
                                    if self.mode == "ratelimit" else None))

    def _json(self, code, obj, extra_headers=None):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--mode", choices=["healthy", "always-429", "always-400",
                                       "ratelimit"],
                    default="healthy")
    args = ap.parse_args()
    Handler.mode = args.mode
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
