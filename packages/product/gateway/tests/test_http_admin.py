# 管理 API 契约（实施计划 Task 3）：CAS 409/400、全集替换、健康与状态。
import json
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

    def test_put_revision_conflict_409(self):
        ok_body = {"expected_revision": 0, "upstreams": {"u1": {"base_url": "http://127.0.0.1:9", "api_key": "k", "models": ["demo-model"]}}}
        code, out = call(f"{self.gw.base_url}/admin/upstreams", "PUT", ok_body)
        self.assertEqual((code, out["revision"]), (200, 1))
        code, out = call(f"{self.gw.base_url}/admin/upstreams", "PUT", ok_body)
        self.assertEqual(code, 409)
        self.assertEqual(out["error"], "revision_conflict")
        self.assertEqual(out["current_revision"], 1)

    def test_put_invalid_url_400(self):
        code, out = call(f"{self.gw.base_url}/admin/upstreams", "PUT", {
            "expected_revision": 0,
            "upstreams": {"u1": {"base_url": "ftp://not-http", "api_key": "k", "models": ["demo-model"]}},
        })
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "invalid_config")
        self.assertTrue(out["issues"])

    def test_admin_full_set_replace(self):
        base = {"base_url": "http://127.0.0.1:9", "api_key": "k", "models": ["demo-model"]}
        call(f"{self.gw.base_url}/admin/upstreams", "PUT", {"expected_revision": 0, "upstreams": {"a": base, "b": base}})
        code, out = call(f"{self.gw.base_url}/admin/upstreams", "PUT", {"expected_revision": 1, "upstreams": {"b": base}})
        self.assertEqual((code, out["revision"]), (200, 2))
        _, view = call(f"{self.gw.base_url}/admin/upstreams")
        self.assertEqual(set(view["upstreams"]), {"b"})


if __name__ == "__main__":
    unittest.main()
