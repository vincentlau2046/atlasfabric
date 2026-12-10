# 0.1.19 S1 反向桥单元测试（#92 §2.2.1；ledger R-O2-1）：OpenAI Chat
# Completions → Anthropic /v1/messages 新增转换层。正向桥 translate.py
# 零改动（红线）：本文件只打 anthropic_reverse 新面。
import json
import unittest

from atlasfabric_gateway import anthropic_reverse as rev


def _msg(role, content, **kw):
    m = {"role": role, "content": content}
    m.update(kw)
    return m


class ChatRequestTest(unittest.TestCase):
    def test_system_and_developer_merge_top_level(self):
        body = {"model": "stub-chat-model", "max_tokens": 10,
                "messages": [
                    _msg("system", "你是助手"),
                    _msg("developer", "输出用中文"),
                    _msg("user", "hi"),
                ]}
        out = rev.chat_to_anthropic(body)
        self.assertEqual(out["system"], "你是助手\n输出用中文")
        self.assertEqual([m["role"] for m in out["messages"]], ["user"])

    def test_midstream_system_demoted_to_user(self):
        body = {"model": "m", "max_tokens": 5, "messages": [
            _msg("user", "a"), _msg("system", "中段"), _msg("user", "b")]}
        out = rev.chat_to_anthropic(body)
        self.assertNotIn("system", out)
        # 相邻同角色合并：三条并一条 user，中段 system 内容保留
        self.assertEqual(len(out["messages"]), 1)
        self.assertEqual(out["messages"][0]["content"], [
            {"type": "text", "text": "a"},
            {"type": "text", "text": "中段"},
            {"type": "text", "text": "b"},
        ])

    def test_user_string_content_to_text_block(self):
        out = rev.chat_to_anthropic(
            {"model": "m", "max_tokens": 5,
             "messages": [_msg("user", "hi")]})
        self.assertEqual(out["messages"], [
            {"role": "user", "content": [{"type": "text", "text": "hi"}]}])
        self.assertEqual(out["max_tokens"], 5)

    def test_assistant_tool_calls_to_tool_use(self):
        body = {"model": "m", "max_tokens": 5, "messages": [
            _msg("assistant", None, tool_calls=[
                {"id": "call1", "type": "function",
                 "function": {"name": "weather",
                              "arguments": '{"city": "北京"}'}}])]}
        out = rev.chat_to_anthropic(body)
        self.assertEqual(out["messages"], [
            {"role": "assistant", "content": [
                {"type": "tool_use", "id": "call1", "name": "weather",
                 "input": {"city": "北京"}}]}])

    def test_tool_messages_aggregate_into_user_tool_result(self):
        body = {"model": "m", "max_tokens": 5, "messages": [
            _msg("assistant", None, tool_calls=[
                {"id": "t1", "type": "function",
                 "function": {"name": "weather", "arguments": "{}"}},
                {"id": "t2", "type": "function",
                 "function": {"name": "clock", "arguments": "{}"}},
            ]),
            _msg("tool", "晴", tool_call_id="t1"),
            _msg("tool", "10:00", tool_call_id="t2"),
        ]}
        out = rev.chat_to_anthropic(body)
        self.assertEqual(len(out["messages"]), 2)
        self.assertEqual(out["messages"][1], {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": "晴"},
                {"type": "tool_result", "tool_use_id": "t2",
                 "content": "10:00"},
            ]})

    def test_adjacent_same_role_merged(self):
        body = {"model": "m", "max_tokens": 5, "messages": [
            _msg("user", "a"), _msg("user", "b"),
            _msg("assistant", "x"), _msg("assistant", "y"),
        ]}
        out = rev.chat_to_anthropic(body)
        self.assertEqual([m["role"] for m in out["messages"]],
                         ["user", "assistant"])
        self.assertEqual(out["messages"][0]["content"],
                         [{"type": "text", "text": "a"},
                          {"type": "text", "text": "b"}])
        self.assertEqual(out["messages"][1]["content"],
                         [{"type": "text", "text": "x"},
                          {"type": "text", "text": "y"}])

    def test_full_conversation_alternation_tool_result_first(self):
        body = {"model": "m", "max_tokens": 5,
                "messages": [
                    _msg("system", "你是助手"),
                    _msg("user", "查天气"),
                    _msg("assistant", None, tool_calls=[
                        {"id": "t1", "type": "function",
                         "function": {"name": "weather",
                                      "arguments": '{"city": "北京"}'}}]),
                    _msg("tool", "晴", tool_call_id="t1"),
                    _msg("user", "谢谢"),
                ]}
        out = rev.chat_to_anthropic(body)
        msgs = out["messages"]
        # Anthropic 严格交替：user → assistant → user
        self.assertEqual([m["role"] for m in msgs],
                         ["user", "assistant", "user"])
        # 合并 user 消息内 tool_result 块前置（Anthropic 约束）
        self.assertEqual(msgs[2]["content"], [
            {"type": "tool_result", "tool_use_id": "t1", "content": "晴"},
            {"type": "text", "text": "谢谢"},
        ])

    def test_tools_to_input_schema(self):
        body = {"model": "m", "max_tokens": 5, "messages": [_msg("user", "x")],
                "tools": [
                    {"type": "function", "function": {
                        "name": "f1", "description": "查天气",
                        "parameters": {"type": "object", "properties": {
                            "u": {"type": "string", "format": "uri"}}}}},
                    {"type": "function", "function": {"name": "f2"}},
                    {"type": "web_search"},  # 非 function 工具不转发
                ]}
        out = rev.chat_to_anthropic(body)
        self.assertEqual(out["tools"], [
            {"name": "f1", "description": "查天气",
             "input_schema": {"type": "object", "properties": {
                 "u": {"type": "string"}}}},
            {"name": "f2", "input_schema": {"type": "object",
                                            "properties": {}}},
        ])

    def test_tool_choice_forms(self):
        base = {"model": "m", "max_tokens": 5,
                "messages": [_msg("user", "x")],
                "tools": [{"type": "function",
                           "function": {"name": "f1", "parameters": {}}}]}
        cases = [
            ("auto", {"type": "auto"}),
            ("none", {"type": "none"}),
            ("required", {"type": "any"}),
            ({"type": "function", "function": {"name": "f1"}},
             {"type": "tool", "name": "f1"}),
        ]
        for tc, want in cases:
            out = rev.chat_to_anthropic({**base, "tool_choice": tc})
            self.assertEqual(out["tool_choice"], want)

    def test_tool_choice_absent_tools_omitted(self):
        out = rev.chat_to_anthropic(
            {"model": "m", "max_tokens": 5, "messages": [_msg("user", "x")],
             "tool_choice": "auto"})
        self.assertNotIn("tool_choice", out)

    def test_parallel_tool_calls_false_disables(self):
        out = rev.chat_to_anthropic(
            {"model": "m", "max_tokens": 5, "messages": [_msg("user", "x")],
             "tools": [{"type": "function",
                        "function": {"name": "f1", "parameters": {}}}],
             "tool_choice": "auto", "parallel_tool_calls": False})
        self.assertEqual(out["tool_choice"],
                         {"type": "auto", "disable_parallel_tool_use": True})

    def test_reasoning_effort_to_thinking_budgets(self):
        base = {"model": "m", "max_tokens": 40000,
                "messages": [_msg("user", "x")]}
        for effort, budget in [("minimal", 1024), ("low", 4096),
                               ("medium", 8192), ("high", 16384),
                               ("xhigh", 32768)]:
            out = rev.chat_to_anthropic({**base, "reasoning_effort": effort})
            self.assertEqual(out["thinking"],
                             {"type": "enabled", "budget_tokens": budget},
                             effort)
        # none/未知 → 不声明 thinking
        for effort in ("none", "bogus"):
            out = rev.chat_to_anthropic({**base, "reasoning_effort": effort})
            self.assertNotIn("thinking", out, effort)

    def test_thinking_drops_temperature_and_forced_tool_choice(self):
        body = {"model": "m", "max_tokens": 40000,
                "messages": [_msg("user", "x")],
                "reasoning_effort": "high", "temperature": 0.5, "top_p": 0.9,
                "tools": [{"type": "function",
                           "function": {"name": "f1", "parameters": {}}}],
                "tool_choice": "required"}
        out = rev.chat_to_anthropic(body)
        # thinking 与强制 tool_choice 不兼容：保工具语义（agent 循环的承载
        # 面），丢 thinking；thinking 已不在场 → temperature/top_p 照常透传
        self.assertNotIn("thinking", out)
        self.assertEqual(out["temperature"], 0.5)
        self.assertEqual(out["top_p"], 0.9)
        self.assertEqual(out["tool_choice"], {"type": "any"})

    def test_max_tokens_default_and_completion_form(self):
        out = rev.chat_to_anthropic(
            {"model": "m", "messages": [_msg("user", "x")]})
        self.assertEqual(out["max_tokens"], 4096)  # Anthropic 必填安全兜底
        out = rev.chat_to_anthropic(
            {"model": "m", "max_completion_tokens": 77,
             "messages": [_msg("user", "x")]})
        self.assertEqual(out["max_tokens"], 77)

    def test_thinking_budget_bumps_max_tokens(self):
        out = rev.chat_to_anthropic(
            {"model": "m", "max_tokens": 100, "reasoning_effort": "xhigh",
             "messages": [_msg("user", "x")]})
        self.assertEqual(out["max_tokens"], 32768 + 1024)
        self.assertEqual(out["thinking"]["budget_tokens"], 32768)

    def test_stop_and_stream_and_sampling(self):
        out = rev.chat_to_anthropic(
            {"model": "m", "max_tokens": 5, "stop": "END",
             "temperature": 0.3, "top_p": 0.8, "stream": True,
             "messages": [_msg("user", "x")]})
        self.assertEqual(out["stop_sequences"], ["END"])
        self.assertEqual(out["temperature"], 0.3)
        self.assertEqual(out["top_p"], 0.8)
        self.assertEqual(out["stream"], True)

    def test_multimodal_image_data_url_and_http(self):
        body = {"model": "m", "max_tokens": 5, "messages": [
            _msg("user", [
                {"type": "text", "text": "看图"},
                {"type": "image_url", "image_url": {
                    "url": "data:image/png;base64,QUJD"}},
                {"type": "image_url", "image_url": {
                    "url": "https://example.invalid/cat.png"}},
            ])]}
        out = rev.chat_to_anthropic(body)
        blocks = out["messages"][0]["content"]
        self.assertEqual(blocks[0], {"type": "text", "text": "看图"})
        self.assertEqual(blocks[1], {
            "type": "image",
            "source": {"type": "base64", "media_type": "image/png",
                       "data": "QUJD"}})
        self.assertEqual(blocks[2], {
            "type": "image",
            "source": {"type": "url",
                       "url": "https://example.invalid/cat.png"}})

    def test_empty_assistant_dropped(self):
        out = rev.chat_to_anthropic(
            {"model": "m", "max_tokens": 5, "messages": [
                _msg("user", "a"), _msg("assistant", ""),
                _msg("assistant", None), _msg("user", "b")]})
        # 空assistant剔除后相邻 user 合并（交替约束在剔除后仍成立）
        self.assertEqual(out["messages"], [
            {"role": "user", "content": [{"type": "text", "text": "a"},
                                         {"type": "text", "text": "b"}]}])

    def test_input_not_mutated(self):
        body = {"model": "m", "max_tokens": 5,
                "messages": [_msg("user", "a"), _msg("user", "b")]}
        snapshot = json.dumps(body, sort_keys=True)
        rev.chat_to_anthropic(body)
        self.assertEqual(json.dumps(body, sort_keys=True), snapshot)

    def test_non_dict_body_rejected(self):
        with self.assertRaises(TypeError):
            rev.chat_to_anthropic(["not", "a", "dict"])


class ChatResponseTest(unittest.TestCase):
    def test_text_response_envelope_and_usage_identity(self):
        resp = {"id": "msg_1", "type": "message", "role": "assistant",
                "model": "stub-anth-model",
                "content": [{"type": "text", "text": "你好"}],
                "stop_reason": "end_turn", "stop_sequence": None,
                "usage": {"input_tokens": 4, "cache_read_input_tokens": 3,
                          "cache_creation_input_tokens": 1,
                          "output_tokens": 2}}
        out = rev.anthropic_to_chat(resp, model="stub-anth-model")
        self.assertEqual(out["object"], "chat.completion")
        self.assertEqual(out["id"], "msg_1")
        self.assertEqual(out["model"], "stub-anth-model")
        choice = out["choices"][0]
        self.assertEqual(choice["finish_reason"], "stop")
        self.assertEqual(choice["message"],
                         {"role": "assistant", "content": "你好"})
        # usage 三桶恒等（A-B6 口径）：prompt = input + cache_read + cache_creation
        self.assertEqual(out["usage"], {
            "prompt_tokens": 8, "completion_tokens": 2, "total_tokens": 10,
            "prompt_tokens_details": {"cached_tokens": 3}})

    def test_thinking_blocks_to_reasoning_content(self):
        resp = {"id": "msg_2", "type": "message", "role": "assistant",
                "model": "stub-anth-model",
                "content": [
                    {"type": "thinking", "thinking": "想一步",
                     "signature": "sig"},
                    {"type": "text", "text": "答案"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 1, "output_tokens": 1}}
        out = rev.anthropic_to_chat(resp)
        msg = out["choices"][0]["message"]
        self.assertEqual(msg["reasoning_content"], "想一步")
        self.assertEqual(msg["content"], "答案")

    def test_tool_use_and_finish_fallback(self):
        resp = {"id": "msg_3", "type": "message", "role": "assistant",
                "model": "stub-anth-model",
                "content": [{"type": "tool_use", "id": "t1",
                             "name": "weather",
                             "input": {"city": "北京", "a": 1}}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 1, "output_tokens": 1}}
        out = rev.anthropic_to_chat(resp)
        choice = out["choices"][0]
        self.assertEqual(choice["finish_reason"], "tool_calls")  # 兜底
        self.assertEqual(choice["message"]["content"], None)
        tc = choice["message"]["tool_calls"][0]
        self.assertEqual(tc["id"], "t1")
        self.assertEqual(tc["type"], "function")
        self.assertEqual(tc["function"]["name"], "weather")
        self.assertEqual(json.loads(tc["function"]["arguments"]),
                         {"city": "北京", "a": 1})
        # canonical JSON：键序稳定（正向桥同则）

    def test_stop_reason_map(self):
        base = {"type": "message", "role": "assistant", "model": "m",
                "content": [{"type": "text", "text": "x"}],
                "usage": {"input_tokens": 1, "output_tokens": 1}}
        cases = [("max_tokens", "length"), ("stop_sequence", "stop"),
                 ("tool_use", "tool_calls"), ("refusal", "content_filter"),
                 ("pause_turn", "stop"), ("end_turn", "stop")]
        for stop, want in cases:
            out = rev.anthropic_to_chat({**base, "stop_reason": stop})
            self.assertEqual(out["choices"][0]["finish_reason"], want, stop)
        # 未知 stop_reason → stop（正向桥未知→end_turn 的镜像缺省）
        out = rev.anthropic_to_chat({**base, "stop_reason": "wat"})
        self.assertEqual(out["choices"][0]["finish_reason"], "stop")

    def test_non_dict_response_tolerated(self):
        out = rev.anthropic_to_chat(None, model="m")
        self.assertEqual(out["choices"][0]["message"]["content"], None)
        self.assertEqual(out["usage"]["prompt_tokens"], 0)


def _feed_all(machine, events):
    frames = []
    for ev in events:
        frames.extend(machine.feed(ev))
    return frames


def _start_events(msg_id="msg_s1", model="stub-anth-model"):
    return [
        {"type": "message_start",
         "message": {"id": msg_id, "type": "message", "role": "assistant",
                     "model": model, "content": [],
                     "usage": {"input_tokens": 4,
                               "cache_read_input_tokens": 3,
                               "output_tokens": 0}}},
        {"type": "content_block_start", "index": 0,
         "content_block": {"type": "text", "text": ""}},
    ]


class AnthropicSseToChatTest(unittest.TestCase):
    def test_stream_sequence_role_content_finish_usage_done(self):
        m = rev.AnthropicSseToChat(model="stub-anth-model")
        frames = _feed_all(m, _start_events() + [
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "text_delta", "text": "你"}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "text_delta", "text": "好"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta",
             "delta": {"stop_reason": "end_turn", "stop_sequence": None},
             "usage": {"output_tokens": 5}},
            {"type": "message_stop"},
        ])
        payloads = [p for name, p in frames if name is None]
        self.assertEqual(frames[-1][1], "[DONE]")  # 终态哨兵在最后
        first = payloads[0]
        self.assertEqual(first["object"], "chat.completion.chunk")
        self.assertEqual(first["model"], "stub-anth-model")
        self.assertEqual(first["choices"][0]["delta"],
                         {"role": "assistant", "content": ""})
        contents = [p["choices"][0]["delta"].get("content")
                    for p in payloads[1:-3]]
        self.assertEqual(contents, ["你", "好"])
        finish = payloads[-3]
        self.assertEqual(finish["choices"][0]["delta"], {})
        self.assertEqual(finish["choices"][0]["finish_reason"], "stop")
        usage_chunk = payloads[-2]
        self.assertEqual(usage_chunk["choices"], [])
        self.assertEqual(usage_chunk["usage"]["prompt_tokens"], 7)
        self.assertEqual(usage_chunk["usage"]["completion_tokens"], 5)
        self.assertEqual(usage_chunk["usage"]["prompt_tokens_details"],
                         {"cached_tokens": 3})
        # 终态后 machine 幂等：finish() 不再产出（无截断误报）
        self.assertEqual(m.finish(), [])

    def test_thinking_delta_to_reasoning_content(self):
        m = rev.AnthropicSseToChat(model="m")
        frames = _feed_all(m, [
            {"type": "message_start",
             "message": {"id": "msg_t", "type": "message",
                         "role": "assistant", "model": "m", "content": []}},
            {"type": "content_block_start", "index": 0,
             "content_block": {"type": "thinking", "thinking": ""}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "thinking_delta", "thinking": "想"}},
            {"type": "signature_delta", "index": 0,
             "delta": {"type": "signature_delta", "signature": "sig"}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"},
             "usage": {"output_tokens": 1}},
            {"type": "message_stop"},
        ])
        payloads = [p for name, p in frames if name is None]
        deltas = [p["choices"][0]["delta"] for p in payloads
                  if isinstance(p, dict) and p.get("choices")]
        self.assertIn({"reasoning_content": "想"}, deltas)
        # signature_delta 不产出帧
        self.assertNotIn({"signature": "sig"}, deltas)

    def test_tool_use_stream_arguments_accumulate(self):
        m = rev.AnthropicSseToChat(model="m")
        frames = _feed_all(m, [
            {"type": "message_start",
             "message": {"id": "msg_tool", "type": "message",
                         "role": "assistant", "model": "m", "content": []}},
            {"type": "content_block_start", "index": 0,
             "content_block": {"type": "tool_use", "id": "t1",
                               "name": "weather", "input": {}}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "input_json_delta",
                       "partial_json": '{"city"'}},
            {"type": "content_block_delta", "index": 0,
             "delta": {"type": "input_json_delta",
                       "partial_json": ': "北京"}'}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"},
             "usage": {"output_tokens": 3}},
            {"type": "message_stop"},
        ])
        payloads = [p for name, p in frames if name is None]
        tool_deltas = [p["choices"][0]["delta"]["tool_calls"][0]
                       for p in payloads if isinstance(p, dict)
                       and p.get("choices")
                       and p["choices"][0]["delta"].get("tool_calls")]
        self.assertEqual(tool_deltas[0], {
            "index": 0, "id": "t1", "type": "function",
            "function": {"name": "weather", "arguments": ""}})
        args = "".join(td["function"].get("arguments", "")
                       for td in tool_deltas[1:])
        self.assertEqual(args, '{"city": "北京"}')
        finish = [p for p in payloads if isinstance(p, dict)
                  and p.get("choices")
                  and p["choices"][0]["finish_reason"] is not None]
        self.assertEqual(finish[0]["choices"][0]["finish_reason"],
                         "tool_calls")

    def test_inband_error_frame_not_fake_success(self):
        m = rev.AnthropicSseToChat(model="m")
        frames = _feed_all(m, [
            {"type": "message_start",
             "message": {"id": "msg_e", "type": "message",
                         "role": "assistant", "model": "m", "content": []}},
            {"type": "error",
             "error": {"type": "overloaded_error",
                       "message": "上游过载"}},
        ])
        # role 首 chunk 后单条 data 行错误帧（OpenAI 形 {"error": …}），
        # 其后无 finish/usage/[DONE]（不伪装成功）
        self.assertEqual(len(frames), 2)
        name, payload = frames[1]
        self.assertIsNone(name)  # 纯 data 行（OpenAI chunk 无事件名）
        self.assertEqual(payload["error"]["message"], "上游过载")
        self.assertEqual(m.feed({"type": "message_stop"}), [])  # 终态粘滞
        self.assertEqual(m.finish(), [])

    def test_finish_without_message_stop_is_error(self):
        m = rev.AnthropicSseToChat(model="m")
        _feed_all(m, _start_events())
        frames = m.finish()
        self.assertEqual(len(frames), 1)
        self.assertIn("error", frames[0][1])
        self.assertEqual(frames[0][1]["error"]["message"],
                         "upstream stream ended without completion")

    def test_abort_after_terminal_noop(self):
        m = rev.AnthropicSseToChat(model="m")
        _feed_all(m, _start_events() + [{"type": "message_stop"}])
        self.assertEqual(m.abort("late"), [])

    def test_stop_reason_last_wins(self):
        m = rev.AnthropicSseToChat(model="m")
        frames = _feed_all(m, [
            {"type": "message_start",
             "message": {"id": "x", "type": "message", "role": "assistant",
                         "model": "m", "content": []}},
            {"type": "message_delta", "delta": {"stop_reason": "max_tokens"},
             "usage": {"output_tokens": 1}},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"},
             "usage": {"output_tokens": 2}},
            {"type": "message_stop"},
        ])
        payloads = [p for name, p in frames if name is None]
        finish = [p for p in payloads if isinstance(p, dict)
                  and p.get("choices")
                  and p["choices"][0]["finish_reason"] is not None]
        self.assertEqual(finish[0]["choices"][0]["finish_reason"], "stop")
        # usage 单调合并（A-B7 max 同则）：末帧 output_tokens 2
        self.assertEqual(payloads[-2]["usage"]["completion_tokens"], 2)

    def test_chat_sse_bytes_data_line_shape(self):
        blob = rev.chat_sse_bytes({"a": 1})
        self.assertEqual(blob, b'data: {"a": 1}\n\n')
        self.assertEqual(rev.chat_sse_bytes("[DONE]"), b"data: [DONE]\n\n")


class UpstreamErrorMapTest(unittest.TestCase):
    def test_anthropic_error_body_to_openai_envelope(self):
        raw = json.dumps(
            {"type": "error",
             "error": {"type": "rate_limit_error", "message": "慢"}}).encode()
        status, env = rev.map_upstream_error_to_chat(429, raw)
        self.assertEqual(status, 429)
        self.assertEqual(env, {"error": {"message": "慢",
                                         "type": "rate_limit_error",
                                         "code": "rate_limit_error"}})

    def test_non_json_body_message(self):
        status, env = rev.map_upstream_error_to_chat(502, b"bad gateway text")
        self.assertEqual(status, 502)
        self.assertEqual(env["error"]["message"], "bad gateway text")
        self.assertEqual(env["error"]["type"], "api_error")

    def test_empty_body_fallback_message(self):
        _status, env = rev.map_upstream_error_to_chat(500, b"")
        self.assertTrue(env["error"]["message"])


if __name__ == "__main__":
    unittest.main()
