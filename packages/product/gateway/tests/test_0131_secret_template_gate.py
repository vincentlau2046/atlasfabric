"""0.1.31 H1/H2 管理面钉住（#136 C2/C3 契约，Mac 裁决 2026-12-14）：

- H1 双写口模板拒收的 admin 400 面——单值面（cloud add/update 换键）
  400 invalid_secret_template；PUT 多值面（profiles/keys/config 导入）
  沿用其 invalid_config+issues 形整批拒（CAS 前零副作用）。
- H2 provider-update 未知字段 400 unknown_field（此前静默 no-op 回 200，
  Mac M1 实证：IF 时代字段名 replace_key/new_key 得 200 假成功）。

$ 非 ${ 形态=明文合法值，全面放行（D4 判据）。
"""
import unittest

from tests._harness import GatewayFixture, http_call


def _profile(key: str) -> dict:
    return {"kind": "cloud", "models": ["demo-model"], "credential_ref": None,
            "ingress": {"openai": True, "anthropic": True}, "enabled": True,
            "source": "user", "note": "", "key": key}


class SecretTemplateGateHttpTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        self.base = self.gw.base_url

    def _rev(self, path: str) -> int:
        _c, view = http_call(self.base, "GET", path)
        return view["revision"]

    def _fp(self, name: str) -> str:
        _c, raw = http_call(self.base, "GET", "/admin/cloud/providers")
        return next(x for x in raw["providers"] if x["name"] == name)["config_fingerprint"]

    # ---------- H1：单值面 = invalid_secret_template ----------

    def test_cloud_add_rejects_template_key(self):
        status, out = http_call(self.base, "POST", "/admin/cloud/providers", {
            "name": "relaytpl", "api_key": "${RELAY_KEY}",
            "openai_base": "https://relay.example/v1"})
        self.assertEqual(status, 400)
        self.assertEqual(out["error"], "invalid_secret_template")

    def test_cloud_update_replace_rejects_template_key(self):
        # 先建正常 provider，再换键——update 路径同门精判（CAS 未提交零副作用）
        status, out = http_call(self.base, "POST", "/admin/cloud/providers", {
            "name": "relayupd", "api_key": "sk-plain-ok",
            "openai_base": "https://relay.example/v1"})
        self.assertEqual(status, 200, out)
        status, out = http_call(self.base, "POST", "/admin/cloud/provider-update", {
            "name": "relayupd", "key_action": "replace",
            "api_key": "${NEW_KEY}",
            "expected_config_fingerprint": self._fp("relayupd")})
        self.assertEqual(status, 400, out)
        self.assertEqual(out["error"], "invalid_secret_template")

    # ---------- H1：PUT 多值面 = invalid_config issues 整批拒 ----------

    def test_profiles_put_rejects_template_key(self):
        rev = self._rev("/admin/profiles")
        status, out = http_call(self.base, "PUT", "/admin/profiles", {
            "expected_revision": rev,
            "profiles": {"p1": _profile("${RELAY_KEY}")}})
        self.assertEqual(status, 400, out)
        self.assertEqual(out["error"], "invalid_config")
        self.assertTrue(any("模板形态" in i for i in out["issues"]), out)

    def test_keys_put_rejects_template_key(self):
        rev = self._rev("/admin/keys")
        status, out = http_call(self.base, "PUT", "/admin/keys", {
            "expected_revision": rev,
            "keys": [{"id": "k1", "name": "k1", "key": "sk-${x}",
                      "enabled": True}]})
        self.assertEqual(status, 400, out)
        self.assertEqual(out["error"], "invalid_config")
        self.assertTrue(any("模板形态" in i for i in out["issues"]), out)

    def test_config_import_rejects_template_key(self):
        status, out = http_call(self.base, "PUT", "/admin/config", {
            "expected": {"profiles": self._rev("/admin/profiles"),
                         "bindings": self._rev("/admin/bindings"),
                         "keys": self._rev("/admin/keys")},
            "keys": [{"id": "k1", "name": "k1", "key": "sk-${x}",
                      "enabled": True}]})
        self.assertEqual(status, 400, out)
        self.assertEqual(out["error"], "invalid_config")
        self.assertTrue(any("模板形态" in i for i in out["issues"]), out)

    # ---------- H2：未知字段 400 ----------

    def test_provider_update_rejects_unknown_field(self):
        # IF 时代字段名 replace_key/new_key 得 200 假成功（Mac M1 实证）——
        # fail-closed 400 unknown_field（C2 契约）
        status, out = http_call(self.base, "POST", "/admin/cloud/providers", {
            "name": "relayunk", "api_key": "sk-plain-ok",
            "openai_base": "https://relay.example/v1"})
        self.assertEqual(status, 200, out)
        status, out = http_call(self.base, "POST", "/admin/cloud/provider-update", {
            "name": "relayunk", "replace_key": True, "new_key": "sk-whatever",
            "expected_config_fingerprint": self._fp("relayunk")})
        self.assertEqual(status, 400, out)
        self.assertEqual(out["error"], "unknown_field")
        self.assertIn("replace_key", out["fields"])
        self.assertIn("new_key", out["fields"])


if __name__ == "__main__":
    unittest.main()
