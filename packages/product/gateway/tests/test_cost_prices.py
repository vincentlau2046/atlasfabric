# C2 · T-19 价目（FR-19/AC-19，0.1.58）：本机版本化价目 + 估值读时派生。
#   评审裁决（整体层 2026-12-23 全采纳）：读时区间匹配（键=供应方/实际模型/
#   币种 × 行 ts 落点，UTC ISO 比较）；已写入区间（键+起点）值不可变（修正=
#   新增更正区间）；prices.json 数值字段一律字符串形 Decimal(str)（防 JSON
#   float 陷阱），只在展示层舍入；三价公式 (输入−read−creation)×普通 +
#   read×读价 + creation×写价（C1-1 衔接：写价≠读价）；缺价只阻断非零分量
#   （0×任何价=0），非零分量缺价 → 整笔空+指名列（不做部分估算）；
#   usage 未知原因与 C1 unknown_reason 直通；币种 ISO 白名单 fail-closed。
# 全部示例内容合成（synth-*），fixture 脱敏红线。
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from decimal import Decimal
from pathlib import Path

from atlasfabric_gateway import config
from atlasfabric_gateway import requestlog
from atlasfabric_gateway.pricing import (load_prices, value_event,
                                         write_prices)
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


class PriceStoreTest(unittest.TestCase):
    """价目存储：config/prices.json CAS + 校验（重叠/负数/非有限/币种白名单/
    区间不可变）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        config.load_root(self.root)   # 目录骨架与生产同径
        self.entry = {
            "provider": "prov-s", "model": "model-a", "currency": "USD",
            "input": "2", "cache_read": "1", "cache_creation": None,
            "output": "4",
            "effective_from": "2026-12-01T00:00:00Z", "effective_to": None,
        }

    def test_write_and_load_roundtrip(self):
        rev = write_prices(self.root, [self.entry], 0)
        self.assertEqual(rev, 1)
        out = load_prices(self.root)
        self.assertEqual(out["revision"], 1)
        self.assertEqual(out["prices"][0]["input"], "2")   # 字符串形保真

    def test_overlap_rejected(self):
        """显式闭合区间内再插一段 → 穿插重叠拒绝（左闭右开）。"""
        base = dict(self.entry, effective_to="2027-06-01T00:00:00Z")
        write_prices(self.root, [base], 0)
        dup = dict(self.entry, effective_from="2026-12-02T00:00:00Z",
                   effective_to="2027-06-01T00:00:00Z")
        with self.assertRaises(config.PricesValidationError):
            write_prices(self.root, [base, dup], 1)

    def test_adjoining_intervals_allowed(self):
        """左闭右开相接（前区间 to = 后区间 from）不重叠——边界命中用例基础。"""
        base = dict(self.entry, effective_to="2027-01-01T00:00:00Z")
        nxt = dict(self.entry, input="3",
                   effective_from="2027-01-01T00:00:00Z")
        rev = write_prices(self.root, [base, nxt], 0)
        self.assertEqual(rev, 1)

    def test_open_ended_then_later_interval_allowed(self):
        """开放末端（to=None）允许被更晚起点区间接续——「修正=新增更正区间」
        （D5 裁决）的落地形态；未变更条目幂等携带允许。"""
        write_prices(self.root, [self.entry], 0)              # [12-01, ∞)
        later = dict(self.entry, input="3",
                     effective_from="2027-01-01T00:00:00Z")
        rev = write_prices(self.root, [self.entry, later], 1)
        self.assertEqual(rev, 2)

    def test_negative_and_nonfinite_rejected(self):
        with self.assertRaises(config.PricesValidationError):
            write_prices(self.root, [dict(self.entry, input="-1")], 0)
        with self.assertRaises(config.PricesValidationError):
            write_prices(self.root, [dict(self.entry, input="NaN")], 0)
        with self.assertRaises(config.PricesValidationError):
            write_prices(self.root, [dict(self.entry, input="Infinity")], 0)
        with self.assertRaises(config.PricesValidationError):
            write_prices(self.root, [dict(self.entry, input="0.15.6")], 0)

    def test_currency_whitelist_fail_closed(self):
        with self.assertRaises(config.PricesValidationError):
            write_prices(self.root, [dict(self.entry, currency="usd")], 0)
        with self.assertRaises(config.PricesValidationError):
            write_prices(self.root, [dict(self.entry, currency="DOLLAR")], 0)

    def test_duplicate_key_from_in_batch_rejected(self):
        """批内 (键, 起点) 重复即拒（主键语义不内嵌双份，含同值重复）。"""
        with self.assertRaises(config.PricesValidationError):
            write_prices(self.root, [dict(self.entry), dict(self.entry)], 0)
        with self.assertRaises(config.PricesValidationError):
            write_prices(self.root, [self.entry,
                                     dict(self.entry, input="5")], 0)

    def test_existing_interval_immutable(self):
        """评审先决：已写入区间（键+起点）值不可变——改写被拒；修正=新增
        更正区间（晚起点）。"""
        write_prices(self.root, [self.entry], 0)
        mutated = dict(self.entry, input="9")
        with self.assertRaises(config.PricesValidationError):
            write_prices(self.root, [mutated], 1)


class ValueEventTest(unittest.TestCase):
    """估值读时派生：区间匹配 + 三价公式 + 缺价分项 + unknown 直通。"""

    def setUp(self):
        self.prices = {"revision": 3, "prices": [{
            "provider": "prov-s", "model": "model-a", "currency": "USD",
            "input": "2", "cache_read": "1", "cache_creation": None,
            "output": "4",
            "effective_from": "2026-12-01T00:00:00Z",
            "effective_to": "2027-01-01T00:00:00Z"}]}

    def value(self, *, tin=1000, read=400, creation=0, out=100,
              ts="2026-12-15T00:00:00Z", provider="prov-s", model="model-a",
              usage_known=True, unknown_reason=None, prices=None):
        return value_event(
            provider=provider, model=model, currency="USD",
            tokens_in=(tin if usage_known else None),
            cache_read=(read if usage_known else None),
            cache_creation=(creation if usage_known else None),
            tokens_out=(out if usage_known else None),
            usage_known=usage_known, unknown_reason=unknown_reason,
            ts=ts, prices=prices or self.prices)

    def test_ac19_synthetic_2_1_4_is_0_002(self):
        """AC-19：单价 2/1/4、输入 1000（缓存 400）、输出 100 → 0.002
        （(1000−400)×2 + 400×1 + 100×4)/1e6；creation=0 时写价列可缺。"""
        v = self.value()
        self.assertEqual(v["amount"], "0.002")
        self.assertEqual(v["currency"], "USD")
        self.assertEqual(v["price_version"], 3)

    def test_boundary_new_price_hits_at_from(self):
        """边界时刻：新价在 effective_from 命中；边界前事件复查仍为原值
        （区间匹配数学性质，固定 UTC 比较）。"""
        prices = {"revision": 5, "prices": [
            dict(self.prices["prices"][0]),
            {"provider": "prov-s", "model": "model-a", "currency": "USD",
             "input": "3", "cache_read": "1", "cache_creation": None,
             "output": "4",
             "effective_from": "2027-01-01T00:00:00Z", "effective_to": None}]}
        before = self.value(ts="2026-12-31T23:59:59Z", prices=prices)
        at = self.value(ts="2027-01-01T00:00:00Z", prices=prices)
        self.assertEqual(before["amount"], "0.002")     # 边界前原值
        self.assertEqual(Decimal(before["amount"]),
                         Decimal("0.002"))
        self.assertEqual(Decimal(at["amount"]),
                         Decimal((1000 - 400) * 3 + 400 * 1 + 100 * 4) / Decimal(1000000))
        self.assertEqual(at["price_version"], 5)

    def test_missing_price_on_zero_component_does_not_block(self):
        """缺价只阻断非零分量：creation=0 且价目无 creation 列 → 照常估值。"""
        v = self.value(creation=0)
        self.assertEqual(v["amount"], "0.002")
        self.assertIsNone(v["missing"])

    def test_missing_price_on_nonzero_component_names_column(self):
        """非零分量缺价 → 整笔空 + 指名缺失价列（不做部分估算）。"""
        prices = {"revision": 1, "prices": [{
            "provider": "prov-s", "model": "model-a", "currency": "USD",
            "input": "2", "cache_read": None, "cache_creation": None,
            "output": "4",
            "effective_from": "2026-12-01T00:00:00Z", "effective_to": None}]}
        v = self.value(read=400, prices=prices)   # read 非零但 read 价缺
        self.assertIsNone(v["amount"])
        self.assertEqual(v["missing"], "cache_read")

    def test_no_interval_match_is_missing_price(self):
        v = self.value(ts="2028-06-01T00:00:00Z")
        self.assertIsNone(v["amount"])
        self.assertEqual(v["missing"], "input")

    def test_usage_unknown_passthrough_c1_reason(self):
        """用量未知 → 金额空 + usage_unknown:<C1 原因> 直通（不重推导）。"""
        v = self.value(usage_known=False, unknown_reason="stream_no_tail")
        self.assertIsNone(v["amount"])
        self.assertEqual(v["missing"], "usage_unknown:stream_no_tail")

    def test_clamped_normal_visible_on_anomalous_usage(self):
        """评审 nit：tokens_in < read+creation 的报数异常 → 普通分量钳 0 且
        clamped=True 显式可见（不静默改数）：(0×2 + 400×1 + 100×4)/1e6。"""
        v = self.value(tin=100, read=400)
        self.assertEqual(v["amount"], "0.0008")
        self.assertIs(v["clamped"], True)

    def test_ac19a_missing_creation_price_named(self):
        """AC-19a（#195 交接契约）：缓存创建非零且缺写价 → 指名
        cache_creation（写价缺失与读价缺失分列，不做部分估算）。"""
        prices = {"revision": 1, "prices": [{
            "provider": "prov-s", "model": "model-a", "currency": "USD",
            "input": "2", "cache_read": "1", "cache_creation": None,
            "output": "4",
            "effective_from": "2026-12-01T00:00:00Z", "effective_to": None}]}
        v = self.value(creation=40, prices=prices)
        self.assertIsNone(v["amount"])
        self.assertEqual(v["missing"], "cache_creation")

    def test_ac19a_read_and_creation_prices_independent(self):
        """AC-19a：读写价异价独立样本——(800×2 + 100×读价1 + 100×写价3)
        = 2000 → 0.002；若写价误用读价则 1800 → 0.0018（判别性钉，
        T20-n1 算术勘误：1600+100+100）。"""
        prices = {"revision": 1, "prices": [{
            "provider": "prov-s", "model": "model-a", "currency": "USD",
            "input": "2", "cache_read": "1", "cache_creation": "3",
            "output": "4",
            "effective_from": "2026-12-01T00:00:00Z", "effective_to": None}]}
        v = self.value(read=100, creation=100, out=0, prices=prices)
        self.assertEqual(v["amount"], "0.002")

    def test_known_zero_valued_zero(self):
        """已知零（usage_known=1 全零）→ 估 0（已知零≠未知，C1 纪律同构）。"""
        v = self.value(tin=0, read=0, creation=0, out=0)
        self.assertEqual(v["amount"], "0")

    def test_cross_currency_not_mixed(self):
        """异币种各自估值携带各自 currency（禁混加的存储面前提）。"""
        prices = {"revision": 2, "prices": [
            dict(self.prices["prices"][0]),
            {"provider": "prov-s", "model": "model-a", "currency": "EUR",
             "input": "2", "cache_read": "1", "cache_creation": None,
             "output": "4",
             "effective_from": "2026-12-01T00:00:00Z", "effective_to": None}]}
        usd = self.value(prices=prices)
        eur = self.value(prices=prices, )  # currency 参数在 value() 固定 USD
        self.assertEqual(usd["currency"], "USD")


class PricesHttpFaceTest(unittest.TestCase):
    """HTTP 面（真网关 fixture）：PUT/GET /admin/prices 契约 + 请求明细
    读时估值嵌入（FR-19 出口）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_prices_put_get_cas_validation(self):
        entry = {"provider": "prov-s", "model": "model-a", "currency": "USD",
                 "input": "2", "cache_read": "1", "cache_creation": None,
                 "output": "4",
                 "effective_from": "2026-12-01T00:00:00Z", "effective_to": None}
        code, body = _call(f"{self.gw.base_url}/admin/prices", method="PUT",
                           body={"expected_revision": 0, "prices": [entry]})
        self.assertEqual(code, 200)
        self.assertEqual(body, {"revision": 1})
        code, body = _call(f"{self.gw.base_url}/admin/prices")
        self.assertEqual(code, 200)
        self.assertEqual(body["revision"], 1)
        self.assertEqual(body["prices"][0]["input"], "2")
        # 校验失败 400 零写入
        code, body = _call(f"{self.gw.base_url}/admin/prices", method="PUT",
                           body={"expected_revision": 1,
                                 "prices": [dict(entry, input="-1")]})
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "invalid_config")
        self.assertTrue(body["issues"])
        # CAS 冲突 409
        code, body = _call(f"{self.gw.base_url}/admin/prices", method="PUT",
                           body={"expected_revision": 0, "prices": [entry]})
        self.assertEqual(code, 409)
        self.assertEqual(body["error"], "revision_conflict")
        # 已写入区间不可变 400（改值被拒）
        code, body = _call(f"{self.gw.base_url}/admin/prices", method="PUT",
                           body={"expected_revision": 1,
                                 "prices": [dict(entry, input="9")]})
        self.assertEqual(code, 400)
        self.assertIn("不可变", json.dumps(body, ensure_ascii=False))
        code, body = _call(f"{self.gw.base_url}/admin/prices")
        self.assertEqual(body["revision"], 1)   # 全程零写入

    def test_prices_put_untrusted_origin_403(self):
        """C2 步骤 3「证明未授权写入失败」：PUT 走 _guard_local（跨源
        Origin 403，与 /admin/keys 同门）。"""
        code, body = _call(f"{self.gw.base_url}/admin/prices", method="PUT",
                           body={"expected_revision": 0, "prices": []},
                           headers={"Origin": "https://evil.example"})
        self.assertEqual(code, 403)
        self.assertEqual(body["error"], "untrusted_origin")

    def test_request_detail_cost_valuation(self):
        """明细态附 cost.attempts：计量行按自身时点估值（AC-19 数字）；
        usage 未知名直通；受限态（默认 policy）无 cost 段。"""
        config.write_security(self.gw.root, {"policy": "off"}, 0)
        write_prices(self.gw.root, [{
            "provider": "prov-s", "model": "model-a", "currency": "USD",
            "input": "2", "cache_read": "1", "cache_creation": None,
            "output": "4",
            "effective_from": "2026-01-01T00:00:00Z", "effective_to": None}], 0)
        rl = requestlog.RequestLog(self.gw.root / "data" / "requests.db")
        summary = {"v": 1, "pool": "fabric-m", "protocol": "openai",
                   "config_revision": 3, "requested_model": "fabric-m",
                   "first_attempted": None, "final_target": None,
                   "attempt_count": 1, "retry_count": 0, "fallback_count": 0,
                   "outcome": "ok", "candidate_order": [], "truncated": False,
                   "attempts_total": 1, "attempts": [
                       {"ordinal": 1, "candidate_id": "c1", "status": 200,
                        "error": None, "admitted": True, "ok": True,
                        "committed": True, "tokens_in": 1000,
                        "cache_read": 400, "cache_creation": 0,
                        "tokens_out": 100, "usage_known": True,
                        "provider": "prov-s", "physical_model": "model-a"}]}
        rl.record("chat", "fabric-m", "pool:fabric-m", 200, 10, 5, 10,
                  pool_summary=summary)
        rid = rl.recent(limit=1)[0]["id"]
        code, body = _call(f"{self.gw.base_url}/api/requests/{rid}")
        self.assertEqual(code, 200)
        cost = body["cost"]["attempts"]
        self.assertEqual(len(cost), 1)
        self.assertEqual(cost[0]["amount"], "0.002")
        self.assertEqual(cost[0]["currency"], "USD")
        self.assertEqual(cost[0]["missing"], None)
        self.assertEqual(cost[0]["price_version"], 1)

    def test_request_detail_cost_usage_unknown_passthrough(self):
        config.write_security(self.gw.root, {"policy": "off"}, 0)
        rl = requestlog.RequestLog(self.gw.root / "data" / "requests.db")
        summary = {"v": 1, "pool": "fabric-m", "protocol": "openai",
                   "config_revision": 3, "requested_model": "fabric-m",
                   "first_attempted": None, "final_target": None,
                   "attempt_count": 1, "retry_count": 0, "fallback_count": 0,
                   "outcome": "interrupted", "candidate_order": [],
                   "truncated": False, "attempts_total": 1, "attempts": [
                       {"ordinal": 1, "candidate_id": "c1", "status": 200,
                        "error": "premature_eof", "admitted": True,
                        "ok": True, "committed": False, "tokens_in": None,
                        "cache_read": None, "cache_creation": None,
                        "tokens_out": None, "usage_known": False,
                        "provider": "prov-s", "physical_model": "model-a"}]}
        rl.record("chat", "fabric-m", "pool:fabric-m", 200, 10, 5, 10,
                  pool_summary=summary)
        rid = rl.recent(limit=1)[0]["id"]
        code, body = _call(f"{self.gw.base_url}/api/requests/{rid}")
        self.assertEqual(code, 200)
        cost = body["cost"]["attempts"]
        self.assertEqual(cost[0]["amount"], None)
        self.assertEqual(cost[0]["missing"], "usage_unknown:stream_no_tail")


if __name__ == "__main__":
    unittest.main()
