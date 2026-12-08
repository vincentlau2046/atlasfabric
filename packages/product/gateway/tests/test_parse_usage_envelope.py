# 块3 T3 RED：包装响应 token 口径一致（§1.1 流式转发与账本）。
# translate.openai_to_anthropic 对客户端解 {"data":{…}} 信封（客户端看到
# message.usage），而 parse_usage 只读顶层 usage——信封响应的账本记 0 token，
# 客户端与账本口径不一致。修法：顶层缺 usage 时按同规则解 data 信封。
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


if __name__ == "__main__":
    unittest.main()
