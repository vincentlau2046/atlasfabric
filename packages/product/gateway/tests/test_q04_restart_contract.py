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
