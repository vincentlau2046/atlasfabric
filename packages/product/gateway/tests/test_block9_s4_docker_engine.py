# 块9 O3 S4：Docker 发射器（5b T2 + F-3/B5-15/B5-16 + F-C 收编；ledger §二 S4 +
# R-O3-1 gpu_role 映射）。红线：只处置 af-<engine_id> 自有容器（docker 命令恒以
# 名寻址、绝不通配）；进程发射路径行为零改动（R-O3-5，由既有引擎套件回归钉住）。
# runner 注入（默认 subprocess.run）——测试不依赖真 docker。
import json
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import config
from atlasfabric_gateway.engines import (DockerUnavailable, EngineManager,
                                         ForeignPort, StartFailed)


def docker_spec(port, **over):
    s = {"type": "docker", "image": "af-synthetic/stub:0.1.0",
         "models": ["m-docker"], "port": port, "gpu_role": "none",
         "ready_timeout": 3}
    s.update(over)
    return s


class FakeRunner:
    """docker CLI 桩：script(argv) → (rc, stdout, stderr) 或抛异常；记录全部调用
    （argv 与 kwargs——timeout 预算契约断言用）。"""

    def __init__(self, script):
        self.script = script
        self.calls = []
        self.call_kwargs = []

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        self.call_kwargs.append(dict(kw))
        out = self.script(argv)
        if isinstance(out, Exception):
            raise out
        rc, so, se = out
        return subprocess.CompletedProcess(argv, rc, stdout=so, stderr=se)


def rc_ok(stdout=""):
    return (0, stdout, "")


class _DockerTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def make_mgr(self, script, **kw):
        runner = FakeRunner(script)
        mgr = _HealthyManager(self.root, runner=runner, **kw)
        return mgr, runner

    def docker_script(self, *, running=False, exists=False, run_fail=None,
                      stop_fail=None):
        """有状态 docker 脚本：version/inspect/run/stop/rm 全覆盖。

        初始容器态由 running/exists 给定（start 测试缺省=无容器）；run 成功置
        存在+running，stop 成功置非 running，rm 成功移除——最小容器态机。
        run 按 run_fail（(rc, stderr)）失败且不改态；stop 按 stop_fail。"""

        state = {"exists": exists, "running": running}

        def script(argv):
            cmd = argv[1] if len(argv) > 1 else ""
            if cmd == "version":
                return rc_ok("24.0.0\n")
            if cmd == "inspect":
                if not state["exists"]:
                    return (1, "", f"Error: No such object: {argv[-1]}")
                if argv[argv.index("--format") + 1] == "{{.Id}}":
                    return rc_ok("abc123def4567890\n")
                return rc_ok(json.dumps({"Running": state["running"],
                                         "Status": "running"
                                         if state["running"] else "exited"}))
            if cmd == "run":
                if run_fail is not None:
                    return (run_fail[0], "", run_fail[1])
                state.update(exists=True, running=True)
                return rc_ok("abc123def4567890\n")
            if cmd == "stop":
                if stop_fail is not None:
                    return (stop_fail[0], "", stop_fail[1])
                state["running"] = False
                return rc_ok("af-e1\n")
            if cmd == "rm":
                state.update(exists=False, running=False)
                return rc_ok("af-e1\n")
            return rc_ok("")

        return script

    def iso_at(self, epoch):
        return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat(
            timespec="seconds")


class _HealthyManager(EngineManager):
    """就绪门直通（端口/HTTP 探活不依赖真容器——发射器行为单测的桩面）。"""

    def probe_health(self, spec, *, budget=None):
        return "healthy"


class StartTest(_DockerTestBase):
    def test_start_builds_expected_argv_and_ledger(self):
        port = 28491
        mgr, runner = self.make_mgr(self.docker_script())
        out = mgr.start("e1", docker_spec(port))
        self.assertEqual(out["status"], "started")
        run_argv = next(c for c in runner.calls if c[1] == "run")
        self.assertEqual(run_argv[:6],
                         ["docker", "run", "-d", "--name", "af-e1", "-p"])
        self.assertEqual(run_argv[6], f"{port}:{port}")
        self.assertEqual(run_argv[-1], "af-synthetic/stub:0.1.0")
        self.assertNotIn("--gpus", run_argv)
        entry = mgr.store.read()["engines"]["e1"]
        self.assertEqual(entry["container_id"], "abc123def4567890")
        self.assertEqual(entry["port"], port)

    def test_gpu_role_maps_to_gpus_all(self):
        # R-O3-1：exclusive/shared → --gpus all；none → 不带
        for role, expect in (("exclusive", True), ("shared", True),
                             ("none", False)):
            mgr, runner = self.make_mgr(self.docker_script())
            mgr.start("e1", docker_spec(28500, gpu_role=role))
            run_argv = next(c for c in runner.calls if c[1] == "run")
            self.assertEqual("--gpus" in run_argv, expect, role)
            if expect:
                self.assertEqual(run_argv[run_argv.index("--gpus") + 1], "all")

    def test_volumes_and_env_forwarded(self):
        # S3c-1：结构化 --mount（校验的字段=Docker 消费的字段，无位置参数
        # 切分歧义）；readonly 后缀随 ro；host 取实存目录（S3c-2 发射重检：
        # 缺省即拒）
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            host_dir = Path(td) / "data-m"
            host_dir.mkdir()
            mgr, runner = self.make_mgr(self.docker_script())
            spec = docker_spec(28501, volumes=[{"host": str(host_dir),
                                                "container": "/models",
                                                "ro": True}],
                               env={"AF_PORT": "x"})
            mgr.start("e1", spec)
            run_argv = next(c for c in runner.calls if c[1] == "run")
            self.assertIn("--mount", run_argv)
            self.assertEqual(
                run_argv[run_argv.index("--mount") + 1],
                f"type=bind,source={host_dir},target=/models,readonly")
            self.assertNotIn("-v", run_argv)
            self.assertIn("-e", run_argv)
            self.assertEqual(run_argv[run_argv.index("-e") + 1], "AF_PORT=x")

    def test_launch_time_bind_mount_recheck(self):
        # S3c-2（TOCTOU）：spec 校验合法后、发射前路径被换成
        # symlink→docker.sock → 发射重检拒（StartFailed 族，账本不落半态）
        import shutil as _shutil
        from atlasfabric_gateway import config as _config

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "afroot"
            _config.load_root(root)
            weights = Path(td) / "weights"
            weights.mkdir()
            runner = FakeRunner(self.docker_script(exists=False))
            mgr = _HealthyManager(root, runner=runner)
            spec = docker_spec(28521, volumes=[{"host": str(weights),
                                                "container": "/models"}])
            _shutil.rmtree(weights)
            weights.symlink_to("/var/run/docker.sock")
            with self.assertRaises(StartFailed) as cm:
                mgr.start("e1", spec)
            self.assertIn("docker.sock", cm.exception.detail)
            self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_pull_never_reserved_image_namespace(self):
        # S3c-5：no-pull 政策 = synthetic_placeholder 旗标 OR af-synthetic/
        # 保留命名空间（旧安装 spec 缺旗标也受保护）；正常镜像不受影响
        import tempfile
        from pathlib import Path as _Path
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
            base = {"type": "docker", "models": ["m"], "port": 28710,
                    "gpu_role": "none", "ready_timeout": 2}
            runner1 = FakeRunner(script)
            mgr1 = _HealthyManager(root, runner=runner1)
            mgr1.start("e1", {**base, "image": "af-synthetic/engine:9"})
            run1 = next(c for c in runner1.calls if c[1] == "run")
            self.assertIn("--pull=never", run1)  # 命名空间派生（无旗标）
            runner2 = FakeRunner(script)
            mgr2 = _HealthyManager(root, runner=runner2)
            mgr2.start("e2", {**base, "image": "registry.example.com/eng:1"})
            run2 = next(c for c in runner2.calls if c[1] == "run")
            self.assertNotIn("--pull=never", run2)


class DockerUnavailableTest(_DockerTestBase):
    def test_missing_cli_fail_visible(self):
        def script(argv):
            raise FileNotFoundError("docker")  # 任何 docker 调用：CLI 缺失

        mgr, runner = self.make_mgr(script)
        with self.assertRaises(DockerUnavailable) as cm:
            mgr.start("e1", docker_spec(28502))
        self.assertEqual(cm.exception.code, "docker_unavailable")
        self.assertEqual(cm.exception.http, 502)
        # fail-visible 不重试：classify/daemon 门失败即收场，不发起 run、不落账本
        self.assertTrue(all(c[1] != "run" for c in runner.calls))
        self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_daemon_down_fail_visible(self):
        # daemon 门：inspect/version 非零且非「对象不存在」→ docker_unavailable
        def script(argv):
            return (1, "", "Cannot connect to the Docker daemon")

        mgr, _ = self.make_mgr(script)
        with self.assertRaises(DockerUnavailable) as cm:
            mgr.start("e1", docker_spec(28503))
        self.assertEqual(cm.exception.code, "docker_unavailable")

    def test_daemon_gate_after_classify(self):
        # classify 可判定（容器不存在）而 daemon 不可达 → 启动前 _docker_alive 收场
        def script(argv):
            if argv[1] == "inspect":
                return (1, "", "Error: No such object: af-e1")
            return (1, "", "Cannot connect to the Docker daemon")

        mgr, runner = self.make_mgr(script)
        with self.assertRaises(DockerUnavailable):
            mgr.start("e1", docker_spec(28503))
        self.assertTrue(all(c[1] != "run" for c in runner.calls))

    def test_classify_unavailable_raises_docker_unavailable(self):
        def script(argv):
            if argv[1] == "inspect":
                raise FileNotFoundError("docker")
            return rc_ok("")

        mgr, _ = self.make_mgr(script)
        with self.assertRaises(DockerUnavailable):
            mgr.classify("e1", docker_spec(28504))


class ClassifyTest(_DockerTestBase):
    """docker 形态 classify：容器名三态（ledger S4）。"""

    def test_running_container_owned(self):
        mgr, _ = self.make_mgr(self.docker_script(running=True, exists=True))
        kind, who = mgr.classify("e1", docker_spec(28505))
        self.assertEqual((kind, who), ("owned", "af-e1"))

    def test_existing_not_running_stopped(self):
        mgr, _ = self.make_mgr(self.docker_script(running=False, exists=True))
        kind, who = mgr.classify("e1", docker_spec(28506))
        self.assertEqual((kind, who), ("stopped", None))

    def test_missing_container_port_free_stopped(self):
        mgr, _ = self.make_mgr(self.docker_script(exists=False))
        with mock.patch("atlasfabric_gateway.engines.port_owner",
                        return_value=None):
            kind, who = mgr.classify("e1", docker_spec(28507))
        self.assertEqual((kind, who), ("stopped", None))

    def test_missing_container_port_held_foreign(self):
        mgr, _ = self.make_mgr(self.docker_script(exists=False))
        with mock.patch("atlasfabric_gateway.engines.port_owner",
                        return_value=4242):
            kind, who = mgr.classify("e1", docker_spec(28508))
        self.assertEqual((kind, who), ("foreign", 4242))

    def test_missing_container_docker29_stderr_form(self):
        # S10 e2e 实证（docker 29.1.3）：inspect 无对象 stderr 为小写
        # 「error: no such object: …」（旧版「Error: No such object: …」）——
        # 三态判定须跨大小写漂移成立，不得误判 docker_unavailable。
        def script(argv):
            if argv[1] == "version":
                return rc_ok("29.1.3\n")
            if argv[1] == "inspect":
                return (1, "", f"error: no such object: {argv[-1]}")
            return rc_ok("")

        mgr, _ = self.make_mgr(script)
        with mock.patch("atlasfabric_gateway.engines.port_owner",
                        return_value=None):
            kind, who = mgr.classify("e1", docker_spec(28509))
        self.assertEqual((kind, who), ("stopped", None))


class RunFailureTest(_DockerTestBase):
    """F-C：docker run 中途失败 → StartFailed 族 + stderr 摘要 + 账本不落
    container_id（不落半态）。"""

    def test_run_failure_start_failed_no_ledger(self):
        # 前态：容器不存在（run 从未成功）——classify 不得误判 owned
        mgr, runner = self.make_mgr(self.docker_script(
            exists=False,
            run_fail=(1, "docker: Error response from daemon: "
                        "port is already allocated")))
        with self.assertRaises(StartFailed) as cm:
            mgr.start("e1", docker_spec(28509))
        self.assertIn("port is already allocated", cm.exception.detail)
        self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_run_failure_cli_missing_binary(self):
        def script(argv):
            if argv[1] == "inspect":
                return (1, "", "Error: No such object: af-e1")
            if argv[1] == "run":
                raise FileNotFoundError("docker")
            return rc_ok("")

        mgr, _ = self.make_mgr(script)
        with self.assertRaises(StartFailed):
            mgr.start("e1", docker_spec(28510))
        self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_ready_failure_rolls_back_container_and_ledger(self):
        # 就绪门失败（probe_health 恒非 healthy）→ 回滚容器 + 清账本
        class _Unhealthy(_HealthyManager):
            def probe_health(self, spec, *, budget=None):
                return "starting"

        runner2 = FakeRunner(self.docker_script())
        bad = _Unhealthy(self.root, runner=runner2)
        with self.assertRaises(StartFailed):
            bad.start("e1", docker_spec(28511))
        self.assertNotIn("e1", bad.store.read()["engines"])
        self.assertTrue(any(c[1] == "rm" for c in runner2.calls),
                        "就绪失败须回滚容器（rm）")


class StopTest(_DockerTestBase):
    def test_stop_sequence_and_ledger_clear(self):
        mgr, runner = self.make_mgr(self.docker_script())
        mgr.start("e1", docker_spec(28512))
        out = mgr.stop("e1", docker_spec(28512))
        self.assertEqual(out["status"], "stopped")
        stop_argv = next(c for c in runner.calls if c[1] == "stop")
        self.assertEqual(stop_argv, ["docker", "stop", "-t", "10", "af-e1"])
        self.assertTrue(any(c == ["docker", "rm", "af-e1"]
                            for c in runner.calls))
        self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_stop_cli_timeout_exceeds_stop_grace(self):
        # S10 隔离 docker e2e 实证（docker 29.1.3）：PID 1 未装 SIGTERM 处理
        # 的容器（python http.server 等）忽略 SIGTERM → docker stop 恒吃满
        # -t 10 grace（实测 10.17s）——CLI 子进程预算必须留出 grace 余量，
        # 否则停止恒以 docker_stop_failed 502 收场（容器实际终被 SIGKILL，
        # 网关却报失败）。
        mgr, runner = self.make_mgr(self.docker_script())
        mgr.start("e1", docker_spec(28512))
        mgr.stop("e1", docker_spec(28512))
        idx = next(i for i, c in enumerate(runner.calls) if c[1] == "stop")
        stop_timeout = runner.call_kwargs[idx].get("timeout")
        self.assertIsNotNone(stop_timeout)
        self.assertGreater(stop_timeout, 10,
                           "stop CLI 预算须 > -t 10 grace（grace 吃满 + 守护进程开销）")

    def test_stop_container_not_running_already_stopped(self):
        mgr, runner = self.make_mgr(self.docker_script(running=False,
                                                       exists=True))
        mgr.store.set_engine("e1", {"container_id": "abc", "port": 28513,
                                    "started_at": "2026-01-01T00:00:00+00:00"})
        out = mgr.stop("e1", docker_spec(28513))
        self.assertEqual(out["status"], "already_stopped")
        self.assertTrue(all(c[1] != "stop" for c in runner.calls))
        self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_stop_red_line_foreign_port_untouched(self):
        # 红线：名缺失 + 端口被非 AF 持有 → foreign 拒停，不发任何容器处置命令
        mgr, runner = self.make_mgr(self.docker_script(exists=False))
        with mock.patch("atlasfabric_gateway.engines.port_owner",
                        return_value=4242):
            with self.assertRaises(ForeignPort):
                mgr.stop("e1", docker_spec(28514))
        self.assertTrue(all(c[1] != "stop" and c[1] != "rm"
                            for c in runner.calls))

    def test_docker_commands_scoped_to_own_container_name(self):
        mgr, runner = self.make_mgr(self.docker_script())
        mgr.start("e1", docker_spec(28515))
        mgr.stop("e1", docker_spec(28515))
        addressed = []
        for c in runner.calls:
            if c[1] == "run":
                addressed.append(c[c.index("--name") + 1])  # run 尾参是镜像
            elif c[1] in ("inspect", "stop", "rm"):
                addressed.append(c[-1])
        self.assertTrue(addressed)
        for name in addressed:
            self.assertEqual(name, "af-e1",
                             f"docker 命令越出自有容器名空间: {name}")


class S3dLaunchSafetyTest(_DockerTestBase):
    """S3d：发射面安全第四批——两字段全量重检、canonical source、镜像归一。"""

    def test_launch_rejects_separator_fields_in_persisted_spec(self):
        # S3d-1：升级前旧 spec（绕过写侧校验的持久化形态）含分隔符/相对
        # container——发射面两字段全量校验拒（StartFailed 族）
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            host_dir = Path(td) / "data"
            host_dir.mkdir()
            runner = FakeRunner(self.docker_script(exists=False))
            mgr = _HealthyManager(self.root, runner=runner)
            bad_spec = docker_spec(28530, volumes=[
                {"host": str(host_dir), "container": "/mo:dels"}])
            with self.assertRaises(StartFailed):
                mgr.start("e1", bad_spec)
            self.assertNotIn("e1", mgr.store.read()["engines"])
            runner2 = FakeRunner(self.docker_script(exists=False))
            mgr2 = _HealthyManager(self.root, runner=runner2)
            rel_spec = docker_spec(28531, volumes=[
                {"host": str(host_dir), "container": "models"}])
            with self.assertRaises(StartFailed):
                mgr2.start("e1", rel_spec)

    def test_mount_source_canonicalized(self):
        # S3d-2：--mount source= 传 realpath 结果（校验对象=挂载对象，
        # 消除 symlink 差分）
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            real = Path(td) / "real"
            real.mkdir()
            link = Path(td) / "link"
            link.symlink_to(real)
            runner = FakeRunner(self.docker_script(exists=False))
            mgr = _HealthyManager(self.root, runner=runner)
            mgr.start("e1", docker_spec(28532, volumes=[
                {"host": str(link), "container": "/models"}]))
            run_argv = next(c for c in runner.calls if c[1] == "run")
            mount = run_argv[run_argv.index("--mount") + 1]
            self.assertIn(f"source={Path(td) / 'real'}", mount, mount)
            self.assertNotIn(str(link), mount, mount)

    def test_pull_never_registry_prefix_normalization(self):
        # S3d-4：镜像引用归一（剥 docker.io/ index.docker.io/、小写）后再查
        # 保留命名空间；正常镜像带 registry 前缀不受影响
        import tempfile
        from atlasfabric_gateway import config as _config
        from atlasfabric_gateway.engines import normalize_image_ref

        self.assertEqual(normalize_image_ref("docker.io/AF-Synthetic/x"),
                         "af-synthetic/x")
        self.assertEqual(normalize_image_ref("index.docker.io/af-synthetic/x"),
                         "af-synthetic/x")
        self.assertEqual(normalize_image_ref("registry.example.com/eng:1"),
                         "registry.example.com/eng:1")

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
            root = Path(td) / "afroot"
            _config.load_root(root)
            base = {"type": "docker", "models": ["m"], "port": 28720,
                    "gpu_role": "none", "ready_timeout": 2}
            for image, expect_pull in (
                    ("docker.io/af-synthetic/x", True),
                    ("index.docker.io/af-synthetic/x", True),
                    ("docker.io/library/alpine:3", False)):
                runner = FakeRunner(script)
                mgr = _HealthyManager(root, runner=runner)
                mgr.start("e1", {**base, "image": image})
                run_argv = next(c for c in runner.calls if c[1] == "run")
                self.assertEqual("--pull=never" in run_argv, expect_pull,
                                 image)


class S3eLaunchSafetyTest(_DockerTestBase):
    """S3e：安全评审第七批——序列化值校验 + no-pull 政策持久化/归一收全。"""

    def test_mount_field_issue_checked_on_serialized_values(self):
        # S3e-1：mount_field_issue 对最终序列化的 source（realpath 结果）与
        # target 各跑一遍——symlink 指向名字含 `,` 的目录即拒（校验对象=
        # 最终序列化值，消除 realpath 引入的新差分）
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            weird = Path(td) / "weird,dir"
            weird.mkdir()
            link = Path(td) / "clean-link"
            link.symlink_to(weird)
            runner = FakeRunner(self.docker_script(exists=False))
            mgr = _HealthyManager(self.root, runner=runner)
            spec = docker_spec(28540, volumes=[{"host": str(link),
                                                "container": "/models"}])
            with self.assertRaises(StartFailed) as cm:
                mgr.start("e1", spec)
            self.assertIn(",", cm.exception.detail)
            self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_pull_policy_persisted_field_triple(self):
        # S3e-2(a)：发射 no-pull = 旗标 OR 保留命名空间 OR 持久字段三重——
        # 旗标被剥离后持久字段仍生效
        import tempfile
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
            root = Path(td) / "afroot"
            _config.load_root(root)
            base = {"type": "docker",
                    "image": "registry.example.com/eng:1",  # 非保留命名空间
                    "models": ["m"], "port": 28730, "gpu_role": "none",
                    "ready_timeout": 2}
            runner = FakeRunner(script)
            mgr = _HealthyManager(root, runner=runner)
            mgr.start("e1", {**base, "pull_policy": "never"})  # 旗标已剥
            run_argv = next(c for c in runner.calls if c[1] == "run")
            self.assertIn("--pull=never", run_argv)

    def test_image_ref_normalization_registry1_and_digest(self):
        # S3e-2(b)：归一补 registry-1.docker.io/ 前缀与 @digest 形式
        from atlasfabric_gateway.engines import normalize_image_ref
        self.assertEqual(normalize_image_ref("registry-1.docker.io/AF-Synthetic/x"),
                         "af-synthetic/x")
        self.assertEqual(normalize_image_ref("af-synthetic/x@sha256:abc"),
                         "af-synthetic/x")
        self.assertEqual(
            normalize_image_ref("registry-1.docker.io/af-synthetic/x@sha256:abc"),
            "af-synthetic/x")
        self.assertEqual(normalize_image_ref("registry.example.com/eng:1"),
                         "registry.example.com/eng:1")


class SwitchDockerTest(_DockerTestBase):
    def test_switch_to_docker_target_completes(self):
        # S4 收尾面：switch 返回字段按发射形态成形（容器形态带 container_id，
        # 不读 out["pid"]——进程形态契约不变）
        mgr, runner = self.make_mgr(self.docker_script(exists=False))
        out = mgr.switch("e2", {"e1": docker_spec(28519, models=["m1"]),
                                "e2": docker_spec(28520, models=["m2"])})
        self.assertEqual(out["status"], "started", out)
        self.assertEqual(out.get("container_id"), "abc123def4567890", out)


class ReconcileTest(_DockerTestBase):
    def test_orphan_running_container_adopted(self):
        mgr, _ = self.make_mgr(self.docker_script(running=True, exists=True))
        out = mgr.reconcile({"e1": docker_spec(28516)})
        self.assertTrue(any("adopted_orphan_container" in a
                            for a in out["actions"]), out)
        entry = mgr.store.read()["engines"]["e1"]
        self.assertEqual(entry["container_id"], "abc123def4567890")
        self.assertEqual(entry["port"], 28516)

    def test_stale_container_ledger_cleared(self):
        mgr, _ = self.make_mgr(self.docker_script(running=False, exists=True))
        mgr.store.set_engine("e1", {"container_id": "deadbeef", "port": 28517,
                                    "started_at": "2026-01-01T00:00:00+00:00"})
        out = mgr.reconcile({"e1": docker_spec(28517)})
        self.assertTrue(any("cleared_stale_container_ledger" in a
                            for a in out["actions"]), out)
        self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_confirmed_running_with_ledger(self):
        mgr, _ = self.make_mgr(self.docker_script(running=True, exists=True))
        mgr.store.set_engine("e1", {"container_id": "abc123def4567890",
                                    "port": 28518,
                                    "started_at": "2026-01-01T00:00:00+00:00"})
        out = mgr.reconcile({"e1": docker_spec(28518)})
        self.assertTrue(any("confirmed" in a for a in out["actions"]), out)
        self.assertIn("e1", mgr.store.read()["engines"])


class ContainerPortTest(_DockerTestBase):
    """块13 #8（收官审计，O3 :147c 延窗）：spec 侧 container_port 表达——
    真镜像（固定内部端口）接入通道：发射 `-p <spec.port>:<container_port>`
    （缺省=spec.port 零行为变化）。"""

    def test_container_port_maps_publish_right_side(self):
        port, container_port = 28491, 9000
        mgr, runner = self.make_mgr(self.docker_script())
        out = mgr.start("e1", docker_spec(port, container_port=container_port))
        self.assertEqual(out["status"], "started")
        run_argv = next(c for c in runner.calls if c[1] == "run")
        self.assertEqual(run_argv[6], f"{port}:{container_port}")

    def test_container_port_absent_defaults_spec_port(self):
        port = 28491
        mgr, runner = self.make_mgr(self.docker_script())
        mgr.start("e1", docker_spec(port))
        run_argv = next(c for c in runner.calls if c[1] == "run")
        self.assertEqual(run_argv[6], f"{port}:{port}")  # 缺省零行为变化
