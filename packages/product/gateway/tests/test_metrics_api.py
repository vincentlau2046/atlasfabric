# /api/metrics 聚合 + /metrics Prometheus 文本（③-3 Task 4）。
import calendar
import http.client
import json
import os
import sqlite3
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import config
from atlasfabric_gateway import requestlog as rl_mod
from atlasfabric_gateway.observability import (aggregate_by_pool,
                                               aggregate_metrics,
                                               render_prometheus,
                                               resolve_window)
from atlasfabric_gateway.requestlog import RequestLog

from tests._harness import GatewayFixture, seed_upstreams
from tests._stub import StubUpstream
from tests.test_bridge_http import CHAT, BodyStub, call as gw_call
from tests.test_pools_config import _pool
from tests.test_pools_dataplane import _UPSTREAM_OK, _cloud

KEY = "sk-e2e-local-0000000000000000"
BRIDGE_KEY = "gw-test-key"  # tests.test_bridge_http.call 附带的 Bearer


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
                                         "tokens_in": 0, "tokens_in_cached": 0, "tokens_out": 0,
                                         "p50_ms": 0, "p95_ms": 0,
                                         "ttft_p50_ms": None, "ttft_samples": 0})   # Q08 T1a 增键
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


class GoldenGlobalQuantileTest(unittest.TestCase):
    """Q08 T1a（F05-a，工作单 39cc）：totals 全局分位=窗口内全部有效原始
    样本直算——黄金样本 A 90×100ms + B 10×1000ms → 全局 p50=100（绝非
    by_model 加权 190）；无身份标签（凭据门剥离 by_model 后仍在场）。"""

    def test_golden_sample_global_quantiles(self):
        rows = ([_row("2026-12-12T00:00:00Z", "A", 200, 100, ttft_ms=100)
                 for _ in range(90)]
                + [_row("2026-12-12T00:00:00Z", "B", 200, 1000, ttft_ms=1000)
                   for _ in range(10)])
        stats = aggregate_metrics(rows, "7d",
                                  "2026-12-05T00:00:00Z", "2026-12-12T00:00:00Z")
        t = stats["totals"]
        self.assertEqual(t["p50_ms"], 100)
        self.assertEqual(t["p95_ms"], 1000)
        self.assertEqual(t["ttft_p50_ms"], 100)
        self.assertEqual(t["ttft_samples"], 100)
        self.assertNotIn("model", t)   # totals 无身份标签

    def test_ttft_missing_rows_null_and_sample_count_honest(self):
        rows = [_row("2026-12-12T00:00:00Z", "A", 200, 50) for _ in range(3)]
        stats = aggregate_metrics(rows, "1h",
                                  "2026-12-12T00:00:00Z", "2026-12-12T01:00:00Z")
        t = stats["totals"]
        self.assertIsNone(t["ttft_p50_ms"])   # 缺失不伪造 0（既有纪律）
        self.assertEqual(t["ttft_samples"], 0)
        self.assertEqual(t["p50_ms"], 50)

    def test_empty_rows_zero_shape_keeps_new_keys(self):
        stats = aggregate_metrics([], "1h", "2026-12-12T00:00:00Z",
                                  "2026-12-12T01:00:00Z")
        t = stats["totals"]
        self.assertEqual(t["p50_ms"], 0)
        self.assertIsNone(t["ttft_p50_ms"])
        self.assertEqual(t["ttft_samples"], 0)


class Block11S3WindowBoundaryTest(unittest.TestCase):
    """块11 O5 缺口3（S3）+ R-O5-7（P-O5-1 收编，推翻 S3 初版 UTC 锚）：
    day/month 为自然边界窗——from_ts 取「日/月边界」而非 now-秒；时区锚=
    网关本地时区（本地午夜/月首 → epoch → UTC ISO cutoff，与存储同轴经
    _sql_cutoff 归一）。理由：用户「今日/本月」直觉（单机本地网关产品语义）。
    测试经 TZ 注入钉死（POSIX tzset；用毕恢复，不污染同进程其他用例）。"""

    def _tz(self, name):
        self._old_tz = os.environ.get("TZ")
        os.environ["TZ"] = name
        time.tzset()
        self.addCleanup(self._restore_tz)

    def _restore_tz(self):
        if self._old_tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = self._old_tz
        time.tzset()

    def test_day_month_boundary_utc_tz_pinned(self):
        # TZ=UTC 钉：本地锚退化为 UTC 锚（原 S3 边界用例语义保留）
        self._tz("Etc/UTC")
        now = calendar.timegm((2026, 12, 12, 15, 30, 45))
        self.assertEqual(resolve_window("day", now=now),
                         ("day", "2026-12-12T00:00:00Z"))
        self.assertEqual(resolve_window("month", now=now),
                         ("month", "2026-12-01T00:00:00Z"))

    def test_day_boundary_crosses_local_midnight(self):
        # 本地时区 UTC+8：本地 12-12 00:00:01（= UTC 12-11 16:00:01）→ 当日零点
        self._tz("Asia/Shanghai")
        now = calendar.timegm((2026, 12, 11, 16, 0, 1))
        self.assertEqual(resolve_window("day", now=now)[1],
                         "2026-12-11T16:00:00Z")

    def test_local_half_hour_past_midnight_belongs_to_local_day(self):
        # R-O5-7 主语义钉：本地 00:30 请求归「当日」（UTC 锚会误归前一日）；
        # 该时刻写入的行计入当日窗（cutoff UTC 形与存储同轴）。
        self._tz("Asia/Shanghai")
        now = calendar.timegm((2026, 12, 11, 16, 30, 0))  # 本地 12-12 00:30
        self.assertEqual(resolve_window("day", now=now),
                         ("day", "2026-12-11T16:00:00Z"))
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        log = RequestLog(Path(td.name) / "requests.db")
        with mock.patch.object(rl_mod, "now_iso",
                               return_value="2026-12-11T16:30:00+00:00"):
            log.record(route="/v1/chat/completions", model="m", upstream="u",
                       status=200, duration_ms=5, request_bytes=1,
                       response_bytes=1)
        self.assertEqual(len(log.window_rows("2026-12-11T16:00:00Z")), 1)

    def test_month_boundary_crosses_local_month_start(self):
        # 本地 3-1 00:00:30（UTC+8 = UTC 2-28 16:00:30）→ 本地月首
        self._tz("Asia/Shanghai")
        now = calendar.timegm((2026, 2, 28, 16, 0, 30))
        self.assertEqual(resolve_window("month", now=now)[1],
                         "2026-02-28T16:00:00Z")

    def test_existing_windows_unregressed(self):
        # 兼容窗形状不变：1h|24h|7d 仍 now-秒（TZ 无关）、all 仍 None、非法
        # 仍回退 24h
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


class DailySeriesEndpointTest(unittest.TestCase):
    """Q08 T1b（#1 收口，工作单 39cc）：GET /api/metrics/daily?days=N——
    本地时区自然日桶+空日补 0+连续序列+days 钳制（1..30 非法回退 7）+
    no-store。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _get(self, query=""):
        req = urllib.request.Request(
            f"{self.gw.base_url}/api/metrics/daily{query}")
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, dict(r.headers), json.loads(r.read())

    def test_empty_root_returns_zero_filled_seven_days(self):
        code, headers, body = self._get("")
        self.assertEqual(code, 200)
        self.assertEqual(headers.get("Cache-Control"), "no-store")
        self.assertEqual(len(body["days"]), 7)
        self.assertEqual(body["days"][-1]["requests"], 0)   # 空日补 0
        for d in body["days"]:
            for k in ("date", "requests", "errors", "tokens_in",
                      "tokens_in_cached", "tokens_out"):
                self.assertIn(k, d)
        # 连续递增日期（本地自然日）
        from datetime import date as _d
        ds = [_d.fromisoformat(x["date"]) for x in body["days"]]
        self.assertEqual([(b - a).days for a, b in zip(ds, ds[1:])], [1] * 6)

    def test_rows_bucket_by_local_day_and_gaps_filled(self):
        # 三个自然日写入（含中间空日）：桶归本地日、空日 0、计数对
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        # 直接写生产日志库（GatewayFixture root data/requests.db）
        log = RequestLog(self.gw.root / "data" / "requests.db")
        from datetime import datetime as _dt, timedelta as _td, timezone as _tz
        now_utc = _dt.now(_tz.utc)
        # 相对日期：两天前 2 行（同一本地日不同小时）+ 三天半前 1 行
        #（中间空日）。稳定化（r31 点名归因）：原「4 天前 30 分」戳距
        # days=5 窗口最旧日边界仅 30 分钟——每日 00:00–00:30 本地时运行
        # 即落窗外（r30/r31 恰跨 00:30 边界）；移到 3.5 天前=窗内中部，
        # 与 -2d 对不同日、中间空日语义不变（test-only，不触生产）
        stamps = [now_utc - _td(days=2, hours=1), now_utc - _td(days=2, hours=3),
                  now_utc - _td(days=3, hours=12)]
        for ts in stamps:
            with mock.patch.object(rl_mod, "now_iso",
                                   return_value=ts.isoformat()):
                log.record(route="/v1/chat/completions", model="a",
                           upstream="u", status=200, duration_ms=10,
                           request_bytes=1, response_bytes=1,
                           tokens_in=5, tokens_out=2)
        code, _h, body = self._get("?days=5")
        self.assertEqual(code, 200)
        days = {d["date"]: d for d in body["days"]}
        self.assertEqual(len(body["days"]), 5)
        # 计数面按本地时区桶——具体日期随宿主 TZ 漂移，断言聚合总量与桶数
        self.assertEqual(sum(d["requests"] for d in body["days"]), 3)
        self.assertEqual(sum(d["tokens_in"] for d in body["days"]), 15)
        # 至少一个空日（3 行散在 ≤3 桶 < 5 天）
        self.assertLessEqual(sum(1 for d in body["days"] if d["requests"] > 0), 3)

    def test_days_clamped_and_invalid_falls_back_to_seven(self):
        for q, want in (("?days=0", 7), ("?days=31", 7), ("?days=abc", 7),
                        ("?days=1", 1), ("?days=30", 30)):
            code, _h, body = self._get(q)
            self.assertEqual(code, 200)
            self.assertEqual(len(body["days"]), want, q)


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
    """/api/metrics handler 接线：day/month 窗 + by_pool 键增量（兼容窗不回归）。
    S3b-4 起双表段按钥匙库校验——本类带有效凭据请求（enforced 缺省模式）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        config.write_keys(self.gw.root, [{"id": "k1", "key": KEY}], 0)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _get(self, window):
        req = urllib.request.Request(
            f"{self.gw.base_url}/api/metrics?window={window}",
            headers={"Authorization": f"Bearer {KEY}"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())

    def test_day_month_windows_and_by_pool_key(self):
        # from_ts 与 resolve_window 同算（R-O5-7 后边界锚=网关本地时区——
        # 断言对齐实现锚，TZ 无关；边界值本身由 WindowBoundary 测试 TZ 钉死）
        from atlasfabric_gateway.observability import resolve_window
        for window in ("day", "month"):
            out = self._get(window)
            self.assertEqual(out["window"], window)
            self.assertEqual(out["from_ts"], resolve_window(window)[1], window)
            self.assertEqual(out["by_pool"], [])  # 无池请求 → 空表（形状在场）
            self.assertIs(out["by_pool_truncated"], False)
            self.assertIn("by_pool_note", out)

    def test_legacy_windows_still_served(self):
        for window in ("1h", "24h", "7d", "all"):
            out = self._get(window)
            self.assertEqual(out["window"], window)
            self.assertIn("by_model", out)
            self.assertIn("by_pool", out)  # 增量键并存

    def test_by_pool_note_present_and_null_rows_excluded(self):
        # R-O5-8（P-O5-3 收编）：存量 NULL pool_summary 行（直连请求）不计入
        # by_pool 口径；响应带 by_pool_note 固定说明字段。
        req = urllib.request.Request(
            f"{self.gw.base_url}/v1/chat/completions",
            data=json.dumps({"model": "never-declared", "messages": []}).encode(),
            method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {KEY}"})
        try:
            urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError:
            pass  # 404 no_route 行照记（pool_summary = NULL）
        out = self._get("24h")
        self.assertEqual(out["by_pool"], [])   # NULL 摘要行不入口径
        self.assertIn("by_pool_note", out)     # 固定说明在场（RED：缺席）
        self.assertIn("NULL", out["by_pool_note"])


class Block11S3bSelectionFailureAccountingTest(unittest.TestCase):
    """S3b-1（安全评审四批 #3）：池命中但无就绪目标（选择失败）须入账——
    既有路径只记请求行、无 pool_summary → by_pool 可用性虚高。修后：该池
    by_pool 有 1 失败请求行（计入可用性；零 attempts/retries/fallbacks
    ——不计上游活动）。fixture 全合成（prov-ok/not-enabled）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = gw_call(f"{self.gw.base_url}/admin/keys", "PUT",
                          {"expected_revision": 0,
                           "keys": [{"id": "t", "key": BRIDGE_KEY}]})
        self.assertEqual(code, 200)
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-ok": {"enabled": True,
                                      "openai_base": "http://127.0.0.1:1",
                                      "anthropic_base": None,
                                      "enabled_models": ["cloud-model"],
                                      "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_selection_failure_counted_in_by_pool(self):
        code, out = gw_call(f"{self.gw.base_url}/admin/pools", "PUT",
                            {"expected_revision": 0,
                             "pools": {"fabric-sf": _pool(candidates=[
                                 _cloud("c1", 1, "prov-ok",
                                        model_id="not-enabled")])}})
        self.assertEqual(code, 200, out)
        code, out = gw_call(f"{self.gw.base_url}{CHAT}", "POST",
                            {"model": "fabric-sf", "messages": []})
        self.assertEqual(code, 503, out)
        self.assertEqual(out["status"], "no_ready_target", out)
        code, out = gw_call(f"{self.gw.base_url}/api/metrics?window=24h", "GET")
        self.assertEqual(code, 200, out)
        by_pool = {r["pool"]: r for r in out["by_pool"]}
        self.assertIn("fabric-sf", by_pool)        # RED：选择失败既有实现无行
        row = by_pool["fabric-sf"]
        self.assertEqual(row["requests"], 1)
        self.assertEqual(row["successes"], 0)      # 计入可用性（失败）
        self.assertEqual(row["primary_direct"], 0)  # 零 attempts：不计直达
        self.assertEqual(row["fallbacks"], 0)
        self.assertIs(out["by_pool_truncated"], False)


class Block11S3bBoundarySecondTest(unittest.TestCase):
    """S3b-2（安全评审四批 #4）：存储 ts（now_iso=+00:00 形）与窗口 cutoff
    （Z 形）同秒字典序错位——'+'(0x2B) < 'Z'(0x5A) 使恰在边界秒写入的行被
    排除（day/month 边界窗放大该既有瑕疵）。修后：边界秒行 day/month 与既有
    窗口均计入；展示时间戳（from_ts 响应字段）保持 Z 形（展示与 SQL cutoff
    分离）。"""

    def _log_with_row_at(self, ts, pool_summary=None):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        log = RequestLog(Path(td.name) / "requests.db")
        with mock.patch.object(rl_mod, "now_iso", return_value=ts):
            log.record(route="/v1/chat/completions", model="m", upstream="u",
                       status=200, duration_ms=5, request_bytes=1,
                       response_bytes=1, pool_summary=pool_summary)
        return log

    def test_boundary_second_row_counted_in_all_window_kinds(self):
        pool_summary = {"v": 1, "pool": "fabric-a", "outcome": "ok",
                        "attempt_count": 1, "retry_count": 0,
                        "fallback_count": 0}
        cases = [
            ("day", "2026-12-12T00:00:00Z", "2026-12-12T00:00:00+00:00"),
            ("month", "2026-12-01T00:00:00Z", "2026-12-01T00:00:00+00:00"),
            ("24h", "2026-12-05T09:00:00Z", "2026-12-05T09:00:00+00:00"),
            ("1h", "2026-12-05T09:00:00Z", "2026-12-05T09:00:00+00:00"),
        ]
        for name, cutoff, stored in cases:
            with self.subTest(window=name):
                log = self._log_with_row_at(stored,
                                            pool_summary=pool_summary)
                self.assertEqual(len(log.window_rows(cutoff)), 1, name)
                pool_rows, truncated = log.window_pool_rows(cutoff)
                self.assertEqual(len(pool_rows), 1, name)
                self.assertFalse(truncated, name)
                self.assertEqual(log.window_stats(cutoff)["totals"]["requests"],
                                 1, name)

    def test_row_before_boundary_still_excluded(self):
        # 边界前一秒的行仍被排除——规范化只修同秒错位，不放宽窗口
        log = self._log_with_row_at("2026-12-11T23:59:59+00:00")
        self.assertEqual(log.window_rows("2026-12-12T00:00:00Z"), [])


class Block11S3bPoolRowsCapTest(unittest.TestCase):
    """S3b-3（安全评审四批 #1）轻缓解：window_pool_rows 行上限 POOL_ROWS_MAX
    ——超限取最近 N 行 + truncated 标志（诚实降级）；恰好 N 行不误标
    （LIMIT N+1 探测）。独立读连接重构延后（ledger 记账，重审窗口 = O5
    用量观测实测负载）。"""

    def _log(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        return RequestLog(Path(td.name) / "requests.db")

    def _seed(self, log, n):
        for i in range(1, n + 1):
            log.record(route="/v1/chat/completions", model="m", upstream="u",
                       status=200, duration_ms=5, request_bytes=1,
                       response_bytes=1,
                       pool_summary={"v": 1, "pool": "fabric-a",
                                     "outcome": "ok", "attempt_count": 1,
                                     "retry_count": 0, "fallback_count": 0,
                                     "requested_model": f"r{i}"})

    def test_over_cap_keeps_most_recent_and_flags(self):
        log = self._log()
        self._seed(log, 5)
        with mock.patch.object(rl_mod, "POOL_ROWS_MAX", 3):
            rows, truncated = log.window_pool_rows(None)
        self.assertTrue(truncated)
        self.assertEqual([r["pool_summary"]["requested_model"] for r in rows],
                         ["r3", "r4", "r5"])  # 最近 3 行、时间序出参

    def test_exact_cap_not_flagged(self):
        log = self._log()
        self._seed(log, 3)
        with mock.patch.object(rl_mod, "POOL_ROWS_MAX", 3):
            rows, truncated = log.window_pool_rows(None)
        self.assertEqual(len(rows), 3)
        self.assertFalse(truncated)

    def test_under_cap_no_flag(self):
        log = self._log()
        self._seed(log, 2)
        with mock.patch.object(rl_mod, "POOL_ROWS_MAX", 3):
            rows, truncated = log.window_pool_rows(None)
        self.assertEqual(len(rows), 2)
        self.assertFalse(truncated)

    def test_http_response_carries_truncated_flag(self):
        gw = GatewayFixture()
        try:
            config.write_keys(gw.root, [{"id": "k1", "key": KEY}], 0)
            req = urllib.request.Request(
                f"{gw.base_url}/api/metrics?window=24h",
                headers={"Authorization": f"Bearer {KEY}"})
            with urllib.request.urlopen(req, timeout=5) as r:
                out = json.loads(r.read())
            self.assertIs(out["by_pool_truncated"], False)
        finally:
            gw.stop()
            gw.cleanup()


class Block11S3bMetricsSectionsAuthTest(unittest.TestCase):
    """S3b-4（安全评审四批 #2）现状核实（如实）：/api/metrics 全模式未门控
    （0.1.x 安全模型=回环绑定即边界，__main__ 拒非回环绑定；policy 只门数据
    面；console 同源 fetch 亦不带凭据）。处置：双表段（by_pool/by_model）
    policy 非 off 时按数据面同一钥匙库校验（Bearer/x-api-key、enabled、
    expires_at 同规），无有效凭据 → 段降级不返回（restricted_sections 标注，
    非 401——既有 totals/by_status 消费面零破坏）；off 模式恒放行。"""

    def _gw(self, policy=None):
        gw = GatewayFixture()
        self.addCleanup(gw.cleanup)   # LIFO：stop 先于 cleanup
        self.addCleanup(gw.stop)
        if policy is not None:
            config.write_security(gw.root, {"policy": policy}, 0)
        config.write_keys(gw.root, [{"id": "k1", "key": KEY}], 0)
        return gw

    def _get(self, gw, key=None):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        req = urllib.request.Request(
            f"{gw.base_url}/api/metrics?window=24h", headers=headers)
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())

    def test_off_mode_sections_open_without_credential(self):
        gw = self._gw(policy="off")
        out = self._get(gw)  # 无凭据
        self.assertIn("by_model", out)
        self.assertIn("by_pool", out)
        self.assertNotIn("restricted_sections", out)

    def test_enforced_mode_without_key_sections_withheld(self):
        gw = self._gw()      # 缺省 security.json 缺席 = 非 off（fail-closed 同口径）
        out = self._get(gw)  # 无凭据
        self.assertNotIn("by_model", out)    # RED：现状返回双表
        self.assertNotIn("by_pool", out)
        self.assertNotIn("by_pool_truncated", out)
        self.assertEqual(out["restricted_sections"], ["by_pool", "by_model"])
        self.assertIn("totals", out)         # 既有面保留
        self.assertIn("by_status", out)

    def test_enforced_mode_with_valid_key_sections_present(self):
        gw = self._gw()
        out = self._get(gw, key=KEY)
        self.assertIn("by_model", out)
        self.assertIn("by_pool", out)
        self.assertNotIn("restricted_sections", out)

    def test_enforced_mode_with_wrong_key_sections_withheld(self):
        gw = self._gw()
        out = self._get(gw, key="sk-wrong-key")
        self.assertNotIn("by_model", out)
        self.assertEqual(out["restricted_sections"], ["by_pool", "by_model"])


class Block11S3cObservabilityAuthTest(unittest.TestCase):
    """S3c（安全评审五批）：
    - S3c-1（#3）：/api/metrics 响应 no-store（privileged 与 restricted 两态
      同加——凭据判定的差异化响应不可被缓存旁路）。
    - S3c-3（#1，事实核实后）：共享观测授权策略——事实链：/api 读面 0.1.x
      本就不门控（回环绑定即边界，_guard_local 仅守写面 Origin/Host），
      console 同源 fetch 无凭据且渲染 /api/requests 的 model/upstream 列。
      路由清单与受限面：/api/metrics（by_pool/by_model 双表段，S3b 延续）、
      /api/requests（仅剔除原始 pool_summary——身份列保留，console 常规路径
      不锁死）、/metrics scrape（模型标签序列剔除，核心序列保留）。
      off 模式全放行。"""

    def setUp(self):
        self.gw = GatewayFixture()
        config.write_keys(self.gw.root, [{"id": "k1", "key": KEY}], 0)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _get(self, path, key=KEY):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        req = urllib.request.Request(f"{self.gw.base_url}{path}",
                                     headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, dict(r.headers), json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), json.loads(e.read())

    def _get_text(self, path, key=KEY):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        req = urllib.request.Request(f"{self.gw.base_url}{path}",
                                     headers=headers)
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.read().decode()

    # ---- S3c-1：no-store 两态 ----

    def test_metrics_no_store_both_states(self):
        for key in (KEY, None):
            with self.subTest(state="privileged" if key else "restricted"):
                _code, headers, _out = self._get("/api/metrics?window=24h",
                                                 key=key)
                self.assertEqual(headers.get("Cache-Control"), "no-store")

    # ---- S3c-3：路由清单共享策略 ----

    def test_off_mode_all_faces_open(self):
        config.write_security(self.gw.root, {"policy": "off"}, 0)
        code, _h, out = self._get("/api/metrics?window=24h", key=None)
        self.assertEqual(code, 200)
        self.assertIn("by_model", out)
        self.assertIn("by_pool", out)
        prom = self._get_text("/metrics", key=None)
        self.assertIn("atlasfabric_requests_by_model_total", prom)
        code, _h, out = self._get("/api/requests?limit=5", key=None)
        self.assertEqual(code, 200)
        self.assertIn("requests", out)
        self.assertNotIn("restricted_sections", out)

    def test_enforced_without_credential_strips_protected_detail(self):
        code, _h, out = self._get("/api/metrics?window=24h", key=None)
        self.assertEqual(code, 200)
        self.assertNotIn("by_pool", out)
        self.assertNotIn("by_model", out)
        prom = self._get_text("/metrics", key=None)
        self.assertNotIn("atlasfabric_requests_by_model_total", prom)
        self.assertNotIn("atlasfabric_request_errors_by_model_total", prom)
        self.assertIn("atlasfabric_requests_total", prom)  # 核心序列保留
        self.assertIn("# restricted", prom)                # 降级说明在场
        code, _h, out = self._get("/api/requests?limit=5", key=None)
        self.assertEqual(code, 200)
        # S3e-2：受限行显式白名单——身份字段全部留在 detail 门内
        self.assertEqual(out["restricted_sections"], ["requests.detail"])
        for row in out["requests"]:
            for field in ("pool_summary", "model", "upstream", "provider",
                          "key_name"):
                self.assertNotIn(field, row, field)
            self.assertIn("ts", row)                # 行骨架保留
            self.assertIn("status", row)

    def test_enforced_with_credential_full_detail(self):
        code, _h, out = self._get("/api/requests?limit=5", key=KEY)
        self.assertEqual(code, 200)
        self.assertNotIn("restricted_sections", out)
        prom = self._get_text("/metrics", key=KEY)
        self.assertIn("atlasfabric_requests_by_model_total", prom)

    def test_console_normal_path_not_locked_out(self):
        # 按核实机制模拟 console：同源、无凭据 fetch——路由均 200、页面核心
        # 形状在场（totals/行骨架），不 401 不锁死；身份明细按 S3e-2 白名单
        # 留在 detail 门内（console 明细为降级态，接钥匙面=S7 事项）。
        # 先落一行请求账（404 no_route 也入账）供行形状断言。
        req = urllib.request.Request(
            f"{self.gw.base_url}/v1/chat/completions",
            data=json.dumps({"model": "never-declared", "messages": []}).encode(),
            method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {KEY}"})
        try:
            urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError:
            pass
        for path in ("/api/metrics?window=24h", "/api/requests?limit=5"):
            code, _h, out = self._get(path, key=None)
            self.assertEqual(code, 200, path)
        code, _h, out = self._get("/api/requests?limit=5", key=None)
        self.assertIn("route", out["requests"][0])
        self.assertIn("status", out["requests"][0])
        code, _h, out = self._get("/api/metrics?window=24h", key=None)
        self.assertIn("totals", out)
        self.assertIn("by_status", out)


class Block11S3cPoolSummaryScrubTest(unittest.TestCase):
    """S3c-2（安全评审五批 #2）：pool_summary 落库模型名字段与顶层 model 列
    同一脱敏规则（_acct_safe_model：已知凭据精确匹配 + 形态净化）——客户端
    可控 requested_model 不得绕过已知密文集；选择失败（sel_summary）与正常
    尝试（build_pool_summary）同规。fixture：无凭据形态的合成密钥值。"""

    SECRET = "raw-secret-value-42"   # 合成值：非 sk- 形（形态规则不覆盖）
    POOL = "fabric-scrub"

    def setUp(self):
        self.gw = GatewayFixture()
        self.stub = BodyStub({CHAT: ("json", (200, _UPSTREAM_OK))})
        self.stub.start()
        code, _ = gw_call(f"{self.gw.base_url}/admin/keys", "PUT",
                          {"expected_revision": 0,
                           "keys": [{"id": "t", "key": BRIDGE_KEY}]})
        self.assertEqual(code, 200)
        # profile 候选面（test_d4 同形）：凭据进 _known_secrets（profiles 源）
        seed_upstreams(self.gw.root, {
            "prof-scrub": {"base_url": self.stub.base_url,
                           "api_key": self.SECRET,
                           "models": ["cloud-model"]}})

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _put_pool(self, model_id):
        cand = {"id": "p1", "priority": 1, "kind": "profile",
                "profile": "prof-scrub", "model": model_id}
        code, out = gw_call(f"{self.gw.base_url}/admin/pools", "PUT",
                            {"expected_revision": 0,
                             "pools": {self.POOL: _pool(candidates=[cand])}})
        self.assertEqual(code, 200, out)

    def _latest_pool_summary(self):
        code, out = gw_call(f"{self.gw.base_url}/api/requests?limit=1", "GET")
        self.assertEqual(code, 200, out)
        row = out["requests"][0]
        self.assertIsNotNone(row.get("pool_summary"), row)
        return row["pool_summary"]

    def test_selection_failure_summary_scrubbed(self):
        self._put_pool(model_id="ghost")   # 不在 profile 声明内 → no_ready_target
        code, out = gw_call(
            f"{self.gw.base_url}/pool/{self.POOL.removeprefix('fabric-')}/v1/chat/completions", "POST",
            {"model": self.SECRET, "messages": []})
        self.assertEqual(code, 503, out)
        summary = self._latest_pool_summary()
        self.assertEqual(summary["requested_model"], "[redacted]")  # RED：原样落库

    def test_normal_attempt_summary_scrubbed(self):
        self._put_pool(model_id="cloud-model")
        code, out = gw_call(
            f"{self.gw.base_url}/pool/{self.POOL.removeprefix('fabric-')}/v1/chat/completions", "POST",
            {"model": self.SECRET, "messages": []})
        self.assertEqual(code, 200, out)
        summary = self._latest_pool_summary()
        self.assertEqual(summary["requested_model"], "[redacted]")  # RED：原样落库


class Block11S3eTests(unittest.TestCase):
    """S3e（安全评审六批）：
    - S3e-1（#1）：/metrics scrape 面两态 no-store（Bearer 与 x-api-key
      认证形态同验——差异化响应不可被缓存旁路）。
    - S3e-2（#2）：请求行受限面改**显式白名单**——身份字段（model/upstream/
      provider/key_name）与原始 pool_summary 一律留在 detail 门内；行骨架
      （ts/route/status/耗时/字节/tokens 计数面）保留。
    - S3e-3（#4）：recent() 读时对 pool_summary 做 v1 形白名单——writer
      漂移/手改 DB 的遗留键不外泄（落盘迁移延窗：涉存量数据迁移面，收官
      审计裁决）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        config.write_keys(self.gw.root, [{"id": "k1", "key": KEY}], 0)

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _get(self, path, key=KEY, xkey=False):
        headers = {}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        if xkey:
            headers = {"x-api-key": key or KEY}
        req = urllib.request.Request(f"{self.gw.base_url}{path}",
                                     headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, dict(r.headers), json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), json.loads(e.read())

    def _get_text(self, path, headers):
        req = urllib.request.Request(f"{self.gw.base_url}{path}",
                                     headers=headers)
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, dict(r.headers), r.read().decode()

    def _seed_row(self):
        req = urllib.request.Request(
            f"{self.gw.base_url}/v1/chat/completions",
            data=json.dumps({"model": "never-declared", "messages": []}).encode(),
            method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {KEY}"})
        try:
            urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError:
            pass  # 404 no_route 行照记

    def test_scrape_no_store_both_states_and_auth_forms(self):
        for headers in ({"Authorization": f"Bearer {KEY}"},
                        {"x-api-key": KEY},
                        {}):
            with self.subTest(form=sorted(headers) or "anonymous"):
                _s, hdrs, _body = self._get_text("/metrics", headers)
                self.assertEqual(hdrs.get("Cache-Control"), "no-store")

    def test_scrape_x_api_key_form_gets_full_detail(self):
        _s, _h, body = self._get_text("/metrics", {"x-api-key": KEY})
        self.assertIn("atlasfabric_requests_by_model_total", body)

    def test_requests_restricted_explicit_whitelist(self):
        self._seed_row()
        _s, _h, out = self._get("/api/requests?limit=5", key=None)
        row = out["requests"][0]
        for field in ("model", "upstream", "provider", "key_name",
                      "pool_summary"):
            self.assertNotIn(field, row, field)   # RED：身份列现状透出
        for field in ("ts", "route", "status", "duration_ms",
                      "tokens_in", "tokens_out"):
            self.assertIn(field, row, field)      # 行骨架保留
        self.assertEqual(out["restricted_sections"], ["requests.detail"])

    def test_recent_strips_legacy_pool_summary_fields(self):
        # S3e-3：recent(limit) 路径读时 v1 形白名单（record 写入面不过滤——
        # 手改 DB/writer 漂移形态在读取沿收口）
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        log = RequestLog(Path(td.name) / "requests.db")
        summary = {"v": 1, "pool": "fabric-a", "outcome": "ok",
                   "attempt_count": 1, "retry_count": 0, "fallback_count": 0,
                   "legacy_field": "caller-supplied-legacy"}
        log.record(route="/v1/chat/completions", model="m", upstream="u",
                   status=200, duration_ms=5, request_bytes=1,
                   response_bytes=1, pool_summary=summary)
        row = log.recent(1)[0]
        self.assertNotIn("legacy_field", row["pool_summary"])  # RED：原样透出
        self.assertEqual(row["pool_summary"]["pool"], "fabric-a")  # v1 键保留
        self.assertEqual(row["pool_summary"]["outcome"], "ok")


def _seed_raw_summary(db_path: Path, raw: str) -> None:
    """绕过 record() 直插一行原始 pool_summary 文本（模拟手改 DB / 旧版
    writer 落下的损坏摘要——写入面契约是 json.dumps(dict)，损坏行只能
    经 DB 直写构造）。"""
    conn = sqlite3.connect(str(db_path))
    try:
        conn.execute(
            "INSERT INTO requests (ts, route, model, upstream, status,"
            " duration_ms, request_bytes, response_bytes, error, pool_summary)"
            " VALUES (?, 'test', NULL, NULL, 200, 1, 1, 1, NULL, ?)",
            ("2026-12-12T00:00:00+00:00", raw))
        conn.commit()
    finally:
        conn.close()


class Block11S3fPoolSummaryProjectionTest(unittest.TestCase):
    """S3f（安全评审第七批 #1 收口）：pool_summary 类型化投影 fail-closed。
    旧面 `except ValueError: pass` 把损坏 JSON 原样透出——读取沿改 fail-closed：
    JSON 解析失败 / 顶层非 dict / v != 1 → 摘要位置置 null（不透传原始存储值）；
    v1 白名单投影保持（S3e-3 语义不变）；嵌套 attempts 非 dict 条目 → 该条目
    置 null（不透传原始标量）。诊断面 = 网关日志一条无内容计数。"""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.db = Path(td.name) / "requests.db"
        self.log = RequestLog(self.db)

    def _recent_summary(self):
        return self.log.recent(5)[0]["pool_summary"]

    def test_corrupted_json_summary_becomes_null_not_raw(self):
        _seed_raw_summary(self.db, '{"v": 1, "pool": "fabric-a", broken')
        with self.assertLogs("atlasfabric_gateway.requestlog", level="WARNING") as captured:
            row = self._recent_summary()
        self.assertIsNone(row)  # RED：现状原样透出损坏原文
        # 日志计数面：无内容（不携带存储原文）
        self.assertTrue(any("损坏" in m for m in captured.output))
        self.assertFalse(any("broken" in m for m in captured.output))

    def test_non_dict_top_level_becomes_null(self):
        for raw in ('"just-a-string"', "[1, 2, 3]", "42"):
            with self.subTest(raw=raw):
                _seed_raw_summary(self.db, raw)
                self.assertIsNone(self._recent_summary())

    def test_wrong_version_becomes_null(self):
        _seed_raw_summary(self.db, json.dumps({
            "v": 2, "pool": "fabric-a", "outcome": "ok"}))
        self.assertIsNone(self._recent_summary())

    def test_missing_version_becomes_null(self):
        _seed_raw_summary(self.db, json.dumps({"pool": "fabric-a"}))
        self.assertIsNone(self._recent_summary())

    def test_attempts_non_dict_entries_nulled_valid_kept(self):
        summary = {"v": 1, "pool": "fabric-a", "outcome": "ok",
                   "attempt_count": 3, "retry_count": 0, "fallback_count": 0,
                   "attempts": [
                       {"ordinal": 1, "candidate_id": "c1", "ok": True},
                       "junk-scalar",
                       42,
                   ]}
        _seed_raw_summary(self.db, json.dumps(summary))
        attempts = self._recent_summary()["attempts"]
        self.assertEqual(attempts[0]["candidate_id"], "c1")   # dict 条目照常投影
        self.assertIsNone(attempts[1])  # RED：现状原样透出 "junk-scalar"
        self.assertIsNone(attempts[2])

    def test_valid_v1_summary_unregressed(self):
        summary = {"v": 1, "pool": "fabric-a", "protocol": "openai",
                   "outcome": "ok", "attempt_count": 1, "retry_count": 0,
                   "fallback_count": 0, "legacy": "strip-me",
                   "attempts": [{"ordinal": 1, "ok": True, "intruder": 1}]}
        log = RequestLog(self.db)
        log.record(route="/v1/chat/completions", model="m", upstream="u",
                   status=200, duration_ms=5, request_bytes=1, response_bytes=1,
                   pool_summary=summary)
        row = self.log.recent(1)[0]["pool_summary"]
        self.assertEqual(row["pool"], "fabric-a")
        self.assertNotIn("legacy", row)
        self.assertNotIn("intruder", row["attempts"][0])

    def test_http_face_corrupted_summary_null_not_raw(self):
        # HTTP 读面同规：损坏行 /api/requests 响应该字段为 null 而非原文
        # （带有效凭据走 detail 面——无凭据行整列被 S3e-2 白名单剥离）
        self.gw = GatewayFixture()
        self.addCleanup(self.gw.stop)
        self.addCleanup(self.gw.cleanup)
        config.write_keys(self.gw.root, [{"id": "k1", "key": KEY}], 0)
        _seed_raw_summary(self.gw.root / "data" / "requests.db",
                          '{"v": 1, "pool": "fabric-a", broken')
        req = urllib.request.Request(
            f"{self.gw.base_url}/api/requests?limit=5",
            headers={"Authorization": f"Bearer {KEY}"})
        with urllib.request.urlopen(req, timeout=5) as r:
            out = json.loads(r.read())
        self.assertIn("pool_summary", out["requests"][0])
        self.assertIsNone(out["requests"][0]["pool_summary"])


class Block11S7KeyFaceRoutesGateTest(unittest.TestCase):
    """S7 钥匙面同批（安全评审五批 #1 候选收编）：/api/anomalies 与
    /api/metrics/providers 纳入 S3c 共享观测授权策略路由清单——
    - /api/anomalies：事件 message/possible_cause/detail 为自由文本面、
      model 为身份列——受限态只留事件骨架（id/ts/category/severity/
      status_code），restricted_sections=["anomalies.detail"]；
    - /api/metrics/providers：行=provider 身份聚合，无骨架可保留——受限态
      providers 空表 + restricted_sections=["providers"]；
    - 两路由自本批起为凭据差异化响应——两态同加 no-store（S3c-1 同据由）。
    off 模式全放行（共享策略同规）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        config.write_keys(self.gw.root, [{"id": "k1", "key": KEY}], 0)
        # 异常账播种：伪 key 数据面请求 → 401 auth 异常（message 自由文本）
        req = urllib.request.Request(
            f"{self.gw.base_url}/v1/chat/completions",
            data=json.dumps({"model": "never-declared", "messages": []}).encode(),
            method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer sk-not-a-key"})
        try:
            urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError:
            pass  # 401 拒绝即异常账入账

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _get(self, path, key=KEY):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        req = urllib.request.Request(f"{self.gw.base_url}{path}",
                                     headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, dict(r.headers), json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), json.loads(e.read())

    def test_anomalies_restricted_skeleton_only(self):
        code, _h, out = self._get("/api/anomalies?limit=10", key=None)
        self.assertEqual(code, 200)
        self.assertTrue(out["events"])  # 播种异常在场
        ev = out["events"][0]
        for field in ("id", "ts", "category", "severity", "status_code"):
            self.assertIn(field, ev, field)      # 事件骨架保留
        for field in ("model", "message", "possible_cause", "detail"):
            self.assertNotIn(field, ev, field)   # RED：自由文本/身份列现状透出
        self.assertEqual(out["restricted_sections"], ["anomalies.detail"])

    def test_anomalies_with_key_full_detail(self):
        code, _h, out = self._get("/api/anomalies?limit=10", key=KEY)
        self.assertEqual(code, 200)
        self.assertNotIn("restricted_sections", out)
        ev = out["events"][0]
        self.assertIn("message", ev)
        self.assertIn("possible_cause", ev)

    def test_anomalies_no_store_both_states(self):
        for key in (KEY, None):
            with self.subTest(state="privileged" if key else "restricted"):
                _code, headers, _out = self._get("/api/anomalies?limit=10",
                                                 key=key)
                self.assertEqual(headers.get("Cache-Control"), "no-store")

    def test_providers_restricted_empty_with_marker(self):
        code, _h, out = self._get("/api/metrics/providers", key=None)
        self.assertEqual(code, 200)
        self.assertEqual(out["providers"], [])   # RED：现状行（provider 名）透出
        self.assertEqual(out["restricted_sections"], ["providers"])

    def test_providers_with_key_rows_present(self):
        code, _h, out = self._get("/api/metrics/providers", key=KEY)
        self.assertEqual(code, 200)
        self.assertNotIn("restricted_sections", out)
        self.assertTrue(out["providers"])  # 401 拒绝行已入 provider 账
        self.assertIn("provider", out["providers"][0])

    def test_providers_no_store_both_states(self):
        for key in (KEY, None):
            with self.subTest(state="privileged" if key else "restricted"):
                _code, headers, _out = self._get("/api/metrics/providers",
                                                 key=key)
                self.assertEqual(headers.get("Cache-Control"), "no-store")

    def test_off_mode_anomalies_and_providers_open(self):
        config.write_security(self.gw.root, {"policy": "off"}, 0)
        code, _h, out = self._get("/api/anomalies?limit=10", key=None)
        self.assertEqual(code, 200)
        self.assertNotIn("restricted_sections", out)
        self.assertIn("message", out["events"][0])
        code, _h, out = self._get("/api/metrics/providers", key=None)
        self.assertEqual(code, 200)
        self.assertNotIn("restricted_sections", out)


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
