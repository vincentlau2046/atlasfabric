# 块4 T2 RED：pools 管理端点族（GET/PUT/validate/catalog）+ integrity 覆盖
# pools 域 + E4 affected_pools 兑现（packs 卸载链四处占位）。
# dry-run/status 端点随 T3/T4 落（R2：与真实选择共用同一函数，不得先行）。
import json
import time
import unittest
import urllib.request

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import config
from tests._harness import GatewayFixture, put_upstreams_http
from tests.test_bridge_http import KEY, call
from tests.test_pools_config import _pool


def _wait_installed(base, pack_id, timeout=15.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        code, out = call(f"{base}/admin/packs/status")
        for rec in out.get("packs", []):
            if rec.get("pack_id") == pack_id and rec.get("stage") in ("installed", "failed"):
                return rec
        time.sleep(0.2)
    raise AssertionError(f"{pack_id} 未在 {timeout}s 内达到 installed")


class PoolsAdminHttpTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _put(self, pools, expected_revision=0):
        return call(f"{self.gw.base_url}/admin/pools", "PUT",
                    {"expected_revision": expected_revision, "pools": pools})

    def test_get_pools_absent(self):
        code, out = call(f"{self.gw.base_url}/admin/pools")
        self.assertEqual(code, 200)
        self.assertEqual(out["revision"], 0)
        self.assertEqual(out["pools"], {})
        self.assertIn("instance", out)
        self.assertIn("config_version", out)

    def test_put_roundtrip_get_and_409(self):
        code, out = self._put({"fabric-web": _pool()})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["revision"], 1)
        code, view = call(f"{self.gw.base_url}/admin/pools")
        self.assertEqual((view["revision"], view["pools"]["fabric-web"]["strategy"]),
                         (1, "priority_failover"))
        self.assertTrue(view["config_version"].endswith("-o1"))
        # stale CAS → 409 零写入
        code, out = self._put({"fabric-web": _pool(enabled=False)}, 0)
        self.assertEqual((code, out["error"], out["current_revision"]),
                         (409, "revision_conflict", 1))
        _, view = call(f"{self.gw.base_url}/admin/pools")
        self.assertEqual(view["revision"], 1)

    def test_put_invalid_400_issues_zero_write(self):
        bad = _pool(strategy="round_robin")
        code, out = self._put({"fabric-web": bad})
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "invalid_config")
        self.assertTrue(any("strategy" in i for i in out["issues"]))
        _, view = call(f"{self.gw.base_url}/admin/pools")
        self.assertEqual(view["revision"], 0)

    def test_validate_endpoint(self):
        code, out = call(f"{self.gw.base_url}/admin/pools/validate", "POST",
                         {"pools": {"fabric-web": _pool(strategy="priority")}})
        self.assertEqual(code, 200)
        self.assertTrue(out["valid"])
        self.assertEqual(out["pools"]["fabric-web"]["strategy"], "priority_failover")
        code, out = call(f"{self.gw.base_url}/admin/pools/validate", "POST",
                         {"pools": {"fabric-web": _pool(strategy="round_robin")}})
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "invalid_config")
        _, view = call(f"{self.gw.base_url}/admin/pools")
        self.assertEqual(view["revision"], 0)  # validate 永不写

    def test_catalog_lists_engines_and_cloud_without_secrets(self):
        (self.gw.root / "config" / "engines.json").write_text(
            json.dumps({"revision": 0, "engines": {"e1": {
                "type": "vllm", "models": ["engine-m"], "port": 28999,
                "gpu_role": "exclusive", "launch": {"argv": ["true"]}}}}),
            encoding="utf-8")
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov": {"enabled": True,
                                   "enabled_models": ["cloud-m"],
                                   "model_specs": {},
                                   "aliases": {}}},
            "retired_aliases": {}}, 0)
        code, out = call(f"{self.gw.base_url}/admin/pools/catalog")
        self.assertEqual(code, 200)
        self.assertEqual(out["engines"], [{"id": "e1", "models": ["engine-m"]}])
        self.assertEqual(out["cloud"], [{"name": "prov", "enabled": True,
                                         "models": ["cloud-m"],
                                         "model_spec_ids": []}])
        self.assertNotIn("openai_base", json.dumps(out))
        self.assertNotIn("key", json.dumps(out).lower().replace("model_spec_ids", ""))

    def test_integrity_covers_pools_domain(self):
        self._put({"fabric-web": _pool()})
        _, out = call(f"{self.gw.base_url}/admin/config/version")
        self.assertEqual(out["integrity"]["pools"], "ok")
        # 外部改内容、revision 不动 → external_unversioned（坏候选）
        path = self.gw.root / "config" / "pools.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["pools"]["fabric-web"]["note"] = "tampered"
        path.write_text(json.dumps(data), encoding="utf-8")
        _, out = call(f"{self.gw.base_url}/admin/config/version")
        self.assertEqual(out["integrity"]["pools"], "external_unversioned")
        # 外部带版本原子替换 → external_versioned
        data["revision"] += 1
        data.pop("pools")  # 视图键名修正：文件体是 {"revision": N, "pools": {...}}
        data["pools"] = {}
        path.write_text(json.dumps(data), encoding="utf-8")
        _, out = call(f"{self.gw.base_url}/admin/config/version")
        self.assertEqual(out["integrity"]["pools"], "external_versioned")
        # 损坏 → corrupted（诊断面不炸）
        path.write_text("{broken", encoding="utf-8")
        code, out = call(f"{self.gw.base_url}/admin/config/version")
        self.assertEqual(code, 200)
        self.assertEqual(out["integrity"]["pools"], "corrupted")


class AffectedPoolsE4Test(unittest.TestCase):
    """E4 兑现：packs 卸载链四处 affected_pools 占位 → 真实池名列表。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        put_upstreams_http(self.gw.base_url, {"u1": {
            "base_url": "http://127.0.0.1:9", "api_key": "k",
            "models": ["demo-model"]}})
        code, _ = call(f"{self.gw.base_url}/admin/packs/install", "POST",
                       {"pack_id": "llm.stub-echo"})
        self.assertIn(code, (200, 202))
        rec = _wait_installed(self.gw.base_url, "llm.stub-echo")
        self.assertEqual(rec["stage"], "installed")
        _, engines = call(f"{self.gw.base_url}/admin/engines")
        spec = engines["engines"]["llm.stub-echo"]
        self.assertTrue(spec.get("models"))
        self.model = spec["models"][0]
        body = config.validate_pools({"fabric-web": _pool(candidates=[
            {"id": "c1", "priority": 1, "kind": "local",
             "model_name": self.model}])})
        config.write_pools(self.gw.root, body, 0)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_uninstall_preview_reports_affected_pools(self):
        code, out = call(
            f"{self.gw.base_url}/admin/packs/uninstall-preview?pack_id=llm.stub-echo")
        self.assertEqual(code, 200)
        self.assertEqual(out["affected_pools"], ["fabric-web"])

    def test_uninstall_unconfirmed_409_carries_affected_pools(self):
        code, out = call(f"{self.gw.base_url}/admin/packs/uninstall", "POST",
                         {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 409)
        self.assertEqual(out["affected_pools"], ["fabric-web"])

    def test_uninstall_success_reports_affected_pools(self):
        code, out = call(f"{self.gw.base_url}/admin/packs/uninstall", "POST",
                         {"pack_id": "llm.stub-echo", "confirmed": True})
        self.assertEqual(code, 200)
        self.assertEqual(out["affected_pools"], ["fabric-web"])

    def test_packs_status_record_carries_affected_pools(self):
        code, out = call(f"{self.gw.base_url}/admin/packs/uninstall", "POST",
                         {"pack_id": "llm.stub-echo", "confirmed": True})
        self.assertEqual(code, 200)
        _, packs = call(f"{self.gw.base_url}/admin/packs/status")
        rec = next(r for r in packs["packs"] if r["pack_id"] == "llm.stub-echo")
        self.assertEqual(rec["affected_pools"], ["fabric-web"])


if __name__ == "__main__":
    unittest.main()
