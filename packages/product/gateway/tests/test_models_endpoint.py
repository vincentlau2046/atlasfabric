# 块4 T6（R7/N5）：/v1/models 数据面模型发现——四源合并。
#   四源 = engines.models（声明）+ profiles 有效视图 + cloud 启用模型 + 池名；
#   每项暴露可服务协议（openai/anthropic，桥语义计入——openai 形端点在场即
#   双协议可服务，与直路由 A1b/池 N1 同判）；池项协议=选择函数逐协议判定
#   （disabled/无可服务候选不列出）；鉴权与数据面同契约（401 invalid_api_key）；
#   无凭据/内部端点泄露（观测脱敏同级）。
import json
import unittest
import urllib.error
import urllib.request

from atlasfabric_gateway import cloud as cloud_mod
from tests._harness import GatewayFixture, engine_spec, fresh_port, seed_upstreams
from tests.test_bridge_http import CHAT, KEY, BodyStub, call
from tests.test_pools_config import _pool


def _raw(url, headers=None):
    """不带默认鉴权头的原始 GET（401 契约用）。"""
    req = urllib.request.Request(url)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def _provider(pid, base, models, enabled=True, anth=None):
    return {pid: {"enabled": enabled, "openai_base": base,
                  "anthropic_base": anth, "enabled_models": models,
                  "model_specs": {}, "aliases": {}}}


class ModelsEndpointTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_requires_valid_key(self):
        code, out = _raw(f"{self.gw.base_url}/v1/models")
        self.assertEqual(code, 401)
        self.assertEqual(out["error"], "invalid_api_key")
        code, out = _raw(f"{self.gw.base_url}/v1/models",
                         {"Authorization": "Bearer sk-wrong"})
        self.assertEqual(code, 401)

    def test_merges_four_sources_with_dedup(self):
        seed_upstreams(self.gw.root, {
            "up1": {"base_url": "http://127.0.0.1:1/v1", "api_key": "x",
                    "models": ["m-prof", "m-shared"]}})
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                **_provider("prov", "http://127.0.0.1:1", ["m-cloud", "m-shared"]),
                **_provider("prov-dead", "http://127.0.0.1:1", ["m-dead"],
                            enabled=False)},
            "retired_aliases": {}}, 0)
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0,
                          "engines": {"e1": engine_spec(
                              fresh_port(), models=["m-eng"])}})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0, "pools": {
                             "fabric-agg": _pool(candidates=[
                                 {"id": "c1", "priority": 1, "kind": "cloud",
                                  "provider": "prov", "model_id": "m-cloud"}]),
                             "fabric-off": _pool(enabled=False, candidates=[
                                 {"id": "c2", "priority": 1, "kind": "cloud",
                                  "provider": "prov", "model_id": "m-cloud"}])}})
        self.assertEqual(code, 200, out)

        code, out = call(f"{self.gw.base_url}/v1/models")
        self.assertEqual(code, 200)
        self.assertEqual(out["object"], "list")
        by_id = {e["id"]: e for e in out["data"]}
        # 四源合并 + 去重 + disabled 排除；跨源同名（m-shared ∈ profile+cloud）
        # 追加 <source>/ 前缀消歧条目（块7 O1 S5，D4 #92 §2.2.2）
        self.assertEqual(sorted(by_id),
                         ["fabric-agg", "m-cloud", "m-eng", "m-prof", "m-shared",
                          "prov/m-shared", "up1/m-shared"])
        # 去重项来源并集
        self.assertEqual(by_id["m-shared"]["sources"], ["cloud", "profile"])
        self.assertEqual(by_id["m-shared"]["protocols"], ["anthropic", "openai"])
        # 前缀消歧条目：各源自体协议与来源类
        self.assertEqual(by_id["up1/m-shared"]["sources"], ["profile"])
        self.assertEqual(by_id["up1/m-shared"]["protocols"],
                         ["anthropic", "openai"])
        self.assertEqual(by_id["prov/m-shared"]["sources"], ["cloud"])
        self.assertEqual(by_id["prov/m-shared"]["protocols"],
                         ["anthropic", "openai"])
        # 单源项
        self.assertEqual(by_id["m-eng"]["sources"], ["engine"])
        self.assertEqual(by_id["m-prof"]["sources"], ["profile"])
        self.assertEqual(by_id["m-cloud"]["sources"], ["cloud"])
        # 池项：选择函数逐协议判定（双协议可服务）
        self.assertEqual(by_id["fabric-agg"]["sources"], ["pool"])
        self.assertEqual(by_id["fabric-agg"]["protocols"], ["anthropic", "openai"])

    def test_pool_with_no_servable_candidate_not_listed(self):
        """无可服务候选的池不列出（协议判定诚实——不在场不宣告）。"""
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0, "pools": {
                             "fabric-empty": _pool(candidates=[])}})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}/v1/models")
        self.assertEqual(code, 200)
        self.assertEqual(out["data"], [])

    def test_no_credential_or_endpoint_leak(self):
        seed_upstreams(self.gw.root, {
            "up1": {"base_url": "http://127.0.0.1:1/v1", "api_key": "sk-secret-1",
                    "models": ["m-prof"]}})
        cloud_mod.write_cloud(self.gw.root, {
            "providers": _provider("prov", "http://127.0.0.1:1", ["m-cloud"],
                                   anth="http://127.0.0.1:2"),
            "retired_aliases": {}}, 0)
        code, out = call(f"{self.gw.base_url}/v1/models")
        self.assertEqual(code, 200)
        raw = json.dumps(out)
        self.assertNotIn("sk-secret-1", raw)
        self.assertNotIn("api_key", raw)
        self.assertNotIn("base", raw)
        self.assertNotIn("127.0.0.1", raw)


if __name__ == "__main__":
    unittest.main()
