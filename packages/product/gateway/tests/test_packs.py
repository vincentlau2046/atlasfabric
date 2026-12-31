# 能力包域测试（0.1.5 P3 Step 1）：目录/manifest 严格解析/状态机/策略/准入/spec 生成。
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import device as device_mod
from atlasfabric_gateway import packs
from atlasfabric_gateway.packs import ManifestError

VALID_MANIFEST = {
    "pack_id": "llm.stub-echo",
    "pack_version": "1.0.0",
    "capability": "llm",
    "model": {"id": "stub-pack-model", "parameter_count_b": 1},
    "runtime": {"engine": "generic",
                "launch_argv": ["{python}", "-m", "x", "--port", "{port}"]},
    "resources": {"gpu_role": "none", "disk_mb": 10, "peak_memory_mb": 256},
    "lifecycle": {"mode": "on_demand"},
}


class CatalogTest(unittest.TestCase):
    def test_bundled_catalog_loads_and_validates(self):
        packs_list = packs.load_catalog()
        # 块9 O3 S5：容器形态条目入列（stub-docker/ninfer/darwin-stub）——
        # 按 pack_id 查断言（条目数随块演进而增）
        entry = next(e for e in packs_list if e["pack_id"] == "llm.stub-echo")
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

    def test_peak_memory_mb_required_positive_int(self):
        # 评审处置 R-T9-4（D4-5 收口）：内存门事实来源必填——peak_memory_mb
        # 缺失/不可信在 manifest 校验即拒绝（IF schema 同为必填语义）。
        packs.validate_manifest(dict(
            VALID_MANIFEST,
            resources={"gpu_role": "none", "disk_mb": 10, "peak_memory_mb": 8192}))
        for bad in (0, -5, True, "8192", 1.5):
            with self.assertRaises(ManifestError):
                packs.validate_manifest(dict(
                    VALID_MANIFEST,
                    resources={"gpu_role": "none", "disk_mb": 10, "peak_memory_mb": bad}))
        with self.assertRaises(ManifestError):  # 缺失 = 拒绝（fail-closed）
            packs.validate_manifest(dict(VALID_MANIFEST,
                                         resources={"gpu_role": "none", "disk_mb": 10}))

    def test_platforms_declaration_valid(self):
        # A-B9（D4-4）：manifest 顶层可选 platforms 声明（IF schema 同位），
        # 键严格白名单（IF packs/schema.PLATFORM_KEYS 同词汇）、无重复。
        packs.validate_manifest(dict(VALID_MANIFEST, platforms=["darwin-arm"]))
        packs.validate_manifest(dict(VALID_MANIFEST,
                                     platforms=["darwin-arm", "linux-nvidia"]))

    def test_platforms_declaration_invalid_rejected(self):
        bads = ([],                      # 空数组
                "linux-nvidia",          # 非数组
                ["dup", "dup"],          # 重复
                ["linux-gpu"],           # 白名单外键
                ["darwin-arm", 42],      # 非字符串成员
                ["any"])                 # 禁通配键（spec §3 同规）
        for bad in bads:
            with self.assertRaises(ManifestError, msg=repr(bad)):
                packs.validate_manifest(dict(VALID_MANIFEST, platforms=bad))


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
        "resources": {"gpu_role": "none", "disk_mb": 10, "peak_memory_mb": 256},
        "lifecycle": {"mode": "on_demand"},
    }


class AdmitGateTest(unittest.TestCase):
    """A-B10（D4-5）：参数门分能力型 + 内存门实际参与判定。

    admit 契约（块6 T9 重构）：返回 {"allowed", "decision", "warnings"}——
    decision 为拒绝载荷（{"dimension","reason","message"}），warnings 为
    降级放行的 fail-visible 告警（同形；调用方负责发诊断事件）。
    """

    TIGHT = {"max_model_parameters_b": 4, "system_reserved_memory_mb": 8192}

    def test_pass_allowed_resources_clean(self):
        # 资源三维全过（预算注入 16384 → available 8192 ≥ peak 256）；
        # 平台未声明 → 仅该降级告警（A-B9 处置）
        out = packs.admit(VALID_MANIFEST, self.TIGHT, disk_free_mb=100000,
                          total_memory_mb=16384)
        self.assertTrue(out["allowed"])
        self.assertIsNone(out["decision"])
        self.assertEqual([(w["dimension"], w["reason"]) for w in out["warnings"]],
                         [("platform", "platform_undeclared")])

    def test_param_gate_llm_over_limit_rejected(self):
        m = dict(VALID_MANIFEST, model={"id": "m", "parameter_count_b": 5})
        out = packs.admit(m, self.TIGHT, disk_free_mb=100000, total_memory_mb=16384)
        self.assertFalse(out["allowed"])
        self.assertEqual(out["decision"]["dimension"], "resources")
        self.assertEqual(out["decision"]["reason"], "model_too_large")

    def test_param_gate_applies_to_vl(self):
        m = _cap_manifest("vl")
        m["model"]["parameter_count_b"] = 5
        out = packs.admit(m, self.TIGHT, disk_free_mb=100000, total_memory_mb=16384)
        self.assertFalse(out["allowed"])
        self.assertEqual(out["decision"]["reason"], "model_too_large")

    def test_param_gate_skips_non_conversational(self):
        # IF packs/policy.check_param_gate：参数量门禁仅 llm/vl；
        # ASR/TTS/Embedding/Rerank/OCR 按内存门，不设参数门槛。
        for cap in ("embedding", "rerank", "asr", "tts", "ocr"):
            m = _cap_manifest(cap)
            m["model"]["parameter_count_b"] = 99999
            out = packs.admit(m, self.TIGHT, disk_free_mb=100000, total_memory_mb=16384)
            self.assertTrue(out["allowed"], f"capability={cap} 不应受参数门")
            self.assertIsNone(out["decision"])

    def test_memory_gate_over_available_rejected(self):
        # 评审处置 R-T9-4：判定语义 = 峰值对照物理可用预算
        # available = max(0, total − system_reserved_memory_mb)（不再是
        # peak 对照 reserved 直比）；内存门全能力型（IF policy.py 规则）。
        for cap in ("llm", "embedding"):
            m = _cap_manifest(cap) if cap != "llm" else dict(VALID_MANIFEST)
            m["resources"] = {"gpu_role": "none", "disk_mb": 10,
                              "peak_memory_mb": 8193}
            out = packs.admit(m, self.TIGHT, disk_free_mb=100000, total_memory_mb=16384)
            self.assertFalse(out["allowed"], f"capability={cap}")
            self.assertEqual(out["decision"]["dimension"], "resources")
            self.assertEqual(out["decision"]["reason"], "insufficient_memory")

    def test_memory_gate_boundary_equal_passes(self):
        # peak == available（8192 = 16384 − 8192）→ 通过
        m = dict(VALID_MANIFEST,
                 resources={"gpu_role": "none", "disk_mb": 10, "peak_memory_mb": 8192})
        out = packs.admit(m, self.TIGHT, disk_free_mb=100000, total_memory_mb=16384)
        self.assertTrue(out["allowed"])

    def test_memory_gate_total_below_reserved(self):
        # 物理总内存低于保留 → available = max(0, ·) = 0 → 任何正峰值拒
        m = dict(VALID_MANIFEST,
                 resources={"gpu_role": "none", "disk_mb": 10, "peak_memory_mb": 1})
        out = packs.admit(m, self.TIGHT, disk_free_mb=100000, total_memory_mb=4096)
        self.assertFalse(out["allowed"])
        self.assertEqual(out["decision"]["reason"], "insufficient_memory")

    def test_memory_gate_total_equal_reserved(self):
        # total == reserved → available 0 → 拒
        out = packs.admit(VALID_MANIFEST, self.TIGHT, disk_free_mb=100000,
                          total_memory_mb=8192)
        self.assertFalse(out["allowed"])
        self.assertEqual(out["decision"]["reason"], "insufficient_memory")

    def test_memory_gate_total_far_above_reserved_passes(self):
        out = packs.admit(VALID_MANIFEST, self.TIGHT, disk_free_mb=100000,
                          total_memory_mb=65536)
        self.assertTrue(out["allowed"])

    def test_memory_gate_missing_peak_fail_closed(self):
        # 评审处置 R-T9-4（改判 fail-closed，撤回「降级放行」）：peak 缺失
        # → resource_unknown 拒绝，不放行、不启 worker（IF 基线同语义）。
        m = dict(VALID_MANIFEST, resources={"gpu_role": "none", "disk_mb": 10})
        out = packs.admit(m, self.TIGHT, disk_free_mb=100000, total_memory_mb=16384)
        self.assertFalse(out["allowed"])
        self.assertEqual(out["decision"]["dimension"], "resources")
        self.assertEqual(out["decision"]["reason"], "resource_unknown")

    def test_memory_gate_probe_failure_fail_closed(self):
        # 物理内存探测失败（None）→ resource_unknown 拒绝（fail-closed 不猜）
        with mock.patch.object(packs, "detect_total_memory_mb", return_value=None):
            out = packs.admit(VALID_MANIFEST, self.TIGHT, disk_free_mb=100000)
        self.assertFalse(out["allowed"])
        self.assertEqual(out["decision"]["reason"], "resource_unknown")

    def test_insufficient_disk(self):
        out = packs.admit(VALID_MANIFEST, self.TIGHT, disk_free_mb=1,
                          total_memory_mb=16384)
        self.assertFalse(out["allowed"])
        self.assertEqual(out["decision"]["reason"], "insufficient_disk")


class AdmitPlatformTest(unittest.TestCase):
    """A-B9（D4-4）：平台维判定。

    三态（IF packs/admission._platform_dim 同构）：compatible /
    incompatible（platform∉声明）/ unknown（本机平台键不在可声明词汇内）。
    AF 处置（在案 B5-14，与 IF「缺事实=unknown 不放行」的基线差异）：
    无 platforms 声明 → 按全平台兼容降级放行 + platform_undeclared 告警
    （fail-visible）——否则 builtin stub 条目装不上。
    """

    POLICY = {"max_model_parameters_b": 4, "system_reserved_memory_mb": 8192}

    def test_declared_compatible_no_warning(self):
        # 全事实齐备（platforms + peak_memory_mb 均声明、预算注入）→ 零降级零告警
        m = dict(VALID_MANIFEST, platforms=["darwin-arm", "linux-nvidia"],
                 resources={"gpu_role": "none", "disk_mb": 10,
                            "peak_memory_mb": 8192})
        out = packs.admit(m, self.POLICY, disk_free_mb=100000, platform="darwin-arm",
                          total_memory_mb=16384)
        self.assertTrue(out["allowed"])
        self.assertIsNone(out["decision"])
        self.assertEqual(out["warnings"], [])

    def test_declared_mismatch_rejected(self):
        m = dict(VALID_MANIFEST, platforms=["linux-nvidia"])
        out = packs.admit(m, self.POLICY, disk_free_mb=100000, platform="darwin-arm")
        self.assertFalse(out["allowed"])
        self.assertEqual(out["decision"]["dimension"], "platform")
        self.assertEqual(out["decision"]["reason"], "platform_mismatch")

    def test_declared_unknown_host_unverified(self):
        # 本机平台键不在可声明词汇内（Windows / 探测失败）：有声明无法核验 →
        # unknown/platform_unverified 拒绝（IF「缺事实不放行」在声明场景保留）
        m = dict(VALID_MANIFEST, platforms=["linux-nvidia"])
        out = packs.admit(m, self.POLICY, disk_free_mb=100000, platform="unknown")
        self.assertFalse(out["allowed"])
        self.assertEqual(out["decision"]["reason"], "platform_unverified")

    def test_undeclared_degrades_with_warning(self):
        out = packs.admit(VALID_MANIFEST, self.POLICY, disk_free_mb=100000,
                          platform="darwin-arm", total_memory_mb=16384)
        self.assertTrue(out["allowed"])
        self.assertIn(("platform", "platform_undeclared"),
                      [(w["dimension"], w["reason"]) for w in out["warnings"]])

    def test_undeclared_unknown_host_still_allowed(self):
        # 本机键不可核验也不吞告警：降级放行 + platform_undeclared 仍发
        out = packs.admit(VALID_MANIFEST, self.POLICY, disk_free_mb=100000,
                          platform="unknown", total_memory_mb=16384)
        self.assertTrue(out["allowed"])
        self.assertIn(("platform", "platform_undeclared"),
                      [(w["dimension"], w["reason"]) for w in out["warnings"]])

    def test_platform_priority_over_param_gate(self):
        # IF 判定优先级 平台 > 资源：平台拒绝时 decision 是平台维
        m = dict(VALID_MANIFEST, platforms=["linux-nvidia"],
                 model={"id": "m", "parameter_count_b": 999})
        out = packs.admit(m, self.POLICY, disk_free_mb=100000, platform="darwin-arm")
        self.assertFalse(out["allowed"])
        self.assertEqual(out["decision"]["reason"], "platform_mismatch")


class DetectPlatformTest(unittest.TestCase):
    """A-B9：本机平台键探测（IF platform.pack_probe.platform_key 同构）。

    事实不足（未知 OS/架构/探测失败）一律 "unknown"——保守不猜。
    """

    def test_darwin_arm(self):
        self.assertEqual(packs.detect_platform(os_name="darwin", arch="arm64"),
                         "darwin-arm")
        self.assertEqual(packs.detect_platform(os_name="darwin", arch="aarch64"),
                         "darwin-arm")

    def test_darwin_intel_unknown(self):
        # darwin-x86 不在可声明词汇内 → unknown（IF 同判：事实不足非不兼容）
        self.assertEqual(packs.detect_platform(os_name="darwin", arch="x86_64"),
                         "unknown")

    def test_linux_nvidia_split(self):
        self.assertEqual(packs.detect_platform(os_name="linux", arch="x86_64",
                                               nvidia_state="nvidia"), "linux-nvidia")
        self.assertEqual(packs.detect_platform(os_name="linux", arch="x86_64",
                                               nvidia_state="none"), "linux-cpu")
        # 探测失败（unknown）≠ 驱动不存在（none）：保守 unknown
        self.assertEqual(packs.detect_platform(os_name="linux", arch="x86_64",
                                               nvidia_state="unknown"), "unknown")

    def test_windows_and_other_unknown(self):
        self.assertEqual(packs.detect_platform(os_name="windows", arch="amd64"),
                         "unknown")
        self.assertEqual(packs.detect_platform(os_name="freebsd", arch="amd64"),
                         "unknown")

    def test_missing_binary_is_none_not_unknown(self):
        """分列票①+F4 语义警示：工具缺失→"none"（基线语义恢复——塌缩成
        unknown 曾使 linux-cpu 包 409；包选择信号，非硬件缺席证明）。"""
        from unittest.mock import patch as _patch
        with _patch("atlasfabric_gateway.device.host_facts",
                    return_value={"profile": {"source": "nvidia-smi",
                                              "state": "unknown"},
                                  "gpu_present": False,
                                  "gpu_signal": "no_tool",
                                  "gpu_reason": "nvidia-smi 缺失"}):
            self.assertEqual(packs._nvidia_state(), "none")

    def test_empty_overview_maps_to_none(self):
        """汇总票①：成功空清单（none 信号）→ CPU 包兼容（同 no_tool）。"""
        from unittest.mock import patch as _patch
        with _patch("atlasfabric_gateway.device.host_facts",
                    return_value={"profile": {"source": "nvidia-smi",
                                              "state": "ok", "gpus": [],
                                              "external_hint": False},
                                  "gpu_present": False,
                                  "gpu_signal": "none",
                                  "gpu_reason": "概览成功空清单"}):
            self.assertEqual(packs._nvidia_state(), "none")

    def test_detect_platform_to_admit_cpu_pack_chain(self):
        """汇总票①真实调用链对照（F4 审计修订：只换底层 runner，保留
        host_facts/_nvidia_state/detect_platform/admit 实码）——三类对照
        （成功空清单/工具缺失/探测失败）经实际采集至准入全链 + 探测次数
        （每场景 nvidia-smi 恰一次：空清单短路 holders）。
        Mac 增量票 8177504733：Linux 平台选择固定**覆盖整条链**（链中
        _nvidia_state/detect_platform 内部裸调 host_facts()，device.py:247
        读 sys.platform、machine 经 platform.machine()——不固定则 darwin
        端中段得 unknown 而非 none；darwin 模拟复跑入台账）。"""
        from unittest.mock import patch as _patch
        manifest = {"capability": "llm", "platforms": ["linux-cpu"],
                    "resources": {"peak_memory_mb": 1024},
                    "model": {"parameter_count_b": 1}}
        policy = {"max_model_parameters_b": 32,
                  "system_reserved_memory_mb": 8192}

        def scenario_runner(overview_rc, overview_out, missing=False):
            calls = {"nvidia": 0}

            def run(argv, capture_output=True, text=True, timeout=None):
                if argv and argv[0] == "nvidia-smi":
                    calls["nvidia"] += 1
                    if missing:
                        raise FileNotFoundError("nvidia-smi")
                    class _R:
                        returncode = overview_rc
                        stdout = overview_out
                    return _R()
                class _R:
                    returncode = 1
                    stdout = ""
                return _R()
            return run, calls

        def chain(overview_rc, overview_out, missing=False):
            run, calls = scenario_runner(overview_rc, overview_out, missing)
            with _patch("atlasfabric_gateway.device.subprocess.run", run), \
                    _patch("sys.platform", "linux"), \
                    _patch("platform.system", return_value="Linux"), \
                    _patch("platform.machine", return_value="x86_64"):
                facts = device_mod.host_facts(platform="linux",
                                              machine="x86_64")
                state = packs._nvidia_state()
                plat = packs.detect_platform(os_name="linux", arch="x86_64")
            verdict = packs.admit(manifest, policy, disk_free_mb=10 ** 6,
                                  platform=plat, total_memory_mb=16384)
            return facts, state, plat, verdict, calls["nvidia"]

        # 类一：成功空清单 → none → linux-cpu → CPU 包放行；探测恰 1 次
        facts, state, plat, verdict, n = chain(0, "")
        self.assertEqual(facts["gpu_signal"], "none")
        self.assertEqual(state, "none")
        self.assertEqual(plat, "linux-cpu")
        self.assertTrue(verdict["allowed"], verdict)
        # 探测次数口径：链上 host_facts 被独立调用 3 次（本测一次+
        # _nvidia_state 一次+detect_platform 一次），每次恰 1 探测——
        # 4 即二次探测回归；空清单短路 holders 由单探测不变量覆盖
        self.assertEqual(n, 3)
        # 类二：工具缺失 → no_tool → none → linux-cpu → 放行；恰 1 次
        facts, state, plat, verdict, n = chain(0, "", missing=True)
        self.assertEqual(facts["gpu_signal"], "no_tool")
        self.assertEqual(state, "none")
        self.assertEqual(plat, "linux-cpu")
        self.assertTrue(verdict["allowed"], verdict)
        self.assertEqual(n, 3)   # 同口径：3 次 host_facts × 1 探测
        # 类三：探测失败（非零）→ unknown → 平台事实不足 → 拒绝；恰 1 次
        facts, state, plat, verdict, n = chain(1, "GPU 0: x\n")
        self.assertEqual(facts["gpu_signal"], "unknown")
        self.assertEqual(state, "unknown")
        self.assertEqual(plat, "unknown")
        self.assertFalse(verdict["allowed"])
        self.assertEqual(verdict["decision"]["reason"], "platform_unverified")
        self.assertEqual(n, 3)

    def test_detect_platform_cpu_only_allowed_when_binary_missing(self):
        """CPU-only 放行负例：缺二进制宿主 detect_platform=linux-cpu
        （非 unknown——unknown 才 409 platform_unverified）。"""
        from unittest.mock import patch as _patch
        with _patch("atlasfabric_gateway.packs._nvidia_state",
                    return_value="none"):
            self.assertEqual(
                packs.detect_platform(os_name="linux", arch="x86_64"),
                "linux-cpu")
        with _patch("atlasfabric_gateway.packs._nvidia_state",
                    return_value="unknown"):
            self.assertEqual(
                packs.detect_platform(os_name="linux", arch="x86_64"),
                "unknown")

    def test_nvidia_state_probe_fail_is_unknown_not_none(self):
        # K02 单源迁移：探测失败经 host_facts 画像降级 → unknown（非 none）
        from unittest.mock import patch as _patch
        with _patch("atlasfabric_gateway.device.host_facts",
                    return_value={"profile": {"source": "nvidia-smi",
                                              "state": "unknown"},
                                  "gpu_present": False,
                                  "gpu_reason": "画像不可用"}):
            self.assertEqual(packs._nvidia_state(), "unknown")
        # 有界探测纪律（IF pack_probe）：失败=unknown 绝不抛绝不猜 none；
        # runner 级异常由 host_facts 画像契约吸收（device.py 红线：不外抛）。


class DetectMemoryTest(unittest.TestCase):
    """评审处置 R-T9-4：物理总内存有界探测——失败=None（事实不足），
    上游 admit 接 fail-closed（resource_unknown 拒绝），绝不猜。"""

    def test_darwin_sysctl_path(self):
        class R:
            returncode = 0
            stdout = "17179869184\n"  # 16 GiB
        self.assertEqual(packs.detect_total_memory_mb(os_name="darwin",
                                                      sysctl_run=lambda *a, **k: R()),
                         16384)

    def test_darwin_sysctl_failure_none(self):
        class R:
            returncode = 1
            stdout = ""
        self.assertIsNone(packs.detect_total_memory_mb(
            os_name="darwin", sysctl_run=lambda *a, **k: R()))
        self.assertIsNone(packs.detect_total_memory_mb(
            os_name="darwin", sysctl_run=self._boom))

    def test_linux_sysconf_failure_none(self):
        # 探测失败 = 事实不足 → None（绝不抛、绝不猜）
        with mock.patch("os.sysconf", side_effect=OSError("no proc")):
            self.assertIsNone(packs.detect_total_memory_mb(os_name="linux"))

    def test_real_probe_sane_or_unknown(self):
        # 真实探测可移植断言：成功则为正整数 MiB，失败为 None（两态皆合法）
        value = packs.detect_total_memory_mb()
        self.assertTrue(value is None or (isinstance(value, int) and value > 0))

    @staticmethod
    def _boom(*_a, **_k):
        raise RuntimeError("hung")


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
