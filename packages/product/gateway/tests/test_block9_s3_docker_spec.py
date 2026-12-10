# 块9 O3 S3：容器 spec 校验（5b T1 + F-1/F-2 收编；ledger §二 S3 / N-O3-4 实锚
# server.py _validate_engines + packs.py _RUNTIME_ALLOWED）。
# 按类型条件必填：type:"docker" 必填 image/port/models；volumes 条目 host/container
# 非空且 host 绝对路径；launch 与 docker 互斥（同现 400）；进程形态校验行为零改动
# （R-O3-5：解析面按类型分派，非发射行为）。manifest 层同步：docker runtime 免
# launch_argv、必填 image、volumes 同规。
import unittest

from atlasfabric_gateway import packs
from atlasfabric_gateway.packs import ManifestError

from tests._harness import GatewayFixture
from tests.test_engines_config import call, eng


def docker_spec(**over):
    s = {"type": "docker", "image": "af-synthetic/stub:0.1.0",
         "models": ["m-docker"], "port": 8010, "gpu_role": "none"}
    s.update(over)
    return s


def docker_manifest(**over):
    m = {
        "pack_id": "llm.stub-docker", "pack_version": "1.0.0", "capability": "llm",
        "model": {"id": "stub-docker-model", "parameter_count_b": 1},
        "runtime": {"engine": "docker", "image": "af-synthetic/stub:0.1.0"},
        "resources": {"gpu_role": "none", "disk_mb": 10, "peak_memory_mb": 256},
        "lifecycle": {"mode": "on_demand"},
    }
    m.update(over)
    return m


class DockerSpecValidationTest(unittest.TestCase):
    """engines.json spec 层（PUT /admin/engines 同一校验器）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _put(self, engines):
        return call(f"{self.gw.base_url}/admin/engines", "PUT",
                    {"expected_revision": 0, "engines": engines})

    # RED 四件（ledger 任务分解 S3）
    def test_docker_spec_without_launch_writable(self):
        code, out = self._put({"e1": docker_spec()})
        self.assertEqual(code, 200, out)

    def test_process_spec_without_launch_still_400(self):
        code, out = self._put({"e1": eng(launch=None)})
        self.assertEqual(code, 400, out)

    def test_docker_with_launch_mutex_400(self):
        code, out = self._put({"e1": docker_spec(launch={"argv": ["/bin/true"]})})
        self.assertEqual(code, 400, out)

    def test_docker_volumes_relative_host_400(self):
        code, out = self._put({"e1": docker_spec(
            volumes=[{"host": "rel/path", "container": "/models"}])})
        self.assertEqual(code, 400, out)

    # 补充钉（image 必填 + volumes 合形态放行）
    def test_docker_without_image_400(self):
        for bad in ("", None):
            code, out = self._put({"e1": docker_spec(image=bad)})
            self.assertEqual(code, 400, out)

    def test_docker_volumes_absolute_host_writable(self):
        code, out = self._put({"e1": docker_spec(
            volumes=[{"host": "/abs/models", "container": "/models", "ro": True}])})
        self.assertEqual(code, 200, out)

    def test_docker_volumes_empty_container_400(self):
        code, out = self._put({"e1": docker_spec(
            volumes=[{"host": "/abs", "container": ""}])})
        self.assertEqual(code, 400, out)

    def test_docker_volumes_non_object_400(self):
        code, out = self._put({"e1": docker_spec(volumes=["/abs"])})
        self.assertEqual(code, 400, out)

    def test_docker_env_shape_400(self):
        code, out = self._put({"e1": docker_spec(env={"K": 1})})
        self.assertEqual(code, 400, out)


class DockerManifestValidationTest(unittest.TestCase):
    """manifest runtime 层（packs.validate_manifest）：docker 形态放行所需字段。"""

    def test_docker_runtime_without_launch_argv_valid(self):
        self.assertIsNone(packs.validate_manifest(docker_manifest()) or None)

    def test_process_runtime_launch_argv_still_required(self):
        bad = docker_manifest(runtime={"engine": "generic"})
        with self.assertRaises(ManifestError):
            packs.validate_manifest(bad)

    def test_docker_runtime_image_required(self):
        bad = docker_manifest(runtime={"engine": "docker"})
        with self.assertRaises(ManifestError):
            packs.validate_manifest(bad)

    def test_docker_runtime_launch_argv_mutex(self):
        bad = docker_manifest(runtime={"engine": "docker",
                                       "image": "af-synthetic/stub:0.1.0",
                                       "launch_argv": ["x"]})
        with self.assertRaises(ManifestError):
            packs.validate_manifest(bad)

    def test_docker_runtime_volumes_relative_host_rejected(self):
        bad = docker_manifest(runtime={"engine": "docker",
                                       "image": "af-synthetic/stub:0.1.0",
                                       "volumes": [{"host": "rel",
                                                    "container": "/models"}]})
        with self.assertRaises(ManifestError):
            packs.validate_manifest(bad)

    def test_docker_runtime_volumes_valid(self):
        ok = docker_manifest(runtime={"engine": "docker",
                                      "image": "af-synthetic/stub:0.1.0",
                                      "volumes": [{"host": "/abs/m",
                                                   "container": "/models",
                                                   "ro": True}],
                                      "env": {"K": "V"}})
        self.assertIsNone(packs.validate_manifest(ok) or None)

    def test_docker_runtime_env_shape_rejected(self):
        bad = docker_manifest(runtime={"engine": "docker",
                                       "image": "af-synthetic/stub:0.1.0",
                                       "env": {"K": 1}})
        with self.assertRaises(ManifestError):
            packs.validate_manifest(bad)
