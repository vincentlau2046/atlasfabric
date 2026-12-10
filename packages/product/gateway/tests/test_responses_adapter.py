# 0.1.19 S2 无状态 /v1/responses 入站适配——纯映射与流式转换机单元测试
#（#92 §2.2.1；ledger R-O2-2：0.1.19 无原生 responses 目标，一律映射至
# Chat Completions）。fixture 全脱敏（桩模型名/桩数）。
import unittest

from atlasfabric_gateway import anthropic_reverse
from atlasfabric_gateway.server import (
    ChatSseToResponses,
    ResponsesSseChain,
    chat_to_responses,
    chat_usage_to_responses,
    responses_state_reject,
    responses_to_chat,
)


def _chunk(delta=None, finish=None, usage=None):
    """chat.completion.chunk 形（测试桩）。"""
    ch = {"id": "c1", "object": "chat.completion.chunk", "model": "conv-model"}
    if delta is None:
        ch["choices"] = []
        ch["usage"] = usage or {}
        return ch
    ch["choices"] = [{"index": 0, "delta": delta, "finish_reason": finish}]
    return ch


def _resp(**over):
    body = {"model": "conv-model", "input": "hi"}
    body.update(over)
    return body


class StateGateTest(unittest.TestCase):
    def test_non_empty_previous_response_id_rejected(self):
        self.assertTrue(responses_state_reject(
            {"previous_response_id": "resp_abc"}))

    def test_blank_previous_response_id_rejected_fail_closed(self):
        # 空白串也是「非空」——网关无会话状态库，fail-closed
        self.assertTrue(responses_state_reject({"previous_response_id": "  "}))

    def test_absent_or_empty_previous_response_id_passes(self):
        self.assertIsNone(responses_state_reject(_resp()))
        self.assertIsNone(responses_state_reject({"previous_response_id": None}))
        self.assertIsNone(responses_state_reject({"previous_response_id": ""}))
        # 非 dict 交由形状转换拒收（门禁不越权）
        self.assertIsNone(responses_state_reject(None))
        self.assertIsNone(responses_state_reject(42))

    def test_gate_message_names_error_code(self):
        msg = responses_state_reject({"previous_response_id": "resp_abc"})
        self.assertIn("unsupported_stateful_response", msg)


class ResponsesToChatTest(unittest.TestCase):
    def test_string_input_with_instructions(self):
        out = responses_to_chat(_resp(instructions="be terse", input="hi"))
        self.assertEqual(out["model"], "conv-model")
        self.assertEqual(out["messages"], [
            {"role": "system", "content": "be terse"},
            {"role": "user", "content": "hi"}])

    def test_message_items_roles_and_easy_input(self):
        out = responses_to_chat(_resp(input=[
            {"type": "message", "role": "developer", "content": "dev"},
            {"role": "user", "content": "easy"},   # EasyInputMessage（无 type）
            {"type": "message", "role": "assistant", "content": [
                {"type": "output_text", "text": "ok"}]},
        ]))
        self.assertEqual(out["messages"], [
            {"role": "developer", "content": "dev"},
            {"role": "user", "content": "easy"},
            {"role": "assistant", "content": [{"type": "text", "text": "ok"}]}])

    def test_message_item_input_image_part(self):
        url = "data:image/png;base64,AAAA"
        out = responses_to_chat(_resp(input=[
            {"type": "message", "role": "user", "content": [
                {"type": "input_text", "text": "看图"},
                {"type": "input_image", "image_url": url}]}]))
        self.assertEqual(out["messages"], [
            {"role": "user", "content": [
                {"type": "text", "text": "看图"},
                {"type": "image_url", "image_url": {"url": url}}]}])

    def test_standalone_input_image_item(self):
        url = "https://example.invalid/a.png"
        out = responses_to_chat(_resp(input=[
            {"type": "input_image", "image_url": url}]))
        self.assertEqual(out["messages"], [
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": url}}]}])

    def test_function_call_items_merge_into_one_assistant_message(self):
        tc1 = {"id": "call_1", "type": "function",
               "function": {"name": "get_weather",
                            "arguments": '{"city": "x"}'}}
        tc2 = {"id": "call_2", "type": "function",
               "function": {"name": "get_time", "arguments": "{}"}}
        out = responses_to_chat(_resp(input=[
            {"type": "message", "role": "user", "content": "天气？"},
            {"type": "function_call", "call_id": "call_1",
             "name": "get_weather", "arguments": '{"city": "x"}'},
            {"type": "function_call", "call_id": "call_2",
             "name": "get_time", "arguments": "{}"},
            {"type": "function_call_output", "call_id": "call_1",
             "output": "sunny"},
        ]))
        self.assertEqual(out["messages"], [
            {"role": "user", "content": "天气？"},
            {"role": "assistant", "content": None, "tool_calls": [tc1, tc2]},
            {"role": "tool", "tool_call_id": "call_1", "content": "sunny"}])

    def test_function_call_output_structured_output_canonicalized(self):
        out = responses_to_chat(_resp(input=[
            {"type": "function_call_output", "call_id": "call_1",
             "output": {"ok": True}}]))
        self.assertEqual(out["messages"], [
            {"role": "tool", "tool_call_id": "call_1",
             "content": '{"ok": true}'}])

    def test_flat_function_tools_and_tool_choice(self):
        out = responses_to_chat(_resp(
            tools=[
                {"type": "function", "name": "get_weather",
                 "description": "w", "parameters":
                     {"type": "object", "properties": {}},
                 "strict": True},
                {"type": "web_search"},   # 非 function 工具不转发
            ],
            tool_choice={"type": "function", "name": "get_weather"},
            parallel_tool_calls=False))
        self.assertEqual(out["tools"], [
            {"type": "function", "function": {
                "name": "get_weather", "description": "w",
                "parameters": {"type": "object", "properties": {}},
                "strict": True}}])
        self.assertEqual(out["tool_choice"],
                         {"type": "function",
                          "function": {"name": "get_weather"}})
        self.assertIs(out["parallel_tool_calls"], False)

    def test_tool_choice_string_passthrough(self):
        for tc in ("auto", "none", "required"):
            out = responses_to_chat(_resp(
                tools=[{"type": "function", "name": "f"}], tool_choice=tc))
            self.assertEqual(out["tool_choice"], tc)

    def test_sampling_reasoning_and_stream(self):
        out = responses_to_chat(_resp(
            max_output_tokens=100, temperature=0.5, top_p=0.9,
            reasoning={"effort": "high"}, stream=True))
        self.assertEqual(out["max_tokens"], 100)
        self.assertEqual(out["temperature"], 0.5)
        self.assertEqual(out["top_p"], 0.9)
        self.assertEqual(out["reasoning_effort"], "high")
        self.assertIs(out["stream"], True)
        # responses 面的流式记账/终态 usage 依赖 include_usage（setdefault 语义）
        self.assertEqual(out["stream_options"], {"include_usage": True})

    def test_max_output_tokens_invalid_ignored(self):
        out = responses_to_chat(_resp(max_output_tokens=True))
        self.assertNotIn("max_tokens", out)

    def test_unknown_items_skipped(self):
        out = responses_to_chat(_resp(input=[
            {"type": "reasoning", "summary": []},
            {"type": "item_reference", "id": "msg_x"},
            "junk",
            {"type": "message", "role": "user", "content": "hi"}]))
        self.assertEqual(out["messages"],
                         [{"role": "user", "content": "hi"}])

    def test_empty_input_raises(self):
        for bad in ({}, {"input": None}, {"input": []},
                    {"input": 42}, {"input": True}):
            with self.assertRaises(ValueError):
                responses_to_chat(bad)

    def test_non_dict_body_raises(self):
        self.assertRaises(TypeError, responses_to_chat, None)
        self.assertRaises(TypeError, responses_to_chat, [])


class ChatToResponsesTest(unittest.TestCase):
    def test_text_completion(self):
        out = chat_to_responses({
            "id": "chatcmpl-1", "model": "conv-model",
            "choices": [{"finish_reason": "stop",
                         "message": {"role": "assistant",
                                     "content": "responses-ok"}}],
            "usage": {"prompt_tokens": 7, "completion_tokens": 2,
                      "total_tokens": 9}}, model="conv-model")
        self.assertEqual(out["object"], "response")
        self.assertEqual(out["status"], "completed")
        self.assertIsNone(out["incomplete_details"])
        self.assertEqual(out["model"], "conv-model")
        self.assertTrue(out["id"].startswith("resp_"))
        item = out["output"][0]
        self.assertEqual(item["type"], "message")
        self.assertEqual(item["role"], "assistant")
        self.assertEqual(item["status"], "completed")
        self.assertTrue(item["id"].startswith("msg_"))
        self.assertEqual(item["content"],
                         [{"type": "output_text", "text": "responses-ok",
                           "annotations": []}])
        self.assertEqual(out["usage"], {
            "input_tokens": 7,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens": 2,
            "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": 9})

    def test_cached_tokens_mapped(self):
        usage = chat_usage_to_responses({
            "prompt_tokens": 8, "completion_tokens": 1, "total_tokens": 9,
            "prompt_tokens_details": {"cached_tokens": 3}})
        self.assertEqual(usage["input_tokens"], 8)
        self.assertEqual(usage["input_tokens_details"], {"cached_tokens": 3})

    def test_tool_calls_become_function_call_items(self):
        tool_call = {"id": "call_1", "type": "function",
                     "function": {"name": "get_weather",
                                  "arguments": '{"city": "x"}'}}
        chat = {"model": "conv-model",
                "choices": [{"finish_reason": "tool_calls",
                             "message": {"role": "assistant",
                                         "content": None,
                                         "tool_calls": [tool_call]}}],
                "usage": {}}
        out = chat_to_responses(chat)
        self.assertEqual(out["status"], "completed")
        self.assertEqual(out["output"], [{
            "type": "function_call", "status": "completed",
            "call_id": "call_1", "name": "get_weather",
            "arguments": '{"city": "x"}',
            "id": out["output"][0]["id"]}])
        self.assertTrue(out["output"][0]["id"].startswith("fc_"))

    def test_length_finish_maps_incomplete(self):
        out = chat_to_responses({
            "model": "conv-model",
            "choices": [{"finish_reason": "length",
                         "message": {"role": "assistant", "content": "截"}}],
            "usage": {}})
        self.assertEqual(out["status"], "incomplete")
        self.assertEqual(out["incomplete_details"],
                         {"reason": "max_output_tokens"})

    def test_zero_usage_defaults(self):
        usage = chat_usage_to_responses(None)
        self.assertEqual(usage, {
            "input_tokens": 0, "input_tokens_details": {"cached_tokens": 0},
            "output_tokens": 0,
            "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": 0})


class ChatSseToResponsesTest(unittest.TestCase):
    def _machine(self):
        return ChatSseToResponses(model="conv-model")

    @staticmethod
    def _names(events):
        return [name for name, _ in events]

    def test_text_stream_event_sequence(self):
        m = self._machine()
        events = []
        events += m.feed(_chunk({"role": "assistant", "content": ""}))
        events += m.feed(_chunk({"content": "你"}))
        events += m.feed(_chunk({"content": "好"}))
        events += m.feed(_chunk({}, finish="stop"))
        events += m.feed(_chunk(usage={"prompt_tokens": 9,
                                       "completion_tokens": 2,
                                       "total_tokens": 11}))
        events += m.feed("[DONE]")
        self.assertEqual(self._names(events), [
            "response.created", "response.in_progress",
            "response.output_item.added", "response.content_part.added",
            "response.output_text.delta", "response.output_text.delta",
            "response.content_part.done", "response.output_item.done",
            "response.completed"])
        # sequence_number 严格递增
        seqs = [p["sequence_number"] for _, p in events]
        self.assertEqual(seqs, sorted(seqs))
        self.assertEqual(len(set(seqs)), len(seqs))
        created = events[0][1]
        self.assertEqual(created["type"], "response.created")
        self.assertEqual(created["response"]["status"], "in_progress")
        self.assertEqual(created["response"]["output"], [])
        deltas = [p for n, p in events
                  if n == "response.output_text.delta"]
        self.assertEqual("".join(d["delta"] for d in deltas), "你好")
        completed = events[-1][1]["response"]
        self.assertEqual(events[-1][1]["type"], "response.completed")
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(completed["usage"]["input_tokens"], 9)
        self.assertEqual(completed["usage"]["output_tokens"], 2)
        item = completed["output"][0]
        self.assertEqual(item["type"], "message")
        self.assertEqual(item["content"][0]["text"], "你好")
        self.assertTrue(item["id"].startswith("msg_"))
        # added 事件携带 in_progress 形 item 与 output_index
        added = [p for n, p in events if n == "response.output_item.added"][0]
        self.assertEqual(added["output_index"], 0)
        self.assertEqual(added["item"]["type"], "message")
        self.assertEqual(added["item"]["status"], "in_progress")

    def test_tool_stream_event_sequence(self):
        m = self._machine()
        events = []
        events += m.feed(_chunk({"role": "assistant", "content": None}))
        events += m.feed(_chunk({"tool_calls": [
            {"index": 0, "id": "call_1", "type": "function",
             "function": {"name": "get_weather", "arguments": ""}}]}))
        events += m.feed(_chunk({"tool_calls": [
            {"index": 0, "function": {"arguments": '{"a"'}}]}))
        events += m.feed(_chunk({"tool_calls": [
            {"index": 0, "function": {"arguments": ":1}"}}]}))
        events += m.feed(_chunk({}, finish="tool_calls"))
        events += m.feed("[DONE]")
        self.assertEqual(self._names(events), [
            "response.created", "response.in_progress",
            "response.output_item.added",
            "response.function_call_arguments.delta",
            "response.function_call_arguments.delta",
            "response.output_item.done", "response.completed"])
        added = [p for n, p in events
                 if n == "response.output_item.added"][0]
        self.assertEqual(added["item"]["type"], "function_call")
        self.assertEqual(added["item"]["call_id"], "call_1")
        self.assertEqual(added["item"]["name"], "get_weather")
        done = [p for n, p in events if n == "response.output_item.done"][0]
        self.assertEqual(done["item"]["arguments"], '{"a":1}')
        self.assertEqual(done["item"]["status"], "completed")
        completed = events[-1][1]["response"]
        self.assertEqual(completed["output"][0]["type"], "function_call")
        self.assertEqual(completed["output"][0]["call_id"], "call_1")

    def test_finish_without_done_is_error_not_success(self):
        m = self._machine()
        m.feed(_chunk({"role": "assistant", "content": ""}))
        m.feed(_chunk({"content": "半截"}))
        events = m.finish()
        self.assertEqual(self._names(events), ["error"])
        self.assertEqual(events[0][1]["type"], "error")
        # 终态粘滞：其后事件不再产出
        self.assertEqual(m.feed("[DONE]"), [])

    def test_abort_is_error_frame(self):
        m = self._machine()
        events = m.abort("upstream disconnected mid-stream")
        self.assertEqual(self._names(events), ["error"])
        self.assertEqual(m.feed(_chunk({"content": "x"})), [])

    def test_done_without_items_yields_empty_output(self):
        m = self._machine()
        events = m.feed("[DONE]")
        self.assertEqual(self._names(events),
                         ["response.created", "response.in_progress",
                          "response.completed"])
        self.assertEqual(events[-1][1]["response"]["output"], [])


class ResponsesSseChainTest(unittest.TestCase):
    """反向桥两级链：AnthropicSseToChat（内）× ChatSseToResponses（外）。"""

    def test_anthropic_sse_to_responses_events(self):
        machine = ResponsesSseChain(
            anthropic_reverse.AnthropicSseToChat(model="stub-anth-model"))
        events = []
        for ev in (
                {"type": "message_start",
                 "message": {"id": "msg_x", "type": "message",
                             "role": "assistant", "model": "stub-anth-model",
                             "content": [],
                             "usage": {"input_tokens": 4,
                                       "cache_read_input_tokens": 3,
                                       "output_tokens": 0}}},
                {"type": "content_block_start", "index": 0,
                 "content_block": {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": 0,
                 "delta": {"type": "text_delta", "text": "链"}},
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta",
                 "delta": {"stop_reason": "end_turn"},
                 "usage": {"output_tokens": 5}},
                {"type": "message_stop"}):
            events += machine.feed(ev)
        names = [n for n, _ in events]
        self.assertEqual(names[0], "response.created")
        self.assertEqual(names[-1], "response.completed")
        self.assertIn("response.output_text.delta", names)
        completed = events[-1][1]["response"]
        self.assertEqual(completed["output"][0]["content"][0]["text"], "链")
        self.assertEqual(completed["usage"]["input_tokens"], 7)
        self.assertEqual(completed["usage"]["output_tokens"], 5)

    def test_inner_error_chains_to_error_frame(self):
        machine = ResponsesSseChain(
            anthropic_reverse.AnthropicSseToChat(model="stub-anth-model"))
        events = machine.feed({"type": "error", "error": {"message": "炸"}})
        self.assertEqual([n for n, _ in events], ["error"])


if __name__ == "__main__":
    unittest.main()
