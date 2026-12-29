# 本地推理 P1（0.1.70）RED-2：宿主事实统一投影（plan §3 P1 首句「汇聚
# device.py 的宿主事实，部署建议、安装预检与工作台使用同一投影，保留旧 API
# 字段」+ acceptance K02「同投影/理由的契约断言」）。
# 现状缺陷：deploy_options 默认路径双探测（自带 _probe_nvidia 的 nvidia-smi -L
# + device.host_profile 的画像查询各跑一次）——归一为单次 host_facts()。
# 旧 API 字段全保留（deploy_options 输出键集 / /api/gpu profile 形不变）。
import json
import unittest
from unittest import mock

from atlasfabric_gateway import deploy_wizard
from atlasfabric_gateway import device as device_mod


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
    """nvidia-smi 缺失/失败 → 画像降级 unknown（device.py 红线：不外抛）。"""
    class _R:
        returncode = 1
        stdout = ""
    return _R()


class HostFactsProjectionTest(unittest.TestCase):
    def test_shape_linux_gpu_present(self):
        facts = device_mod.host_facts(platform="linux", machine="x86_64",
                                      runner=_linux_gpu_runner)
        self.assertEqual(facts["profile"]["state"], "ok")
        self.assertTrue(facts["gpu_present"])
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

    def test_missing_binary_is_deterministic_absent_not_unknown(self):
        """分列票 8175161257①：nvidia-smi 缺失=确定性无 NVIDIA（absent），
        不得塌缩进 unknown——基线语义 none→linux-cpu 放行的前提。"""
        def no_binary(argv, capture_output=True, text=True, timeout=None):
            raise FileNotFoundError("nvidia-smi")
        facts = device_mod.host_facts(platform="linux", machine="x86_64",
                                      runner=no_binary)
        self.assertEqual(facts["profile"]["state"], "unknown")
        self.assertFalse(facts["gpu_present"])
        self.assertEqual(facts["gpu_signal"], "absent")
        self.assertIn("缺失", facts["gpu_reason"])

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
    _probe_nvidia 的独立 nvidia-smi -L 退场；旧字段与注入参数全保留。"""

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


if __name__ == "__main__":
    unittest.main()


class HostFactsHttpTest(unittest.TestCase):
    """K02 HTTP 面（F4 复核追补）：部署选项与工作台 gpu 面同源且理由一致；
    服务端真值（跨平台浏览器无客户端平台入参，仍显示网关宿主）；无 GPU/
    探测失败时旧输出契约不变。环境自洽断言（CI 无 GPU 与本机有 GPU 均成立），
    不夹带真实环境值。"""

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

    def test_cross_surface_same_source_and_reason(self):
        import platform as _platform
        host = {"source": "nvidia-smi", "state": "ok",
                "gpus": [{"name": "NVIDIA Synthetic-Test-GPU", "used_mb": 1,
                          "total_mb": 2, "util_pct": 3}],
                "external_hint": False}
        # 单一 patch 覆盖两消费面（device 模块单例——同源的结构性保证）
        with mock.patch("atlasfabric_gateway.device.host_profile",
                        return_value=host):
            code, gpu = self._call("/api/gpu")
            code2, opts = self._call("/admin/deploy/options")
        self.assertEqual(code, 200)
        self.assertEqual(code2, 200)
        self.assertEqual(gpu["host"], host)              # 工作台面：同一画像
        self.assertTrue(opts["platform"]["nvidia"])      # 部署面：同源 GPU 结论
        self.assertIn("检测到 NVIDIA GPU", opts["platform_note"])  # 理由一致
        # 服务端真值：平台字段来自网关宿主（无客户端平台入参——跨平台浏览器
        # 访问 Linux 网关仍显示 Linux 宿主）
        self.assertEqual(opts["platform"]["os"],
                         _platform.system().lower())

    def test_degraded_profile_keeps_old_contract(self):
        host = {"source": "nvidia-smi", "state": "unknown"}
        with mock.patch("atlasfabric_gateway.device.host_profile",
                        return_value=host):
            code, gpu = self._call("/api/gpu")
            code2, opts = self._call("/admin/deploy/options")
        self.assertEqual(gpu["host"], host)              # 降级原样透出
        self.assertFalse(opts["platform"]["nvidia"])
        self.assertIn("未检测到", opts["platform_note"])
        self.assertEqual(set(opts),
                         {"capabilities", "engines", "platform",
                          "deployment_modes", "platform_note"})  # 旧键集不变
