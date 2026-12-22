# R3 · T-16 协议与鉴权矩阵（FR-16，0.1.56；Issue #21 复核）：本地模拟上游
#   枚举 直发/池 × x-api-key/Bearer × 原生/桥接 × 流式/普通 组合，逐格标注
#   适用协议；断言仅发预期凭据（另一形态头不出现）、响应形状按入站协议、
#   错误映射、SSE 终止与脱敏（错误面不回显密钥）。桥接按目标协议检查
#   （openai 面恒 Bearer——anthropic_auth 不管辖，Q03 #21 契约①单写口）。
#   未支持组合核验明确拒绝路径（no_route / 写面 fail-closed）。
# 全部内容合成（synth-*），fixture 脱敏红线。
import json
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from atlasfabric_gateway import cloud as cloud_mod
from tests._harness import GatewayFixture
from tests.test_bridge_http import KEY, call

MSG = "/v1/messages"
CHAT = "/v1/chat/completions"

ANTH_MSG = {"id": "msg-m1", "type": "message", "role": "assistant",
            "content": [{"type": "text", "text": "synth-ok"}],
            "model": "synth-model", "stop_reason": "end_turn",
            "usage": {"input_tokens": 3, "output_tokens": 2}}
OPENAI_CHAT = {"id": "chat-c1", "object": "chat.completion",
               "model": "synth-model",
               "choices": [{"index": 0, "finish_reason": "stop",
                            "message": {"role": "assistant",
                                        "content": "synth-ok"}}],
               "usage": {"prompt_tokens": 3, "completion_tokens": 2,
                         "total_tokens": 5}}
ANTH_SSE = b"".join([
    b'event: message_start\ndata: {"type": "message_start", "message": {"id": "m"}}\n\n',
    b'event: content_block_delta\ndata: {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "ok"}}\n\n',
    b'event: message_stop\ndata: {"type": "message_stop"}\n\n'])
OPENAI_SSE = b"".join([
    b'data: {"id": "c", "object": "chat.completion.chunk", "choices": [{"delta": {"role": "assistant"}}]}\n\n',
    b'data: {"id": "c", "object": "chat.completion.chunk", "choices": [{"delta": {}, "finish_reason": "stop"}]}\n\n',
    b"data: [DONE]\n\n"])


class _DualStub:
    """双面模拟上游：/v1/messages（anthropic 原形）与 /v1/chat/completions
    （openai 原形），各支持 JSON/SSE；**强制**鉴权 scheme（mode 外的头 →
    401 authentication_error，#21 实验证据形）。记录逐请求 path+headers。"""

    def __init__(self, mode="bearer"):
        self.mode = mode
        self.received = []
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

            def _reply(self, sse, anthropic_face):
                wants = anthropic_face
                body = ((ANTH_SSE if wants else OPENAI_SSE) if sse
                        else json.dumps(ANTH_MSG if wants
                                        else OPENAI_CHAT).encode())
                self.send_response(200)
                self.send_header(
                    "Content-Type",
                    "text/event-stream" if sse else "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _reject(self):
                body = json.dumps({"error": {"type": "authentication_error",
                                             "message": "Consumer auth failed"}}
                                  ).encode()
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0) or 0)
                raw = self.rfile.read(n)
                self.server.owner.received.append(
                    {"path": self.path,
                     "headers": {k.lower(): v for k, v in self.headers.items()},
                     "body": json.loads(raw) if raw else None})
                if not self._auth_ok():
                    self._reject()
                    return
                if self.path.endswith("/messages"):
                    self._reply(bool(json.loads(raw).get("stream")), True)
                else:
                    self._reply(bool(json.loads(raw).get("stream")), False)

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

    def last_of(self, path_suffix):
        for r in reversed(self.received):
            if r["path"].endswith(path_suffix):
                return r
        return None

    def auth_of(self, path_suffix):
        r = self.last_of(path_suffix)
        if r is None:
            return None
        h = r["headers"]
        if "authorization" in h:
            return "Bearer"
        if "x-api-key" in h:
            return "x-api-key"
        return None

    def version_of(self, path_suffix):
        r = self.last_of(path_suffix)
        return None if r is None else r["headers"].get("anthropic-version")


class MatrixBase(unittest.TestCase):
    """矩阵驱动：逐格 = (入站协议, 面, base 形, scheme 配置, 流式) →
    断言 凭据头唯一且正确 / anthropic-version 规则 / 响应形状。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = _DualStub("bearer")
        self.stub.start()
        self.upstream_key = "synth-upstream-key"

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _seed_provider(self, name="prov-s", *, anthropic_base=None,
                       openai_base=None, anth_auth=None):
        env = "ATLASFABRIC_" + name.upper().replace("-", "_") + "_KEY"
        rec = {"enabled": True,
               "anthropic_base": anthropic_base,
               "openai_base": openai_base,
               "key_env_var": env, "enabled_models": ["synth-model"],
               "model_specs": {}, "aliases": {}}
        if anth_auth is not None:
            rec["anthropic_auth"] = anth_auth
        cloud_mod.write_cloud(self.gw.root,
                              {"providers": {name: rec},
                               "retired_aliases": {}}, 0)
        cloud_mod.secrets_set(self.gw.root, env, self.upstream_key)
        return name

    def _seed_pool(self, name, provider):
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {name: {
                              "enabled": True,
                              "strategy": "priority_failover",
                              "allowed_locations": ["cloud"],
                              "allow_cross_location": False,
                              "max_attempts": 3, "deadline_ms": 60000,
                              "candidates": [
                                  {"id": "c1", "priority": 1, "kind": "cloud",
                                   "provider": provider,
                                   "model_id": "synth-model"}]}}})
        self.assertEqual(code, 200, out)

    def _post(self, path, body, stream=False):
        data = json.dumps({**body, "stream": stream}).encode()
        req = urllib.request.Request(f"{self.gw.base_url}{path}", data=data,
                                     method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {KEY}")
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                ctype = r.headers.get("Content-Type") or ""
                raw = r.read()
                if "event-stream" in ctype:
                    return r.status, raw, ctype
                return r.status, json.loads(raw), ctype
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read()), ""

    # ---- 矩阵列断言 ----

    def assert_cred(self, path_suffix, scheme):
        """仅发预期凭据：另一形态头绝不出现（#21 故障形=错头发给 Bearer-only
        上游；反向=Bearer-only 客户端语义不许串 x-api-key）。"""
        self.assertEqual(self.stub.auth_of(path_suffix), scheme)
        r = self.stub.last_of(path_suffix)
        h = r["headers"]
        if scheme == "Bearer":
            self.assertEqual(h.get("authorization"),
                             f"Bearer {self.upstream_key}")
            self.assertNotIn("x-api-key", h)
        else:
            self.assertEqual(h.get("x-api-key"), self.upstream_key)
            self.assertNotIn("authorization", h)

    def assert_anthropic_version(self, path_suffix, expected):
        self.assertEqual(self.stub.version_of(path_suffix), expected)

    def run_cell(self, *, inbound, face, base_kind, scheme_cfg, stream):
        """矩阵单元执行：inbound anthropic|openai；face direct|pool；
        base_kind native|bridge；scheme_cfg None|x-api-key|bearer。
        桩按「上游面 + 生效 scheme」强制鉴权（native anthropic 面=scheme_cfg
        （缺省 x-api-key）；openai 面/正向桥恒 Bearer——anthropic_auth 不管辖；
        反向桥 anthropic 面=anthropic_auth 管辖）。"""
        anth = inbound == "anthropic"
        path = MSG if anth else CHAT
        model = "synth-model"
        provider = "prov-s"
        if face == "pool":
            model = "fabric-mx"
        # 上游 anthropic 原形面 = anthropic 入站原生 或 openai 入站反向桥；
        # 其余（openai 入站原生 / anthropic 入站正向桥）= openai 面（恒 Bearer）
        native_anth_face = ((anth and base_kind == "native")
                            or (not anth and base_kind == "bridge"))
        effective = (scheme_cfg or "x-api-key") if native_anth_face else "Bearer"
        if effective == "bearer":
            effective = "Bearer"
        self.stub.mode = "xapikey" if effective == "x-api-key" else "bearer"
        if base_kind == "native":
            self._seed_provider(anthropic_base=self.stub.base_url
                                if anth else None,
                                openai_base=None if anth else self.stub.base_url,
                                anth_auth=scheme_cfg)
        elif anth:
            self._seed_provider(openai_base=self.stub.base_url,
                                anth_auth=scheme_cfg)
        else:   # openai 入站反向桥：仅 anthropic_base
            self._seed_provider(anthropic_base=self.stub.base_url,
                                anth_auth=scheme_cfg)
        if face == "pool":
            self._seed_pool("fabric-mx", provider)
        status, out, ctype = self._post(path, {"model": model,
                                               "max_tokens": 16},
                                        stream=stream)
        self.assertEqual(status, 200, out)
        if native_anth_face:
            self.assert_cred("/messages", effective)
            self.assert_anthropic_version("/messages", "2023-06-01")
        else:
            # 上游 openai 面按目标协议恒 Bearer——anthropic_auth 不管辖
            self.assert_cred("/chat/completions", "Bearer")
            self.assert_anthropic_version("/chat/completions", None)
        # 响应形状按入站协议（非流式 JSON / SSE 事件族）
        if stream:
            self.assertIn("text/event-stream", ctype)
            if anth:
                self.assertIn(b"message_start", out)
                self.assertTrue(out.endswith(b"\n\n"))
            else:
                self.assertIn(b"chat.completion.chunk", out)
                self.assertIn(b"data: [DONE]", out)
        else:
            if anth:
                self.assertEqual(out.get("type"), "message", out)
            else:
                self.assertEqual(out.get("object"), "chat.completion", out)


class AuthMatrixTest(MatrixBase):
    """逐格标注（适用协议列见各 docstring）：
      anthropic 入站 × native（anthropic_base）→ 上游凭据=anthropic_auth
        配置（缺省 x-api-key；bearer=#21 形）+ anthropic-version 恒发；
      anthropic 入站 × bridge（仅 openai_base）→ 上游恒 Bearer（openai
        协议无 x-api-key 形）+ 不发 anthropic-version；
      openai 入站 × native（openai_base）→ Bearer；openai 入站 × reverse
        桥（仅 anthropic_base）→ 按 anthropic_auth + anthropic-version 恒发。
    直发与池两面对称覆盖。"""

    def test_anthropic_in_native_bearer_nonstream(self):
        self.run_cell(inbound="anthropic", face="direct", base_kind="native",
                      scheme_cfg="bearer", stream=False)

    def test_anthropic_in_native_bearer_stream(self):
        self.run_cell(inbound="anthropic", face="direct", base_kind="native",
                      scheme_cfg="bearer", stream=True)

    def test_anthropic_in_native_xapi_default_nonstream(self):
        self.run_cell(inbound="anthropic", face="direct", base_kind="native",
                      scheme_cfg=None, stream=False)

    def test_anthropic_in_bridge_bearer_even_with_xapi_cfg_nonstream(self):
        """关键格：anthropic_auth=x-api-key 配置不泄漏进桥面——openai 目标
        协议恒 Bearer（Q03 契约①「anthropic_auth 不管辖」钉）。"""
        self.run_cell(inbound="anthropic", face="direct", base_kind="bridge",
                      scheme_cfg="x-api-key", stream=False)

    def test_anthropic_in_bridge_bearer_stream(self):
        self.run_cell(inbound="anthropic", face="direct", base_kind="bridge",
                      scheme_cfg=None, stream=True)

    def test_openai_in_reverse_bridge_bearer_cfg_nonstream(self):
        """反向桥（openai 入站 × 仅 anthropic_base）× anthropic_auth=bearer：
        上游收 Bearer + anthropic-version。"""
        self.run_cell(inbound="openai", face="direct", base_kind="bridge",
                      scheme_cfg="bearer", stream=False)

    def test_openai_in_reverse_bridge_bearer_stream(self):
        self.run_cell(inbound="openai", face="direct", base_kind="bridge",
                      scheme_cfg="bearer", stream=True)

    def test_pool_face_native_bearer_nonstream(self):
        self.run_cell(inbound="anthropic", face="pool", base_kind="native",
                      scheme_cfg="bearer", stream=False)

    def test_pool_face_native_bearer_stream(self):
        self.run_cell(inbound="anthropic", face="pool", base_kind="native",
                      scheme_cfg="bearer", stream=True)

    def test_pool_face_native_xapi_default_nonstream(self):
        self.run_cell(inbound="anthropic", face="pool", base_kind="native",
                      scheme_cfg=None, stream=False)

    def test_pool_face_bridge_bearer_with_xapi_cfg_nonstream(self):
        """池面同格：候选桥接按目标协议恒 Bearer。"""
        self.run_cell(inbound="anthropic", face="pool", base_kind="bridge",
                      scheme_cfg="x-api-key", stream=False)

    def test_pool_face_bridge_bearer_stream(self):
        self.run_cell(inbound="anthropic", face="pool", base_kind="bridge",
                      scheme_cfg=None, stream=True)

    def test_openai_in_native_openai_base_nonstream(self):
        self.run_cell(inbound="openai", face="direct", base_kind="native",
                      scheme_cfg=None, stream=False)


class ErrorMappingRedactionTest(MatrixBase):
    """错误映射与脱敏：上游 401 → 入站协议信封（anthropic error 形/
    openai error 形），错误面不回显上游凭据（FR-17 脱敏错误）。"""

    def _seed_401_stub(self):
        self.stub.mode = "xapikey"   # bearer 请求必 401（强制错配形）

    def test_anthropic_in_401_maps_to_anthropic_envelope(self):
        self._seed_401_stub()
        self._seed_provider(anthropic_base=self.stub.base_url,
                            anth_auth="bearer")
        status, out, _ = self._post(MSG, {"model": "synth-model",
                                          "max_tokens": 16})
        self.assertEqual(status, 401, out)
        self.assertEqual(out["error"]["type"], "authentication_error", out)
        blob = json.dumps(out)
        self.assertNotIn(self.upstream_key, blob)   # 脱敏：凭据不回显

    def test_openai_in_401_maps_to_openai_envelope(self):
        self._seed_401_stub()
        self._seed_provider(openai_base=self.stub.base_url)
        status, out, _ = self._post(CHAT, {"model": "synth-model",
                                           "max_tokens": 16})
        self.assertEqual(status, 401, out)
        self.assertIn("error", out, out)
        self.assertNotIn(self.upstream_key, json.dumps(out))

    def test_pool_401_error_fixed_code_and_shape(self):
        """池面 401：候选冷却 + 切换无备选 → 池错误信封（503 契约态），
        摘要逐跳错误固定码（upstream_401），凭据不回显。"""
        self._seed_401_stub()
        self._seed_provider(anthropic_base=self.stub.base_url,
                            anth_auth="bearer")
        self._seed_pool("fabric-e401", "prov-s")
        status, out, _ = self._post(MSG, {"model": "fabric-e401",
                                          "max_tokens": 16})
        self.assertEqual(status, 503, out)   # 池错误契约：无就绪目标 503
        self.assertIn("error", out, out)
        self.assertNotIn(self.upstream_key, json.dumps(out))
        code, rows = call(f"{self.gw.base_url}/api/requests?limit=5")
        ps = next((r["pool_summary"] for r in rows["requests"]
                   if r.get("pool_summary")
                   and r["pool_summary"].get("pool") == "fabric-e401"), None)
        self.assertIsNotNone(ps)
        for a in ps["attempts"]:
            self.assertEqual(a["error"], "upstream_401", ps)
            self.assertNotIn("Consumer auth failed", json.dumps(a))


class UnsupportedComboTest(MatrixBase):
    """未支持组合的明确拒绝路径（不静默回退）。"""

    def test_anthropic_in_without_any_base_rejected_no_route(self):
        """anthropic 入站 × provider 无任何 base → 明确 404 no_route
        （不回落本地、不猜端点）。"""
        env = "ATLASFABRIC_PROV_NOBASE_KEY"
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-nobase": {
                "enabled": True, "anthropic_base": None,
                "openai_base": None, "key_env_var": env,
                "enabled_models": ["synth-model"],
                "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)
        cloud_mod.secrets_set(self.gw.root, env, self.upstream_key)
        status, out, _ = self._post(MSG, {"model": "synth-model",
                                          "max_tokens": 16})
        self.assertEqual(status, 404, out)
        self.assertEqual(out.get("error"), "no_route", out)

    def test_invalid_anthropic_auth_value_rejected_on_write(self):
        """anthropic_auth 枚举外值 → 写面 fail-closed 拒收（normalise 契约）。"""
        code, out = call(f"{self.gw.base_url}/admin/cloud/providers", "PUT",
                         {"expected_revision": 0,
                          "providers": {"prov-bad": {
                              "enabled": True,
                              "anthropic_base": "http://127.0.0.1:1",
                              "openai_base": None,
                              "anthropic_auth": "weird-scheme",
                              "key_env_var": "ATLASFABRIC_PROV_BAD_KEY",
                              "enabled_models": ["synth-model"],
                              "model_specs": {}, "aliases": {}}}})
        self.assertNotEqual(code, 200, out)


if __name__ == "__main__":
    unittest.main()
