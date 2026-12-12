# 0.1.19 S2 无状态 /v1/responses 入站适配——接线测试（#92 §2.2.1）：
# 入站 /v1/responses × 上游（openai 直通 / anthropic_native 反向桥链 /
# 池候选）→ Chat Completions 复用面 → responses 形出站；状态门禁 fail-closed。
# fixture 全脱敏（桩模型名/桩数）。
import json
import time
import unittest
import urllib.request

from atlasfabric_gateway import cloud as cloud_mod
from tests._harness import GatewayFixture, fresh_port, engine_spec, seed_upstreams
from tests.test_bridge_http import CHAT, KEY, BodyStub, call
from tests.test_pools_config import _pool

RESPONSES = "/v1/responses"

_CHAT_OK = {"id": "chatcmpl-r2", "model": "conv-model",
            "choices": [{"finish_reason": "stop",
                         "message": {"role": "assistant",
                                     "content": "responses-ok"}}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 2,
                      "total_tokens": 9}}

_TOOL_CALL = {"id": "call_9", "type": "function",
              "function": {"name": "get_weather",
                           "arguments": '{"city": "x"}'}}
_CHAT_TOOL = {"id": "chatcmpl-r3", "model": "conv-model",
              "choices": [{"finish_reason": "tool_calls",
                           "message": {"role": "assistant", "content": None,
                                       "tool_calls": [_TOOL_CALL]}}],
              "usage": {"prompt_tokens": 5, "completion_tokens": 3,
                        "total_tokens": 8}}


def _sse_frame(obj) -> bytes:
    return ("data: %s\n\n" % json.dumps(obj, ensure_ascii=False)).encode()


_CHAT_SSE = b"".join([
    _sse_frame({"id": "c1", "model": "conv-model",
                "choices": [{"delta": {"role": "assistant", "content": ""},
                             "finish_reason": None}]}),
    _sse_frame({"id": "c1", "model": "conv-model",
                "choices": [{"delta": {"content": "流式"},
                             "finish_reason": None}]}),
    _sse_frame({"id": "c1", "model": "conv-model",
                "choices": [{"delta": {"content": "成功"},
                             "finish_reason": None}]}),
    _sse_frame({"id": "c1", "model": "conv-model",
                "choices": [{"delta": {}, "finish_reason": "stop"}]}),
    _sse_frame({"id": "c1", "model": "conv-model", "choices": [],
                "usage": {"prompt_tokens": 9, "completion_tokens": 5,
                          "total_tokens": 14}}),
    b"data: [DONE]\n\n",
])


def _post_sse(url, body):
    """流式 POST：返回 (status, 原始字节)。"""
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {KEY}")
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, r.read()


def _parse_responses_sse(raw: bytes):
    """named SSE 帧 → (event, payload) 列表。"""
    out = []
    for block in raw.decode("utf-8").split("\n\n"):
        name = data = None
        for line in block.splitlines():
            if line.startswith("event: "):
                name = line[len("event: "):].strip()
            elif line.startswith("data: "):
                data = line[len("data: "):]
        if name is not None and data is not None:
            out.append((name, json.loads(data)))
    return out


class ResponsesHttpTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        self.stub = BodyStub()
        self.stub.start()
        seed_upstreams(self.gw.root, {
            "u1": {"base_url": self.stub.base_url,
                   "api_key": "sk-stub-upstream", "models": ["conv-model"]}})
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _latest_row(self):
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

    # ---------- openai 上游直通（S5 寻址 + 映射） ----------

    def test_non_stream_responses_object(self):
        self.stub.behavior = {CHAT: ("json", (200, _CHAT_OK))}
        status, out = call(
            f"{self.gw.base_url}{RESPONSES}", "POST",
            {"model": "u1/conv-model", "instructions": "be terse",
             "input": "hi"})
        self.assertEqual(status, 200, out)
        self.assertEqual(out["object"], "response")
        self.assertEqual(out["status"], "completed")
        self.assertEqual(out["model"], "u1/conv-model")   # 客户端请求名回显
        self.assertTrue(out["id"].startswith("resp_"))
        item = out["output"][0]
        self.assertEqual(item["type"], "message")
        self.assertEqual(item["content"][0]["type"], "output_text")
        self.assertEqual(item["content"][0]["text"], "responses-ok")
        self.assertEqual(out["usage"]["input_tokens"], 7)
        self.assertEqual(out["usage"]["output_tokens"], 2)
        self.assertEqual(out["usage"]["total_tokens"], 9)
        # 上游拿 Chat 形：instructions→system、input→user、寻址剥离
        rec = self.stub.received[0]
        self.assertEqual(rec["path"], CHAT)
        sent = json.loads(rec["body"])
        self.assertEqual(sent["model"], "conv-model")
        self.assertEqual(sent["messages"], [
            {"role": "system", "content": "be terse"},
            {"role": "user", "content": "hi"}])
        # 记账：route = /v1/responses + usage 三桶
        row = self._latest_row()
        self.assertEqual(row["route"], RESPONSES)
        self.assertEqual(row["model"], "u1/conv-model")
        self.assertEqual(row["upstream"], "u1")
        self.assertEqual(row["tokens_in"], 7)
        self.assertEqual(row["tokens_out"], 2)

    def test_non_stream_function_call_output_item(self):
        self.stub.behavior = {CHAT: ("json", (200, _CHAT_TOOL))}
        status, out = call(
            f"{self.gw.base_url}{RESPONSES}", "POST",
            {"model": "u1/conv-model", "input": "天气？",
             "tools": [{"type": "function", "name": "get_weather",
                        "parameters": {"type": "object", "properties": {}}}]})
        self.assertEqual(status, 200, out)
        fc = out["output"][0]
        self.assertEqual(fc["type"], "function_call")
        self.assertEqual(fc["call_id"], "call_9")
        self.assertEqual(fc["name"], "get_weather")
        self.assertEqual(fc["arguments"], '{"city": "x"}')
        # 上游拿嵌套 chat tools 形
        sent = json.loads(self.stub.received[0]["body"])
        self.assertEqual(sent["tools"], [
            {"type": "function", "function": {
                "name": "get_weather",
                "parameters": {"type": "object", "properties": {}}}}])

    def test_stream_responses_event_sequence(self):
        self.stub.behavior = {CHAT: ("sse", _CHAT_SSE)}
        status, raw = _post_sse(
            f"{self.gw.base_url}{RESPONSES}",
            {"model": "u1/conv-model", "stream": True, "input": "hi"})
        self.assertEqual(status, 200)
        events = _parse_responses_sse(raw)
        names = [n for n, _ in events]
        self.assertEqual(names[0], "response.created")
        self.assertEqual(names[-1], "response.completed")
        for required in ("response.in_progress", "response.output_item.added",
                         "response.content_part.added",
                         "response.output_text.delta",
                         "response.content_part.done",
                         "response.output_item.done"):
            self.assertIn(required, names)
        # Responses 面无 [DONE] 哨兵（response.completed 即终态）
        self.assertNotIn(b"data: [DONE]", raw)
        completed = events[-1][1]["response"]
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["output"][0]["content"][0]["text"],
                         "流式成功")
        self.assertEqual(completed["usage"]["input_tokens"], 9)
        self.assertEqual(completed["usage"]["output_tokens"], 5)
        # 上游流式请求被注入 include_usage（记账/终态 usage 依赖）
        sent = json.loads(self.stub.received[0]["body"])
        self.assertEqual(sent["stream_options"], {"include_usage": True})
        row = self._latest_row()
        self.assertEqual(row["route"], RESPONSES)
        self.assertEqual(row["tokens_in"], 9)
        self.assertEqual(row["tokens_out"], 5)

    # ---------- 状态门禁（fail-closed） ----------

    def test_stateful_previous_response_id_rejected_400(self):
        self.stub.behavior = {CHAT: ("json", (200, _CHAT_OK))}
        status, out = call(
            f"{self.gw.base_url}{RESPONSES}", "POST",
            {"model": "u1/conv-model", "input": "hi",
             "previous_response_id": "resp_prev"})
        self.assertEqual(status, 400)
        self.assertEqual(out["error"]["code"],
                         "unsupported_stateful_response")
        self.assertEqual(out["error"]["type"], "invalid_request_error")
        # fail-closed：零上游触达
        self.assertEqual(self.stub.received, [])
        row = self._latest_row()
        self.assertEqual(row["route"], RESPONSES)
        self.assertEqual(row["error"], "unsupported_stateful_response")

    def test_malformed_input_400_responses_envelope(self):
        status, out = call(
            f"{self.gw.base_url}{RESPONSES}", "POST",
            {"model": "u1/conv-model", "input": 42})
        self.assertEqual(status, 400)
        self.assertEqual(out["error"]["type"], "invalid_request_error")
        row = self._latest_row()
        self.assertEqual(row["error"], "invalid_request")

    def test_upstream_error_passes_openai_envelope(self):
        self.stub.behavior = {CHAT: ("json", (
            429, {"error": {"message": "慢", "type": "rate_limit_error"}}))}
        status, out = call(
            f"{self.gw.base_url}{RESPONSES}", "POST",
            {"model": "u1/conv-model", "input": "hi"})
        self.assertEqual(status, 429)
        self.assertEqual(out["error"]["message"], "慢")
        self.assertEqual(out["error"]["type"], "rate_limit_error")

    def test_no_route_responses_envelope(self):
        status, out = call(
            f"{self.gw.base_url}{RESPONSES}", "POST",
            {"model": "ghost-model", "input": "hi"})
        self.assertEqual(status, 404)
        self.assertEqual(out["error"]["code"], "no_route")

    def test_auth_gate_same_as_chat(self):
        data = json.dumps({"model": "u1/conv-model", "input": "hi"}).encode()
        req = urllib.request.Request(f"{self.gw.base_url}{RESPONSES}",
                                     data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", "Bearer wrong-key")
        try:
            urllib.request.urlopen(req, timeout=5)
            self.fail("expected 401")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 401)
            self.assertEqual(json.loads(e.read())["error"], "invalid_api_key")

    # ---------- 反向桥两级链（anthropic_native 引擎） ----------

    def _seed_native_engine(self, model="anth-eng-model"):
        spec = engine_spec(fresh_port(), "anthropic", models=[model],
                           anthropic_native=True)
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": {"e1": spec}})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        self.assertEqual(code, 200, out)

    def test_anthropic_native_engine_non_stream_chain(self):
        self._seed_native_engine()
        status, out = call(
            f"{self.gw.base_url}{RESPONSES}", "POST",
            {"model": "anth-eng-model", "input": "hi"})
        self.assertEqual(status, 200, out)
        self.assertEqual(out["object"], "response")
        self.assertEqual(out["output"][0]["content"][0]["text"], "reverse-ok")
        # Anthropic usage 三桶恒等（A-B6 口径：input 4 + cache_read 3 + creation 1）
        self.assertEqual(out["usage"]["input_tokens"], 8)
        self.assertEqual(out["usage"]["input_tokens_details"],
                         {"cached_tokens": 3})
        self.assertEqual(out["usage"]["output_tokens"], 2)

    def test_anthropic_native_engine_stream_chain(self):
        self._seed_native_engine()
        status, raw = _post_sse(
            f"{self.gw.base_url}{RESPONSES}",
            {"model": "anth-eng-model", "stream": True, "input": "hi"})
        self.assertEqual(status, 200)
        events = _parse_responses_sse(raw)
        names = [n for n, _ in events]
        self.assertEqual(names[0], "response.created")
        self.assertEqual(names[-1], "response.completed")
        text = "".join(p["delta"] for n, p in events
                       if n == "response.output_text.delta")
        self.assertEqual(text, "流式成功")
        completed = events[-1][1]["response"]
        self.assertEqual(completed["usage"]["input_tokens"], 7)
        self.assertEqual(completed["usage"]["output_tokens"], 5)

    # ---------- 池候选（同池选路面） ----------

    def test_pool_cloud_candidate_responses(self):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-o": {"enabled": True,
                                     "openai_base": self.stub.base_url,
                                     "anthropic_base": None,
                                     "enabled_models": ["cloud-o-model"],
                                     "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)
        self.stub.behavior = {CHAT: ("json", (200, _CHAT_OK))}
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0, "pools": {
                             "fabric-resppool": _pool(candidates=[
                                 {"id": "c1", "priority": 1,
                                  "kind": "cloud", "provider": "prov-o",
                                  "model_id": "cloud-o-model"}])}})
        self.assertEqual(code, 200, out)
        status, out = call(
            f"{self.gw.base_url}{RESPONSES}", "POST",
            {"model": "fabric-resppool", "input": "hi"})
        self.assertEqual(status, 200, out)
        self.assertEqual(out["object"], "response")
        self.assertEqual(out["output"][0]["content"][0]["text"],
                         "responses-ok")
        # 候选改写：上游收物理目标名（池面同则）
        sent = json.loads(self.stub.received[0]["body"])
        self.assertEqual(sent["model"], "cloud-o-model")
        row = self._latest_row()
        self.assertEqual(row["route"], RESPONSES)
        self.assertEqual(row["model"], "prov-o/cloud-o-model")
        self.assertEqual(row["upstream"], "pool:c1")

    def test_unknown_pool_responses_envelope(self):
        status, out = call(
            f"{self.gw.base_url}{RESPONSES}", "POST",
            {"model": "fabric-ghostpool", "input": "hi"})
        self.assertEqual(status, 400)
        self.assertEqual(out["error"]["code"], "unknown_pool")


if __name__ == "__main__":
    unittest.main()
