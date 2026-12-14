# Q03 T1 RED（#21 契约①出证）：上游鉴权 scheme 契约——anthropic 原生面
# Bearer-only 上游端到端（#21 实验证据：同 key x-api-key 401 / Bearer 200）。
# 四站：池面 / 直路面 / OAuth 切号面 / 探针面 + upstream 绑定面 + 缺省兼容钉。
# 桩**强制**鉴权 scheme（x-api-key→401、Bearer→200）=忠实 #21 故障形；
# anthropic-version 头显式断言（桩上游显式收到——评审 Review Focus 防假绿）。
# 全部示例内容合成（synth-* / sk-*），脱敏红线。
import json
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import oauth
from tests._harness import GatewayFixture, seed_upstreams
from tests.test_bridge_http import KEY, call

MSG = "/v1/messages"
CHAT = "/v1/chat/completions"

ANTH_OK = {"id": "msg-s1", "type": "message", "role": "assistant",
           "content": [{"type": "text", "text": "anth-ok"}],
           "model": "synth-anth-model", "stop_reason": "end_turn",
           "usage": {"input_tokens": 3, "output_tokens": 2}}


class _AuthEnforcingAnthropicStub:
    """anthropic 原形桩，强制鉴权 scheme：mode="bearer" 拒 x-api-key（#21 形）、
    mode="xapikey" 拒 Bearer（缺省兼容钉）。记录 path+headers（version 断言）。"""

    def __init__(self, mode="bearer"):
        self.mode = mode
        self.received = []
        # Anthropic SSE 事件族（T3 形状契约：透传逐字节——message_start/
        # content_block_delta/message_delta/message_stop）
        self.sse_chunks = [
            b'event: message_start\ndata: {"type": "message_start", "message": {"id": "msg-s2"}}\n\n',
            b'event: content_block_delta\ndata: {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "ok"}}\n\n',
            b'event: message_stop\ndata: {"type": "message_stop"}\n\n',
        ]
        self._srv = None

    @property
    def base_url(self):
        host, port = self._srv.server_address[:2]
        return f"http://{host}:{port}"

    def start(self):
        outer = self

        class _H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def _auth_ok(self):
                has_bearer = bool(self.headers.get("Authorization"))
                has_xkey = bool(self.headers.get("x-api-key"))
                if outer.mode == "bearer":
                    return has_bearer and not has_xkey
                return has_xkey and not has_bearer

            def _reject(self):
                body = json.dumps(
                    {"error": {"type": "authentication_error",
                               "message": "Consumer authentication failed"}}
                ).encode()
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _anth_reply(self):
                body = json.dumps(ANTH_OK).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):  # 探针列模型面
                self.server.owner.received.append(
                    {"path": self.path,
                     "headers": {k.lower(): v for k, v in self.headers.items()}})
                if not self._auth_ok():
                    self._reject()
                elif self.path.endswith("/models"):
                    body = json.dumps({"data": []}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self._reject()

            def do_POST(self):  # /v1/messages 补全面
                n = int(self.headers.get("Content-Length", 0) or 0)
                raw = self.rfile.read(n)
                self.server.owner.received.append(
                    {"path": self.path,
                     "headers": {k.lower(): v for k, v in self.headers.items()}})
                if not self._auth_ok():
                    self._reject()
                elif self.path.endswith("/messages"):
                    try:
                        wants_stream = bool(json.loads(raw).get("stream"))
                    except json.JSONDecodeError:
                        wants_stream = False
                    if wants_stream:
                        body = b"".join(outer.sse_chunks)
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                    else:
                        self._anth_reply()
                else:
                    self._reject()

        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
        self._srv.owner = self
        self._srv.daemon_threads = True
        import threading
        threading.Thread(target=self._srv.serve_forever,
                         daemon=True).start()

    def stop(self):
        if self._srv:
            self._srv.shutdown()
            self._srv.server_close()

    def auth_of(self, path_suffix):
        for r in reversed(self.received):
            if r["path"].endswith(path_suffix):
                if "authorization" in r["headers"]:
                    return "Bearer " + r["headers"]["authorization"].split(" ", 1)[-1]
                if "x-api-key" in r["headers"]:
                    return "x-api-key " + r["headers"]["x-api-key"]
                return None
        return None

    def version_of(self, path_suffix):
        for r in reversed(self.received):
            if r["path"].endswith(path_suffix):
                return r["headers"].get("anthropic-version")
        return None


def _provider(base, key_env, models=("synth-anth-model",), anth_auth=None, **over):
    """凭据走 key_env_var+secrets 通道（C3 同门——record 裸 api_key 非凭据源）。"""
    rec = {"enabled": True, "openai_base": None, "anthropic_base": base,
           "key_env_var": key_env, "enabled_models": list(models),
           "model_specs": {}, "aliases": {}}
    if anth_auth is not None:
        rec["anthropic_auth"] = anth_auth
    rec.update(over)
    return rec


class _ContractBase(unittest.TestCase):
    MODE = "bearer"

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = _AuthEnforcingAnthropicStub(self.MODE)
        self.stub.start()
        self.upstream_key = "synth-anth-key"

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _seed(self, name="prov-anth", anth_auth="bearer", **over):
        # env 名净形（C3 正则 ^[A-Z][A-Z0-9_]*$——连字符换下划线）
        env = "ATLASFABRIC_" + name.upper().replace("-", "_") + "_KEY"
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {name: _provider(
                self.stub.base_url, env,
                anth_auth=anth_auth, **over)},
            "retired_aliases": {}}, 0)
        cloud_mod.secrets_set(self.gw.root, env, self.upstream_key)
        return name

    def _post(self, path, body):
        data = json.dumps(body).encode()
        req = urllib.request.Request(f"{self.gw.base_url}{path}", data=data,
                                     method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {KEY}")
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())


class PoolFaceBearerContractTest(_ContractBase):
    """池云候选 anthropic_base 直通面 × bearer-only 上游（#21 主形）。"""

    def test_pool_face_bearer_passthrough(self):
        name = self._seed()
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-anth": {
                              "enabled": True,
                              "strategy": "priority_failover",
                              "allowed_locations": ["cloud"],
                              "allow_cross_location": False,
                              "max_attempts": 3, "deadline_ms": 60000,
                              "candidates": [
                                  {"id": "c1", "priority": 1, "kind": "cloud",
                                   "provider": name,
                                   "model_id": "synth-anth-model"}]}}})
        self.assertEqual(code, 200, out)
        status, out = self._post("/v1/messages", {
            "model": "fabric-anth", "max_tokens": 16,
            "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 200, out)  # RED：现 x-api-key → 桩 401 动作表
        self.assertEqual(self.stub.auth_of("/messages"),
                         f"Bearer {self.upstream_key}")
        self.assertEqual(self.stub.version_of("/messages"), "2023-06-01")


class DirectFaceBearerContractTest(_ContractBase):
    """直路由云分支 anthropic_base 原生直通 × bearer-only 上游。"""

    def test_direct_face_bearer_passthrough(self):
        self._seed()
        status, out = self._post(MSG, {
            "model": "synth-anth-model", "max_tokens": 16,
            "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 200, out)
        self.assertEqual(self.stub.auth_of("/messages"),
                         f"Bearer {self.upstream_key}")
        self.assertEqual(self.stub.version_of("/messages"), "2023-06-01")


class PassthroughSseBearerContractTest(_ContractBase):
    """T3 形状契约：anthropic 原生直通 SSE × bearer——事件流逐字节透传
    （非流式同面另一钉在 DirectFaceBearerContractTest）。"""

    def test_direct_face_bearer_sse_passthrough(self):
        self._seed()
        data = json.dumps({"model": "synth-anth-model", "max_tokens": 16,
                           "stream": True,
                           "messages": [{"role": "user", "content": "hi"}]}).encode()
        req = urllib.request.Request(f"{self.gw.base_url}{MSG}", data=data,
                                     method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {KEY}")
        with urllib.request.urlopen(req, timeout=15) as r:
            ctype = r.headers.get("Content-Type")
            body = r.read()
        self.assertEqual(status_ctype_ok(ctype), True, ctype)
        self.assertEqual(body, b"".join(self.stub.sse_chunks))  # 逐字节保真
        self.assertEqual(self.stub.auth_of("/messages"),
                         f"Bearer {self.upstream_key}")
        self.assertEqual(self.stub.version_of("/messages"), "2023-06-01")

    def test_pool_face_bearer_sse_passthrough(self):
        name = self._seed()
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-sse": {
                              "enabled": True,
                              "strategy": "priority_failover",
                              "allowed_locations": ["cloud"],
                              "allow_cross_location": False,
                              "max_attempts": 3, "deadline_ms": 60000,
                              "candidates": [
                                  {"id": "c1", "priority": 1, "kind": "cloud",
                                   "provider": name,
                                   "model_id": "synth-anth-model"}]}}})
        self.assertEqual(code, 200, out)
        data = json.dumps({"model": "fabric-sse", "max_tokens": 16,
                           "stream": True,
                           "messages": [{"role": "user", "content": "hi"}]}).encode()
        req = urllib.request.Request(f"{self.gw.base_url}/pool/sse{MSG}",
                                     data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {KEY}")
        with urllib.request.urlopen(req, timeout=15) as r:
            ctype = r.headers.get("Content-Type")
            body = r.read()
        self.assertEqual(status_ctype_ok(ctype), True, ctype)
        self.assertEqual(body, b"".join(self.stub.sse_chunks))
        self.assertEqual(self.stub.auth_of("/messages"),
                         f"Bearer {self.upstream_key}")
        self.assertEqual(self.stub.version_of("/messages"), "2023-06-01")


def status_ctype_ok(ctype):
    return ctype is not None and ctype.startswith("text/event-stream")


class ReverseBridgeBearerContractTest(_ContractBase):
    """反向桥（仅 anthropic_base 的 provider × OpenAI 入站）× bearer。"""

    def test_reverse_bridge_bearer(self):
        self._seed()
        status, out = self._post(CHAT, {
            "model": "synth-anth-model", "max_tokens": 16,
            "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 200, out)
        self.assertEqual(self.stub.auth_of("/messages"),
                         f"Bearer {self.upstream_key}")
        self.assertEqual(self.stub.version_of("/messages"), "2023-06-01")


class OAuthSwapBearerContractTest(_ContractBase):
    """OAuth 切号面 × bearer：切号改写不得把 Bearer 回写成 x-api-key
    （评审收编专例；_set_auth_header 站 server.py:3917-3927 同判定序）。"""

    def test_oauth_swap_bearer_not_rewritten(self):
        name = self._seed(name="prov-oauth", anth_auth="bearer")
        oauth.save_account(self.gw.root, "acct-a", provider=name,
                           access_token="synthetic-oauth-a",
                           refresh_token="synthetic-refresh-a",
                           expires_at=int(time.time()) + 3600)
        status, out = self._post(MSG, {
            "model": "synth-anth-model", "max_tokens": 16,
            "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 200, out)
        self.assertEqual(self.stub.auth_of("/messages"),
                         "Bearer synthetic-oauth-a")  # RED：现被改写回 x-api-key
        self.assertNotIn("x-api-key",
                         json.dumps(self.stub.received))


class ProbeBearerContractTest(_ContractBase):
    """探针面（provider-test）× bearer：探测⇔路由一致（D4）。"""

    def test_probe_bearer(self):
        self._seed()
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-test",
                         "POST", {"name": "prov-anth"})
        self.assertEqual(code, 200, out)
        anth = [r for r in out.get("results", [])
                if r.get("base") == "anthropic"]
        self.assertTrue(anth, out)
        self.assertEqual(anth[0].get("grade"), "available", out)  # RED：auth_failed
        self.assertEqual(self.stub.auth_of("/models"),
                         f"Bearer {self.upstream_key}")
        # T7 回执观察项：掩码文案感知 scheme——bearer 模式探针掩码不再误写
        # x-api-key（实发头正确、仅展示文案误导运维）
        self.assertIn("Bearer ****",
                      anth[0]["stages"]["listing"]["auth"], anth[0])


class DefaultCompatPinTest(_ContractBase):
    """缺省兼容钉：无 anthropic_auth 字段 → x-api-key 现行为逐字节不变
    （x-api-key-only 桩全绿=旧配置零变化）。"""

    MODE = "xapikey"

    def test_default_x_api_key_unchanged(self):
        self._seed(anth_auth=None)
        status, out = self._post(MSG, {
            "model": "synth-anth-model", "max_tokens": 16,
            "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 200, out)  # 现行为即绿（兼容回归钉）
        self.assertEqual(self.stub.auth_of("/messages"),
                         f"x-api-key {self.upstream_key}")
        self.assertEqual(self.stub.version_of("/messages"), "2023-06-01")


class UpstreamBindingBearerContractTest(unittest.TestCase):
    """upstream 绑定面（anthropic_native）× bearer（T2b _BINDING_KEYS 扩项）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = _AuthEnforcingAnthropicStub("bearer")
        self.stub.start()

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def test_upstream_binding_bearer(self):
        seed_upstreams(self.gw.root, {
            "u1": {"base_url": self.stub.base_url, "api_key": "synth-anth-key",
                   "models": ["demo-model"], "anthropic_native": True,
                   "anthropic_auth": "bearer"}})
        data = json.dumps({"model": "demo-model", "max_tokens": 16,
                           "messages": [{"role": "user", "content": "hi"}]}).encode()
        req = urllib.request.Request(f"{self.gw.base_url}{MSG}", data=data,
                                     method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {KEY}")
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                status, out = r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            status, out = e.code, json.loads(e.read())
        self.assertEqual(status, 200, out)  # RED：现 x-api-key → 桩 401
        self.assertEqual(self.stub.auth_of("/messages"),
                         "Bearer synth-anth-key")
        self.assertEqual(self.stub.version_of("/messages"), "2023-06-01")


if __name__ == "__main__":
    unittest.main()
