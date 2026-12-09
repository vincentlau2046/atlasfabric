# 块1 T8 RED：外部直改识别与坏候选门禁（gate4：合法外部改动可识别，坏候选可诊断）。
# 契约（定稿路线图 §1.2 块1 + docs/architecture/config-domain-effect-matrix.md 外部直改节）：
#   - 每次 CAS 写成功落 config/.integrity.json 写基线 {域: {revision, digest}}；
#   - GET /admin/config/version 增加 integrity 字段（诊断面：损坏域也不 500，
#     revisions 该域 null + degraded 令牌）；
#   - 带版本外部改动（原子替换、revision 前移）→ external_versioned：可识别、
#     版本令牌前移、不阻断后续提交；
#   - 未带版本外部改动（内容变、revision 未变）→ external_unversioned：组合提交
#     400 指名该域 + 修复路径；同代提交该域（全量替换）重建基线后恢复 ok。
# 全部数据合成（sk-test 前缀、回环地址），脱敏红线。
import json
import os
import unittest

from atlasfabric_gateway import config

from tests._harness import GatewayFixture, http_call, seed_upstreams

KEY_A = "sk-test-inbound-a-000000000001"


def _version(base_url: str):
    return http_call(base_url, "GET", "/admin/config/version")


class ExternalChangesTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        # 合成 base_url（回环保留段；本文件不发数据面请求，不需要活 stub）
        config.write_keys(self.gw.root, [{"id": "k1", "key": KEY_A}], 0)
        seed_upstreams(self.gw.root, {
            "u1": {"base_url": "http://127.0.0.1:1/stub-a", "api_key": "sk-test-upstream-a",
                   "models": ["demo-model"]},
        })

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _profiles_path(self):
        return config.profiles_path(self.gw.root)

    def test_ext0_baseline_ok_after_api_writes(self):
        """经管理 API 的全部写入 → 逐域基线齐 → integrity 全 ok（engines 未部署
        → unknown）。"""
        code, meta = _version(self.gw.base_url)
        self.assertEqual(code, 200)
        # 块3 T6b：integrity 增 cloud 域（未部署 → unknown，同 engines 形态）
        # 块4 T2：integrity 覆盖面扩至 pools 域（未部署 → unknown，同 engines 形态）
        self.assertEqual(meta["integrity"], {"profiles": "ok", "bindings": "ok",
                                             "keys": "ok", "engines": "unknown",
                                             "cloud": "unknown", "pools": "unknown"})

    def test_ext1_versioned_external_edit_identified_not_blocked(self):
        """合法外部改动：原子替换 profiles.json（revision+1、新增 u2）→
        external_versioned；版本令牌前移；不阻断 keys-only 提交。"""
        _, before = _version(self.gw.base_url)
        path = self._profiles_path()
        raw = json.loads(path.read_text(encoding="utf-8"))
        u1 = raw["profiles"]["u1"]
        raw["revision"] += 1
        raw["profiles"]["u2"] = {**u1, "note": "外部新增"}
        tmp = path.with_name(path.name + ".ext-tmp")
        tmp.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)  # 原子替换 = 带版本外部改动的正规形态

        code, meta = _version(self.gw.base_url)
        self.assertEqual(code, 200)
        self.assertEqual(meta["integrity"]["profiles"], "external_versioned")
        self.assertEqual(meta["revisions"]["profiles"], before["revisions"]["profiles"] + 1)
        self.assertNotEqual(meta["config_version"], before["config_version"])

        # 不阻断：非提交域带版本外部改动不牵连 keys-only 提交
        _, keys_view = http_call(self.gw.base_url, "GET", "/admin/keys")
        code, out = http_call(self.gw.base_url, "PUT", "/admin/config", {
            "expected": {"keys": keys_view["revision"]},
            "keys": [{"id": "k1", "key": KEY_A}],
        })
        self.assertEqual(code, 200, out)

    def test_ext2_unversioned_candidate_diagnosed_and_gated(self):
        """坏候选：同 revision 直改内容 → external_unversioned；组合提交 400 指名
        该域与修复路径；同代提交该域重建基线 → ok。"""
        path = self._profiles_path()
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["profiles"]["u1"]["note"] = "手改未带版本"
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

        code, meta = _version(self.gw.base_url)
        self.assertEqual(code, 200)
        self.assertEqual(meta["integrity"]["profiles"], "external_unversioned")

        # 门禁：keys-only 提交被拒（坏候选域未提交 → 有效代不可信）
        _, keys_view = http_call(self.gw.base_url, "GET", "/admin/keys")
        code, out = http_call(self.gw.base_url, "PUT", "/admin/config", {
            "expected": {"keys": keys_view["revision"]},
            "keys": [{"id": "k1", "key": KEY_A}],
        })
        self.assertEqual(code, 400, out)
        self.assertEqual(out["error"], "invalid_config")
        self.assertTrue(any("profiles" in i for i in out["issues"]), out)
        self.assertTrue(any("基线" in i for i in out["issues"]), out)

        # 修复路径：同代提交该域（全量替换 = 接受现状为事实）→ 基线重建
        _, cur = http_call(self.gw.base_url, "GET", "/admin/profiles")
        code, out = http_call(self.gw.base_url, "PUT", "/admin/config", {
            "expected": {"profiles": cur["revision"]},
            "profiles": cur["profiles"],
        })
        self.assertEqual(code, 200, out)
        _, meta = _version(self.gw.base_url)
        self.assertEqual(meta["integrity"]["profiles"], "ok")

    def test_ext3_corrupted_domain_keeps_diagnosis_face_up(self):
        """损坏域：profiles.json 破坏 → integrity corrupted；版本端点仍 200
        （revisions 该域 null、degraded 令牌）——诊断面永不 500。"""
        self._profiles_path().write_bytes(b"{not json")

        code, meta = _version(self.gw.base_url)
        self.assertEqual(code, 200)
        self.assertEqual(meta["integrity"]["profiles"], "corrupted")
        self.assertIsNone(meta["revisions"]["profiles"])
        self.assertIn("degraded", meta["config_version"])


if __name__ == "__main__":
    unittest.main()


class CloudIntegrityTest(unittest.TestCase):
    """块3 T6b（0.1.13 批 S4）：cloud 域接入完整性诊断——云写走 _cas_write
    侧车基线已自动记录（cloud.py:41），read_integrity 补诊断面即可。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_cloud_domain_diagnosed(self):
        from atlasfabric_gateway import cloud as cloud_mod
        rev = cloud_mod.write_cloud(self.gw.root, {"providers": {}, "retired_aliases": {}}, 0)
        self.assertEqual(rev, 1)
        integ = config.read_integrity(self.gw.root)
        self.assertEqual(integ.get("cloud"), "ok")

    def test_cloud_unversioned_tamper_diagnosed(self):
        from atlasfabric_gateway import cloud as cloud_mod
        cloud_mod.write_cloud(self.gw.root, {"providers": {"p": {"enabled": True}}, "retired_aliases": {}}, 0)
        path = cloud_mod.cloud_path(self.gw.root)
        raw = json.loads(path.read_text(encoding="utf-8"))
        raw["cloud"]["providers"]["p"]["note"] = "手改未带版本"
        path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        integ = config.read_integrity(self.gw.root)
        self.assertEqual(integ.get("cloud"), "external_unversioned")
