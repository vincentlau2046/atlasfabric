# Q38 /v1/responses 形直发——T1a 读口集钉（契约 v1.7 激活行）：
# provider 记录 native_responses: bool（D4′/0.1.38 预留位激活）→
# RuntimeView.responses_native = native 且 enabled 的 provider 名集。
# fail-closed：云域读失败=空集（全量回桥语义，与 vision_known_yes 同族）。
# 全部夹具合成（*.example），脱敏红线。
import unittest
from unittest import mock

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import pools as pools_mod
from tests._harness import GatewayFixture


def _seed(root, providers):
    cloud_mod.write_cloud(root, {"providers": providers,
                                 "retired_aliases": {}}, 0)


class ResponsesNativeReadPortTest(unittest.TestCase):
    """T1a：provider 级 native_responses → responses_native 集（enabled 过滤）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_native_set_enabled_filtering(self):
        _seed(self.gw.root, {
            "prov-nat": {"enabled": True, "native_responses": True,
                         "openai_base": "https://nat.example/v1",
                         "anthropic_base": None,
                         "enabled_models": ["m"], "model_specs": {},
                         "aliases": {}},
            "prov-std": {"enabled": True,
                         "openai_base": "https://std.example/v1",
                         "anthropic_base": None,
                         "enabled_models": ["m"], "model_specs": {},
                         "aliases": {}},
            "prov-off": {"enabled": False, "native_responses": True,
                         "openai_base": "https://off.example/v1",
                         "anthropic_base": None,
                         "enabled_models": ["m"], "model_specs": {},
                         "aliases": {}}})
        view = pools_mod.build_runtime_view(self.gw.root)
        # native=true 且 enabled 入集；缺省 false 与 disabled 不入
        self.assertEqual(view.responses_native, frozenset({"prov-nat"}))

    def test_read_failure_fail_closed_empty(self):
        _seed(self.gw.root, {
            "prov-nat": {"enabled": True, "native_responses": True,
                         "openai_base": "https://nat.example/v1",
                         "anthropic_base": None,
                         "enabled_models": ["m"], "model_specs": {},
                         "aliases": {}}})
        with mock.patch("atlasfabric_gateway.cloud.read_cloud",
                        side_effect=RuntimeError("metadata unavailable")):
            view = pools_mod.build_runtime_view(self.gw.root)
        # 读失败=空集 fail-closed：全量回桥语义（与 vision_known_yes 同族）
        self.assertEqual(view.responses_native, frozenset())


# ---------- T2：native 直发分派（D-Q38-1 传输分流/D-Q38-2 不降级） ----------

def test_responses_path_matrix():
    """契约 §3 双形判据矩阵钉：_openai_responses_path（pools_http 本域视图）
    与单写口 upstream_face_path(base, "/responses") 逐 base 对齐——path 段
    拼回 base 后全等。"""
    import importlib

    cloud = importlib.import_module("atlasfabric_gateway.cloud")
    from atlasfabric_gateway.pools_http import _openai_responses_path
    for base in ("https://u.example", "https://u.example/v1",
                 "https://u.example/v1/", "http://127.0.0.1:9"):
        full = cloud.upstream_face_path(base, "/responses")
        path = _openai_responses_path(base)
        assert full == base.rstrip("/") + path, f"base={base}"

import json
import urllib.error
import urllib.request

from tests._harness import seed_upstreams
from tests.test_bridge_http import KEY, BodyStub, _sse_frame, call
from tests.test_pools_config import _pool

RESPONSES = "/v1/responses"
CHAT = "/v1/chat/completions"

RESP_OK = {"id": "resp_1", "object": "response", "status": "completed",
           "model": "resp-model",
           "output": [{"type": "message", "role": "assistant",
                       "content": [{"type": "output_text",
                                    "text": "q38-ok"}]}],
           "usage": {"input_tokens": 7, "output_tokens": 3,
                     "input_tokens_details": {"cached_tokens": 2}}}

CHAT_OK = {"id": "chatcmpl-q38", "model": "resp-model",
           "choices": [{"finish_reason": "stop",
                        "message": {"role": "assistant",
                                    "content": "bridge-ok"}}],
           "usage": {"prompt_tokens": 4, "completion_tokens": 1}}


def _post_responses(url, body):
    data = json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {KEY}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            raw = r.read()
            ctype = r.headers.get("Content-Type") or ""
            if "event-stream" in ctype:
                return r.status, raw.decode(), ctype
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class _ResponsesDispatchBase(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = BodyStub()
        self.stub.start()
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-web": _pool(candidates=[
                              {"id": "c1", "priority": 1, "kind": "cloud",
                               "provider": self.provider_id,
                               "model_id": "resp-model"}])}})
        self.assertEqual(code, 200, out)

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _last_request_row(self):
        with urllib.request.urlopen(
                f"{self.gw.base_url}/api/requests?limit=1", timeout=5) as r:
            rows = json.loads(r.read())["requests"]
        self.assertTrue(rows)
        return rows[0]


class NativeJsonDirectDispatchTest(_ResponsesDispatchBase):
    """native 候选 × responses 入站：原形直发 /responses 面（体=原始载荷
    model 改写、免 chat 映射），响应逐字透传；usage 按 responses 形记账。"""

    provider_id = "prov-nat"

    def test_dispatch(self):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {self.provider_id: {
                "enabled": True, "native_responses": True,
                "openai_base": self.stub.base_url, "anthropic_base": None,
                "enabled_models": ["resp-model"], "model_specs": {},
                "aliases": {}}}, "retired_aliases": {}}, 0)
        self.stub.behavior = {"/v1/responses": ("json", (200, RESP_OK))}
        code, out = _post_responses(
            f"{self.gw.base_url}{RESPONSES}",
            {"model": "fabric-web", "input": "hi"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out, RESP_OK)  # 逐字透传
        self.assertEqual(len(self.stub.received), 1)
        rec = self.stub.received[0]
        self.assertEqual(rec["path"], "/v1/responses")
        up_body = json.loads(rec["body"])
        self.assertEqual(up_body["model"], "resp-model")  # 模型改写
        self.assertIn("input", up_body)  # 原始 responses 形（非 chat 映射）
        self.assertNotIn("messages", up_body)
        row = self._last_request_row()
        self.assertEqual(row["route"], RESPONSES)
        self.assertEqual(row["status"], 200)
        self.assertEqual(row["tokens_in"], 7)
        self.assertEqual(row["tokens_in_cached"], 2)
        self.assertEqual(row["tokens_out"], 3)


class NativeSsePassthroughTest(_ResponsesDispatchBase):
    """native 候选 × responses 流式：SSE 原生透传（免 ChatSseToResponses
    链）；usage 取 response.completed；无 premature_eof 假失败。"""

    provider_id = "prov-nat"

    def test_dispatch(self):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {self.provider_id: {
                "enabled": True, "native_responses": True,
                "openai_base": self.stub.base_url, "anthropic_base": None,
                "enabled_models": ["resp-model"], "model_specs": {},
                "aliases": {}}}, "retired_aliases": {}}, 0)
        completed = {"type": "response.completed",
                     "response": {"id": "resp_1", "usage": {
                         "input_tokens": 5, "output_tokens": 2}}}
        self.stub.behavior = {"/v1/responses": ("sse", b"".join([
            _sse_frame({"type": "response.created",
                        "response": {"id": "resp_1"}}),
            _sse_frame({"type": "response.output_text.delta", "delta": "ok"}),
            _sse_frame(completed)]))}
        code, raw, ctype = _post_responses(
            f"{self.gw.base_url}{RESPONSES}",
            {"model": "fabric-web", "input": "hi", "stream": True})
        self.assertEqual(code, 200, raw)
        self.assertIn("event-stream", ctype)
        self.assertIn("response.completed", raw)  # 原形透传
        self.assertIn("output_text.delta", raw)
        row = self._last_request_row()
        self.assertEqual(row["route"], RESPONSES)
        self.assertEqual(row["status"], 200)
        self.assertEqual(row["error"], None)  # 无 premature_eof 假失败
        self.assertEqual(row["tokens_in"], 5)
        self.assertEqual(row["tokens_out"], 2)


class NonNativeBridgeParityTest(_ResponsesDispatchBase):
    """parity 钉：无 native_responses 声明 × responses 入站 = 现状桥逐字
    （upstream 收 /v1/chat/completions + messages 形体）。"""

    provider_id = "prov-std"

    def test_dispatch(self):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {self.provider_id: {
                "enabled": True,
                "openai_base": self.stub.base_url, "anthropic_base": None,
                "enabled_models": ["resp-model"], "model_specs": {},
                "aliases": {}}}, "retired_aliases": {}}, 0)
        self.stub.behavior = {CHAT: ("json", (200, CHAT_OK))}
        code, out = _post_responses(
            f"{self.gw.base_url}{RESPONSES}",
            {"model": "fabric-web", "input": "hi"})
        self.assertEqual(code, 200, out)
        rec = self.stub.received[0]
        self.assertEqual(rec["path"], CHAT)  # 桥面不变
        up_body = json.loads(rec["body"])
        self.assertIn("messages", up_body)  # chat 映射体
        self.assertNotIn("input", up_body)


# ---------- T3：dry-run/explain 逐候选 responses_transport 标注 ----------

class TransportAnnotationTest(_ResponsesDispatchBase):
    """T3：混合池 dry-run/explain 决策行带 responses_transport
    （native=provider 声明直发 / bridge=chat 桥）——D-Q38-1 选择不变。"""

    provider_id = "prov-nat"

    def test_dry_run_and_explain_annotate(self):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-nat": {"enabled": True, "native_responses": True,
                             "openai_base": "https://nat.example/v1",
                             "anthropic_base": None,
                             "enabled_models": ["resp-model"],
                             "model_specs": {}, "aliases": {}},
                "prov-std": {"enabled": True,
                             "openai_base": "https://std.example/v1",
                             "anthropic_base": None,
                             "enabled_models": ["resp-model"],
                             "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 1,
                          "pools": {"fabric-web": _pool(candidates=[
                              {"id": "c1", "priority": 1, "kind": "cloud",
                               "provider": "prov-nat",
                               "model_id": "resp-model"},
                              {"id": "c2", "priority": 2, "kind": "cloud",
                               "provider": "prov-std",
                               "model_id": "resp-model"}])}})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                         {"pool": "fabric-web", "protocol": "openai"})
        self.assertEqual(code, 200, out)
        dec = {d["candidate_id"]: d.get("responses_transport")
               for d in out["decisions"]}
        self.assertEqual(dec, {"c1": "native", "c2": "bridge"})
        code, out = call(f"{self.gw.base_url}/admin/routing/explain"
                         "?model=fabric-web")
        self.assertEqual(code, 200, out)
        entry = out["pools"]["fabric-web"]
        dec = {d["candidate_id"]: d.get("responses_transport")
               for d in entry["decisions"]}
        self.assertEqual(dec, {"c1": "native", "c2": "bridge"})


if __name__ == "__main__":
    unittest.main()
