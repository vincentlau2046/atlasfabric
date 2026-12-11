# 块10 O4 S5：第二层余量头捕获（ledger progress.md S5 + F-O4-3 头名清单
# + R-O4-5 原始头值不落日志 + 热路径纪律：只取白名单头名、无网络无重 IO）。
# 全部 fixture 用合成头值/合成 provider 名。
import json
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import oauth, quota
from tests._harness import GatewayFixture
from tests.test_bridge_http import call

PROVIDER = "synthetic-capture-provider"


def _getter(headers):
    return lambda name: headers.get(name)


class QuotaHeaderStoreTest(unittest.TestCase):
    def setUp(self):
        self.store = quota.QuotaHeaderStore(ttl_s=300.0)
        self.t0 = 1_000_000.0

    def test_whitelist_headers_map_to_canonical_fields(self):
        fields = self.store.capture(
            PROVIDER, "acct-1", _getter({
                "anthropic-ratelimit-requests-limit": "50",
                "anthropic-ratelimit-requests-remaining": "49",
                "anthropic-ratelimit-requests-reset": "3600",
                "anthropic-ratelimit-tokens-limit": "100000",
                "anthropic-ratelimit-tokens-remaining": "99000",
                "anthropic-ratelimit-tokens-reset": "7200",
            }), now=self.t0)
        self.assertEqual(fields, {
            "requests_limit": 50.0, "requests_remaining": 49.0,
            "requests_reset": 3600.0, "tokens_limit": 100000.0,
            "tokens_remaining": 99000.0, "tokens_reset": 7200.0})

    def test_x_ratelimit_family_maps_same_fields(self):
        fields = self.store.capture(
            PROVIDER, "endpoint", _getter({
                "x-ratelimit-limit-requests": "100",
                "x-ratelimit-remaining-requests": "80",
                "x-ratelimit-reset-requests": "60",
                "x-ratelimit-limit-tokens": "200000",
                "x-ratelimit-remaining-tokens": "150000",
                "x-ratelimit-reset-tokens": "3000",
            }), now=self.t0)
        self.assertEqual(fields, {
            "requests_limit": 100.0, "requests_remaining": 80.0,
            "requests_reset": 60.0, "tokens_limit": 200000.0,
            "tokens_remaining": 150000.0, "tokens_reset": 3000.0})

    def test_anthropic_family_precedence_on_overlap(self):
        fields = self.store.capture(
            PROVIDER, "acct-1", _getter({
                "x-ratelimit-remaining-tokens": "1",
                "anthropic-ratelimit-tokens-remaining": "2",
            }), now=self.t0)
        self.assertEqual(fields, {"tokens_remaining": 2.0})

    def test_non_numeric_and_unknown_headers_dropped(self):
        # 非数值值丢弃不崩（F-O4-3）；未知头名忽略；retry-after 不入余量面
        fields = self.store.capture(
            PROVIDER, "acct-1", _getter({
                "anthropic-ratelimit-requests-limit": "not-a-number",
                "anthropic-ratelimit-requests-reset": "2026-12-11T20:00:00Z",
                "x-ratelimit-limit-tokens": "1e999",
                "retry-after": "30",
                "x-synthetic-unknown": "123",
                "x-ratelimit-remaining-tokens": "42.5",
            }), now=self.t0)
        self.assertEqual(fields, {"tokens_remaining": 42.5})

    def test_empty_capture_stores_nothing(self):
        self.store.capture(PROVIDER, "acct-1", _getter({}), now=self.t0)
        self.assertEqual(self.store.view(now=self.t0), [])

    def test_view_keys_by_provider_and_account_or_endpoint(self):
        self.store.capture(PROVIDER, "acct-1", _getter(
            {"x-ratelimit-remaining-tokens": "10"}), now=self.t0)
        self.store.capture(PROVIDER, "http://synthetic.invalid/v1", _getter(
            {"x-ratelimit-remaining-tokens": "20"}), now=self.t0)
        rows = self.store.view(now=self.t0)
        self.assertEqual(
            sorted((r["provider"], r["key"], r["fields"]["tokens_remaining"])
                   for r in rows),
            [(PROVIDER, "acct-1", 10.0),
             (PROVIDER, "http://synthetic.invalid/v1", 20.0)])

    def test_ttl_expiry_and_update(self):
        self.store.capture(PROVIDER, "acct-1", _getter(
            {"x-ratelimit-remaining-tokens": "10"}), now=self.t0)
        self.store.capture(PROVIDER, "acct-1", _getter(
            {"x-ratelimit-remaining-tokens": "9"}), now=self.t0 + 1)
        self.assertEqual(
            self.store.view(now=self.t0 + 2)[0]["fields"]["tokens_remaining"],
            9.0)  # 同键覆盖为最新
        self.assertEqual(self.store.view(now=self.t0 + 301), [])  # TTL 过期

    def test_raw_header_values_never_logged_or_stored(self):
        # R-O4-5：捕获面只存数值——原始头值（含畸形文本）不出现在任何状态/
        # 视图序列化里（不落日志：捕获路径零日志调用）
        raw = "secret-ish-text-12345"
        self.store.capture(PROVIDER, "acct-1", _getter(
            {"x-ratelimit-remaining-tokens": raw}), now=self.t0)
        dump = json.dumps(self.store.view(now=self.t0),
                          default=lambda o: str(o))
        self.assertNotIn(raw, dump)

    def test_capture_thread_safety(self):
        errors: list[Exception] = []

        def worker(i: int) -> None:
            try:
                for j in range(50):
                    self.store.capture(
                        PROVIDER, f"acct-{(i + j) % 8}", _getter(
                            {"x-ratelimit-remaining-tokens": str(i * 50 + j)}),
                        now=self.t0)
                    self.store.view(now=self.t0)
            except Exception as exc:  # noqa: BLE001 — 收集后统一断言
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,))
                   for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
        self.assertEqual(errors, [])
        self.assertEqual(len(self.store.view(now=self.t0)), 8)


class _CaptureStubHandler(BaseHTTPRequestHandler):
    """云上游桩：响应携合成 ratelimit 头 + 记录 Authorization（S5 HTTP 面）。"""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in self.server.owner.ratelimit_headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._json(200, {"data": [{"id": "synthetic-model"}]})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        self.server.owner.auths.append(
            self.headers.get("Authorization") or "")
        self._json(200, {"id": "chatcmpl-s5", "choices": [{"message": {
            "role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1}})


class _CaptureStub:
    def __init__(self, ratelimit_headers=None):
        self.ratelimit_headers = ratelimit_headers or {}
        self.auths: list[str] = []
        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), _CaptureStubHandler)
        self._srv.owner = self
        self._srv.daemon_threads = True
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self._srv.server_address[1]}"

    def stop(self):
        self._srv.shutdown()
        self._srv.server_close()


class HeaderCaptureHttpTest(unittest.TestCase):
    """S5 挂点线契约：转发主路径一次轻量提取 → /admin/quota 并位展示。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": "gw-test-key"}]})
        self.assertEqual(code, 200)
        self.headers = {
            "anthropic-ratelimit-requests-remaining": "49",
            "x-ratelimit-remaining-tokens": "99000",
            "x-ratelimit-remaining-requests": "bogus-text",  # 非数值丢弃
        }
        self.stub = _CaptureStub(self.headers)
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                PROVIDER: {"enabled": True,
                           "openai_base": self.stub.base_url + "/v1",
                           "enabled_models": ["synthetic-model"],
                           "model_specs": {}, "aliases": {}},
            }, "retired_aliases": {}}, 0)

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _infer(self, path="/v1/chat/completions", model="synthetic-model"):
        req = urllib.request.Request(
            self.gw.base_url + path,
            data=json.dumps({"model": model, "messages": []}).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer gw-test-key"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_direct_path_captures_headers_into_admin_quota(self):
        status, _ = self._infer()
        self.assertEqual(status, 200)
        code, out = call(f"{self.gw.base_url}/admin/quota")
        self.assertEqual(code, 200)
        rows = [r for r in out["captures"] if r["provider"] == PROVIDER]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["key"], self.stub.base_url + "/v1")
        self.assertEqual(rows[0]["fields"],
                         {"requests_remaining": 49.0,
                          "tokens_remaining": 99000.0})
        # 非数值原始头值不入视图（R-O4-5）
        self.assertNotIn("bogus-text", json.dumps(out))

    def test_capture_updates_on_subsequent_requests(self):
        self._infer()
        self.headers["x-ratelimit-remaining-tokens"] = "90000"
        self._infer()
        code, out = call(f"{self.gw.base_url}/admin/quota")
        rows = [r for r in out["captures"] if r["provider"] == PROVIDER]
        self.assertEqual(len(rows), 1)  # 同键覆盖不重复入账
        self.assertEqual(rows[0]["fields"]["tokens_remaining"], 90000.0)

    def test_pool_path_captures_headers(self):
        code, _ = call(f"{self.gw.base_url}/admin/pools", "PUT",
                       {"expected_revision": 0, "pools": {"fabric-s5": {
                           "enabled": True, "strategy": "priority_failover",
                           "allowed_locations": ["cloud"],
                           "allow_cross_location": False,
                           "max_attempts": 3, "deadline_ms": 60000,
                           "candidates": [
                               {"id": "c1", "priority": 1, "kind": "cloud",
                                "provider": PROVIDER,
                                "model_id": "synthetic-model"}]}}})
        self.assertEqual(code, 200)
        status, out = self._infer(path="/pool/s5/v1/chat/completions",
                                  model="hardcoded")
        self.assertEqual(status, 200, out)
        code, out = call(f"{self.gw.base_url}/admin/quota")
        rows = [r for r in out["captures"] if r["provider"] == PROVIDER]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["fields"]["tokens_remaining"], 99000.0)

    def test_no_headers_captured_leaves_no_captures_entry(self):
        self.stub.ratelimit_headers = {}
        status, _ = self._infer()
        self.assertEqual(status, 200)
        code, out = call(f"{self.gw.base_url}/admin/quota")
        self.assertEqual([r for r in out["captures"]
                          if r["provider"] == PROVIDER], [])


if __name__ == "__main__":
    unittest.main()
