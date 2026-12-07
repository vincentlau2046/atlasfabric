# /api/metrics 聚合 + /metrics Prometheus 文本（③-3 Task 4）。
import http.client
import json
import unittest
import urllib.request

from atlasfabric_gateway import config
from atlasfabric_gateway.observability import aggregate_metrics, render_prometheus

from tests._harness import GatewayFixture, seed_upstreams
from tests._stub import StubUpstream

CHAT = "/v1/chat/completions"
KEY = "sk-e2e-local-0000000000000000"


def _row(ts, model, status, duration_ms, ttft_ms=None, tin=0, tcached=0, tout=0, error=None):
    return {"ts": ts, "model": model, "status": status, "duration_ms": duration_ms,
            "ttft_ms": ttft_ms, "tokens_in": tin, "tokens_in_cached": tcached,
            "tokens_out": tout, "error": error}


class AggregateMetricsTest(unittest.TestCase):
    def test_mixed_rows_exact_numbers(self):
        rows = [
            _row("2026-12-05T10:00:00Z", "m1", 200, 100, 20, 10, 4, 5),
            _row("2026-12-05T10:01:00Z", "m1", 200, 200, 30, 10, 0, 8),
            _row("2026-12-05T10:02:00Z", "m1", 500, 300, None, 0, 0, 0, "upstream_unreachable"),
            _row("2026-12-05T10:03:00Z", "m2", 200, 400, 50, 100, 0, 50),
        ]
        out = aggregate_metrics(rows, "24h", "2026-12-05T09:00:00Z", "2026-12-05T11:00:00Z")
        self.assertEqual(out["totals"]["requests"], 4)
        self.assertEqual(out["totals"]["errors"], 1)
        self.assertEqual(out["totals"]["tokens_in"], 120)
        self.assertEqual(out["totals"]["tokens_in_cached"], 4)
        self.assertEqual(out["totals"]["tokens_out"], 63)
        by_model = {m["model"]: m for m in out["by_model"]}
        # p50/p95：排序 [100,200,300] 线性内插 pos=(n-1)*q
        self.assertEqual(by_model["m1"]["duration_p50_ms"], 200)
        self.assertAlmostEqual(by_model["m1"]["duration_p95_ms"], 290.0)
        self.assertEqual(by_model["m2"]["requests"], 1)
        self.assertEqual(out["by_status"], {"2xx": 3, "4xx": 0, "5xx": 1})

    def test_empty_rows_zero_shape(self):
        out = aggregate_metrics([], "1h", "2026-12-05T10:00:00Z", "2026-12-05T11:00:00Z")
        self.assertEqual(out["totals"], {"requests": 0, "errors": 0, "error_rate": 0.0,
                                         "tokens_in": 0, "tokens_in_cached": 0, "tokens_out": 0})
        self.assertEqual(out["by_model"], [])
        self.assertEqual(out["by_status"], {"2xx": 0, "4xx": 0, "5xx": 0})

    def test_window_fallback_invalid(self):
        from atlasfabric_gateway.observability import resolve_window
        window, from_ts = resolve_window("bogus", now=1700000000.0)
        self.assertEqual(window, "24h")

    def test_null_token_legacy_rows_count_as_zero(self):
        rows = [_row("2026-12-05T10:00:00Z", "m1", 200, 100, None, None, None, None)]
        out = aggregate_metrics(rows, "24h", "2026-12-05T09:00:00Z", "2026-12-05T11:00:00Z")
        self.assertEqual(out["totals"]["tokens_in"], 0)
        m = out["by_model"][0]
        self.assertIsNone(m["ttft_p50_ms"])  # 无 TTFT 数据 → None（不伪造）


class RenderPrometheusTest(unittest.TestCase):
    def test_families_and_escaping(self):
        stats = {"totals": {"requests": 12, "errors": 2, "tokens_in": 30,
                            "tokens_in_cached": 4, "tokens_out": 20},
                 "by_model": [{"model": 'we"ird\\model', "requests": 5, "errors": 1,
                               "tokens_in": 10, "tokens_in_cached": 0, "tokens_out": 3}],
                 "by_status": {"2xx": 10, "4xx": 0, "5xx": 2}}
        text = render_prometheus(stats, anomalies_count=7, anomalies_by={"auth|warning": 7},
                                 engines_owned=2, version="0.1.4")
        self.assertIn("atlasfabric_requests_total", text)
        self.assertIn("atlasfabric_request_duration", text)
        self.assertIn("atlasfabric_tokens_total", text)
        self.assertIn("atlasfabric_anomalies_active 7", text)
        self.assertIn('model="we\\"ird\\\\model"', text)  # 引号与反斜杠转义
        self.assertIn("atlasfabric_engines_owned 2", text)
        self.assertIn("atlasfabric_build_info{version=\"0.1.4\"}", text)

    def test_http_metrics_after_two_requests(self):
        gw = GatewayFixture()
        stub = StubUpstream()
        stub.start({CHAT: ("json", (200, {"ok": True, "usage": {"prompt_tokens": 3, "completion_tokens": 2}}))})
        config.write_keys(gw.root, [{"id": "k1", "key": KEY}], 0)
        seed_upstreams(gw.root, {
            "u1": {"base_url": stub.base_url, "api_key": "sk-up", "models": ["demo-model"]}})
        try:
            conn = http.client.HTTPConnection("127.0.0.1", gw.port, timeout=5)
            conn.request("POST", CHAT, body=json.dumps({"model": "demo-model", "messages": []}).encode(),
                         headers={"Content-Type": "application/json", "Authorization": f"Bearer {KEY}"})
            conn.getresponse().read()
            conn.close()
            conn = http.client.HTTPConnection("127.0.0.1", gw.port, timeout=5)
            conn.request("POST", CHAT, body=json.dumps({"model": "demo-model"}).encode(),
                         headers={"Content-Type": "application/json", "Authorization": "Bearer sk-wrong"})
            conn.getresponse().read()
            conn.close()
            with urllib.request.urlopen(f"{gw.base_url}/api/metrics?window=1h", timeout=5) as r:
                out = json.loads(r.read())
            self.assertEqual(out["totals"]["requests"], 2)
            self.assertEqual(out["totals"]["errors"], 1)
            self.assertEqual(out["totals"]["tokens_in"], 3)
            with urllib.request.urlopen(f"{gw.base_url}/metrics", timeout=5) as r:
                self.assertTrue(r.headers["Content-Type"].startswith("text/plain"))
                body = r.read().decode()
            self.assertIn("atlasfabric_requests_total 2", body)
            self.assertIn("atlasfabric_anomalies_total", body)
        finally:
            gw.stop()
            stub.stop()
            gw.cleanup()


if __name__ == "__main__":
    unittest.main()
