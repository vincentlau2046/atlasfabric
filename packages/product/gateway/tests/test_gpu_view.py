# GPU 状态派生 + VRAM 尽力读取 + 状态视图（③-2 Task 4）。
# 契约：0/exclusive/shared 派生（睡眠的 owned exclusive 释放）；nvidia-smi 不可用
# → 数值 null 不伪造；idle+高显存 → external_hint；error 位 = 连续 5 次健康失败（R7）。
import tempfile
import unittest
from pathlib import Path

from atlasfabric_gateway import engines


def make_manager() -> engines.EngineManager:
    return engines.EngineManager(Path(tempfile.mkdtemp()) / "afroot")


def spec(port: int, gpu_role: str = "exclusive", **over) -> dict:
    s = {"type": "vllm", "models": ["m"], "port": port, "gpu_role": gpu_role,
         "launch": {"argv": ["true"]}}
    s.update(over)
    return s


class GpuDeriveTest(unittest.TestCase):
    def setUp(self):
        self.mgr = make_manager()
        self.kinds: dict[str, str] = {}
        self.mgr.classify = lambda eid, s: (self.kinds[eid], None)  # 归属派生用桩

    def test_zero_owned_engines_idle(self):
        cfg = {"e1": spec(20001), "e2": spec(20002)}
        self.kinds = {"e1": "stopped", "e2": "foreign"}
        mode, slots = self.mgr.derive_gpu_mode(cfg)
        self.assertEqual((mode, slots), ("idle", {"exclusive": [], "shared": []}))

    def test_owned_exclusive(self):
        cfg = {"e1": spec(20001)}
        self.kinds = {"e1": "owned"}
        mode, slots = self.mgr.derive_gpu_mode(cfg)
        self.assertEqual((mode, slots["exclusive"]), ("exclusive", ["e1"]))

    def test_owned_shared(self):
        cfg = {"e1": spec(20001, "shared"), "e2": spec(20002, "shared")}
        self.kinds = {"e1": "owned", "e2": "owned"}
        mode, slots = self.mgr.derive_gpu_mode(cfg)
        self.assertEqual((mode, sorted(slots["shared"])), ("shared", ["e1", "e2"]))

    def test_sleeping_exclusive_releases_gpu(self):
        # IF 语义：exclusive 睡眠即让出（IF sleep mutex 单系统槽）
        cfg = {"e1": spec(20001)}
        self.kinds = {"e1": "owned"}
        self.mgr.store.set_sleeping("e1")
        mode, _ = self.mgr.derive_gpu_mode(cfg)
        self.assertEqual(mode, "idle")

    def test_foreign_shared_never_counts(self):
        cfg = {"e1": spec(20001, "shared")}
        self.kinds = {"e1": "foreign"}
        mode, _ = self.mgr.derive_gpu_mode(cfg)
        self.assertEqual(mode, "idle")


class VramReadTest(unittest.TestCase):
    def setUp(self):
        self.mgr = make_manager()
        self.mgr.classify = lambda eid, s: ("stopped", None)  # 保持 idle

    def patch_smi(self, value: dict):
        original = engines.read_nvidia_smi
        self.addCleanup(setattr, engines, "read_nvidia_smi", original)
        engines.read_nvidia_smi = lambda: value

    def test_nvidia_smi_unavailable_nulls(self):
        # R3 红线：读不到就 null + source=unavailable，不伪造 0
        self.patch_smi({"source": "unavailable"})
        view = self.mgr.gpu_view({})
        self.assertEqual(view["source"], "unavailable")
        self.assertIsNone(view["vram_used_mb"])
        self.assertIsNone(view["vram_total_mb"])
        self.assertIsNone(view["util_pct"])
        self.assertNotIn("external_hint", view)

    def test_idle_high_vram_external_hint(self):
        self.patch_smi({"source": "nvidia-smi", "vram_used_mb": 20480,
                        "vram_total_mb": 32768, "util_pct": 7})
        view = self.mgr.gpu_view({})
        self.assertIs(view["external_hint"], True)

    def test_idle_low_vram_no_hint(self):
        self.patch_smi({"source": "nvidia-smi", "vram_used_mb": 512,
                        "vram_total_mb": 32768, "util_pct": 0})
        view = self.mgr.gpu_view({})
        self.assertNotIn("external_hint", view)

    def test_exclusive_high_vram_no_hint(self):
        # external_hint 只在 idle 语义下成立
        self.mgr.classify = lambda eid, s: ("owned", 100)
        self.patch_smi({"source": "nvidia-smi", "vram_used_mb": 20480,
                        "vram_total_mb": 32768, "util_pct": 90})
        view = self.mgr.gpu_view({"e1": spec(20001)})
        self.assertNotIn("external_hint", view)


class EngineViewTest(unittest.TestCase):
    def setUp(self):
        self.mgr = make_manager()
        self.kinds = {"e1": "owned"}
        self.mgr.classify = lambda eid, s: (self.kinds[eid], 4242)
        self.cfg = {"e1": spec(20001, sleep={"enabled": True})}

    def test_view_shape(self):
        self.mgr.probe_health = lambda s: "healthy"
        view = self.mgr.view(self.cfg)
        e = view["engines"]["e1"]
        self.assertEqual(e["type"], "vllm")
        self.assertEqual(e["models"], ["m"])
        self.assertEqual(e["port"], 20001)
        self.assertEqual(e["gpu_role"], "exclusive")
        self.assertEqual(e["ownership"], "owned")
        self.assertEqual(e["pid"], 4242)
        self.assertEqual(e["health"], "healthy")
        self.assertTrue(e["sleep_supported"])
        self.assertFalse(e["sleeping"])
        self.assertFalse(e["error"])

    def test_foreign_engine_not_probed(self):
        self.kinds = {"e1": "foreign"}
        probed = []
        self.mgr.probe_health = lambda s: probed.append(s) or "healthy"
        view = self.mgr.view(self.cfg)
        self.assertEqual(view["engines"]["e1"]["health"], None)
        self.assertEqual(probed, [])  # 非自有引擎不发健康请求（零信号红线）

    def test_error_bit_after_five_consecutive_failures(self):
        # R7：连续 5 次健康失败 → error=True；恢复 healthy → 清零
        self.mgr.probe_health = lambda s: "starting"
        for _ in range(4):
            view = self.mgr.view(self.cfg)
            self.assertFalse(view["engines"]["e1"]["error"])
        view = self.mgr.view(self.cfg)
        self.assertTrue(view["engines"]["e1"]["error"])
        self.mgr.probe_health = lambda s: "healthy"
        view = self.mgr.view(self.cfg)
        self.assertFalse(view["engines"]["e1"]["error"])


if __name__ == "__main__":
    unittest.main()
