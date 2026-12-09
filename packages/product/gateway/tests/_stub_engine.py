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
import http.server
import json
import signal
import sys
import time

port = int(sys.argv[1])
mode = sys.argv[2]
arg = float(sys.argv[3]) if len(sys.argv) > 3 else 3.0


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
