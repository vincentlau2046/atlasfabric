# 能力包线契约（0.1.5 P3 Step 2+3）：/admin/packs/* 逐字段对照 console schema.ts
# + 桥（install → engines.json spec CAS / uninstall → 移除）。
import json
import time
import unittest
import urllib.error
import urllib.request

from tests._harness import GatewayFixture


def call(url: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def wait_installed(base: str, pack_id: str, timeout: float = 15.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        _, status = call(f"{base}/admin/packs/status")
        rec = next((r for r in status["packs"] if r["pack_id"] == pack_id), None)
        if rec and rec.get("stage") in ("installed", "failed"):
            return rec
        time.sleep(0.2)
    raise AssertionError(f"timeout waiting terminal stage: {status}")


class PacksHttpTest(unittest.TestCase):
    def setUp(self):
        self.f = GatewayFixture()
        self.base = self.f.base_url
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": "gw-pack-key"}]})
        call(f"{self.base}/admin/upstreams", "PUT",
             {"expected_revision": 0,
              "upstreams": {"u1": {"base_url": "http://127.0.0.1:9", "api_key": "k",
                                   "models": ["demo-model"]}}})

    def tearDown(self):
        # 卫生：best-effort 卸载（停 stub 引擎 + 清 engines.json），防跨轮进程泄漏
        try:
            call(f"{self.base}/admin/packs/uninstall", "POST",
                 {"pack_id": "llm.stub-echo", "confirmed": True})
        except Exception:
            pass
        self.f.stop()
        self.f.cleanup()

    # ---------- catalog / status / policy ----------

    def test_catalog_shape(self):
        code, body = call(f"{self.base}/admin/packs/catalog")
        self.assertEqual(code, 200)
        self.assertEqual(len(body["packs"]), 1)
        entry = body["packs"][0]
        self.assertEqual(entry["pack_id"], "llm.stub-echo")
        self.assertEqual(entry["capability"], "llm")
        self.assertIs(entry["builtin"], True)
        self.assertIsInstance(entry["manifest"], dict)
        self.assertNotIn("decision", entry)  # 目录渲染绝不探测设备

    def test_status_initial_empty(self):
        _, body = call(f"{self.base}/admin/packs/status")
        self.assertEqual(body["packs"], [])

    def test_policy_default_and_validation(self):
        _, body = call(f"{self.base}/admin/packs/policy")
        self.assertEqual(body, {"max_model_parameters_b": 65536,
                                "system_reserved_memory_mb": 8192})
        code, saved = call(f"{self.base}/admin/packs/policy", "POST",
                           {"max_model_parameters_b": 4096,
                            "system_reserved_memory_mb": 2048})
        self.assertEqual(code, 200)
        self.assertEqual(saved["max_model_parameters_b"], 4096)
        code, _ = call(f"{self.base}/admin/packs/policy", "POST",
                       {"max_model_parameters_b": 1, "system_reserved_memory_mb": 8192})
        self.assertEqual(code, 400)

    # ---------- install（桥） ----------

    def test_install_writes_engine_spec_and_routes(self):
        code, body = call(f"{self.base}/admin/packs/install", "POST",
                          {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 202)
        self.assertEqual(body, {"pack_id": "llm.stub-echo", "status": "preflight"})
        rec = wait_installed(self.base, "llm.stub-echo")
        self.assertEqual(rec["stage"], "installed")
        self.assertIs(rec["sandbox_degraded"], False)
        self.assertIsNotNone(rec["installed_at"])
        # 桥：engines.json 出现 spec（revision+1）
        _, engines = call(f"{self.base}/admin/engines")
        self.assertIn("llm.stub-echo", engines["engines"])
        spec = engines["engines"]["llm.stub-echo"]
        self.assertEqual(spec["models"], ["stub-pack-model"])
        self.assertEqual(spec["type"], "generic")
        self.assertEqual(spec["gpu_role"], "none")
        # 数据面零新路由：启动引擎 → 既有引擎路由直达
        code, _ = call(f"{self.base}/admin/engines/llm.stub-echo/start", "POST")
        self.assertEqual(code, 200)
        data = json.dumps({"model": "stub-pack-model", "messages": []}).encode()
        req = urllib.request.Request(f"{self.base}/v1/chat/completions", data=data,
                                     method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": "Bearer gw-pack-key"})
        with urllib.request.urlopen(req, timeout=10) as r:
            out = json.loads(r.read())
        self.assertEqual(out["choices"][0]["message"]["content"], "atlasfabric-pack-ok")

    def test_install_conflicts_and_errors(self):
        call(f"{self.base}/admin/packs/install", "POST", {"pack_id": "llm.stub-echo"})
        wait_installed(self.base, "llm.stub-echo")
        code, body = call(f"{self.base}/admin/packs/install", "POST",
                          {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 409)
        code, body = call(f"{self.base}/admin/packs/install", "POST",
                          {"pack_id": "nope.pack"})
        self.assertEqual(code, 404)
        code, body = call(f"{self.base}/admin/packs/install", "POST",
                          {"pack_id": "llm.stub-echo", "gpu_devices": "0,1"})
        self.assertEqual(code, 400)

    def test_install_model_conflict_fail_closed(self):
        # 模型已被 upstream 声明 → 桥的复用校验拒绝 → failed 行（自解释）
        call(f"{self.base}/admin/upstreams", "PUT",
             {"expected_revision": 1,
              "upstreams": {"u1": {"base_url": "http://127.0.0.1:9", "api_key": "k",
                                   "models": ["stub-pack-model"]}}})
        call(f"{self.base}/admin/packs/install", "POST", {"pack_id": "llm.stub-echo"})
        rec = wait_installed(self.base, "llm.stub-echo")
        self.assertEqual(rec["stage"], "failed")
        self.assertTrue(rec.get("message"))
        _, engines = call(f"{self.base}/admin/engines")
        self.assertNotIn("llm.stub-echo", engines["engines"])

    # ---------- uninstall（序列 + 安全默认） ----------

    def _install_and_start(self):
        call(f"{self.base}/admin/packs/install", "POST", {"pack_id": "llm.stub-echo"})
        wait_installed(self.base, "llm.stub-echo")
        call(f"{self.base}/admin/engines/llm.stub-echo/start", "POST")

    def test_uninstall_sequence(self):
        self._install_and_start()
        code, body = call(f"{self.base}/admin/packs/uninstall-preview?pack_id=llm.stub-echo")
        self.assertEqual(code, 200)
        self.assertEqual(body["affected_pools"], [])
        code, body = call(f"{self.base}/admin/packs/uninstall", "POST",
                          {"pack_id": "llm.stub-echo", "confirmed": False})
        self.assertEqual(code, 409)  # 安全默认：未确认拒绝（E4）
        code, body = call(f"{self.base}/admin/packs/uninstall", "POST",
                          {"pack_id": "llm.stub-echo", "confirmed": True})
        self.assertEqual(code, 200)
        self.assertEqual(body["status"], "removed")
        self.assertEqual(body["affected_pools"], [])
        _, engines = call(f"{self.base}/admin/engines")
        self.assertNotIn("llm.stub-echo", engines["engines"])
        _, status = call(f"{self.base}/admin/packs/status")
        rec = next(r for r in status["packs"] if r["pack_id"] == "llm.stub-echo")
        self.assertEqual(rec["stage"], "removed")
        # removed 后可重装
        code, _ = call(f"{self.base}/admin/packs/install", "POST",
                       {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 202)

    # ---------- 卸载在途 503（E7） ----------

    def test_uninstalling_returns_503(self):
        self._install_and_start()
        # 直接置 removing 模拟在途窗口（卸载请求体量大时数据面可见）
        from atlasfabric_gateway import packs as packs_mod
        state = packs_mod.read_state(self.f.root)
        state["packs"]["llm.stub-echo"]["stage"] = "removing"
        packs_mod.write_state(self.f.root, state["packs"])
        data = json.dumps({"model": "stub-pack-model", "messages": []}).encode()
        req = urllib.request.Request(f"{self.base}/v1/chat/completions", data=data,
                                     method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": "Bearer gw-pack-key"})
        try:
            urllib.request.urlopen(req, timeout=10)
            code = 200
        except urllib.error.HTTPError as e:
            code, payload = e.code, json.loads(e.read())
        self.assertEqual(code, 503)
        self.assertEqual(payload["error"], "pack_uninstalling")


if __name__ == "__main__":
    unittest.main()
