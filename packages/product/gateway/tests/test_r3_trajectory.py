# R3 · T-15 历史轨迹（FR-15，0.1.56）：请求详情按当时的选择与尝试解释——
#   摘要扩展（现有 pool_summary v1 附加键，无库 schema 变更）：请求关联号
#   （= 行 id，RequestLog 落账时回戳）、候选顺序（选择代快照：跳过/受阻/
#   尝试 + 固定码原因）、重试等待（实际等待 ms）、切换原因（固定码枚举）、
#   总耗时、轨迹截断标志。旧记录缺键 = 读面如实缺省（console 显
#   「历史未记录」，网关不补算）。C1 纪律不变：固定码、无上游原文、无凭据；
#   配置面字符串（candidate_id 等用户可控）写入前长度钳制。
# 合成案例（phase-2 R3 §3）：A 冷却跳过、B 限流切换、C 成功——候选数 3、
#   尝试目标数 2、重试次数单列。
import json
import tempfile
import unittest
from pathlib import Path

from atlasfabric_gateway import pools
from atlasfabric_gateway.requestlog import RequestLog


class FakeClock:
    def __init__(self, t=1000.0):
        self.t = float(t)

    def mono(self):
        return self.t

    def sleep(self, s):
        self.t += float(s)


def _cand(cid, priority=1, provider="prov", model_id="m"):
    return {"id": cid, "priority": priority, "kind": "cloud",
            "provider": provider, "model_id": model_id}


def _ac(cid, fingerprint=None, target=None):
    efp = fingerprint or f"cloud:{cid}"
    tfp = target or f"{efp}/{_cand(cid)['model_id']}"
    return pools.AttemptCandidate(_cand(cid), efp, tfp)


def _res(**over):
    base = {"ok": False, "committed": False, "status": None, "error": None,
            "admitted": True, "incompatible": False, "retry_after": None,
            "usage": None, "ttft_ms": None, "route": None}
    base.update(over)
    return pools.AttemptResult(**base)


def _pool_body(max_attempts=5, deadline_ms=300000, candidates=None):
    return {"name": "p", "enabled": True, "strategy": "priority_failover",
            "allowed_locations": ["cloud"], "allow_cross_location": False,
            "max_attempts": max_attempts, "deadline_ms": deadline_ms,
            "candidates": candidates or []}


def _decisions(reasons: dict) -> tuple:
    """选择代决策快照（select_pool.CandidateDecision 形）：reasons = {cid: reason}，
    reason=None → included（ok）。"""
    return tuple(
        pools.CandidateDecision(candidate_id=cid,
                                included=(r is None), reason=r or "ok")
        for cid, r in reasons.items())


def _summary(out, *, decisions=(), candidates=(), total_elapsed_ms=None):
    return pools.build_pool_summary(
        out, pool_name="p", protocol="openai", config_revision=7,
        requested_model="fabric-web", candidates=candidates,
        decisions=decisions, total_elapsed_ms=total_elapsed_ms)


class SwitchReasonTest(unittest.TestCase):
    """切换原因固定码（FR-15「切换原因」）：逐动作表分支单列。"""

    def test_spec_case_cooldown_skip_rate_limit_switch_success(self):
        """合成主案例：A 冷却跳过（准入拒绝）、B 限流切换（Retry-After 超上限）、
        C 成功。切换码逐跳可辨。"""
        clock = FakeClock()
        cd = pools.CooldownStore()
        cd.add("cloud:a", now=clock.mono())          # A 端点冷却中
        acs = [_ac("a"), _ac("b"), _ac("c")]
        tr_calls = []
        calls = {"n": 0}

        def transport(cand, remaining):
            tr_calls.append(cand.id)
            calls["n"] += 1
            if cand.id == "b":
                return _res(status=429, retry_after=45.0)  # >30s 上限 → 切
            return _res(ok=True, status=200)

        out = pools.run_attempts(_pool_body(), acs, transport, cooldowns=cd,
                                 monotonic=clock.mono, sleep=clock.sleep)
        self.assertTrue(out.ok)
        self.assertEqual(out.candidate_id, "c")
        self.assertEqual(tr_calls, ["b", "c"])       # A 未发上游（零试探消费）
        recs = out.attempts
        self.assertEqual([r.candidate_id for r in recs], ["a", "b", "c"])
        self.assertEqual(recs[0].error, "cooldown_admission")
        self.assertIsNone(recs[0].switch)            # 首记录无切换码
        self.assertEqual(recs[1].switch, "prev_cooldown_skip")
        self.assertEqual(recs[2].switch, "prev_rate_limited")
        self.assertEqual(clock.t, 1000.0)            # 切换路径不等待

    def test_same_target_retry_wait_recorded(self):
        """429 同目标重试：重试记录单列实际等待 wait_ms + retry_same_target。"""
        clock = FakeClock()
        acs = [_ac("c1")]
        script = [_res(status=429, retry_after=5.0),
                  _res(ok=True, status=200)]
        out = pools.run_attempts(_pool_body(), acs,
                                 lambda c, r: script.pop(0),
                                 monotonic=clock.mono, sleep=clock.sleep)
        self.assertTrue(out.ok)
        first, retry = out.attempts
        self.assertIsNone(first.switch)
        self.assertEqual(retry.switch, "retry_same_target")
        self.assertAlmostEqual(retry.wait_ms, 5000.0, delta=1.0)

    def test_5xx_retry_then_switch_codes(self):
        """5xx：同目标重试码 retry_5xx；重试后再失败切换码 prev_upstream_5xx。"""
        clock = FakeClock()
        acs = [_ac("c1"), _ac("c2")]

        def transport(cand, remaining):
            if cand.id == "c1":
                return _res(status=502, error="upstream boom")
            return _res(ok=True, status=200)

        out = pools.run_attempts(_pool_body(), acs, transport,
                                 monotonic=clock.mono, sleep=clock.sleep)
        recs = out.attempts
        self.assertEqual([r.candidate_id for r in recs], ["c1", "c1", "c2"])
        self.assertEqual(recs[1].switch, "retry_5xx")
        self.assertEqual(recs[2].switch, "prev_upstream_5xx")

    def test_connect_failure_auth_incompatible_not_admitted_codes(self):
        """连接失败/401/不兼容/准入拒绝 → 下一记录切换码逐格。"""
        clock = FakeClock()

        def transport(cand, remaining):
            return {"c1": _res(status=None, error="conn", phase="connect"),
                    "c2": _res(status=401, error="auth"),
                    "c3": _res(status=400, error="bad", incompatible=True),
                    "c4": _res(admitted=False, error="stale_port"),
                    "c5": _res(ok=True, status=200)}[cand.id]

        acs = [_ac("c1"), _ac("c2"), _ac("c3"), _ac("c4"), _ac("c5")]
        out = pools.run_attempts(_pool_body(), acs, transport,
                                 monotonic=clock.mono, sleep=clock.sleep)
        recs = out.attempts
        codes = [r.switch for r in recs]
        self.assertEqual(codes, [None, "prev_connect_failure",
                                 "prev_auth_rejected", "prev_incompatible",
                                 "prev_not_admitted"])

    def test_unclassified_failure_switch_code(self):
        """未归类未提交失败（4xx 均为不回退类 → 用 3xx 未提交形）→
        保守切换码 prev_unclassified。"""
        clock = FakeClock()
        acs = [_ac("c1"), _ac("c2")]

        def transport(cand, remaining):
            if cand.id == "c1":
                return _res(status=302, error="redirect")
            return _res(ok=True, status=200)

        out = pools.run_attempts(_pool_body(), acs, transport,
                                 monotonic=clock.mono, sleep=clock.sleep)
        self.assertEqual(out.attempts[1].switch, "prev_unclassified")


class CandidateOrderTest(unittest.TestCase):
    """候选顺序（FR-15「候选顺序 / 跳过或尝试」）：选择代快照全序入摘要。"""

    def test_spec_case_full_order_with_skips(self):
        """主案例：候选数 3（A 冷却跳过 / B / C 尝试）、尝试目标数 2。
        生产形：A 在选择代被排除——decisions 有、run_attempts 不见
        （sel.ordered 只含放行候选）。"""
        acs = [_ac("b"), _ac("c")]

        def transport(cand, remaining):
            if cand.id == "b":
                return _res(status=429, retry_after=45.0)
            return _res(ok=True, status=200)

        clock = FakeClock()
        out = pools.run_attempts(_pool_body(), acs, transport,
                                 monotonic=clock.mono, sleep=clock.sleep)
        dec = _decisions({"a": "cooldown", "b": None, "c": None})
        s = _summary(out, decisions=dec, candidates=acs,
                     total_elapsed_ms=123.4)
        order = s["candidate_order"]
        self.assertEqual([o["candidate_id"] for o in order], ["a", "b", "c"])
        self.assertEqual(order[0], {"candidate_id": "a",
                                    "disposition": "skipped",
                                    "reason": "cooldown"})
        self.assertEqual(order[1]["disposition"], "attempted")
        self.assertIsNone(order[1]["reason"])
        self.assertEqual(order[2]["disposition"], "attempted")
        self.assertEqual(s["attempt_count"], 2)      # 尝试目标数 2
        self.assertEqual(s["retry_count"], 0)        # 重试次数单列（0）
        self.assertEqual(s["fallback_count"], 1)     # B→C
        self.assertEqual(s["total_elapsed_ms"], 123.4)
        self.assertFalse(s["truncated"])

    def test_blocked_disposition_from_admission_records(self):
        """选择代放行但准入被拒（竞态冷却）→ disposition=blocked + 固定码。"""
        recs = (
            pools.AttemptRecord(ordinal=1, candidate_id="a",
                                error="cooldown_admission", admitted=False),
            pools.AttemptRecord(ordinal=2, candidate_id="b", ok=True,
                                status=200, admitted=True, committed=True),
        )
        out = pools.AttemptOutcome(ok=True, committed=True, status=200,
                                   candidate_id="b", attempts=recs)
        dec = _decisions({"a": None, "b": None})
        s = _summary(out, decisions=dec)
        self.assertEqual(s["candidate_order"][0],
                         {"candidate_id": "a", "disposition": "blocked",
                          "reason": "cooldown_admission"})

    def test_order_falls_back_to_records_without_decisions(self):
        """旧调用面（无 decisions 入参）→ 从尝试记录派生全序（不冒认 skipped）。"""
        recs = (
            pools.AttemptRecord(ordinal=1, candidate_id="a", status=429,
                                admitted=True),
            pools.AttemptRecord(ordinal=2, candidate_id="b", ok=True,
                                status=200, admitted=True, committed=True),
        )
        out = pools.AttemptOutcome(ok=True, committed=True, status=200,
                                   candidate_id="b", attempts=recs)
        s = _summary(out)
        self.assertEqual(
            [(o["candidate_id"], o["disposition"]) for o in s["candidate_order"]],
            [("a", "attempted"), ("b", "attempted")])


class SummaryPrivacyCapsTest(unittest.TestCase):
    """T-17 字段白名单 + 长度钳制（FR-17）：配置面字符串（candidate_id 等
    用户可控）不得原长入摘要。"""

    LONG = "c" * 300

    def test_long_candidate_id_capped(self):
        recs = (pools.AttemptRecord(ordinal=1, candidate_id=self.LONG,
                                    ok=True, status=200, admitted=True,
                                    committed=True),)
        out = pools.AttemptOutcome(ok=True, committed=True, status=200,
                                   candidate_id=self.LONG, attempts=recs)
        dec = _decisions({self.LONG: None})
        s = _summary(out, decisions=dec, candidates=())
        self.assertLessEqual(len(s["final_target"]["candidate_id"]), 120)
        self.assertLessEqual(len(s["candidate_order"][0]["candidate_id"]), 120)
        self.assertLessEqual(len(s["attempts"][0]["candidate_id"]), 120)


class SummaryTruncationTest(unittest.TestCase):
    """轨迹长度上限 + 截断标志（FR-15「限制轨迹长度并标明截断」）。"""

    def test_attempts_capped_with_truncation_flag(self):
        n = 80
        recs = tuple(
            pools.AttemptRecord(ordinal=i + 1, candidate_id=f"c{i % 5}",
                                status=502, admitted=True)
            for i in range(n))
        out = pools.AttemptOutcome(ok=False, committed=False, status=502,
                                   error="upstream_502", attempts=recs)
        s = _summary(out)
        self.assertTrue(s["truncated"])
        self.assertEqual(s["attempts_total"], n)
        self.assertEqual(len(s["attempts"]), pools.SUMMARY_ATTEMPTS_CAP)
        self.assertLessEqual(pools.SUMMARY_ATTEMPTS_CAP, 64)

    def test_short_trajectory_not_truncated(self):
        recs = (pools.AttemptRecord(ordinal=1, candidate_id="c1", ok=True,
                                    status=200, admitted=True,
                                    committed=True),)
        out = pools.AttemptOutcome(ok=True, committed=True, status=200,
                                   candidate_id="c1", attempts=recs)
        s = _summary(out)
        self.assertFalse(s["truncated"])
        self.assertEqual(s["attempts_total"], 1)

    def test_retry_wait_total(self):
        recs = (
            pools.AttemptRecord(ordinal=1, candidate_id="c1", status=429,
                                admitted=True),
            pools.AttemptRecord(ordinal=2, candidate_id="c1", ok=True,
                                status=200, admitted=True, committed=True,
                                wait_ms=5000.0),
        )
        out = pools.AttemptOutcome(ok=True, committed=True, status=200,
                                   candidate_id="c1", attempts=recs)
        s = _summary(out)
        self.assertEqual(s["retry_wait_ms"], 5000.0)


class RequestLogStampTest(unittest.TestCase):
    """请求关联号（FR-15「请求关联号」）：行 id 落账时回戳进摘要——跳转
    主键与摘要内关联号同源。读面白名单扩展（新键透传、旧行缺键如实缺省）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = RequestLog(Path(self.tmp.name) / "requests.db")

    def tearDown(self):
        self.tmp.cleanup()

    def _record_pool_row(self, summary=None):
        summary = summary or {
            "v": 1, "pool": "p", "protocol": "openai",
            "config_revision": 7, "requested_model": "fabric-web",
            "first_attempted": None, "final_target": None,
            "attempt_count": 0, "retry_count": 0, "fallback_count": 0,
            "outcome": "ok", "attempts": [],
        }
        self.log.record("anthropic", "fabric-web", "pool:p", 200, 12, 10, 20,
                        pool_summary=summary)
        return summary

    def test_request_id_stamped_equals_row_id(self):
        self._record_pool_row()
        rows = self.log.recent(limit=5)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertIsInstance(row.get("id"), int)
        self.assertEqual(row["pool_summary"]["request_id"], row["id"])

    def test_non_pool_row_has_no_summary(self):
        self.log.record("chat", "m", "eng:e", 200, 5, 10, 20)
        rows = self.log.recent(limit=5)
        self.assertIsNone(rows[0].get("pool_summary"))

    def test_legacy_row_new_keys_absent_not_recomputed(self):
        """旧摘要（无新键）读面如实透出缺省——网关不用当前配置补算。"""
        legacy = {"v": 1, "pool": "p", "outcome": "ok", "attempts": []}
        self._record_pool_row(summary=legacy)
        row = self.log.recent(limit=5)[0]
        ps = row["pool_summary"]
        self.assertNotIn("candidate_order", ps)
        self.assertNotIn("total_elapsed_ms", ps)
        self.assertNotIn("retry_wait_ms", ps)
        self.assertNotIn("truncated", ps)
        self.assertNotIn("attempts_total", ps)
        self.assertIn("request_id", ps)  # 回戳键（行身份，非配置补算）

    def test_new_keys_pass_read_whitelist(self):
        summary = {
            "v": 1, "pool": "p", "outcome": "ok", "attempts": [
                {"ordinal": 1, "candidate_id": "c1", "status": 429,
                 "wait_ms": 5000.0, "switch": None},
                {"ordinal": 2, "candidate_id": "c1", "status": 200, "ok": True,
                 "wait_ms": 0.0, "switch": "retry_same_target"}],
            "candidate_order": [
                {"candidate_id": "c1", "disposition": "attempted",
                 "reason": None},
                {"candidate_id": "x" * 300, "disposition": "skipped",
                 "reason": "cooldown"}],
            "total_elapsed_ms": 42.5, "retry_wait_ms": 5000.0,
            "truncated": False, "attempts_total": 2,
        }
        self._record_pool_row(summary=summary)
        ps = self.log.recent(limit=5)[0]["pool_summary"]
        self.assertEqual(ps["total_elapsed_ms"], 42.5)
        self.assertEqual(ps["retry_wait_ms"], 5000.0)
        self.assertFalse(ps["truncated"])
        self.assertEqual(ps["attempts_total"], 2)
        self.assertEqual(ps["attempts"][1]["switch"], "retry_same_target")
        self.assertEqual(ps["attempts"][0]["wait_ms"], 5000.0)
        # 读取沿长度钳制：存储侧越形长串不外泄（纵深防御，写面已钳）
        self.assertLessEqual(
            len(ps["candidate_order"][1]["candidate_id"]), 120)

    def test_candidate_order_malformed_entry_nulled(self):
        summary = {"v": 1, "pool": "p", "outcome": "ok", "attempts": [],
                   "candidate_order": ["not-a-dict", 42],
                   "truncated": False, "attempts_total": 0}
        self._record_pool_row(summary=summary)
        ps = self.log.recent(limit=5)[0]["pool_summary"]
        self.assertEqual(ps["candidate_order"], [None, None])

    def test_get_by_row_id(self):
        self._record_pool_row()
        row = self.log.recent(limit=5)[0]
        got = self.log.get(row["id"])
        self.assertIsNotNone(got)
        self.assertEqual(got["id"], row["id"])
        self.assertEqual(got["pool_summary"]["request_id"], row["id"])
        self.assertIsNone(self.log.get(99999))

    def test_unknown_keys_stripped_on_read(self):
        summary = {"v": 1, "pool": "p", "outcome": "ok", "attempts": [],
                   "injected": "leak"}
        self._record_pool_row(summary=summary)
        ps = self.log.recent(limit=5)[0]["pool_summary"]
        self.assertNotIn("injected", ps)


class RequestDetailHttpTest(unittest.TestCase):
    """/api/requests 读面（FR-15 读沿）：行 id（关联号）入列 + 单行详情
    端点 + 受限面降级 + 池路径轨迹入账（候选顺序/切换码全链）。"""

    def setUp(self):
        import time as _t
        import uuid
        from atlasfabric_gateway import cloud as cloud_mod
        from tests._harness import GatewayFixture
        from tests.test_bridge_http import CHAT, KEY, BodyStub, call
        self._call = call
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = BodyStub({CHAT: ("json", (200, {"id": "x", "object":
                                                    "chat.completion",
                                                    "choices": []}))})
        self.stub.start()
        # 指纹隔离（S3 熔断/冷却为模块级进程内单例）：每用例独立 provider 名
        sfx = uuid.uuid4().hex[:6]
        self.dead_prov, self.ok_prov = f"prov-dead-{sfx}", f"prov-ok-{sfx}"
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                self.dead_prov: {"enabled": True,
                                 "openai_base": "http://127.0.0.1:1",
                                 "anthropic_base": None,
                                 "enabled_models": ["cloud-model"],
                                 "model_specs": {}, "aliases": {}},
                self.ok_prov: {"enabled": True,
                               "openai_base": self.stub.base_url,
                               "anthropic_base": None,
                               "enabled_models": ["cloud-model"],
                               "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)
        code, _ = call(f"{self.gw.base_url}/admin/pools", "PUT",
                       {"expected_revision": 0,
                        "pools": {"fabric-r3": {
                            "enabled": True,
                            "strategy": "priority_failover",
                            "allowed_locations": ["cloud"],
                            "allow_cross_location": False,
                            "max_attempts": 3, "deadline_ms": 60000,
                            "candidates": [
                                {"id": "c1", "priority": 1, "kind": "cloud",
                                 "provider": self.dead_prov,
                                 "model_id": "cloud-model"},
                                {"id": "c2", "priority": 2, "kind": "cloud",
                                 "provider": self.ok_prov,
                                 "model_id": "cloud-model"}]}}})
        self.assertEqual(code, 200)
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-r3", "messages": []})
        self.assertEqual(code, 200, out)
        self._t = _t

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _latest(self):
        deadline = self._t.time() + 2.0
        while True:
            code, out = self._call(f"{self.gw.base_url}/api/requests?limit=5")
            rows = [r for r in (out.get("requests") or [])
                    if r.get("pool_summary")
                    and r["pool_summary"].get("pool") == "fabric-r3"]
            if rows:
                return rows[0]
            if self._t.time() >= deadline:
                self.fail("池记账行 2s 内未出现")
            self._t.sleep(0.05)

    def test_list_rows_carry_id_and_stamped_summary(self):
        row = self._latest()
        self.assertIsInstance(row["id"], int)
        self.assertEqual(row["pool_summary"]["request_id"], row["id"])

    def test_pool_path_records_candidate_order_and_switch(self):
        """全链：连接失败切换 → 摘要候选顺序（2/2 尝试）+ 切换码 +
        总耗时 + 重试等待合计。"""
        row = self._latest()
        ps = row["pool_summary"]
        self.assertEqual(ps["attempt_count"], 2)
        self.assertEqual(ps["fallback_count"], 1)
        self.assertEqual([o["candidate_id"] for o in ps["candidate_order"]],
                         ["c1", "c2"])
        self.assertTrue(all(o["disposition"] == "attempted"
                            for o in ps["candidate_order"]))
        self.assertEqual(ps["attempts"][-1]["switch"], "prev_connect_failure")
        self.assertIsInstance(ps["total_elapsed_ms"], (int, float))
        self.assertFalse(ps["truncated"])

    def test_detail_endpoint_full_and_404(self):
        row = self._latest()
        code, out = self._call(
            f"{self.gw.base_url}/api/requests/{row['id']}")
        self.assertEqual(code, 200)
        self.assertEqual(out["id"], row["id"])
        self.assertEqual(out["pool_summary"]["request_id"], row["id"])
        code, _ = self._call(f"{self.gw.base_url}/api/requests/999999")
        self.assertEqual(code, 404)
        code, _ = self._call(f"{self.gw.base_url}/api/requests/not-an-id")
        self.assertEqual(code, 404)

    def test_restricted_face_hides_detail_keeps_id(self):
        """受限调用隐藏敏感详情（FR-17）：无钥匙请求（policy 缺省非 off）→
        列表与单行详情均为行骨架（身份列与轨迹不入响应），id 保留（跳转
        主键非身份字段）。"""
        import urllib.request
        row = self._latest()
        code, out = self._call(f"{self.gw.base_url}/api/requests?limit=5")
        self.assertEqual(code, 200)
        self.assertNotIn("restricted_sections", out)  # 钥匙在 → 明细态基线

        def _raw(path):
            with urllib.request.urlopen(
                    f"{self.gw.base_url}{path}", timeout=5) as r:
                return r.status, json.loads(r.read())

        code, out = _raw("/api/requests?limit=5")
        self.assertEqual(code, 200)
        skeleton = next(r for r in out["requests"] if r.get("id") == row["id"])
        self.assertNotIn("pool_summary", skeleton)
        self.assertNotIn("model", skeleton)
        self.assertIn("id", skeleton)
        self.assertIn("restricted_sections", out)
        code, out = _raw(f"/api/requests/{row['id']}")
        self.assertEqual(code, 200)
        self.assertNotIn("pool_summary", out)
        self.assertNotIn("model", out)
        self.assertEqual(out["id"], row["id"])
        self.assertIn("restricted_sections", out)


class SelectionFailureSummaryHttpTest(unittest.TestCase):
    """选择失败摘要（sel.error 路径）：候选顺序=全 skipped 快照（当时事实，
    不冒认尝试）；新键与主路径同形。"""

    def test_no_ready_target_summary_has_full_skip_order(self):
        import time as _t
        from atlasfabric_gateway import cloud as cloud_mod
        from tests._harness import GatewayFixture
        from tests.test_bridge_http import CHAT, KEY, call
        self._call = call
        gw = GatewayFixture()
        try:
            code, _ = call(f"{gw.base_url}/admin/keys", "PUT",
                           {"expected_revision": 0,
                            "keys": [{"id": "t", "key": KEY}]})
            self.assertEqual(code, 200)
            cloud_mod.write_cloud(gw.root, {
                "providers": {
                    "prov-x": {"enabled": True,
                               "openai_base": "http://127.0.0.1:1",
                               "anthropic_base": None,
                               "enabled_models": ["cloud-model"],
                               "model_specs": {}, "aliases": {}}},
                "retired_aliases": {}}, 0)
            code, _ = call(f"{gw.base_url}/admin/pools", "PUT",
                           {"expected_revision": 0,
                            "pools": {"fabric-empty": {
                                "enabled": True,
                                "strategy": "priority_failover",
                                "allowed_locations": ["local"],
                                "allow_cross_location": False,
                                "max_attempts": 3, "deadline_ms": 60000,
                                "candidates": [
                                    {"id": "cx", "priority": 1,
                                     "kind": "cloud", "provider": "prov-x",
                                     "model_id": "cloud-model"}]}}})
            self.assertEqual(code, 200)
            code, out = call(f"{gw.base_url}{CHAT}", "POST",
                             {"model": "fabric-empty", "messages": []})
            # no_compatible_target=400（A-PS1 契约）：候选位置策略全排除
            self.assertEqual(code, 400, out)
            deadline = _t.time() + 2.0
            row = None
            while row is None and _t.time() < deadline:
                code, out = call(f"{gw.base_url}/api/requests?limit=5")
                rows = [r for r in (out.get("requests") or [])
                        if r.get("pool_summary")
                        and r["pool_summary"].get("pool") == "fabric-empty"]
                row = rows[0] if rows else None
                _t.sleep(0.05)
            self.assertIsNotNone(row, "选择失败记账行 2s 内未出现")
            ps = row["pool_summary"]
            self.assertEqual(ps["outcome"], "pool_unavailable")
            self.assertEqual(ps["candidate_order"],
                             [{"candidate_id": "cx",
                               "disposition": "skipped",
                               "reason": "location_not_allowed"}])
            self.assertEqual(ps["attempts"], [])
            self.assertFalse(ps["truncated"])
            self.assertEqual(ps["attempts_total"], 0)
            self.assertEqual(ps["request_id"], row["id"])
        finally:
            gw.stop()
            gw.cleanup()


class PreviewAnnotationTest(unittest.TestCase):
    """预览标注（FR-15 预览面）：dry-run 零副作用不变 + previewed_at/
    config_revision（预览时间与当时代次——console 标注用）。"""

    def test_dry_run_annotates_preview_time_and_revision(self):
        from datetime import datetime
        from tests._harness import GatewayFixture
        from tests.test_bridge_http import KEY, call
        gw = GatewayFixture()
        try:
            code, _ = call(f"{gw.base_url}/admin/keys", "PUT",
                           {"expected_revision": 0,
                            "keys": [{"id": "t", "key": KEY}]})
            self.assertEqual(code, 200)
            code, out = call(f"{gw.base_url}/admin/pools", "PUT",
                             {"expected_revision": 0,
                              "pools": {"fabric-pv": {
                                  "enabled": True,
                                  "strategy": "priority_failover",
                                  "allowed_locations": ["cloud"],
                                  "allow_cross_location": False,
                                  "max_attempts": 3, "deadline_ms": 60000,
                                  "candidates": []}}})
            self.assertEqual(code, 200)
            code, out = call(f"{gw.base_url}/admin/pools/dry-run", "POST",
                             {"pool": "fabric-pv", "protocol": "openai"})
            self.assertEqual(code, 200, out)
            self.assertIn("previewed_at", out)
            datetime.fromisoformat(out["previewed_at"])   # 可解析时刻
            self.assertIsInstance(out["config_revision"], int)
            self.assertEqual(out["config_revision"], 1)   # PUT 后 revision=1
        finally:
            gw.stop()
            gw.cleanup()


if __name__ == "__main__":
    unittest.main()
