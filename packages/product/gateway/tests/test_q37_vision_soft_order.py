# Q37 T3 软偏好契约出证（RED·R3/D4 保守方案）——V1-V8 逐例（#151 R3 表）。
# 排序键对偶：req.vision=true 时**同优先级、同位置、cloud 槽位内**
# yes→unknown 稳定排列；非云槽位/home 锚定/first_only 截断机制/原因族/
# profile 与云既有序全不动；req.vision=false 恒旧序（回退键）。
# V6（Q37-2）：截断结果随软偏好变化——用例显式断言存活者是谁。
# V8：同能力按 id 稳定序+双键一致（spec 键与 spec.model_id）+caps 缺失
# 视为未知；双键冲突形态先报契约裁决（不在本块实现）。
# 全部夹具合成（prov-*/m-*），脱敏红线。排序用例以 SimpleNamespace 运行态
# 钉行为；runtime.vision_known_yes 集填充另测（build_runtime_view 真源）。
from types import SimpleNamespace
import unittest

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import config
from atlasfabric_gateway import pools as pools_mod
from tests.test_pools_config import _pool

REQ_OPEN = pools_mod.RequestRequirements("openai")
REQ_VIS = pools_mod.RequestRequirements("openai", vision=True)


def _cview(*cids, proto="openai", svc=True):
    return {cid: {"fingerprint": f"cloud:prov/{cid}",
                  "target_fingerprint": f"cloud:prov/{cid}/m",
                  "serviceable": {proto: svc}} for cid in cids}


def _rt(*, cloud_models=("prov/m-a", "prov/m-b", "prov/m-c"),
        known_no=frozenset(), known_yes=frozenset(),
        cooling=frozenset(), active=frozenset(),
        profile_models=frozenset()):
    return SimpleNamespace(
        active_services=frozenset(active),
        cloud_models=frozenset(cloud_models),
        profile_models=frozenset(profile_models),
        cooling_fingerprints=frozenset(cooling),
        vision_known_no=frozenset(known_no),
        vision_known_yes=frozenset(known_yes))


def _sel(cands, req, runtime, **pool_over):
    pool = {**_pool(candidates=cands), **pool_over}
    view = _cview(*(c["id"] for c in cands))
    return pools_mod.select_pool({**pool, "name": "fabric-t"}, view, req,
                                 runtime)


def _cloud(cid, priority, model_id, provider="prov"):
    return {"id": cid, "priority": priority, "kind": "cloud",
            "provider": provider, "model_id": model_id}


class VisionSoftOrderTest(unittest.TestCase):
    """D4 保守方案：cloud 槽位内 yes→unknown；其余边界全保留。"""

    # ---- V1：同优先级 yes 先于 unknown；vision=false 恢复 id 序 ----
    def test_v1_yes_before_unknown_same_priority(self):
        cands = [_cloud("c-a", 1, "m-a"), _cloud("c-b", 1, "m-b")]
        rt = _rt(known_yes={"prov/m-b"})
        out = _sel(cands, REQ_VIS, rt)
        self.assertEqual([c["id"] for c in out.ordered], ["c-b", "c-a"], out)
        self.assertEqual(out.chosen["id"], "c-b")
        # 回退键：不带图恒旧序（id 序）
        out = _sel(cands, REQ_OPEN, rt)
        self.assertEqual([c["id"] for c in out.ordered], ["c-a", "c-b"], out)

    # ---- V2：优先级压过视觉（跨优先级不重排） ----
    def test_v2_priority_dominates_vision(self):
        cands = [_cloud("c-a", 1, "m-a"), _cloud("c-b", 2, "m-b")]
        rt = _rt(known_yes={"prov/m-b"})
        out = _sel(cands, REQ_VIS, rt)
        self.assertEqual([c["id"] for c in out.ordered], ["c-a", "c-b"], out)

    # ---- V3：known-no 排除 + unknown 递补（Q03 排除族与偏好正交） ----
    def test_v3_known_no_excluded_unknown_fills(self):
        cands = [_cloud("c-a", 1, "m-a"), _cloud("c-b", 1, "m-b")]
        rt = _rt(known_no={"prov/m-b"})
        out = _sel(cands, REQ_VIS, rt)
        reasons = {d.candidate_id: d.reason for d in out.decisions}
        self.assertEqual(reasons["c-b"], "vision_unsupported")
        self.assertEqual([c["id"] for c in out.ordered], ["c-a"], out)

    # ---- V4：home 锚定与跨位置排除照旧（local 不因视觉改位） ----
    def test_v4_home_anchoring_unchanged(self):
        cands = [{"id": "c-l", "priority": 1, "kind": "local",
                  "model_name": "m-l"},
                 _cloud("c-y", 1, "m-a")]
        rt = _rt(known_yes={"prov/m-a"}, active={"m-l"})
        out = _sel(cands, REQ_VIS, rt,
                   allowed_locations=["cloud", "local"])
        self.assertEqual([c["id"] for c in out.ordered], ["c-l"], out)
        reasons = {d.candidate_id: d.reason for d in out.decisions}
        self.assertEqual(reasons["c-y"], "cross_location_disabled")

    # ---- V5：profile 与云既有序不动（云内重排不外溢） ----
    def test_v5_profile_order_unchanged_cloud_reorders_within(self):
        cands = [{"id": "c-p", "priority": 1, "kind": "profile",
                  "profile": "p1", "model": "m-p"},
                 _cloud("c-u", 1, "m-b"),
                 _cloud("c-y", 1, "m-a")]
        rt = _rt(cloud_models=("prov/m-a", "prov/m-b"),
                 profile_models={"p1/m-p"}, known_yes={"prov/m-a"})
        out = _sel(cands, REQ_VIS, rt, allowed_locations=["cloud"])
        # profile 位次不动（c-p 首位），云槽位内 yes 重排：c-y 越过 c-u
        self.assertEqual([c["id"] for c in out.ordered],
                         ["c-p", "c-y", "c-u"], out)
        # vision=false：全旧序
        out = _sel(cands, REQ_OPEN, rt)
        self.assertEqual([c["id"] for c in out.ordered],
                         ["c-p", "c-u", "c-y"], out)

    # ---- V6（Q37-2）：first_only 截断机制不动、存活者随序变 ----
    def test_v6_first_only_survivor_follows_soft_order(self):
        cands = [_cloud("c-a", 1, "m-a"), _cloud("c-b", 1, "m-b")]
        rt = _rt(known_yes={"prov/m-b"})
        out = _sel(cands, REQ_VIS, rt, strategy="first_only")
        # 存活者显式断言：软偏好把 c-b 排到截断窗内
        self.assertIsNotNone(out.chosen, out)
        self.assertEqual(out.chosen["id"], "c-b", out)
        self.assertEqual(out.compatible_count, 1, out)
        # vision=false：截断存活者恢复 c-a（机制不变）
        out = _sel(cands, REQ_OPEN, rt, strategy="first_only")
        self.assertEqual(out.chosen["id"], "c-a", out)

    # ---- V7：原因族不受软偏好影响（冷却/停用语义原样） ----
    def test_v7_reason_families_untouched(self):
        cands = [_cloud("c-a", 1, "m-a"), _cloud("c-b", 1, "m-b")]
        rt_cool = _rt(known_yes={"prov/m-a"},
                      cooling={"cloud:prov/c-b", "cloud:prov/c-b/m"})
        out = _sel(cands, REQ_VIS, rt_cool)
        reasons = {d.candidate_id: d.reason for d in out.decisions}
        self.assertEqual(reasons["c-b"], "cooldown", out)
        self.assertEqual([c["id"] for c in out.ordered], ["c-a"], out)
        rt_dis = _rt(known_yes={"prov/m-a"})
        for c in cands:
            if c["id"] == "c-b":
                c["enabled"] = False
        out = _sel(cands, REQ_VIS, rt_dis)
        reasons = {d.candidate_id: d.reason for d in out.decisions}
        self.assertEqual(reasons["c-b"], "candidate_disabled", out)

    # ---- V8：同能力按 id 稳定序+缺失视为未知（双键一致由填充测钉） ----
    def test_v8_dual_yes_keeps_id_order_missing_caps_stay_unknown(self):
        cands = [_cloud("c-a", 1, "m-a"), _cloud("c-b", 1, "m-b")]
        rt = _rt(known_yes={"prov/m-a", "prov/m-b"})
        out = _sel(cands, REQ_VIS, rt)
        self.assertEqual([c["id"] for c in out.ordered], ["c-a", "c-b"], out)
        rt_none = _rt()  # caps 缺失=未知：不重排
        out = _sel(cands, REQ_VIS, rt_none)
        self.assertEqual([c["id"] for c in out.ordered], ["c-a", "c-b"], out)


class VisionKnownYesPopulationTest(unittest.TestCase):
    """build_runtime_view 填充 vision_known_yes：与 known_no 双键同构
    （spec 键+spec.model_id）；caps 缺失/非布尔不入集。"""

    def setUp(self):
        import tempfile
        from pathlib import Path
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def _seed(self, model_specs):
        cloud_mod.write_cloud(self.root, {
            "providers": {
                "prov-v": {"enabled": True,
                           "openai_base": "https://host.example/v",
                           "anthropic_base": None,
                           "enabled_models": ["m-a", "m-b"],
                           "model_specs": model_specs,
                           "aliases": {}}},
            "retired_aliases": {}}, 0)

    def test_yes_set_dual_key_and_missing(self):
        self._seed({"m-a": {"supports_vision": True,
                            "model_id": "canon-a"},
                    "m-b": {"supports_vision": True}})
        view = pools_mod.build_runtime_view(self.root)
        yes = view.vision_known_yes
        self.assertEqual(yes, {"prov-v/m-a", "prov-v/canon-a",
                               "prov-v/m-b"}, yes)

    def test_missing_or_false_caps_not_in_yes(self):
        self._seed({"m-a": {"supports_vision": False},
                    "m-b": {}})
        view = pools_mod.build_runtime_view(self.root)
        self.assertNotIn("prov-v/m-a", view.vision_known_yes)
        self.assertNotIn("prov-v/m-b", view.vision_known_yes)
        self.assertIn("prov-v/m-a", view.vision_known_no)


if __name__ == "__main__":
    unittest.main()
