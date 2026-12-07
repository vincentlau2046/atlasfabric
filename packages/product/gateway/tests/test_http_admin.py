# 管理 API 契约（实施计划 Task 3）：CAS 409/400、全集替换、健康与状态。
import json
import socket
import time
import urllib.error
import urllib.request
import unittest

from tests._harness import GatewayFixture


def call(url: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class AdminApiTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_healthz_and_status(self):
        self.assertEqual(call(f"{self.gw.base_url}/healthz"), (200, {"ok": True}))
        code, status = call(f"{self.gw.base_url}/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(status["name"], "atlasfabric")
        self.assertTrue(status["version"])
        self.assertEqual(status["upstreams"], 0)

    def test_status_capabilities_and_upstreams_health(self):
        # 0.1.9 C：能力门控 + 逐上游健康（空根形态）
        code, status = call(f"{self.gw.base_url}/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(set(status["capabilities"]), {"engine_domain", "gpu"})
        self.assertIs(status["capabilities"]["engine_domain"], False)  # 无引擎在册
        self.assertIsInstance(status["capabilities"]["gpu"], bool)  # 值随机器，不 assert
        self.assertEqual(status["upstreams_health"], [])

        # 引擎在册 → engine_domain True（/api/gpu source 事实源不动；
        # 引擎模型与 upstream 模型错开，model_conflict fail-closed 不误触）
        (self.gw.root / "config" / "engines.json").write_text(
            json.dumps({"revision": 0, "engines": {"e1": {
                "type": "vllm", "models": ["engine-demo-model"], "port": 28999,
                "gpu_role": "exclusive", "launch": {"argv": ["true"]}}}}),
            encoding="utf-8")
        _, status = call(f"{self.gw.base_url}/api/status")
        self.assertIs(status["capabilities"]["engine_domain"], True)

        # 三态收敛：活端点探测→ok；disabled/unbound 配置派生即时可见
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        live_port = srv.getsockname()[1]
        try:
            prof = {"kind": "cloud", "models": ["demo-model"], "credential_ref": None,
                    "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                    "source": "user", "note": ""}
            off = dict(prof, enabled=False)
            code, _ = call(f"{self.gw.base_url}/admin/profiles", "PUT", {
                "expected_revision": 0,
                "profiles": {"live": prof, "off": off, "loose": prof}})
            self.assertEqual(code, 200)
            code, _ = call(f"{self.gw.base_url}/admin/bindings", "PUT", {
                "expected_revision": 0,
                "bindings": {"live": {"host_scope": "this-host",
                                      "openai_base_url":
                                          f"http://127.0.0.1:{live_port}"}}})
            self.assertEqual(code, 200)
            rows = {}
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                _, status = call(f"{self.gw.base_url}/api/status")
                rows = {r["id"]: r["state"] for r in status["upstreams_health"]}
                if rows.get("live") == "ok":
                    break
                time.sleep(0.2)
            self.assertEqual(rows.get("live"), "ok")  # 探测收敛（后台线程，不阻塞请求）
            self.assertEqual(rows.get("off"), "disabled")
            self.assertEqual(rows.get("loose"), "unbound")
        finally:
            srv.close()

    def test_put_revision_conflict_409(self):
        ok_body = {"expected_revision": 0, "profiles": {"u1": {
            "kind": "cloud", "models": ["demo-model"], "credential_ref": None,
            "ingress": {"openai": True, "anthropic": True}, "enabled": True,
            "source": "user", "note": ""}}}
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT", ok_body)
        self.assertEqual((code, out["revision"]), (200, 1))
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT", ok_body)
        self.assertEqual(code, 409)
        self.assertEqual(out["error"], "revision_conflict")
        self.assertEqual(out["current_revision"], 1)

    def test_put_invalid_url_400(self):
        code, out = call(f"{self.gw.base_url}/admin/bindings", "PUT", {
            "expected_revision": 0,
            "bindings": {"u1": {"openai_base_url": "ftp://not-http",
                                "host_scope": "this-host"}},
        })
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "invalid_config")
        self.assertTrue(out["issues"])

    def test_admin_full_set_replace(self):
        prof = {"kind": "cloud", "models": ["demo-model"], "credential_ref": None,
                "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                "source": "user", "note": ""}
        bnd = {"openai_base_url": "http://127.0.0.1:9", "host_scope": "this-host"}
        call(f"{self.gw.base_url}/admin/profiles", "PUT",
             {"expected_revision": 0, "profiles": {"a": prof, "b": prof}})
        call(f"{self.gw.base_url}/admin/bindings", "PUT",
             {"expected_revision": 0, "bindings": {"a": bnd, "b": bnd}})
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT",
                         {"expected_revision": 1, "profiles": {"b": prof}})
        self.assertEqual((code, out["revision"]), (200, 2))
        _, view = call(f"{self.gw.base_url}/admin/profiles")
        self.assertEqual(set(view["profiles"]), {"b"})


if __name__ == "__main__":
    unittest.main()
