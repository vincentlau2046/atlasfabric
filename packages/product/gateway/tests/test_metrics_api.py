# /api/metrics 聚合 + /metrics Prometheus 文本（③-3 Task 4）。
import calendar
import http.client
import json
import unittest
import urllib.request

from atlasfabric_gateway import config
from atlasfabric_gateway.observability import (aggregate_by_pool,
                                               aggregate_metrics,
                                               render_prometheus,
                                               resolve_window)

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


class Block11S3WindowBoundaryTest(unittest.TestCase):
    """块11 O5 缺口3（S3）：day/month 边界窗——from_ts 取「日/月边界」而非
    now-秒。时区口径与既有 ts 写入一致（requestlog.record → config.now_iso()
    = UTC），日/月边界按 UTC 计算（如实结论：写入侧无本地时区成分，取本地
    时区反而与 ts 列字典序比较面错位）。"""

    def test_day_window_boundary(self):
        now = calendar.timegm((2026, 12, 12, 15, 30, 45))
        self.assertEqual(resolve_window("day", now=now),
                         ("day", "2026-12-12T00:00:00Z"))

    def test_month_window_boundary(self):
        now = calendar.timegm((2026, 12, 12, 15, 30, 45))
        self.assertEqual(resolve_window("month", now=now),
                         ("month", "2026-12-01T00:00:00Z"))

    def test_day_boundary_crosses_midnight(self):
        # 跨零点：零点后 1 秒起算当日零点
        now = calendar.timegm((2026, 12, 12, 0, 0, 1))
        self.assertEqual(resolve_window("day", now=now)[1],
                         "2026-12-12T00:00:00Z")

    def test_month_boundary_crosses_month_start(self):
        # 跨月初：月初 30 秒起算当月一日零点
        now = calendar.timegm((2026, 12, 1, 0, 0, 30))
        self.assertEqual(resolve_window("month", now=now)[1],
                         "2026-12-01T00:00:00Z")

    def test_existing_windows_unregressed(self):
        # 兼容窗形状不变：1h|24h|7d 仍 now-秒、all 仍 None、非法仍回退 24h
        now = calendar.timegm((2026, 12, 12, 15, 30, 45))
        self.assertEqual(resolve_window("1h", now=now),
                         ("1h", "2026-12-12T14:30:45Z"))
        self.assertEqual(resolve_window("24h", now=now)[0], "24h")
        self.assertEqual(resolve_window("7d", now=now)[0], "7d")
        self.assertIsNone(resolve_window("all", now=now)[1])
        self.assertEqual(resolve_window("bogus", now=now)[0], "24h")
        self.assertEqual(resolve_window(None, now=now)[0], "24h")


_POOL_SUMMARY_FALLBACK = {
    "v": 1, "pool": "fabric-alpha", "protocol": "openai",
    "config_revision": 3, "requested_model": "fabric-alpha",
    "first_attempted": {"candidate_id": "c1", "provider": None,
                        "requested_model_id": "local-model",
                        "actual_model_id": "local-model"},
    "final_target": {"candidate_id": "c2", "provider": "cloud-synth",
                     "requested_model_id": "phys-model-x",
                     "actual_model_id": "phys-model-x"},
    "attempt_count": 2, "retry_count": 0, "fallback_count": 1,
    "outcome": "ok", "attempts": [],
}


def _pool_row(summary, duration_ms, ttft_ms, tin, tout):
    return {"pool_summary": summary, "duration_ms": duration_ms,
            "ttft_ms": ttft_ms, "tokens_in": tin, "tokens_out": tout}


class Block11S3ByPoolTest(unittest.TestCase):
    """块11 O5 缺口3（S3）：by_pool 池聚合（pool_summary 列）——R-O5-6
    双表独立：by_pool（用户视角，池聚合含兜底）与 by_model（物理落点视角）
    各自独立计算，同一请求数据两表归置维度不同，严禁合并视图。"""

    def test_by_pool_aggregation_exact_numbers(self):
        rows = [
            _pool_row(_POOL_SUMMARY_FALLBACK, 100, 20, 10, 5),
            _pool_row({**_POOL_SUMMARY_FALLBACK, "pool": "fabric-alpha",
                       "first_attempted": _POOL_SUMMARY_FALLBACK["final_target"],
                       "final_target": _POOL_SUMMARY_FALLBACK["final_target"],
                       "attempt_count": 1, "fallback_count": 0,
                       "outcome": "ok"},
                      200, 30, 8, 4),
            _pool_row({**_POOL_SUMMARY_FALLBACK, "pool": "fabric-alpha",
                       "attempt_count": 1, "fallback_count": 0,
                       "outcome": "upstream_error"},
                      300, None, 0, 0),
        ]
        out = aggregate_by_pool(rows)
        self.assertEqual(len(out), 1)
        row = out[0]
        self.assertEqual(row["pool"], "fabric-alpha")
        self.assertEqual(row["requests"], 3)
        self.assertEqual(row["successes"], 2)
        self.assertAlmostEqual(row["success_rate"], 0.666667, places=5)
        # 主力直达（未换目标）vs 自动兜底次数：r1 兜底 1 次；r2/r3 直达
        self.assertEqual(row["primary_direct"], 2)
        self.assertEqual(row["fallbacks"], 1)
        self.assertEqual(row["duration_p50_ms"], 200)
        self.assertAlmostEqual(row["duration_p95_ms"], 290.0)
        self.assertEqual(row["ttft_p50_ms"], 25)  # [20,30] 线性内插
        self.assertEqual(row["tokens_in"], 18)
        self.assertEqual(row["tokens_out"], 9)

    def test_by_pool_empty_rows_zero_shape(self):
        self.assertEqual(aggregate_by_pool([]), [])

    def test_by_pool_and_by_model_independent_dimensions(self):
        """走池兜底的同一请求：by_pool 归池（fabric-alpha，兜底 1 次），
        by_model 归物理落点（cloud-synth/phys-model-x）——两表数字不同维、
        独立成立；非池请求只入 by_model/totals，不入 by_pool。"""
        metrics_rows = [
            # 池兜底请求：账目 model 列 = 物理落点（A-PS3 语义）
            {"ts": "2026-12-12T10:00:00Z", "model": "cloud-synth/phys-model-x",
             "status": 200, "duration_ms": 100, "ttft_ms": 20,
             "tokens_in": 10, "tokens_in_cached": 2, "tokens_out": 5,
             "error": None},
            # 直连（非池）请求
            {"ts": "2026-12-12T10:01:00Z", "model": "local-model",
             "status": 200, "duration_ms": 50, "ttft_ms": 10,
             "tokens_in": 7, "tokens_in_cached": 0, "tokens_out": 3,
             "error": None},
        ]
        pool_rows = [_pool_row(_POOL_SUMMARY_FALLBACK, 100, 20, 10, 5)]
        stats = aggregate_metrics(metrics_rows, "day",
                                  "2026-12-12T00:00:00Z",
                                  "2026-12-12T10:02:00Z")
        by_pool = aggregate_by_pool(pool_rows)
        # by_pool：仅池路由请求归池
        self.assertEqual(len(by_pool), 1)
        self.assertEqual(by_pool[0]["pool"], "fabric-alpha")
        self.assertEqual(by_pool[0]["requests"], 1)
        self.assertEqual(by_pool[0]["fallbacks"], 1)
        self.assertEqual(by_pool[0]["primary_direct"], 0)
        self.assertEqual(by_pool[0]["successes"], 1)
        # by_model：同一兜底请求归物理落点（不归池名），直连请求独立成行
        by_model = {m["model"]: m for m in stats["by_model"]}
        self.assertEqual(set(by_model),
                         {"cloud-synth/phys-model-x", "local-model"})
        self.assertNotIn("fabric-alpha", by_model)
        self.assertEqual(by_model["cloud-synth/phys-model-x"]["requests"], 1)
        # 两表数字可不同：totals=2 行、by_pool 合计 1 行、by_model 合计 2 行
        self.assertEqual(stats["totals"]["requests"], 2)
        self.assertEqual(sum(r["requests"] for r in by_pool), 1)
        self.assertEqual(sum(m["requests"] for m in stats["by_model"]), 2)


class Block11S3MetricsHttpTest(unittest.TestCase):
    """/api/metrics handler 接线：day/month 窗 + by_pool 键增量（兼容窗不回归）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _get(self, window):
        with urllib.request.urlopen(
                f"{self.gw.base_url}/api/metrics?window={window}",
                timeout=5) as r:
            return json.loads(r.read())

    def test_day_month_windows_and_by_pool_key(self):
        for window in ("day", "month"):
            out = self._get(window)
            self.assertEqual(out["window"], window)
            self.assertTrue(out["from_ts"].endswith("T00:00:00Z"), window)
            if window == "month":
                self.assertEqual(out["from_ts"][8:10], "01")
            self.assertEqual(out["by_pool"], [])  # 无池请求 → 空表（形状在场）

    def test_legacy_windows_still_served(self):
        for window in ("1h", "24h", "7d", "all"):
            out = self._get(window)
            self.assertEqual(out["window"], window)
            self.assertIn("by_model", out)
            self.assertIn("by_pool", out)  # 增量键并存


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
