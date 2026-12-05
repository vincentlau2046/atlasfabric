# 双协议推理代理契约（实施计划 Task 3）：鉴权、路由、透传、SSE、异常映射。
# 全部示例内容合成（demo-model / sk-test / sk-upstream），脱敏红线。
import http.client
import json
import unittest

from atlasfabric_gateway import config

from tests._harness import GatewayFixture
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
        config.write_upstreams(self.gw.root, {
            "u1": {"base_url": self.stub.base_url, "api_key": "sk-upstream", "models": ["demo-model"]},
        }, 0)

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
        config.write_upstreams(self.gw.root, {
            "u1": {"base_url": self.stub.base_url, "api_key": "sk-upstream",
                   "models": ["demo-model"], "anthropic_native": True},
        }, 1)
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
        config.write_upstreams(self.gw.root, {
            "u1": {"base_url": "http://127.0.0.1:9", "api_key": "sk-upstream", "models": ["demo-model"]},
        }, 1)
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
