# Q09 T4（0.1.44 工单 39cc，#3 收口）：floor_models 可停用——provider 级
# disabled_models 可选字段（缺省/空 → 存量 100% 零行为差）；声明面
# model_specs 键停用后不进地板（发布/直路由/入池全走 floor_models 消费点）。
import unittest

from atlasfabric_gateway import cloud as cloud_mod
from tests._harness import GatewayFixture
from tests.test_bridge_http import call


def _rec(**over):
    rec = {"enabled_models": ["a", "b"],
           "model_specs": {"c": {"model_id": "c", "manual": True}},
           "aliases": {}}
    rec.update(over)
    return rec


class FloorDisabledModelsTest(unittest.TestCase):
    def test_no_field_zero_behavior_diff(self):
        # 存量零行为差：无字段/空集/None → 地板 = 旧 union（顺序去重不变）
        self.assertEqual(cloud_mod.floor_models(_rec()), ["a", "b", "c"])
        self.assertEqual(cloud_mod.floor_models(_rec(disabled_models=[])),
                         ["a", "b", "c"])
        self.assertEqual(cloud_mod.floor_models(_rec(disabled_models=None)),
                         ["a", "b", "c"])

    def test_disabled_exits_floor(self):
        self.assertEqual(cloud_mod.floor_models(_rec(disabled_models=["c"])),
                         ["a", "b"])
        self.assertEqual(cloud_mod.floor_models(_rec(disabled_models=["a", "c"])),
                         ["b"])
        self.assertEqual(cloud_mod.floor_models(_rec(disabled_models=["a", "b", "c"])),
                         [])

    def test_disabled_unknown_model_inert(self):
        self.assertEqual(cloud_mod.floor_models(_rec(disabled_models=["zzz"])),
                         ["a", "b", "c"])


class ProviderModelsDisabledWritePortTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        code, out = call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
                         {"name": "relay1", "api_key": "k2",
                          "openai_base": "https://relay.example/v1"})
        self.assertEqual((code, out.get("status")), (200, "added"), out)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _wire_provider(self):
        code, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        self.assertEqual(code, 200)
        return next(x for x in raw["providers"] if x["name"] == "relay1")

    def _inner_rec(self):
        # cloud.json 内形（model_specs dict 形）——floor_models 消费形态
        return cloud_mod.read_cloud(self.gw.root)["providers"]["relay1"]

    def _act(self, action, model):
        return call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
                    {"provider": "relay1", "action": action, "model": model})

    def test_disable_spec_model_writes_disabled_models(self):
        self.assertEqual(self._act("add", "spec-x")[1]["status"], "ok")
        self.assertEqual(self._act("disable", "spec-x")[1]["status"], "ok")
        p = self._wire_provider()
        self.assertNotIn("spec-x", p["enabled_models"])
        self.assertIn("spec-x", p["disabled_models"])   # 声明保留、地板退出
        self.assertNotIn("spec-x", cloud_mod.floor_models(self._inner_rec()))

    def test_disable_user_added_keeps_current_behavior(self):
        # user-added（无 spec）维持现状：仅移出 enabled_models，不写 disabled_models
        self.assertEqual(self._act("enable", "m1")[1]["status"], "ok")
        self.assertEqual(self._act("disable", "m1")[1]["status"], "ok")
        p = self._wire_provider()
        self.assertNotIn("m1", p["enabled_models"])
        self.assertEqual(p.get("disabled_models") or [], [])

    def test_enable_restores_disabled_spec_model(self):
        self._act("add", "spec-x")
        self._act("disable", "spec-x")
        self.assertEqual(self._act("enable", "spec-x")[1]["status"], "ok")
        p = self._wire_provider()
        self.assertIn("spec-x", p["enabled_models"])
        self.assertNotIn("spec-x", p.get("disabled_models") or [])
        self.assertIn("spec-x", cloud_mod.floor_models(self._inner_rec()))

    def test_remove_cleans_disabled_entry(self):
        # 僵尸清理：remove 后 disabled_models 不得残留（防 re-add 后静默不可达）
        self._act("add", "spec-x")
        self._act("disable", "spec-x")
        self.assertEqual(self._act("remove", "spec-x")[1]["status"], "ok")
        self.assertNotIn("spec-x",
                         self._wire_provider().get("disabled_models") or [])

    def test_readd_after_disable_not_suppressed(self):
        self._act("add", "spec-x")
        self._act("disable", "spec-x")
        self._act("remove", "spec-x")
        self.assertEqual(self._act("add", "spec-x")[1]["status"], "ok")
        self.assertIn("spec-x", cloud_mod.floor_models(self._inner_rec()))


if __name__ == "__main__":
    unittest.main()
