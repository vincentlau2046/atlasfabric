# 块9 O3 S7：池 healthy 就绪联动（D7① + F-A 定稿三条，Mac ack @b70ba54）。
# 健康采集走独立节拍（EngineHealthMonitor，随 GatewayServer 生命周期启停）；
# 禁止在 build_runtime_view 调用点现做探活——engine_states.health 为快照读；
# probe 复用既有 budget 语义。local 就绪 = owned ∧ 非过渡态 ∧ health=="healthy"
#（starting/unhealthy 不吸池流量，池自动落云备用）。
# 时滞口径（F-A③）：health 是另一时刻的观测，与 S5b #2 同代事务互补不冲突
# ——路由决策容忍一个采集节拍的时滞（本文件用例以手动 tick 驱动节拍）。
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tests._harness import GatewayFixture, engine_spec, fresh_port
from tests.test_bridge_http import _OPENAI_OK, BodyStub
from tests.test_pools_config import _pool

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


class HealthGateTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        self.base = self.gw.base_url
        self.mgr = self.gw.server.mgr
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": KEY}]})
        self.port = fresh_port()
        self.engines = {"e1": engine_spec(self.port, "healthy",
                                          models=["stub-model"])}
        code, out = call(f"{self.base}/admin/engines", "PUT",
                         {"expected_revision": 0, "engines": self.engines})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.base}/admin/engines/e1/start", "POST")
        self.assertEqual(code, 200, out)

    def tearDown(self):
        try:
            call(f"{self.base}/admin/ops/reset", "POST")
        except Exception:
            pass
        self.gw.stop()
        self.gw.cleanup()

    def _put_local_pool(self):
        code, out = call(f"{self.base}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-loc": _pool(
                              candidates=[{"id": "l1", "priority": 1,
                                           "kind": "local",
                                           "model_name": "stub-model"}],
                              allowed_locations=["local"])}})
        self.assertEqual(code, 200, out)

    def test_starting_health_not_absorbed(self):
        # RED：starting（owned 但 HTTP 未就绪观测）不吸池流量
        self._put_local_pool()
        self.mgr.note_health("e1", "starting")
        code, out = call(f"{self.base}{CHAT}", "POST",
                         {"model": "fabric-loc", "messages": []},
                         headers=AUTH)
        self.assertEqual(code, 503, out)
        self.assertEqual(out.get("status"), "no_ready_target", out)

    def test_unhealthy_falls_to_cloud_candidate(self):
        # RED：unhealthy → local 候选出局，池自动落云备用（profile 候选实发）
        stub = BodyStub({"/v1/chat/completions":
                         ("json", (200, _OPENAI_OK))})
        stub.start()
        try:
            code, _ = call(f"{self.base}/admin/profiles", "PUT",
                           {"expected_revision": 0,
                            "profiles": {"u1": {
                                "kind": "cloud",
                                "models": ["cloud-model"],
                                "credential_ref": None,
                                "ingress": {"openai": True,
                                            "anthropic": True},
                                "enabled": True, "source": "user",
                                "note": ""}}})
            self.assertEqual(code, 200)
            code, _ = call(f"{self.base}/admin/bindings", "PUT",
                           {"expected_revision": 0,
                            "bindings": {"u1": {
                                "openai_base_url": stub.base_url,
                                "host_scope": "this-host"}}})
            self.assertEqual(code, 200)
            code, out = call(f"{self.base}/admin/pools", "PUT",
                             {"expected_revision": 0,
                              "pools": {"fabric-mix": _pool(
                                  candidates=[
                                      {"id": "l1", "priority": 1,
                                       "kind": "local",
                                       "model_name": "stub-model"},
                                      {"id": "p2", "priority": 2,
                                       "kind": "profile", "profile": "u1",
                                       "model": "cloud-model"}],
                                  allowed_locations=["local", "cloud"],
                                  allow_cross_location=True)}})
            self.assertEqual(code, 200, out)
            self.mgr.note_health("e1", "unhealthy")
            code, out = call(f"{self.base}{CHAT}", "POST",
                             {"model": "fabric-mix",
                              "messages": [{"role": "user", "content": "hi"}]},
                             headers=AUTH)
            self.assertEqual(code, 200, out)
            self.assertIn("bridge-ok", json.dumps(out), out)  # 云候选实发
        finally:
            stub.stop()

    def test_health_url_engine_absorbed_after_monitor_tick(self):
        # A-ENG5 机制 × S7：非默认 health_url 引擎——monitor 节拍探活
        #（health_url 覆盖端点）healthy → 吸流；手动 tick 驱动采集节拍
        code, out = call(f"{self.base}/admin/ops/reset", "POST")
        port2 = fresh_port()
        engines = {"e2": engine_spec(port2, "custom-health",
                                     health_url="/custom/health",
                                     models=["stub-model-2"])}
        code, out = call(f"{self.base}/admin/engines", "PUT",
                         {"expected_revision": 1, "engines": engines})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.base}/admin/engines/e2/start", "POST")
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.base}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-c": _pool(
                              candidates=[{"id": "l1", "priority": 1,
                                           "kind": "local",
                                           "model_name": "stub-model-2"}],
                              allowed_locations=["local"])}})
        self.assertEqual(code, 200, out)
        monitor = getattr(self.gw.server, "engine_health_monitor", None)
        self.assertIsNotNone(monitor)
        self.assertTrue(monitor.is_running())
        noted = monitor.tick()
        self.assertEqual(noted.get("e2"), "healthy")
        self.assertEqual(self.mgr.cached_health("e2"), "healthy")
        code, out = call(f"{self.base}{CHAT}", "POST",
                         {"model": "fabric-c", "messages": []},
                         headers=AUTH)
        self.assertEqual(code, 200, out)

    def test_monitor_beat_refreshes_unhealthy_to_healthy(self):
        # 节拍驱动恢复：unhealthy 记账 → tick 实探 healthy → 重新吸流
        self._put_local_pool()
        self.mgr.note_health("e1", "unhealthy")
        code, out = call(f"{self.base}{CHAT}", "POST",
                         {"model": "fabric-loc", "messages": []},
                         headers=AUTH)
        self.assertEqual(code, 503, out)
        monitor = getattr(self.gw.server, "engine_health_monitor", None)
        self.assertIsNotNone(monitor)
        noted = monitor.tick()
        self.assertEqual(noted.get("e1"), "healthy")
        self.assertEqual(self.mgr.cached_health("e1"), "healthy")
        code, out = call(f"{self.base}{CHAT}", "POST",
                         {"model": "fabric-loc", "messages": []},
                         headers=AUTH)
        self.assertEqual(code, 200, out)

    def test_no_probe_at_request_time(self):
        # F-A①：热路径不得逐请求探活——请求数据面前后探针计数不变
        self._put_local_pool()
        monitor = getattr(self.gw.server, "engine_health_monitor", None)
        self.assertIsNotNone(monitor)
        orig = self.mgr.probe_health
        counter = {"n": 0}

        def spy(spec, **kw):
            counter["n"] += 1
            return orig(spec, **kw)

        self.mgr.probe_health = spy
        try:
            monitor.tick()
            after_tick = counter["n"]
            self.assertGreater(after_tick, 0)  # 节拍上确有采集
            call(f"{self.base}{CHAT}", "POST",
                 {"model": "fabric-loc", "messages": []}, headers=AUTH)
            self.assertEqual(counter["n"], after_tick)  # 请求路径零探活
        finally:
            self.mgr.probe_health = orig

    def test_monitor_lifecycle_with_server(self):
        monitor = self.gw.server.engine_health_monitor
        self.assertTrue(monitor.is_running())
        self.gw.stop()
        self.assertFalse(monitor.is_running())


class FailOpenClosureTest(unittest.TestCase):
    """S7b-1（F-A 口径违背修复）：要求新鲜 healthy 观测——None/过期/失败一律
    not-ready（health 缺省=未观测不放行）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        self.base = self.gw.base_url
        self.mgr = self.gw.server.mgr
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": KEY}]})
        self.port = fresh_port()
        code, out = call(f"{self.base}/admin/engines", "PUT",
                         {"expected_revision": 0,
                          "engines": {"e1": engine_spec(
                              self.port, "healthy", models=["stub-model"])}})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.base}/admin/engines/e1/start", "POST")
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.base}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-loc": _pool(
                              candidates=[{"id": "l1", "priority": 1,
                                           "kind": "local",
                                           "model_name": "stub-model"}],
                              allowed_locations=["local"])}})
        self.assertEqual(code, 200, out)

    def tearDown(self):
        try:
            call(f"{self.base}/admin/ops/reset", "POST")
        except Exception:
            pass
        self.gw.stop()
        self.gw.cleanup()

    def test_no_observation_not_absorbed_until_first_scan(self):
        # RED：无观测（重启间隙——缓存空）→ 不吸流；monitor 启动即首轮扫描
        # 或手动 tick 后 → 吸流
        self.mgr._health_cache.pop("e1", None)  # 模拟重启间隙（无观测）
        code, out = call(f"{self.base}{CHAT}", "POST",
                         {"model": "fabric-loc", "messages": []},
                         headers=AUTH)
        self.assertEqual(code, 503, out)
        self.assertEqual(out.get("status"), "no_ready_target", out)
        monitor = self.gw.server.engine_health_monitor
        noted = monitor.tick()
        self.assertEqual(noted.get("e1"), "healthy")
        code, out = call(f"{self.base}{CHAT}", "POST",
                         {"model": "fabric-loc", "messages": []},
                         headers=AUTH)
        self.assertEqual(code, 200, out)

    def test_monitor_first_scan_on_start(self):
        # RED：monitor 启动即做首轮扫描（make_server 后 owned 引擎已入账）
        monitor = self.gw.server.engine_health_monitor
        self.assertEqual(self.mgr.cached_health("e1"), "healthy")


class HealthObservationBindingTest(unittest.TestCase):
    """S7b-2：健康观测绑运行实例代 + 探活目标身份（端口+health 路径）。"""

    def setUp(self):
        import tempfile
        from atlasfabric_gateway import config as _config
        from atlasfabric_gateway.engines import EngineManager
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        _config.load_root(self.root)
        self.mgr = EngineManager(self.root, runner=lambda *a, **k: None)

    def tearDown(self):
        self._tmp.cleanup()

    def test_stale_generation_publish_rejected(self):
        spec = {"port": 123, "health_url": "/h"}
        self.mgr._generation["e1"] = 2  # 当前代
        # 旧代探活的迟到发布（重启后到达）→ 拒收
        self.assertFalse(self.mgr.note_health("e1", "healthy", spec=spec,
                                              generation=1))
        self.assertIsNone(self.mgr.cached_health("e1", spec))
        self.assertTrue(self.mgr.note_health("e1", "healthy", spec=spec,
                                             generation=2))
        self.assertEqual(self.mgr.cached_health("e1", spec), "healthy")

    def test_identity_mismatch_not_credited_at_routing(self):
        # 路由拒绝不匹配当前 spec（端口/health 路径）的缓存观测
        spec = {"port": 123}
        self.assertTrue(self.mgr.note_health("e1", "healthy", spec=spec))
        self.assertEqual(self.mgr.cached_health("e1", spec), "healthy")
        self.assertIsNone(self.mgr.cached_health("e1", {"port": 456}))
        self.assertIsNone(self.mgr.cached_health(
            "e1", {"port": 123, "health_url": "/custom/health"}))


class DockerProbeDestinationTest(unittest.TestCase):
    """S7b-3：docker 形态探活前核对容器实际发布端口映射 == spec 端口；
    不可核验/不符 → 跳过 HTTP 探测并记 not-ready。"""

    def _monitor(self, mgr, prober):
        from atlasfabric_gateway.engines import EngineHealthMonitor
        return EngineHealthMonitor(mgr, interval_s=30, budget_s=5.0,
                                   prober=prober)

    def test_port_mapping_mismatch_skips_http_probe(self):
        class FakeMgr:
            def __init__(self):
                self.states = {}
                self.http_probes = 0

            def classify(self, eid, spec):
                return ("owned", None)

            def admission_ready(self, eid, spec):
                return True   # 准入面非本组用例对象（8195660402①门由 wiring 组覆盖）

            def note_health(self, eid, state, **kw):
                self.states[eid] = state

            def probe_health(self, spec, budget=None):
                self.http_probes += 1
                return "healthy"

            def docker_published_ports(self, eid, spec, timeout=None):
                return {f"{9999}/tcp"}  # 实际映射 ≠ spec 端口

        mgr = FakeMgr()
        calls = []
        monitor = self._monitor(mgr, lambda eid, spec, budget:
                                calls.append(eid) or "healthy")
        spec = {"type": "docker", "port": 8007}
        monitor.probe_once({"e1": spec})
        self.assertEqual(mgr.http_probes, 0)  # HTTP 探测被跳过
        self.assertEqual(mgr.states, {"e1": "unhealthy"})  # not-ready 入账

    def test_port_mapping_match_probes_http(self):
        class FakeMgr:
            def __init__(self):
                self.states = {}
                self.http_probes = 0

            def classify(self, eid, spec):
                return ("owned", None)

            def admission_ready(self, eid, spec):
                return True   # 准入面非本组用例对象（8195660402①门由 wiring 组覆盖）

            def note_health(self, eid, state, **kw):
                self.states[eid] = state

            def probe_health(self, spec, budget=None):
                self.http_probes += 1
                return "healthy"

            def docker_published_ports(self, eid, spec, timeout=None):
                return {f"{spec['port']}/tcp"}

        mgr = FakeMgr()
        monitor = self._monitor(mgr, lambda eid, spec, budget:
                                mgr.probe_health(spec))
        monitor.probe_once({"e1": {"type": "docker", "port": 8007}})
        self.assertEqual(mgr.http_probes, 1)
        self.assertEqual(mgr.states, {"e1": "healthy"})


class ProbeDeadlineDisciplineTest(unittest.TestCase):
    """S7b-4：单拍绝对 deadline——超时后到达的结果不入账。"""

    def test_late_result_not_published(self):
        from atlasfabric_gateway.engines import EngineHealthMonitor

        class FakeMgr:
            def __init__(self):
                self.states = {}

            def classify(self, eid, spec):
                return ("owned", None)

            def admission_ready(self, eid, spec):
                return True   # 准入面非本组用例对象（8195660402①门由 wiring 组覆盖）

            def note_health(self, eid, state, **kw):
                self.states[eid] = state

            def probe_health(self, spec, budget=None):
                return "healthy"

        mgr = FakeMgr()

        def slow_prober(eid, spec, budget):
            time.sleep(0.4)  # 超出剩余预算
            return "healthy"

        monitor = EngineHealthMonitor(mgr, interval_s=30, budget_s=0.1,
                                      prober=slow_prober)
        noted = monitor.probe_once({"e1": {"port": 1}})
        self.assertEqual(noted, {})  # 超 deadline：不入账
        self.assertEqual(mgr.states, {})


class MonitorRoundRobinTest(unittest.TestCase):
    """S7b-1：扫描游标轮转——预算耗尽不得永久跳过同一批引擎。"""

    def test_cursor_rotates_across_beats(self):
        from atlasfabric_gateway.engines import EngineHealthMonitor

        class FakeMgr:
            def classify(self, eid, spec):
                return ("owned", None)

            def admission_ready(self, eid, spec):
                return True   # 准入面非本组用例对象（8195660402①门由 wiring 组覆盖）

            def note_health(self, eid, state, **kw):
                pass

        mgr = FakeMgr()
        probed = []

        def prober(eid, spec, budget):
            probed.append(eid)
            time.sleep(0.15)  # 每引擎耗预算——单拍只装得下一个
            return "healthy"

        monitor = EngineHealthMonitor(mgr, interval_s=30, budget_s=0.1,
                                      prober=prober)
        specs = {f"e{i}": {"port": 1} for i in range(3)}
        monitor.probe_once(specs)
        monitor.probe_once(specs)
        monitor.probe_once(specs)
        self.assertEqual(sorted(probed), ["e0", "e1", "e2"],
                         "三拍须轮转覆盖三个引擎（不重复不遗漏）")


class MonitorUnitTest(unittest.TestCase):
    """EngineHealthMonitor 采集语义（prober 注入；F-A② 失败映射）。"""

    def _monitor_with(self, results, mgr):
        from atlasfabric_gateway.engines import EngineHealthMonitor
        calls = []

        def prober(eid, spec, budget):
            calls.append(eid)
            out = results.get(eid)
            if isinstance(out, Exception):
                raise out
            return out

        m = EngineHealthMonitor(mgr, interval_s=30, budget_s=5.0,
                                prober=prober)
        return m, calls

    def test_unreachable_and_exception_map_to_unhealthy(self):
        # F-A②：探活不可达/超时/异常 → unhealthy → 不吸流落云
        class FakeMgr:
            def __init__(self):
                self.states = {}
                self.specs = {"a": {"port": 1}, "b": {"port": 2}}

            def classify(self, eid, spec):
                return ("owned", None)

            def admission_ready(self, eid, spec):
                return True   # 准入面非本组用例对象（8195660402①门由 wiring 组覆盖）

            def note_health(self, eid, state, **kw):
                self.states[eid] = state

            def probe_health(self, spec, budget=None):
                raise AssertionError("应走注入 prober")

        mgr = FakeMgr()
        m, calls = self._monitor_with({"a": "unreachable",
                                       "b": RuntimeError("probe boom")}, mgr)
        m.probe_once(mgr.specs)
        self.assertEqual(mgr.states, {"a": "unhealthy", "b": "unhealthy"})
        self.assertEqual(calls, ["a", "b"])

    def test_starting_state_recorded_verbatim(self):
        # owned ∧ 端口在 ∧ HTTP 未就绪 → starting 照记（就绪门同词汇）
        class FakeMgr:
            def __init__(self):
                self.states = {}
                self.specs = {"a": {"port": 1}}

            def classify(self, eid, spec):
                return ("owned", None)

            def admission_ready(self, eid, spec):
                return True   # 准入面非本组用例对象（8195660402①门由 wiring 组覆盖）

            def note_health(self, eid, state, **kw):
                self.states[eid] = state

        mgr = FakeMgr()
        m, _ = self._monitor_with({"a": "starting"}, mgr)
        m.probe_once(mgr.specs)
        self.assertEqual(mgr.states, {"a": "starting"})

    def test_non_owned_not_probed(self):
        # 只探 owned 引擎——非自有端口上的外来服务不进健康账
        class FakeMgr:
            def __init__(self):
                self.states = {}

            def classify(self, eid, spec):
                return ("foreign", 123)

            def note_health(self, eid, state, **kw):
                self.states[eid] = state

            def probe_health(self, spec, budget=None):
                raise AssertionError("非 owned 不探活")

        mgr = FakeMgr()
        m, calls = self._monitor_with({"a": "healthy"}, mgr)
        m.probe_once({"a": {"port": 1}})
        self.assertEqual(mgr.states, {})
        self.assertEqual(calls, [])
