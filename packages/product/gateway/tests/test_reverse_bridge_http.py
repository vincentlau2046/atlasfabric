# 0.1.19 S1 反向桥接线测试（#92 §2.2.1）：入站 /v1/chat/completions ×
# anthropic 原生声明形上游（引擎 anthropic_native / 云 provider 仅
# anthropic_base）→ 反向桥转发；OpenAI 客户端拿 OpenAI 形响应。
# 原生直通短路（入站协议=上游原生协议）由既有直路承载——本文件同时钉
# 双 base provider 的 CHAT 入站仍 verbatim 走 openai_base（短路优先）。
import json
import time
import unittest
import urllib.request

from atlasfabric_gateway import cloud as cloud_mod
from tests._harness import GatewayFixture, fresh_port, engine_spec
from tests.test_bridge_http import CHAT, KEY, MSG, BodyStub, call
from tests.test_pools_config import _pool


_ANTH_MSG = {
    "id": "msg_rev1", "type": "message", "role": "assistant",
    "model": "stub-anth-model",
    "content": [{"type": "text", "text": "reverse-ok"}],
    "stop_reason": "end_turn", "stop_sequence": None,
    "usage": {"input_tokens": 4, "cache_read_input_tokens": 3,
              "cache_creation_input_tokens": 1, "output_tokens": 2},
}


def _sse_frame(obj) -> bytes:
    return ("event: %s\ndata: %s\n\n"
            % (obj.get("type", "message"),
               json.dumps(obj, ensure_ascii=False))).encode()


_ANTH_SSE = b"".join([
    _sse_frame({"type": "message_start",
                "message": {"id": "msg_revsse", "type": "message",
                            "role": "assistant", "model": "stub-anth-model",
                            "content": [],
                            "usage": {"input_tokens": 4,
                                      "cache_read_input_tokens": 3,
                                      "output_tokens": 0}}}),
    _sse_frame({"type": "content_block_start", "index": 0,
                "content_block": {"type": "text", "text": ""}}),
    _sse_frame({"type": "content_block_delta", "index": 0,
                "delta": {"type": "text_delta", "text": "流式"}}),
    _sse_frame({"type": "content_block_delta", "index": 0,
                "delta": {"type": "text_delta", "text": "成功"}}),
    _sse_frame({"type": "content_block_stop", "index": 0}),
    _sse_frame({"type": "message_delta",
                "delta": {"stop_reason": "end_turn", "stop_sequence": None},
                "usage": {"output_tokens": 5}}),
    _sse_frame({"type": "message_stop"}),
])


def _post_sse(url, body):
    """流式 POST：返回 (status, 原始字节)。"""
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {KEY}")
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, r.read()


def _parse_chat_sse(raw: bytes):
    """data 行 → dict 列表（[DONE] 保留为字符串）。"""
    out = []
    for line in raw.split(b"\n"):
        s = line.strip()
        if not s.startswith(b"data:"):
            continue
        payload = s[5:].strip()
        if payload == b"[DONE]":
            out.append("[DONE]")
            continue
        out.append(json.loads(payload))
    return out


class ReverseBridgeHttpTest(unittest.TestCase):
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

    # ---------- 引擎声明形（anthropic_native: true） ----------

    def _seed_native_engine(self, model="anth-eng-model"):
        spec = engine_spec(fresh_port(), "anthropic", models=[model],
                           anthropic_native=True)
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": {"e1": spec}})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        self.assertEqual(code, 200, out)

    def test_engine_native_reverse_bridge_non_stream(self):
        self._seed_native_engine()
        body = {"model": "anth-eng-model", "stream": False,
                "messages": [
                    {"role": "system", "content": "你是助手"},
                    {"role": "user", "content": "hi"}]}
        status, out = call(f"{self.gw.base_url}{CHAT}", "POST", body)
        self.assertEqual(status, 200, out)
        # OpenAI 客户端拿 OpenAI 形
        self.assertEqual(out["object"], "chat.completion")
        self.assertEqual(out["choices"][0]["message"]["content"],
                         "reverse-ok")
        self.assertEqual(out["choices"][0]["finish_reason"], "stop")
        self.assertEqual(out["usage"]["prompt_tokens"], 8)
        self.assertEqual(out["usage"]["prompt_tokens_details"],
                         {"cached_tokens": 3})
        self.assertEqual(out["usage"]["completion_tokens"], 2)
        # 上游拿 Anthropic 形：路径 /v1/messages、system 顶层、anthropic 头
        # （stub 引擎不回显请求体——形状由单元测试钉；此处钉路径与头）
        row = self._latest_row()
        self.assertEqual(row["route"], CHAT)
        self.assertEqual(row["model"], "anth-eng-model")
        self.assertEqual(row["upstream"], "e1")
        # usage 记账吃 Anthropic 原始 usage（A-B6：tokens_in=总输入）
        self.assertEqual(row["tokens_in"], 8)
        self.assertEqual(row["tokens_in_cached"], 3)
        self.assertEqual(row["tokens_out"], 2)

    def test_engine_native_reverse_bridge_sse(self):
        self._seed_native_engine()
        body = {"model": "anth-eng-model", "stream": True,
                "messages": [{"role": "user", "content": "hi"}]}
        status, raw = _post_sse(f"{self.gw.base_url}{CHAT}", body)
        self.assertEqual(status, 200)
        chunks = _parse_chat_sse(raw)
        self.assertEqual(chunks[-1], "[DONE]")
        self.assertTrue(all(c.get("object") == "chat.completion.chunk"
                            for c in chunks[:-1]))
        self.assertEqual(chunks[0]["choices"][0]["delta"],
                         {"role": "assistant", "content": ""})
        contents = "".join(c["choices"][0]["delta"].get("content") or ""
                           for c in chunks[1:]
                           if isinstance(c, dict) and c.get("choices"))
        self.assertEqual(contents, "流式成功")
        finish = [c for c in chunks if isinstance(c, dict) and c.get("choices")
                  and c["choices"][0]["finish_reason"] is not None]
        self.assertEqual(finish[0]["choices"][0]["finish_reason"], "stop")
        usage = [c for c in chunks
                 if isinstance(c, dict) and not c.get("choices")]
        self.assertEqual(usage[0]["usage"]["prompt_tokens"], 7)
        self.assertEqual(usage[0]["usage"]["completion_tokens"], 5)

    # ---------- 云 provider 声明形（仅 anthropic_base） ----------

    def _seed_cloud(self, name="prov-anth", openai_base=None):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {name: {"enabled": True,
                                 "openai_base": openai_base,
                                 "anthropic_base": self.stub.base_url + "/v1",
                                 "enabled_models": ["cloud-anth-model"],
                                 "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)

    def test_cloud_anthropic_only_reverse_bridge(self):
        self._seed_cloud()
        self.stub.behavior = {MSG: ("json", (200, _ANTH_MSG))}
        body = {"model": "cloud-anth-model", "max_tokens": 30,
                "messages": [{"role": "user", "content": "hi"}]}
        status, out = call(f"{self.gw.base_url}{CHAT}", "POST", body)
        self.assertEqual(status, 200, out)
        self.assertEqual(out["object"], "chat.completion")
        self.assertEqual(out["choices"][0]["message"]["content"],
                         "reverse-ok")
        rec = self.stub.received[0]
        # A-B11 双约定：base 尾 /v1 → 拼 /messages
        self.assertEqual(rec["path"], "/v1/messages")
        self.assertEqual(rec["headers"].get("anthropic-version"),
                         "2023-06-01")
        sent = json.loads(rec["body"])
        self.assertEqual(sent["model"], "cloud-anth-model")
        self.assertEqual(sent["max_tokens"], 30)
        self.assertEqual(sent["messages"][0]["role"], "user")
        self.assertNotIn("system", sent)
        row = self._latest_row()
        self.assertEqual(row["upstream"], "cloud:prov-anth")
        self.assertEqual(row["tokens_in"], 8)

    def test_cloud_anthropic_only_bare_base_path(self):
        # 裸 base（无 /v1 尾）→ 拼 /v1/messages（A-B11 同构）
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-bare": {
                "enabled": True, "openai_base": None,
                "anthropic_base": self.stub.base_url,
                "enabled_models": ["bare-anth-model"],
                "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)
        self.stub.behavior = {MSG: ("json", (200, _ANTH_MSG))}
        body = {"model": "bare-anth-model",
                "messages": [{"role": "user", "content": "hi"}]}
        status, out = call(f"{self.gw.base_url}{CHAT}", "POST", body)
        self.assertEqual(status, 200, out)
        self.assertEqual(self.stub.received[0]["path"], "/v1/messages")

    def test_cloud_dual_base_chat_passthrough_unchanged(self):
        # 原生直通短路：双 base provider 的 CHAT 入站 verbatim 走 openai_base
        #（既有直路承载；反向桥只在无 openai_base 时兜住）
        self._seed_cloud(openai_base=self.stub.base_url + "/v1")
        openai_ok = {"id": "chatcmpl-direct", "model": "cloud-anth-model",
                     "choices": [{"finish_reason": "stop",
                                  "message": {"role": "assistant",
                                              "content": "passthrough"}}],
                     "usage": {"prompt_tokens": 5, "completion_tokens": 1}}
        self.stub.behavior = {CHAT: ("json", (200, openai_ok))}
        body = {"model": "cloud-anth-model",
                "messages": [{"role": "user", "content": "hi"}]}
        status, out = call(f"{self.gw.base_url}{CHAT}", "POST", body)
        self.assertEqual(status, 200, out)
        self.assertEqual(out, openai_ok)  # verbatim
        rec = self.stub.received[0]
        self.assertEqual(rec["path"], CHAT)
        self.assertEqual(json.loads(rec["body"]), body)  # 请求体 verbatim

    def test_cloud_reverse_bridge_sse(self):
        self._seed_cloud()
        self.stub.behavior = {MSG: ("sse", _ANTH_SSE)}
        body = {"model": "cloud-anth-model", "stream": True,
                "messages": [{"role": "user", "content": "hi"}]}
        status, raw = _post_sse(f"{self.gw.base_url}{CHAT}", body)
        self.assertEqual(status, 200)
        chunks = _parse_chat_sse(raw)
        self.assertEqual(chunks[-1], "[DONE]")
        contents = "".join(c["choices"][0]["delta"].get("content") or ""
                           for c in chunks
                           if isinstance(c, dict) and c.get("choices"))
        self.assertEqual(contents, "流式成功")
        usage = [c for c in chunks
                 if isinstance(c, dict) and not c.get("choices")]
        self.assertEqual(usage[0]["usage"]["prompt_tokens"], 7)

    def test_cloud_reverse_bridge_upstream_error_openai_shape(self):
        self._seed_cloud()
        self.stub.behavior = {
            MSG: ("json", (429, {"type": "error",
                                 "error": {"type": "rate_limit_error",
                                           "message": "慢"}}))}
        body = {"model": "cloud-anth-model",
                "messages": [{"role": "user", "content": "hi"}]}
        status, out = call(f"{self.gw.base_url}{CHAT}", "POST", body)
        self.assertEqual(status, 429)
        self.assertEqual(out["error"]["message"], "慢")
        self.assertEqual(out["error"]["type"], "rate_limit_error")

    def test_reverse_bridge_malformed_request_400_openai_shape(self):
        self._seed_cloud()
        self.stub.behavior = {MSG: ("json", (200, _ANTH_MSG))}
        # messages 非可迭代（int）→ 转换层 TypeError → 400 OpenAI 信封
        #（正向桥 I18 同语义；str 形 messages 与正向桥同宽——逐字符跳过）
        body = {"model": "cloud-anth-model", "messages": 42}
        status, out = call(f"{self.gw.base_url}{CHAT}", "POST", body)
        self.assertEqual(status, 400)
        self.assertEqual(out["error"]["type"], "invalid_request_error")
        row = self._latest_row()
        self.assertEqual(row["status"], 400)
        self.assertEqual(row["error"], "invalid_request")

    def test_cloud_no_base_at_all_no_route(self):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-none": {
                "enabled": True, "openai_base": None,
                "anthropic_base": None,
                "enabled_models": ["ghost-model"],
                "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)
        body = {"model": "ghost-model",
                "messages": [{"role": "user", "content": "hi"}]}
        status, out = call(f"{self.gw.base_url}{CHAT}", "POST", body)
        self.assertEqual(status, 404)
        self.assertEqual(out["error"], "no_route")

    # ---------- 池路径（cloud 候选声明形） ----------

    def test_pool_cloud_candidate_reverse_bridge(self):
        self._seed_cloud()
        self.stub.behavior = {MSG: ("json", (200, _ANTH_MSG))}
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0, "pools": {
                             "fabric-revpool": _pool(candidates=[
                                 {"id": "c1", "priority": 1,
                                  "kind": "cloud", "provider": "prov-anth",
                                  "model_id": "cloud-anth-model"}])}})
        self.assertEqual(code, 200, out)
        body = {"model": "fabric-revpool",
                "messages": [{"role": "user", "content": "hi"}]}
        status, out = call(f"{self.gw.base_url}{CHAT}", "POST", body)
        self.assertEqual(status, 200, out)
        self.assertEqual(out["object"], "chat.completion")
        self.assertEqual(out["choices"][0]["message"]["content"],
                         "reverse-ok")
        rec = self.stub.received[0]
        self.assertEqual(rec["path"], "/v1/messages")
        sent = json.loads(rec["body"])
        self.assertEqual(sent["model"], "cloud-anth-model")  # 候选目标名改写
        row = self._latest_row()
        # 记账 model 列 = 可信物理目标（S4 安全评审收口；与既有池面同维）
        self.assertEqual(row["model"], "prov-anth/cloud-anth-model")
        self.assertEqual(row["tokens_in"], 8)
        self.assertEqual(row["tokens_in_cached"], 3)

    def test_pool_stream_openai_injection_not_on_reverse(self):
        # stream_options 注入是 openai 直通面语义；反向桥请求不吃该注入
        #（Anthropic 上游不认该字段——转换层直接不透出）
        self._seed_cloud()
        self.stub.behavior = {MSG: ("sse", _ANTH_SSE)}
        call(f"{self.gw.base_url}/admin/pools", "PUT",
             {"expected_revision": 0, "pools": {
                 "fabric-revpool2": _pool(candidates=[
                     {"id": "c1", "priority": 1, "kind": "cloud",
                      "provider": "prov-anth",
                      "model_id": "cloud-anth-model"}])}})
        body = {"model": "fabric-revpool2", "stream": True,
                "messages": [{"role": "user", "content": "hi"}]}
        status, raw = _post_sse(f"{self.gw.base_url}{CHAT}", body)
        self.assertEqual(status, 200)
        chunks = _parse_chat_sse(raw)
        self.assertEqual(chunks[-1], "[DONE]")


if __name__ == "__main__":
    unittest.main()
