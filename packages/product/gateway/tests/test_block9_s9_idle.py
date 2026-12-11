# 块9 O3 S9：idle_timeout_s 到期归还（D7②）。F-B 采入：① stop 路径锁内复查
# 在途计数（有增量即本轮放弃，best-effort）；② 零流量起点写死——无 last_activity
# 自 started_at 起算。reaper 轻量定时线程随 GatewayServer 生命周期启停；测试直驱
# mgr.reap_idle_once + 注入时钟。数据面在途/活动记账（池路径+直连路径）经 HTTP 验证。
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import config
from atlasfabric_gateway.engines import EngineManager

from tests._harness import GatewayFixture, STUB_ENGINE, engine_spec, fresh_port
from tests.test_block9_s4_docker_engine import FakeRunner, docker_spec

CHAT = "/v1/chat/completions"
KEY = "sk-test-0000000000000000"
AUTH = {"Authorization": f"Bearer {KEY}"}


def call(url, method="GET", body=None, headers=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def iso_at(epoch):
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat(
        timespec="seconds")


class FakeClock:
    """可注入时钟（epoch 秒）：测试直控。"""

    def __init__(self, t=1_000_000.0):
        self.t = float(t)

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


class _IdleTestBase(unittest.TestCase):
    PORT = 28600

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)
        self.clock = FakeClock()

    def tearDown(self):
        self._tmp.cleanup()

    def make_mgr(self, script):
        runner = FakeRunner(script)
        mgr = _HealthyManager(self.root, runner=runner, clock=self.clock)
        return mgr, runner

    def seed_owned(self, mgr, eid="e1", *, started_ago=120.0):
        """账本播种 owned 容器（docker 形态——classify 走 inspect 桩，无真进程）。"""
        port = self.PORT
        mgr.store.set_engine(eid, {"container_id": "abc123def4567890",
                                   "port": port,
                                   "started_at": iso_at(self.clock.t - started_ago)})
        return docker_spec(port, idle_timeout_s=60)


def _idle_docker_script(*, stop_fails_first=False):
    """docker 桩：容器在场且 running；stop_fails_first=True 时首次 stop 失败
   （到期 stop 失败重试幂等用例），此后成功。"""
    state = {"stop_called": 0}

    def script(argv):
        cmd = argv[1] if len(argv) > 1 else ""
        if cmd == "version":
            return (0, "24.0.0\n", "")
        if cmd == "inspect":
            if argv[argv.index("--format") + 1] == "{{.Id}}":
                return (0, "abc123def4567890\n", "")
            return (0, json.dumps({"Running": True, "Status": "running"}), "")
        if cmd == "stop":
            state["stop_called"] += 1
            if stop_fails_first and state["stop_called"] == 1:
                return (1, "", "driver failed (first round fails)")
            return (0, "af-e1\n", "")
        if cmd == "rm":
            return (0, "af-e1\n", "")
        return (0, "", "")

    script.state = state
    return script


class _HealthyManager(EngineManager):
    def probe_health(self, spec, *, budget=None):
        return "healthy"


class ReaperTest(_IdleTestBase):
    def test_idle_due_stops_engine_and_returns_resources(self):
        # F-B 零流量口径：无 last_activity → 自 started_at 起算（120s 前 > 60s）
        mgr, runner = self.make_mgr(_idle_docker_script())
        spec = self.seed_owned(mgr)
        stopped = mgr.reap_idle_once({"e1": spec})
        self.assertEqual(stopped, ["e1"])
        self.assertTrue(any(c[1] == "stop" for c in runner.calls))
        self.assertTrue(any(c[1] == "rm" for c in runner.calls))
        self.assertNotIn("e1", mgr.store.read()["engines"])  # 显存/内存全归还

    def test_within_window_not_reaped(self):
        mgr, runner = self.make_mgr(_idle_docker_script())
        spec = self.seed_owned(mgr, started_ago=30.0)
        self.assertEqual(mgr.reap_idle_once({"e1": spec}), [])
        self.assertTrue(all(c[1] != "stop" for c in runner.calls))

    def test_without_idle_timeout_untouched(self):
        mgr, runner = self.make_mgr(_idle_docker_script())
        spec = self.seed_owned(mgr, started_ago=10 ** 6)
        spec.pop("idle_timeout_s")
        self.assertEqual(mgr.reap_idle_once({"e1": spec}), [])
        self.assertIn("e1", mgr.store.read()["engines"])

    def test_inflight_blocks_reap_until_release(self):
        # F-B ①：在途计数 > 0 → 本轮放弃；释放后下一轮归还
        mgr, runner = self.make_mgr(_idle_docker_script())
        spec = self.seed_owned(mgr)
        mgr.request_begin("e1")
        self.assertEqual(mgr.reap_idle_once({"e1": spec}), [])
        self.assertEqual(mgr.inflight_count("e1"), 1)
        mgr.request_end("e1")
        self.clock.advance(120.0)  # 请求完成即重记活动——空闲窗重新起算
        self.assertEqual(mgr.reap_idle_once({"e1": spec}), ["e1"])

    def test_recent_activity_defers_due(self):
        # 距 last_activity（30s 前的请求）未超窗口 → 不归还；窗口过后归还
        mgr, runner = self.make_mgr(_idle_docker_script())
        spec = self.seed_owned(mgr, started_ago=1000.0)
        self.clock.t -= 30.0   # 回到 30s 前
        mgr.note_activity("e1")  # 那时有请求（last_activity 打点）
        self.clock.t += 30.0   # 回到现在：距 last_activity 30s < 60s
        self.assertEqual(mgr.reap_idle_once({"e1": spec}), [])
        self.clock.advance(120.0)
        self.assertEqual(mgr.reap_idle_once({"e1": spec}), ["e1"])

    def test_stop_failure_retries_next_round_idempotent(self):
        # 到期 stop 失败：记账下轮重试幂等（账本不半落、引擎次轮再收）
        mgr, runner = self.make_mgr(_idle_docker_script(stop_fails_first=True))
        spec = self.seed_owned(mgr)
        self.assertEqual(mgr.reap_idle_once({"e1": spec}), [])  # 首轮 stop 失败
        self.assertIn("e1", mgr.store.read()["engines"])  # 账本未动
        self.assertEqual(mgr.reap_idle_once({"e1": spec}), ["e1"])  # 次轮成功

    def test_lifecycle_mutex_busy_skips_round(self):
        # 生命周期互斥被他线程持有（switch 进行中）→ reaper 本轮跳过，
        # 不 409 不排队阻塞
        mgr, _ = self.make_mgr(_idle_docker_script())
        spec = self.seed_owned(mgr)
        acquired = threading.Event()
        release = threading.Event()

        def holder():
            with mgr.lock:
                acquired.set()
                release.wait(5)

        t = threading.Thread(target=holder, daemon=True)
        t.start()
        self.assertTrue(acquired.wait(5))
        try:
            self.assertEqual(mgr.reap_idle_once({"e1": spec}), [])
        finally:
            release.set()
            t.join(timeout=5)

    def test_reaper_draining_protocol_ordering(self):
        # S9b-3：reaper 锁内置 draining 后、stop 完成前——新请求被拒
        mgr, runner = self.make_mgr(_idle_docker_script())
        spec = self.seed_owned(mgr)
        observed = {}
        real_stop = mgr.stop

        def spy_stop(eid, s):
            observed["begin_refused"] = mgr.request_begin(eid) is None
            return real_stop(eid, s)

        mgr.stop = spy_stop
        try:
            stopped = mgr.reap_idle_once({"e1": spec})
        finally:
            mgr.stop = real_stop
        self.assertEqual(stopped, ["e1"])
        self.assertTrue(observed["begin_refused"], observed)

    def test_generation_token_stale_end_noop(self):
        # S9b-4：request_begin 返回代际令牌；换代后旧请求 end 自动 no-op
        mgr, _ = self.make_mgr(_idle_docker_script())
        t1 = mgr.request_begin("e1")
        self.assertIsNotNone(t1)
        mgr._forget_runtime_counters("e1")  # 换代（stop→start 等价面）
        t2 = mgr.request_begin("e1")
        mgr.request_end("e1", t1)  # 旧代：no-op
        self.assertEqual(mgr.inflight_count("e1"), 1)
        mgr.request_end("e1", t2)
        self.assertEqual(mgr.inflight_count("e1"), 0)

    def test_concurrent_request_blocks_reap_atomically(self):
        # S9b-加1：reaper 预读（started_epoch）与原子转移之间的并发进入 →
        # 原子复查见在途增量 → 本轮放弃（不出现「查空→进入→仍被 stop」）
        mgr, runner = self.make_mgr(_idle_docker_script())
        spec = self.seed_owned(mgr)
        orig = mgr._started_epoch

        def spy(eid):
            mgr.request_begin(eid)  # 模拟两阶段之间的并发进入
            return orig(eid)

        mgr._started_epoch = spy
        try:
            self.assertEqual(mgr.reap_idle_once({"e1": spec}), [])
        finally:
            mgr._started_epoch = orig
        self.assertIn("e1", mgr.store.read()["engines"])

    def test_admission_generation_mismatch_refused(self):
        # S9b-加2：所有权门捕获代 ≠ 当前代（门与准入之间停后再启）→ 拒
        mgr, _ = self.make_mgr(_idle_docker_script())
        gen = mgr.current_generation("e1")
        mgr._forget_runtime_counters("e1")  # 换代（stop→start 等价面）
        self.assertIsNone(mgr.request_begin("e1", expected_generation=gen))
        self.assertIsNotNone(mgr.request_begin("e1",
                                               expected_generation=gen + 1))

    def test_reap_cooperative_cancel(self):
        # S9b-5：取消事件置位后，扫描中的 reaper 不再发起引擎 stop
        mgr, runner = self.make_mgr(_idle_docker_script())
        spec = self.seed_owned(mgr)
        cancel = threading.Event()
        cancel.set()
        stopped = mgr.reap_idle_once({"e1": spec}, cancelled=cancel)
        self.assertEqual(stopped, [])
        self.assertTrue(all(c[1] != "stop" for c in runner.calls))
        self.assertIn("e1", mgr.store.read()["engines"])


class ReaperWiringTest(unittest.TestCase):
    """reaper 随 GatewayServer 生命周期启停；间隔常量驱动。"""

    def setUp(self):
        self.gw = GatewayFixture()
        self.srv = self.gw.server

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_reaper_started_with_server_and_stopped_on_close(self):
        reaper = getattr(self.srv, "idle_reaper", None)
        self.assertIsNotNone(reaper)
        self.assertTrue(reaper.is_running())

    def test_reaper_stops_with_server_close(self):
        reaper = self.srv.idle_reaper
        self.gw.stop()
        self.assertFalse(reaper.is_running())

    def test_reaper_tick_drives_reap(self):
        # 手动驱动一拍：无 idle_timeout_s 引擎 → 无动作（既有测试零干扰面）
        actions = self.srv.idle_reaper.tick()
        self.assertEqual(actions, [])


class SpecValidationTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _put(self, engines):
        return call(f"{self.gw.base_url}/admin/engines", "PUT",
                    {"expected_revision": 0, "engines": engines})

    def test_valid_idle_timeout_writable(self):
        code, out = self._put({"e1": docker_spec(28601, idle_timeout_s=600)})
        self.assertEqual(code, 200, out)
        _, view = call(f"{self.gw.base_url}/admin/engines")
        self.assertEqual(view["engines"]["e1"]["idle_timeout_s"], 600)

    def test_invalid_idle_timeout_400(self):
        for bad in (0, -5, "soon", 1.5, True):
            code, out = self._put({"e1": docker_spec(28602,
                                                     idle_timeout_s=bad)})
            self.assertEqual(code, 400, out)


class DataPlaneAccountingTest(unittest.TestCase):
    """数据面在途/活动记账喂给 mgr：池路径 + 直连路径（S9 数据面钩子）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        self.srv = self.gw.server
        self.base = self.gw.base_url
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": KEY}]})
        self.port = fresh_port()
        self.mgr = self.srv.mgr

    def tearDown(self):
        try:
            call(f"{self.base}/admin/ops/reset", "POST")
        except Exception:
            pass
        self.gw.stop()
        self.gw.cleanup()

    def _start_stub(self, mode="healthy", model="stub-model", eid="e1"):
        # 数据面路由读 engines.json（config 域）——先 PUT 声明再启动
        spec = engine_spec(self.port, mode, models=[model])
        _, view = call(f"{self.base}/admin/engines")
        code, out = call(f"{self.base}/admin/engines", "PUT",
                         {"expected_revision": view["revision"],
                          "engines": {eid: spec}})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.base}/admin/engines/{eid}/start", "POST")
        self.assertEqual(code, 200, out)
        return spec

    def _spy_inflight(self):
        recorded = {"begin": [], "end": []}
        orig_begin, orig_end = self.mgr.request_begin, self.mgr.request_end

        def begin(eid, *a, **kw):
            recorded["begin"].append(eid)
            return orig_begin(eid, *a, **kw)

        def end(*a):
            recorded["end"].append(a[0])
            return orig_end(*a)

        self.mgr.request_begin, self.mgr.request_end = begin, end
        return recorded

    def _wait_inflight_zero(self, eid, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.mgr.inflight_count(eid) == 0:
                return
            time.sleep(0.05)
        self.fail("在途计数 5s 内未归零")

    def test_direct_request_feeds_accounting(self):
        self._start_stub()
        recorded = self._spy_inflight()
        code, out = call(f"{self.base}{CHAT}", "POST",
                         {"model": "stub-model", "messages": [{"role": "user",
                                                               "content": "hi"}]},
                         headers=AUTH)
        self.assertEqual(code, 200, out)
        self.assertEqual(recorded["begin"], ["e1"])
        self._wait_inflight_zero("e1")
        self.assertIn("e1", recorded["end"])
        self.assertIsNotNone(self.mgr.last_activity("e1"))

    def test_pool_request_feeds_accounting(self):
        self._start_stub()
        code, out = call(f"{self.base}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-loc": {
                              "enabled": True,
                              "strategy": "priority_failover",
                              "allowed_locations": ["local"],
                              "allow_cross_location": False,
                              "max_attempts": 3,
                              "deadline_ms": 60000,
                              "candidates": [{"id": "l1", "priority": 1,
                                              "kind": "local",
                                              "model_name": "stub-model"}]}}})
        self.assertEqual(code, 200, out)
        recorded = self._spy_inflight()
        code, out = call(f"{self.base}{CHAT}", "POST",
                         {"model": "fabric-loc",
                          "messages": [{"role": "user", "content": "hi"}]},
                         headers=AUTH)
        self.assertEqual(code, 200, out)
        self.assertEqual(recorded["begin"], ["e1"])
        self._wait_inflight_zero("e1")
        self.assertIn("e1", recorded["end"])
        self.assertIsNotNone(self.mgr.last_activity("e1"))

    # ---- S9b（第五批安全评审）：记账语义收口 ----

    def test_direct_exception_releases_inflight(self):
        # S9b-1：分支中途异常 → 计数归零（try/finally 恰一次释放）
        from atlasfabric_gateway import proxy as proxy_mod
        self._start_stub()
        self._spy_inflight()
        orig = proxy_mod.forward

        def boom(*a, **kw):
            raise RuntimeError("injected-forward-failure")

        proxy_mod.forward = boom
        try:
            try:
                call(f"{self.base}{CHAT}", "POST",
                     {"model": "stub-model", "messages": [{"role": "user",
                                                           "content": "hi"}]},
                     headers=AUTH, timeout=10)
            except Exception:
                pass  # 异常收场面（连接被服务端中止）
        finally:
            proxy_mod.forward = orig
        self._wait_inflight_zero("e1", timeout=10)

    def test_pool_rejected_attempt_no_accounting(self):
        # S9b-2：候选校验拒绝（畸形 /v1/messages → invalid_request）不触碰
        # 计数/last_activity（被拒请求不刷新 idle 计时）。注：池路径畸形体的
        # 信封形态（连接闭合而非 400 信封）系既有行为（S9b 前同面，与本记账
        # 语义无关）——本用例断言记账面。
        self._start_stub()
        code, out = call(f"{self.base}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-bad": {
                              "enabled": True,
                              "strategy": "priority_failover",
                              "allowed_locations": ["local"],
                              "allow_cross_location": False,
                              "max_attempts": 3,
                              "deadline_ms": 60000,
                              "candidates": [{"id": "l1", "priority": 1,
                                              "kind": "local",
                                              "model_name": "stub-model"}]}}})
        self.assertEqual(code, 200, out)
        try:
            code, out = call(f"{self.base}/v1/messages", "POST",
                             {"model": "fabric-bad", "messages": 123},
                             headers=AUTH, timeout=10)
        except Exception:
            pass  # 信封形态随响应路径而定——记账面断言如下
        self.assertIsNone(self.mgr.last_activity("e1"))
        self.assertEqual(self.mgr.inflight_count("e1"), 0)

    def test_draining_refusal_no_cooldown_next_candidate(self):
        # S9b-加4：draining 拒绝 = admitted=False 形态——run_attempts 释放
        # 半开声明并试下一候选（200 落云），不计失败尝试、不延长冷却
        from tests.test_bridge_http import _OPENAI_OK, BodyStub
        stub = BodyStub({"/v1/chat/completions": ("json", (200, _OPENAI_OK))})
        stub.start()
        try:
            self._start_stub()
            call(f"{self.base}/admin/profiles", "PUT",
                 {"expected_revision": 0,
                  "profiles": {"u1": {"kind": "cloud",
                                      "models": ["cloud-model"],
                                      "credential_ref": None,
                                      "ingress": {"openai": True,
                                                  "anthropic": True},
                                      "enabled": True, "source": "user",
                                      "note": ""}}})
            call(f"{self.base}/admin/bindings", "PUT",
                 {"expected_revision": 0,
                  "bindings": {"u1": {"openai_base_url": stub.base_url,
                                      "host_scope": "this-host"}}})
            code, out = call(f"{self.base}/admin/pools", "PUT",
                             {"expected_revision": 0,
                              "pools": {"fabric-mix": {
                                  "enabled": True,
                                  "strategy": "priority_failover",
                                  "allowed_locations": ["local", "cloud"],
                                  "allow_cross_location": True,
                                  "max_attempts": 3,
                                  "deadline_ms": 60000,
                                  "candidates": [
                                      {"id": "l1", "priority": 1,
                                       "kind": "local",
                                       "model_name": "stub-model"},
                                      {"id": "p2", "priority": 2,
                                       "kind": "profile", "profile": "u1",
                                       "model": "cloud-model"}]}}})
            self.assertEqual(code, 200, out)
            self.mgr._draining.add("e1")
            code, out = call(f"{self.base}{CHAT}", "POST",
                             {"model": "fabric-mix",
                              "messages": [{"role": "user", "content": "hi"}]},
                             headers=AUTH)
            self.assertEqual(code, 200, out)
            self.assertIn("bridge-ok", json.dumps(out), out)  # 下一候选实发
            _, dry = call(f"{self.base}/admin/pools/dry-run", "POST",
                          {"pool": "fabric-mix", "protocol": "openai"})
            reasons = {d["candidate_id"]: d["reason"]
                       for d in dry["decisions"]}
            self.assertNotEqual(reasons.get("l1"), "cooldown", dry)
        finally:
            stub.stop()

    def test_pool_attempt_exception_closes_response(self):
        # S9b-加3：池尝试异常退出 → finally 关掉已获取（或获取中途）的上游响应
        from atlasfabric_gateway import proxy as proxy_mod

        class FakeResp:
            def __init__(self):
                self.closed = False
                self.status = 200
                self.content_type = "application/json"

            def header(self, name):
                return None

            def close(self):
                self.closed = True

            def iter_chunks(self):
                raise RuntimeError("injected-pump-failure")

        self._start_stub()
        code, out = call(f"{self.base}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-loc": {
                              "enabled": True,
                              "strategy": "priority_failover",
                              "allowed_locations": ["local"],
                              "allow_cross_location": False,
                              "max_attempts": 3,
                              "deadline_ms": 60000,
                              "candidates": [{"id": "l1", "priority": 1,
                                              "kind": "local",
                                              "model_name": "stub-model"}]}}})
        self.assertEqual(code, 200, out)
        fake_resp = FakeResp()
        orig = proxy_mod.forward

        def forward_fake(*a, **kw):
            return fake_resp

        proxy_mod.forward = forward_fake
        try:
            try:
                call(f"{self.base}{CHAT}", "POST",
                     {"model": "fabric-loc",
                      "messages": [{"role": "user", "content": "hi"}]},
                     headers=AUTH, timeout=10)
            except Exception:
                pass  # 泵送异常面（腐坏防线 committed 收场/连接中止）
        finally:
            proxy_mod.forward = orig
        self.assertTrue(fake_resp.closed, "异常退出须关闭已获取的上游响应")
        self._wait_inflight_zero("e1", timeout=10)

    def test_draining_blocks_new_requests(self):
        # S9b-3：reaper 判停（draining 标记）→ request_begin 拒 → 池面按
        # 未就绪改道（local_not_ready）
        self._start_stub()
        self.mgr._draining.add("e1")
        code, out = call(f"{self.base}{CHAT}", "POST",
                         {"model": "stub-model", "messages": []},
                         headers=AUTH)
        self.assertEqual(code, 503, out)
        self.assertEqual(out.get("error"), "local_not_ready", out)
