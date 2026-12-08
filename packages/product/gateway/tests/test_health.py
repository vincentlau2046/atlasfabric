# 上游健康周期探测（0.1.9 C）：TCP 探活（云/本地同规则）、ok/down/unbound/disabled
# 状态机、失败指数退避；探测在独立线程，绝不阻塞转发路径与启动。
import json
import socket
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

from atlasfabric_gateway import config
from atlasfabric_gateway.health import UpstreamHealthMonitor, probe_tcp

PROF = {"kind": "cloud", "models": ["demo-model"], "credential_ref": None,
        "ingress": {"openai": True, "anthropic": True}, "enabled": True,
        "source": "user", "note": ""}
BND = {"host_scope": "this-host", "openai_base_url": "http://127.0.0.1:9"}


def _seed(root, profiles, bindings):
    config.write_profiles(root, profiles, config.read_profiles(root)["revision"])
    config.write_bindings(root, bindings, config.read_bindings(root)["revision"])


class ProbeTcpTest(unittest.TestCase):
    def test_listening_socket_ok(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(8)
        port = srv.getsockname()[1]
        # Mac 验收 F3（darwin 时序敏感）：accept 由后台线程消化——backlog=1
        # 且从不 accept 时，第二次连接在 macOS 可被拒（accept 队列行为差异）；
        # 探活语义是「端口在听」，与是否有人 accept 无关（产品无恙，测试侧修）。
        accepting = threading.Event()

        def _accept_loop():
            accepting.set()
            try:
                while True:
                    conn, _ = srv.accept()
                    conn.close()
            except OSError:
                pass  # srv.close() 后 accept 抛错即退出（daemon）

        threading.Thread(target=_accept_loop, daemon=True).start()
        accepting.wait(2.0)
        try:
            self.assertTrue(probe_tcp(f"http://127.0.0.1:{port}", timeout=2.0))
            # TCP 探活不区分 scheme（https 默认端口规则不影响显式端口）
            self.assertTrue(probe_tcp(f"https://127.0.0.1:{port}", timeout=2.0))
        finally:
            srv.close()

    def test_closed_port_down(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        port = srv.getsockname()[1]
        srv.close()
        self.assertFalse(probe_tcp(f"http://127.0.0.1:{port}", timeout=2.0))

    def test_unparsable_base_down_not_raise(self):
        self.assertFalse(probe_tcp("not-a-url", timeout=1.0))
        self.assertFalse(probe_tcp("", timeout=1.0))


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    @staticmethod
    def _prof(enabled=True):
        p = dict(PROF)
        p["enabled"] = enabled
        return p

    def test_snapshot_states_before_probe(self):
        _seed(self.root,
              {"ok": self._prof(), "off": self._prof(False), "loose": self._prof()},
              {"ok": dict(BND)})
        mon = UpstreamHealthMonitor(self.root, interval_s=60)
        rows = {r["id"]: r for r in mon.snapshot()}
        # 块1 T5：未测 = 待探测（不冒充已测失败）
        self.assertEqual(rows["ok"]["state"], "pending")
        self.assertIsNone(rows["ok"]["last_checked"])
        self.assertEqual(rows["off"]["state"], "disabled")
        self.assertEqual(rows["loose"]["state"], "unbound")  # 无 binding 占名不路由

    def test_pending_distinguished_from_probe_failed(self):
        # 块1 T5（审计 health 行）：「down 且无检查时间不等于已测失败」——
        # 待探测（pending，未测）与探测失败（down，已测）必须可区分。
        _seed(self.root, {"u": self._prof()},
              {"u": {"host_scope": "this-host", "openai_base_url": "http://h:9"}})
        mon = UpstreamHealthMonitor(self.root, interval_s=60,
                                    clock=lambda: 0, prober=lambda u, t: False)
        rows = {r["id"]: r for r in mon.snapshot()}
        self.assertEqual(rows["u"]["state"], "pending")   # 未测：待探测
        self.assertIsNone(rows["u"]["last_checked"])
        mon.probe_once()
        rows = {r["id"]: r for r in mon.snapshot()}
        self.assertEqual(rows["u"]["state"], "down")      # 已测失败
        self.assertIsNotNone(rows["u"]["last_checked"])

    def test_probe_once_ok_down_and_backoff(self):
        _seed(self.root,
              {"ok": self._prof(), "dead": self._prof()},
              {"ok": {"host_scope": "this-host", "openai_base_url": "http://h:5"},
               "dead": {"host_scope": "this-host", "openai_base_url": "http://h:9"}})
        clock = [1000.0]
        calls = []

        def prober(url, timeout):
            calls.append(url)
            return url.endswith(":5")

        mon = UpstreamHealthMonitor(self.root, interval_s=60,
                                    clock=lambda: clock[0], prober=prober)
        mon.probe_once()
        rows = {r["id"]: r for r in mon.snapshot()}
        self.assertEqual(rows["ok"]["state"], "ok")
        self.assertEqual(rows["dead"]["state"], "down")
        self.assertTrue(rows["ok"]["last_checked"])
        # 失败退避：dead 下次探测 = now + 2×interval；成功 = now + interval
        self.assertEqual(mon._state["dead"]["next_due"], 1120.0)
        self.assertEqual(mon._state["ok"]["next_due"], 1060.0)
        mon.probe_once()  # 未到期不重探
        self.assertEqual(len(calls), 2)
        clock[0] = 1130.0  # 双双到期
        mon.probe_once()
        self.assertEqual(len(calls), 4)
        self.assertEqual(mon._state["ok"]["fails"], 0)  # 成功即归零

    def test_backoff_capped_at_16x(self):
        _seed(self.root, {"dead": self._prof()},
              {"dead": {"host_scope": "this-host", "openai_base_url": "http://h:9"}})
        clock = [0.0]
        mon = UpstreamHealthMonitor(self.root, interval_s=60,
                                    clock=lambda: clock[0], prober=lambda u, t: False)
        for i in range(6):
            clock[0] = 1000.0 * (i + 1)
            mon.probe_once()
            self.assertEqual(mon._state["dead"]["fails"], i + 1)
        # 延迟序列 120/240/480/960/960/960：封顶 16×interval
        self.assertEqual(mon._state["dead"]["next_due"] - clock[0], 960.0)

    def test_prunes_stale_entries(self):
        _seed(self.root, {"gone": self._prof()}, {"gone": dict(BND)})
        mon = UpstreamHealthMonitor(self.root, interval_s=60,
                                    clock=lambda: 0, prober=lambda u, t: True)
        mon.probe_once()
        _seed(self.root, {}, {})
        mon.probe_once()  # 摘除发生在探测拍内（线程拍会带上）
        self.assertEqual(mon.snapshot(), [])
        self.assertNotIn("gone", mon._state)

    def test_probe_once_probes_due_entries_concurrently(self):
        # 终审 I14：一拍内到期条目并行探测——串行实现一个慢端点拖住整拍
        # （N×(timeout+2) 才出一拍），并行后一拍墙钟 ≈ 最慢单探。
        _seed(self.root, {"a": self._prof(), "b": self._prof()},
              {"a": dict(BND), "b": dict(BND)})
        mon = UpstreamHealthMonitor(self.root, interval_s=60)
        state = {"active": 0, "max_active": 0}
        lock = threading.Lock()

        def prober(base, timeout_s):
            with lock:
                state["active"] += 1
                state["max_active"] = max(state["max_active"], state["active"])
            time.sleep(0.15)
            with lock:
                state["active"] -= 1
            return True

        with mock.patch.object(mon, "_prober", prober):
            mon.probe_once()
        self.assertGreaterEqual(state["max_active"], 2)
        rows = {r["id"]: r for r in mon.snapshot()}
        self.assertEqual(rows["a"]["state"], "ok")
        self.assertEqual(rows["b"]["state"], "ok")

    def test_probe_once_survives_corrupt_config(self):
        _seed(self.root, {"ok": self._prof()}, {"ok": dict(BND)})
        (self.root / "config" / "profiles.json").write_text("{broken", encoding="utf-8")
        mon = UpstreamHealthMonitor(self.root, interval_s=60)
        mon.probe_once()  # 配置损坏不得炸探测线程
        with self.assertRaises(config.ConfigError):  # snapshot 如实暴露（HTTP 500 由上层定）
            mon.snapshot()

    def test_thread_probe_converges_and_stops(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        port = srv.getsockname()[1]
        _seed(self.root, {"live": self._prof()},
              {"live": {"host_scope": "this-host",
                        "openai_base_url": f"http://127.0.0.1:{port}"}})
        mon = UpstreamHealthMonitor(self.root, interval_s=1)
        mon.start()
        try:
            deadline = time.monotonic() + 8
            states = {}
            while time.monotonic() < deadline:
                states = {r["id"]: r["state"] for r in mon.snapshot()}
                if states.get("live") == "ok":
                    break
                time.sleep(0.1)
            self.assertEqual(states.get("live"), "ok")
        finally:
            mon.stop()
        self.assertFalse(mon._thread.is_alive())


class HealthConfigTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_default_60s_when_absent(self):
        self.assertEqual(config.read_health_config(self.root), {"interval_s": 60})

    def test_explicit_interval(self):
        (self.root / "config" / "health.json").write_text(
            json.dumps({"interval_s": 30}), encoding="utf-8")
        self.assertEqual(config.read_health_config(self.root), {"interval_s": 30})

    def test_invalid_interval_rejected(self):
        for bad in ('{"interval_s": 3}', '{"interval_s": 4000}',
                    '{"interval_s": "x"}', '{"interval_s": true}',
                    '{"nope": 1}'):
            (self.root / "config" / "health.json").write_text(bad, encoding="utf-8")
            with self.assertRaises(config.ConfigError):
                config.read_health_config(self.root)

    def test_empty_object_takes_default(self):
        (self.root / "config" / "health.json").write_text("{}", encoding="utf-8")
        self.assertEqual(config.read_health_config(self.root), {"interval_s": 60})


if __name__ == "__main__":
    unittest.main()


class ProbeBoundTest(unittest.TestCase):
    """安全评审 #6：单探墙钟上限 + 绑定身份归属。

    - socket timeout 不约束 getaddrinfo 与多地址尝试——慢端点不得拖住整个
      探测拍（超时判 down，迟到结果不发布）。
    - 健康结果归属于被探的端点：binding 变更后旧结果不得记在新端点头上看。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    @staticmethod
    def _prof():
        return {"kind": "cloud", "models": ["demo-model"], "credential_ref": None,
                "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                "source": "user", "note": ""}

    def test_slow_probe_bounded_wall_clock(self):
        config.write_profiles(self.root, {"slow": self._prof()},
                              config.read_profiles(self.root)["revision"])
        config.write_bindings(self.root, {"slow": {"host_scope": "this-host",
                                                   "openai_base_url": "http://h:9"}},
                              config.read_bindings(self.root)["revision"])
        mon = UpstreamHealthMonitor(self.root, interval_s=60, timeout_s=0.5,
                                    clock=lambda: 0,
                                    prober=lambda u, t: time.sleep(10) or True)
        t0 = time.monotonic()
        mon.probe_once()
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 5.0, f"probe_once blocked {elapsed:.1f}s")
        self.assertEqual(mon.snapshot()[0]["state"], "down")

    def test_binding_change_invalidates_stale_result(self):
        config.write_profiles(self.root, {"u": self._prof()},
                              config.read_profiles(self.root)["revision"])
        bnd = {"host_scope": "this-host", "openai_base_url": "http://old:1"}
        config.write_bindings(self.root, {"u": bnd},
                              config.read_bindings(self.root)["revision"])
        mon = UpstreamHealthMonitor(self.root, interval_s=60,
                                    clock=lambda: 1000.0,
                                    prober=lambda u, t: u.endswith("old:1"))
        mon.probe_once()
        self.assertEqual(mon.snapshot()[0]["state"], "ok")
        # binding 换端点：旧 ok 不得记在新端点头上（unverified → pending，即刻重探）
        config.write_bindings(self.root, {"u": {"host_scope": "this-host",
                                                "openai_base_url": "http://new:2"}},
                              config.read_bindings(self.root)["revision"])
        rows = mon.snapshot()
        self.assertEqual(rows[0]["state"], "pending")
        self.assertIsNone(rows[0]["last_checked"])
        mon.probe_once()  # 新端点即刻到期重探（不等退避/间隔）
        self.assertEqual([r for r in mon.snapshot()][0]["state"], "down")  # new:2 探活失败
