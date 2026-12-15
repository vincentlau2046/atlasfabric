# Q04 T1 RED（#147 裁决形）：restart 原子动作 + spec_match 接管证据契约出证。
#   restart=mgr 内 stop→start 组合（D1：docker/foreign/sleeping/回滚语义全继承）；
#   spec_match 三值（D2）：match|drift|unknown——指纹写点三处（进程/docker/adopt），
#   unknown=升级前存量/adopted 无指纹，不假报 drift（升级兼容关键决策）。
#   收编①：restart×sleeping 先行钉（继承推断勿事后补证）。
# 全部合成（stub-engine/sk-test），脱敏红线。
import json
import subprocess
import sys
import time
import unittest

from tests._harness import GatewayFixture, STUB_ENGINE, engine_spec, fresh_port


def call(url: str, method: str = "GET", body: dict | None = None):
    import urllib.error
    import urllib.request
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class RestartContractTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        call(f"{self.gw.base_url}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": "sk-test-0000000000000000"}]})

    def tearDown(self):
        try:
            call(f"{self.gw.base_url}/admin/ops/reset", "POST")
        except Exception:
            pass
        self.gw.stop()
        self.gw.cleanup()

    def put_engines(self, engines: dict) -> None:
        _, view = call(f"{self.gw.base_url}/admin/engines")
        code, out = call(f"{self.gw.base_url}/admin/engines", "PUT",
                         {"expected_revision": view["revision"], "engines": engines})
        self.assertEqual(code, 200, out)

    def view(self) -> dict:
        _, out = call(f"{self.gw.base_url}/api/engines")
        return out["engines"]

    # ---- 收编①：restart×sleeping 继承（先钉） ----
    def test_restart_sleeping_engine_wakes_and_starts(self):
        self.put_engines({"e1": engine_spec(
            fresh_port(), "sleepy", sleep={"enabled": True})})  # sleepy 桩带 /sleep hook
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        self.assertEqual((code, out["status"]), (200, "started"))
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/sleep", "POST")
        self.assertEqual(code, 200, out)
        self.assertEqual(self.view()["e1"]["sleeping"], True)
        # restart = stop（清 sleeping）→ start：醒转且 owned+healthy
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/restart", "POST")
        self.assertEqual((code, out.get("status")), (200, "restarted"))  # RED：404
        v = self.view()["e1"]
        self.assertEqual(v["ownership"], "owned")
        self.assertEqual(v["health"], "healthy")
        self.assertNotEqual(v.get("sleeping"), True)

    # ---- restart 基础契约 ----
    def test_restart_running_engine_restarted(self):
        self.put_engines({"e1": engine_spec(fresh_port())})
        call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/restart", "POST")
        self.assertEqual((code, out.get("status")), (200, "restarted"))  # RED：404
        v = self.view()["e1"]
        self.assertEqual((v["ownership"], v["health"]), ("owned", "healthy"))

    def test_restart_stopped_engine_starts(self):
        self.put_engines({"e1": engine_spec(fresh_port())})
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/restart", "POST")
        self.assertEqual((code, out.get("status")), (200, "restarted"))  # RED：404
        self.assertEqual(self.view()["e1"]["ownership"], "owned")

    def test_restart_start_failure_inherits_startfailed(self):
        # start 失败继承既有契约（秒退=502 engine_start_failed 带日志尾；D1 组合语义）
        self.put_engines({"e1": engine_spec(fresh_port(), "die")})
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/restart", "POST")
        self.assertEqual(code, 502, out)
        self.assertEqual(out.get("error"), "engine_start_failed")
        self.assertIn("日志尾", out.get("detail", ""))
        self.assertEqual(self.view()["e1"]["ownership"], "stopped")  # 无账本残留

    # ---- spec_match 三值（D2） ----
    def test_spec_match_after_start(self):
        self.put_engines({"e1": engine_spec(fresh_port())})
        call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        self.assertEqual(self.view()["e1"].get("spec_match"), "match")  # RED：缺字段

    def test_spec_match_drift_after_config_change(self):
        port = fresh_port()
        self.put_engines({"e1": engine_spec(port)})
        call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        spec = engine_spec(port, params={"ctx_size": 4096, "batch_size": 8})
        self.put_engines({"e1": spec})  # 声明变更（params 为实声明域，block11 S4）
        self.assertEqual(self.view()["e1"].get("spec_match"), "drift")  # RED：缺字段
        # 重启后接管 → 回 match（F03 场景服务端真值）
        call(f"{self.gw.base_url}/admin/engines/e1/restart", "POST")
        self.assertEqual(self.view()["e1"]["spec_match"], "match")

    def test_spec_match_unknown_for_pre_upgrade_entry(self):
        # 升级兼容钉（评审必修①）：存量运行引擎（升级前 StateStore entry 无
        # spec_fp）→ unknown——不假报 drift（否则升级后全量假「需重启」）。
        # adopted 由写点③落指纹 → match（adopt 时点=接管基线）；unknown 仅
        # 无指纹存量形态。
        port = fresh_port()
        foreign = subprocess.Popen(
            [sys.executable, STUB_ENGINE, str(port), "healthy"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True)
        self.addCleanup(foreign.terminate)
        time.sleep(0.8)
        self.put_engines({"e1": engine_spec(port)})
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/adopt", "POST")
        self.assertEqual(code, 200, out)
        self.assertEqual(self.view()["e1"].get("spec_match"), "match")  # adopt=接管基线
        # 手术模拟升级前存量：摘除 entry.spec_fp → view 转 unknown
        state_path = self.gw.root / "data" / "engines-state.json"
        state = json.loads(state_path.read_text())
        state["engines"]["e1"].pop("spec_fp", None)
        state_path.write_text(json.dumps(state))
        self.assertEqual(self.view()["e1"].get("spec_match"), "unknown")


if __name__ == "__main__":
    unittest.main()


class RestartMutexReaperTest(unittest.TestCase):
    """D5 增格（评审收编）：restart 持锁窗 × IdleReaper——reaper 的 stop 撞
    生命周期互斥 409 → 本轮放弃不外抛（reaper 面不外抛语义），锁放后下轮
    归还自然收敛（无孤儿、无破坏性重入）。"""

    def test_reaper_skips_and_retries_during_restart_window(self):
        import tempfile
        import time as _time
        from pathlib import Path
        from atlasfabric_gateway.engines import EngineManager
        with tempfile.TemporaryDirectory() as td:
            mgr = EngineManager(Path(td))
            spec = engine_spec(fresh_port(), "healthy", idle_timeout_s=1)
            try:
                mgr.start("e1", spec)
                # 跨线程持锁模拟 restart 窗（RLock 同线程重入——同线程模拟无效）
                import threading
                release = threading.Event()
                def _hold():
                    with mgr.lock:
                        release.wait(2)
                holder = threading.Thread(target=_hold)
                holder.start()
                release.wait(0.1)  # 确保持锁方已进入
                out = mgr.reap_idle_once({"e1": spec}, now=_time.time() + 10)
                self.assertEqual(out, [])  # 409 被吞：本轮未归还
                self.assertEqual(mgr.classify("e1", spec)[0], "owned")  # 引擎未动
                release.set(); holder.join(2)
                out = mgr.reap_idle_once({"e1": spec}, now=_time.time() + 10)
                self.assertEqual(out, ["e1"])  # 锁放后下轮归还（重试收敛）
            finally:
                try:
                    mgr.stop("e1", spec)
                except Exception:
                    pass


class RestartLockConcurrencyTest(RestartContractTest):
    """D5：restart 持锁窗内其他生命周期动作 → 409 concurrent_switch（与
    switch 同门——既有 test_concurrent_switch_409 语义在 restart 上继承）。"""

    def test_ops_during_restart_409(self):
        # 用 die 引擎拉长 restart 窗（stop 幂等瞬时 + start 秒退窗内持锁）：
        # 并发 start 撞 409。restart 自身 502 上抛后锁释放。
        self.put_engines({"e1": engine_spec(fresh_port(), "die")})
        import threading
        results = {}
        def _restart():
            results["restart"] = call(f"{self.gw.base_url}/admin/engines/e1/restart", "POST")
        t = threading.Thread(target=_restart)
        t.start()
        time.sleep(0.05)  # restart 进入锁窗
        code, out = call(f"{self.gw.base_url}/admin/engines/e1/start", "POST")
        t.join(timeout=15)
        self.assertEqual(code, 409, out)
        self.assertEqual(out.get("error"), "concurrent_switch")
        self.assertEqual(results["restart"][0], 502)  # restart 收场=start 失败继承
