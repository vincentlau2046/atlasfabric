# 0.1.19 S3 官方 SDK 契约门禁（#92 §2.2.1 末节 + D1 ②，R-O2-3）：官方
# openai / anthropic Python SDK 直打本地网关（GatewayFixture）——桥转换层
# 的真协议回归，钉住官方客户端的解析面（pydantic 响应模型 / SSE 事件机 /
# 异常族），任何信封字段漂移即 fail：
#   - 正向桥：anthropic.Anthropic → /v1/messages → openai 上游（文本 +
#     tool_use，非流式 + 流式）
#   - 反向桥：openai.OpenAI → /v1/chat/completions → anthropic_native 引擎
#     （_stub_engine.py anthropic 模式，文本 + tool_calls，非流式 + 流式）
#   - /v1/responses（S2 映射面）：openai.OpenAI 非流式 + 流式 +
#     previous_response_id → 400 unsupported_stateful_response
#   - 官方异常族（APIStatusError 族）在网关错误信封下正确抛出
# 依赖面：openai/anthropic 仅 dev 依赖（pyproject [dependency-groups] dev，
# 与 ci.yml gateway pytest 安装行同步 pin）；SDK 未安装时整文件 skip。
# fixture 全脱敏（桩名/桩数）。
import json
import os
import unittest

import pytest

anthropic = pytest.importorskip("anthropic", reason="dev SDK 未安装（R-O2-3 skip-if-no-sdk）")
openai = pytest.importorskip("openai", reason="dev SDK 未安装（R-O2-3 skip-if-no-sdk）")

from tests._harness import (  # noqa: E402
    GatewayFixture,
    engine_spec,
    fresh_port,
    seed_upstreams,
)
from tests.test_bridge_http import CHAT, KEY, BodyStub, call  # noqa: E402

# 本机代理环境变量（all_proxy=socks:// 等）会让 SDK 内建 HTTP 栈拒绝构造
# 客户端——门禁全程 127.0.0.1，代理无意义；setUp 内摘除、tearDown 还原。
_PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
               "http_proxy", "https_proxy", "all_proxy")

# 上游 openai 信封（与 test_bridge_http 同形桩，模型名/数值脱敏）
_OPENAI_OK = {"id": "chatcmpl-s3a", "model": "conv-model",
              "choices": [{"finish_reason": "stop",
                           "message": {"role": "assistant",
                                       "content": "bridge-ok"}}],
              "usage": {"prompt_tokens": 7, "completion_tokens": 2}}

_OPENAI_TOOL = {
    "id": "chatcmpl-s3b", "model": "conv-model",
    "choices": [{
        "finish_reason": "tool_calls",
        "message": {"role": "assistant", "content": None,
                    "tool_calls": [{"id": "call_s3", "type": "function",
                                    "function": {"name": "get_weather",
                                                 "arguments": '{"city": "x"}'}}]},
    }],
    "usage": {"prompt_tokens": 5, "completion_tokens": 3},
}


def _sse_frame(obj) -> bytes:
    return ("data: %s\n\n" % json.dumps(obj, ensure_ascii=False)).encode()


def _chat_sse(*frames: bytes) -> bytes:
    return b"".join(frames) + b"data: [DONE]\n\n"


# 文本 + 工具调用混合流（正向桥 tool_use 聚合面的真协议回归）
_OPENAI_SSE_TEXT_TOOL = _chat_sse(
    _sse_frame({"id": "c1", "model": "conv-model",
                "choices": [{"delta": {"role": "assistant", "content": ""},
                             "finish_reason": None}]}),
    _sse_frame({"id": "c1",
                "choices": [{"delta": {"content": "你好"}, "finish_reason": None}]}),
    _sse_frame({"id": "c1",
                "choices": [{"delta": {"content": "好"}, "finish_reason": None}]}),
    _sse_frame({"id": "c1",
                "choices": [{"delta": {"tool_calls": [{
                    "index": 0, "id": "call_s3", "type": "function",
                    "function": {"name": "get_weather",
                                 "arguments": '{"city": '}}]},
                    "finish_reason": None}]}),
    _sse_frame({"id": "c1",
                "choices": [{"delta": {"tool_calls": [{
                    "index": 0,
                    "function": {"arguments": '"x"}'}}]},
                    "finish_reason": None}]}),
    _sse_frame({"id": "c1",
                "choices": [{"delta": {}, "finish_reason": "tool_calls"}]}),
    _sse_frame({"id": "c1", "choices": [],
                "usage": {"prompt_tokens": 9, "completion_tokens": 2}}),
)

_ANTHROPIC_TOOLS = [{"name": "get_weather", "description": "查天气",
                     "input_schema": {"type": "object",
                                      "properties": {"city": {"type": "string"}},
                                      "required": ["city"]}}]


class OfficialSdkCompatTest(unittest.TestCase):
    """官方 SDK 客户端直打本地网关的跨协议契约门禁（0.1.19 S3）。"""

    def setUp(self):
        self._saved_env = {k: os.environ.pop(k) for k in _PROXY_VARS
                           if k in os.environ}
        self._sdk_clients = []
        self.gw = GatewayFixture()
        self.stub = BodyStub()
        self.stub.start()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)

    def tearDown(self):
        for c in self._sdk_clients:
            try:
                c.close()
            except Exception:
                pass
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()
        os.environ.update(self._saved_env)

    # ── 客户端 ──

    def _anth_client(self, api_key=KEY):
        # 官方 anthropic SDK：base_url 到根（SDK 自拼 /v1/messages）；
        # api_key → x-api-key 头（网关 Bearer 缺席回落面）；关重试即时抛错
        c = anthropic.Anthropic(base_url=self.gw.base_url, api_key=api_key,
                                max_retries=0)
        self._sdk_clients.append(c)
        return c

    def _openai_client(self, api_key=KEY):
        # 官方 openai SDK：base_url 须含 /v1（SDK 自拼 /chat/completions 等）
        c = openai.OpenAI(base_url=self.gw.base_url + "/v1", api_key=api_key,
                          max_retries=0)
        self._sdk_clients.append(c)
        return c

    # ── 接线 ──

    def _seed_openai_upstream(self, model="conv-model"):
        # 云 profile 形（正向桥判定序：仅 openai_base → /v1/messages 桥出）
        seed_upstreams(self.gw.root, {
            "u1": {"base_url": self.stub.base_url,
                   "api_key": "sk-stub-upstream", "models": [model]}})

    def _seed_native_engine(self, model="anth-eng-model"):
        # 引擎声明形（anthropic_native: true → CHAT 入站反桥出 /v1/messages）
        spec = engine_spec(fresh_port(), "anthropic", models=[model],
                           anthropic_native=True)
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": {"e1": spec}})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        self.assertEqual(code, 200, out)

    # ══ 正向桥：anthropic SDK → /v1/messages → openai 上游 ══

    def test_anthropic_sdk_messages_non_stream(self):
        self.stub.behavior = {CHAT: ("json", (200, _OPENAI_OK))}
        self._seed_openai_upstream()
        msg = self._anth_client().messages.create(
            model="conv-model", max_tokens=50, system="你是助手",
            messages=[{"role": "user", "content": "你好"}])
        # 官方 Message 模型解析成功即信封字段齐备（id/type/role/model/content/
        # stop_reason/stop_sequence/usage 缺一即 pydantic fail）
        self.assertEqual(msg.type, "message")
        self.assertEqual(msg.role, "assistant")
        self.assertEqual(msg.model, "conv-model")
        self.assertEqual(msg.stop_reason, "end_turn")
        self.assertIsNone(msg.stop_sequence)
        self.assertEqual(msg.content[0].type, "text")
        self.assertEqual(msg.content[0].text, "bridge-ok")
        self.assertEqual(msg.usage.input_tokens, 7)   # prompt_tokens 恒等
        self.assertEqual(msg.usage.output_tokens, 2)  # completion_tokens 恒等
        # 上游拿 OpenAI 形：路径 + system 顶置 + Bearer + 请求体转换
        rec = self.stub.received[0]
        self.assertEqual(rec["path"], CHAT)
        self.assertTrue(rec["headers"].get("authorization", "")
                        .startswith("Bearer sk-stub-upstream"))
        sent = json.loads(rec["body"])
        self.assertEqual(sent["model"], "conv-model")
        self.assertEqual(sent["max_tokens"], 50)
        self.assertEqual(sent["messages"][0], {"role": "system",
                                               "content": "你是助手"})

    def test_anthropic_sdk_messages_non_stream_tool_use(self):
        self.stub.behavior = {CHAT: ("json", (200, _OPENAI_TOOL))}
        self._seed_openai_upstream()
        msg = self._anth_client().messages.create(
            model="conv-model", max_tokens=50,
            tools=_ANTHROPIC_TOOLS,
            messages=[{"role": "user", "content": "天气？"}])
        self.assertEqual(msg.stop_reason, "tool_use")
        block = msg.content[0]
        self.assertIsInstance(block, anthropic.types.ToolUseBlock)
        self.assertEqual(block.type, "tool_use")
        self.assertEqual(block.id, "call_s3")
        self.assertEqual(block.name, "get_weather")
        self.assertEqual(block.input, {"city": "x"})
        # 上游拿嵌套 openai tools 形（input_schema → parameters）
        sent = json.loads(self.stub.received[0]["body"])
        self.assertEqual(sent["tools"][0]["type"], "function")
        self.assertEqual(sent["tools"][0]["function"]["name"], "get_weather")
        self.assertEqual(sent["tools"][0]["function"]["parameters"]["type"],
                         "object")

    def test_anthropic_sdk_messages_stream_text_and_tool_use(self):
        self.stub.behavior = {CHAT: ("sse", _OPENAI_SSE_TEXT_TOOL)}
        self._seed_openai_upstream()
        # 官方事件机：create(stream=True) → MessageStreamEvent 联合逐帧解析
        events = list(self._anth_client().messages.create(
            model="conv-model", max_tokens=50, stream=True,
            tools=_ANTHROPIC_TOOLS,
            messages=[{"role": "user", "content": "天气？"}]))
        types = [e.type for e in events]
        self.assertEqual(types[0], "message_start")
        self.assertEqual(types[-1], "message_stop")
        self.assertIn("content_block_start", types)
        self.assertIn("content_block_delta", types)
        self.assertIn("content_block_stop", types)
        # 文本增量经官方 delta 模型
        text = "".join(e.delta.text for e in events
                       if e.type == "content_block_delta"
                       and e.delta.type == "text_delta")
        self.assertEqual(text, "你好好")
        # tool_use 块：start 携 id/name，input_json_delta 聚合参数
        starts = [e for e in events if e.type == "content_block_start"
                  and e.content_block.type == "tool_use"]
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0].content_block.name, "get_weather")
        self.assertEqual(starts[0].content_block.id, "call_s3")
        args = "".join(e.delta.partial_json for e in events
                       if e.type == "content_block_delta"
                       and e.delta.type == "input_json_delta")
        self.assertEqual(args, '{"city": "x"}')
        # 终态：message_delta stop_reason + usage 终权值（官方模型字段；
        # message_start 时上游 usage 未达，恒 0 起步——终账在 message_delta）
        md = [e for e in events if e.type == "message_delta"][-1]
        self.assertEqual(md.delta.stop_reason, "tool_use")
        self.assertEqual(md.usage.output_tokens, 2)
        self.assertEqual(md.usage.input_tokens, 9)

    # ══ 反向桥：openai SDK → /v1/chat/completions → anthropic_native 引擎 ══

    def test_openai_sdk_chat_non_stream_reverse(self):
        self._seed_native_engine()
        out = self._openai_client().chat.completions.create(
            model="anth-eng-model",
            messages=[{"role": "system", "content": "你是助手"},
                      {"role": "user", "content": "hi"}])
        # 官方 ChatCompletion 模型解析（id/created/model/object/choices/usage）
        self.assertEqual(out.object, "chat.completion")
        self.assertEqual(out.model, "anth-eng-model")
        self.assertEqual(out.choices[0].finish_reason, "stop")
        self.assertEqual(out.choices[0].message.role, "assistant")
        self.assertEqual(out.choices[0].message.content, "reverse-ok")
        # A-B6 三桶恒等经官方 usage 模型：prompt=4+3+1=8、cached 单列 3
        self.assertEqual(out.usage.prompt_tokens, 8)
        self.assertEqual(out.usage.completion_tokens, 2)
        self.assertEqual(out.usage.total_tokens, 10)
        self.assertEqual(out.usage.prompt_tokens_details.cached_tokens, 3)

    def test_openai_sdk_chat_stream_reverse(self):
        self._seed_native_engine()
        chunks = list(self._openai_client().chat.completions.create(
            model="anth-eng-model", stream=True,
            messages=[{"role": "user", "content": "hi"}]))
        # 官方 ChatCompletionChunk 模型逐帧解析
        self.assertTrue(all(c.object == "chat.completion.chunk"
                            for c in chunks))
        self.assertEqual(chunks[0].choices[0].delta.role, "assistant")
        text = "".join(c.choices[0].delta.content or ""
                       for c in chunks[1:] if c.choices)
        self.assertEqual(text, "流式成功")
        finish = [c for c in chunks if c.choices
                  and c.choices[0].finish_reason is not None]
        self.assertEqual(finish[0].choices[0].finish_reason, "stop")
        usage = [c for c in chunks if not c.choices]
        self.assertEqual(usage[0].usage.prompt_tokens, 7)
        self.assertEqual(usage[0].usage.completion_tokens, 5)

    def test_openai_sdk_chat_non_stream_tool_calls_reverse(self):
        self._seed_native_engine()
        out = self._openai_client().chat.completions.create(
            model="anth-eng-model",
            messages=[{"role": "user", "content": "天气？"}],
            tools=[{"type": "function", "function": {
                "name": "get_weather",
                "parameters": {"type": "object",
                               "properties": {"city": {"type": "string"}}}}}])
        # 上游 tool_use 块 → 官方 tool_calls 模型
        self.assertEqual(out.choices[0].finish_reason, "tool_calls")
        tcs = out.choices[0].message.tool_calls
        self.assertEqual(len(tcs), 1)
        self.assertEqual(tcs[0].type, "function")
        self.assertEqual(tcs[0].id, "toolu_stub1")
        self.assertEqual(tcs[0].function.name, "get_weather")
        self.assertEqual(tcs[0].function.arguments, '{"city": "x"}')

    def test_openai_sdk_chat_stream_tool_calls_reverse(self):
        self._seed_native_engine()
        chunks = list(self._openai_client().chat.completions.create(
            model="anth-eng-model", stream=True,
            messages=[{"role": "user", "content": "天气？"}],
            tools=[{"type": "function", "function": {
                "name": "get_weather",
                "parameters": {"type": "object",
                               "properties": {"city": {"type": "string"}}}}}]))
        deltas = [tc for c in chunks if c.choices
                  for tc in (c.choices[0].delta.tool_calls or [])]
        self.assertEqual(deltas[0].id, "toolu_stub1")
        self.assertEqual(deltas[0].function.name, "get_weather")
        self.assertEqual("".join(d.function.arguments or "" for d in deltas),
                         '{"city": "x"}')
        finish = [c for c in chunks if c.choices
                  and c.choices[0].finish_reason is not None]
        self.assertEqual(finish[0].choices[0].finish_reason, "tool_calls")

    # ══ /v1/responses（S2 映射面）：openai SDK ══

    def test_openai_sdk_responses_non_stream(self):
        self.stub.behavior = {CHAT: ("json", (200, _OPENAI_OK))}
        self._seed_openai_upstream()
        resp = self._openai_client().responses.create(
            model="u1/conv-model", instructions="be terse", input="hi")
        # 官方 Response 模型解析（id/object/created_at/status/output/usage）
        self.assertEqual(resp.object, "response")
        self.assertEqual(resp.status, "completed")
        self.assertEqual(resp.model, "u1/conv-model")
        self.assertTrue(resp.id.startswith("resp_"))
        self.assertEqual(resp.output[0].type, "message")
        self.assertEqual(resp.output[0].role, "assistant")
        self.assertEqual(resp.output[0].content[0].type, "output_text")
        self.assertEqual(resp.output[0].content[0].text, "bridge-ok")
        self.assertEqual(resp.output_text, "bridge-ok")   # 官方聚合属性
        self.assertEqual(resp.usage.input_tokens, 7)
        self.assertEqual(resp.usage.output_tokens, 2)
        self.assertEqual(resp.usage.total_tokens, 9)

    def test_openai_sdk_responses_stream(self):
        self.stub.behavior = {CHAT: ("sse", _chat_sse(
            _sse_frame({"id": "c1", "model": "conv-model",
                        "choices": [{"delta": {"role": "assistant",
                                             "content": ""},
                                     "finish_reason": None}]}),
            _sse_frame({"id": "c1",
                        "choices": [{"delta": {"content": "流式"},
                                     "finish_reason": None}]}),
            _sse_frame({"id": "c1",
                        "choices": [{"delta": {"content": "成功"},
                                     "finish_reason": None}]}),
            _sse_frame({"id": "c1",
                        "choices": [{"delta": {}, "finish_reason": "stop"}]}),
            _sse_frame({"id": "c1", "choices": [],
                        "usage": {"prompt_tokens": 9,
                                  "completion_tokens": 5}}),
        ))}
        self._seed_openai_upstream()
        # 官方事件机：Stream[ResponseStreamEvent] 按 data.type 判别逐帧解析
        events = list(self._openai_client().responses.create(
            model="u1/conv-model", input="hi", stream=True))
        types = [e.type for e in events]
        self.assertEqual(types[0], "response.created")
        self.assertEqual(types[-1], "response.completed")
        for required in ("response.in_progress", "response.output_item.added",
                         "response.content_part.added",
                         "response.output_text.delta",
                         "response.content_part.done",
                         "response.output_item.done"):
            self.assertIn(required, types)
        text = "".join(e.delta for e in events
                       if e.type == "response.output_text.delta")
        self.assertEqual(text, "流式成功")
        self.assertEqual([e.sequence_number for e in events],
                         sorted(e.sequence_number for e in events))
        done = events[-1]
        self.assertEqual(done.response.status, "completed")
        self.assertEqual(done.response.output[0].content[0].text, "流式成功")
        self.assertEqual(done.response.usage.input_tokens, 9)
        self.assertEqual(done.response.usage.output_tokens, 5)

    def test_openai_sdk_responses_previous_response_id_400(self):
        self._seed_openai_upstream()
        with pytest.raises(openai.BadRequestError) as ei:
            self._openai_client().responses.create(
                model="u1/conv-model", input="hi",
                previous_response_id="resp_prev")
        exc = ei.value
        self.assertIsInstance(exc, openai.APIStatusError)
        self.assertEqual(exc.status_code, 400)
        # openai SDK 把 {"error": {…}} 外壳解包后挂 body——code 直接可读
        self.assertEqual(exc.body["code"], "unsupported_stateful_response")
        # fail-closed：零上游触达
        self.assertEqual(self.stub.received, [])

    # ══ 官方异常族（APIStatusError 族）× 网关错误信封 ══

    def test_anthropic_sdk_status_errors(self):
        # 401 invalid_api_key → 官方 AuthenticationError
        with pytest.raises(anthropic.AuthenticationError) as e401:
            self._anth_client(api_key="wrong-key").messages.create(
                model="conv-model", max_tokens=5,
                messages=[{"role": "user", "content": "x"}])
        self.assertIsInstance(e401.value, anthropic.APIStatusError)
        self.assertEqual(e401.value.status_code, 401)
        # 404 no_route（未知模型）→ 官方 NotFoundError
        self._seed_openai_upstream()
        with pytest.raises(anthropic.NotFoundError) as e404:
            self._anth_client().messages.create(
                model="ghost-model", max_tokens=5,
                messages=[{"role": "user", "content": "x"}])
        self.assertIsInstance(e404.value, anthropic.APIStatusError)
        self.assertEqual(e404.value.status_code, 404)
        # 上游 429 透传（桥错误映射保形）→ 官方 RateLimitError
        self.stub.behavior = {CHAT: ("json", (429,
                                              {"error": {"message": "quota"}}))}
        with pytest.raises(anthropic.RateLimitError) as e429:
            self._anth_client().messages.create(
                model="conv-model", max_tokens=5,
                messages=[{"role": "user", "content": "x"}])
        self.assertIsInstance(e429.value, anthropic.APIStatusError)
        self.assertEqual(e429.value.status_code, 429)

    def test_openai_sdk_status_errors(self):
        # 401 → 官方 AuthenticationError（chat 入站共用 401 契约）
        with pytest.raises(openai.AuthenticationError) as e401:
            self._openai_client(api_key="wrong-key").chat.completions.create(
                model="conv-model", messages=[{"role": "user", "content": "x"}])
        self.assertIsInstance(e401.value, openai.APIStatusError)
        self.assertEqual(e401.value.status_code, 401)
        # 404 no_route → 官方 NotFoundError
        self._seed_openai_upstream()
        with pytest.raises(openai.NotFoundError) as e404:
            self._openai_client().chat.completions.create(
                model="ghost-model",
                messages=[{"role": "user", "content": "x"}])
        self.assertIsInstance(e404.value, openai.APIStatusError)
        self.assertEqual(e404.value.status_code, 404)
        # /v1/responses 同信封族：401 同门
        with pytest.raises(openai.AuthenticationError) as er401:
            self._openai_client(api_key="wrong-key").responses.create(
                model="u1/conv-model", input="hi")
        self.assertIsInstance(er401.value, openai.APIStatusError)
        self.assertEqual(er401.value.status_code, 401)
