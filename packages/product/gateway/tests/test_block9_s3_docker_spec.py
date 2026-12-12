# 块9 O3 S3：容器 spec 校验（5b T1 + F-1/F-2 收编；ledger §二 S3 / N-O3-4 实锚
# server.py _validate_engines + packs.py _RUNTIME_ALLOWED）。
# 按类型条件必填：type:"docker" 必填 image/port/models；volumes 条目 host/container
# 非空且 host 绝对路径；launch 与 docker 互斥（同现 400）；进程形态校验行为零改动
# （R-O3-5：解析面按类型分派，非发射行为）。manifest 层同步：docker runtime 免
# launch_argv、必填 image、volumes 同规。
import unittest
from pathlib import Path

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

    # S3c-1：--mount 结构化语法对齐——校验的字段=Docker 消费的字段
    def test_docker_volume_host_colon_400(self):
        code, out = self._put({"e1": docker_spec(
            volumes=[{"host": "/tmp/a:b", "container": "/models"}])})
        self.assertEqual(code, 400, out)

    def test_docker_volume_host_comma_or_space_400(self):
        for host in ("/tmp/a,b", "/tmp/a b"):
            code, out = self._put({"e1": docker_spec(
                volumes=[{"host": host, "container": "/models"}])})
            self.assertEqual(code, 400, f"{host}: {out}")

    def test_docker_volume_container_relative_400(self):
        # S3c-1：容器目的地必须绝对路径（--mount target 语义）
        code, out = self._put({"e1": docker_spec(
            volumes=[{"host": "/abs", "container": "models"}])})
        self.assertEqual(code, 400, out)

    def test_docker_volume_container_colon_400(self):
        code, out = self._put({"e1": docker_spec(
            volumes=[{"host": "/abs", "container": "/models:x"}])})
        self.assertEqual(code, 400, out)

    # S3c-3：系统目录 denylist（/proc /sys /dev /run /var/run /etc 之下）
    def test_docker_volume_system_dirs_400(self):
        for host in ("/etc/letsencrypt", "/proc/1", "/run/secrets",
                     "/sys/firmware", "/dev", "/var/run"):
            code, out = self._put({"e1": docker_spec(
                volumes=[{"host": host, "container": "/models"}])})
            self.assertEqual(code, 400, f"{host}: {out}")

    def test_docker_env_shape_400(self):
        code, out = self._put({"e1": docker_spec(env={"K": 1})})
        self.assertEqual(code, 400, out)


class DockerBindMountSafetyTest(unittest.TestCase):
    """S3b-1（R-O3-7 v1 口径）：bind-mount 宿主路径 denylist——根路径、socket
    文件、容器运行时 socket（含 symlink 解析后命中）；`..` 统一 realpath 归一
    后过检查（不做字符串特判）；普通绝对路径可写挂载照旧（admin 既有权限面）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _put_volume(self, host):
        return call(f"{self.gw.base_url}/admin/engines", "PUT",
                    {"expected_revision": 0,
                     "engines": {"e1": docker_spec(
                         volumes=[{"host": host, "container": "/models"}])}})

    def test_root_rejected(self):
        for host in ("/", "/..", "/tmp/.."):
            code, out = self._put_volume(host)
            self.assertEqual(code, 400, f"{host}: {out}")

    def test_runtime_socket_rejected(self):
        for host in ("/var/run/docker.sock", "/run/containerd/containerd.sock",
                     "/run/podman/podman.sock", "/var/run/my-docker-thing.sock"):
            code, out = self._put_volume(host)
            self.assertEqual(code, 400, f"{host}: {out}")

    def test_symlink_to_runtime_socket_rejected(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            link = Path(td) / "innocent-link"
            try:
                link.symlink_to("/var/run/docker.sock")
            except OSError:
                self.skipTest("符号链接创建不可用")
            code, out = self._put_volume(str(link))
            self.assertEqual(code, 400, out)

    def test_socket_file_rejected(self):
        import socket as _socket
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            sock_path = Path(td) / "engine.sock"
            srv = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
            try:
                srv.bind(str(sock_path))
                srv.listen(1)
                code, out = self._put_volume(str(sock_path))
                self.assertEqual(code, 400, out)
            finally:
                srv.close()

    def test_ordinary_absolute_path_still_allowed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            code, out = self._put_volume(str(Path(td) / "weights"))
            self.assertEqual(code, 200, out)


class DockerEnvProtectedKeysTest(unittest.TestCase):
    """S3b-2：docker 形态 env 与 launch.env 同边界——保护键（精确键 + LD_ 前缀）
    拒绝；普通键照旧。manifest→spec 桥的 env 通道经 install worker 的同一
    _validate_engines 校验（install 用例见 S5 文件）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _put_env(self, env):
        return call(f"{self.gw.base_url}/admin/engines", "PUT",
                    {"expected_revision": 0,
                     "engines": {"e1": docker_spec(env=env)}})

    def test_cuda_visible_devices_rejected(self):
        code, out = self._put_env({"CUDA_VISIBLE_DEVICES": "0,1"})
        self.assertEqual(code, 400, out)

    def test_ld_prefix_rejected(self):
        code, out = self._put_env({"LD_PRELOAD": "/tmp/x.so"})
        self.assertEqual(code, 400, out)

    # S3c-4：env 键文法（严格标识符）——先于保护键检查
    def test_env_key_grammar_400(self):
        for bad_key in ("LD_PRELOAD ", "", "A=B", "键", "A.B"):
            code, out = self._put_env({bad_key: "x"})
            self.assertEqual(code, 400, f"key={bad_key!r}: {out}")

    def test_env_key_grammar_manifest_level(self):
        bad = docker_manifest(runtime={"engine": "docker",
                                       "image": "af-synthetic/stub:0.1.0",
                                       "env": {"LD_PRELOAD ": "x"}})
        with self.assertRaises(ManifestError):
            packs.validate_manifest(bad)

    def test_ordinary_key_allowed(self):
        code, out = self._put_env({"AF_STUB_FLAG": "1"})
        self.assertEqual(code, 200, out)


class SyntheticPlaceholderSupplyChainTest(unittest.TestCase):
    """S3b-3（第二项安全评审）：合成镜像供应链面收口——占位条目全部带
    synthetic_placeholder（无 override 拒装，R-O3-2）；占位派生引擎发射带
    --pull=never（e2e 用本地构建打标镜像，永不外拉公共 registry）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_all_placeholder_entries_flagged(self):
        from atlasfabric_gateway import packs as packs_mod
        for pid in ("llm.stub-docker", "llm.ninfer", "llm.darwin-stub"):
            entry = next((e for e in packs_mod.load_catalog()
                          if e["pack_id"] == pid), None)
            self.assertIsNotNone(entry, pid)
            self.assertIs(entry.get("synthetic_placeholder"), True, pid)

    def test_launcher_pull_never_for_placeholder_derived(self):
        # RED 面：占位派生 spec（synthetic_placeholder: true）→ run 带
        # --pull=never；普通 docker spec 不带（用户自管镜像语义）
        import tempfile
        from pathlib import Path as _Path
        from tests.test_block9_s4_docker_engine import FakeRunner, _HealthyManager
        from atlasfabric_gateway import config as _config

        def script(argv):
            cmd = argv[1] if len(argv) > 1 else ""
            if cmd == "version":
                return (0, "24.0.0\n", "")
            if cmd == "inspect":
                return (1, "", "Error: No such object: x")
            if cmd == "run":
                return (0, "abc123def4567890\n", "")
            return (0, "", "")

        with tempfile.TemporaryDirectory() as td:
            root = _Path(td) / "afroot"
            _config.load_root(root)
            base = {"type": "docker", "image": "af-synthetic/stub:0.1.0",
                    "models": ["m"], "port": 28700, "gpu_role": "none",
                    "ready_timeout": 2}
            runner1 = FakeRunner(script)
            mgr1 = _HealthyManager(root, runner=runner1)
            mgr1.start("e1", {**base, "synthetic_placeholder": True})
            run_argv = next(c for c in runner1.calls if c[1] == "run")
            self.assertIn("--pull=never", run_argv)
            runner2 = FakeRunner(script)
            mgr2 = _HealthyManager(root, runner=runner2)
            # S3c-5 后：无旗标控制面须用非保留命名空间镜像
            mgr2.start("e2", dict(base, port=28701,
                                  image="registry.example.com/eng:1"))
            run_argv2 = next(c for c in runner2.calls if c[1] == "run")
            self.assertNotIn("--pull=never", run_argv2)

    def test_bridge_propagates_placeholder_flag(self):
        # 占位条目经 override 安装后，落 engines.json 的 spec 携带
        # synthetic_placeholder（发射期据此加 --pull=never）
        from atlasfabric_gateway import packs as packs_mod
        entry = next(e for e in packs_mod.load_catalog()
                     if e["pack_id"] == "llm.stub-docker")
        spec = packs_mod.build_engine_spec(
            entry["manifest"], engine_id="llm.stub-docker", port=9000,
            image_override="af-synthetic/custom:1",
            synthetic_placeholder=entry.get("synthetic_placeholder") is True)
        self.assertIs(spec.get("synthetic_placeholder"), True)

    def test_spec_placeholder_flag_shape(self):
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0,
                          "engines": {"e1": docker_spec(
                              synthetic_placeholder="yes")}})
        self.assertEqual(code, 400, out)
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0,
                          "engines": {"e1": docker_spec(
                              synthetic_placeholder=True)}})
        self.assertEqual(code, 200, out)


class DenylistEntryNormalizationTest(unittest.TestCase):
    """S3d-3：denylist 条目比较前各自 realpath（平台无谓——macOS 别名
    /var/run→/private/var/run 同族）。"""

    def test_denylist_entry_resolved_before_compare(self):
        import tempfile
        from unittest import mock
        from atlasfabric_gateway import engines as engines_mod
        with tempfile.TemporaryDirectory() as td:
            real = Path(td) / "secrets"
            real.mkdir()
            alias = Path(td) / "alias"
            alias.symlink_to(real)
            # 条目给别名（symlink 形），host 给真实目录——条目归一后才命中
            with mock.patch.object(engines_mod, "_SYSTEM_DIR_DENYLIST",
                                   (str(alias),)):
                issues = engines_mod.bind_mount_host_issues(str(real))
            self.assertTrue(any("system directory" in i for i in issues),
                            issues)

    def test_env_error_no_key_echo(self):
        # S3d-5：env 错误不回显原始键串（日志注入/泄漏面）——只报字段名
        # + 坏键计数 + 期望文法
        gw = GatewayFixture()
        base = gw.base_url
        try:
            code, out = call(f"{base}/admin/engines", "PUT",
                             {"expected_revision": 0,
                              "engines": {"e1": docker_spec(
                                  env={"BAD\nKEY": "x"})}})
            self.assertEqual(code, 400, out)
            blob = repr(out)
            self.assertNotIn("BAD", blob, out)
            self.assertNotIn("\\n", blob.replace("\\\\n", ""), out)
        finally:
            gw.stop()
            gw.cleanup()


class PullPolicyFieldTest(unittest.TestCase):
    """S3e-2(a)：spec 持久字段 pull_policy——仅接受 "never"（发射 no-pull
    三重判据之一：旗标 OR 保留命名空间 OR 持久字段）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_pull_policy_never_writable(self):
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": 0,
                          "engines": {"e1": docker_spec(pull_policy="never")}})
        self.assertEqual(code, 200, out)

    def test_pull_policy_other_values_400(self):
        for bad in ("always", "missing", True, 1):
            code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                             {"expected_revision": 0,
                              "engines": {"e1": docker_spec(pull_policy=bad)}})
            self.assertEqual(code, 400, f"{bad}: {out}")

    def test_bridge_placeholder_spec_persists_pull_policy(self):
        from atlasfabric_gateway import packs as packs_mod
        entry = next(e for e in packs_mod.load_catalog()
                     if e["pack_id"] == "llm.stub-docker")
        spec = packs_mod.build_engine_spec(
            entry["manifest"], engine_id="llm.stub-docker", port=9000,
            image_override="af-synthetic/custom:1",
            synthetic_placeholder=True)
        self.assertEqual(spec.get("pull_policy"), "never")


class DockerEnvBridgeBoundaryTest(unittest.TestCase):
    def test_bridge_env_channel_same_boundary(self):
        # manifest→spec 桥的 env 通道经 install worker 同一 _validate_engines
        # 校验：保护键 manifest 装配即拒（engine_spec_invalid），不落 engines.json
        import time
        from unittest import mock
        from atlasfabric_gateway import packs as packs_mod
        entry = {"pack_id": "llm.stub-docker", "display_name": "x",
                 "summary": "x", "capability": "llm", "builtin": True,
                 "risk_level": "low",
                 "manifest": docker_manifest(runtime={
                     "engine": "docker",
                     "image": "af-synthetic/placeholder:0.0.0",
                     "env": {"CUDA_VISIBLE_DEVICES": "0"}})}
        gw = GatewayFixture()
        base = gw.base_url
        try:
            call(f"{base}/admin/keys", "PUT",
                 {"expected_revision": 0,
                  "keys": [{"id": "t", "key": "gw-pack-key"}]})
            with mock.patch.object(packs_mod, "load_catalog",
                                   return_value=[entry]):
                code, out = call(f"{base}/admin/packs/install", "POST",
                                 {"pack_id": "llm.stub-docker",
                                  "image_override": "af-synthetic/custom:1"})
            self.assertEqual(code, 202, out)
            deadline = time.time() + 10
            rec = None
            while time.time() < deadline:
                _, status = call(f"{base}/admin/packs/status")
                rec = next((r for r in status["packs"]
                            if r["pack_id"] == "llm.stub-docker"), None)
                if rec and rec.get("stage") in ("installed", "failed"):
                    break
                time.sleep(0.2)
            self.assertEqual(rec["stage"], "failed", rec)
            self.assertEqual(rec["reason"], "engine_spec_invalid", rec)
            _, engines = call(f"{base}/admin/engines")
            self.assertNotIn("llm.stub-docker", engines["engines"])
        finally:
            gw.stop()
            gw.cleanup()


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


class ContainerPortValidationTest(unittest.TestCase):
    """块13 #8：container_port 写路径校验（可选；int∈[1,65535]；bool 拒；
    容器侧端口不入宿主冲突表）。"""

    def _issues(self, spec_over):
        from atlasfabric_gateway.server import _validate_engines
        spec = {"type": "docker", "image": "img:1", "models": ["m"],
                "port": 20001, "gpu_role": "none"}
        spec.update(spec_over)
        return _validate_engines({"e1": spec})

    def test_valid_container_port_accepted(self):
        self.assertEqual(self._issues({"container_port": 9000}), [])

    def test_out_of_range_and_bool_rejected(self):
        for bad in (0, 65536, -1, True, "9000"):
            with self.subTest(bad=bad):
                issues = self._issues({"container_port": bad})
                self.assertTrue(any("container_port" in x for x in issues))

    def test_container_port_not_in_host_conflict_table(self):
        # 两引擎同 container_port、宿主 port 不同 → 无冲突（容器内侧独立）
        from atlasfabric_gateway.server import _validate_engines
        engines = {
            "a": {"type": "docker", "image": "img:1", "models": ["ma"],
                  "port": 20001, "gpu_role": "none", "container_port": 9000},
            "b": {"type": "docker", "image": "img:2", "models": ["mb"],
                  "port": 20002, "gpu_role": "none", "container_port": 9000},
        }
        self.assertEqual(_validate_engines(engines), [])


if __name__ == "__main__":
    unittest.main()
