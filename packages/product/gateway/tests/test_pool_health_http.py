"""R1 · T-10/T-11——/admin/pools/status health 投影 HTTP 契约（AC-10/AC-11）。

· 旧客户端兼容：协议键（openai/anthropic decisions）原样保留，health 为附加字段；
· 零漂移：同态反复读取——状态/计数/候选序不变，remaining_ms 单调不增；
· 隔离域：同端点两模型（endpoint 键连坐）、同模型两端点（target 键隔离）。
"""

import json
import unittest
import urllib.error
import urllib.request

from atlasfabric_gateway import cloud as cloud_mod

from tests._harness import GatewayFixture

KEY = "sk-af-health-test"
CHAT = "/v1/chat/completions"


def call(url: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {KEY}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except ValueError:
            return e.code, {}


def _cloud(cid, priority, provider, model_id="cloud-model"):
    return {"id": cid, "priority": priority, "kind": "cloud",
            "provider": provider, "model_id": model_id}


class _BodyStub:
    """最小 JSON 上游桩（与 test_pools_dataplane.BodyStub 同形）。"""

    def __init__(self, status, body):
        self.status, self.body = status, body
        import threading
        from http.server import BaseHTTPRequestHandler, HTTPServer
        outer = self

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                payload = json.dumps(outer.body).encode()
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *a):
                pass

        self._srv = HTTPServer(("127.0.0.1", 0), H)
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)

    @property
    def base_url(self):
        return f"http://127.0.0.1:{self._srv.server_address[1]}"

    def start(self):
        self._thread.start()

    def stop(self):
        self._srv.shutdown()
        self._srv.server_close()


_UPSTREAM_OK = {"id": "chatcmpl-ok", "choices": [{"message": {"content": "pong"}}]}


class PoolHealthHttpTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        call(f"{self.gw.base_url}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": KEY}]})
        self.stubs = []
        self._providers = {}

    def tearDown(self):
        for s in self.stubs:
            s.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _provider(self, name, status):
        stub = _BodyStub(status, _UPSTREAM_OK if status == 200
                         else {"error": {"message": "denied"}})
        stub.start()
        self.stubs.append(stub)
        self._providers[name] = {"enabled": True,
                                 "openai_base": stub.base_url,
                                 "anthropic_base": None,
                                 "enabled_models": ["cloud-model"],
                                 "model_specs": {}, "aliases": {}}
        try:
            _, cur = call(f"{self.gw.base_url}/api/../admin/../config/cloud")
        except Exception:
            cur = None
        # 直接读盘取当前 revision（CAS 写）
        import json as _json
        rev = 0
        try:
            cloud_file = self.gw.root / "config" / "cloud.json"
            rev = int(_json.loads(cloud_file.read_text(encoding="utf-8")).get("revision", 0))
        except (OSError, ValueError):
            rev = 0
        cloud_mod.write_cloud(self.gw.root, {"providers": self._providers,
                                             "retired_aliases": {}}, rev)
        return stub

    def _put_pool(self, name, candidates):
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0, "pools": {name: {
                             "enabled": True, "strategy": "priority_failover",
                             "allowed_locations": ["cloud"],
                             "allow_cross_location": False,
                             "max_attempts": 3, "deadline_ms": 60000,
                             "candidates": candidates}}})
        self.assertEqual(code, 200, out)

    def _status(self):
        code, out = call(f"{self.gw.base_url}/admin/pools/status")
        self.assertEqual(code, 200)
        return code, out

    def test_health_projection_after_401_cooldown(self):
        self._provider("prov-401", 401)
        self._provider("prov-ok", 200)
        self._put_pool("fabric-h", [_cloud("c1", 1, "prov-401"),
                                    _cloud("c2", 2, "prov-ok")])
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-h", "messages": []})
        self.assertEqual(code, 200, out)  # c1 冷却后切 c2 成功
        _, st = self._status()
        pool = st["pools"]["fabric-h"]
        # 旧客户端兼容：协议键与决策表原样在场
        self.assertIn("openai", pool)
        self.assertIn("decisions", pool["openai"])
        # health 投影在场
        h = pool["health"]
        self.assertIn("observed_at", h)
        c1, c2 = h["candidates"]["c1"], h["candidates"]["c2"]
        self.assertEqual(c1["state"], "cooling")
        self.assertEqual(c1["scope"], "endpoint")
        self.assertGreater(c1["remaining_ms"], 40_000)
        self.assertEqual(c2["state"], "healthy")
        self.assertIsNotNone(c2["last_success_at"])
        # 池级摘要（R2：全排除时的可知最早机会 = 冷却候选最小剩余）
        self.assertEqual(h["summary"]["openai"]["available"], 1)
        self.assertEqual(h["summary"]["openai"]["total"], 2)
        self.assertIsNotNone(h["summary"]["openai"]["earliest_recovery_ms"])
        self.assertGreater(h["summary"]["openai"]["earliest_recovery_ms"], 40_000)

    def test_zero_drift_on_repeat_reads(self):
        self._provider("prov-401", 401)
        self._provider("prov-ok", 200)
        self._put_pool("fabric-h", [_cloud("c1", 1, "prov-401"),
                                    _cloud("c2", 2, "prov-ok")])
        call(f"{self.gw.base_url}{CHAT}", "POST",
             {"model": "fabric-h", "messages": []})
        _, a = self._status()
        _, b = self._status()
        ha = a["pools"]["fabric-h"]["health"]
        hb = b["pools"]["fabric-h"]["health"]
        self.assertEqual(list(ha["candidates"]), list(hb["candidates"]), "候选序稳定")
        self.assertEqual([c["state"] for c in ha["candidates"].values()],
                         [c["state"] for c in hb["candidates"].values()])
        # 计数无漂移（最早机会按秒递减属设计——单独断言单调不增）
        for proto in ("openai", "anthropic"):
            sa = dict(ha["summary"][proto]); sb = dict(hb["summary"][proto])
            ea, eb = sa.pop("earliest_recovery_ms"), sb.pop("earliest_recovery_ms")
            self.assertEqual(sa, sb, f"{proto} 计数无漂移")
            if ea is not None and eb is not None:
                self.assertLessEqual(eb, ea, f"{proto} 最早机会单调不增")
        c1a = ha["candidates"]["c1"]
        c1b = hb["candidates"]["c1"]
        self.assertLessEqual(c1b["remaining_ms"], c1a["remaining_ms"],
                             "剩余时间单调不增（同一冷却截止）")

    def test_same_endpoint_two_models_shared_scope(self):
        # 同端点两模型：401 端点键冷却连坐两个候选（scope=endpoint）
        self._provider("prov-401", 401)
        self._provider("prov-ok", 200)
        self._put_pool("fabric-h", [_cloud("c1", 1, "prov-401", "model-a"),
                                    _cloud("c2", 2, "prov-401", "model-b")])
        call(f"{self.gw.base_url}{CHAT}", "POST",
             {"model": "fabric-h", "messages": []})
        _, st = self._status()
        h = st["pools"]["fabric-h"]["health"]["candidates"]
        self.assertEqual(h["c1"]["state"], "cooling")
        self.assertEqual(h["c2"]["state"], "cooling")
        self.assertEqual(h["c1"]["scope"], "endpoint")
        self.assertEqual(h["c2"]["scope"], "endpoint")

    def test_same_model_two_endpoints_isolated(self):
        # 同模型两端点：404 目标键只隔离命中端点+该模型（target scope）
        self._provider("prov-404", 404)
        self._provider("prov-ok", 200)
        self._put_pool("fabric-h", [_cloud("c1", 1, "prov-404", "cloud-model"),
                                    _cloud("c2", 2, "prov-ok", "cloud-model")])
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-h", "messages": []})
        self.assertEqual(code, 404, out)  # 动作表：404 终止不回退（目标键隔离）
        _, st = self._status()
        h = st["pools"]["fabric-h"]["health"]["candidates"]
        self.assertEqual(h["c1"]["state"], "cooling")
        self.assertEqual(h["c1"]["scope"], "target", "404 隔离仅该物理模型")
        self.assertNotEqual(h["c2"]["state"], "cooling", "不连坐其他端点")


if __name__ == "__main__":
    unittest.main()
