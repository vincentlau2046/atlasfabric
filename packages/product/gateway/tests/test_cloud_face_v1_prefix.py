# 云端面 URL 归一钉（2026-12-15 Mac 云维护链路审计 D1/D2，PR fix/cloud-face-v1-prefix）：
# discover 列模型与云端直连/桥转发必须经 /v1 前缀归一双约定单逻辑写口
# （URL 形=upstream_face_path；path 形衍生视图=_anthropic_messages_path/
# _openai_chat_path——P0-1 契约 §3 双形判据，尾 /v1 不双写、裸 base 补 /v1）。
# 故障形（M1 实证）：裸 base（如 https://host/maas-api，尾段不带 /v1）下——
#   D1: POST /admin/cloud/discover → GET {base}/models → 上游 404（刷新模型失败）；
#   D2: 仅 cloud.json 启用（profiles 未列）的模型 → POST {base}/chat/completions
#       → 上游 404（openai 入站直连与 anthropic 入站桥两处同病）。
# 桩记录全部 GET/POST 路径，断言只出现 /v1 归一形态；/v1 尾 base 钉不双写前缀。
# 全部夹具合成（sk-* / stub-model-*），脱敏红线。
import json
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tests._harness import GatewayFixture, fresh_port
from tests.test_bridge_http import KEY, call

MSG = "/v1/messages"
CHAT = "/v1/chat/completions"

STUB_MODELS = {"data": [{"id": "stub-model-a"}, {"id": "stub-model-b"}]}
STUB_CHAT_OK = {"id": "stub-chat-ok", "choices": [
    {"message": {"role": "assistant", "content": "stub-ok"}}]}


class _PathStubHandler(BaseHTTPRequestHandler):
    """记录全部 GET/POST 路径的桩上游；列模型 + OpenAI 补全恒 200。"""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self.server.reqs.append({"method": "GET", "path": self.path})
        self._json(200, STUB_MODELS)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        self.server.reqs.append({"method": "POST", "path": self.path})
        self._json(200, STUB_CHAT_OK)


class _StubCtl:
    def __init__(self):
        port = fresh_port()
        self.reqs = []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), _PathStubHandler)
        self.httpd.reqs = self.reqs
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{port}"

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def gets(self):
        return [r["path"] for r in self.reqs if r["method"] == "GET"]

    def posts(self):
        return [r["path"] for r in self.reqs if r["method"] == "POST"]


class CloudFaceV1PrefixTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = _StubCtl()

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _provider(self, name, base, models=()):
        code, out = call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
                         {"name": name, "api_key": "sk-stub", "enabled": True,
                          "openai_base": base})
        self.assertEqual(code, 200, out)
        for m in models:
            code, out = call(f"{self.gw.base_url}/admin/cloud/provider-models",
                             "POST", {"provider": name, "action": "enable",
                                      "model": m})
            self.assertEqual(code, 200, out)

    # ---------- D1：discover 列模型路径归一 ----------

    def test_discover_bare_base_hits_v1_models(self):
        self._provider("disc-bare", self.stub.base)
        code, out = call(f"{self.gw.base_url}/admin/cloud/discover", "POST",
                         {"provider": "disc-bare"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out.get("cloud_models"), 2, out)
        self.assertEqual(self.stub.gets(), ["/v1/models"])

    def test_discover_v1_base_no_double_prefix(self):
        self._provider("disc-v1", self.stub.base + "/v1")
        code, out = call(f"{self.gw.base_url}/admin/cloud/discover", "POST",
                         {"provider": "disc-v1"})
        self.assertEqual(code, 200, out)
        self.assertEqual(self.stub.gets(), ["/v1/models"])

    # ---------- D2：云端分支转发路径归一（openai 入站直连 + anthropic 入站桥） ----------

    def test_cloud_only_model_direct_openai_hits_v1_chat_completions(self):
        self._provider("route-cloud", self.stub.base, models=("stub-model-a",))
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "stub-model-a", "max_tokens": 8,
                          "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(code, 200, out)
        self.assertEqual(self.stub.posts(), [CHAT])

    def test_cloud_only_model_anthropic_bridge_hits_v1_chat_completions(self):
        self._provider("route-bridge", self.stub.base, models=("stub-model-a",))
        code, out = call(f"{self.gw.base_url}{MSG}", "POST",
                         {"model": "stub-model-a", "max_tokens": 8,
                          "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(code, 200, out)
        self.assertEqual(self.stub.posts(), [CHAT])
        # 桥回程：OpenAI 形上游响应 → Anthropic 形信封
        self.assertEqual(out.get("type"), "message", out)
        self.assertEqual((out.get("content") or [{}])[0].get("text"), "stub-ok", out)


if __name__ == "__main__":
    unittest.main()
