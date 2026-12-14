# 块4 T1 RED：pools 域模型与校验（定稿方案 R1/D3/D5/D6 + 评审 I3/I4）。
#   - config.py 新 pools 域（CAS/round-trip）+ validate_pools 严格类型纪律；
#   - 版本令牌追加 -o<rev>（旧形态前缀匹配不变）；
#   - D6 跨 profile 同名写校验 fail-closed（存量容忍）；I3 fabric- 前缀写禁
#     （profiles + engines，防物理模型被池分支静默遮蔽）。
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from atlasfabric_gateway import config
from tests._harness import GatewayFixture, engine_spec, fresh_port
from tests.test_bridge_http import KEY, call


def _pool(**over):
    body = {
        "enabled": True,
        "strategy": "priority_failover",
        "allowed_locations": ["cloud"],
        "allow_cross_location": False,
        "max_attempts": 3,
        "deadline_ms": 60000,
        "candidates": [
            {"id": "c1", "priority": 1, "kind": "cloud",
             "provider": "prov", "model_id": "m1"},
            {"id": "c2", "priority": 2, "kind": "cloud",
             "provider": "prov", "model_id": "m2"},
        ],
    }
    body.update(over)
    return body


def _profile(models):
    return {"kind": "cloud", "models": list(models), "credential_ref": None,
            "ingress": {"openai": True, "anthropic": True}, "enabled": True,
            "source": "user", "note": ""}


class PoolsDomainTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="af-pools-t1-"))
        (self.root / "config").mkdir()  # init 产物：config/ 由 load_root/init 建

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_read_pools_absent_file(self):
        self.assertEqual(config.read_pools(self.root),
                         {"revision": 0, "pools": {}})

    def test_write_read_roundtrip_and_cas_conflict(self):
        rev = config.write_pools(self.root, {"fabric-web": _pool()}, 0)
        self.assertEqual(rev, 1)
        view = config.read_pools(self.root)
        self.assertEqual(view["revision"], 1)
        self.assertEqual(view["pools"]["fabric-web"]["strategy"], "priority_failover")
        with self.assertRaises(config.RevisionConflict):
            config.write_pools(self.root, {"fabric-web": _pool()}, 0)

    def test_validate_normalizes_legacy_strategy_and_deadline_default(self):
        pool = _pool(strategy="priority")
        del pool["deadline_ms"]
        out = config.validate_pools({"fabric-web": pool})
        self.assertEqual(out["fabric-web"]["strategy"], "priority_failover")
        self.assertEqual(out["fabric-web"]["deadline_ms"], 60000)

    def test_validate_rejects_unknown_strategy(self):
        with self.assertRaises(config.PoolsValidationError) as cm:
            config.validate_pools({"fabric-web": _pool(strategy="round_robin")})
        self.assertTrue(any("strategy" in i for i in cm.exception.issues))

    def test_validate_rejects_slash_in_name(self):
        with self.assertRaises(config.PoolsValidationError):
            config.validate_pools({"a/b": _pool()})

    def test_validate_accepts_slashed_model_id_roundtrip(self):
        # Q03 T5 矩阵（写入/重读 × 含斜杠 ID）：池名禁 / 但候选物理模型 ID
        # 合法含 /（如 "Qwen/Qwen3" 形）——写侧收、round-trip 保留（A03 原则）
        slashed = _pool(candidates=[
            {"id": "c1", "priority": 1, "kind": "cloud",
             "provider": "prov", "model_id": "Qwen/Qwen3-synth"}])
        norm = config.validate_pools({"fabric-s": slashed})
        self.assertEqual(norm["fabric-s"]["candidates"][0]["model_id"],
                         "Qwen/Qwen3-synth")

    def test_validate_strict_types_reject_coercion(self):
        for over in ({"enabled": "true"}, {"max_attempts": "3"},
                     {"max_attempts": True}, {"deadline_ms": 60.5}):
            with self.subTest(over=over):
                with self.assertRaises(config.PoolsValidationError):
                    config.validate_pools({"fabric-web": _pool(**over)})

    def test_validate_max_attempts_range(self):
        for bad in (0, 11):
            with self.subTest(max_attempts=bad):
                with self.assertRaises(config.PoolsValidationError):
                    config.validate_pools({"fabric-web": _pool(max_attempts=bad)})

    def test_validate_max_attempts_expands_to_candidate_count(self):
        """A-PS6（fabric-max 事故修复同构，IF config.py@35aeb10:298-309；池 SDD
        R1）：max_attempts < 候选数 = 后续候选结构性不可达——写侧归一自动扩展
        有效槽位到全覆盖（2026-11-24 用户裁决：不得绑定配置迁移）。"""
        cands = [{"id": f"c{i}", "priority": i, "kind": "cloud",
                  "provider": "prov", "model_id": f"m{i}"} for i in (1, 2, 3)]
        out = config.validate_pools(
            {"fabric-web": _pool(max_attempts=1, candidates=cands)})
        self.assertEqual(out["fabric-web"]["max_attempts"], 3)  # RED：按原值保留
        # 不小于候选数时不动
        out = config.validate_pools({"fabric-web": _pool(max_attempts=5)})
        self.assertEqual(out["fabric-web"]["max_attempts"], 5)

    def test_validate_max_attempts_expansion_beyond_input_range(self):
        """扩展不受 1..10 输入域约束（IF 同：扩展值=候选数，配置迁移豁免）。"""
        cands = [{"id": f"c{i}", "priority": i, "kind": "cloud",
                  "provider": "prov", "model_id": f"m{i}"}
                 for i in range(1, 13)]
        out = config.validate_pools(
            {"fabric-web": _pool(max_attempts=2, candidates=cands)})
        self.assertEqual(out["fabric-web"]["max_attempts"], 12)

    def test_validate_deadline_range(self):
        for bad in (999, 300001):
            with self.subTest(deadline_ms=bad):
                with self.assertRaises(config.PoolsValidationError):
                    config.validate_pools({"fabric-web": _pool(deadline_ms=bad)})

    def test_validate_priority_unique_within_pool(self):
        pool = _pool()
        pool["candidates"][1]["priority"] = 1
        with self.assertRaises(config.PoolsValidationError):
            config.validate_pools({"fabric-web": pool})

    def test_validate_candidate_ids_globally_unique_across_pools(self):
        with self.assertRaises(config.PoolsValidationError):
            config.validate_pools({"a": _pool(), "b": _pool()})

    def test_validate_candidate_target_fabric_prefix_rejected(self):
        cpool = _pool()
        cpool["candidates"][0]["model_id"] = "fabric-x"
        with self.assertRaises(config.PoolsValidationError):
            config.validate_pools({"fabric-web": cpool})
        lpool = _pool(candidates=[{"id": "l1", "priority": 1, "kind": "local",
                                   "model_name": "fabric-y"}])
        with self.assertRaises(config.PoolsValidationError):
            config.validate_pools({"fabric-web": lpool})

    def test_validate_kind_fields(self):
        with self.assertRaises(config.PoolsValidationError):
            config.validate_pools({"fabric-web": _pool(candidates=[
                {"id": "c1", "priority": 1, "kind": "local"}])})
        with self.assertRaises(config.PoolsValidationError):
            config.validate_pools({"fabric-web": _pool(candidates=[
                {"id": "c1", "priority": 1, "kind": "cloud", "provider": "p"}])})
        with self.assertRaises(config.PoolsValidationError):
            config.validate_pools({"fabric-web": _pool(candidates=[
                {"id": "c1", "priority": 1, "kind": "cloud", "model_id": "m"}])})
        with self.assertRaises(config.PoolsValidationError):
            config.validate_pools({"fabric-web": _pool(candidates=[
                {"id": "c1", "priority": 1, "kind": "container"}])})

    def test_validate_empty_candidates_forces_disabled(self):
        out = config.validate_pools({"fabric-web": _pool(enabled=True, candidates=[])})
        self.assertFalse(out["fabric-web"]["enabled"])

    def test_validate_cross_location_requires_both_local_and_cloud(self):
        """T3 收紧（对齐 IF config.py:279）：cross 须双位置且为 local+cloud。"""
        with self.assertRaises(config.PoolsValidationError):
            config.validate_pools({"fabric-web": _pool(allow_cross_location=True,
                                                allowed_locations=["local"])})
        with self.assertRaises(config.PoolsValidationError):
            config.validate_pools({"fabric-web": _pool(allow_cross_location=True,
                                                allowed_locations=["local",
                                                                 "edge"])})
        out = config.validate_pools({"fabric-web": _pool(
            allow_cross_location=True,
            allowed_locations=["local", "cloud"])})
        self.assertTrue(out["fabric-web"]["allow_cross_location"])


class NamespaceGuardHttpTest(unittest.TestCase):
    """D6 跨 profile 同名 fail-closed（存量容忍）+ I3 fabric- 写禁（profiles/engines）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _put_profiles(self, profiles, expected_revision=0):
        return call(f"{self.gw.base_url}/admin/profiles", "PUT",
                    {"expected_revision": expected_revision,
                     "profiles": profiles})

    def test_profiles_duplicate_model_names_accepted(self):
        """D4（#92 裁决 + ledger S5，替代原 D6 400 契约）：跨 profile 同名模型
        写入 200——同名消解走 <profile>/<model> 显式寻址与裸名确定性解析，
        不再写面 fail-closed；fabric- 前缀写禁不变（下方独立用例）。"""
        code, out = self._put_profiles({
            "p1": _profile(["demo-model-a"]),
            "p2": _profile(["demo-model-a"])})
        self.assertEqual(code, 200, out)

    def test_profiles_distinct_models_accepted(self):
        code, out = self._put_profiles({
            "p1": _profile(["demo-model-a"]),
            "p2": _profile(["demo-model-b"])})
        self.assertEqual(code, 200)

    def test_profiles_fabric_prefix_model_rejected(self):
        """I3 RED：物理模型名占用 fabric- 池名空间 → 400（互斥靠写校验非巧合）。"""
        code, out = self._put_profiles({"p1": _profile(["fabric-x"])})
        self.assertEqual(code, 400)
        self.assertTrue(any("fabric-" in i for i in out["issues"]))

    def test_engines_fabric_prefix_model_rejected(self):
        spec = engine_spec(fresh_port())
        spec["models"] = ["fabric-x"]
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": {"e1": spec}})
        self.assertEqual(code, 400)
        self.assertTrue(any("fabric-" in i for i in out["issues"]))

    def test_existing_duplicate_profiles_file_tolerated_on_load(self):
        """D6 存量容忍：盘上已有同名双 profile（绕过 API 直写）→ 读取/版本面不受阻。"""
        config.write_profiles(self.gw.root, {
            "p1": _profile(["legacy-model"]),
            "p2": _profile(["legacy-model"])}, 0)
        code, out = call(f"{self.gw.base_url}/admin/config/version")
        self.assertEqual(code, 200)
        self.assertIn("config_version", out)


class VersionTokenPoolsTest(unittest.TestCase):
    """I4/D3：版本令牌追加 -o<pools_rev>；旧形态前缀匹配不变（块1 既有断言不动）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_config_version_carries_pools_revision(self):
        code, out = call(f"{self.gw.base_url}/admin/config/version")
        cv0 = out["config_version"]
        self.assertTrue(cv0.endswith("-o0"), "追加式分量：无池域时 revision 0（D3 明文格式变化）")
        config.write_pools(self.gw.root, {"fabric-web": _pool()}, 0)
        code, out = call(f"{self.gw.base_url}/admin/config/version")
        cv1 = out["config_version"]
        self.assertTrue(cv1.startswith(f"cfg-{out['instance']}-"))
        self.assertTrue(cv1.endswith("-o1"), cv1)
        config.write_pools(self.gw.root, {"fabric-web": _pool()}, 1)
        _, out = call(f"{self.gw.base_url}/admin/config/version")
        self.assertTrue(out["config_version"].endswith("-o2"))


class PoolNamePrefixTest(unittest.TestCase):
    """评审 F-2：池名强制 fabric- 前缀——数据面只路由 fabric-*（D5），
    /v1/models 源 4 按池名列出；非前缀池名会广告不可路由模型（发现面与
    路由面不自洽）。fail-closed 一条校验。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        config.load_root(self.root)
        self.addCleanup(self.tmp.cleanup)

    def test_non_fabric_name_rejected(self):
        with self.assertRaises(config.PoolsValidationError) as ctx:
            config.validate_pools({"web": _pool()})
        self.assertTrue(any("fabric-" in i for i in ctx.exception.issues))

    def test_fabric_prefix_accepted_and_roundtrip(self):
        out = config.validate_pools({"fabric-web": _pool()})
        self.assertIn("fabric-web", out)


if __name__ == "__main__":
    unittest.main()
