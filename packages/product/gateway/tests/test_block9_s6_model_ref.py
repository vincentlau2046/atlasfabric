# 块9 O3 S6：原地模型引用（5b T4 + B5-17 收编）——manifest model.path → volumes
# host 只读挂载（不复制权重）；安装校验引用路径在场（缺失 fail-closed 带 cause）；
# 卸载不动模型文件（权重永不随包/永不删除）。fixture 全合成。
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import packs as packs_mod

from tests._harness import GatewayFixture, put_upstreams_http
from tests.test_packs_http import call, wait_installed


def docker_manifest_with_path(model_path=None, model_id="stub-weighted-model"):
    """docker 形态 manifest；model.path 为宿主权重目录（原地引用，不复制）。"""
    model = {"id": model_id, "parameter_count_b": 1}
    if model_path is not None:
        model["path"] = model_path
    return {
        "pack_id": "llm.weighted-stub", "pack_version": "1.0.0",
        "capability": "llm", "model": model,
        "runtime": {"engine": "docker",
                    "image": "af-synthetic/weighted:0.1.0"},
        "resources": {"gpu_role": "none", "disk_mb": 10, "peak_memory_mb": 256},
        "lifecycle": {"mode": "on_demand"},
    }


class BuildSpecModelVolumeTest(unittest.TestCase):
    """model.path → volumes host 只读挂载（不复制权重）。"""

    def test_model_path_becomes_readonly_volume(self):
        spec = packs_mod.build_engine_spec(
            docker_manifest_with_path("/data/weights/stub"),
            engine_id="llm.weighted-stub", port=9000)
        self.assertEqual(spec["type"], "docker")
        self.assertIn({"host": "/data/weights/stub",
                       "container": "/models/stub-weighted-model",
                       "ro": True}, spec.get("volumes") or [])

    def test_no_model_path_no_volume(self):
        spec = packs_mod.build_engine_spec(
            docker_manifest_with_path(None),
            engine_id="llm.weighted-stub", port=9000)
        self.assertNotIn("volumes", spec)

    def test_process_form_untouched(self):
        """进程形态桥零改动（R-O3-5）：launch_argv 照旧产 launch spec。"""
        m = {"pack_id": "llm.x", "pack_version": "1.0.0", "capability": "llm",
             "model": {"id": "m1", "parameter_count_b": 1},
             "runtime": {"engine": "generic", "launch_argv": ["{python}", "x"]},
             "resources": {"gpu_role": "none", "disk_mb": 1,
                           "peak_memory_mb": 256},
             "lifecycle": {"mode": "on_demand"}}
        spec = packs_mod.build_engine_spec(m, engine_id="llm.x", port=9000,
                                           argv=[sys.executable, "x"])
        self.assertEqual(spec["type"], "generic")
        self.assertNotIn("volumes", spec)


class InstallModelPathGateTest(unittest.TestCase):
    """安装校验引用路径在场（缺失 fail-closed 带 cause）；权重文件卸载不动。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.weights = Path(self._tmp.name) / "weights"
        self.weights.mkdir()
        (self.weights / "model.safetensors").write_bytes(b"stub-weights")
        self.entry = {"pack_id": "llm.weighted-stub",
                      "display_name": "Weighted Stub（合成）",
                      "summary": "原地模型引用验收条目（全合成）",
                      "capability": "llm", "builtin": True,
                      "risk_level": "low",
                      "manifest": docker_manifest_with_path(str(self.weights))}

    def tearDown(self):
        self._tmp.cleanup()

    def _install(self, base):
        return call(f"{base}/admin/packs/install", "POST",
                    {"pack_id": "llm.weighted-stub"})

    def _with_entry(self, entry):
        return mock.patch.object(packs_mod, "load_catalog",
                                 return_value=[entry])

    def test_missing_path_refused_with_cause(self):
        entry = json.loads(json.dumps(self.entry))
        entry["manifest"]["model"]["path"] = "/nonexistent/af-weights-xyz"
        self.f = GatewayFixture()
        self.base = self.f.base_url
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": "gw-pack-key"}]})
        put_upstreams_http(self.base, {"u1": {"base_url": "http://127.0.0.1:9",
                                              "api_key": "k",
                                              "models": ["demo-model"]}})
        try:
            with self._with_entry(entry):
                code, out = self._install(self.base)
            self.assertEqual(code, 422, out)
            self.assertEqual(out["error"], "model_path_missing")
            self.assertIn("/nonexistent/af-weights-xyz", out.get("message", ""))
            # fail-closed：无 installing 记录（不启 worker）
            _, status = call(f"{self.base}/admin/packs/status")
            self.assertFalse(any(r["pack_id"] == "llm.weighted-stub"
                                 for r in status["packs"]))
        finally:
            self.f.stop()
            self.f.cleanup()

    def test_present_path_mounts_and_uninstall_keeps_weights(self):
        # B5-17：权重永不随包/永不删除——卸载后模型文件原样在场
        self.f = GatewayFixture()
        self.base = self.f.base_url
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": "gw-pack-key"}]})
        put_upstreams_http(self.base, {"u1": {"base_url": "http://127.0.0.1:9",
                                              "api_key": "k",
                                              "models": ["demo-model"]}})
        try:
            with self._with_entry(self.entry):
                code, out = self._install(self.base)
            self.assertEqual(code, 202, out)
            rec = wait_installed(self.base, "llm.weighted-stub")
            self.assertEqual(rec["stage"], "installed", rec)
            _, engines = call(f"{self.base}/admin/engines")
            spec = engines["engines"]["llm.weighted-stub"]
            self.assertIn({"host": str(self.weights),
                           "container": "/models/stub-weighted-model",
                           "ro": True}, spec.get("volumes") or [])
            code, out = call(f"{self.base}/admin/packs/uninstall", "POST",
                             {"pack_id": "llm.weighted-stub",
                              "confirmed": True})
            self.assertEqual(code, 200, out)
            # 卸载不动模型引用：权重文件原样在场
            self.assertTrue((self.weights / "model.safetensors").exists())
        finally:
            self.f.stop()
            self.f.cleanup()
