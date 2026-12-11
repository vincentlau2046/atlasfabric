# 宿主双硬件画像（块9 O3 S1，D7①）：NvidiaCudaAdapter / AppleSiliconAdapter
# 解析 fixture（全合成数据，不夹带真实环境值）+ 工具缺失/解析失败降级 unknown
# 契约 + host_profile 平台分派（参数化，Linux 单测可跑全部代码路径）+
# /api/gpu 响应并入。红线：device.py 只读采集零写状态；画像面绝不外抛异常。
import unittest
from unittest import mock

from atlasfabric_gateway import device
from atlasfabric_gateway.device import (DARWIN_MEM_RESERVE_BYTES,
                                        AppleSiliconAdapter, NvidiaCudaAdapter,
                                        host_profile)

from tests._harness import GatewayFixture
from tests.test_lifecycle import call


class FakeResult:
    """subprocess.run 返回形的合成替身（仅测试需要的字段）。"""

    def __init__(self, stdout: str, returncode: int = 0):
        self.stdout = stdout
        self.stderr = ""
        self.returncode = returncode


def fake_runner(responses: dict):
    """合成 runner：argv 含键 → 返回 FakeResult 或抛注入异常；未命中即失败。"""
    def run(argv, **kwargs):
        for needle, res in responses.items():
            if needle in argv:
                if isinstance(res, Exception):
                    raise res
                return res
        raise AssertionError(f"fake runner 收到意外 argv: {argv}")
    return run


NVIDIA_GPU_CSV = "NVIDIA Synthetic-Test-GPU, 1234, 8192, 37\n"
NVIDIA_QUERY = "--query-gpu=name,memory.used,memory.total,utilization.gpu"
NVIDIA_HOLDER_QUERY = "--query-compute-apps=pid"

VM_STAT_SYNTH = (
    "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
    "Pages free:                                   20000.\n"
    "Pages active:                               400000.\n"
    "Pages inactive:                             100000.\n"
    "Pages speculative:                           18000.\n"
    "Pages throttled:                                 0.\n"
    "Pages wired down:                            300000.\n"
    "Pages compressed:                            150000.\n")


class NvidiaCudaAdapterTest(unittest.TestCase):
    def test_profile_parses_synth_gpu(self):
        runner = fake_runner({NVIDIA_QUERY: FakeResult(NVIDIA_GPU_CSV),
                              NVIDIA_HOLDER_QUERY: FakeResult("")})
        out = NvidiaCudaAdapter(runner=runner).profile()
        self.assertEqual(out["source"], "nvidia-smi")
        self.assertEqual(out["state"], "ok")
        self.assertEqual(out["gpus"], [{"name": "NVIDIA Synthetic-Test-GPU",
                                        "used_mb": 1234, "total_mb": 8192,
                                        "util_pct": 37}])
        self.assertIs(out["external_hint"], False)  # 无占卡进程 → 无提示

    def test_profile_multi_gpu_and_external_hint(self):
        runner = fake_runner({
            NVIDIA_QUERY: FakeResult(
                "NVIDIA Synthetic-Test-GPU, 100, 8192, 5\n"
                "NVIDIA Synthetic-Second-GPU, 2048, 8192, 90\n"),
            NVIDIA_HOLDER_QUERY: FakeResult("101\n202\n")})
        out = NvidiaCudaAdapter(runner=runner).profile()
        self.assertEqual([g["name"] for g in out["gpus"]],
                         ["NVIDIA Synthetic-Test-GPU", "NVIDIA Synthetic-Second-GPU"])
        self.assertEqual([g["used_mb"] for g in out["gpus"]], [100, 2048])
        self.assertIs(out["external_hint"], True)  # 占卡进程数 > 0 → 提示

    def test_profile_missing_tool_degrades_unknown(self):
        # 工具缺失（runner 抛 FileNotFoundError）→ 降级画像，绝不抛异常
        runner = fake_runner({NVIDIA_QUERY: FileNotFoundError("no nvidia-smi")})
        out = NvidiaCudaAdapter(runner=runner).profile()
        self.assertEqual(out, {"source": "nvidia-smi", "state": "unknown"})

    def test_profile_garbage_output_degrades_unknown(self):
        # 解析失败（非 CSV 形）→ 降级，不伪造数值
        runner = fake_runner({NVIDIA_QUERY: FakeResult("not-a-csv-row [??]\n"),
                              NVIDIA_HOLDER_QUERY: FakeResult("")})
        out = NvidiaCudaAdapter(runner=runner).profile()
        self.assertEqual(out, {"source": "nvidia-smi", "state": "unknown"})

    def test_profile_nonzero_exit_degrades_unknown(self):
        runner = fake_runner({NVIDIA_QUERY: FakeResult("", returncode=13),
                              NVIDIA_HOLDER_QUERY: FakeResult("")})
        out = NvidiaCudaAdapter(runner=runner).profile()
        self.assertEqual(out, {"source": "nvidia-smi", "state": "unknown"})

    def test_profile_runner_crash_never_raises(self):
        # 契约红线：runner 任意异常都不外抛（降级 unknown）
        def boom(argv, **kwargs):
            raise RuntimeError("synthetic crash")
        out = NvidiaCudaAdapter(runner=boom).profile()
        self.assertEqual(out, {"source": "nvidia-smi", "state": "unknown"})


class AppleSiliconAdapterTest(unittest.TestCase):
    def test_profile_parses_synth(self):
        total = 36 * 1024 ** 3
        runner = fake_runner({
            "machdep.cpu.brand_string": FakeResult("Apple Synthetic-M3-Pro\n"),
            "hw.memsize": FakeResult(f"{total}\n"),
            "vm_stat": FakeResult(VM_STAT_SYNTH)})
        out = AppleSiliconAdapter(runner=runner).profile()
        self.assertEqual(out["source"], "sysctl+vm_stat")
        self.assertEqual(out["state"], "ok")
        self.assertEqual(out["chip"], "Apple Synthetic-M3-Pro")
        self.assertEqual(out["mem_total_bytes"], total)
        # 已用压力 = (active + wired + compressed) × 页大小（inactive/speculative 不计）
        self.assertEqual(out["mem_used_bytes"], (400000 + 300000 + 150000) * 16384)
        # 可用预算 = 总量 − 系统预留（模块常量；精调归 M1）
        self.assertEqual(out["inference_budget_bytes"],
                         total - DARWIN_MEM_RESERVE_BYTES)

    def test_profile_missing_tool_degrades_unknown(self):
        runner = fake_runner(
            {"machdep.cpu.brand_string": FileNotFoundError("no sysctl")})
        out = AppleSiliconAdapter(runner=runner).profile()
        self.assertEqual(out, {"source": "sysctl+vm_stat", "state": "unknown"})

    def test_profile_garbage_vm_stat_degrades_unknown(self):
        # sysctl 可读但 vm_stat 输出不可解析 → 整体降级，不出半态画像
        runner = fake_runner({
            "machdep.cpu.brand_string": FakeResult("Apple Synthetic-M1\n"),
            "hw.memsize": FakeResult("17179869184\n"),
            "vm_stat": FakeResult("garbage output\n")})
        out = AppleSiliconAdapter(runner=runner).profile()
        self.assertEqual(out, {"source": "sysctl+vm_stat", "state": "unknown"})

    def test_profile_runner_crash_never_raises(self):
        def boom(argv, **kwargs):
            raise RuntimeError("synthetic crash")
        out = AppleSiliconAdapter(runner=boom).profile()
        self.assertEqual(out, {"source": "sysctl+vm_stat", "state": "unknown"})


class HostProfileDispatchTest(unittest.TestCase):
    """平台分派参数化：platform/machine 显式传入，Linux 单测跑全部代码路径。"""

    def test_linux_dispatches_nvidia(self):
        runner = fake_runner({NVIDIA_QUERY: FakeResult(NVIDIA_GPU_CSV),
                              NVIDIA_HOLDER_QUERY: FakeResult("")})
        out = host_profile(platform="linux", machine="x86_64", runner=runner)
        self.assertEqual(out["source"], "nvidia-smi")
        self.assertEqual(out["state"], "ok")

    def test_linux_arm64_also_dispatches_nvidia(self):
        # /api/gpu 并入映射：Linux→Nvidia 适配器（nvidia-smi 缺失自然降级）
        runner = fake_runner({NVIDIA_QUERY: FileNotFoundError("missing")})
        out = host_profile(platform="linux", machine="aarch64", runner=runner)
        self.assertEqual(out, {"source": "nvidia-smi", "state": "unknown"})

    def test_darwin_arm64_dispatches_apple(self):
        runner = fake_runner({
            "machdep.cpu.brand_string": FakeResult("Apple Synthetic-M2\n"),
            "hw.memsize": FakeResult("17179869184\n"),
            "vm_stat": FakeResult(VM_STAT_SYNTH)})
        out = host_profile(platform="darwin", machine="arm64", runner=runner)
        self.assertEqual(out["source"], "sysctl+vm_stat")
        self.assertEqual(out["state"], "ok")

    def test_other_platform_unknown(self):
        # 其余平台 → unknown 画像；注入 runner 断言零子进程调用
        def no_calls(argv, **kwargs):
            raise AssertionError(f"非宿主平台不应调用子进程: {argv}")
        for plat, mach in (("win32", "AMD64"), ("darwin", "x86_64")):
            with self.subTest(platform=plat, machine=mach):
                out = host_profile(platform=plat, machine=mach, runner=no_calls)
                self.assertEqual(out, {"source": "host", "state": "unknown"})


class ApiGpuHostProfileMergeTest(unittest.TestCase):
    """S1 挂接：/api/gpu 响应并入 host 画像（GPU 派生面原样保留）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_api_gpu_merges_host_profile(self):
        host = {"source": "nvidia-smi", "state": "ok",
                "gpus": [{"name": "NVIDIA Synthetic-Test-GPU", "used_mb": 1,
                          "total_mb": 2, "util_pct": 3}],
                "external_hint": False}
        with mock.patch("atlasfabric_gateway.device.host_profile",
                        return_value=host):
            code, gpu, _ = call(f"{self.gw.base_url}/api/gpu")
        self.assertEqual(code, 200)
        self.assertEqual(gpu["host"], host)  # 画像原样并入
        self.assertIn("mode", gpu)           # 既有 gpu_view 面不丢
        self.assertIn("source", gpu)

    def test_api_gpu_host_profile_failure_degrades(self):
        # 画像面失败降级 unknown：/api/gpu 不炸、不缺 host 键
        with mock.patch("atlasfabric_gateway.device.host_profile",
                        return_value={"source": "nvidia-smi",
                                      "state": "unknown"}):
            code, gpu, _ = call(f"{self.gw.base_url}/api/gpu")
        self.assertEqual(code, 200)
        self.assertEqual(gpu["host"], {"source": "nvidia-smi",
                                       "state": "unknown"})


if __name__ == "__main__":
    unittest.main()
