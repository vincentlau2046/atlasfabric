# 0.1.6 Task 2：数据面桥接线（server.py）——/v1/messages ↔ /v1/chat/completions。
# per-后端 anthropic_native 声明（缺省 false=转换；true=verbatim 直通）；
# usage 记账吃上游原始数据（OpenAI 形），客户端拿 Anthropic 形。
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tests._harness import GatewayFixture, fresh_port, engine_spec, STUB_ENGINE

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
        elif kind == "sse":
            self._send(200, [payload], ctype="text/event-stream")

    def _send(self, status, chunks, ctype="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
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
        spec = {"base_url": base_url or self.stub.base_url,
                "api_key": "sk-upstream-0001", "models": [model]}
        spec.update(over)
        return call(f"{self.gw.base_url}/admin/upstreams", "PUT",
                    {"expected_revision": 0, "upstreams": {uid: spec}})

    def _latest_row(self):
        with urllib.request.urlopen(
                f"{self.gw.base_url}/api/requests?limit=1", timeout=5) as r:
            return json.loads(r.read())["requests"][0]

    # ---------- 校验器 ----------

    def test_anthropic_native_non_bool_rejected_upstream(self):
        code, out = self._put_upstream("u1", "m1", anthropic_native="yes")
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "invalid_config")
        self.assertTrue(any("anthropic_native must be a boolean" in i
                            for i in out["issues"]), out)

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
        self.assertEqual(out["type"], "message")  # echo 体被转成 Anthropic 形
        msg2 = {"model": "native-eng-model", "max_tokens": 8,
                "messages": [{"role": "user", "content": "x"}]}
        status, out2 = call(f"{self.gw.base_url}{MSG}", "POST", msg2)
        self.assertEqual(status, 200)
        self.assertEqual(out2.get("echo_engine"), "stub")  # verbatim 透传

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


if __name__ == "__main__":
    unittest.main()
