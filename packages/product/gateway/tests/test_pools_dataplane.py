# 块4 T5 RED：数据面池分支——fabric-* 先于 engine/upstream/cloud 三级判定。
#   D5：unknown_pool 400（唯一数据面可观测变化）；select 错误 → 503 结构化码；
#   实发经 run_attempts 动作表（连接失败切换 / first_only 不切换）；
#   pool_summary v1 入请求账（recent() 透出）。
import json
import time
import unittest

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import config
from tests._harness import GatewayFixture
from tests.test_bridge_http import CHAT, KEY, BodyStub, call
from tests.test_pools_config import _pool


def _cloud(cid, priority, provider, model_id="cloud-model"):
    return {"id": cid, "priority": priority, "kind": "cloud",
            "provider": provider, "model_id": model_id}


_UPSTREAM_OK = {"id": "chatcmpl-p1", "model": "cloud-model",
                "choices": [{"finish_reason": "stop",
                             "message": {"role": "assistant",
                                         "content": "pool-ok"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2}}


class PoolDataPlaneTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = BodyStub({CHAT: ("json", (200, _UPSTREAM_OK))})
        self.stub.start()
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-dead": {"enabled": True,
                              "openai_base": "http://127.0.0.1:1",
                              "anthropic_base": None,
                              "enabled_models": ["cloud-model"],
                              "model_specs": {}, "aliases": {}},
                "prov-ok": {"enabled": True,
                            "openai_base": self.stub.base_url,
                            "anthropic_base": None,
                            "enabled_models": ["cloud-model"],
                            "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _put(self, pools, expected_revision=0):
        return call(f"{self.gw.base_url}/admin/pools", "PUT",
                    {"expected_revision": expected_revision, "pools": pools})

    def _latest(self):
        deadline = time.time() + 2.0
        while True:
            code, out = call(f"{self.gw.base_url}/api/requests?limit=1")
            rows = out.get("requests") or []
            if rows:
                return rows[0]
            if time.time() >= deadline:
                self.fail("记账行 2s 内未出现")
            time.sleep(0.05)

    def test_unknown_pool_400(self):
        """D5 RED：fabric-* 无池命中 → 400 unknown_pool（唯一数据面行为变化）。"""
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-nope", "messages": [{"role": "user",
                                                                "content": "hi"}]})
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "unknown_pool")
        row = self._latest()
        self.assertEqual(row["error"], "unknown_pool")

    def test_direct_route_unaffected(self):
        """直路由回归钉：非 fabric- 模型未声明 → 404 no_route（现状不变）。"""
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "never-declared", "messages": []})
        self.assertEqual(code, 404)
        self.assertEqual(out["error"], "no_route")

    def test_pool_disabled_503(self):
        self._put({"fabric-web": _pool(enabled=False, candidates=[
            _cloud("c1", 1, "prov-ok")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": []})
        self.assertEqual(code, 503)
        self.assertEqual(out["error"], "pool_disabled")

    def test_no_ready_target_503(self):
        """候选模型不在 provider 启用清单 → cloud_model_missing → no_ready_target。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "prov-ok", model_id="not-enabled")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": []})
        self.assertEqual(code, 503)
        self.assertEqual(out["error"], "no_ready_target")

    def test_first_only_fallback_disabled_distinct(self):
        """WS2（选择时）：first_only 链首候选未就绪（cloud_model_missing）→
        fallback_disabled（与 no_ready_target 可区分——「回退已关、首选不可用」
        明示）。转发期连接失败属动作表域 → pool_unavailable（IF 同口径）。"""
        self._put({"fabric-web": _pool(strategy="first_only", candidates=[
            _cloud("c1", 1, "prov-ok", model_id="not-enabled")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": []})
        self.assertEqual(code, 503)
        self.assertEqual(out["error"], "fallback_disabled")

    def test_failover_hits_healthy_candidate(self):
        """实发：c1 连接失败 → 动作表切换 → c2 命中 stub；账本 upstream=池:候选，
        pool_summary v1 计数与动作表一致。"""
        self._put({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "prov-dead"),
            _cloud("c2", 2, "prov-ok")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": [{"role": "user",
                                                               "content": "hi"}]})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["choices"][0]["message"]["content"], "pool-ok")
        row = self._latest()
        self.assertEqual(row["status"], 200)
        self.assertEqual(row["upstream"], "pool:c2")
        s = row.get("pool_summary") or {}
        self.assertEqual(s.get("attempt_count"), 2)
        self.assertEqual(s.get("fallback_count"), 1)
        self.assertEqual(s.get("outcome"), "ok")
        self.assertEqual(s.get("requested_model"), "fabric-web")
        # 上游错误体原文不入摘要（C1）
        self.assertNotIn("refused", str(s))

    def test_first_only_does_not_switch(self):
        self._put({"fabric-web": _pool(strategy="first_only", candidates=[
            _cloud("c1", 1, "prov-dead"),
            _cloud("c2", 2, "prov-ok")])})
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": []})
        self.assertEqual(code, 503)
        self.assertEqual(out["error"], "pool_unavailable")
        self.assertEqual(self.stub.received, [])  # c2 未被尝试（不切换）


if __name__ == "__main__":
    unittest.main()
