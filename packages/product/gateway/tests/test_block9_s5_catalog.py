# 块9 O3 S5：catalog 条目层平台门禁 + synthetic_placeholder/override（R-O3-2）+
# deploy_wizard 容器形态（R-O3-6）。F-4 重锚（ledger N-O3-2）：manifest 层 platforms
# 校验与 admit 宿主平台传参已在 af6a495（server.py install handler）——本轮补条目层。
# fixture 全合成、脱敏红线：无真实模型名/价格/provider 组合/密钥。
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import deploy_wizard as dw
from atlasfabric_gateway import packs as packs_mod
from atlasfabric_gateway.packs import ManifestError

from tests._harness import GatewayFixture, put_upstreams_http
from tests.test_packs_http import call, wait_installed


def _host_platform_key() -> str:
    if sys.platform.startswith("linux"):
        return "linux"
    if sys.platform == "darwin":
        return "darwin"
    return "unknown"


def _entry(pack_id):
    return next((e for e in packs_mod.load_catalog()
                 if e["pack_id"] == pack_id), None)


class BundledCatalogTest(unittest.TestCase):
    """新条目入目录：llm.ninfer / llm.stub-docker（linux）+ Mac 结构表达条目
    （darwin）；条目层 platforms/synthetic_placeholder 白名单放行。"""

    def test_new_container_entries_present(self):
        ninfer = _entry("llm.ninfer")
        stub = _entry("llm.stub-docker")
        mac = _entry("llm.darwin-stub")
        self.assertIsNotNone(ninfer)
        self.assertIsNotNone(stub)
        self.assertIsNotNone(mac)
        self.assertEqual(ninfer["platforms"], ["linux"])
        self.assertEqual(stub["platforms"], ["linux"])
        self.assertEqual(mac["platforms"], ["darwin"])
        self.assertIs(ninfer["synthetic_placeholder"], True)
        # S3b-3：合成镜像条目全集必须带占位标记（供应链面收口）
        self.assertIs(stub["synthetic_placeholder"], True)
        self.assertIs(mac["synthetic_placeholder"], True)
        # docker 形态占位镜像（全合成命名）
        for entry in (ninfer, stub, mac):
            runtime = entry["manifest"]["runtime"]
            self.assertEqual(runtime["engine"], "docker")
            self.assertTrue(runtime["image"])

    def test_bundle_catalog_still_loads(self):
        self.assertTrue(packs_mod.load_catalog())


class EntryValidationTest(unittest.TestCase):
    _MIN_MANIFEST = {
        "pack_id": "llm.x", "pack_version": "1.0.0", "capability": "llm",
        "model": {"id": "m", "parameter_count_b": 1},
        "runtime": {"engine": "generic", "launch_argv": ["x"]},
        "resources": {"gpu_role": "none", "disk_mb": 1, "peak_memory_mb": 256},
        "lifecycle": {"mode": "on_demand"},
    }

    def _entry(self, **over):
        e = {"pack_id": "llm.x", "manifest": dict(self._MIN_MANIFEST)}
        e.update(over)
        return e

    def _load_with(self, entries):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "catalog.json"
            path.write_text(json.dumps({"packs": entries}), encoding="utf-8")
            with mock.patch.object(packs_mod, "catalog_path", return_value=path):
                return packs_mod.load_catalog()

    def test_entry_level_unknown_key_rejected(self):
        with self.assertRaises(ManifestError):
            self._load_with([self._entry(bogus=1)])

    def test_manifest_missing_rejected(self):
        with self.assertRaises(ManifestError):
            self._load_with([{"pack_id": "llm.x"}])

    def test_pack_id_mismatch_rejected(self):
        with self.assertRaises(ManifestError):
            self._load_with([self._entry(pack_id="llm.y")])

    def test_platforms_valid(self):
        out = self._load_with([self._entry(platforms=["linux"])])
        self.assertEqual(out[0]["platforms"], ["linux"])

    def test_platforms_invalid_value_rejected(self):
        with self.assertRaises(ManifestError):
            self._load_with([self._entry(platforms=["windows"])])

    def test_platforms_empty_rejected(self):
        with self.assertRaises(ManifestError):
            self._load_with([self._entry(platforms=[])])

    def test_synthetic_placeholder_non_bool_rejected(self):
        with self.assertRaises(ManifestError):
            self._load_with([self._entry(synthetic_placeholder="yes")])


@unittest.skipUnless(_host_platform_key() == "linux",
                     "安装流用例按宿主平台分派（darwin 侧由平台门禁用例覆盖）")
class InstallOverrideTest(unittest.TestCase):
    """R-O3-2：占位条目无 override 拒装；image_override 装配优先、catalog 永不改动。"""

    def setUp(self):
        self.f = GatewayFixture()
        self.base = self.f.base_url
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": "gw-pack-key"}]})
        put_upstreams_http(self.base, {"u1": {"base_url": "http://127.0.0.1:9",
                                              "api_key": "k",
                                              "models": ["demo-model"]}})
        self.catalog_bytes = packs_mod.catalog_path().read_bytes()

    def tearDown(self):
        self.f.stop()
        self.f.cleanup()

    def test_placeholder_without_override_refused(self):
        # S3b-3：占位条目全集（stub-docker/ninfer/darwin-stub）无 override 拒装
        for pid in ("llm.ninfer", "llm.stub-docker"):
            code, out = call(f"{self.base}/admin/packs/install", "POST",
                             {"pack_id": pid})
            self.assertEqual(code, 400, out)
            self.assertEqual(out["error"],
                             "catalog_placeholder_requires_override")

    def test_override_invalid_shape_400(self):
        for bad in ("", None, 123):
            code, out = call(f"{self.base}/admin/packs/install", "POST",
                             {"pack_id": "llm.ninfer", "image_override": bad})
            self.assertEqual(code, 400, out)

    def test_override_installs_and_catalog_untouched(self):
        code, out = call(f"{self.base}/admin/packs/install", "POST",
                         {"pack_id": "llm.ninfer",
                          "image_override": "af-synthetic/custom:9.9.9"})
        self.assertEqual(code, 202, out)
        rec = wait_installed(self.base, "llm.ninfer")
        self.assertEqual(rec["stage"], "installed", rec)
        _, engines = call(f"{self.base}/admin/engines")
        spec = engines["engines"]["llm.ninfer"]
        self.assertEqual(spec["type"], "docker")
        self.assertEqual(spec["image"], "af-synthetic/custom:9.9.9")
        # R-O3-2：catalog 公开文件永不写真名/永不改动
        self.assertEqual(packs_mod.catalog_path().read_bytes(),
                         self.catalog_bytes)


class InstallPlatformGateTest(unittest.TestCase):
    """条目层平台门禁：宿主平台不在 entry.platforms → 拒装 fail-visible。
    双端各拒绝对方平台条目（用例按宿主自派，darwin/linux 对称成立）。"""

    def setUp(self):
        self.f = GatewayFixture()
        self.base = self.f.base_url
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": "gw-pack-key"}]})
        put_upstreams_http(self.base, {"u1": {"base_url": "http://127.0.0.1:9",
                                              "api_key": "k",
                                              "models": ["demo-model"]}})

    def tearDown(self):
        self.f.stop()
        self.f.cleanup()

    def test_platform_mismatch_refused(self):
        host = _host_platform_key()
        refused_id = "llm.darwin-stub" if host == "linux" else (
            "llm.ninfer" if host == "darwin" else None)
        if refused_id is None:
            self.skipTest("宿主平台非 linux/darwin（词汇外）")
        code, out = call(f"{self.base}/admin/packs/install", "POST",
                         {"pack_id": refused_id})
        self.assertEqual(code, 409, out)
        self.assertEqual(out["error"], "platform_unsupported")
        # 拒装不落半态：无 installing 记录
        _, status = call(f"{self.base}/admin/packs/status")
        self.assertFalse(any(r["pack_id"] == refused_id
                             for r in status["packs"]))

    def test_platform_match_passes_gate(self):
        host = _host_platform_key()
        entry_id = "llm.stub-docker" if host == "linux" else "llm.darwin-stub"
        code, out = call(f"{self.base}/admin/packs/install", "POST",
                         {"pack_id": entry_id,
                          "image_override": "af-synthetic/custom:9.9.9"})
        self.assertEqual(code, 202, out)


class WizardDockerEngineTest(unittest.TestCase):
    """R-O3-6：deploy_wizard ENGINE_IDS 增容器形态；available 按 type 派生。"""

    def test_docker_id_listed_and_available_from_declared_type(self):
        engines = {"nf": {"type": "docker", "models": ["m"], "port": 9000}}
        o = dw.deploy_options(engines, has_nvidia=True, os_name="linux",
                              arch="x86_64")
        ids = [e["id"] for e in o["engines"]]
        self.assertIn("docker", ids)
        av = {e["id"]: e["available"] for e in o["engines"]}
        self.assertTrue(av["docker"])
        self.assertTrue(o["engines"][-1]["label"])  # 有 label
