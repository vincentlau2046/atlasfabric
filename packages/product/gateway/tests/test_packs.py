# 能力包域测试（0.1.5 P3 Step 1）：目录/manifest 严格解析/状态机/策略/准入/spec 生成。
import tempfile
import unittest
from pathlib import Path

from atlasfabric_gateway import packs
from atlasfabric_gateway.packs import ManifestError

VALID_MANIFEST = {
    "pack_id": "llm.stub-echo",
    "pack_version": "1.0.0",
    "capability": "llm",
    "model": {"id": "stub-pack-model", "parameter_count_b": 1},
    "runtime": {"engine": "generic",
                "launch_argv": ["{python}", "-m", "x", "--port", "{port}"]},
    "resources": {"gpu_role": "none", "disk_mb": 10},
    "lifecycle": {"mode": "on_demand"},
}


class CatalogTest(unittest.TestCase):
    def test_bundled_catalog_loads_and_validates(self):
        packs_list = packs.load_catalog()
        self.assertEqual(len(packs_list), 1)
        entry = packs_list[0]
        self.assertEqual(entry["pack_id"], "llm.stub-echo")
        self.assertIs(entry["builtin"], True)
        self.assertEqual(entry["manifest"]["model"]["id"], "stub-pack-model")


class ManifestTest(unittest.TestCase):
    def test_valid_passes(self):
        self.assertIsNone(packs.validate_manifest(VALID_MANIFEST) or None)

    def test_unknown_top_level_key_rejected(self):
        bad = dict(VALID_MANIFEST, artifacts=[{"id": "x"}])
        with self.assertRaises(ManifestError):
            packs.validate_manifest(bad)

    def test_unknown_nested_keys_rejected(self):
        for where, patch in (
            ("model", {"model": {"id": "m", "parameter_count_b": 1, "extra": 1}}),
            ("runtime", {"runtime": {"engine": "generic", "launch_argv": ["a"], "extra": 1}}),
            ("resources", {"resources": {"gpu_role": "none", "disk_mb": 1, "extra": 1}}),
            ("lifecycle", {"lifecycle": {"mode": "on_demand", "extra": 1}}),
        ):
            with self.assertRaises(ManifestError):
                packs.validate_manifest(dict(VALID_MANIFEST, **patch))

    def test_pack_id_constraints(self):
        with self.assertRaises(ManifestError):
            packs.validate_manifest(dict(VALID_MANIFEST, pack_id="no-dot"))
        with self.assertRaises(ManifestError):
            packs.validate_manifest(dict(VALID_MANIFEST, pack_id="bogus.x"))

    def test_capability_prefix_mismatch(self):
        with self.assertRaises(ManifestError):
            packs.validate_manifest(dict(VALID_MANIFEST, pack_id="tts.stub-echo"))

    def test_resource_and_lifecycle_constraints(self):
        with self.assertRaises(ManifestError):
            packs.validate_manifest(dict(VALID_MANIFEST,
                                         resources={"gpu_role": "bogus", "disk_mb": 1}))
        with self.assertRaises(ManifestError):
            packs.validate_manifest(dict(VALID_MANIFEST,
                                         resources={"gpu_role": "none", "disk_mb": True}))
        with self.assertRaises(ManifestError):
            packs.validate_manifest(dict(VALID_MANIFEST,
                                         lifecycle={"mode": "resident"}))

    def test_parameter_count_positive(self):
        with self.assertRaises(ManifestError):
            packs.validate_manifest(dict(VALID_MANIFEST,
                                         model={"id": "m", "parameter_count_b": 0}))

    def test_peak_memory_mb_optional_positive_int(self):
        # A-B10（D4-5）：内存门的事实来源——resources.peak_memory_mb（可选，
        # 出现时必须正整数）。缺省 = 缺事实（admit 降级放行 + 告警，不静默）。
        ok = dict(VALID_MANIFEST,
                  resources={"gpu_role": "none", "disk_mb": 10, "peak_memory_mb": 8192})
        packs.validate_manifest(ok)
        for bad in (0, -5, True, "8192", 1.5):
            with self.assertRaises(ManifestError):
                packs.validate_manifest(dict(
                    VALID_MANIFEST,
                    resources={"gpu_role": "none", "disk_mb": 10, "peak_memory_mb": bad}))


class StateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        from atlasfabric_gateway import config
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_default_and_roundtrip(self):
        self.assertEqual(packs.read_state(self.root), {"packs": {}})
        packs.write_state(self.root, {"llm.stub-echo": {"status": "installed", "stage": "installed"}})
        self.assertEqual(packs.read_state(self.root)["packs"]["llm.stub-echo"]["status"], "installed")

    def test_active_record_excludes_removed(self):
        packs.write_state(self.root, {"llm.stub-echo": {"status": "installed"}})
        self.assertIsNotNone(packs.active_record(self.root, "llm.stub-echo"))
        packs.write_state(self.root, {"llm.stub-echo": {"status": "removed"}})
        self.assertIsNone(packs.active_record(self.root, "llm.stub-echo"))
        self.assertIsNone(packs.active_record(self.root, "nope"))


class PolicyTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        from atlasfabric_gateway import config
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_default_and_roundtrip(self):
        self.assertEqual(packs.read_policy(self.root), packs.POLICY_DEFAULT)
        packs.write_policy(self.root, {"max_model_parameters_b": 4096,
                                       "system_reserved_memory_mb": 2048})
        self.assertEqual(packs.read_policy(self.root)["max_model_parameters_b"], 4096)

    def test_default_aligned_baseline(self):
        # A-B10（D4-5）：默认对齐 IF packs/policy.py——4B / 8192MiB；
        # 旧默认 65536B 在区间内不可达，参数门形同虚设。4B 必须可写（可达）。
        self.assertEqual(packs.POLICY_DEFAULT,
                         {"max_model_parameters_b": 4, "system_reserved_memory_mb": 8192})
        packs.write_policy(self.root, {"max_model_parameters_b": 4,
                                       "system_reserved_memory_mb": 8192})
        self.assertEqual(packs.read_policy(self.root)["max_model_parameters_b"], 4)
        packs.write_policy(self.root, {"max_model_parameters_b": 1,
                                       "system_reserved_memory_mb": 1})
        self.assertEqual(packs.read_policy(self.root),
                         {"max_model_parameters_b": 1, "system_reserved_memory_mb": 1})

    def test_range_enforced(self):
        for bad in ({"max_model_parameters_b": 0, "system_reserved_memory_mb": 8192},
                    {"max_model_parameters_b": 65537, "system_reserved_memory_mb": 8192},
                    {"max_model_parameters_b": 4096, "system_reserved_memory_mb": True}):
            with self.assertRaises(ValueError):
                packs.write_policy(self.root, bad)


def _cap_manifest(cap: str) -> dict:
    """脱敏的非 llm 能力型 manifest（fixture 不含真实模型名/provider 组合）。"""
    return {
        "pack_id": f"{cap}.demo-pack",
        "pack_version": "1.0.0",
        "capability": cap,
        "model": {"id": f"{cap}-demo-model", "parameter_count_b": 1},
        "runtime": {"engine": "generic",
                    "launch_argv": ["{python}", "-m", "x", "--port", "{port}"]},
        "resources": {"gpu_role": "none", "disk_mb": 10},
        "lifecycle": {"mode": "on_demand"},
    }


class AdmitGateTest(unittest.TestCase):
    """A-B10（D4-5）：参数门分能力型 + 内存门实际参与判定。

    admit 契约（块6 T9 重构）：返回 {"allowed", "decision", "warnings"}——
    decision 为拒绝载荷（{"dimension","reason","message"}），warnings 为
    降级放行的 fail-visible 告警（同形；调用方负责发诊断事件）。
    """

    TIGHT = {"max_model_parameters_b": 4, "system_reserved_memory_mb": 8192}

    def test_pass_allowed_with_declared_peak(self):
        m = dict(VALID_MANIFEST,
                 resources={"gpu_role": "none", "disk_mb": 10, "peak_memory_mb": 8192})
        out = packs.admit(m, self.TIGHT, disk_free_mb=100000)
        self.assertTrue(out["allowed"])
        self.assertIsNone(out["decision"])
        self.assertEqual(out["warnings"], [])

    def test_param_gate_llm_over_limit_rejected(self):
        m = dict(VALID_MANIFEST, model={"id": "m", "parameter_count_b": 5})
        out = packs.admit(m, self.TIGHT, disk_free_mb=100000)
        self.assertFalse(out["allowed"])
        self.assertEqual(out["decision"]["dimension"], "resources")
        self.assertEqual(out["decision"]["reason"], "model_too_large")

    def test_param_gate_applies_to_vl(self):
        m = _cap_manifest("vl")
        m["model"]["parameter_count_b"] = 5
        out = packs.admit(m, self.TIGHT, disk_free_mb=100000)
        self.assertFalse(out["allowed"])
        self.assertEqual(out["decision"]["reason"], "model_too_large")

    def test_param_gate_skips_non_conversational(self):
        # IF packs/policy.check_param_gate：参数量门禁仅 llm/vl；
        # ASR/TTS/Embedding/Rerank/OCR 按内存门，不设参数门槛。
        for cap in ("embedding", "rerank", "asr", "tts", "ocr"):
            m = _cap_manifest(cap)
            m["model"]["parameter_count_b"] = 99999
            m["resources"] = {"gpu_role": "none", "disk_mb": 10,
                              "peak_memory_mb": 100}
            out = packs.admit(m, self.TIGHT, disk_free_mb=100000)
            self.assertTrue(out["allowed"], f"capability={cap} 不应受参数门")
            self.assertIsNone(out["decision"])

    def test_memory_gate_over_reserved_rejected(self):
        # system_reserved_memory_mb 实际参与判定（D4-5：旧实现读而不用于判定）
        for cap in ("llm", "embedding"):  # 内存门全能力型（IF policy.py 规则）
            m = _cap_manifest(cap) if cap != "llm" else dict(VALID_MANIFEST)
            m["resources"] = {"gpu_role": "none", "disk_mb": 10,
                              "peak_memory_mb": 8193}
            out = packs.admit(m, self.TIGHT, disk_free_mb=100000)
            self.assertFalse(out["allowed"], f"capability={cap}")
            self.assertEqual(out["decision"]["dimension"], "resources")
            self.assertEqual(out["decision"]["reason"], "insufficient_memory")

    def test_memory_gate_boundary_equal_passes(self):
        m = dict(VALID_MANIFEST,
                 resources={"gpu_role": "none", "disk_mb": 10, "peak_memory_mb": 8192})
        out = packs.admit(m, self.TIGHT, disk_free_mb=100000)
        self.assertTrue(out["allowed"])

    def test_memory_gate_missing_peak_degrades_fail_visible(self):
        # B5-14 处置（与 IF resource_unknown 拒绝的基线差异）：AF 无遥测管道，
        # 缺事实不静默——降级放行 + resource_unknown 告警（回执在案）。
        out = packs.admit(VALID_MANIFEST, self.TIGHT, disk_free_mb=100000)
        self.assertTrue(out["allowed"])
        self.assertEqual([(w["dimension"], w["reason"]) for w in out["warnings"]],
                         [("resources", "resource_unknown")])

    def test_insufficient_disk(self):
        out = packs.admit(VALID_MANIFEST, self.TIGHT, disk_free_mb=1)
        self.assertFalse(out["allowed"])
        self.assertEqual(out["decision"]["reason"], "insufficient_disk")


class BuildSpecTest(unittest.TestCase):
    def test_spec_shape(self):
        spec = packs.build_engine_spec(VALID_MANIFEST, engine_id="llm.stub-echo",
                                       port=9100, argv=["py", "-m", "x", "--port", "9100"])
        self.assertEqual(spec, {"type": "generic", "models": ["stub-pack-model"],
                                "port": 9100, "gpu_role": "none",
                                "launch": {"argv": ["py", "-m", "x", "--port", "9100"]},
                                "ready_timeout": 10})


if __name__ == "__main__":
    unittest.main()
