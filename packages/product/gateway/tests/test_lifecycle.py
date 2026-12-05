# 生命周期端点 + 互斥 + Switch Guard（③-2 Task 3）。
# 契约：/admin/engines/<id>/start|stop|sleep|wake|adopt、/admin/engines/switch、
# /admin/ops/reconcile|reset、/api/engines、/api/gpu；409 并发/foreign、
# 503 switching(Retry-After:30)/engine_unavailable/engine_foreign/engine_sleeping。
import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request

from tests._harness import GatewayFixture, STUB_ENGINE, engine_spec, fresh_port


def call(url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read()), dict(r.headers)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw), dict(e.headers)
        except json.JSONDecodeError:
            return e.code, {"_raw": raw.decode(errors="replace")}, dict(e.headers)


class LifecycleApiTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        call(f"{self.gw.base_url}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "acc", "key": "sk-test-0000000000000000"}]})
        self.auth = {"Authorization": "Bearer sk-test-0000000000000000"}

    def tearDown(self):
        # 清理：先 reset（停掉测试中启动的引擎）再关网关
        try:
            call(f"{self.gw.base_url}/admin/ops/reset", "POST")
        except Exception:
            pass
        self.gw.stop()
        self.gw.cleanup()

    def put_engines(self, engines: dict) -> None:
        _, view, _ = call(f"{self.gw.base_url}/admin/engines")
        code, out, _ = call(f"{self.gw.base_url}/admin/engines", "PUT",
                            {"expected_revision": view["revision"], "engines": engines})
        self.assertEqual(code, 200, out)

    # ---- 基础动作 ----
    def test_start_stop_via_http(self):
        self.put_engines({"e1": engine_spec(fresh_port())})
        code, out, _ = call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        self.assertEqual((code, out["status"]), (200, "started"))
        _, view, _ = call(f"{self.gw.base_url}/api/engines")
        self.assertEqual(view["engines"]["e1"]["ownership"], "owned")
        self.assertEqual(view["engines"]["e1"]["health"], "healthy")
        code, out, _ = call(f"{self.gw.base_url}/admin/engines/e1/stop", "POST")
        self.assertEqual((code, out["status"]), (200, "stopped"))

    def test_actions_on_unknown_engine_404(self):
        code, out, _ = call(f"{self.gw.base_url}/admin/engines/nope/start", "POST")
        self.assertEqual((code, out["error"]), (404, "no_such_engine"))

    def test_unknown_action_404(self):
        self.put_engines({"e1": engine_spec(fresh_port())})
        code, out, _ = call(f"{self.gw.base_url}/admin/engines/e1/explode", "POST")
        self.assertEqual(code, 404)

    # ---- 数据面路由 ----
    def test_inference_routes_to_owned_engine(self):
        self.put_engines({"e1": engine_spec(fresh_port())})
        call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        code, out, _ = call(f"{self.gw.base_url}/v1/chat/completions", "POST",
                            {"model": "stub-model", "messages": []}, self.auth)
        self.assertEqual(code, 200)
        self.assertEqual(out["choices"][0]["message"]["content"], "stub-echo")

    def test_inference_stopped_engine_503(self):
        self.put_engines({"e1": engine_spec(fresh_port())})
        code, out, _ = call(f"{self.gw.base_url}/v1/chat/completions", "POST",
                            {"model": "stub-model", "messages": []}, self.auth)
        self.assertEqual((code, out["error"]), (503, "engine_unavailable"))

    def test_inference_foreign_engine_503(self):
        port = fresh_port()
        foreign = subprocess.Popen(
            [sys.executable, STUB_ENGINE, str(port), "healthy"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            time.sleep(0.8)
            self.put_engines({"e1": engine_spec(port)})
            code, out, _ = call(f"{self.gw.base_url}/v1/chat/completions", "POST",
                                {"model": "stub-model", "messages": []}, self.auth)
            self.assertEqual((code, out["error"]), (503, "engine_foreign"))
        finally:
            try:
                os.killpg(os.getpgid(foreign.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass

    def test_inference_sleeping_engine_503(self):
        s = engine_spec(fresh_port(), mode="sleepy", sleep={"enabled": True})
        self.put_engines({"e1": s})
        call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        code, out, _ = call(f"{self.gw.base_url}/admin/engines/e1/sleep", "POST")
        self.assertEqual((code, out["status"]), (200, "sleeping"))
        code, out, _ = call(f"{self.gw.base_url}/v1/chat/completions", "POST",
                            {"model": "stub-model", "messages": []}, self.auth)
        self.assertEqual((code, out["error"]), (503, "engine_sleeping"))
        call(f"{self.gw.base_url}/admin/engines/e1/wake", "POST")

    # ---- Switch Guard ----
    def test_switch_guard_503_with_retry_after(self):
        self.put_engines({"e1": engine_spec(fresh_port()),
                          "e2": engine_spec(fresh_port(), models=["stub-model-2"])})
        call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        self.gw.server.mgr.switch_target = "e2"  # 模拟切换进行中（确定性注入）
        try:
            code, out, hdrs = call(f"{self.gw.base_url}/v1/chat/completions", "POST",
                                   {"model": "stub-model", "messages": []}, self.auth)
            self.assertEqual(code, 503)
            self.assertEqual(hdrs.get("Retry-After"), "30")
            # 切换目标模型的请求不挡（放行到引擎态判定）
            code2, out2, _ = call(f"{self.gw.base_url}/v1/chat/completions", "POST",
                                  {"model": "stub-model-2", "messages": []}, self.auth)
            self.assertNotEqual(out2.get("error"), "switching")
        finally:
            self.gw.server.mgr.switch_target = None

    # ---- switch 语义 ----
    def test_switch_exclusive_swap(self):
        self.put_engines({"e1": engine_spec(fresh_port()),
                          "e2": engine_spec(fresh_port(), models=["stub-model-2"])})
        code, out, _ = call(f"{self.gw.base_url}/admin/engines/switch", "POST",
                            {"target": "e1"})
        self.assertEqual(out["status"], "started")
        code, out, _ = call(f"{self.gw.base_url}/admin/engines/switch", "POST",
                            {"target": "e2"})
        self.assertEqual(out["status"], "started")
        _, view, _ = call(f"{self.gw.base_url}/api/engines")
        self.assertEqual(view["engines"]["e1"]["ownership"], "stopped")
        self.assertEqual(view["engines"]["e2"]["ownership"], "owned")
        code, gpu, _ = call(f"{self.gw.base_url}/api/gpu")
        self.assertEqual(gpu["mode"], "exclusive")
        code, out, _ = call(f"{self.gw.base_url}/admin/engines/switch", "POST",
                            {"target": "idle"})
        self.assertEqual(out["status"], "idle")
        _, gpu, _ = call(f"{self.gw.base_url}/api/gpu")
        self.assertEqual(gpu["mode"], "idle")

    def test_switch_failure_rolls_back_old_engine(self):
        s1 = engine_spec(fresh_port())
        s2 = engine_spec(fresh_port(), mode="die", models=["stub-model-2"])
        self.put_engines({"e1": s1, "e2": s2})
        call(f"{self.gw.base_url}/admin/engines/switch", "POST", {"target": "e1"})
        code, out, _ = call(f"{self.gw.base_url}/admin/engines/switch", "POST",
                            {"target": "e2"})
        self.assertEqual(code, 502)
        _, view, _ = call(f"{self.gw.base_url}/api/engines")
        self.assertEqual(view["engines"]["e1"]["ownership"], "owned")  # 回滚成功
        self.assertEqual(view["engines"]["e2"]["ownership"], "stopped")

    def test_concurrent_switch_409_idle_escape(self):
        s1 = engine_spec(fresh_port())
        shang = engine_spec(fresh_port(), mode="hang", ready_timeout=3,
                            models=["stub-model-ehang"])
        self.put_engines({"e1": s1, "ehang": shang})
        results = {}

        def do_switch():
            results["sw"] = call(f"{self.gw.base_url}/admin/engines/switch", "POST",
                                 {"target": "ehang"})

        t = threading.Thread(target=do_switch)
        t.start()
        time.sleep(0.5)  # 等 switch 持锁进入等待窗
        code, out, _ = call(f"{self.gw.base_url}/admin/engines/switch", "POST",
                            {"target": "e1"})
        self.assertEqual((code, out["error"]), (409, "concurrent_switch"))
        t.join(timeout=30)
        code, out, _ = call(f"{self.gw.base_url}/admin/engines/switch", "POST",
                            {"target": "idle"})
        self.assertEqual(code, 200)  # idle 永远逃生

    # ---- 运维 ----
    def test_ops_reconcile_and_reset(self):
        self.put_engines({"e1": engine_spec(fresh_port())})
        call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        code, out, _ = call(f"{self.gw.base_url}/admin/ops/reconcile", "POST")
        self.assertEqual(code, 200)
        self.assertTrue(any("confirmed" in a for a in out["actions"]))
        code, out, _ = call(f"{self.gw.base_url}/admin/ops/reset", "POST")
        self.assertEqual(code, 200)
        self.assertIn("e1", out["stopped"])
        _, gpu, _ = call(f"{self.gw.base_url}/api/gpu")
        self.assertEqual(gpu["mode"], "idle")


if __name__ == "__main__":
    unittest.main()
