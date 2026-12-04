# 进程管理器 + 所有权账本（③-2 Task 2）：owned/foreign/stopped 三分类、
# spawn/停止/回滚、reconcile、显式收编。红线：AF 只对账本内进程发信号。
import json
import os
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock
import urllib.request
from pathlib import Path

from atlasfabric_gateway import config
from atlasfabric_gateway.engines import (EngineManager, ProbeError, StateStore,
                                         pid_alive, port_owner)

STUB = str(Path(__file__).parent / "_stub_engine.py")

# 每测独立端口基址（含 pid 派生偏移）：防跨测/跨轮残留进程占用固定端口。
_PORT_BASE = 28900 + (os.getpid() % 2000) * 3
_counter = iter(range(1, 10 ** 6))


def fresh_port() -> int:
    return _PORT_BASE + next(_counter)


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


def setUpModule():
    # 卫生：清掉历史失败轮次可能遗留的 stub 孤儿（stub 文件名专属，无误伤面）
    subprocess.run(["pkill", "-f", "_stub_engine.py"], capture_output=True)
    time.sleep(0.3)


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

    @staticmethod
    def _wait_port(port, timeout=10):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if port_owner(port) is not None:
                return
            time.sleep(0.1)
        raise AssertionError(f"stub 未在 {timeout}s 内监听 {port}")


if __name__ == "__main__":
    unittest.main()
