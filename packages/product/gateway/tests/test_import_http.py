# 0.1.6 Task 3：/admin/import/preview|apply 端点契约（HTTP 层）。
# fixture 全合成（relay-a/b / sk-if-synthetic-*）；预览响应绝不含密钥值。
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from atlasfabric_gateway import config
from tests._harness import GatewayFixture, engine_spec, fresh_port, seed_upstreams
from tests.test_importer import (_make_if_root, _make_obs_root,
                                _make_packs_root, IF_YAML_CLASSIFIED)

ADMIN_PREVIEW = "/admin/import/preview"
ADMIN_APPLY = "/admin/import/apply"


def call(url, method="POST", body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class ImportEndpointTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.src = _make_if_root(self.base)

    def tearDown(self):
        self._tmp.cleanup()
        self.gw.stop()
        self.gw.cleanup()

    def _post(self, path, body):
        return call(f"{self.gw.base_url}{path}", "POST", body)

    # ---------- preview ----------

    def test_preview_contract(self):
        code, out = self._post(ADMIN_PREVIEW, {"source_path": str(self.src)})
        self.assertEqual(code, 200)
        self.assertEqual([u["name"] for u in out["upstreams"]],
                         ["relay-a", "relay-b"])
        self.assertEqual(out["upstreams"][0]["base_url"],
                         "https://relay-a.example")  # /v1 已剥（AF 约定）
        self.assertFalse(out["keys"]["migratable"])
        self.assertNotIn("sk-if-synthetic-0001", json.dumps(out))
        self.assertEqual(out["conflicts"], [])

    def test_preview_missing_source_400(self):
        code, out = self._post(ADMIN_PREVIEW,
                               {"source_path": str(self.base / "nope")})
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "invalid_import_source")

    def test_preview_source_path_wrong_type_400(self):
        code, out = self._post(ADMIN_PREVIEW, {"source_path": 42})
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "invalid_import_source")

    # ---------- apply ----------

    def test_apply_requires_confirmation(self):
        code, out = self._post(ADMIN_APPLY, {"source_path": str(self.src)})
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "confirmation_required")
        _c, pv = call(f"{self.gw.base_url}/admin/profiles", "GET")
        _c, bv = call(f"{self.gw.base_url}/admin/bindings", "GET")
        self.assertEqual((pv["profiles"], bv["bindings"]), ({}, {}))  # 零写入

    def test_apply_writes_and_state(self):
        code, out = self._post(ADMIN_APPLY,
                               {"source_path": str(self.src), "confirmed": True})
        self.assertEqual(code, 200)
        self.assertEqual(out["status"], "applied")
        _c, bv = call(f"{self.gw.base_url}/admin/bindings", "GET")
        self.assertEqual(bv["bindings"]["relay-a"]["openai_base_url"],
                         "https://relay-a.example")
        self.assertEqual(config.read_secret(self.gw.root, "upstreams/relay-a"),
                         "sk-if-synthetic-0001")
        state = json.loads(
            (Path(self.gw.root) / "data" / "import_state.json").read_text())
        self.assertEqual(state["status"], "applied")

    def test_apply_source_host_validation_and_note(self):
        # B 导入分类：source_host 落 engine 条目 note（来源机标注）；非法类型 400
        src = _make_if_root(self.base / "ifsrc2",
                            yaml_text=IF_YAML_CLASSIFIED)
        code, _ = self._post(ADMIN_APPLY,
                             {"source_path": str(src), "confirmed": True,
                              "source_host": 123})
        self.assertEqual(code, 400)
        code, _ = self._post(ADMIN_APPLY,
                             {"source_path": str(src), "confirmed": True,
                              "source_host": "mac-a"})
        self.assertEqual(code, 200)
        _c, pv = call(f"{self.gw.base_url}/admin/profiles", "GET")
        eng = pv["profiles"]["local-engine"]
        self.assertIs(eng["enabled"], False)
        self.assertIn("mac-a", eng["note"])

    def test_apply_same_fingerprint_noop(self):
        self._post(ADMIN_APPLY, {"source_path": str(self.src), "confirmed": True})
        code, out = self._post(ADMIN_APPLY,
                               {"source_path": str(self.src), "confirmed": True})
        self.assertEqual(code, 200)
        self.assertEqual(out["status"], "noop")

    def test_apply_conflict_409_then_overwrite(self):
        seed_upstreams(self.gw.root,
                       {"relay-a": {"base_url": "https://other.example",
                                    "api_key": "x", "models": ["m"]}})
        code, out = self._post(ADMIN_APPLY,
                               {"source_path": str(self.src), "confirmed": True})
        self.assertEqual(code, 409)
        self.assertEqual(out["error"], "import_conflict")
        self.assertEqual([c["name"] for c in out["conflicts"]], ["relay-a"])
        code, out = self._post(ADMIN_APPLY,
                               {"source_path": str(self.src), "confirmed": True,
                                "overwrite": True})
        self.assertEqual(code, 200)
        self.assertEqual(out["status"], "applied")

    def test_apply_engine_conflict_fail_closed(self):
        spec = engine_spec(fresh_port(), "healthy", models=["model-a"])
        code, _ = call(f"{self.gw.base_url}/admin/engines", "PUT",
                       {"expected_revision": 0, "engines": {"e1": spec}})
        self.assertEqual(code, 200)
        code, out = self._post(ADMIN_APPLY,
                               {"source_path": str(self.src), "confirmed": True,
                                "overwrite": True})
        self.assertEqual(code, 409)
        self.assertEqual(out["error"], "import_conflict")
        self.assertTrue(all(c["kind"] == "engine" for c in out["conflicts"]), out)
        _c, pv = call(f"{self.gw.base_url}/admin/profiles", "GET")
        self.assertEqual(pv["profiles"], {})  # 零写入（overwrite 不可旁路）


if __name__ == "__main__":
    unittest.main()


class ImportDomainDispatchTest(unittest.TestCase):
    """0.1.8 ④：/admin/import/* 增 domain 三路分发（缺省 config 向后兼容）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.obs_src = _make_obs_root(self.base)
        self.packs_src = _make_packs_root(self.base / "pk")

    def tearDown(self):
        self._tmp.cleanup()
        self.gw.stop()
        self.gw.cleanup()

    def _post(self, path, body):
        return call(f"{self.gw.base_url}{path}", "POST", body)

    def test_preview_observability_domain(self):
        code, out = self._post(ADMIN_PREVIEW, {
            "source_path": str(self.obs_src), "domain": "observability"})
        self.assertEqual(code, 200)
        self.assertEqual(out["domain"], "observability")
        self.assertEqual(out["request_log"]["rows"], 3)
        self.assertIn("security", out)
        self.assertNotIn("api_key", json.dumps(out))

    def test_preview_packs_domain(self):
        code, out = self._post(ADMIN_PREVIEW, {
            "source_path": str(self.packs_src), "domain": "packs"})
        self.assertEqual(code, 200)
        self.assertEqual(out["domain"], "packs")
        self.assertEqual(len(out["catalog_match"]), 2)
        self.assertIn("in_af_catalog", json.dumps(out))

    def test_preview_unknown_domain_400(self):
        code, out = self._post(ADMIN_PREVIEW, {
            "source_path": str(self.obs_src), "domain": "nonexistent"})
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "invalid_import_domain")

    def test_preview_default_domain_compat(self):
        src = _make_if_root(self.base)
        code, out = self._post(ADMIN_PREVIEW, {"source_path": str(src)})
        self.assertEqual(code, 200)
        self.assertIn("upstreams", out)

    def test_observability_apply_chain(self):
        code, out = self._post(ADMIN_APPLY, {
            "source_path": str(self.obs_src), "domain": "observability"})
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "confirmation_required")
        code, out = self._post(ADMIN_APPLY, {
            "source_path": str(self.obs_src), "domain": "observability",
            "confirmed": True})
        self.assertEqual(code, 200)
        self.assertEqual(out["status"], "applied")
        ledger = (Path(self.gw.root) / "data" / "import_observability.json")
        self.assertTrue(ledger.exists())
        code, out = self._post(ADMIN_APPLY, {
            "source_path": str(self.obs_src), "domain": "observability",
            "confirmed": True})
        self.assertEqual(code, 200)
        self.assertEqual(out["status"], "noop")

    def test_packs_apply_writes_ledger(self):
        code, out = self._post(ADMIN_APPLY, {
            "source_path": str(self.packs_src), "domain": "packs",
            "confirmed": True})
        self.assertEqual(code, 200)
        self.assertEqual(out["status"], "applied")
        ledger = Path(self.gw.root) / "data" / "import_packs.json"
        self.assertTrue(ledger.exists())
        self.assertEqual(json.loads(ledger.read_text())["domain"], "packs")
