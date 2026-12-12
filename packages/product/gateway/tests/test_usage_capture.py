# usage/TTFT 采集层（③-3 Task 2）：双协议解析 + SSE 旁路扫描；失败记 0 不扰数据面。
import http.client
import json
import socket
import struct
import time
import unittest
import urllib.request

from atlasfabric_gateway import config
from atlasfabric_gateway.observability import SseUsageScanner, parse_usage

from tests._harness import GatewayFixture, seed_upstreams
from tests._stub import StubUpstream

CHAT = "/v1/chat/completions"
MSG = "/v1/messages"
KEY = "sk-e2e-local-0000000000000000"


class ParseUsageTest(unittest.TestCase):
    def test_openai_non_stream(self):
        body = b'{"usage":{"prompt_tokens":10,"completion_tokens":5,'
        body += b'"prompt_tokens_details":{"cached_tokens":4}}}'
        self.assertEqual(parse_usage(body, "application/json"), (10, 4, 5))

    def test_if_style_cached_field(self):
        body = b'{"usage":{"prompt_tokens":10,"completion_tokens":5,"prompt_tokens_cached":4}}'
        self.assertEqual(parse_usage(body, "application/json"), (10, 4, 5))

    def test_anthropic_non_stream(self):
        # A-B6（块6 T1 审计 D3-18，IF proxy/usage.py@8c9f490:37-81 normalize
        # 语义）：Anthropic input_tokens 仅是未缓存新增输入——tokens_in 总量
        # = input + cache_read + cache_creation；cached 仍单列 cache_read。
        body = (b'{"usage":{"input_tokens":7,"output_tokens":3,'
                b'"cache_read_input_tokens":2,"cache_creation_input_tokens":5}}')
        self.assertEqual(parse_usage(body, "application/json"), (14, 2, 3))

    def test_anthropic_non_stream_without_cache_creation(self):
        body = b'{"usage":{"input_tokens":7,"output_tokens":3,"cache_read_input_tokens":2}}'
        self.assertEqual(parse_usage(body, "application/json"), (9, 2, 3))

    def test_missing_or_malformed_yields_zero(self):
        self.assertEqual(parse_usage(b'{"choices":[]}', "application/json"), (0, 0, 0))
        self.assertEqual(parse_usage(b'not json at all', "application/json"), (0, 0, 0))
        self.assertEqual(parse_usage(b'', "application/json"), (0, 0, 0))
        self.assertEqual(parse_usage(b'{"usage":{"prompt_tokens":"x"}}', "application/json"), (0, 0, 0))

    def test_non_json_content_type_ignored(self):
        body = b'{"usage":{"prompt_tokens":10}}'
        self.assertEqual(parse_usage(body, "text/event-stream"), (0, 0, 0))

    def test_extreme_token_values_sanitized(self):
        # 终审 Important：2^63 溢出 SQLite INTEGER 会丢整条请求行；负值让计数器倒退——非法值记 0
        huge = 2 ** 63
        body = json.dumps({"usage": {"prompt_tokens": huge, "completion_tokens": -2,
                                     "prompt_tokens_details": {"cached_tokens": 1}}}).encode()
        self.assertEqual(parse_usage(body, "application/json"), (0, 1, 0))
        body2 = json.dumps({"usage": {"prompt_tokens": 1e308, "completion_tokens": 5}}).encode()
        self.assertEqual(parse_usage(body2, "application/json"), (0, 0, 5))


class SseUsageScannerTest(unittest.TestCase):
    def test_openai_stream_single_usage_chunk(self):
        s = SseUsageScanner()
        s.feed(b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n')
        s.feed(b'data: {"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":8,'
               b'"prompt_tokens_details":{"cached_tokens":6}}}\n\n')
        s.feed(b'data: [DONE]\n\n')
        self.assertEqual(s.result, (12, 6, 8))

    def test_split_across_chunks(self):
        s = SseUsageScanner()
        s.feed(b'data: {"choices":[],"usage":{"prompt_tok')
        s.feed(b'ens":9,"completion_tokens":2}}\n\n')
        self.assertEqual(s.result, (9, 0, 2))

    def test_anthropic_stream_accumulates(self):
        s = SseUsageScanner()
        s.feed(b'event: message_start\n')
        s.feed(b'data: {"type":"message_start","message":{"usage":{"input_tokens":25,"output_tokens":1,'
               b'"cache_read_input_tokens":4}}}\n\n')
        s.feed(b'event: message_delta\n')
        s.feed(b'data: {"type":"message_delta","usage":{"output_tokens":17}}\n\n')
        self.assertEqual(s.result, (29, 4, 17))  # A-B6：25 input + 4 cache_read 总量口径

    def test_anthropic_stream_cache_creation_counted(self):
        # A-B6：cache_creation_input_tokens 不再全链丢弃——计入 tokens_in 总量
        # （requestlog 无独立列，不单列存储、不扩 schema）
        s = SseUsageScanner()
        s.feed(b'data: {"type":"message_start","message":{"usage":{"input_tokens":25,'
               b'"cache_read_input_tokens":4,"cache_creation_input_tokens":6}}}\n\n')
        self.assertEqual(s.result, (35, 4, 0))

    def test_openai_stream_zero_usage_does_not_clobber(self):
        # A-B7（块6 T1 审计 D3-19，IF proxy/sse_buffer.py@8c9f490:146-158
        # PR#17 H1 同构）：分片/重复/缺字段 usage 块不得把已计 tokens 打回 0。
        s = SseUsageScanner()
        s.feed(b'data: {"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":8,'
               b'"prompt_tokens_details":{"cached_tokens":6}}}\n\n')
        s.feed(b'data: {"choices":[],"usage":{}}\n\n')
        s.feed(b'data: {"choices":[],"usage":{"prompt_tokens":0,"completion_tokens":0}}\n\n')
        self.assertEqual(s.result, (12, 6, 8))

    def test_openai_stream_smaller_usage_does_not_reduce(self):
        # A-B7：按字段 max-not-sum——后到的小值帧不得压低已计字段。
        s = SseUsageScanner()
        s.feed(b'data: {"choices":[],"usage":{"prompt_tokens":12,"completion_tokens":8}}\n\n')
        s.feed(b'data: {"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":3}}\n\n')
        self.assertEqual(s.result, (12, 0, 8))

    def test_anthropic_stream_delta_zero_output_not_clobber(self):
        # A-B7：message_delta output_tokens 为累计值——0 帧不得打回。
        s = SseUsageScanner()
        s.feed(b'data: {"type":"message_start","message":{"usage":'
               b'{"input_tokens":25,"output_tokens":1}}}\n\n')
        s.feed(b'data: {"type":"message_delta","usage":{"output_tokens":17}}\n\n')
        s.feed(b'data: {"type":"message_delta","usage":{"output_tokens":0}}\n\n')
        self.assertEqual(s.result, (25, 0, 17))

    def test_anthropic_stream_delta_repeated_input_keeps_total(self):
        # A-B7：IF 生产实证（sse_buffer.py:146-158 注释）——message_delta 常只报
        # input+output，last-wins 会把含缓存总量打回未含缓存小值；max 保真。
        s = SseUsageScanner()
        s.feed(b'data: {"type":"message_start","message":{"usage":{"input_tokens":25,'
               b'"cache_read_input_tokens":4,"output_tokens":1}}}\n\n')
        s.feed(b'data: {"type":"message_delta","usage":{"input_tokens":25,'
               b'"output_tokens":17}}\n\n')
        self.assertEqual(s.result, (29, 4, 17))

    def test_plain_text_stream_yields_zero(self):
        s = SseUsageScanner()
        s.feed(b'data: hello\n\n')
        s.feed(b': keepalive\n\n')
        self.assertEqual(s.result, (0, 0, 0))

    def test_malformed_lines_do_not_raise(self):
        s = SseUsageScanner()
        s.feed(b'data: {broken json\n\n')
        s.feed(b'\x00\xff irregular bytes\n\n')
        self.assertEqual(s.result, (0, 0, 0))

    def test_ttft_first_content_delta_openai(self):
        # A-B8（块6 T1 审计 D3-20，IF proxy/sse_buffer.py@8c9f490:14-18 v6.1
        # 同构）：TTFT = 首个生成内容 delta——header/首字节/role-only 前言
        # 不算 token（基线明文判定首字节语义为错误）。
        s = SseUsageScanner()
        s.feed(b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n')
        self.assertIsNone(s.ttft_ms, "role-only 前言不得置 TTFT")
        s.feed(b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n')
        self.assertIsNotNone(s.ttft_ms)

    def test_ttft_first_content_delta_anthropic(self):
        s = SseUsageScanner()
        s.feed(b'event: message_start\n')
        s.feed(b'data: {"type":"message_start","message":{"usage":'
               b'{"input_tokens":25}}}\n\n')
        self.assertIsNone(s.ttft_ms, "message_start 前言不得置 TTFT")
        s.feed(b'event: content_block_delta\n')
        s.feed(b'data: {"type":"content_block_delta","delta":'
               b'{"type":"text_delta","text":"hi"}}\n\n')
        self.assertIsNotNone(s.ttft_ms)

    def test_ttft_tool_call_delta_counts(self):
        # OpenAI 工具调用 delta 同为生成内容（任务口径：choices[].delta.content
        # 或 tool_calls 非空）。
        s = SseUsageScanner()
        s.feed(b'data: {"choices":[{"delta":{"tool_calls":'
               b'[{"index":0,"id":"t","function":{"name":"f","arguments":""}}]}}]}\n\n')
        self.assertIsNotNone(s.ttft_ms)

    def test_ttft_input_json_delta_counts(self):
        # Anthropic input_json_delta（wire 键 partial_json）同为生成内容。
        s = SseUsageScanner()
        s.feed(b'data: {"type":"content_block_delta","delta":'
               b'{"type":"input_json_delta","partial_json":"{\\"a\\":1"}}\n\n')
        self.assertIsNotNone(s.ttft_ms)

    def test_ttft_empty_content_delta_not_token(self):
        # 空串 delta 不构成内容 token（IF _has_content_token：非空 str 判据）。
        s = SseUsageScanner()
        s.feed(b'data: {"choices":[{"delta":{"content":""}}]}\n\n')
        s.feed(b'data: {"type":"content_block_delta","delta":'
               b'{"type":"text_delta","text":""}}\n\n')
        self.assertIsNone(s.ttft_ms)

    def test_ttft_content_delta_frozen_not_growing(self):
        # 终审 Important 语义保留：TTFT 固定于首个内容 delta，不随后续增长。
        s = SseUsageScanner()
        s.feed(b'data: {"choices":[{"delta":{"content":"x"}}]}\n\n')
        frozen = s.ttft_ms
        time.sleep(0.06)
        s.feed(b'data: {"choices":[{"delta":{"content":"y"}}]}\n\n')
        self.assertEqual(s.ttft_ms, frozen)

    def test_ttft_content_delta_measured_from_request_start(self):
        start = time.monotonic()
        s = SseUsageScanner(start_monotonic=start)
        time.sleep(0.08)
        s.feed(b'data: {"choices":[{"delta":{"content":"x"}}]}\n\n')
        self.assertGreaterEqual(s.ttft_ms, 60)

    def test_ttft_marked_before_first_feed(self):
        s = SseUsageScanner()
        t0 = time.monotonic()
        s.mark_first_byte()
        s.feed(b'data: {"choices":[{"delta":{"content":"x"}}]}\n\n')
        self.assertIsNotNone(s.ttft_ms)
        self.assertGreaterEqual(s.ttft_ms, 0)
        self.assertLessEqual(s.ttft_ms, int((time.monotonic() - t0) * 1000) + 50)

    def test_ttft_unset_before_mark(self):
        s = SseUsageScanner()
        s.feed(b'data: x\n\n')
        self.assertIsNone(s.ttft_ms)

    def test_ttft_frozen_at_mark_not_growing(self):
        # 终审 Important：TTFT 固定于首块时刻，不随后续生成时间增长
        s = SseUsageScanner()
        s.mark_first_byte()
        frozen = s.ttft_ms
        time.sleep(0.06)
        self.assertEqual(s.ttft_ms, frozen)

    def test_ttft_measured_from_request_start(self):
        # 终审 Important：TTFT = 请求起点 → 首块，而非首块 → 结束
        start = time.monotonic()
        s = SseUsageScanner(start_monotonic=start)
        time.sleep(0.08)
        s.mark_first_byte()
        self.assertGreaterEqual(s.ttft_ms, 60)

    def test_long_line_capped_and_recovers(self):
        # 终审 Important：无换行长事件跨 feed 不得无界累积（每次 feed 复制全部字节）；
        # 超限丢弃采集缓冲、透传不受扰，后续行恢复采集。
        # 0.1.14 I-2：上限对齐 bridge 1MiB（read1 分片常态下 64KiB 误伤合法大行）
        s = SseUsageScanner()
        s.feed(b"data: " + b"x" * (2 << 20))  # 无换行 >1MiB：正是无界累积路径
        self.assertLessEqual(len(s._buffer), 1 << 20)
        s.feed(b'\ndata: {"choices":[],"usage":{"prompt_tokens":3,"completion_tokens":1}}\n\n')
        self.assertEqual(s.result, (3, 0, 1))


class UsageCaptureHttpTest(unittest.TestCase):
    """server 集成：转发路径接旁路采集，token/TTFT 入请求日志；透传字节不变。"""

    SSE_CHUNKS = [
        b'event: message_start\n',
        b'data: {"type":"message_start","message":{"usage":{"input_tokens":25,"output_tokens":1,"cache_read_input_tokens":4}}}\n\n',
        b'event: content_block_delta\n',
        b'data: {"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"hi"}}\n\n',
        b'event: message_delta\n',
        b'data: {"type":"message_delta","usage":{"output_tokens":17}}\n\n',
        b'event: message_stop\n',
        b'data: {"type":"message_stop"}\n\n',
    ]

    def setUp(self):
        self.gw = GatewayFixture()
        self.stub = StubUpstream()
        self.stub.start({
            CHAT: ("json", (200, {"choices": [],
                                  "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                                            "prompt_tokens_details": {"cached_tokens": 4}}})),
            MSG: ("sse", self.SSE_CHUNKS),
        })
        config.write_keys(self.gw.root, [{"id": "k1", "key": KEY}], 0)
        # 0.1.6 桥后 /v1/messages 默认转换；本类钉 anthropic SSE 透传采集契约 → 声明 native
        seed_upstreams(self.gw.root, {
            "u1": {"base_url": self.stub.base_url, "api_key": "sk-upstream",
                   "models": ["demo-model"], "anthropic_native": True},
        })

    def tearDown(self):
        self.gw.stop()
        self.stub.stop()
        self.gw.cleanup()

    def _post(self, path, model="demo-model"):
        conn = http.client.HTTPConnection("127.0.0.1", self.gw.port, timeout=5)
        conn.request("POST", path, body=json.dumps({"model": model, "messages": [], "stream": True}).encode(),
                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {KEY}"})
        resp = conn.getresponse()
        body = resp.read()
        status = resp.status
        conn.close()
        return status, body

    def _latest_row(self):
        with urllib.request.urlopen(urllib.request.Request(
             f"{self.gw.base_url}/api/requests?limit=1",
             headers={"Authorization": f"Bearer {KEY}"}), timeout=5) as r:
            return json.loads(r.read())["requests"][0]

    def test_non_stream_json_tokens_recorded(self):
        status, _ = self._post(CHAT)
        self.assertEqual(status, 200)
        row = self._latest_row()
        self.assertEqual(row["tokens_in"], 10)
        self.assertEqual(row["tokens_in_cached"], 4)
        self.assertEqual(row["tokens_out"], 5)
        # A-B8/IF chat_handlers.py@8c9f490:549-551：非流式不记 TTFT——引擎算完
        # 整响应才回 header，「收到 header」≈总耗时，记为 ttft 会令聚合 TPOT
        # 派生失真；保持 null 不伪造。
        self.assertIsNone(row["ttft_ms"])

    def test_stream_passthrough_bytes_unchanged_and_tokens_recorded(self):
        status, body = self._post(MSG)
        self.assertEqual(status, 200)
        self.assertEqual(body, b"".join(self.SSE_CHUNKS))  # 旁路采集不破坏透传字节序
        row = self._latest_row()
        self.assertEqual(row["tokens_in"], 29)  # A-B6：input 25 + cache_read 4 总量口径
        self.assertEqual(row["tokens_in_cached"], 4)
        self.assertEqual(row["tokens_out"], 17)
        # A-B8：SSE 行 TTFT = 首个内容 delta（server 不再以首字节固定）。
        self.assertIsNotNone(row["ttft_ms"])

    def test_no_usage_json_records_zero(self):
        self.stub.behavior[CHAT] = ("json", (200, {"choices": []}))
        status, _ = self._post(CHAT)
        self.assertEqual(status, 200)
        row = self._latest_row()
        self.assertEqual((row["tokens_in"], row["tokens_in_cached"], row["tokens_out"]), (0, 0, 0))


class ClientWriteFailureTest(unittest.TestCase):
    """终审 Important：客户端断写不得记成功——上游 status/usage 保留、error 明确。"""

    def setUp(self):
        self.gw = GatewayFixture()
        self.stub = StubUpstream()
        big = b'data: {"pad":"' + b"x" * (4 * 1024 * 1024) + b'"}\n\n'
        self.stub.start({CHAT: ("sse", [big] * 8)})  # 32MB：写缓冲必然填满，RST 后必 EPIPE
        config.write_keys(self.gw.root, [{"id": "k1", "key": KEY}], 0)
        seed_upstreams(self.gw.root, {
            "u1": {"base_url": self.stub.base_url, "api_key": "sk-upstream", "models": ["demo-model"]},
        })

    def tearDown(self):
        self.gw.stop()
        self.stub.stop()
        self.gw.cleanup()

    def test_client_disconnect_records_error_not_success(self):
        body = json.dumps({"model": "demo-model", "messages": []}).encode()
        sock = socket.create_connection(("127.0.0.1", self.gw.port), timeout=10)
        sock.sendall(
            b"POST " + CHAT.encode() + b" HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Type: application/json\r\n"
            b"Authorization: Bearer " + KEY.encode() + b"\r\nContent-Length: "
            + str(len(body)).encode() + b"\r\n\r\n" + body)
        buf = b""
        while b"\r\n\r\n" not in buf:  # 等响应头：服务端已开始写
            buf += sock.recv(65536)
        buf += sock.recv(65536)  # 再收一段体
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        sock.close()  # RST：服务端后续 write 必得 EPIPE/ECONNRESET
        row = None
        for _ in range(60):
            try:
                with urllib.request.urlopen(urllib.request.Request(
             f"{self.gw.base_url}/api/requests?limit=5",
             headers={"Authorization": f"Bearer {KEY}"}), timeout=5) as r:
                    rows = json.loads(r.read())["requests"]
                row = next((x for x in rows if x["route"] == CHAT and x["status"] == 200), None)
                if row and row["error"]:
                    break
            except Exception:
                pass
            time.sleep(0.1)
        self.assertIsNotNone(row, "断写请求未入请求日志")
        self.assertEqual(row["error"], "client_write_failed")


if __name__ == "__main__":
    unittest.main()
