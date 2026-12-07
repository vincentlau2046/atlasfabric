# 进程管理器 + 所有权账本（③-2 Task 2）：owned/foreign/stopped 三分类、
# spawn/停止/回滚、reconcile、显式收编。红线：AF 只对账本内进程发信号。
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock
import urllib.request
from pathlib import Path

from atlasfabric_gateway import config
from atlasfabric_gateway.engines import (EngineManager, EngineOpError, ProbeError,
                                         StartFailed, StateStore,
                                         _DockerLauncher, pid_alive, port_owner)

STUB = str(Path(__file__).parent / "_stub_engine.py")

def fresh_port() -> int:
    # Ask the OS for a currently free loopback port; never kill a port's owner.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def spec(port: int, argv=None, **over):
    s = {"type": "vllm", "models": ["stub-model"], "port": port,
         "gpu_role": "exclusive",
         "launch": {"argv": argv or [sys.executable, STUB, str(port), "healthy"]},
         "ready_timeout": 10}
    s.update(over)
    return s


class TempRoot:
    def __enter__(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)
        return self.root

    def __exit__(self, *a):
        self._tmp.cleanup()


class EngineManagerTest(unittest.TestCase):
    def test_start_stop_full_lifecycle(self):
        port = fresh_port()
        s = spec(port)
        with TempRoot() as root:
            mgr = EngineManager(root)
            out = mgr.start("e1", s)
            self.assertEqual(out["status"], "started")
            self.assertTrue(pid_alive(out["pid"]))
            self.assertEqual(mgr.classify("e1", s)[0], "owned")
            self.assertEqual(mgr.probe_health(s), "healthy")
            stopped = mgr.stop("e1", s)
            self.assertEqual(stopped["status"], "stopped")
            self.assertEqual(mgr.classify("e1", s)[0], "stopped")
            self.assertIsNone(port_owner(port))
            self.assertNotIn("e1", StateStore(root).read()["engines"])

    def test_stop_when_never_started(self):
        s = spec(fresh_port())
        with TempRoot() as root:
            mgr = EngineManager(root)
            self.assertEqual(mgr.stop("e1", s)["status"], "already_stopped")

    def test_start_refuses_foreign_port_without_signal(self):
        port = fresh_port()
        s = spec(port)
        # 外部进程占住声明端口：start 409 语义（ForeignPort），且对该进程零信号
        with TempRoot() as root:
            foreign = subprocess.Popen(
                [sys.executable, STUB, str(port), "healthy"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True)
            try:
                self._wait_port(port)
                mgr = EngineManager(root)
                with self.assertRaises(Exception) as cm:
                    mgr.start("e1", s)
                self.assertEqual(getattr(cm.exception, "code", None), "engine_port_foreign")
                self.assertTrue(pid_alive(foreign.pid))  # 未被杀
                # foreign 引擎的 stop 也拒绝且零信号
                with self.assertRaises(Exception) as cm2:
                    mgr.stop("e1", s)
                self.assertEqual(getattr(cm2.exception, "code", None), "engine_port_foreign")
                self.assertTrue(pid_alive(foreign.pid))
            finally:
                if pid_alive(foreign.pid):
                    os.killpg(os.getpgid(foreign.pid), signal.SIGKILL)
                foreign.wait(timeout=5)

    def test_spawn_die_rolls_back_ledger(self):
        s = spec(fresh_port(), argv=[sys.executable, STUB, "0", "die"])
        with TempRoot() as root:
            mgr = EngineManager(root)
            with self.assertRaises(Exception) as cm:
                mgr.start("e1", s)
            self.assertEqual(getattr(cm.exception, "code", None), "engine_start_failed")
            self.assertNotIn("e1", StateStore(root).read()["engines"])

    def test_not_ready_timeout_rolls_back_and_kills(self):
        port = fresh_port()
        s = spec(port, argv=[sys.executable, STUB, str(port), "hang"], ready_timeout=1)
        with TempRoot() as root:
            mgr = EngineManager(root)
            with self.assertRaises(Exception) as cm:
                mgr.start("e1", s)
            self.assertEqual(getattr(cm.exception, "code", None), "engine_start_failed")
            self.assertNotIn("e1", StateStore(root).read()["engines"])

    def test_restart_reclassifies_owned(self):
        s = spec(fresh_port())
        with TempRoot() as root:
            mgr_a = EngineManager(root)
            out = mgr_a.start("e1", s)
            mgr_b = EngineManager(root)  # 模拟网关重启：全新实例同一 root
            self.assertEqual(mgr_b.classify("e1", s), ("owned", out["pid"]))
            mgr_b.stop("e1", s)

    def test_stale_ledger_cleared_by_reconcile(self):
        port = fresh_port()
        # 保证的死 pid：子进程退出且由同一 Popen 收尸（僵尸对 kill(pid,0) 算活）
        victim = subprocess.Popen([sys.executable, "-c", "import sys; sys.exit(0)"])
        victim.wait()
        dead_pid = victim.pid
        with TempRoot() as root:
            StateStore(root).write({"engines": {"e1": {"pid": dead_pid, "port": port,
                                                       "started_at": "x"}}})
            self.assertFalse(pid_alive(dead_pid))
            mgr = EngineManager(root)
            actions = mgr.reconcile({"e1": spec(port)})["actions"]
            self.assertTrue(any("cleared_stale_ledger" in a for a in actions),
                            f"actions={actions}")
            self.assertNotIn("e1", StateStore(root).read()["engines"])

    def test_adopt_explicit_ownership(self):
        port = fresh_port()
        s = spec(port)
        # 显式收编（人工动作）：外部进程占声明端口 → adopt 后 owned 可管理
        with TempRoot() as root:
            foreign = subprocess.Popen(
                [sys.executable, STUB, str(port), "healthy"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True)
            try:
                self._wait_port(port)
                mgr = EngineManager(root)
                out = mgr.adopt("e1", s)
                self.assertEqual(out["pid"], foreign.pid)
                self.assertEqual(mgr.classify("e1", s)[0], "owned")
                mgr.stop("e1", s)
            finally:
                if pid_alive(foreign.pid):
                    os.killpg(os.getpgid(foreign.pid), signal.SIGKILL)

    def test_sleep_and_wake_with_supported_engine(self):
        s = spec(fresh_port(), argv=None, sleep={"enabled": True})
        s["launch"]["argv"] = [sys.executable, STUB, str(s["port"]), "sleepy"]
        with TempRoot() as root:
            mgr = EngineManager(root)
            mgr.start("e1", s)
            out = mgr.sleep("e1", s)
            self.assertEqual(out["status"], "sleeping")
            self.assertEqual(StateStore(root).read().get("sleeping"), "e1")
            woken = mgr.wake("e1", s)
            self.assertEqual(woken["status"], "started")  # wake = 停 + 重部署（IF 语义）
            self.assertIsNone(StateStore(root).read().get("sleeping"))
            mgr.stop("e1", s)

    def test_probe_error_when_tools_missing(self):
        # 探针 fail-visible：归属无法判定时必须拒绝写操作，不得误判 stopped
        s = spec(fresh_port())
        with TempRoot() as root, mock.patch(
                "atlasfabric_gateway.engines.port_owner", side_effect=ProbeError("no tool")):
            mgr = EngineManager(root)
            with self.assertRaises(ProbeError):
                mgr.classify("e1", s)

    # ---- 评审修复回归（fresh-context review F1-F4 / M2） ----

    def test_view_during_start_does_not_clear_inflight_ledger(self):
        # F1：classify 纯读——start 就绪窗内并发视图/推理不得清账本，
        # 否则慢启动引擎（vLLM 数十秒 + 控制台 5s 轮询）必被降级 foreign 不可管理
        port = fresh_port()
        s = spec(port, argv=[sys.executable, STUB, str(port), "slowbind"], ready_timeout=15)
        with TempRoot() as root:
            mgr = EngineManager(root)
            box = {}

            def do_start():
                box["out"] = mgr.start("e1", s)

            t = threading.Thread(target=do_start)
            t.start()
            time.sleep(0.6)  # 账本已写、端口未绑（stub 1.5s 后才 bind）
            mid = mgr.view({"e1": s})
            self.assertEqual(mid["engines"]["e1"]["ownership"], "stopped")
            t.join(timeout=30)
            self.assertEqual(mgr.classify("e1", s)[0], "owned")  # 旧代码在此变 foreign
            mgr.stop("e1", s)

    def test_switch_to_foreign_target_409_without_stopping_running(self):
        # F2：switch 目标端口被外部持有 → 409 engine_port_foreign，
        # 且不得先停自有引擎再回滚（无谓中断）
        p1, p2 = fresh_port(), fresh_port()
        s1, s2 = spec(p1), spec(p2)
        with TempRoot() as root:
            mgr = EngineManager(root)
            mgr.start("e1", s1)
            ext = subprocess.Popen([sys.executable, STUB, str(p2), "healthy"],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   start_new_session=True)
            try:
                self._wait_port(p2)
                with self.assertRaises(EngineOpError) as cm:
                    mgr.switch("e2", {"e1": s1, "e2": s2})
                self.assertEqual(cm.exception.code, "engine_port_foreign")
                self.assertEqual(cm.exception.http, 409)
                self.assertEqual(mgr.classify("e1", s1)[0], "owned")  # e1 全程未动
            finally:
                os.killpg(os.getpgid(ext.pid), signal.SIGKILL)
                mgr.stop("e1", s1)

    def test_switch_to_running_owned_target_is_already_active(self):
        # F3：目标已 owned → 停其他自有 exclusive 后返回 already_active，
        # 不得走 start→already_running 502 回滚链
        p1, p2 = fresh_port(), fresh_port()
        s1, s2 = spec(p1), spec(p2)
        with TempRoot() as root:
            mgr = EngineManager(root)
            mgr.start("e1", s1)
            mgr.start("e2", s2)  # 双自有 exclusive（start 无排他闸，UI 可达状态）
            out = mgr.switch("e2", {"e1": s1, "e2": s2})
            self.assertEqual(out["status"], "already_active")
            self.assertEqual(mgr.classify("e1", s1)[0], "stopped")
            self.assertEqual(mgr.classify("e2", s2)[0], "owned")
            mgr.stop("e2", s2)

    def test_lifecycle_ops_during_switch_409(self):
        # F4：switch 进行中其他生命周期操作 → 409 concurrent_switch（不排队挂起）
        p1, p2 = fresh_port(), fresh_port()
        s1 = spec(p1)
        shang = spec(p2, argv=[sys.executable, STUB, str(p2), "hang"], ready_timeout=3)
        with TempRoot() as root:
            mgr = EngineManager(root)
            mgr.start("e1", s1)
            box = {}

            def do_switch():
                try:
                    box["sw"] = mgr.switch("eh", {"e1": s1, "eh": shang})
                except EngineOpError as exc:
                    box["sw_err"] = exc

            t = threading.Thread(target=do_switch)
            t.start()
            time.sleep(0.5)  # switch 已持锁进入就绪等待
            with self.assertRaises(EngineOpError) as cm:
                mgr.stop("e1", s1)
            self.assertEqual(cm.exception.code, "concurrent_switch")
            self.assertEqual(cm.exception.http, 409)
            t.join(timeout=30)
            self.assertIn("sw_err", box)  # hang 目标的 switch 以 StartFailed 收场
            mgr.stop("e1", s1)

    def test_start_rechecks_port_ownership_after_ready(self):
        # M2：就绪后端口归属被外部进程抢先 → 杀子进程+清账本，不返回虚假 started
        port = fresh_port()
        s = spec(port)
        with TempRoot() as root:
            mgr = EngineManager(root)
            with mock.patch("atlasfabric_gateway.engines.port_owner",
                            side_effect=[None, 424242]):  # classify(None) → 复查(他人)
                with self.assertRaises(EngineOpError) as cm:
                    mgr.start("e1", s)
            self.assertEqual(cm.exception.http, 502)
            self.assertNotIn("e1", StateStore(root).read()["engines"])
            self.assertIsNone(port_owner(port))  # 子进程已被杀

    @staticmethod
    def _wait_port(port, timeout=10):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if port_owner(port) is not None:
                return
            time.sleep(0.1)
        raise AssertionError(f"stub 未在 {timeout}s 内监听 {port}")


# ---- 0.1.10 Task 2：Docker 发射器（mock docker CLI，不依赖真 docker） ----

def dspec(port: int, **over):
    s = {"type": "ninfer", "models": ["docker-model"], "port": port,
         "gpu_role": "exclusive",
         "launch": {"runtime": "docker", "image": "af/stub:latest",
                    "container_port": 8000},
         "ready_timeout": 3}
    s.update(over)
    return s


class FakeDocker:
    """Stateful CLI double; no Docker daemon is used by these tests."""

    def __init__(self, container_id="a" * 64, run_rc=0, run_stderr=""):
        self.calls = []
        self.container_id = container_id
        self.run_rc = run_rc
        self.run_stderr = run_stderr
        self.present = True
        self.running = True
        self.auto_remove = False
        self.name = "af-e1"
        self.ports = {}
        self.labels = {}
        self.inspect_error = None
        self.start_error = None
        self.rm_error = None
        self.on_run = None

    def set_mapping(self, port, host="127.0.0.1"):
        self.ports = {"8000/tcp": [{"HostIp": host, "HostPort": str(port)}]}

    def __call__(self, *args, timeout=None):
        self.calls.append(args)
        def result(rc=0, out="", err=""):
            return subprocess.CompletedProcess(args, rc, out, err)

        command = args[0]
        if command in ("run", "create"):
            if self.run_rc:
                self.present = False
                return result(self.run_rc, err=self.run_stderr)
            self.name = args[args.index("--name") + 1]
            self.present = True
            self.running = command == "run"
            self.auto_remove = "--rm" in args
            host, port, target = args[args.index("-p") + 1].rsplit(":", 2)
            self.ports = {f"{target}/tcp": [{"HostIp": host, "HostPort": port}]}
            if "--label" in args:
                key, value = args[args.index("--label") + 1].split("=", 1)
                self.labels[key] = value
            if self.running and self.on_run:
                self.on_run()
            return result(out=self.container_id + "\n")
        if command == "inspect" or args[:2] == ("container", "inspect"):
            if self.inspect_error:
                return result(1, err=self.inspect_error)
            if not self.present:
                return result(1, err="Error: No such container: stub")
            return result(out=json.dumps([{"Id": self.container_id, "Name": f"/{self.name}",
                                           "State": {"Running": self.running},
                                           "Config": {"Labels": self.labels},
                                           "NetworkSettings": {"Ports": self.ports}}]))
        if command == "start":
            if self.start_error:
                return result(1, err=self.start_error)
            self.running = True
            if self.on_run:
                self.on_run()
            return result()
        if command == "stop":
            if not self.present:
                return result(1, err="Error: No such container: stub")
            self.running = False
            if self.auto_remove:
                self.present = False
            return result()
        if command == "rm":
            if self.rm_error:
                return result(1, err=self.rm_error)
            if not self.present:
                return result(1, err="Error: No such container: stub")
            self.present = self.running = False
            return result()
        raise AssertionError(f"unexpected Docker subcommand: {command}")


class DockerEngineTest(unittest.TestCase):
    def setUp(self):
        self._stubs = []  # (proc,) 需收尾的真 stub 子进程

    def tearDown(self):
        for proc in self._stubs:
            if pid_alive(proc.pid):
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                proc.wait(timeout=5)

    def _spawn_stub(self, port, mode="healthy"):
        proc = subprocess.Popen(
            [sys.executable, STUB, str(port), mode],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        self._stubs.append(proc)
        return proc

    def _wait_port(self, port, timeout=10):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if port_owner(port) is not None:
                return
            time.sleep(0.1)
        raise AssertionError(f"stub 未在 {timeout}s 内监听 {port}")

    def test_start_docker_runs_and_ledgers_container_id(self):
        port = fresh_port()
        s = dspec(port, launch={"runtime": "docker", "image": "af/ninfer:1.0",
                                "container_port": 8000,
                                "args": ["--model", "m"],
                                "volumes": [{"host": "/h", "container": "/c",
                                             "read_only": True}],
                                "env": {"K": "V"},
                                "docker_args": ["--gpus", "all"]})
        fake = FakeDocker()
        fake.on_run = lambda: self._spawn_stub(port)  # 容器"起"后宿主端口在听
        with TempRoot() as root, \
                mock.patch.object(_DockerLauncher, "_docker", fake):
            mgr = EngineManager(root)
            out = mgr.start("e1", s)
            self.assertEqual(out["status"], "started")
            self.assertEqual(out["container_id"], fake.container_id)
            entry = StateStore(root).read()["engines"]["e1"]
            self.assertEqual(fake.calls[0], (
                "create", "--name", "af-e1", "--label",
                f"org.atlasfabric.launch={entry['launch_token']}", "-p", f"127.0.0.1:{port}:8000",
                "--volume", "/h:/c:ro", "-e", "K=V", "--gpus", "all", "--",
                "af/ninfer:1.0", "--model", "m"))
            self.assertIn(("start", fake.container_id), fake.calls)
            self.assertEqual(entry["container_id"], fake.container_id)
            self.assertEqual(entry["runtime"], "docker")
            self.assertEqual(entry["port"], port)
            self.assertEqual(mgr.classify("e1", s)[0], "owned")
            self.assertEqual(mgr.probe_health(s), "healthy")
            # 重复 start → already_running 409（与进程形态同语义）
            with self.assertRaises(EngineOpError) as cm:
                mgr.start("e1", s)
            self.assertEqual(cm.exception.code, "engine_already_running")
            mgr.stop("e1", s)

    def test_stop_docker_uses_docker_stop_never_killpg(self):
        port = fresh_port()
        s = dspec(port)
        fake = FakeDocker()
        fake.on_run = lambda: self._spawn_stub(port)
        with TempRoot() as root, \
                mock.patch.object(_DockerLauncher, "_docker", fake), \
                mock.patch.object(EngineManager, "_kill_process_group") as kp:
            mgr = EngineManager(root)
            mgr.start("e1", s)
            fake.calls.clear()
            out = mgr.stop("e1", s)
            self.assertEqual(out["status"], "stopped")
            self.assertIn(("stop", "-t", "10", fake.container_id), fake.calls)
            kp.assert_not_called()  # 容器形态绝不走进程组信号（容器内 pid 非宿主 pid）
            self.assertNotIn("e1", StateStore(root).read()["engines"])

    def test_docker_missing_is_start_failed_fail_visible(self):
        import shutil
        s = dspec(fresh_port())
        real_which = shutil.which
        with TempRoot() as root, \
                mock.patch("shutil.which",
                           side_effect=lambda n: None if n == "docker"
                           else real_which(n)):
            mgr = EngineManager(root)
            with self.assertRaises(StartFailed):
                mgr.start("e1", s)
            self.assertNotIn("e1", StateStore(root).read()["engines"])
            # 不拖垮网关：管理器仍可用（无账本 + 端口空闲 → 无需 docker 即可判定）
            self.assertEqual(mgr.classify("e1", s)[0], "stopped")

    def test_classify_docker_states(self):
        port = fresh_port()
        s = dspec(port)
        fake = FakeDocker()
        with TempRoot() as root, \
                mock.patch.object(_DockerLauncher, "_docker", fake):
            mgr = EngineManager(root)
            # 无账本 + 端口空闲 → stopped（不经 docker）
            self.assertEqual(mgr.classify("e1", s), ("stopped", None))
            StateStore(root).set_engine(
                "e1", {"container_id": fake.container_id, "runtime": "docker",
                       "port": port, "started_at": "x"})
            # 账本容器 + inspect Running + 名和实际发布端口匹配 → owned
            fake.set_mapping(port)
            self.assertEqual(mgr.classify("e1", s)[0], "owned")
            # 容器已不存在且端口空闲 → stopped
            fake.present = False
            self.assertEqual(mgr.classify("e1", s), ("stopped", None))

    def test_classify_name_mismatch_is_foreign(self):
        # 评审红线：不能只看端口在听——inspect 名不匹配账本名 → 降级 foreign，零信号
        port = fresh_port()
        s = dspec(port)
        fake = FakeDocker()
        fake.name = "af-someone-else"
        with TempRoot() as root, \
                mock.patch.object(_DockerLauncher, "_docker", fake):
            mgr = EngineManager(root)
            StateStore(root).set_engine(
                "e1", {"container_id": fake.container_id, "runtime": "docker",
                       "port": port, "started_at": "x"})
            self._spawn_stub(port)  # 端口被占（非本容器回名）
            self._wait_port(port)
            kind, owner = mgr.classify("e1", s)
            self.assertEqual(kind, "foreign")
            self.assertTrue(pid_alive(owner))
            with self.assertRaises(EngineOpError) as cm:
                mgr.stop("e1", s)
            self.assertEqual(cm.exception.code, "engine_port_foreign")

    def test_run_partial_success_rolls_back_ledger(self):
        # run -d 返回了容器 id 但引擎未就绪 → rm -f（按名）+ 清账本 + StartFailed
        port = fresh_port()
        s = dspec(port, ready_timeout=1)
        fake = FakeDocker()  # on_run 无副作用：端口永不在听
        with TempRoot() as root, \
                mock.patch.object(_DockerLauncher, "_docker", fake):
            mgr = EngineManager(root)
            with self.assertRaises(StartFailed):
                mgr.start("e1", s)
            self.assertNotIn("e1", StateStore(root).read()["engines"])
            self.assertIn(("rm", "-f", fake.container_id), fake.calls)

    def test_run_nonzero_fails_with_stderr(self):
        port = fresh_port()
        s = dspec(port)
        fake = FakeDocker(run_rc=1, run_stderr="manifest unknown")
        with TempRoot() as root, \
                mock.patch.object(_DockerLauncher, "_docker", fake):
            mgr = EngineManager(root)
            with self.assertRaises(StartFailed) as cm:
                mgr.start("e1", s)
            self.assertIn("manifest unknown", cm.exception.detail)
            self.assertNotIn("e1", StateStore(root).read()["engines"])

    def _tracked_docker(self, mgr, fake, spec):
        fake.set_mapping(spec["port"])
        mgr.store.set_engine("e1", {"container_id": fake.container_id, "runtime": "docker",
                                     "port": spec["port"], "started_at": "x"})

    def test_stop_never_mutates_a_renamed_container(self):
        fake = FakeDocker()
        s = dspec(fresh_port())
        with TempRoot() as root, mock.patch.object(_DockerLauncher, "_docker", fake):
            mgr = EngineManager(root)
            self._tracked_docker(mgr, fake, s)
            fake.name = "unrelated-stub"
            with self.assertRaises(EngineOpError):
                mgr.stop("e1", s)
            self.assertFalse(any(c[0] in ("stop", "rm") for c in fake.calls))
            self.assertIn("e1", mgr.store.read()["engines"])

    def test_start_rollback_refuses_to_remove_when_name_changed(self):
        fake = FakeDocker()
        s = dspec(fresh_port())
        with TempRoot() as root, mock.patch.object(_DockerLauncher, "_docker", fake):
            mgr = EngineManager(root)
            with mock.patch.object(mgr, "_wait_ready", side_effect=lambda _: setattr(fake, "name", "renamed")):
                with self.assertRaises(StartFailed):
                    mgr.start("e1", s)
            self.assertFalse(any(c[0] in ("stop", "rm") for c in fake.calls))
            self.assertIn("e1", mgr.store.read()["engines"])

    def test_routing_requires_matching_ledger_and_loopback_publish(self):
        fake = FakeDocker()
        s = dspec(fresh_port())
        with TempRoot() as root, mock.patch.object(_DockerLauncher, "_docker", fake):
            mgr = EngineManager(root)
            self._tracked_docker(mgr, fake, s)
            with self.assertRaises(ProbeError) as drift:
                mgr.classify("e1", dict(s, port=fresh_port()))
            self.assertEqual(drift.exception.code, "engine_redeploy_required")
            fake.ports = {}
            with self.assertRaises(ProbeError):
                mgr.classify("e1", s)
            self.assertEqual(mgr.stop("e1", s)["status"], "stopped")

    def test_inspect_transport_failure_does_not_clear_ledger(self):
        fake = FakeDocker()
        s = dspec(fresh_port())
        with TempRoot() as root, mock.patch.object(_DockerLauncher, "_docker", fake):
            mgr = EngineManager(root)
            self._tracked_docker(mgr, fake, s)
            for detail in ("daemon unavailable", "permission denied"):
                with self.subTest(detail=detail):
                    with self.assertRaises(ProbeError) as cm:
                        fake.inspect_error = detail
                        mgr.reconcile({"e1": s})
                    self.assertIn(detail, cm.exception.detail)
                    self.assertIn("e1", mgr.store.read()["engines"])

    def test_reconcile_keeps_exited_container_until_verified_cleanup(self):
        fake = FakeDocker()
        s = dspec(fresh_port())
        with TempRoot() as root, mock.patch.object(_DockerLauncher, "_docker", fake):
            mgr = EngineManager(root)
            self._tracked_docker(mgr, fake, s)
            fake.running = False
            actions = mgr.reconcile({"e1": s})["actions"]
            self.assertTrue(actions[0].startswith("cleanup_pending: e1"))
            self.assertIn("e1", mgr.store.read()["engines"])
            self.assertEqual(mgr.stop("e1", s)["status"], "stopped")
            self.assertFalse(any(c[0] == "stop" for c in fake.calls))
            self.assertIn(("rm", fake.container_id), fake.calls)
            self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_stop_is_idempotent_when_container_already_removed(self):
        fake = FakeDocker()
        s = dspec(fresh_port())
        with TempRoot() as root, mock.patch.object(_DockerLauncher, "_docker", fake):
            mgr = EngineManager(root)
            self._tracked_docker(mgr, fake, s)
            fake.present = False
            self.assertEqual(mgr.stop("e1", s), {"status": "already_stopped"})
            self.assertNotIn("e1", mgr.store.read()["engines"])
            self.assertFalse(any(c[0] in ("stop", "rm") for c in fake.calls))

    def test_start_failure_after_create_removes_attributed_container(self):
        fake = FakeDocker()
        fake.start_error = "start refused by stub"
        s = dspec(fresh_port())
        with TempRoot() as root, mock.patch.object(_DockerLauncher, "_docker", fake):
            mgr = EngineManager(root)
            with mock.patch.object(mgr, "_wait_ready"):
                with self.assertRaisesRegex(StartFailed, fake.start_error):
                    mgr.start("e1", s)
            self.assertIn(("start", fake.container_id), fake.calls)
            self.assertFalse(fake.present)
            self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_failed_rollback_retains_container_id_and_error(self):
        fake = FakeDocker()
        fake.rm_error = "cleanup refused by stub"
        s = dspec(fresh_port())
        with TempRoot() as root, mock.patch.object(_DockerLauncher, "_docker", fake):
            mgr = EngineManager(root)
            with mock.patch.object(mgr, "_wait_ready", side_effect=StartFailed("not ready")):
                with self.assertRaisesRegex(StartFailed, "not ready.*cleanup refused"):
                    mgr.start("e1", s)
            self.assertEqual(mgr.store.read()["engines"]["e1"]["container_id"], fake.container_id)

    def test_stop_uses_process_ledger_after_spec_runtime_changes(self):
        s = dspec(fresh_port())
        with TempRoot() as root, \
                mock.patch("atlasfabric_gateway.engines.port_owner", return_value=4242), \
                mock.patch("atlasfabric_gateway.engines.pid_alive", return_value=True), \
                mock.patch.object(EngineManager, "_kill_process_group") as stop_process:
            mgr = EngineManager(root)
            mgr.store.set_engine("e1", {"pid": 4242, "port": s["port"]})
            self.assertEqual(mgr.stop("e1", s)["status"], "stopped")
            stop_process.assert_called_once_with(4242, grace=10)

    def test_docker_spec_cannot_adopt_a_host_pid(self):
        s = dspec(fresh_port())
        with TempRoot() as root, mock.patch("atlasfabric_gateway.engines.port_owner", return_value=4242):
            mgr = EngineManager(root)
            with self.assertRaisesRegex(EngineOpError, "Docker"):
                mgr.adopt("e1", s)
            self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_volume_host_path_expanduser(self):
        # catalog 约定 ~ 路径（零实例配置）；docker -v 需绝对路径 → 发射器展开
        port = fresh_port()
        s = dspec(port, launch={"runtime": "docker", "image": "af/x:1",
                                "container_port": 8000,
                                "volumes": [{"host": "~/w", "container": "/w"}]})
        fake = FakeDocker()
        fake.on_run = lambda: self._spawn_stub(port)
        with TempRoot() as root, \
                mock.patch.object(_DockerLauncher, "_docker", fake):
            mgr = EngineManager(root)
            mgr.start("e1", s)
            run_cmd = fake.calls[0]
            self.assertIn(os.path.expanduser("~/w") + ":/w", run_cmd)
            mgr.stop("e1", s)


if __name__ == "__main__":
    unittest.main()
