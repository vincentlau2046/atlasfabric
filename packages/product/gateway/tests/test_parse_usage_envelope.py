# 块3 T3 RED：包装响应 token 口径一致（§1.1 流式转发与账本）。
# translate.openai_to_anthropic 对客户端解 {"data":{…}} 信封（客户端看到
# message.usage），而 parse_usage 只读顶层 usage——信封响应的账本记 0 token，
# 客户端与账本口径不一致。修法：顶层缺 usage 时按同规则解 data 信封。
import json
import unittest

from atlasfabric_gateway import observability as obs


class ParseUsageEnvelopeTest(unittest.TestCase):
    def test_envelope_usage_counted(self):
        body = (b'{"data": {"id": "c1", "choices": [{"finish_reason": "stop",'
                b'  "message": {"role": "assistant", "content": "ok"}}],'
                b'  "usage": {"prompt_tokens": 9, "completion_tokens": 4}}}')
        self.assertEqual(obs.parse_usage(body, "application/json"), (9, 0, 4))

    def test_top_level_usage_still_wins(self):
        body = (b'{"usage": {"prompt_tokens": 5, "completion_tokens": 1},'
                b' "data": {"usage": {"prompt_tokens": 99, "completion_tokens": 98}}}')
        self.assertEqual(obs.parse_usage(body, "application/json"), (5, 0, 1))

    def test_no_usage_anywhere_zero(self):
        self.assertEqual(obs.parse_usage(b'{"data": {"choices": []}}',
                                         "application/json"), (0, 0, 0))

    def test_envelope_usage_anthropic_total(self):
        # A-B6（块6 T1 审计 D3-18）：信封内 Anthropic 形 usage 同总量口径
        # （input + cache_read + cache_creation），cached 单列 cache_read。
        body = (b'{"data": {"usage": {"input_tokens": 7, "output_tokens": 3,'
                b'  "cache_read_input_tokens": 2, "cache_creation_input_tokens": 5}}}')
        self.assertEqual(obs.parse_usage(body, "application/json"), (14, 2, 3))


if __name__ == "__main__":
    unittest.main()


class UsageDetailSplitTest(unittest.TestCase):
    """C1 · T-18（0.1.57，评审 C1-1）：计量面缓存分列——Anthropic 写价
    （cache_creation）与读价（cache_read）不得压扁；usage 缺席=None（未知，
    区别已知零）；tokens_in 恒总输入（含两缓存分量）。"""

    def test_anthropic_shape_split(self):
        body = json.dumps({"usage": {
            "input_tokens": 100, "cache_read_input_tokens": 400,
            "cache_creation_input_tokens": 50, "output_tokens": 10}}).encode()
        d = obs.parse_usage_detail(body, "application/json")
        self.assertEqual(d, {"tokens_in": 550, "cache_read": 400,
                             "cache_creation": 50, "tokens_out": 10})
        # 旧 3 元组口径不回归（总量一致）
        self.assertEqual(obs.parse_usage(body, "application/json"),
                         (550, 400, 10))

    def test_openai_shape_creation_is_zero(self):
        body = json.dumps({"usage": {
            "prompt_tokens": 1000, "output_tokens": 20,
            "prompt_tokens_details": {"cached_tokens": 400}}}).encode()
        d = obs.parse_usage_detail(body, "application/json")
        self.assertEqual(d, {"tokens_in": 1000, "cache_read": 400,
                             "cache_creation": 0, "tokens_out": 20})

    def test_missing_usage_is_none_known_zero_is_zero_dict(self):
        self.assertIsNone(obs.parse_usage_detail(b"{}", "application/json"))
        self.assertIsNone(obs.parse_usage_detail(b"not-json", "application/json"))
        self.assertIsNone(obs.parse_usage_detail(b"", "application/json"))
        zero = obs.parse_usage_detail(
            json.dumps({"usage": {"input_tokens": 0, "output_tokens": 0}}).encode(),
            "application/json")
        self.assertEqual(zero, {"tokens_in": 0, "cache_read": 0,
                                "cache_creation": 0, "tokens_out": 0})

    def test_scanner_detail_accumulates_cache_split(self):
        s = obs.SseUsageScanner(0.0)
        frames = [
            b'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":100,"cache_read_input_tokens":400,"cache_creation_input_tokens":50,"output_tokens":1}}}\n\n',
            b'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":9}}\n\n',
        ]
        for f in frames:
            s.feed(f)
        self.assertEqual(s.result_detail,
                         {"tokens_in": 550, "cache_read": 400,
                          "cache_creation": 50, "tokens_out": 9})
        self.assertEqual(s.result, (550, 400, 9))   # 旧口径不回归


if __name__ == "__main__":
    unittest.main()
