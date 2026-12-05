# 0.1.6 协议转换桥——CC-Switch 语义移植（transform.rs + streaming.rs）。
# 语义基线裁决（2026-12-06 用户）：弃 IF 翻译层语义，以 CC-Switch 成熟方案为准。
import json
import unittest

from atlasfabric_gateway import translate as tr


def _msg(role, content):
    return {"role": role, "content": content}


# 尖括号 think 标签以拼接构造（本会话传输层会吞该字面量，见台账）。
THINK_OPEN = "<" + "think" + ">"
THINK_CLOSE = "</" + "think" + ">"


class RequestTest(unittest.TestCase):
    def test_system_string_and_billing_header_strip(self):
        body = {"model": "m", "max_tokens": 100,
                "system": "x-anthropic-billing-header: cch=1\n你是一个助手"}
        out = tr.anthropic_to_openai(body)
        self.assertEqual(out["messages"][0],
                         {"role": "system", "content": "你是一个助手"})

    def test_system_array_joined_and_billing_strip(self):
        body = {"model": "m", "max_tokens": 10,
                "system": [{"type": "text", "text": "x-anthropic-billing-header: cch=2\nA"},
                           {"type": "text", "text": "B"}]}
        out = tr.anthropic_to_openai(body)
        self.assertEqual(out["messages"][0]["content"], "A\nB")

    def test_string_content_passthrough(self):
        out = tr.anthropic_to_openai(
            {"model": "m", "max_tokens": 5, "messages": [_msg("user", "hi")]})
        self.assertEqual(out["messages"], [{"role": "user", "content": "hi"}])

    def test_tool_round_trip_ordering(self):
        body = {"model": "m", "max_tokens": 10, "messages": [
            _msg("user", [{"type": "text", "text": "查天气"}]),
            _msg("assistant", [{"type": "tool_use", "id": "t1", "name": "weather",
                                "input": {"city": "北京"}}]),
            _msg("user", [{"type": "tool_result", "tool_use_id": "t1", "content": "晴"},
                          {"type": "text", "text": "谢谢"}]),
        ]}
        out = tr.anthropic_to_openai(body)
        msgs = out["messages"]
        self.assertEqual(msgs[1]["tool_calls"][0]["function"]["name"], "weather")
        self.assertEqual(json.loads(msgs[1]["tool_calls"][0]["function"]["arguments"]),
                         {"city": "北京"})
        # 顺序：assistant(tool_calls) → tool 结果 → user 文本（IF PR#17 H2 语义保留）
        self.assertEqual([m["role"] for m in msgs[1:]], ["assistant", "tool", "user"])
        self.assertEqual(msgs[2], {"role": "tool", "tool_call_id": "t1", "content": "晴"})

    def test_tool_result_nonstring_canonical_json(self):
        body = {"model": "m", "max_tokens": 5, "messages": [
            _msg("user", [{"type": "tool_result", "tool_use_id": "t1",
                           "content": {"b": 1, "a": 2}}])]}
        out = tr.anthropic_to_openai(body)
        # canonical JSON：键序稳定（提示缓存稳定）
        self.assertEqual(out["messages"][0]["content"], '{"a": 2, "b": 1}')

    def test_image_block_to_data_url(self):
        body = {"model": "m", "max_tokens": 5, "messages": [
            _msg("user", [{"type": "image", "source": {
                "type": "base64", "media_type": "image/png", "data": "QUJD"}}])]}
        out = tr.anthropic_to_openai(body)
        self.assertEqual(out["messages"][0]["content"][0]["image_url"]["url"],
                         "data:image/png;base64,QUJD")

    def test_tools_clean_schema_and_no_null_description(self):
        body = {"model": "m", "max_tokens": 5, "tools": [
            {"name": "f1", "input_schema": {"type": "object", "properties": {
                "u": {"type": "string", "format": "uri"}}}},
            {"name": "f2", "type": "BatchTool", "input_schema": {}},
        ], "messages": [_msg("user", "x")]}
        out = tr.anthropic_to_openai(body)
        self.assertEqual(len(out["tools"]), 1)  # BatchTool 过滤
        fn = out["tools"][0]["function"]
        self.assertNotIn("description", fn)     # 缺省省略，不写 null
        self.assertNotIn("format", fn["parameters"]["properties"]["u"])

    def test_clean_schema_root_defaults(self):
        s = tr.clean_schema({"properties": {"a": {"type": "string"}}})
        self.assertEqual(s["type"], "object")
        self.assertIn("properties", s)

    def test_tool_choice_mapping(self):
        cases = [
            ({"type": "any"}, "required"),
            ("any", "required"),
            ({"type": "none"}, "none"),
            ({"type": "tool", "name": "f"},
             {"type": "function", "function": {"name": "f"}}),
        ]
        for tc, want in cases:
            out = tr.anthropic_to_openai(
                {"model": "m", "max_tokens": 5, "tool_choice": tc,
                 "messages": [_msg("user", "x")]})
            self.assertEqual(out["tool_choice"], want, tc)

    def test_o_series_max_completion_tokens(self):
        out = tr.anthropic_to_openai({"model": "o3-mini", "max_tokens": 99,
                                      "messages": [_msg("user", "x")]})
        self.assertEqual(out["max_completion_tokens"], 99)
        self.assertNotIn("max_tokens", out)
        out2 = tr.anthropic_to_openai({"model": "qwen3", "max_tokens": 99,
                                       "messages": [_msg("user", "x")]})
        self.assertEqual(out2["max_tokens"], 99)

    def test_stream_include_usage_injection(self):
        out = tr.anthropic_to_openai({"model": "m", "max_tokens": 5, "stream": True,
                                      "messages": [_msg("user", "x")]})
        self.assertTrue(out["stream_options"]["include_usage"])
        # 客户端已有 stream_options 时只补 include_usage 键
        out2 = tr.anthropic_to_openai(
            {"model": "m", "max_tokens": 5, "stream": True,
             "stream_options": {"foo": 1}, "messages": [_msg("user", "x")]})
        self.assertEqual(out2["stream_options"], {"foo": 1, "include_usage": True})

    def test_sampling_and_stop_passthrough(self):
        out = tr.anthropic_to_openai(
            {"model": "m", "max_tokens": 5, "temperature": 0.5, "top_p": 0.9,
             "stop_sequences": ["END"], "messages": [_msg("user", "x")]})
        self.assertEqual(out["temperature"], 0.5)
        self.assertEqual(out["top_p"], 0.9)
        self.assertEqual(out["stop"], ["END"])

    def test_mid_conversation_system_demoted_to_user(self):
        body = {"model": "m", "max_tokens": 5, "messages": [
            _msg("user", "u1"),
            _msg("assistant", "a1"),
            _msg("system", "新指令"),
            _msg("user", "u2"),
        ]}
        out = tr.anthropic_to_openai(body)
        self.assertEqual([m["role"] for m in out["messages"]],
                         ["user", "assistant", "user", "user"])
        self.assertEqual(out["messages"][2]["content"], "新指令")

    def test_history_thinking_dropped_generic_path(self):
        body = {"model": "m", "max_tokens": 5, "messages": [
            _msg("assistant", [{"type": "thinking", "thinking": "嗯",
                                "signature": "sig"},
                               {"type": "text", "text": "答"}]),
            _msg("user", "继续"),
        ]}
        out = tr.anthropic_to_openai(body)
        self.assertEqual(out["messages"][0], {"role": "assistant", "content": "答"})


class ResponseTest(unittest.TestCase):
    def test_basic_envelope(self):
        resp = {"id": "c1", "model": "m",
                "choices": [{"finish_reason": "stop",
                             "message": {"role": "assistant", "content": "你好"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 3}}
        out = tr.openai_to_anthropic(resp)
        self.assertEqual(out["type"], "message")
        self.assertEqual(out["content"], [{"type": "text", "text": "你好"}])
        self.assertEqual(out["stop_reason"], "end_turn")
        self.assertEqual(out["usage"], {"input_tokens": 10, "output_tokens": 3})

    def test_data_envelope_unwrapped(self):
        inner = {"choices": [{"finish_reason": "stop",
                              "message": {"content": "x"}}], "usage": {}}
        out = tr.openai_to_anthropic({"data": inner, "success": True})
        self.assertEqual(out["content"][0]["text"], "x")

    def test_reasoning_content_to_thinking_block(self):
        resp = {"choices": [{"finish_reason": "stop", "message": {
            "content": "答", "reasoning_content": "想"}}], "usage": {}}
        out = tr.openai_to_anthropic(resp)
        self.assertEqual(out["content"][0], {"type": "thinking", "thinking": "想"})

    def test_leading_inline_think_split(self):
        content = THINK_OPEN + "想过一番" + THINK_CLOSE + "\n最终答案"
        resp = {"choices": [{"finish_reason": "stop", "message": {
            "content": content}}], "usage": {}}
        out = tr.openai_to_anthropic(resp)
        kinds = [c["type"] for c in out["content"]]
        self.assertEqual(kinds, ["thinking", "text"])
        self.assertEqual(out["content"][0],
                         {"type": "thinking", "thinking": "想过一番"})
        self.assertEqual(out["content"][1]["text"], "最终答案")

    def test_no_tag_content_stays_single_text(self):
        resp = {"choices": [{"finish_reason": "stop", "message": {
            "content": "想过一番\n最终答案"}}], "usage": {}}
        out = tr.openai_to_anthropic(resp)
        self.assertEqual(out["content"],
                         [{"type": "text", "text": "想过一番\n最终答案"}])

    def test_unclosed_think_block_not_split(self):
        content = THINK_OPEN + "想了半截没有闭合"
        resp = {"choices": [{"finish_reason": "stop", "message": {
            "content": content}}], "usage": {}}
        out = tr.openai_to_anthropic(resp)
        self.assertEqual(out["content"], [{"type": "text", "text": content}])

    def test_tool_calls_round_trip(self):
        resp = {"choices": [{"finish_reason": "tool_calls", "message": {
            "content": None,
            "tool_calls": [{"id": "c1", "type": "function",
                            "function": {"name": "f", "arguments": '{"a": 1}'}}]}}],
            "usage": {}}
        out = tr.openai_to_anthropic(resp)
        self.assertEqual(out["stop_reason"], "tool_use")
        self.assertEqual(out["content"][0],
                         {"type": "tool_use", "id": "c1", "name": "f", "input": {"a": 1}})

    def test_usage_cache_buckets_identity(self):
        # inclusive 上游：input + cache_read + cache_creation == prompt_tokens
        resp = {"choices": [{"finish_reason": "stop", "message": {"content": "x"}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 7,
                          "prompt_tokens_details": {"cached_tokens": 30,
                                                    "cache_write_tokens": 20}}}
        u = tr.openai_to_anthropic(resp)["usage"]
        self.assertEqual(u["input_tokens"], 50)          # 100-30-20
        self.assertEqual(u["cache_read_input_tokens"], 30)
        self.assertEqual(u["cache_creation_input_tokens"], 20)

    def test_usage_stub_zero_falls_through(self):
        # 桩 0 中转：靠前字段显式 0 视为未上报，真值在低顺位字段（#8041）
        resp = {"choices": [{"finish_reason": "stop", "message": {"content": "x"}}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 5,
                          "cache_read_input_tokens": 0,
                          "prompt_cache_hit_tokens": 40}}
        u = tr.openai_to_anthropic(resp)["usage"]
        self.assertEqual(u["cache_read_input_tokens"], 40)
        self.assertEqual(u["input_tokens"], 60)


def _chunk(delta=None, finish=None, usage=None, cid="c1", model="m"):
    d = {"id": cid, "model": model, "choices": []}
    if delta is not None or finish is not None:
        d["choices"] = [{"delta": delta or {}, "finish_reason": finish}]
    if usage is not None:
        d["usage"] = usage
    return d


def _events(events):
    return [(n, json.loads(json.dumps(d))) for n, d in events]


class SseTest(unittest.TestCase):
    def test_text_stream_event_sequence(self):
        t = tr.SseToAnthropic(model="m")
        evs = []
        evs += t.feed(_chunk(delta={"content": "你"}))
        evs += t.feed(_chunk(delta={"content": "好"}))
        evs += t.feed(_chunk(delta={}, finish="stop",
                             usage={"prompt_tokens": 9, "completion_tokens": 2}))
        evs += t.finish()
        names = [n for n, _ in evs]
        self.assertEqual(names, ["message_start", "content_block_start",
                                 "content_block_delta", "content_block_delta",
                                 "content_block_stop", "message_delta",
                                 "message_stop"])
        # usage 在 message_delta（收尾才知道），input 扣桶后=9
        md = evs[-2][1]
        self.assertEqual(md["delta"]["stop_reason"], "end_turn")
        self.assertEqual(md["usage"]["input_tokens"], 9)
        self.assertEqual(md["usage"]["output_tokens"], 2)

    def test_empty_reasoning_no_block_thrash(self):
        t = tr.SseToAnthropic(model="m")
        evs = t.feed(_chunk(delta={"reasoning_content": "", "content": "x"}))
        names = [n for n, _ in evs]
        # 空 reasoning 不开块：只有 message_start + text 块两事件
        self.assertEqual(names, ["message_start", "content_block_start",
                                 "content_block_delta"])

    def test_multiple_finish_reasons_single_message_delta(self):
        t = tr.SseToAnthropic(model="m")
        t.feed(_chunk(delta={"content": "a"}))
        t.feed(_chunk(delta={}, finish="stop"))                       # 第一个 finish（无 usage）
        t.feed(_chunk(delta={}, finish="stop",                        # kimi 系补 usage 尾块
                      usage={"prompt_tokens": 5, "completion_tokens": 1}))
        evs = t.finish()
        deltas = [d for n, d in evs if n == "message_delta"]
        self.assertEqual(len(deltas), 1)
        self.assertEqual(deltas[0]["usage"]["input_tokens"], 5)

    def test_tool_late_start_buffering(self):
        # arguments 先到、id/name 后到（迟到启动缓冲）
        t = tr.SseToAnthropic(model="m")
        evs = []
        evs += t.feed(_chunk(delta={"tool_calls": [
            {"index": 0, "function": {"arguments": '{"a":'}}]}))
        evs += t.feed(_chunk(delta={"tool_calls": [
            {"index": 0, "id": "t9", "function": {"name": "f", "arguments": '1}'}}]}))
        evs += t.feed(_chunk(delta={}, finish="tool_calls"))
        evs += t.finish()
        starts = [d for n, d in evs if n == "content_block_start"]
        self.assertEqual(len(starts), 1)
        blk = starts[0]["content_block"]
        self.assertEqual((blk["id"], blk["name"]), ("t9", "f"))
        args = "".join(d["delta"]["partial_json"]
                       for n, d in evs if n == "content_block_delta")
        self.assertEqual(json.loads(args), {"a": 1})
        # stop 配对不变量：每个 start 都有 stop
        stops = [d["index"] for n, d in evs if n == "content_block_stop"]
        self.assertEqual(sorted(stops), sorted(d["index"] for n, d in evs
                                               if n == "content_block_start"))

    def test_infinite_whitespace_tool_abort(self):
        t = tr.SseToAnthropic(model="m")
        t.feed(_chunk(delta={"tool_calls": [
            {"index": 0, "id": "t1", "function": {"name": "f"}}]}))
        evs = t.feed(_chunk(delta={"tool_calls": [
            {"index": 0, "function": {"arguments": " " * 600}}]}))
        # 无限空白 bug：该增量不下发
        self.assertEqual([d for n, d in evs if n == "content_block_delta"], [])

    def test_done_terminal_no_events_after(self):
        t = tr.SseToAnthropic(model="m")
        t.feed(_chunk(delta={"content": "x"}))
        evs = t.feed("[DONE]")                       # [DONE] 即终态
        self.assertEqual(evs[-1][0], "message_stop")
        self.assertEqual(t.feed(_chunk(delta={"content": "迟到"})), [])  # 终态后不产事件
        self.assertEqual(t.finish(), [])

    def test_abort_emits_error_not_success(self):
        t = tr.SseToAnthropic(model="m")
        t.feed(_chunk(delta={"content": "x"}))
        evs = t.abort("upstream broke mid-stream")
        self.assertEqual(evs[-1][0], "error")
        self.assertEqual(evs[-1][1]["error"]["type"], "stream_error")
        # 错误后 finish 不再伪装成功终止
        self.assertEqual([n for n, _ in t.finish()], [])

    def test_natural_end_without_finish_still_closes(self):
        # 无 finish_reason 的纯截断（终审 I12 裁决）：已收内容冲刷下发 + event:error，
        # 不伪装成功终止（不发 message_delta/message_stop）
        t = tr.SseToAnthropic(model="m")
        evs = t.feed(_chunk(delta={"content": "半截"}))
        self.assertEqual([n for n, _ in evs][-1], "content_block_delta")
        evs = t.finish()
        self.assertEqual([n for n, _ in evs], ["error"])
        self.assertEqual(evs[-1][1]["error"]["type"], "stream_error")
        self.assertFalse(any(n == "message_stop" for n, _ in evs))

    def test_cache_tokens_in_message_start_when_present(self):
        t = tr.SseToAnthropic(model="m")
        evs = t.feed(_chunk(delta={"content": "x"},
                            usage={"prompt_tokens": 100, "completion_tokens": 0,
                                   "prompt_tokens_details": {"cached_tokens": 30}}))
        start = evs[0][1]["message"]["usage"]
        self.assertEqual(start["input_tokens"], 70)
        self.assertEqual(start["cache_read_input_tokens"], 30)


class ErrorMapTest(unittest.TestCase):
    def test_status_type_mapping(self):
        cases = [(401, "authentication_error"), (403, "authentication_error"),
                 (429, "rate_limit_error"), (400, "invalid_request_error"),
                 (404, "invalid_request_error"), (500, "api_error"), (503, "api_error")]
        for status, etype in cases:
            code, body = tr.map_upstream_error(status, b'{"error": {"message": "boom"}}')
            self.assertEqual(code, status)
            self.assertEqual(body["type"], "error")
            self.assertEqual(body["error"]["type"], etype)
            self.assertIn("boom", body["error"]["message"])

    def test_empty_body_says_so(self):
        code, body = tr.map_upstream_error(502, b"   ")
        self.assertEqual(code, 502)
        self.assertIn("上游未返回错误内容", body["error"]["message"])

    def test_non_json_body_included(self):
        code, body = tr.map_upstream_error(502, b"<html>bad gateway</html>")
        self.assertIn("bad gateway", body["error"]["message"])


class MalformedRequestTest(unittest.TestCase):
    """终审 I18（translate 侧）：畸形输入 fail-closed 抛 TypeError（服务层转 400）；
    裸字符串块规整为 text（不静默丢弃）。"""

    def test_bare_string_in_user_content_normalized_to_text(self):
        out = tr.anthropic_to_openai({"model": "m", "max_tokens": 5,
                                      "messages": [{"role": "user",
                                                    "content": ["hi", 42]}]})
        self.assertEqual(out["messages"][0]["content"],
                         [{"type": "text", "text": "hi"}])

    def test_bare_string_in_assistant_content_normalized(self):
        out = tr.anthropic_to_openai({"model": "m", "max_tokens": 5,
                                      "messages": [{"role": "assistant",
                                                    "content": ["前文", {"type": "text", "text": "后文"}]}]})
        self.assertEqual(out["messages"][0]["content"], "前文\n后文")

    def test_image_source_non_mapping_raises(self):
        with self.assertRaises(TypeError):
            tr.anthropic_to_openai({"model": "m", "max_tokens": 5,
                                    "messages": [{"role": "user", "content": [
                                        {"type": "image",
                                         "source": "https://x.example/y.png"}]}]})

    def test_messages_non_iterable_raises(self):
        with self.assertRaises(TypeError):
            tr.anthropic_to_openai({"model": "m", "max_tokens": 5,
                                    "messages": 5})

    def test_sse_inband_error_object_yields_error_event(self):
        m = tr.SseToAnthropic(model="m")
        events = m.feed({"error": {"message": "inband-boom"}})
        self.assertEqual(events[0][0], "error")
        self.assertIn("inband-boom", json.dumps(events))
        self.assertEqual(m.feed("[DONE]"), [])  # 已终态，不伪装成功收尾

    def test_sse_premature_eof_yields_error(self):
        m = tr.SseToAnthropic(model="m")
        m.feed({"id": "c1", "choices": [
            {"delta": {"content": "partial"}, "finish_reason": None}]})
        events = m.finish()  # 未见过 finish_reason 的 EOF = 截断
        self.assertTrue(any(name == "error" for name, _ in events), events)
        self.assertFalse(any(name == "message_stop" for name, _ in events))

    def test_sse_usage_after_finish_reason_not_lost(self):
        m = tr.SseToAnthropic(model="m")
        m.feed({"id": "c1", "choices": [
            {"delta": {"content": "hi"}, "finish_reason": None}]})
        m.feed({"id": "c1", "choices": [{"delta": {}, "finish_reason": "stop"}]})
        m.feed({"id": "c1", "choices": [],
                "usage": {"prompt_tokens": 9, "completion_tokens": 2}})
        events = m.feed("[DONE]")
        deltas = [d for name, d in events if name == "message_delta"]
        self.assertEqual(len(deltas), 1)
        self.assertEqual(deltas[0]["delta"]["stop_reason"], "end_turn")
        self.assertEqual(deltas[0]["usage"]["input_tokens"], 9)
        self.assertEqual(deltas[0]["usage"]["output_tokens"], 2)

    def test_sse_tool_id_name_split_across_chunks(self):
        m = tr.SseToAnthropic(model="m")
        evs = []
        evs += m.feed({"id": "c1", "choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "call_x",
             "function": {"arguments": '{"a"'}}]}, "finish_reason": None}]})
        evs += m.feed({"id": "c1", "choices": [{"delta": {"tool_calls": [
            {"index": 0, "function": {"name": "get_x", "arguments": ":1}"}}]},
            "finish_reason": None}]})
        evs += m.feed("[DONE]")
        starts = [d for name, d in evs if name == "content_block_start"]
        self.assertEqual(len(starts), 1)
        self.assertEqual(starts[0]["content_block"]["id"], "call_x")
        self.assertEqual(starts[0]["content_block"]["name"], "get_x")
        args = "".join(d["delta"]["partial_json"]
                       for name, d in evs if name == "content_block_delta")
        self.assertEqual(args, '{"a":1}')

    def test_sse_whitespace_bomb_across_chunks(self):
        m = tr.SseToAnthropic(model="m")
        evs = []
        evs += m.feed({"id": "c1", "choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "call_w",
             "function": {"arguments": " " * 499}}]}, "finish_reason": None}]})
        evs += m.feed({"id": "c1", "choices": [{"delta": {"tool_calls": [
            {"index": 0, "function": {"name": "fn_w", "arguments": "  y"}}]},
            "finish_reason": None}]})
        evs += m.feed("[DONE]")
        args = "".join(d["delta"]["partial_json"]
                       for name, d in evs if name == "content_block_delta")
        self.assertEqual(args, " " * 499)  # 跨块累计 501 ≥ 500：炸弹块中止

    def test_sse_pending_args_bounded(self):
        m = tr.SseToAnthropic(model="m")
        for _ in range(40):  # 40 × 64KB，无 id/name 永不启动
            m.feed({"id": "c1", "choices": [{"delta": {"tool_calls": [
                {"index": 0, "function": {"arguments": "x" * 65536}}]},
                "finish_reason": None}]})
        events = m.feed("[DONE]")
        self.assertFalse(any(
            d.get("content_block", {}).get("type") == "tool_use"
            for name, d in events if name == "content_block_start"), events)


if __name__ == "__main__":
    unittest.main()
