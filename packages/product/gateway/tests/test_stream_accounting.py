# 块3 T2 RED：流内失败记账一条（§1.1 流式转发与账本）。
#   - 透传 SSE 的带内错误帧 → _record.error = "inband_error"（保留 200 与已观测用量）；
#   - 桥接 EOF 无 finish_reason（下发 event:error）→ _record.error = "stream_truncated"；
#   - 中途断流：已透传部分有效 + 恰一条记账 + 上游恰一次连接（不重放钉）。
# 复用 test_bridge_http 的桩与记账行轮询垫片。
import json
import time
import unittest
import urllib.request

from atlasfabric_gateway import config
from tests._harness import GatewayFixture, seed_upstreams
from tests._stub import StubUpstream
from tests.test_bridge_http import (CHAT, KEY, MSG, BodyStub, _chunk_frame,
                                    _sse_frame, call)

OPENAI_USAGE = {"prompt_tokens": 11, "completion_tokens": 3}


def _openai_sse(*chunks: bytes) -> bytes:
    return b"".join(chunks)


class StreamAccountingTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        self.stub = BodyStub()
        self.stub.start()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)

    def tearDown(self):
        if getattr(self, "stub_u", None):
            self.stub_u.stop()
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _put_upstream(self, uid, model):
        seed_upstreams(self.gw.root, {uid: {
            "base_url": self.stub.base_url, "api_key": "sk-upstream-0001",
            "models": [model]}})
        return 200

    def _latest_row(self):
        deadline = time.time() + 2.0
        while True:
            with urllib.request.urlopen(
                    f"{self.gw.base_url}/api/requests?limit=1", timeout=5) as r:
                rows = json.loads(r.read())["requests"]
            if rows:
                return rows[0]
            if time.time() >= deadline:
                self.fail("记账行 2s 内未出现")
            time.sleep(0.05)

    def test_passthrough_inband_error_recorded(self):
        """RED：透传 SSE 带内 error 帧 → 客户端见帧（既有），账本 error=inband_error。"""
        stream = _sse_frame({"id": "c1", "choices": [
            {"delta": {"content": "par"}, "finish_reason": None}]})
        stream += b'data: {"error": {"message": "inband-boom"}}\n\n'
        stream += b"data: [DONE]\n\n"
        self.stub.behavior = {CHAT: ("sse", stream)}
        self._put_upstream("u1", "conv-model")
        out = call(f"{self.gw.base_url}{CHAT}", "POST",
                   {"model": "conv-model", "stream": True,
                    "messages": [{"role": "user", "content": "hi"}]})
        status, text = out[0], out[1]
        self.assertEqual(status, 200)
        self.assertIn("inband-boom", text)
        row = self._latest_row()
        self.assertEqual(row["status"], 200)
        self.assertEqual(row["error"], "inband_error")

    def test_bridge_truncation_recorded(self):
        """RED：桥接 SSE 无 finish_reason 即 EOF → 客户端见 event:error（既有
        I12），账本 error=stream_truncated（旧实现 200 无错误）。"""
        stream = _sse_frame({"id": "c1", "choices": [
            {"delta": {"content": "partial"}, "finish_reason": None}]})
        # 无 [DONE]、无 finish_reason —— 干净 EOF 截断
        self.stub.behavior = {CHAT: ("sse", stream)}
        self._put_upstream("u1", "conv-model")
        out = call(f"{self.gw.base_url}{MSG}", "POST",
                   {"model": "conv-model", "max_tokens": 50,
                    "stream": True,
                    "messages": [{"role": "user", "content": "hi"}]})
        status, text = out[0], out[1]
        self.assertEqual(status, 200)
        self.assertIn("event: error", text)
        row = self._latest_row()
        self.assertEqual(row["status"], 200)
        self.assertEqual(row["error"], "stream_truncated")

    def test_midstream_clean_cut_no_replay(self):
        """已送数据不重放：上游提前收流（干净 EOF、无 [DONE]）→ 恰一次上游
        连接、部分字节已达客户端、记账 error=premature_eof（客户端同样未见
        协议终态——账本与客户端终态一致）。"""
        partial = (_sse_frame({"id": "c1", "choices": [
            {"delta": {"content": "par"}, "finish_reason": None}]})
            + _sse_frame({"id": "c1", "choices": [
                {"delta": {"content": "tial"}, "finish_reason": None}]}))
        # midstream_abort 是 StubUpstream 模式（BodyStub 无断流形态）；
        # StubUpstream.received 提供连接计数（hits）
        self.stub_u = StubUpstream({CHAT: ("midstream_abort", partial)})
        self.stub_u.start()
        seed_upstreams(self.gw.root, {"u1": {
            "base_url": self.stub_u.base_url, "api_key": "sk-upstream-0001",
            "models": ["conv-model"]}})
        out = call(f"{self.gw.base_url}{CHAT}", "POST",
                   {"model": "conv-model", "stream": True,
                    "messages": [{"role": "user", "content": "hi"}]})
        status, text = out[0], out[1]
        self.assertEqual(status, 200)
        self.assertIn('"par"', text)  # 部分字节已达客户端（不重放，原样透传）
        self.assertIn('"tial"', text)
        # 不重放钉：上游恰被连接一次
        self.assertEqual(self.stub_u.hits(CHAT), 1)
        row = self._latest_row()
        self.assertEqual(row["error"], "premature_eof")


if __name__ == "__main__":
    unittest.main()


class ScannerHardeningTest(unittest.TestCase):
    """块3 T2 安全评审处置：完成态/错误侦测的 fail-open 与审计逃逸面。"""

    def _scanner(self):
        from atlasfabric_gateway.observability import SseUsageScanner
        return SseUsageScanner()

    def test_empty_data_event_does_not_complete(self):
        s = self._scanner()
        s.feed(b'data:\n\n')  # 空 data 事件：非终态
        s.feed(b'data: {"choices": [{"delta": {}}]}\n\n')  # 随后干净 EOF
        self.assertFalse(s.completed,
                         "空 data 行不得置完成态（上游可借此掩盖截断）")

    def test_overlimit_error_frame_still_accounted(self):
        s = self._scanner()
        big = b'data: {"error": {"message": "' + b"x" * 200_000 + b'"}}\n\n'
        s.feed(big)  # 超长错误帧：采集缓冲丢弃，但错误必须入账
        s.feed(b"data: [DONE]\n\n")
        self.assertTrue(s.error_seen, "超长错误帧不得逃过记账（fail-closed）")
        self.assertTrue(s.completed)

    def test_event_error_with_message_only_data(self):
        s = self._scanner()
        s.feed(b"event: error\n")
        s.feed(b"data: gateway exploded\n\n")  # 非 JSON data（仅消息）
        s.feed(b"data: [DONE]\n\n")
        self.assertTrue(s.error_seen)

    def test_done_only_completes(self):
        s = self._scanner()
        s.feed(b'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}\n\n')
        s.feed(b"data: [DONE]\n\n")
        self.assertTrue(s.completed)
        self.assertFalse(s.error_seen)


class ScannerOverflowTest(unittest.TestCase):
    """块3 T2 安全评审二轮：完整行增量消费 + 未完成行超限 fail-closed。"""

    def _scanner(self):
        from atlasfabric_gateway.observability import SseUsageScanner
        return SseUsageScanner()

    def test_oversize_complete_line_parsed_by_full_grammar(self):
        """超限「完整行」按完整文法消费——错误/终态侦测与普通行同权。"""
        s = self._scanner()
        s.feed(b'data: {"error": {"message": "' + b"x" * 200_000 + b'"}}\n\n')
        self.assertTrue(s.error_seen)  # 完整文法，非子串猜测
        s.feed(b"data: [DONE]\n\n")
        self.assertTrue(s.completed)

    def test_oversize_frame_and_done_same_feed(self):
        """同 feed 内超长「完整行」+ 终态哨兵：完整行按完整文法消费（无溢出），
        [DONE] 照常入账——上限只约束未完成行。"""
        s = self._scanner()
        s.feed(b'data: {"choices": [{"delta": {"content": "'
               + b"x" * 200_000 + b'"}]}\n\ndata: [DONE]\n\n')
        self.assertFalse(s.overflow_seen)
        self.assertTrue(s.completed)
        self.assertFalse(s.error_seen)

    def test_unfinished_overlimit_line_fail_closed(self):
        """无换行超限（未完成行）：整行放弃 + overflow 置位（不子串猜测）。"""
        s = self._scanner()
        s.feed(b'data: {"x": "' + b"y" * 200_000)
        self.assertTrue(s.overflow_seen)
        self.assertFalse(s.completed)
