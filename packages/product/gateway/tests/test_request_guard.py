# 终审修复（C4/I-C）：非 GET 本地守卫（Origin/Host 回环校验）+ key_name 审计列
# 不跨 keep-alive 请求残留。
import http.client
import json
import time
import unittest
import urllib.error
import urllib.request

from tests._harness import GatewayFixture


def call(url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class OriginGuardTest(unittest.TestCase):
    """C4：POST/PUT/DELETE 逐请求校验 Origin（若带）与 Host 须回环——
    浏览器跨源 CSRF 打管理面/数据面的通道关闭；curl/SDK（无 Origin）不受影响。"""

    def setUp(self):
        self.f = GatewayFixture()
        self.base = self.f.base_url
        self.port = self.base.rsplit(":", 1)[1]
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": "gw-guard-key"}]})

    def tearDown(self):
        self.f.stop()
        self.f.cleanup()

    def test_post_untrusted_origin_403(self):
        code, body = call(f"{self.base}/admin/packs/policy", "POST", {},
                          headers={"Origin": "https://evil.example"})
        self.assertEqual(code, 403)
        self.assertEqual(body["error"], "untrusted_origin")

    def test_post_untrusted_origin_inference_403(self):
        code, body = call(f"{self.base}/v1/chat/completions", "POST",
                          {"model": "x", "messages": []},
                          headers={"Origin": "https://evil.example",
                                   "Authorization": "Bearer gw-guard-key"})
        self.assertEqual(code, 403)
        self.assertEqual(body["error"], "untrusted_origin")

    def test_post_loopback_origins_pass(self):
        for host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}",
                     f"[::1]:{self.port}"):
            code, _ = call(f"{self.base}/admin/packs/policy", "POST", {},
                           headers={"Origin": f"http://{host}"})
            self.assertIn(code, (200, 400), host)  # 非 403 即守卫放行

    def test_post_no_origin_passes(self):
        code, _ = call(f"{self.base}/admin/packs/policy", "POST", {})
        self.assertIn(code, (200, 400))

    def test_post_prefix_trap_origin_403(self):
        # startswith("127.") 类前缀陷阱：127.0.0.1.evil.com 不是回环
        code, body = call(f"{self.base}/admin/packs/policy", "POST", {},
                          headers={"Origin": "http://127.0.0.1.evil.example"})
        self.assertEqual(code, 403)

    def test_put_untrusted_host_403(self):
        code, body = call(f"{self.base}/admin/keys", "PUT",
                          {"expected_revision": 1, "keys": []},
                          headers={"Host": "evil.example"})
        self.assertEqual(code, 403)
        self.assertEqual(body["error"], "untrusted_origin")

    def test_get_unaffected(self):
        # 守卫只针对非安全方法；GET（页面/查询）不设闸
        code, _ = call(f"{self.base}/admin/packs/policy")
        self.assertEqual(code, 200)


class KeyNameFreshnessTest(unittest.TestCase):
    """I-C：key_name 在请求入口重置——同一 keep-alive 连接上前一请求的
    审计名不得残留到无凭据的后继请求（否则 401/400 行误挂他人名）。"""

    def setUp(self):
        self.f = GatewayFixture()
        self.base = self.f.base_url
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 0,
              "keys": [{"id": "a1", "key": "gw-key-live", "name": "live-key"}]})

    def tearDown(self):
        self.f.stop()
        self.f.cleanup()

    def test_key_name_not_stale_across_keepalive(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.f.server.server_address[1])
        try:
            # 1) 带钥请求（命中审计名 live-key）
            conn.request("POST", "/v1/chat/completions",
                         body=json.dumps({"model": "no-such", "messages": []}),
                         headers={"Authorization": "Bearer gw-key-live",
                                  "Content-Type": "application/json"})
            r = conn.getresponse()
            r.read()
            self.assertEqual(r.status, 404)
            # 2) 同连接：坏 JSON、无凭据
            conn.request("POST", "/v1/chat/completions", body=b"{not-json",
                         headers={"Content-Type": "application/json"})
            r = conn.getresponse()
            r.read()
            self.assertEqual(r.status, 400)
        finally:
            conn.close()
        deadline = time.time() + 3
        rows = []
        while time.time() < deadline:
            _, rows = call(f"{self.base}/api/requests?limit=2",
                           headers={"Authorization": "Bearer gw-key-live"})
            if rows.get("requests"):
                break
            time.sleep(0.1)
        latest = rows["requests"][0]
        self.assertEqual(latest["status"], 400)
        self.assertIsNone(latest["key_name"],
                          f"无凭据请求不得残留前一请求的审计名：{latest}")


if __name__ == "__main__":
    unittest.main()
