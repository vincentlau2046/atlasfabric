# 块4 T3 RED：选择器内核（移植 IF selector.py @35aeb10 + N4 简化）。
#   - 确定性排序 (priority, id)；first_only 截断尝试链至 1；
#   - cross_location 关闭：home = 首个静态兼容候选位置，其余 cross_location_disabled；
#   - 错误分级：pool_disabled / fallback_disabled 与 no_ready_target 可区分 /
#     no_compatible_target；排除码 location_not_allowed / no_evidence（AF 语义 =
#     协议不可服务）/ local_not_ready / cloud_model_missing / cooldown（T4 注入）；
#   - dry-run/status 与真实选择共用同一函数（R2）；零副作用钉死。
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from atlasfabric_gateway import config
from tests._harness import GatewayFixture
from tests.test_bridge_http import KEY, call
from tests.test_pools_config import _pool


def _view(**over):
    """合成 RuntimeView（真类型——select_pool 按 dataclass 属性访问）。"""
    from atlasfabric_gateway.pools import RuntimeView
    base = {"active_services": {"m1"}, "cloud_models": {"prov/m1"},
            "cooling_fingerprints": frozenset()}
    base.update(over)
    return RuntimeView(
        active_services=frozenset(base["active_services"]),
        cloud_models=frozenset(base["cloud_models"]),
        cooling_fingerprints=frozenset(base["cooling_fingerprints"]))


def _cloud_cand(cid="c1", priority=1, provider="prov", model_id="m1"):
    return {"id": cid, "priority": priority, "kind": "cloud",
            "provider": provider, "model_id": model_id}


def _local_cand(cid="l1", priority=1, model_name="m1"):
    return {"id": cid, "priority": priority, "kind": "local",
            "model_name": model_name}


def _pool_body(candidates, **over):
    body = _pool(candidates=candidates)
    body.update(over)
    return body


class SelectorKernelTest(unittest.TestCase):
    """纯函数级：pools.select_pool 决策表。candidates_view 由
    build_candidates_view 供给（fingerprint + 协议可服务性）。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="af-pools-t3-"))
        (self.root / "config").mkdir()

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _sel(self, pool_body, candidates, req=None, runtime=None,
             providers=None):
        from atlasfabric_gateway import pools
        view = pools.build_candidates_view(
            self.root, {"p": pool_body},
            engines={"e1": {"models": ["m1"], "port": 28999}},
            providers=providers or {
                "prov": {"enabled": True, "openai_base": "http://x",
                         "anthropic_base": None,
                         "enabled_models": ["m1"]}})
        return pools.select_pool(pool_body, view["p"],
                                 req or pools.RequestRequirements("openai"),
                                 runtime or _view())

    def test_deterministic_sort_priority_then_id(self):
        cands = [_cloud_cand("b", 1, model_id="m2"), _cloud_cand("a", 1)]
        sel = self._sel(_pool_body(cands), cands,
                        runtime=_view(cloud_models={"prov/m1", "prov/m2"}))
        self.assertEqual([d.candidate_id for d in sel.decisions], ["a", "b"])
        self.assertEqual([c["id"] for c in sel.ordered], ["a", "b"])

    def test_first_only_truncates_chain_and_error_is_distinct(self):
        cands = [_cloud_cand("c1", 1), _cloud_cand("c2", 2)]
        sel = self._sel(_pool_body(cands, strategy="first_only",
                                   enabled=True), cands,
                        runtime=_view(active_services=set(),
                                      cloud_models=set()))
        self.assertEqual(sel.compatible_count, 1)  # 截断后至多 1
        self.assertEqual(sel.error, "fallback_disabled")
        self.assertEqual([d.candidate_id for d in sel.decisions], ["c1"])

    def test_priority_failover_all_unready_is_no_ready_target(self):
        cands = [_cloud_cand("c1", 1), _cloud_cand("c2", 2)]
        sel = self._sel(_pool_body(cands), cands,
                        runtime=_view(active_services=set(),
                                      cloud_models=set()))
        self.assertIsNone(sel.chosen)
        self.assertEqual(sel.error, "no_ready_target")
        self.assertEqual(sel.compatible_count, 2)

    def test_no_compatible_target_when_protocol_unserviceable(self):
        cands = [_cloud_cand("c1", 1)]
        # provider 无 anthropic_base 且无 openai_base → 协议不可服务
        from atlasfabric_gateway import pools as pools_mod
        cv = pools_mod.build_candidates_view(
            self.root, {"p": _pool_body(cands)},
            engines={}, providers={"prov": {"enabled": True,
                                            "openai_base": None,
                                            "anthropic_base": None,
                                            "enabled_models": ["m1"]}})
        sel = pools_mod.select_pool(
            _pool_body(cands), cv["p"],
            pools_mod.RequestRequirements("openai"), _view())
        self.assertEqual([d.reason for d in sel.decisions], ["no_evidence"])
        self.assertEqual(sel.error, "no_compatible_target")

    def test_cross_location_disabled_picks_home_and_excludes_other(self):
        cands = [_cloud_cand("c1", 1), _local_cand("l1", 2)]
        sel = self._sel(_pool_body(cands, allow_cross_location=False,
                                   allowed_locations=["local", "cloud"]), cands)
        reasons = {d.candidate_id: d.reason for d in sel.decisions}
        self.assertEqual(reasons["c1"], "ok")  # home = cloud（首个静态兼容）
        self.assertEqual(reasons["l1"], "cross_location_disabled")

    def test_location_not_allowed(self):
        cands = [_cloud_cand("c1", 1)]
        sel = self._sel(_pool_body(cands, allowed_locations=["local"]), cands)
        self.assertEqual([d.reason for d in sel.decisions], ["location_not_allowed"])
        self.assertEqual(sel.error, "no_compatible_target")

    def test_local_not_ready_vs_cloud_model_missing(self):
        cands = [_local_cand("l1", 1, model_name="m9"),
                 _cloud_cand("c1", 2, model_id="m9")]
        sel = self._sel(
            _pool_body(cands, allowed_locations=["local", "cloud"],
                       allow_cross_location=True), cands,
            runtime=_view(active_services=set(), cloud_models=set()))
        reasons = {d.candidate_id: d.reason for d in sel.decisions}
        self.assertEqual(reasons["l1"], "local_not_ready")
        self.assertEqual(reasons["c1"], "cloud_model_missing")
        self.assertEqual(sel.error, "no_ready_target")

    def test_pool_disabled(self):
        sel = self._sel(_pool_body([_cloud_cand()], enabled=False),
                        [_cloud_cand()])
        self.assertEqual(sel.error, "pool_disabled")
        self.assertEqual(sel.decisions, ())

    def test_cooldown_exclusion_input(self):
        cands = [_cloud_cand("c1", 1, provider="prov"),
                 _cloud_cand("c2", 2, provider="prov2")]
        rt = _view(cloud_models={"prov/m1", "prov2/m1"},
                   cooling_fingerprints={"cloud:prov"})
        sel = self._sel(_pool_body(cands), cands, runtime=rt,
                        providers={"prov": {"enabled": True,
                                            "openai_base": "http://x",
                                            "anthropic_base": None,
                                            "enabled_models": ["m1"]},
                                   "prov2": {"enabled": True,
                                             "openai_base": "http://y",
                                             "anthropic_base": None,
                                             "enabled_models": ["m1"]}})
        reasons = {d.candidate_id: d.reason for d in sel.decisions}
        self.assertEqual(reasons["c1"], "cooldown")
        self.assertEqual(reasons["c2"], "ok")  # 异 provider 异端点指纹

    def test_candidates_view_emits_dual_fingerprints(self):
        """S3（#92 §2.1.2）：候选视图双键——fingerprint（端点级）+
        target_fingerprint（<endpoint_fp>/<物理模型> 目标级）。"""
        from atlasfabric_gateway import pools as pools_mod
        cloud_c = [_cloud_cand("c1", 1, provider="prov", model_id="m1")]
        cv = pools_mod.build_candidates_view(
            self.root, {"p": _pool_body(cloud_c)}, engines={},
            providers={"prov": {"enabled": True, "openai_base": "http://x",
                                "anthropic_base": None,
                                "enabled_models": ["m1"]}})
        self.assertEqual(cv["p"]["c1"]["fingerprint"], "cloud:prov")
        self.assertEqual(cv["p"]["c1"]["target_fingerprint"],
                         "cloud:prov/m1")
        local_c = [_local_cand("l1", 1, model_name="m1")]
        lv = pools_mod.build_candidates_view(
            self.root, {"p": _pool_body(local_c)},
            engines={"e1": {"models": ["m1"], "port": 28999}}, providers={})
        self.assertEqual(lv["p"]["l1"]["fingerprint"], "engine:e1")
        self.assertEqual(lv["p"]["l1"]["target_fingerprint"],
                         "engine:e1/m1")

    def test_target_cooldown_excludes_only_matching_target(self):
        """S3 RED：目标级冷却只排除同 <endpoint_fp>/<model>——同端点其余
        模型不再连坐（404 隔离粒度修复的选择面）。"""
        cands = [_cloud_cand("c1", 1, provider="prov", model_id="m1"),
                 _cloud_cand("c2", 2, provider="prov", model_id="m2")]
        rt = _view(cloud_models={"prov/m1", "prov/m2"},
                   cooling_fingerprints={"cloud:prov/m1"})
        sel = self._sel(_pool_body(cands), cands, runtime=rt)
        reasons = {d.candidate_id: d.reason for d in sel.decisions}
        self.assertEqual(reasons["c1"], "cooldown")
        self.assertEqual(reasons["c2"], "ok")

    def test_endpoint_cooldown_excludes_all_sibling_targets(self):
        """端点级冷却（401/403/熔断）仍排除同端点全部候选（语义保持）。"""
        cands = [_cloud_cand("c1", 1, provider="prov", model_id="m1"),
                 _cloud_cand("c2", 2, provider="prov", model_id="m2")]
        rt = _view(cloud_models={"prov/m1", "prov/m2"},
                   cooling_fingerprints={"cloud:prov"})
        sel = self._sel(_pool_body(cands), cands, runtime=rt)
        reasons = {d.candidate_id: d.reason for d in sel.decisions}
        self.assertEqual(reasons["c1"], "cooldown")
        self.assertEqual(reasons["c2"], "cooldown")
        self.assertEqual(sel.error, "no_ready_target")

    def test_anthropic_bridge_serviceability(self):
        """N1：openai-only 云候选对 anthropic 请求可服务（经桥）——不设
        「声明=原生端点」限定（IF 生产缺陷不复刻）。"""
        from atlasfabric_gateway import pools as pools_mod
        cands = [_cloud_cand("c1", 1)]
        cv = pools_mod.build_candidates_view(
            self.root, {"p": _pool_body(cands)},
            engines={},
            providers={"prov": {"enabled": True, "openai_base": "http://x",
                                "anthropic_base": None,
                                "enabled_models": ["m1"]}})
        sel = pools_mod.select_pool(
            _pool_body(cands), cv["p"],
            pools_mod.RequestRequirements("anthropic"), _view())
        self.assertEqual([d.reason for d in sel.decisions], ["ok"])
        self.assertIsNotNone(sel.chosen)


class SelectorValidationTightenTest(unittest.TestCase):
    """T3 校验收紧（对齐 IF config.py:236–285）：位置枚举、cross 双位置规则、
    accept_declared:false 显式拒绝（N4）。"""

    def test_allowed_locations_enum(self):
        with self.assertRaises(config.PoolsValidationError):
            config.validate_pools({"fabric-web": _pool(allowed_locations=["mars"])})

    def test_cross_location_requires_both_local_and_cloud(self):
        with self.assertRaises(config.PoolsValidationError):
            config.validate_pools({"fabric-web": _pool(
                allow_cross_location=True,
                allowed_locations=["local", "edge"])})
        out = config.validate_pools({"fabric-web": _pool(
            allow_cross_location=True,
            allowed_locations=["local", "cloud"])})
        self.assertTrue(out["fabric-web"]["allow_cross_location"])

    def test_accept_declared_false_rejected(self):
        with self.assertRaises(config.PoolsValidationError) as cm:
            config.validate_pools({"fabric-web": _pool(accept_declared=False)})
        self.assertTrue(any("accept_declared" in i for i in cm.exception.issues))
        # 缺省/true → round-trip 保留（未知字段原则）
        out = config.validate_pools({"fabric-web": _pool(accept_declared=True)})
        self.assertTrue(out["fabric-web"]["accept_declared"])


class SelectorHttpTest(unittest.TestCase):
    """dry-run/status 端点：与真实选择共用同一函数（R2）、零副作用钉死。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        # 云 provider + 池（cloud 候选；引擎停机形态覆盖 local_not_ready）
        cloud_mod_write = {
            "providers": {"prov": {"enabled": True,
                                   "openai_base": "http://127.0.0.1:9",
                                   "anthropic_base": None,
                                   "enabled_models": ["cloud-m"],
                                   "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}
        from atlasfabric_gateway import cloud as cloud_mod
        cloud_mod.write_cloud(self.gw.root, cloud_mod_write, 0)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT", {
            "expected_revision": 0,
            "pools": {"fabric-web": _pool(candidates=[
                _cloud_cand("c1", 1, provider="prov", model_id="cloud-m"),
                _local_cand("l1", 2, model_name="engine-m")],
                allowed_locations=["local", "cloud"],
                allow_cross_location=True)}})
        self.assertEqual(code, 200, out)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_dry_run_decision_table_zero_side_effect(self):
        code, out = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                         {"pool": "fabric-web", "protocol": "openai"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["pool"], "fabric-web")
        reasons = {d["candidate_id"]: d["reason"] for d in out["decisions"]}
        self.assertEqual(reasons["c1"], "ok")          # 云候选在场 → ready
        self.assertEqual(reasons["l1"], "local_not_ready")  # 引擎未启动
        self.assertEqual(out["error"], None)
        self.assertEqual(out["chosen"]["id"], "c1")
        # 零副作用：revision 不动、无上游接触（纯函数）
        _, view = call(f"{self.gw.base_url}/admin/pools")
        self.assertEqual(view["revision"], 1)

    def test_dry_run_unknown_pool(self):
        code, out = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                         {"pool": "fabric-nope", "protocol": "openai"})
        self.assertEqual(code, 404)
        self.assertEqual(out["error"], "unknown_pool")

    def test_status_endpoint_both_protocols(self):
        code, out = call(f"{self.gw.base_url}/admin/pools/status")
        self.assertEqual(code, 200)
        entry = out["pools"]["fabric-web"]
        self.assertIn("openai", entry)
        self.assertIn("anthropic", entry)
        self.assertEqual(entry["openai"]["error"], None)
        # 零副作用
        _, view = call(f"{self.gw.base_url}/admin/pools")
        self.assertEqual(view["revision"], 1)


if __name__ == "__main__":
    unittest.main()
