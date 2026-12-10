# 块4 T4 RED：转发与回退——IF pool_forward.py 动作表移植（假时钟全分支）。
#   spec §6.2 固定动作表 + §6.3 预算（首试占槽、同目标重试不占、≤2×max_attempts、
#   deadline 全局硬上限）+ CooldownStore（401/403 冷却 60s、404 隔离 1800s、
#   半开单飞）+ pool_summary v1（N7：固定码、无上游原文）。
import email.utils
import time
import unittest

from atlasfabric_gateway import pools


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


def _ac(cid, fingerprint=None):
    return pools.AttemptCandidate(_cand(cid), fingerprint or f"cloud:{cid}")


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


class ForwardBase(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.events = []  # (cand_id, remaining) 传输调用序

    def make_transport(self, script):
        """script: [(cand_id, AttemptResult | Exception), ...] 按调用序消费。"""
        def transport(cand, remaining):
            self.events.append((cand.id, round(remaining, 3)))
            item = script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return transport


class ActionTableTest(ForwardBase):
    def test_ok_first_candidate(self):
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([_res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(), acs, tr, monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        self.assertTrue(out.ok and out.committed)
        self.assertEqual(out.candidate_id, "c1")
        self.assertEqual(len(out.attempts), 1)

    def test_connection_failure_switches_immediately(self):
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([_res(status=None, error="conn"),
                                  _res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(), acs, tr, monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        self.assertTrue(out.ok)
        self.assertEqual(out.candidate_id, "c2")
        self.assertEqual([r.candidate_id for r in out.attempts], ["c1", "c2"])

    def test_429_respects_retry_after_and_retries_same_target(self):
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([_res(status=429, retry_after=5.0),
                                  _res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(), acs, tr, monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        self.assertTrue(out.ok)
        self.assertEqual(self.clock.t, 1005.0)  # 等待 5s 计入假钟
        # 同目标重试不占槽位：两次调用同一候选，c2 未被尝试
        self.assertEqual([e[0] for e in self.events], ["c1", "c1"])

    def test_429_without_header_defaults_10s(self):
        acs = [_ac("c1")]
        tr = self.make_transport([_res(status=429), _res(ok=True, status=200)])
        pools.run_attempts(_pool_body(), acs, tr, monotonic=self.clock.mono,
                           sleep=self.clock.sleep)
        self.assertEqual(self.clock.t, 1010.0)

    def test_429_over_cap_switches_without_wait(self):
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([_res(status=429, retry_after=45.0),
                                  _res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(), acs, tr, monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        self.assertTrue(out.ok)
        self.assertEqual(out.candidate_id, "c2")
        self.assertEqual(self.clock.t, 1000.0)  # 不等待、不缩短

    def test_429_second_time_switches(self):
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([_res(status=429, retry_after=1.0),
                                  _res(status=429, retry_after=1.0),
                                  _res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(), acs, tr, monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        self.assertTrue(out.ok)
        self.assertEqual(out.candidate_id, "c2")
        self.assertEqual(self.clock.t, 1001.0)  # 仅第一次等待

    def test_429_wait_over_remaining_switches(self):
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([_res(status=429, retry_after=120.0),
                                  _res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(deadline_ms=30000), acs, tr,
                                 monotonic=self.clock.mono, sleep=self.clock.sleep)
        self.assertTrue(out.ok)
        self.assertEqual(out.candidate_id, "c2")

    def test_5xx_retries_once_then_switches(self):
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([_res(status=502), _res(status=502),
                                  _res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(), acs, tr, monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        self.assertTrue(out.ok)
        self.assertEqual(out.candidate_id, "c2")
        self.assertEqual([e[0] for e in self.events], ["c1", "c1", "c2"])

    def test_401_cooldowns_and_switches(self):
        acs = [_ac("c1"), _ac("c2")]
        cd = pools.CooldownStore()
        tr = self.make_transport([_res(status=401), _res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(), acs, tr, cooldowns=cd,
                                 monotonic=self.clock.mono, sleep=self.clock.sleep)
        self.assertTrue(out.ok)
        self.assertTrue(cd.is_cooling("cloud:c1", now=self.clock.mono()))
        self.assertFalse(cd.is_cooling("cloud:c2", now=self.clock.mono()))

    def test_404_quarantines_and_terminates(self):
        acs = [_ac("c1"), _ac("c2")]
        cd = pools.CooldownStore()
        tr = self.make_transport([_res(status=404)])
        out = pools.run_attempts(_pool_body(), acs, tr, cooldowns=cd,
                                 monotonic=self.clock.mono, sleep=self.clock.sleep)
        self.assertFalse(out.ok)
        self.assertFalse(out.committed)
        self.assertEqual(out.status, 404)
        self.assertEqual(len(out.attempts), 1)  # 终止，不回退
        self.assertTrue(cd.is_cooling("cloud:c1", now=self.clock.t + 1700))
        self.assertFalse(cd.is_cooling("cloud:c1", now=self.clock.t + 1900))

    def test_400_terminates_no_fallback(self):
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([_res(status=400, error="bad")])
        out = pools.run_attempts(_pool_body(), acs, tr, monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        self.assertEqual((out.ok, out.status), (False, 400))
        self.assertEqual(len(out.attempts), 1)

    def test_501_terminates_before_5xx_retry(self):
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([_res(status=501), _res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(), acs, tr, monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        self.assertEqual((out.ok, out.status), (False, 501))
        self.assertEqual(len(self.events), 1)  # 不进入 5xx 重试分支

    def test_committed_terminates_no_replay(self):
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([_res(status=200, committed=True, ok=False,
                                       error="stream truncated")])
        out = pools.run_attempts(_pool_body(), acs, tr, monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        self.assertFalse(out.ok)
        self.assertTrue(out.committed)  # §6.4：已提交任何字节 → 永不重试/切换
        self.assertEqual(len(self.events), 1)

    def test_incompatible_400_switches_without_cooldown(self):
        acs = [_ac("c1"), _ac("c2")]
        cd = pools.CooldownStore()
        tr = self.make_transport([_res(status=400, incompatible=True),
                                  _res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(), acs, tr, cooldowns=cd,
                                 monotonic=self.clock.mono, sleep=self.clock.sleep)
        self.assertTrue(out.ok)
        self.assertFalse(cd.is_cooling("cloud:c1", now=self.clock.mono()))

    def test_incompatible_429_still_follows_action_table(self):
        """状态守卫：incompatible 只对 400 生效——带 incompatible 的 429 照走
        Retry-After 动作表，不得绕过等待。"""
        acs = [_ac("c1")]
        tr = self.make_transport([_res(status=429, incompatible=True,
                                       retry_after=2.0),
                                  _res(ok=True, status=200)])
        pools.run_attempts(_pool_body(), acs, tr, monotonic=self.clock.mono,
                           sleep=self.clock.sleep)
        self.assertEqual(self.clock.t, 1002.0)

    def test_max_attempts_budget(self):
        acs = [_ac("c1"), _ac("c2"), _ac("c3")]
        tr = self.make_transport([_res(status=None), _res(status=None)])
        out = pools.run_attempts(_pool_body(max_attempts=2), acs, tr,
                                 monotonic=self.clock.mono, sleep=self.clock.sleep)
        self.assertEqual(len(self.events), 2)  # c3 未尝试
        self.assertEqual(out.error_code, "pool_unavailable")

    def test_max_attempts_disk_stock_expands_effective_slots(self):
        """A-PS6 生效路径（磁盘存量容忍）：池体全量候选数 > max_attempts →
        有效槽位扩展到全覆盖——0.1.16 存量（未经写侧归一）的后续候选可达
        （fabric-max 事故语义；IF config.py@35aeb10:298-309 同构）。"""
        cands = [_cand("c1"), _cand("c2"), _cand("c3")]
        pool = _pool_body(max_attempts=2, candidates=cands)
        acs = [pools.AttemptCandidate(c, f"cloud:{c['id']}") for c in cands]
        tr = self.make_transport([_res(status=None), _res(status=None),
                                  _res(ok=True, status=200)])
        out = pools.run_attempts(pool, acs, tr, monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        self.assertTrue(out.ok)  # RED：现状 2 槽位后 break，c3 不可达
        self.assertEqual([e[0] for e in self.events], ["c1", "c2", "c3"])

    def test_deadline_breaks_loop(self):
        acs = [_ac("c1"), _ac("c2")]

        def slow_transport(cand, remaining):
            self.events.append(cand.id)
            self.clock.t += 200.0  # 单次尝试耗尽 300s 预算的大半
            return _res(status=None)

        out = pools.run_attempts(_pool_body(deadline_ms=30000), acs,
                                 slow_transport, monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(out.error_code, "pool_unavailable")

    def test_transport_exception_switches_and_consumes_slot(self):
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([RuntimeError("boom"), _res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(max_attempts=2), acs, tr,
                                 monotonic=self.clock.mono, sleep=self.clock.sleep)
        self.assertTrue(out.ok)
        self.assertEqual([r.candidate_id for r in out.attempts], ["c1", "c2"])
        self.assertTrue(out.attempts[0].admitted)  # 终审 I7：保守计已尝试

    def test_cooldown_admission_skips_cooling_candidate(self):
        acs = [_ac("c1"), _ac("c2")]
        cd = pools.CooldownStore()
        cd.add("cloud:c1", now=self.clock.mono())
        tr = self.make_transport([_res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(), acs, tr, cooldowns=cd,
                                 monotonic=self.clock.mono, sleep=self.clock.sleep)
        self.assertTrue(out.ok)
        self.assertEqual([e[0] for e in self.events], ["c2"])  # c1 准入跳过
        rec = next(r for r in out.attempts if r.admitted)
        self.assertEqual(rec.candidate_id, "c2")


class ParseRetryAfterTest(ForwardBase):
    """A-B4（块6 T9，IF forwarder.py:82-105 终审 #12 同构）：Retry-After 双形
    解析——延迟秒数（含小数）与 HTTP-date。缺失/畸形/非有限/负值 → None
    （调用方回退默认等待）；0..3600 原值保留；超 3600 钳到 3600（不折 None，
    保 run_attempts 30s failover 阈值生效——评审 2026-12-09 fail-open 处置）。
    部分 provider 返回 date 形，float(int(...)) 解析会静默丢弃 → 池层拿不到
    等待时长、长等待窗内过早打同一候选。"""

    def test_integer_and_float_seconds(self):
        self.assertEqual(pools.parse_retry_after("120"), 120.0)
        self.assertEqual(pools.parse_retry_after("1.5"), 1.5)
        self.assertEqual(pools.parse_retry_after(" 30 "), 30.0)

    def test_http_date_future(self):
        future = email.utils.formatdate(time.time() + 120, usegmt=True)
        self.assertAlmostEqual(pools.parse_retry_after(future), 120.0, delta=2.0)

    def test_http_date_past_is_none(self):
        past = email.utils.formatdate(time.time() - 30, usegmt=True)
        self.assertIsNone(pools.parse_retry_after(past))

    def test_clamp_beyond_3600_caps_not_discards(self):
        # 0..3600 钳制：超长值钳到 3600（不折 None）——超长 Retry-After 须走
        # run_attempts 的 30s failover 阈值切候选，不得折成默认 10s 同目标
        # 重试打回限流上游（评审 2026-12-09 fail-open 处置）
        far = email.utils.formatdate(time.time() + 7200, usegmt=True)
        self.assertEqual(pools.parse_retry_after(far), 3600.0)
        self.assertEqual(pools.parse_retry_after("99999"), 3600.0)

    def test_non_finite_is_malformed_none(self):
        # 非有限 float（inf/nan）视同畸形 → None（默认等待）
        self.assertIsNone(pools.parse_retry_after("inf"))
        self.assertIsNone(pools.parse_retry_after("nan"))
        self.assertIsNone(pools.parse_retry_after("1e999"))

    def test_negative_is_none(self):
        self.assertIsNone(pools.parse_retry_after("-5"))

    def test_garbage_and_missing(self):
        self.assertIsNone(pools.parse_retry_after("not-a-date"))
        self.assertIsNone(pools.parse_retry_after(None))
        self.assertIsNone(pools.parse_retry_after(""))

    def test_clamped_value_drives_failover_switch(self):
        """钳值经动作表生效：retry_after=3600（>30s 阈值）→ 立即切下一候选，
        不等待、不同目标重试。"""
        clock = FakeClock()
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([_res(status=429, retry_after=3600.0),
                                  _res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(), acs, tr, monotonic=clock.mono,
                                 sleep=clock.sleep)
        self.assertTrue(out.ok)
        self.assertEqual(out.candidate_id, "c2")
        self.assertEqual(clock.t, 1000.0)  # 不等待


class CooldownStoreTest(unittest.TestCase):
    def test_half_open_single_flight_and_recovery(self):
        cd = pools.CooldownStore()
        cd.add("fp", now=1000.0)
        self.assertTrue(cd.is_cooling("fp", now=1000.0))
        self.assertFalse(cd.is_cooling("fp", now=1060.5))  # 60s TTL 到期
        self.assertTrue(cd.claim_probe("fp", now=1060.5))  # 半开单飞
        self.assertFalse(cd.claim_probe("fp", now=1060.5))  # 并发第二请求
        self.assertFalse(cd.is_cooling("fp", now=1060.5))  # 到期不上报（被动恢复）
        cd.finish_probe("fp", ok=False, now=1060.5)  # 探测失败 → 重新冷却
        self.assertTrue(cd.is_cooling("fp", now=1060.5))
        # 再到期 → 探测成功 → 完全恢复
        self.assertTrue(cd.claim_probe("fp", now=1121.0))
        cd.finish_probe("fp", ok=True, now=1121.0)
        self.assertFalse(cd.is_cooling("fp", now=1121.0))
        self.assertTrue(cd.claim_probe("fp", now=1121.0))  # 健康端点放行

    def test_quarantine_long_ttl(self):
        cd = pools.CooldownStore()
        cd.quarantine("fp", now=1000.0)
        self.assertTrue(cd.is_cooling("fp", now=2000.0))
        self.assertFalse(cd.is_cooling("fp", now=2900.0))


class PoolSummaryTest(ForwardBase):
    def test_summary_counts_and_fixed_codes(self):
        acs = [_ac("c1"), _ac("c2"), _ac("c3")]
        tr = self.make_transport([_res(status=None, error="conn refused"),
                                  _res(status=502, error="upstream boom"),
                                  _res(status=502, error="upstream boom"),
                                  _res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(), acs, tr, monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        s = pools.build_pool_summary(out, pool_name="p", protocol="openai",
                                     config_revision=7,
                                     requested_model="fabric-web", candidates=acs)
        self.assertEqual(s["v"], 1)
        self.assertEqual(s["pool"], "p")
        self.assertEqual(s["requested_model"], "fabric-web")
        ident1 = {"candidate_id": "c1", "provider": "prov",
                  "requested_model_id": "m", "actual_model_id": "m"}
        self.assertEqual(s["first_attempted"], ident1)
        self.assertEqual(s["final_target"], {**ident1, "candidate_id": "c3"})
        self.assertEqual(s["attempt_count"], 4)  # 真实上游调用数（含同目标重试）
        self.assertEqual(s["retry_count"], 1)     # c2 的 5xx 同目标重试
        self.assertEqual(s["fallback_count"], 2)  # c1→c2、c2→c3
        self.assertEqual(s["outcome"], "ok")
        # C1 纪律：上游错误体原文不入摘要（固定码）
        blob = str(s).lower()
        self.assertNotIn("boom", blob)
        self.assertNotIn("conn refused", blob)


if __name__ == "__main__":
    unittest.main()
