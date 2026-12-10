# 受控 stub 引擎（测试专用）：stdlib http.server，按 argv 控制行为。
# 用法：python _stub_engine.py <port> <mode> [arg]
#   healthy  — /health 与 /v1/models 返回 200
#   die      — 立即退出（spawn 即死场景）
#   hang     — 永不监听（就绪超时场景）
#   stubborn — 监听并忽略 SIGTERM（须 SIGKILL 才退，验证 grace 兜底）
#   sleepy   — healthy + POST /sleep?level=2 返回 200（睡眠 hook 场景）
#   slowbind — 1.5s 后才 bind（start 就绪窗内并发读路径的竞态复现场景）
#   unhealthy — 立即监听但 /health、/v1/models 恒 503（A-ENG2 就绪门：
#               「端口已监听、HTTP 永不就绪」形态；既有 mode 语义不动）
#   custom-health — 仅 /custom/health 返回 200，/health 与 /v1/models 恒 503
#               （A-ENG5 health_url 覆盖：健康端点非通用端点集的引擎形态；
#               既有 mode 语义不动）
#   redirect-health — /health 302 → /ok-health(200)、/v1/models 503
#               （A-ENG5 安全评审 M2①：健康探针不跟随重定向）
#   slow-health — /health 延迟 arg 秒后 503、/v1/models 延迟 arg 秒后 200
#               （A-ENG5 安全评审 M2③：双端点慢响应，探测预算钳制——
#               arg 为延迟秒数，缺省 3）
#   anthropic — /v1/messages 按请求 stream 旗标返回 Anthropic 信封
#               （非流式 JSON / SSE 事件流），供反向桥（0.1.19 S1）接线
#               测试；GET 面与 healthy 同形。请求带非空 tools 时返回 tool_use
#               形（非流式 tool_use 块 / SSE tool_use 块事件序，0.1.19 S3
#               官方 SDK 门禁用），工具名取请求 tools[0].name。fixture 全
#               脱敏（桩名/桩数）。
import http.server
import json
import signal
import sys
import time

port = int(sys.argv[1])
mode = sys.argv[2]
arg = float(sys.argv[3]) if len(sys.argv) > 3 else 3.0

_ANTHROPIC_MSG = {
    "id": "msg_rev1", "type": "message", "role": "assistant",
    "model": "stub-anth-model",
    "content": [{"type": "text", "text": "reverse-ok"}],
    "stop_reason": "end_turn", "stop_sequence": None,
    "usage": {"input_tokens": 4, "cache_read_input_tokens": 3,
              "cache_creation_input_tokens": 1, "output_tokens": 2},
}


def _first_tool_name(req) -> str | None:
    """请求首工具名（无 tools / 形态不合法 → None，回落文本信封）。"""
    tools = req.get("tools") if isinstance(req, dict) else None
    if isinstance(tools, list) and tools and isinstance(tools[0], dict) \
            and isinstance(tools[0].get("name"), str) and tools[0]["name"]:
        return tools[0]["name"]
    return None


def _anth_tool_msg(tool_name: str) -> dict:
    """tools 在场 → 单 tool_use 块信封（名字取请求首工具，桩参数固定）。"""
    return {
        "id": "msg_revtool", "type": "message", "role": "assistant",
        "model": "stub-anth-model",
        "content": [{"type": "tool_use", "id": "toolu_stub1",
                     "name": tool_name, "input": {"city": "x"}}],
        "stop_reason": "tool_use", "stop_sequence": None,
        "usage": {"input_tokens": 4, "cache_read_input_tokens": 3,
                  "cache_creation_input_tokens": 1, "output_tokens": 2},
    }


def _anth_tool_sse_frames(tool_name: str) -> bytes:
    """tool_use 块 SSE 事件序（S3 SDK 门禁：流式 tool_calls 转换面）。"""
    def frame(obj):
        return ("event: %s\ndata: %s\n\n"
                % (obj.get("type", "message"),
                   json.dumps(obj, ensure_ascii=False))).encode()
    return b"".join([
        frame({"type": "message_start",
               "message": {"id": "msg_revssetool", "type": "message",
                           "role": "assistant", "model": "stub-anth-model",
                           "content": [],
                           "usage": {"input_tokens": 4,
                                     "cache_read_input_tokens": 3,
                                     "output_tokens": 0}}}),
        frame({"type": "content_block_start", "index": 0,
               "content_block": {"type": "tool_use", "id": "toolu_stub1",
                                 "name": tool_name, "input": {}}}),
        frame({"type": "content_block_delta", "index": 0,
               "delta": {"type": "input_json_delta",
                         "partial_json": '{"city": "x"}'}}),
        frame({"type": "content_block_stop", "index": 0}),
        frame({"type": "message_delta",
               "delta": {"stop_reason": "tool_use", "stop_sequence": None},
               "usage": {"output_tokens": 5}}),
        frame({"type": "message_stop"}),
    ])


def _anth_sse_frames() -> bytes:
    def frame(obj):
        return ("event: %s\ndata: %s\n\n"
                % (obj.get("type", "message"),
                   json.dumps(obj, ensure_ascii=False))).encode()
    return b"".join([
        frame({"type": "message_start",
               "message": {"id": "msg_revsse", "type": "message",
                           "role": "assistant", "model": "stub-anth-model",
                           "content": [],
                           "usage": {"input_tokens": 4,
                                     "cache_read_input_tokens": 3,
                                     "output_tokens": 0}}}),
        frame({"type": "content_block_start", "index": 0,
               "content_block": {"type": "text", "text": ""}}),
        frame({"type": "content_block_delta", "index": 0,
               "delta": {"type": "text_delta", "text": "流式"}}),
        frame({"type": "content_block_delta", "index": 0,
               "delta": {"type": "text_delta", "text": "成功"}}),
        frame({"type": "content_block_stop", "index": 0}),
        frame({"type": "message_delta",
               "delta": {"stop_reason": "end_turn", "stop_sequence": None},
               "usage": {"output_tokens": 5}}),
        frame({"type": "message_stop"}),
    ])


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _status(self, code: int, extra_headers: dict | None = None) -> None:
        self.send_response(code)
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if mode == "custom-health":
            self._custom_health()
            return
        if mode == "redirect-health":
            if self.path == "/health":
                self._status(302, {"Location": "/ok-health"})
            elif self.path == "/ok-health":
                self._status(200)
            else:
                self._status(503)
            return
        if mode == "slow-health":
            time.sleep(arg)
            self._status(503 if self.path == "/health" else 200)
            return
        if mode == "unhealthy" and self.path in ("/health", "/v1/models"):
            self.send_response(503)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path in ("/health", "/v1/models"):
            body = b'{"ok": true, "models": []}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

    def _custom_health(self):
        # A-ENG5：健康端点在 /custom/health——通用端点集（/health、/v1/models）
        # 恒 503，唯 spec.health_url 指向的路径 200
        if self.path == "/custom/health":
            self.send_response(200)
        else:
            self.send_response(503)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        if mode == "anthropic" and self.path == "/v1/messages":
            n = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(n) if n else b""
            try:
                req = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                req = {}
            if isinstance(req, dict) and req.get("stream"):
                payload = (_anth_tool_sse_frames(_first_tool_name(req))
                           if _first_tool_name(req) else _anth_sse_frames())
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return
            if _first_tool_name(req):
                body = json.dumps(_anth_tool_msg(_first_tool_name(req))).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            body = json.dumps(_ANTHROPIC_MSG).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if mode == "sleepy" and self.path.startswith("/sleep"):
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif self.path in ("/v1/chat/completions", "/v1/messages"):
            # 真 OpenAI chat 信封（终审 I13）：桥转换/native 直通测试都以现实形状为准
            body = json.dumps({
                "id": "chatcmpl-stub", "model": "stub-model",
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant",
                                         "content": "stub-echo"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2,
                          "total_tokens": 7},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()


if mode == "die":
    print("stub dying immediately", flush=True)
    sys.exit(3)

if mode == "hang":
    print("stub hanging (never listens)", flush=True)
    time.sleep(300)
    sys.exit(0)

if mode == "stubborn":
    signal.signal(signal.SIGTERM, signal.SIG_IGN)

if mode == "slowbind":
    print("stub slow-bind (1.5s)", flush=True)
    time.sleep(1.5)

server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
if mode == "sleepy":
    time.sleep(0.3)  # 模拟启动延迟
print(f"stub ready on {port}", flush=True)
server.serve_forever()
