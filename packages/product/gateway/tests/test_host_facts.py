# 本地推理 P1（0.1.70）RED-2：宿主事实统一投影（plan §3 P1 首句「汇聚
# device.py 的宿主事实，部署建议、安装预检与工作台使用同一投影，保留旧 API
# 字段」+ acceptance K02「同投影/理由的契约断言」）。
# K02 单源：deploy_options 默认路径一次 host_facts() 取全（画像查询即探测，
# 独立 nvidia-smi -L 退场）；分类在原 Linux 采集点保存（wrapper 原位记录
# 概览结果），外层旧画像 state 语义保留；gpu_signal 四态
# present/none/no_tool/unknown——none 与 no_tool 是**包选择信号，不证明
# 物理无卡、不用于资源分配**（Task 3 硬约束：资源键只来自 ok 态实测 UUID）。
import json
import unittest
from unittest import mock

from atlasfabric_gateway import deploy_wizard
from atlasfabric_gateway import device as device_mod
from atlasfabric_gateway import packs as packs_mod


def _linux_gpu_runner(argv, capture_output=True, text=True, timeout=None):
    """合成 Linux NVIDIA 画像（test_device.py fixture 同形）。"""
    joined = " ".join(argv)
    if "--query-gpu" in joined:
        class _R:
            returncode = 0
            stdout = "NVIDIA Synthetic-Test-GPU, 100, 8192, 0\n"
        return _R()
    if "--query-compute-apps" in joined:
        class _R:
            returncode = 0
            stdout = ""
        return _R()
    class _R:
        returncode = 1
        stdout = ""
    return _R()


def _linux_broken_runner(argv, capture_output=True, text=True, timeout=None):
    """探测失败（非零退出）→ 画像降级 unknown（device.py 红线：不外抛）。"""
    class _R:
        returncode = 1
        stdout = ""
    return _R()


def _linux_broken_empty_ok_runner(argv, capture_output=True, text=True,
                                  timeout=None):
    """概览成功但空清单（rc=0、stdout 空）——确定性无卡事实源。"""
    class _R:
        returncode = 0
        stdout = ""
    return _R()


class HostFactsProjectionTest(unittest.TestCase):
    def test_shape_linux_gpu_present(self):
        facts = device_mod.host_facts(platform="linux", machine="x86_64",
                                      runner=_linux_gpu_runner)
        self.assertEqual(facts["profile"]["state"], "ok")
        self.assertTrue(facts["gpu_present"])
        self.assertEqual(facts["gpu_signal"], "present")
        self.assertIsInstance(facts["gpu_reason"], str)
        self.assertTrue(facts["gpu_reason"])

    def test_shape_linux_degraded(self):
        """无 GPU/探测失败：gpu_present=False、理由如实（state=unknown
        不伪装成在场或缺失的确定结论）。"""
        facts = device_mod.host_facts(platform="linux", machine="x86_64",
                                      runner=_linux_broken_runner)
        self.assertEqual(facts["profile"]["state"], "unknown")
        self.assertFalse(facts["gpu_present"])
        self.assertTrue(facts["gpu_reason"])

    def test_empty_overview_is_none_signal(self):
        """汇总票①+F4 追补：概览成功+空清单=确定性无卡（none）——分类留
        内部事实层，外层旧画像 state 语义保留（degraded）。"""
        facts = device_mod.host_facts(platform="linux", machine="x86_64",
                                      runner=_linux_broken_empty_ok_runner)
        self.assertEqual(facts["profile"]["state"], "unknown")  # 旧语义保留
        self.assertFalse(facts["gpu_present"])
        self.assertEqual(facts["gpu_signal"], "none")           # 内部事实层

    def test_cards_with_holders_failure_stays_present_not_no_tool(self):
        """F4 追补：有卡后 holders 查询失败——不得误分类 no_tool 放行 CPU
        （分类只看概览；外层 degraded 旧语义）。"""
        calls = {"holders": 0}

        def runner(argv, capture_output=True, text=True, timeout=None):
            joined = " ".join(argv)
            if "--query-gpu" in joined:
                class _R:
                    returncode = 0
                    stdout = "NVIDIA Synth, 1, 2, 0\n"
                return _R()
            if "--query-compute-apps" in joined:
                calls["holders"] += 1
                raise FileNotFoundError("holders 消失（合成）")
            class _R:
                returncode = 1
                stdout = ""
            return _R()

        facts = device_mod.host_facts(platform="linux", machine="x86_64",
                                      runner=runner)
        self.assertEqual(calls["holders"], 1)
        self.assertEqual(facts["gpu_signal"], "present")   # 不误判 no_tool
        self.assertEqual(facts["profile"]["state"], "unknown")  # 外层旧语义
        # 补充票③②：gpu_present 由最终 gpu_signal 派生——布尔一致
        #（degraded+概览 present 不得「有卡=无卡」）
        self.assertTrue(facts["gpu_present"],
                        "gpu_signal=present 而 gpu_present=False——布尔不一致")

    def test_linux_degraded_single_probe(self):
        """汇总票①：取消降级二次 -L——失败路径 runner 恰调用一次
        （分类在原采集点保存，非追加探测）。"""
        calls = {"n": 0}

        def counting(argv, capture_output=True, text=True, timeout=None):
            calls["n"] += 1
            return _linux_broken_runner(argv, capture_output=capture_output,
                                        text=text, timeout=timeout)

        device_mod.host_facts(platform="linux", machine="x86_64",
                              runner=counting)
        self.assertEqual(calls["n"], 1)

    def test_darwin_failure_zero_nvidia_calls_and_unknown(self):
        """汇总票①：Darwin 失败零 nvidia-smi 调用（no_tool 不适用——
        平台本无该工具），信号=unknown。"""
        calls = {"nvidia": 0}

        def darwin_runner(argv, capture_output=True, text=True, timeout=None):
            if argv and argv[0] == "nvidia-smi":
                calls["nvidia"] += 1
            raise RuntimeError("sysctl 失败（合成）")

        facts = device_mod.host_facts(platform="darwin", machine="arm64",
                                      runner=darwin_runner)
        self.assertEqual(calls["nvidia"], 0)
        self.assertEqual(facts["gpu_signal"], "unknown")

    def test_malformed_overview_is_unknown_not_present(self):
        """增量票 8176462286①：正向信号=概览 rc=0 且**解析成功的 GPU 记录
        数>0**（CSV 4 字段数值纪律）——畸形非空文本（"not csv"）0 记录 →
        unknown，不因原始行数误判 present，不恢复追加探测。"""
        def malformed(argv, capture_output=True, text=True, timeout=None):
            joined = " ".join(argv)
            if "--query-gpu" in joined:
                class _R:
                    returncode = 0
                    stdout = "not csv\n"
                return _R()
            class _R:
                returncode = 1
                stdout = ""
            return _R()

        facts = device_mod.host_facts(platform="linux", machine="x86_64",
                                      runner=malformed)
        self.assertEqual(facts["gpu_signal"], "unknown")
        self.assertFalse(facts["gpu_present"])

    def test_present_with_holders_failure_cross_consumers(self):
        """增量票②：在场与占用未知分离——有效概览+holders 失败：
        部署建议（deploy_options facts 注入）与包平台（_nvidia_state→
        detect_platform）各自按同一份已验证事实呈现（present 不因外层
        画像降级而翻转）。"""
        from unittest.mock import patch as _patch

        def runner(argv, capture_output=True, text=True, timeout=None):
            joined = " ".join(argv)
            if "--query-gpu" in joined:
                class _R:
                    returncode = 0
                    stdout = "NVIDIA Synth, 1, 2, 0\n"
                return _R()
            if "--query-compute-apps" in joined:
                raise FileNotFoundError("holders 消失（合成）")
            class _R:
                returncode = 1
                stdout = ""
            return _R()

        facts = device_mod.host_facts(platform="linux", machine="x86_64",
                                      runner=runner)
        self.assertEqual(facts["gpu_signal"], "present")
        # 消费端 A：部署建议（同一份事实）
        o = deploy_wizard.deploy_options({}, os_name="linux", arch="x86_64",
                                         facts=facts)
        self.assertTrue(o["platform"]["nvidia"])
        self.assertIn("检测到 NVIDIA GPU", o["platform_note"])
        # 消费端 B：包平台（同一份事实）
        with _patch("atlasfabric_gateway.device.host_facts",
                    return_value=facts):
            self.assertEqual(packs_mod._nvidia_state(), "nvidia")
            self.assertEqual(
                packs_mod.detect_platform(os_name="linux", arch="x86_64"),
                "linux-nvidia")

    def test_missing_binary_is_no_tool_not_unknown(self):
        """分列票 8175161257①+F4 语义警示：nvidia-smi 缺失（含 PATH 不含）
        → no_tool（按无工具链处理）——不得塌缩进 unknown；**不证明物理
        无卡**，仅作包选择信号（基线 none→linux-cpu 放行）。"""
        def no_binary(argv, capture_output=True, text=True, timeout=None):
            raise FileNotFoundError("nvidia-smi")
        facts = device_mod.host_facts(platform="linux", machine="x86_64",
                                      runner=no_binary)
        self.assertEqual(facts["profile"]["state"], "unknown")
        self.assertFalse(facts["gpu_present"])
        self.assertEqual(facts["gpu_signal"], "no_tool")
        self.assertIn("不证明物理无卡", facts["gpu_reason"])

    def test_probe_failure_stays_unknown(self):
        """分列票①：探测失败（非缺失）→ unknown——unknown 仅留探测失败。"""
        facts = device_mod.host_facts(platform="linux", machine="x86_64",
                                      runner=_linux_broken_runner)
        self.assertEqual(facts["gpu_signal"], "unknown")

    def test_present_signal_on_gpu_host(self):
        facts = device_mod.host_facts(platform="linux", machine="x86_64",
                                      runner=_linux_gpu_runner)
        self.assertEqual(facts["gpu_signal"], "present")

    def test_shape_darwin_unified_memory(self):
        """darwin 统一内存：预算入投影（M02 账本接线锚点）；gpu 面如实。"""
        def runner(argv, capture_output=True, text=True, timeout=None):
            joined = " ".join(argv)
            if "machdep.cpu.brand_string" in joined:
                class _R:
                    returncode = 0
                    stdout = "Apple M4 Pro\n"
                return _R()
            if "hw.memsize" in joined:
                class _R:
                    returncode = 0
                    stdout = "68719476736\n"
                return _R()
            if "vm_stat" in joined:
                class _R:
                    returncode = 0
                    stdout = ("Mach Virtual Memory Statistics: "
                              "(page size of 16384 bytes)\n"
                              "Pages active: 100.\nPages wired down: 20.\n"
                              "Pages compressed: 5.\n")
                return _R()
            class _R:
                returncode = 1
                stdout = ""
            return _R()

        facts = device_mod.host_facts(platform="darwin", machine="arm64",
                                      runner=runner)
        self.assertEqual(facts["profile"]["state"], "ok")
        self.assertIsInstance(facts["profile"]["inference_budget_bytes"], int)
        self.assertFalse(facts["gpu_present"])


class DeployOptionsSingleProbeTest(unittest.TestCase):
    """K02 核心：默认路径单一探测——host_facts() 一次取全（画像查询），
    _probe_nvidia 的独立 nvidia-smi -L 退场；旧字段语义保留。"""

    def test_default_path_probes_once_via_profile(self):
        calls = {"profile": 0}
        orig_profile = device_mod.host_profile

        def counting_profile(*a, **k):
            calls["profile"] += 1
            return orig_profile(platform="linux", machine="x86_64",
                                runner=_linux_gpu_runner)

        # 独立探测函数应已退场（单一事实源；守门断言改形检测）
        self.assertFalse(hasattr(deploy_wizard, "_probe_nvidia"),
                         "独立 nvidia-smi -L 探测应删除（K02 单源）")
        with mock.patch.object(device_mod, "host_profile", counting_profile):
            out = deploy_wizard.deploy_options({}, os_name="linux",
                                               arch="x86_64")
        self.assertEqual(calls["profile"], 1)
        self.assertTrue(out["platform"]["nvidia"])  # 与同一次画像一致

    def test_platform_note_matches_facts(self):
        """同投影/理由契约：note 的 GPU 结论与 platform.nvidia 同源。"""
        out = deploy_wizard.deploy_options(
            {}, os_name="linux", arch="x86_64",
            host_profile=device_mod.host_profile(platform="linux",
                                                 machine="x86_64",
                                                 runner=_linux_gpu_runner))
        self.assertTrue(out["platform"]["nvidia"])
        self.assertIn("检测到 NVIDIA GPU", out["platform_note"])
        out2 = deploy_wizard.deploy_options(
            {}, os_name="linux", arch="x86_64",
            host_profile={"source": "nvidia-smi", "state": "unknown"})
        self.assertFalse(out2["platform"]["nvidia"])
        self.assertIn("未检测到", out2["platform_note"])

    def test_old_output_fields_preserved(self):
        """旧 API 字段保留（K02「保留旧 API 字段」）：linux 键集不变。"""
        out = deploy_wizard.deploy_options({}, os_name="linux",
                                           arch="x86_64",
                                           host_profile={"source": "nvidia-smi",
                                                         "state": "unknown"})
        self.assertEqual(set(out),
                         {"capabilities", "engines", "platform",
                          "deployment_modes", "platform_note"})


class HostFactsHttpTest(unittest.TestCase):
    """K02 HTTP 面（Mac 票 8175788371 修订）：Linux 场景显式固定服务端
    OS/架构+画像（in-process 网关 patch 可达，任一宿主可复跑）；另留
    **不依赖 mock 自证**的宿主真值一致性断言。"""

    def setUp(self):
        from tests._harness import GatewayFixture
        self.gw = GatewayFixture()
        self.base = self.gw.base_url

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _call(self, path):
        import urllib.request
        with urllib.request.urlopen(f"{self.base}{path}", timeout=10) as r:
            return r.status, json.loads(r.read())

    _GPU_HOST = {"source": "nvidia-smi", "state": "ok",
                 "gpus": [{"name": "NVIDIA Synthetic-Test-GPU", "used_mb": 1,
                           "total_mb": 2, "util_pct": 3}],
                 "external_hint": False}

    def test_linux_scenario_pinned_end_to_end(self):
        """Linux 场景固定：服务端 OS/架构（platform patch）+画像（单 patch
        覆盖 /api/gpu 与 deploy options 两消费面）——任一宿主可复跑。"""
        with mock.patch("atlasfabric_gateway.device.host_profile",
                        return_value=self._GPU_HOST), \
             mock.patch("platform.system", return_value="Linux"), \
             mock.patch("platform.machine", return_value="x86_64"):
            code, gpu = self._call("/api/gpu")
            code2, opts = self._call("/admin/deploy/options")
        self.assertEqual(code, 200)
        self.assertEqual(code2, 200)
        self.assertEqual(gpu["host"], self._GPU_HOST)     # 工作台面：同一画像
        self.assertEqual(opts["platform"],
                         {"os": "linux", "arch": "x86_64", "nvidia": True})
        self.assertIn("检测到 NVIDIA GPU", opts["platform_note"])

    def test_linux_degraded_keeps_old_contract(self):
        host = {"source": "nvidia-smi", "state": "unknown"}
        with mock.patch("atlasfabric_gateway.device.host_profile",
                        return_value=host), \
             mock.patch("platform.system", return_value="Linux"), \
             mock.patch("platform.machine", return_value="x86_64"):
            code, gpu = self._call("/api/gpu")
            code2, opts = self._call("/admin/deploy/options")
        self.assertEqual(gpu["host"], host)
        self.assertFalse(opts["platform"]["nvidia"])
        self.assertIn("未检测到", opts["platform_note"])
        self.assertEqual(set(opts),
                         {"capabilities", "engines", "platform",
                          "deployment_modes", "platform_note"})

    def test_host_truth_without_mock(self):
        """宿主真值（免 mock 自证）：平台=真宿主；nvidia 旗标 ⇔ 画像事实 ⇔
        note 结论三面自洽（真实探测一次取全的结构性保证）。"""
        import platform as _platform
        code, gpu = self._call("/api/gpu")
        code2, opts = self._call("/admin/deploy/options")
        self.assertEqual(code, 200)
        self.assertEqual(code2, 200)
        self.assertEqual(opts["platform"]["os"],
                         _platform.system().lower())
        host = gpu.get("host") or {}
        host_has_gpu = (host.get("state") == "ok"
                        and bool(host.get("gpus")))
        self.assertEqual(opts["platform"]["nvidia"], host_has_gpu)
        if opts["platform"]["nvidia"]:
            self.assertIn("检测到 NVIDIA", opts["platform_note"])
        else:
            self.assertNotIn("检测到 NVIDIA", opts["platform_note"])


class DarwinScenarioTest(unittest.TestCase):
    """独立 Darwin 场景（Mac 票 8175788371）：原生文案 + 降级零 NVIDIA 调用。"""

    DARWIN_PROFILE = {"source": "sysctl+vm_stat", "state": "ok",
                      "chip": "synth-chip",
                      "mem_total_bytes": 16 * 1024 ** 3,
                      "mem_used_bytes": 8 * 1024 ** 3,
                      "inference_budget_bytes": 8 * 1024 ** 3}

    def test_darwin_native_wording_and_budget(self):
        o = deploy_wizard.deploy_options({}, os_name="darwin", arch="arm64",
                                         host_profile=self.DARWIN_PROFILE)
        self.assertIn("原生", o["platform_note"])
        self.assertIn("统一内存可用推理预算 8 GB", o["platform_note"])
        self.assertIn("CUDA", o["platform_note"])   # CUDA 形屏蔽说明
        self.assertFalse(o["platform"]["nvidia"])

    def test_darwin_degraded_zero_nvidia_calls(self):
        calls = {"nvidia": 0}

        def darwin_runner(argv, capture_output=True, text=True, timeout=None):
            if argv and argv[0] == "nvidia-smi":
                calls["nvidia"] += 1
            raise RuntimeError("sysctl 失败（合成）")

        facts = device_mod.host_facts(platform="darwin", machine="arm64",
                                      runner=darwin_runner)
        o = deploy_wizard.deploy_options({}, os_name="darwin", arch="arm64",
                                         host_profile=facts["profile"])
        self.assertEqual(calls["nvidia"], 0)        # 降级零 NVIDIA 调用
        self.assertEqual(facts["gpu_signal"], "unknown")
        self.assertFalse(o["platform"]["nvidia"])
        self.assertIn("darwin 宿主", o["platform_note"])


if __name__ == "__main__":
    unittest.main()
