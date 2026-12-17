# 进程管理器 + 所有权账本（③-2 Task 2）：owned/foreign/stopped 三分类、
# spawn/停止/回滚、reconcile、显式收编。红线：AF 只对账本内进程发信号。
import json
import os
import socket
import signal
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
                                         pid_alive, port_owner)

STUB = str(Path(__file__).parent / "_stub_engine.py")

# 每测独立端口基址（含 pid 派生偏移）：防跨测/跨轮残留进程占用固定端口。
_PORT_BASE = 28900 + (os.getpid() % 2000) * 3
_counter = iter(range(1, 10 ** 6))


def fresh_port() -> int:
    # Q11R（0.1.46 CI 实证）：固定基址+计数器在跨模块泄漏 stub 时撞号
    # （EADDRINUSE → 引擎启动失败 502）。改 OS 实时探测空闲口——任何被占
    # 端口（含泄漏进程）一律跳过；探测-绑定残窗由 stub 侧重试不在此面。
    for _ in range(64):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]
        finally:
            s.close()
    raise RuntimeError("fresh_port: 64 次探测未得空闲端口（异常环境）")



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


def _pkill_stub_orphans() -> None:
    # 卫生：清掉历史失败轮次可能遗留的 stub 孤儿（模式钉死 stub 进程形态，
    # 无误伤面）。两种形态都要清：tests/_stub_engine.py 直跑（本文件 spec 默认）
    # 与 `-m atlasfabric_gateway._stub_engine`（包桥 launch_argv 形态，
    # packs_catalog.json）——后者漏杀曾致一次全套 4 个假失败（块9 O3 S10 记账）。
    subprocess.run(["pkill", "-f", "_stub_engine.py"], capture_output=True)
    subprocess.run(["pkill", "-f", "atlasfabric_gateway._stub_engine"],
                   capture_output=True)


def setUpModule():
    _pkill_stub_orphans()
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

    def test_switch_target_oserror_rolls_back_and_raises_start_failed(self):
        # S8（D7②）：目标 start 抛裸 OSError（可执行文件缺失——Popen 的
        # FileNotFoundError 是 OSError 子类）不得逃逸 switch：已停的 rolled
        # 引擎必须按既有回滚路径回拉，switch 以 StartFailed（engine_start_failed
        # + 回滚明细）收场。旧行为只捕 EngineOpError，OSError 直接穿出。
        p1, p2 = fresh_port(), fresh_port()
        s1 = spec(p1)
        s2 = spec(p2, argv=["/nonexistent/atlasfabric-no-such-bin", "--port", str(p2)])
        with TempRoot() as root:
            mgr = EngineManager(root)
            mgr.start("e1", s1)
            try:
                with self.assertRaises(StartFailed) as cm:
                    mgr.switch("e2", {"e1": s1, "e2": s2})
                self.assertEqual(cm.exception.code, "engine_start_failed")
                rollback = {r["engine"]: r["status"]
                            for r in cm.exception.extra["rollback"]}
                self.assertEqual(rollback.get("e1"), "succeeded")
                self.assertEqual(mgr.classify("e1", s1)[0], "owned")  # 已回拉
            finally:
                if mgr.classify("e1", s1)[0] == "owned":
                    mgr.stop("e1", s1)

    @staticmethod
    def _wait_port(port, timeout=10):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if port_owner(port) is not None:
                return
            time.sleep(0.1)
        raise AssertionError(f"stub 未在 {timeout}s 内监听 {port}")


class StubOrphanCleanupTest(unittest.TestCase):
    """块9 O3 S10：孤儿清理面钉住 `-m atlasfabric_gateway._stub_engine`
    形态（包桥 launch_argv）。RED 取证：清理面缺该模式时 -m 形态存活。"""

    def test_module_form_orphan_is_killed(self):
        port = fresh_port()
        proc = subprocess.Popen(
            [sys.executable, "-m", "atlasfabric_gateway._stub_engine",
             "--port", str(port)])
        try:
            time.sleep(0.5)  # exec 完成、cmdline 落定
            _pkill_stub_orphans()
            proc.wait(timeout=10)  # 仍存活即 TimeoutExpired → RED
            self.assertLess(proc.returncode, 0)  # 被信号终止（SIGTERM → -15）
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    unittest.main()
