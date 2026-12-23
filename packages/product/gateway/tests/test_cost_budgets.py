# C3 · T-20 预算与核对（FR-20/AC-20，0.1.59）：金额阈值配置 + /api/metrics/costs
# 聚合。规格输入=phase-3 FR-20 + #195 交接契约（/admin/costs/budgets CAS、
# 三态 reached/incomplete/unset、unpriced_count、legacy_unattributed_requests、
# coverage_incomplete）+ D5 裁决（预算仅提示，禁按金额改写选路）。
# 纪律：金额 Decimal 字符串形全程（pin ④ 同则）；窗口 [起点, 终点) 含头不含尾
# （AC-20 固定时钟）；聚合不携带账号/密钥/原始请求/错误文本；usage 未知/缺价/
# 未定价分原因计数（T19-X1）；已知零≠未知（C1 纪律同构）。
# 全部示例内容合成（synth-*），fixture 脱敏红线。
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path

from atlasfabric_gateway import config
from atlasfabric_gateway.pricing import aggregate_costs, write_prices
from tests._harness import GatewayFixture


def _call(url: str, method: str = "GET", body: dict | None = None,
          headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def _attempt(ordinal=1, *, provider="prov-s", model="model-a", ts,
             tin=1000, read=400, creation=0, out=100, known=True,
             reason=None, rid=1):
    return {"request_id": rid, "ordinal": ordinal, "ts": ts,
            "provider": provider, "actual_model": model,
            "tokens_in": (tin if known else None),
            "cache_read": (read if known else None),
            "cache_creation": (creation if known else None),
            "tokens_out": (out if known else None),
            "usage_known": 1 if known else 0, "unknown_reason": reason,
            "truncated": 0}


_PRICES = {"revision": 3, "prices": [
    {"provider": "prov-s", "model": "model-a", "currency": "USD",
     "input": "2", "cache_read": "1", "cache_creation": None, "output": "4",
     "effective_from": "2026-01-01T00:00:00Z", "effective_to": None},
    {"provider": "prov-s", "model": "model-a", "currency": "EUR",
     "input": "2", "cache_read": "1", "cache_creation": None, "output": "4",
     "effective_from": "2026-01-01T00:00:00Z", "effective_to": None},
]}   # synth-* 合成单价，无真实 provider/价格组合


class BudgetStoreTest(unittest.TestCase):
    """预算存储：config/budgets.json CAS + 校验（负/非有限阈值拒、窗口白名单、
    币种 ISO、(provider,currency,window) 重复拒）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        config.load_root(self.root)
        self.entry = {"provider": "prov-s", "currency": "USD",
                      "window": "24h", "threshold": "5"}

    def test_write_and_load_roundtrip(self):
        rev = config.write_budgets(self.root, {"display_enabled": True,
                                               "thresholds": [self.entry]}, 0)
        self.assertEqual(rev, 1)
        out = config.read_budgets(self.root)
        self.assertEqual(out["revision"], 1)
        self.assertIs(out["budgets"]["display_enabled"], True)
        self.assertEqual(out["budgets"]["thresholds"][0]["threshold"], "5")

    def test_negative_and_nonfinite_threshold_rejected(self):
        for bad in ("-1", "NaN", "Infinity", "0.5.5", 5, None):
            with self.assertRaises(config.BudgetsValidationError):
                config.write_budgets(self.root, {"display_enabled": False,
                                                 "thresholds": [dict(self.entry, threshold=bad)]}, 0)

    def test_window_and_currency_whitelist(self):
        with self.assertRaises(config.BudgetsValidationError):
            config.write_budgets(self.root, {"display_enabled": False,
                                             "thresholds": [dict(self.entry, window="1h")]}, 0)
        with self.assertRaises(config.BudgetsValidationError):
            config.write_budgets(self.root, {"display_enabled": False,
                                             "thresholds": [dict(self.entry, currency="usd")]}, 0)

    def test_duplicate_key_rejected(self):
        with self.assertRaises(config.BudgetsValidationError):
            config.write_budgets(self.root, {"display_enabled": False,
                                             "thresholds": [self.entry, dict(self.entry)]}, 0)

    def test_wildcard_provider_rejected(self):
        """评审 T20-n2："*" 字面量显式拒（无通配语义，防存储死键）。"""
        with self.assertRaises(config.BudgetsValidationError):
            config.write_budgets(self.root, {"display_enabled": False,
                                             "thresholds": [dict(self.entry, provider="*")]}, 0)

    def test_cas_conflict_zero_write(self):
        config.write_budgets(self.root, {"display_enabled": False,
                                         "thresholds": [self.entry]}, 0)
        with self.assertRaises(config.RevisionConflict):
            config.write_budgets(self.root, {"display_enabled": False,
                                             "thresholds": []}, 0)
        self.assertEqual(config.read_budgets(self.root)["revision"], 1)


class AggregateCostsTest(unittest.TestCase):
    """聚合纯函数：分组估值 + 三态 + 分原因计数 + 旧行不归属。"""

    def _agg(self, attempts, *, requests_total=None, budgets=None,
             prices=None, window="24h",
             wfrom="2026-12-23T00:00:00Z", wto="2026-12-24T00:00:00Z",
             as_of="2026-12-23T12:00:00Z"):
        return aggregate_costs(
            as_of=as_of, window=window,
            window_from=wfrom, window_to=wto, attempts=attempts,
            requests_total=(len(attempts) if requests_total is None
                            else requests_total),
            metering_failures=0, prices=(prices if prices is not None else _PRICES),
            budgets=budgets or {"display_enabled": True, "thresholds": []})

    def test_window_bounds_half_open(self):
        """[起点, 终点)：起点命中、终点排除（AC-20 固定时钟）。"""
        wfrom, wto = "2026-12-23T00:00:00Z", "2026-12-23T12:00:00Z"
        out = self._agg([_attempt(ts="2026-12-23T00:00:00Z")],
                        wfrom=wfrom, wto=wto)
        self.assertEqual(out["by_currency"][0]["estimated_count"], 1)
        out = self._agg([_attempt(ts="2026-12-23T12:00:00Z")],
                        wfrom=wfrom, wto=wto)
        self.assertEqual(out["by_currency"], [])
        self.assertEqual(out["legacy_unattributed_requests"], 0)

    def test_ac20a_two_currencies_one_unpriced_one_at_threshold(self):
        """AC-20a：同供应方两币种、一笔缺价、一笔恰等于阈值——仅达标组
        reached；已配置未达组 incomplete；未定价笔数 1。"""
        budgets = {"display_enabled": True, "thresholds": [
            {"provider": "prov-s", "currency": "USD", "window": "24h",
             "threshold": "0.002"},
            {"provider": "prov-s", "currency": "EUR", "window": "24h",
             "threshold": "9"}]}
        attempts = [_attempt(rid=1, ts="2026-12-23T01:00:00Z"),   # USD 0.002
                    _attempt(rid=2, ts="2026-12-23T02:00:00Z"),   # EUR 0.002
                    _attempt(rid=3, ts="2026-12-23T03:00:00Z",
                             model="model-x")]                     # 无价目键
        out = self._agg(attempts, budgets=budgets)
        groups = {(g["provider"], g["currency"]): g for g in out["by_currency"]}
        self.assertEqual(groups[("prov-s", "USD")]["status"], "reached")
        self.assertEqual(groups[("prov-s", "EUR")]["status"], "incomplete")
        null_group = groups[("prov-s", None)]
        self.assertEqual(null_group["unpriced_count"], 1)
        self.assertEqual(out["unpriced_count"], 1)

    def test_amount_decimal_exact_and_per_currency_split(self):
        """金额 Decimal 字符串形精确（AC-19 数字 0.002/笔）；两币种各自成组
        禁混加。"""
        out = self._agg([_attempt(rid=1, ts="2026-12-23T01:00:00Z")])
        groups = {(g["provider"], g["currency"]): g for g in out["by_currency"]}
        self.assertEqual(groups[("prov-s", "USD")]["estimated_amount"], "0.002")
        self.assertEqual(groups[("prov-s", "EUR")]["estimated_amount"], "0.002")
        self.assertEqual(groups[("prov-s", "USD")]["estimated_count"], 1)

    def test_unknown_and_known_zero_separated(self):
        """usage_unknown 计入 unknown_count 不入金额；已知零估 0 入金额
        （C1 纪律同构）。顶层计数=尝试级唯一分类（C3-F/X2：多币种键下一
        笔 unknown 顶层=1 不随币种视图膨胀；组级=币种视图口径各计 1）。"""
        out = self._agg([
            _attempt(rid=1, ts="2026-12-23T01:00:00Z", known=False,
                     reason="stream_no_tail"),
            _attempt(rid=2, ts="2026-12-23T02:00:00Z", tin=0, read=0,
                     creation=0, out=0)])
        groups = {(g["provider"], g["currency"]): g for g in out["by_currency"]}
        usd = groups[("prov-s", "USD")]
        self.assertEqual(usd["unknown_count"], 1)
        self.assertEqual(usd["estimated_count"], 1)
        self.assertEqual(Decimal(usd["estimated_amount"]), Decimal("0"))
        self.assertEqual(out["unknown_count"], 1)   # 顶层尝试级唯一（票钉 2→1）

    def test_top_level_missing_price_only_when_unestimable(self):
        """顶层 missing_price=「命中区间但任何币种视图都估不出」；一币种
        可估即整笔可估（组级缺口照记）。"""
        prices = {"revision": 2, "prices": [
            {"provider": "prov-s", "model": "model-a", "currency": "USD",
             "input": "2", "cache_read": None, "cache_creation": None,
             "output": "4",
             "effective_from": "2026-01-01T00:00:00Z", "effective_to": None},
            *_PRICES["prices"][1:],   # EUR 完整列
        ]}
        out = self._agg([_attempt(ts="2026-12-23T01:00:00Z")], prices=prices)
        groups = {(g["provider"], g["currency"]): g for g in out["by_currency"]}
        self.assertEqual(groups[("prov-s", "USD")]["missing_price_count"], 1)
        self.assertEqual(groups[("prov-s", "EUR")]["estimated_count"], 1)
        self.assertEqual(out["missing_price_count"], 0)   # EUR 视图可估
        # coverage_incomplete=C3-G 日志覆盖语义（证据缺口不入此字段）
        self.assertIs(out["coverage_incomplete"], False)

    def test_missing_price_named_per_reason(self):
        """T19-X1：缺价（区间命中但列缺）按 missing_price_count 计，原因
        列名不进聚合（聚合不带原文，仅计数）；单币种键顶层同步=1（整笔
        不可估）。"""
        prices = {"revision": 1, "prices": [{
            "provider": "prov-s", "model": "model-a", "currency": "USD",
            "input": "2", "cache_read": None, "cache_creation": None,
            "output": "4",
            "effective_from": "2026-01-01T00:00:00Z", "effective_to": None}]}
        out = self._agg([_attempt(ts="2026-12-23T01:00:00Z")], prices=prices)
        usd = out["by_currency"][0]
        self.assertEqual(usd["missing_price_count"], 1)
        self.assertIsNone(usd["estimated_amount"])
        self.assertEqual(usd["status"], "unset")
        self.assertEqual(out["missing_price_count"], 1)

    def test_legacy_rows_not_attributed(self):
        """requests_total > 有明细数 → 差值入 legacy_unattributed_requests，
        不推算不补请求（C1 纪律）。"""
        out = self._agg([_attempt(ts="2026-12-23T01:00:00Z")],
                        requests_total=5)
        self.assertEqual(out["legacy_unattributed_requests"], 4)
        self.assertIs(out["coverage_incomplete"], True)

    def test_no_threshold_unset_and_ok_state(self):
        """C3-A 四态：无阈值组 unset；低于阈值且证据完整=ok（现实最常见
        态，AC 补例——不并入 unset 语义）。"""
        budgets = {"display_enabled": True, "thresholds": [
            {"provider": "prov-s", "currency": "USD", "window": "24h",
             "threshold": "999"}]}
        out = self._agg([_attempt(ts="2026-12-23T01:00:00Z")],
                        budgets=budgets)
        groups = {(g["provider"], g["currency"]): g for g in out["by_currency"]}
        self.assertEqual(groups[("prov-s", "EUR")]["status"], "unset")
        self.assertEqual(groups[("prov-s", "USD")]["status"], "ok")

    def test_as_of_echo_and_group_ordering(self):
        """as_of 显式参数回显（分页/汇总共用同一截止时点，FR-20）；组键序
        =provider 升序、currency 升序、null 殿后（整体层裁决 ③）。"""
        prices = {"revision": 3, "prices": [
            *_PRICES["prices"],
            {"provider": "prov-t", "model": "model-b", "currency": "USD",
             "input": "2", "cache_read": "1", "cache_creation": None,
             "output": "4",
             "effective_from": "2026-01-01T00:00:00Z", "effective_to": None},
        ]}
        out = self._agg([_attempt(ts="2026-12-23T01:00:00Z"),
                         _attempt(rid=2, ts="2026-12-23T02:00:00Z",
                                  provider="prov-t", model="model-b"),
                         _attempt(rid=3, ts="2026-12-23T03:00:00Z",
                                  provider="prov-t", model="model-z")],
                        prices=prices)
        self.assertEqual(out["as_of"], "2026-12-23T12:00:00Z")
        keys = [(g["provider"], g["currency"]) for g in out["by_currency"]]
        self.assertEqual(keys, [("prov-s", "EUR"), ("prov-s", "USD"),
                                ("prov-t", "USD"), ("prov-t", None)])


class BudgetsHttpFaceTest(unittest.TestCase):
    """HTTP 面：GET/PUT /admin/costs/budgets CAS/校验/守卫 + /api/metrics/costs。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_budgets_put_get_cas_validation(self):
        code, body = _call(f"{self.gw.base_url}/admin/costs/budgets",
                           method="PUT",
                           body={"expected_revision": 0, "budgets": {
                               "display_enabled": True, "thresholds": [
                                   {"provider": "prov-s", "currency": "USD",
                                    "window": "24h", "threshold": "5"}]}})
        self.assertEqual(code, 200)
        self.assertEqual(body, {"revision": 1})
        code, body = _call(f"{self.gw.base_url}/admin/costs/budgets")
        self.assertEqual(body["budgets"]["thresholds"][0]["threshold"], "5")
        code, body = _call(f"{self.gw.base_url}/admin/costs/budgets",
                           method="PUT",
                           body={"expected_revision": 0, "budgets": {
                               "display_enabled": False, "thresholds": []}})
        self.assertEqual(code, 409)
        self.assertEqual(body["error"], "revision_conflict")
        self.assertEqual(body["current_revision"], 1)
        code, body = _call(f"{self.gw.base_url}/admin/costs/budgets",
                           method="PUT",
                           body={"expected_revision": 1, "budgets": {
                               "display_enabled": False, "thresholds": [
                                   {"provider": "prov-s", "currency": "USD",
                                    "window": "1h", "threshold": "5"}]}})
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "invalid_config")

    def test_budgets_put_untrusted_origin_403(self):
        code, body = _call(f"{self.gw.base_url}/admin/costs/budgets",
                           method="PUT",
                           body={"expected_revision": 0, "budgets": {
                               "display_enabled": False, "thresholds": []}},
                           headers={"Origin": "https://evil.example"})
        self.assertEqual(code, 403)
        self.assertEqual(body["error"], "untrusted_origin")

    def test_metrics_costs_endpoint_window_unknown_400(self):
        """整体层裁决 ④：成本面窗口未知值 → 400（显式预算语义，静默回退
        会算错钱——与 /api/metrics 展示面回退不同则，契约写明）。"""
        config.write_security(self.gw.root, {"policy": "off"}, 0)
        code, body = _call(f"{self.gw.base_url}/api/metrics/costs?window=24h")
        self.assertEqual(code, 200)
        self.assertEqual(body["window"], "24h")
        self.assertEqual(body["by_currency"], [])
        self.assertEqual(body["legacy_unattributed_requests"], 0)
        code, body = _call(f"{self.gw.base_url}/api/metrics/costs?window=bogus")
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "invalid_window")

    def test_metrics_costs_detail_shape(self):
        """detail 态（policy=off）：by_currency 全组 + 窗口级计数齐备。"""
        config.write_security(self.gw.root, {"policy": "off"}, 0)
        code, body = _call(f"{self.gw.base_url}/api/metrics/costs?window=24h")
        detail_keys = set(body.keys())
        self.assertIn("by_currency", detail_keys)
        self.assertIn("unpriced_count", detail_keys)
        self.assertIn("legacy_unattributed_requests", detail_keys)
        self.assertIn("display_enabled", detail_keys)
        self.assertIn("as_of", detail_keys)

    def test_metrics_costs_restricted_no_by_currency(self):
        """受限态骨架：无 by_currency 键 + restricted_sections 标注。"""
        code, body = _call(f"{self.gw.base_url}/api/metrics/costs?window=24h")
        self.assertEqual(code, 200)
        self.assertNotIn("by_currency", body)
        self.assertEqual(body["restricted_sections"], ["by_currency"])
        self.assertIn("unpriced_count", body)
        self.assertIn("legacy_unattributed_requests", body)
        self.assertIn("coverage_incomplete", body)


if __name__ == "__main__":
    unittest.main()
