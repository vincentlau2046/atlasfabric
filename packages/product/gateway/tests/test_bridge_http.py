# 0.1.6 Task 2：数据面桥接线（server.py）——/v1/messages ↔ /v1/chat/completions。
# A1b 统一判定序：profiles 直通 ⇔ binding 有 anthropic_base_url（端点存在性吸收
# anthropic_native）；引擎仍按 anthropic_native 声明（无 ingress 声明，gate 跳过）。
# usage 记账吃上游原始数据（OpenAI 形），客户端拿 Anthropic 形。
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from atlasfabric_gateway import config
from tests._harness import GatewayFixture, fresh_port, engine_spec, STUB_ENGINE, seed_upstreams

MSG = "/v1/messages"
CHAT = "/v1/chat/completions"
KEY = "gw-test-key"


def call(url, method="GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {KEY}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
            ctype = r.headers.get("Content-Type", "")
            if "event-stream" in ctype:
                return r.status, raw.decode(), ctype
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def _sse_frame(obj) -> bytes:
    return ("data: %s\n\n" % json.dumps(obj)).encode()


_SSE_STREAM = b"".join([
    _sse_frame({"id": "c1", "model": "conv-model",
                "choices": [{"delta": {"role": "assistant", "content": "你"},
                             "finish_reason": None}]}),
    _sse_frame({"id": "c1", "model": "conv-model",
                "choices": [{"delta": {"content": "好"}, "finish_reason": None}]}),
    _sse_frame({"id": "c1", "model": "conv-model", "choices": [],
                "usage": {"prompt_tokens": 9, "completion_tokens": 2}}),
    b"data: [DONE]\n\n",
])


class _BodyStubHandler(BaseHTTPRequestHandler):
    """记录 path + headers + body 的桩上游（bridge 测试专用，含体断言）。"""
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(n) if n else b""
        self.server.owner.received.append({
            "path": self.path,
            "headers": {k.lower(): v for k, v in self.headers.items()},
            "body": raw,
        })
        mode = self.server.owner.behavior.get(self.path)
        if mode is None:
            self._send(404, [b'{"error":"stub_no_route"}'])
            return
        kind, payload = mode
        if kind == "json":
            status, obj = payload
            self._send(status, [json.dumps(obj).encode()])
        elif kind == "jsonh":  # json + 响应头（池 Retry-After HTTP-date 等头断言用）
            status, obj, hdrs = payload
            self._send(status, [json.dumps(obj).encode()], extra_headers=hdrs)
        elif kind == "sse":
            self._send(200, [payload], ctype="text/event-stream")
        elif kind == "raw":
            status, chunks, ctype = payload
            self._send(status, chunks, ctype=ctype)

    def _send(self, status, chunks, ctype="application/json",
              extra_headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(sum(len(c) for c in chunks)))
        self.end_headers()
        for c in chunks:
            self.wfile.write(c)
        self.wfile.flush()


class BodyStub:
    def __init__(self, behavior=None):
        self.behavior = behavior or {}
        self.received = []
        self._srv = None

    @property
    def base_url(self):
        host, port = self._srv.server_address[:2]
        return f"http://{host}:{port}"

    def start(self):
        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), _BodyStubHandler)
        self._srv.owner = self
        self._srv.daemon_threads = True
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()

    def stop(self):
        self._srv.shutdown()
        self._srv.server_close()


_OPENAI_OK = {"id": "chatcmpl-b1", "model": "conv-model",
              "choices": [{"finish_reason": "stop",
                           "message": {"role": "assistant",
                                       "content": "bridge-ok"}}],
              "usage": {"prompt_tokens": 7, "completion_tokens": 2}}


class BridgeHttpTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        self.stub = BodyStub()
        self.stub.start()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _put_upstream(self, uid, model, base_url=None, **over):
        # A1 分层：upstream 播种走 profiles+bindings+secrets（旧形单 PUT 退役）。
        # 校验类用例显式打新端点，不经此垫片。
        spec = {"base_url": base_url or self.stub.base_url,
                "api_key": "sk-upstream-0001", "models": [model]}
        spec.update(over)
        seed_upstreams(self.gw.root, {uid: spec})
        return 200, {"revision": config.read_bindings(self.gw.root)["revision"]}

    def _latest_row(self):
        # 记账行在响应 flush 之后落库（record-after-response 是既有产品语义），
        # 满载下读取可能抢先于 commit——有界重试等待行出现，行真缺失仍会失败。
        deadline = time.time() + 2.0
        while True:
            with urllib.request.urlopen(urllib.request.Request(
             f"{self.gw.base_url}/api/requests?limit=1",
             headers={"Authorization": f"Bearer {KEY}"}), timeout=5) as r:
                rows = json.loads(r.read())["requests"]
            if rows:
                return rows[0]
            if time.time() >= deadline:
                self.fail("记账行 2s 内未出现（非时序问题，记账确实缺失）")
            time.sleep(0.05)

    # ---------- 校验器 ----------

    def test_anthropic_native_not_independently_configurable(self):
        # A1b：anthropic_native 被端点存在性吸收，不再独立配置——
        # profiles PUT 出现该字段按未知字段 fail-closed 拒收。
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT",
                         {"expected_revision": 0, "profiles": {"u1": {
                             "kind": "cloud", "models": ["m1"], "credential_ref": None,
                             "ingress": {"openai": True, "anthropic": True},
                             "enabled": True, "source": "user", "note": "",
                             "anthropic_native": "yes"}}})
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "invalid_config")
        self.assertTrue(any("未知字段" in i for i in out["issues"]), out)

    def test_anthropic_native_non_bool_rejected_engines(self):
        port = fresh_port()
        spec = engine_spec(port, "healthy", models=["eng-m"])
        spec["anthropic_native"] = 1
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": {"e1": spec}})
        self.assertEqual(code, 400)
        self.assertTrue(any("anthropic_native must be a boolean" in i
                            for i in out["issues"]), out)

    def test_anthropic_native_absent_tolerated(self):
        code, _ = self._put_upstream("u1", "m1")
        self.assertEqual(code, 200)

    # ---------- 桥路由（非流式） ----------

    def test_bridge_non_stream_request_and_response(self):
        self.stub.behavior = {CHAT: ("json", (200, _OPENAI_OK))}
        code, _ = self._put_upstream("u1", "conv-model")
        self.assertEqual(code, 200)
        body = {"model": "conv-model", "max_tokens": 50, "stream": False,
                "system": "你是助手",
                "messages": [{"role": "user", "content": "你好"}]}
        status, out = call(f"{self.gw.base_url}{MSG}", "POST", body)
        self.assertEqual(status, 200)
        # 客户端拿 Anthropic 形
        self.assertEqual(out["type"], "message")
        self.assertEqual(out["role"], "assistant")
        self.assertEqual(out["content"][0],
                         {"type": "text", "text": "bridge-ok"})
        self.assertEqual(out["stop_reason"], "end_turn")
        self.assertEqual(out["usage"]["input_tokens"], 7)
        self.assertEqual(out["usage"]["output_tokens"], 2)
        # 上游拿 OpenAI 形：路径 + system 消息 + Bearer
        self.assertEqual(len(self.stub.received), 1)
        rec = self.stub.received[0]
        self.assertEqual(rec["path"], CHAT)
        self.assertTrue(rec["headers"].get("authorization", "")
                        .startswith("Bearer sk-upstream-0001"), rec["headers"])
        sent = json.loads(rec["body"])
        self.assertEqual(sent["messages"][0],
                         {"role": "system", "content": "你是助手"})
        self.assertEqual(sent["max_tokens"], 50)
        self.assertEqual(sent["model"], "conv-model")
        self.assertNotIn("anthropic-version", rec["headers"])
        # 记账：route=客户端路径、model=原名、usage 吃 OpenAI 原始 usage
        row = self._latest_row()
        self.assertEqual(row["route"], MSG)
        self.assertEqual(row["model"], "conv-model")
        self.assertEqual(row["upstream"], "u1")
        self.assertEqual(row["tokens_in"], 7)
        self.assertEqual(row["tokens_out"], 2)

    def test_bridge_chat_completions_untouched(self):
        self.stub.behavior = {CHAT: ("json", (200, _OPENAI_OK))}
        self._put_upstream("u1", "conv-model")
        body = {"model": "conv-model", "max_tokens": 50,
                "messages": [{"role": "user", "content": "hi"}]}
        status, out = call(f"{self.gw.base_url}{CHAT}", "POST", body)
        self.assertEqual(status, 200)
        self.assertEqual(out["choices"][0]["message"]["content"], "bridge-ok")
        self.assertEqual(self.stub.received[0]["path"], CHAT)

    # ---------- 桥路由（SSE） ----------

    def test_bridge_sse_event_sequence(self):
        self.stub.behavior = {CHAT: ("sse", _SSE_STREAM)}
        self._put_upstream("u1", "conv-model")
        body = {"model": "conv-model", "max_tokens": 50, "stream": True,
                "messages": [{"role": "user", "content": "你好"}]}
        status, text, ctype = call(f"{self.gw.base_url}{MSG}", "POST", body)
        self.assertEqual(status, 200)
        self.assertIn("event-stream", ctype)
        events = []
        md = None
        for block in text.split("\n\n"):
            for line in block.splitlines():
                if line.startswith("event: "):
                    events.append(line[len("event: "):])
                elif line.startswith("data: ") and '"message_delta"' in line:
                    d = json.loads(line[len("data: "):])
                    if d.get("type") == "message_delta":
                        md = d
        names = events
        self.assertEqual(names, ["message_start", "content_block_start",
                                 "content_block_delta", "content_block_delta",
                                 "content_block_stop", "message_delta",
                                 "message_stop"])
        self.assertEqual(md["delta"]["stop_reason"], "end_turn")
        self.assertEqual(md["usage"]["input_tokens"], 9)
        self.assertEqual(md["usage"]["output_tokens"], 2)
        # 上游收到的请求带 include_usage（桥注入 stream_options）
        sent = json.loads(self.stub.received[0]["body"])
        self.assertTrue(sent["stream_options"]["include_usage"])
        # 记账吃 OpenAI 原始 chunk
        row = self._latest_row()
        self.assertEqual(row["tokens_in"], 9)
        self.assertEqual(row["tokens_out"], 2)

    # ---------- anthropic_native verbatim 直通 ----------

    def test_native_upstream_passthrough(self):
        self.stub.behavior = {MSG: ("json", (200, {"echo": "native-msg"}))}
        code, _ = self._put_upstream("u2", "native-model",
                                     anthropic_native=True)
        self.assertEqual(code, 200)
        body = {"model": "native-model", "max_tokens": 9,
                "system": "原样",
                "messages": [{"role": "user", "content": "直通"}]}
        status, out = call(f"{self.gw.base_url}{MSG}", "POST", body)
        self.assertEqual(status, 200)
        self.assertEqual(out, {"echo": "native-msg"})  # verbatim 响应
        rec = self.stub.received[0]
        self.assertEqual(rec["path"], MSG)             # verbatim 路径
        self.assertEqual(json.loads(rec["body"]), body)  # verbatim 请求体
        self.assertEqual(rec["headers"].get("x-api-key"), "sk-upstream-0001")

    def test_engine_branch_bridge_and_native(self):
        # 转换侧：engine 未声明 native → /v1/messages 转发为 /v1/chat/completions
        port1, port2 = fresh_port(), fresh_port()
        spec_a = engine_spec(port1, "healthy", models=["eng-model"])
        spec_b = engine_spec(port2, "healthy", models=["native-eng-model"],
                             anthropic_native=True)
        code, _ = call(f"{self.gw.base_url}/admin/engines", "PUT",
                       {"expected_revision": 0,
                        "engines": {"e1": spec_a, "e2": spec_b}})
        self.assertEqual(code, 200)
        code, _ = call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        self.assertEqual(code, 200)
        code, _ = call(f"{self.gw.base_url}/admin/engines/e2/start", "POST")
        self.assertEqual(code, 200)
        msg = {"model": "eng-model", "max_tokens": 8,
               "messages": [{"role": "user", "content": "x"}]}
        status, out = call(f"{self.gw.base_url}{MSG}", "POST", msg)
        self.assertEqual(status, 200)
        # 桩真 OpenAI 信封（终审 I13）被转成 Anthropic 形
        self.assertEqual(out["type"], "message")
        self.assertEqual(out["content"][0], {"type": "text", "text": "stub-echo"})
        self.assertEqual(out["stop_reason"], "end_turn")
        self.assertEqual(out["usage"]["input_tokens"], 5)
        self.assertEqual(out["usage"]["output_tokens"], 2)
        msg2 = {"model": "native-eng-model", "max_tokens": 8,
                "messages": [{"role": "user", "content": "x"}]}
        status, out2 = call(f"{self.gw.base_url}{MSG}", "POST", msg2)
        self.assertEqual(status, 200)
        self.assertEqual(out2["choices"][0]["message"]["content"],
                         "stub-echo")  # verbatim 透传

    # ---------- A1b 统一判定序（upstream 分支） ----------

    def test_anthropic_ingress_disabled_explicit_404_no_fallback(self):
        # 判定序 1：ingress.anthropic == false → 显式 404 带原因，
        # 不静默回退到同模型的其他上游；openai 入口不受影响。
        # 块7 O1 S5（D4）：裸名解析为字典序——被解析源拒绝 ingress 时边界
        # 照发（u-off 字典序先于 z-alt，命名保证解析落点 = 拒绝源）；
        # 接纳源仍可经 <profile>/<model> 显式寻址到达。
        self.stub.behavior = {CHAT: ("json", (200, _OPENAI_OK))}
        self._put_upstream("u-off", "shared-model",
                           ingress={"openai": True, "anthropic": False})
        self._put_upstream("z-alt", "shared-model")
        body = {"model": "shared-model", "max_tokens": 5,
                "messages": [{"role": "user", "content": "x"}]}
        status, out = call(f"{self.gw.base_url}{MSG}", "POST", body)
        self.assertEqual(status, 404)
        self.assertEqual(out["error"], "anthropic_ingress_disabled")
        self.assertEqual(self.stub.received, [])  # 未回退到 z-alt，也未外打 u-off
        row = self._latest_row()
        self.assertEqual(row["route"], MSG)
        self.assertEqual(row["model"], "shared-model")
        self.assertEqual(row["upstream"], "u-off")
        self.assertEqual(row["status"], 404)
        self.assertEqual(row["error"], "anthropic_ingress_disabled")
        # openai 入口照常路由（u-off 自身可服务）
        status, out = call(f"{self.gw.base_url}{CHAT}", "POST", body)
        self.assertEqual(status, 200)
        self.assertEqual(len(self.stub.received), 1)
        # D4 显式寻址：接纳 ingress 的 z-alt 经 <profile>/<model> 可达
        body2 = {"model": "z-alt/shared-model", "max_tokens": 5,
                 "messages": [{"role": "user", "content": "x"}]}
        status, out = call(f"{self.gw.base_url}{MSG}", "POST", body2)
        self.assertEqual(status, 200, out)
        self.assertEqual(len(self.stub.received), 2)

    def test_dual_endpoint_native_passthrough_hits_anthropic_base(self):
        # 判定序 2：双端点 binding → 原生直通必须打 anthropic_base_url
        # （不是 openai_base_url），verbatim 不经 translate，
        # egress x-api-key + anthropic-version、无 Authorization。
        stub2 = BodyStub()
        stub2.start()
        self.addCleanup(stub2.stop)
        native = {"id": "msg_native", "type": "message", "role": "assistant",
                  "model": "nat-model",
                  "content": [{"type": "text", "text": "native-ok"}],
                  "stop_reason": "end_turn",
                  "usage": {"input_tokens": 3, "output_tokens": 1}}
        stub2.behavior = {MSG: ("json", (200, native))}
        self._put_upstream("u-nat", "nat-model", base_url=self.stub.base_url,
                           anthropic_base_url=stub2.base_url)
        body = {"model": "nat-model", "max_tokens": 5,
                "messages": [{"role": "user", "content": "x"}]}
        status, out = call(f"{self.gw.base_url}{MSG}", "POST", body)
        self.assertEqual(status, 200)
        self.assertEqual(out, native)  # verbatim 响应
        self.assertEqual(self.stub.received, [])  # openai 端点未被触碰
        self.assertEqual(len(stub2.received), 1)
        rec = stub2.received[0]
        self.assertEqual(rec["path"], MSG)
        self.assertEqual(json.loads(rec["body"]), body)  # verbatim 请求体
        self.assertEqual(rec["headers"].get("x-api-key"), "sk-upstream-0001")
        self.assertEqual(rec["headers"].get("anthropic-version"), "2023-06-01")
        self.assertNotIn("authorization", rec["headers"])

    # ---------- 错误路径 ----------

    def test_bridge_upstream_error_mapped(self):
        self.stub.behavior = {CHAT: ("json", (429, {"error": {"message": "quota"}}))}
        self._put_upstream("u1", "conv-model")
        status, out = call(f"{self.gw.base_url}{MSG}", "POST",
                           {"model": "conv-model", "max_tokens": 5,
                            "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(status, 429)
        self.assertEqual(out["type"], "error")
        self.assertEqual(out["error"]["type"], "rate_limit_error")
        self.assertIn("quota", out["error"]["message"])

    def test_bridge_upstream_unreachable_envelope(self):
        code, _ = self._put_upstream("u3", "dead-model",
                                     base_url=f"http://127.0.0.1:{fresh_port()}")
        self.assertEqual(code, 200)
        status, out = call(f"{self.gw.base_url}{MSG}", "POST",
                           {"model": "dead-model", "max_tokens": 5,
                            "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(status, 502)
        self.assertEqual(out["type"], "error")
        self.assertEqual(out["error"]["type"], "api_error")


def _chunk_frame(obj) -> bytes:
    return _sse_frame(obj)


def _tool_delta_frame(args, tc_id=None, name=None, finish=None):
    tc = {"index": 0, "function": {"arguments": args}}
    if tc_id is not None:
        tc["id"] = tc_id
    fn = tc["function"]
    if name is not None:
        fn["name"] = name
    return _sse_frame({"id": "c1",
                       "choices": [{"delta": {"tool_calls": [tc]},
                                    "finish_reason": finish}]})


_FINISH_STOP = _chunk_frame({"id": "c1",
                             "choices": [{"delta": {}, "finish_reason": "stop"}]})


class BridgeFixPassTest(unittest.TestCase):
    """0.1.6 终审 I12–I18：流式错误路径/终态记账/工具块聚合/解析健壮性。"""

    def setUp(self):
        self.gw = GatewayFixture()
        self.stub = BodyStub()
        self.stub.start()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _put_upstream(self, uid, model, base_url=None, **over):
        # A1 分层：upstream 播种走 profiles+bindings+secrets（旧形单 PUT 退役）。
        # 校验类用例显式打新端点，不经此垫片。
        spec = {"base_url": base_url or self.stub.base_url,
                "api_key": "sk-upstream-0001", "models": [model]}
        spec.update(over)
        seed_upstreams(self.gw.root, {uid: spec})
        return 200, {"revision": config.read_bindings(self.gw.root)["revision"]}

    def _latest_row(self):
        # 同 BridgeHttpTest：响应 flush 后落库存在时序余量，轮询等行。
        deadline = time.time() + 2.0
        while True:
            with urllib.request.urlopen(urllib.request.Request(
             f"{self.gw.base_url}/api/requests?limit=1",
             headers={"Authorization": f"Bearer {KEY}"}), timeout=5) as r:
                rows = json.loads(r.read())["requests"]
            if rows:
                return rows[0]
            if time.time() >= deadline:
                self.fail("记账行 2s 内未出现（非时序问题，记账确实缺失）")
            time.sleep(0.05)

    def _stream(self, payload):
        body = {"model": "conv-model", "max_tokens": 50, "stream": True,
                "messages": [{"role": "user", "content": "你好"}]}
        return call(f"{self.gw.base_url}{MSG}", "POST", body)

    # ---------- I12：流内错误帧 / 截断不伪装成功 ----------

    def test_sse_inband_error_frame_yields_error_event(self):
        stream = b"".join([
            _chunk_frame({"id": "c1", "choices": [
                {"delta": {"content": "par"}, "finish_reason": None}]}),
            b'data: {"error": {"message": "inband-boom"}}\n\n',
            b"data: [DONE]\n\n",
        ])
        self.stub.behavior = {CHAT: ("sse", stream)}
        self._put_upstream("u1", "conv-model")
        status, text, _ = self._stream(None)
        self.assertEqual(status, 200)
        self.assertIn("event: error", text)
        self.assertIn("inband-boom", text)
        self.assertNotIn("message_stop", text)  # 不伪装成功终止

    def test_sse_premature_eof_yields_error_not_fake_success(self):
        stream = _chunk_frame({"id": "c1", "choices": [
            {"delta": {"content": "partial"}, "finish_reason": None}]})
        self.stub.behavior = {CHAT: ("sse", stream)}
        self._put_upstream("u1", "conv-model")
        status, text, _ = self._stream(None)
        self.assertIn("event: error", text)
        self.assertNotIn("message_stop", text)

    # ---------- I13：状态先行 + 200 内嵌错误体 ----------

    def test_json_200_with_error_body_maps_to_502(self):
        self.stub.behavior = {CHAT: ("json", (200, {"error": {
            "message": "exploded"}}))}
        self._put_upstream("u1", "conv-model")
        status, out = call(f"{self.gw.base_url}{MSG}", "POST",
                           {"model": "conv-model", "max_tokens": 5,
                            "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(status, 502)
        self.assertEqual(out["type"], "error")
        self.assertIn("exploded", out["error"]["message"])

    def test_non_200_sse_upstream_maps_error(self):
        self.stub.behavior = {CHAT: ("raw", (500, [b'{"error": {"message": "boom5"}}'],
                                             "text/event-stream"))}
        self._put_upstream("u1", "conv-model")
        status, out = call(f"{self.gw.base_url}{MSG}", "POST",
                           {"model": "conv-model", "max_tokens": 5,
                            "stream": True,
                            "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(status, 500)
        self.assertEqual(out["type"], "error")
        self.assertEqual(out["error"]["type"], "api_error")

    # ---------- I14：finish 在前 usage 在后不丢账 ----------

    def test_usage_after_finish_reason_not_lost(self):
        stream = b"".join([
            _chunk_frame({"id": "c1", "choices": [
                {"delta": {"content": "hi"}, "finish_reason": None}]}),
            _FINISH_STOP,
            _chunk_frame({"id": "c1", "choices": [],
                          "usage": {"prompt_tokens": 9, "completion_tokens": 2}}),
            b"data: [DONE]\n\n",
        ])
        self.stub.behavior = {CHAT: ("sse", stream)}
        self._put_upstream("u1", "conv-model")
        status, text, _ = self._stream(None)
        md = None
        for block in text.split("\n\n"):
            for line in block.splitlines():
                if line.startswith("data: ") and '"message_delta"' in line:
                    d = json.loads(line[len("data: "):])
                    if d.get("type") == "message_delta":
                        md = d
        self.assertIsNotNone(md)
        self.assertEqual(md["delta"]["stop_reason"], "end_turn")
        self.assertEqual(md["usage"]["input_tokens"], 9)
        self.assertEqual(md["usage"]["output_tokens"], 2)

    # ---------- I15：[DONE] 后停读停计账 ----------

    def test_pump_stops_accounting_after_done(self):
        extra = _chunk_frame({"id": "c1", "choices": [],
                              "usage": {"prompt_tokens": 999,
                                        "completion_tokens": 999}})
        self.stub.behavior = {CHAT: ("sse", _SSE_STREAM + extra)}
        self._put_upstream("u1", "conv-model")
        status, text, _ = self._stream(None)
        self.assertIn("message_stop", text)
        row = self._latest_row()
        self.assertEqual(row["tokens_in"], 9)   # [DONE] 后的 chunk 不计账
        self.assertEqual(row["tokens_out"], 2)

    # ---------- I16：工具块 id/name 跨 chunk 聚合 + 跨块空白炸弹 + pending 上限 ----------

    def test_tool_id_name_split_across_chunks_starts_block(self):
        stream = b"".join([
            _tool_delta_frame('{"a"', tc_id="call_x"),      # id 先到，无 name
            _tool_delta_frame(":1}", name="get_x"),         # name 后到，无 id
            _tool_delta_frame("", finish="tool_calls"),
            b"data: [DONE]\n\n",
        ])
        self.stub.behavior = {CHAT: ("sse", stream)}
        self._put_upstream("u1", "conv-model")
        status, text, _ = self._stream(None)
        self.assertIn('"tool_use"', text)
        self.assertIn("call_x", text)
        self.assertIn("get_x", text)
        args = "".join(
            json.loads(line[len("data: "):])["delta"]["partial_json"]
            for block in text.split("\n\n")
            for line in block.splitlines()
            if line.startswith("data: ") and '"input_json_delta"' in line
            for _ in [0])
        self.assertEqual(args, '{"a":1}')

    def test_whitespace_bomb_detected_across_chunks(self):
        stream = b"".join([
            _tool_delta_frame(" " * 499, tc_id="call_w"),   # 块内 499 < 500
            _tool_delta_frame("  y", name="fn_w"),          # 跨块累计 501 ≥ 500
            _FINISH_STOP,
            b"data: [DONE]\n\n",
        ])
        self.stub.behavior = {CHAT: ("sse", stream)}
        self._put_upstream("u1", "conv-model")
        status, text, _ = self._stream(None)
        args = "".join(
            json.loads(line[len("data: "):])["delta"]["partial_json"]
            for block in text.split("\n\n")
            for line in block.splitlines()
            if line.startswith("data: ") and '"input_json_delta"' in line
            for _ in [0])
        self.assertEqual(args, " " * 499)  # 炸弹增量丢弃，y 不转发

    def test_pending_args_bounded(self):
        # 2MB args 永不到 id/name：pending 有上限，块中止、流仍完整收尾
        stream = b"".join(
            [_tool_delta_frame("x" * 65536) for _ in range(32)]
            + [_FINISH_STOP, b"data: [DONE]\n\n"])
        self.stub.behavior = {CHAT: ("sse", stream)}
        self._put_upstream("u1", "conv-model")
        status, text, _ = self._stream(None)
        self.assertNotIn('"tool_use"', text)  # 从未启动块
        self.assertIn("message_stop", text)

    # ---------- I17：超长 data 行封顶 ----------

    def test_oversized_data_line_capped(self):
        big = json.dumps({"id": "c1", "choices": [
            {"delta": {"content": "x" * (2 << 20)}, "finish_reason": None}]}
        ).encode()
        stream = b"data: " + big + b"\n\n" + b"data: [DONE]\n\n"
        self.stub.behavior = {CHAT: ("sse", stream)}
        self._put_upstream("u1", "conv-model")
        status, text, _ = self._stream(None)
        self.assertIn("event: error", text)
        self.assertNotIn("message_stop", text)

    # ---------- I18：畸形 /v1/messages → 400 不 500 ----------

    def test_malformed_messages_non_iterable_400(self):
        self._put_upstream("u1", "conv-model")
        status, out = call(f"{self.gw.base_url}{MSG}", "POST",
                           {"model": "conv-model", "max_tokens": 5,
                            "messages": 5})
        self.assertEqual(status, 400)
        self.assertEqual(out["type"], "error")
        self.assertEqual(out["error"]["type"], "invalid_request_error")

    def test_malformed_image_source_400(self):
        self._put_upstream("u1", "conv-model")
        status, out = call(f"{self.gw.base_url}{MSG}", "POST",
                           {"model": "conv-model", "max_tokens": 5,
                            "messages": [{"role": "user", "content": [
                                {"type": "image",
                                 "source": "https://x.example/y.png"}]}]})
        self.assertEqual(status, 400)
        self.assertEqual(out["error"]["type"], "invalid_request_error")


# ---------- 0.1.7 鉴权兼容：x-api-key 入站端到端 ----------

XBRIDGE_KEY = "gw-x-bridge-key"   # 客户入站合成 key（≠ 上游 sk-upstream-0001）


class XApiKeyBridgeTest(unittest.TestCase):
    """x-api-key 单头打两条推理 POST：旧版 401 → 0.1.7 完整信封 200；

    出站仍用上游自己的 key，客户 key 绝不外发（双合成 key 隔离断言）。
    """

    def setUp(self):
        self.gw = GatewayFixture()
        self.stub = BodyStub()
        self.stub.start()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY},
                                 {"id": "x", "key": XBRIDGE_KEY}]})
        self.assertEqual(code, 200)

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _post_apikey(self, path, body):
        req = urllib.request.Request(
            f"{self.gw.base_url}{path}", data=json.dumps(body).encode(),
            method="POST",
            headers={"Content-Type": "application/json",
                     "x-api-key": XBRIDGE_KEY})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def _put_upstream(self):
        seed_upstreams(self.gw.root, {"u1": {"base_url": self.stub.base_url,
                                             "api_key": "sk-upstream-0001",
                                             "models": ["conv-model"]}})

    def _latest_row(self):
        # 评审 Important：成功路径响应可先于审计落库可见——轮询等行，禁裸读 [0]
        deadline = time.monotonic() + 5
        while True:
            with urllib.request.urlopen(urllib.request.Request(
             f"{self.gw.base_url}/api/requests?limit=1",
             headers={"Authorization": f"Bearer {KEY}"}), timeout=5) as r:
                rows = json.loads(r.read())["requests"]
            if rows:
                return rows[0]
            if time.monotonic() > deadline:
                self.fail("审计行 5s 内未可见")
            time.sleep(0.05)

    def test_x_api_key_messages_full_anthropic_envelope(self):
        self.stub.behavior = {CHAT: ("json", (200, _OPENAI_OK))}
        self._put_upstream()
        status, out = self._post_apikey(
            MSG, {"model": "conv-model", "max_tokens": 50, "stream": False,
                  "system": "你是助手",
                  "messages": [{"role": "user", "content": "你好"}]})
        self.assertEqual(status, 200)  # 旧版此处 401 invalid_api_key
        self.assertEqual(out["type"], "message")
        self.assertEqual(out["role"], "assistant")
        self.assertEqual(out["content"][0], {"type": "text", "text": "bridge-ok"})
        self.assertEqual(out["stop_reason"], "end_turn")
        self.assertEqual(out["usage"]["input_tokens"], 7)
        self.assertEqual(out["usage"]["output_tokens"], 2)
        # 出站隔离：上游只见自己的 Bearer；客户 x-api-key 绝不出现
        rec = self.stub.received[0]
        self.assertEqual(rec["path"], CHAT)  # 桥转换照常
        self.assertEqual(rec["headers"].get("authorization"),
                         "Bearer sk-upstream-0001")
        self.assertNotIn("x-api-key", rec["headers"])
        self.assertNotIn(XBRIDGE_KEY, json.dumps(rec["headers"]))
        # 记账与审计：route=客户端路径，key_name 来自 x-api-key 命中
        row = self._latest_row()
        self.assertEqual(row["route"], MSG)
        self.assertEqual(row["model"], "conv-model")
        self.assertEqual(row["tokens_in"], 7)
        self.assertEqual(row["tokens_out"], 2)
        self.assertEqual(row["key_name"], "x")

    def test_x_api_key_chat_completions_shape_unchanged(self):
        self.stub.behavior = {CHAT: ("json", (200, _OPENAI_OK))}
        self._put_upstream()
        status, out = self._post_apikey(
            CHAT, {"model": "conv-model", "max_tokens": 50,
                   "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(status, 200)
        self.assertEqual(out["choices"][0]["message"]["content"], "bridge-ok")
        rec = self.stub.received[0]
        self.assertEqual(rec["path"], CHAT)
        self.assertEqual(rec["headers"].get("authorization"),
                         "Bearer sk-upstream-0001")
        self.assertNotIn(XBRIDGE_KEY, json.dumps(rec["headers"]))
        self.assertEqual(self._latest_row()["key_name"], "x")


if __name__ == "__main__":
    unittest.main()
