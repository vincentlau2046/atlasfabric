# A4-3a 模型属性写口全字段化钉（2026-12-16，契约 §2.1 D2' 目标形 + cloud.md A4；
# 批 3a）。基线缺陷（#151 A4 实测）：tag 只处理 supports_vision/supports_tools
# 两布尔且 bool() 强转丢 0/false 区分；context_window=2048 后 tag 4096 写不进、
# tag null 清不掉（均 200 假成功）；未知字段静默忽略（H2 同族）。
# 目标形：tag=全字段单写口——已知字段类型校验（bool/数值不串型）、null=显式
# 清除（移除键）、0/false 原样存储可区分、未知字段 400 unknown_field 且无
# 部分写；add 同门（未知/错型 400、0/false 原样）。
# 全部夹具合成（stub-model / host.example），脱敏红线。
import unittest

from atlasfabric_gateway import cloud as cloud_mod
from tests._harness import GatewayFixture
from tests.test_bridge_http import KEY, call


def _spec(gw, provider="a4p", model="stub-model") -> dict:
    body = cloud_mod.read_cloud(gw.root)["providers"][provider]
    return (body.get("model_specs") or {}).get(model) or {}


class A4ModelWritePortTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        code, out = call(f"{self.gw.base_url}/admin/cloud/providers", "POST", {
            "name": "a4p", "api_key": "sk-a4",
            "openai_base": "https://stub.example/v1"})
        self.assertEqual(code, 200, out)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _pm(self, **payload):
        payload.setdefault("provider", "a4p")
        payload.setdefault("model", "stub-model")
        return call(f"{self.gw.base_url}/admin/cloud/provider-models",
                    "POST", payload)

    # ---------- tag：全字段往返 + 0/false 可区分 ----------

    def test_tag_full_field_roundtrip(self):
        code, out = self._pm(action="tag", supports_vision=False,
                             context_window=4096, max_output_tokens=200,
                             price_input=0)
        self.assertEqual(code, 200, out)
        spec = _spec(self.gw)
        self.assertEqual(spec.get("context_window"), 4096)
        self.assertEqual(spec.get("max_output_tokens"), 200)
        self.assertEqual(spec.get("price_input"), 0)
        self.assertIs(spec.get("supports_vision"), False)

    def test_tag_null_explicitly_clears(self):
        code, out = self._pm(action="tag", context_window=2048)
        self.assertEqual(code, 200, out)
        self.assertEqual(_spec(self.gw).get("context_window"), 2048)
        code, out = self._pm(action="tag", context_window=None)
        self.assertEqual(code, 200, out)
        # A4 本体：现状 tag 不认 context_window，null 假成功后 2048 仍在（RED）
        self.assertNotIn("context_window", _spec(self.gw))

    def test_tag_numeric_field_write_roundtrip(self):
        # A4 本体：现状 tag 只认两布尔——context_window=4096 假成功（RED）
        code, out = self._pm(action="tag", context_window=4096)
        self.assertEqual(code, 200, out)
        self.assertEqual(_spec(self.gw).get("context_window"), 4096)

    # ---------- tag：未知字段 fail-closed 无部分写 ----------

    def test_tag_unknown_field_400_no_partial_write(self):
        code, out = self._pm(action="tag", supports_vision=True,
                             unknown_attr="x")
        self.assertEqual(code, 400, out)
        self.assertEqual(out["error"], "unknown_field", out)
        # 无部分写：同载荷内的合法字段也不得落
        self.assertNotIn("supports_vision", _spec(self.gw))

    def test_tag_wrong_type_400(self):
        code, out = self._pm(action="tag", context_window="4096")
        self.assertEqual(code, 400, out)
        self.assertNotIn("context_window", _spec(self.gw))

    def test_tag_int_into_bool_attr_400_no_coerce(self):
        # Q37 依赖钉（评审 2026-12-16）：int→bool 位拒绝，无隐式 coerce——
        # 旧 bool() 强转下 supports_vision=1 会静默造出 vision 候选（允许
        # 名单制下=凭空入 yes 集）；现须 400 且零部分写（校验先于 CAS）。
        code, out = self._pm(action="tag", supports_vision=1)
        self.assertEqual(code, 400, out)
        self.assertNotIn("supports_vision", _spec(self.gw))

    # ---------- add：同门对齐（0/false 原样、未知/错型 400） ----------

    def test_add_zero_and_false_stored(self):
        code, out = self._pm(action="add", supports_vision=False,
                             price_input=0)
        self.assertEqual(code, 200, out)
        spec = _spec(self.gw)
        self.assertIs(spec.get("supports_vision"), False)
        self.assertEqual(spec.get("price_input"), 0)

    def test_add_unknown_field_400_no_partial_write(self):
        code, out = self._pm(action="add", context_window=1024,
                             unknown_attr="x")
        self.assertEqual(code, 400, out)
        self.assertEqual(out["error"], "unknown_field", out)
        self.assertEqual(_spec(self.gw), {})  # spec 未创建


if __name__ == "__main__":
    unittest.main()
