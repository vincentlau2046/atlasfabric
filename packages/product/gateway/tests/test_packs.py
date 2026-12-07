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
        ids = {e["pack_id"] for e in packs_list}
        self.assertEqual(ids, {"llm.stub-echo", "llm.ninfer-35b",
                               "llm.qwen3-4b-instruct-2507", "embedding.bge-m3"})
        self.assertTrue(all(e["builtin"] for e in packs_list))
        stub = next(e for e in packs_list if e["pack_id"] == "llm.stub-echo")
        self.assertEqual(stub["manifest"]["model"]["id"], "stub-pack-model")

    def test_catalog_all_entries_admissible_with_default_policy(self):
        # 0.1.10 Task 4：真实条目必须通过 validate + admit 默认策略（别造 422 目录）
        for entry in packs.load_catalog():
            m = entry["manifest"]
            packs.validate_manifest(m)  # 不抛即过
            decision = packs.admit(m, packs.POLICY_DEFAULT, disk_free_mb=10 ** 9)
            self.assertIsNone(decision, entry["pack_id"])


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

    def test_range_enforced(self):
        for bad in ({"max_model_parameters_b": 1023, "system_reserved_memory_mb": 8192},
                    {"max_model_parameters_b": 65537, "system_reserved_memory_mb": 8192},
                    {"max_model_parameters_b": 4096, "system_reserved_memory_mb": True}):
            with self.assertRaises(ValueError):
                packs.write_policy(self.root, bad)


class AdmitTest(unittest.TestCase):
    POLICY = {"max_model_parameters_b": 65536, "system_reserved_memory_mb": 8192}

    def test_pass_returns_none(self):
        self.assertIsNone(packs.admit(VALID_MANIFEST, self.POLICY, disk_free_mb=100000))

    def test_model_too_large(self):
        decision = packs.admit(dict(VALID_MANIFEST,
                                    model={"id": "m", "parameter_count_b": 99999}),
                               self.POLICY, disk_free_mb=100000)
        self.assertEqual(decision["dimension"], "resources")
        self.assertEqual(decision["reason"], "model_too_large")

    def test_insufficient_disk(self):
        decision = packs.admit(VALID_MANIFEST, self.POLICY, disk_free_mb=1)
        self.assertEqual(decision["reason"], "insufficient_disk")


class BuildSpecTest(unittest.TestCase):
    def test_spec_shape(self):
        spec = packs.build_engine_spec(VALID_MANIFEST, engine_id="llm.stub-echo",
                                       port=9100, argv=["py", "-m", "x", "--port", "9100"])
        self.assertEqual(spec, {"type": "generic", "models": ["stub-pack-model"],
                                "port": 9100, "gpu_role": "none",
                                "launch": {"argv": ["py", "-m", "x", "--port", "9100"]},
                                "ready_timeout": 10})


# ---- 0.1.10 Task 3：manifest runtime docker 形态 ----

DOCKER_MANIFEST = {
    "pack_id": "llm.stub-docker",
    "pack_version": "1.0.0",
    "capability": "llm",
    "model": {"id": "docker-pack-model", "parameter_count_b": 1},
    "runtime": {"engine": "docker", "image": "af/stub:1.0", "container_port": 8000,
                "args": ["--model", "m", "--port", "{port}"],
                "volumes": [{"host": "/h", "container": "/c"}],
                "env": {"MODEL": "m"},
                "docker_args": ["--gpus", "all"]},
    "resources": {"gpu_role": "exclusive", "disk_mb": 10},
    "lifecycle": {"mode": "on_demand"},
}


class DockerManifestTest(unittest.TestCase):
    def test_docker_manifest_valid_passes(self):
        self.assertIsNone(packs.validate_manifest(dict(DOCKER_MANIFEST)) or None)

    def test_docker_manifest_missing_image_rejected(self):
        bad = dict(DOCKER_MANIFEST)
        bad["runtime"] = {k: v for k, v in bad["runtime"].items() if k != "image"}
        with self.assertRaises(ManifestError):
            packs.validate_manifest(bad)

    def test_docker_manifest_container_port_rejected(self):
        for cp in (70000, 0, True, "8000"):
            bad = dict(DOCKER_MANIFEST,
                       runtime=dict(DOCKER_MANIFEST["runtime"], container_port=cp))
            with self.assertRaises(ManifestError):
                packs.validate_manifest(bad)

    def test_docker_manifest_volume_entry_rejected(self):
        bad = dict(DOCKER_MANIFEST,
                   runtime=dict(DOCKER_MANIFEST["runtime"],
                                volumes=[{"host": "/h"}]))
        with self.assertRaises(ManifestError):
            packs.validate_manifest(bad)

    def test_generic_with_docker_field_rejected(self):
        bad = dict(VALID_MANIFEST,
                   runtime={"engine": "generic", "launch_argv": ["a"], "image": "af/x:1"})
        with self.assertRaises(ManifestError):
            packs.validate_manifest(bad)

    def test_docker_with_launch_argv_rejected(self):
        bad = dict(DOCKER_MANIFEST,
                   runtime=dict(DOCKER_MANIFEST["runtime"], launch_argv=["{python}"]))
        with self.assertRaises(ManifestError):
            packs.validate_manifest(bad)


class DockerBuildSpecTest(unittest.TestCase):
    def test_docker_spec_shape_and_port_injection(self):
        spec = packs.build_engine_spec(DOCKER_MANIFEST, engine_id="llm.stub-docker",
                                       port=9100)
        self.assertEqual(spec, {
            "type": "docker", "models": ["docker-pack-model"], "port": 9100,
            "gpu_role": "exclusive",
            "launch": {"runtime": "docker", "image": "af/stub:1.0",
                       "container_port": 8000,
                       "args": ["--model", "m", "--port", "9100"],
                       "volumes": [{"host": "/h", "container": "/c"}],
                       "env": {"MODEL": "m"},
                       "docker_args": ["--gpus", "all"]},
            "ready_timeout": 10})


if __name__ == "__main__":
    unittest.main()
