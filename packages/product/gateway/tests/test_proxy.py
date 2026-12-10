# 双协议推理代理契约（实施计划 Task 3）：鉴权、路由、透传、SSE、异常映射。
# 全部示例内容合成（demo-model / sk-test / sk-upstream），脱敏红线。
import http.client
import json
import unittest

from atlasfabric_gateway import config, proxy

from tests._harness import GatewayFixture, seed_upstreams
from tests._stub import StubUpstream

CHAT = "/v1/chat/completions"
MESSAGES = "/v1/messages"
KEY = "sk-e2e-local-0000000000000000"


class ProxyTestBase(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        self.stub = StubUpstream()
        self.stub.start()
        config.write_keys(self.gw.root, [{"id": "k1", "key": KEY}], 0)
        seed_upstreams(self.gw.root, {
            "u1": {"base_url": self.stub.base_url, "api_key": "sk-upstream", "models": ["demo-model"]},
        })

    def tearDown(self):
        self.gw.stop()
        self.stub.stop()
        self.gw.cleanup()

    def post(self, path: str, body: dict, key: str = KEY, raw: bytes | None = None):
        conn = http.client.HTTPConnection("127.0.0.1", self.gw.port, timeout=5)
        payload = raw if raw is not None else json.dumps(body).encode()
        conn.request("POST", path, body=payload, headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {key}",
        })
        resp = conn.getresponse()
        chunks = []
        while True:
            b = resp.read(8192)
            if not b:
                break
            chunks.append(b)
        status = resp.status
        ctype = resp.getheader("Content-Type")
        conn.close()
        return status, ctype, b"".join(chunks)


class ProxyAuthAndRouteTest(ProxyTestBase):
    def test_invalid_key_401(self):
        status, _, body = self.post(CHAT, {"model": "demo-model", "messages": []}, key="sk-wrong")
        self.assertEqual(status, 401)
        self.assertEqual(json.loads(body)["error"], "invalid_api_key")
        self.assertEqual(self.stub.hits(CHAT), 0)  # 未达上游

    def test_no_route_404(self):
        status, _, body = self.post(CHAT, {"model": "other-model", "messages": []})
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(body), {"error": "no_route", "model": "other-model"})

    def test_invalid_json_400(self):
        status, _, body = self.post(CHAT, None, raw=b"{not-json")
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(body)["error"], "invalid_json")


class UpstreamUnreachablePhaseTest(unittest.TestCase):
    """A-B3 安全评审 M3（非幂等云请求重放；二轮收紧）：重试仅限「确认未发
    任何请求字节」——connect（TCP 未建立）唯一可重试。read 相位连接死亡/
    读超时 = 请求已完整送达（上游可能已执行，重放歧义）；send 中途同歧义。
    0.1.17 无 provider 幂等键/未执行保证 → 发送后一律不自动重试。"""

    def test_retryable_phase_semantics(self):
        self.assertTrue(proxy.UpstreamUnreachable(
            "connect refused", phase="connect").retryable)
        self.assertFalse(proxy.UpstreamUnreachable(
            "connection reset waiting headers",
            phase="read", timed_out=False).retryable)
        self.assertFalse(proxy.UpstreamUnreachable(
            "send interrupted", phase="send").retryable)
        self.assertFalse(proxy.UpstreamUnreachable(
            "read timeout", phase="read", timed_out=True).retryable)

    def test_phase_default_is_connect(self):
        # 旧构造形态（无 kwargs）缺省 connect——既有捕获面语义不变
        self.assertTrue(proxy.UpstreamUnreachable("boom").retryable)

    def test_forward_deadline_preconnect_enforced(self):
        # A-B3 安全评审二轮 M3：deadline 逐阻塞操作 enforce——connect 前
        # 预算已尽 → 立即 UpstreamUnreachable，不发起连接
        import time
        with self.assertRaises(proxy.UpstreamUnreachable):
            proxy.forward("http://127.0.0.1:1", "/chat/completions", b"{}", {},
                          deadline=time.monotonic() - 1)


class UpstreamResponseCloseTest(unittest.TestCase):
    """A-B3 安全评审二轮 M2：close() 同时关响应与底层连接并清引用——
    丢弃响应后在等待/下轮尝试前不留活引用（不泵已丢弃流）。
    块7 O1 S2 适配：httpx 侧 response.close() 触发 httpcore 连接归还/关闭
    （体未读尽 → 关闭；sock 断言经 network_stream 私有面）。"""

    def test_close_closes_both_and_clears_refs(self):
        import socket as _socket
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class _H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
                self.send_response(429)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        resp = proxy.forward(f"http://127.0.0.1:{srv.server_address[1]}",
                             "/chat/completions", b"{}", {})
        ns = resp._resp.extensions["network_stream"]
        sock = ns.get_extra_info("socket")
        self.assertIsNotNone(sock)
        resp.close()
        self.assertIsNone(resp._resp)   # 响应引用清空
        self.assertIsNone(resp._conn)   # 连接侧句柄引用清空
        self.assertEqual(sock.fileno(), -1)  # 底层 socket 已关（体未读尽不归还池）


class ProxyPassthroughTest(ProxyTestBase):
    def test_nonstream_openai(self):
        self.stub.behavior = {CHAT: ("json", (200, {"id": "chatcmpl-1", "choices": []}))}
        status, ctype, body = self.post(CHAT, {"model": "demo-model", "messages": []})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"id": "chatcmpl-1", "choices": []})
        self.assertTrue(ctype.startswith("application/json"))
        # 上游鉴权语义：网关以自己的上游密钥转发，客户端 key 不外泄
        self.assertEqual(self.stub.header_of(CHAT, "authorization"), "Bearer sk-upstream")

    def test_anthropic_headers(self):
        # 0.1.6 桥后 /v1/messages 默认转换（Bearer → /v1/chat/completions）；
        # anthropic 原生头契约由 anthropic_native: true 声明的 verbatim 路径钉住
        seed_upstreams(self.gw.root, {
            "u1": {"base_url": self.stub.base_url, "api_key": "sk-upstream",
                   "models": ["demo-model"], "anthropic_native": True},
        })
        self.stub.behavior = {MESSAGES: ("json", (200, {"id": "msg-1"}))}
        status, _, body = self.post(MESSAGES, {"model": "demo-model", "messages": []})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"id": "msg-1"})
        self.assertEqual(self.stub.header_of(MESSAGES, "x-api-key"), "sk-upstream")
        self.assertEqual(self.stub.header_of(MESSAGES, "anthropic-version"), "2023-06-01")

    def test_stream_passthrough_chunks(self):
        chunks = [b'data: {"x": 1}\n\n', b'data: {"x": 2}\n\n', b"data: [DONE]\n\n"]
        self.stub.behavior = {CHAT: ("sse", chunks)}
        status, ctype, body = self.post(CHAT, {"model": "demo-model", "stream": True})
        self.assertEqual(status, 200)
        self.assertEqual(ctype, "text/event-stream")
        self.assertEqual(body, b"".join(chunks))  # 字节序保真

    def test_upstream_5xx_passthrough(self):
        self.stub.behavior = {CHAT: ("json", (500, {"error": "upstream boom"}))}
        status, _, body = self.post(CHAT, {"model": "demo-model"})
        self.assertEqual(status, 500)
        self.assertEqual(json.loads(body), {"error": "upstream boom"})

    def test_upstream_unreachable_502(self):
        seed_upstreams(self.gw.root, {
            "u1": {"base_url": "http://127.0.0.1:9", "api_key": "sk-upstream", "models": ["demo-model"]},
        })
        status, _, body = self.post(CHAT, {"model": "demo-model"})
        self.assertEqual(status, 502)
        self.assertEqual(json.loads(body)["error"], "upstream_unreachable")

    def test_sse_midstream_abort(self):
        self.stub.behavior = {CHAT: ("midstream_abort", b'data: {"x": 1}\n\n')}
        status, ctype, body = self.post(CHAT, {"model": "demo-model", "stream": True})
        self.assertEqual(status, 200)
        self.assertEqual(body, b'data: {"x": 1}\n\n')  # 首块保真，随后 EOF
        # 网关仍存活
        conn = http.client.HTTPConnection("127.0.0.1", self.gw.port, timeout=3)
        conn.request("GET", "/healthz")
        self.assertEqual(conn.getresponse().status, 200)
        conn.close()


if __name__ == "__main__":
    unittest.main()


class ForwardWatchdogCancelCoverageTest(unittest.TestCase):
    """T9 收口（安全评审 12 波 #6 独立确认）：watchdog.cancel 盖住
    build/send 全程的外层 finally——失败路径（connect 拒连/读超时）timer
    不存活至到点空触发。块7 O1 S2 适配：httpx 传输同一 Timer 机制，
    cancel 语义不变。"""

    def _timer_cancelled_on_failure(self, port_open: bool) -> bool:
        import threading as _th
        import time as _t
        from atlasfabric_gateway import proxy as proxy_mod
        captured = {}
        real_timer = _th.Timer

        class SpyTimer(real_timer):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                captured["t"] = self

            def cancel(self):
                captured["cancelled"] = True
                super().cancel()

        _th.Timer = SpyTimer
        try:
            deadline = _t.monotonic() + 30
            try:
                if port_open:
                    # connect 成功但上游不回 headers → getresponse 抛（读超时路径）
                    proxy_mod.forward("http://127.0.0.1:1", "/x", b"{}", {},
                                      timeout=1, deadline=deadline)
                else:
                    # connect 直接失败（拒连）→ connect 失败路径
                    proxy_mod.forward("http://127.0.0.1:1", "/x", b"{}", {},
                                      timeout=1, deadline=deadline)
            except proxy_mod.UpstreamUnreachable:
                pass
        finally:
            _th.Timer = real_timer
        t = captured.get("t")
        self.assertIsNotNone(t, "失败路径也应创建过 watchdog")
        return bool(captured.get("cancelled"))

    def test_watchdog_cancelled_on_connect_failure(self):
        self.assertTrue(self._timer_cancelled_on_failure(port_open=False))
