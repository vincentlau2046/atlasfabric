# 块4 T4 RED：转发与回退——IF pool_forward.py 动作表移植（假时钟全分支）。
#   spec §6.2 固定动作表 + §6.3 预算（首试占槽、同目标重试不占、≤2×max_attempts、
#   deadline 全局硬上限）+ CooldownStore（401/403 冷却 60s、404 隔离 1800s、
#   半开单飞）+ pool_summary v1（N7：固定码、无上游原文）。
#   块7 O1 S3（#92 §2.1.2）：双指纹（endpoint_fingerprint 端点级冷却键 +
#   target_fingerprint 目标级隔离键）——404 仅隔离目标不连坐 provider；
#   401/403 冷却端点键；连续瞬态失败阶梯短熔断 15→30→60s（半开单飞恢复、
#   成功清零）。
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


def _ac(cid, fingerprint=None, target=None):
    """双指纹候选（S3）：endpoint_fingerprint 端点键 + target_fingerprint
    「<endpoint_fp>/<物理模型>」目标键。"""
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


def _conn_fail():
    """连接失败形态（phase=connect 类——S3 熔断 streak 计数输入）。"""
    return _res(status=None, error="conn", phase="connect")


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
        # S3：401/403 冷却键 = endpoint_fingerprint（端点级，60s 语义保持）
        self.assertTrue(cd.is_cooling("cloud:c1", now=self.clock.mono()))
        self.assertFalse(cd.is_cooling("cloud:c1/m", now=self.clock.mono()))
        self.assertFalse(cd.is_cooling("cloud:c2", now=self.clock.mono()))

    def test_404_quarantines_target_not_endpoint(self):
        """S3 RED（#92 §2.1.2）：404 仅隔离 target_fingerprint
        （<endpoint_fp>/<物理模型>，1800s）——单失效模型不再连坐封全端点。"""
        acs = [_ac("c1"), _ac("c2")]
        cd = pools.CooldownStore()
        tr = self.make_transport([_res(status=404)])
        out = pools.run_attempts(_pool_body(), acs, tr, cooldowns=cd,
                                 monotonic=self.clock.mono, sleep=self.clock.sleep)
        self.assertFalse(out.ok)
        self.assertFalse(out.committed)
        self.assertEqual(out.status, 404)
        self.assertEqual(len(out.attempts), 1)  # 终止，不回退
        # 目标键隔离 1800s；端点键不冷却（同端点其余模型可达）
        self.assertTrue(cd.is_cooling("cloud:c1/m", now=self.clock.t + 1700))
        self.assertFalse(cd.is_cooling("cloud:c1/m", now=self.clock.t + 1900))
        self.assertFalse(cd.is_cooling("cloud:c1", now=self.clock.t + 1700))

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
        acs = [pools.AttemptCandidate(c, f"cloud:{c['id']}",
                                      f"cloud:{c['id']}/m") for c in cands]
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


class BreakerLadderTest(ForwardBase):
    """S3 阶梯短熔断（#92 §2.1.2）：同一 endpoint_fingerprint 连续 2 次连接
    失败（phase=connect 类）或连续 3 次 502/503/504 → 短冷却 15→30→60s
    （封顶 60s，窗口内递进）；到期走既有 claim_probe 半开单飞验证恢复，
    成功请求清零计数。只影响新尝试准入，不影响已提交流。"""

    def _req_ok_via_c2(self, script):
        """一次请求：c1 按 script 失败、c2 成功（异端点指纹）。
        末次 outcome 的 cooldown_events 存 self._last_events 供断言。"""
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([*script, _res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(), acs, tr, cooldowns=self.cd,
                                 monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        self._last_events = out.cooldown_events
        return out, tr

    def setUp(self):
        super().setUp()
        self.cd = pools.CooldownStore()

    def test_two_connect_failures_trip_15s_breaker(self):
        self._req_ok_via_c2([_conn_fail()])
        self.assertFalse(self.cd.is_cooling("cloud:c1", now=self.clock.t))
        self._req_ok_via_c2([_conn_fail()])
        # 连续 2 次 → 触发 15s 短冷却（端点键）
        self.assertTrue(self.cd.is_cooling("cloud:c1", now=self.clock.t + 14))
        self.assertFalse(self.cd.is_cooling("cloud:c1", now=self.clock.t + 16))

    def test_non_connect_failure_does_not_count(self):
        # phase 非 connect 的 status=None（如读超时 phase=read）不计熔断 streak
        for _ in range(3):
            self._req_ok_via_c2([_res(status=None, error="read timeout",
                                      phase="read")])
        self.assertFalse(self.cd.is_cooling("cloud:c1", now=self.clock.t))

    def test_three_5xx_trip_breaker(self):
        # 请求 1：502 同目标重试一次再 502（streak=2）→ 切 c2
        self._req_ok_via_c2([_res(status=502), _res(status=502)])
        self.assertFalse(self.cd.is_cooling("cloud:c1", now=self.clock.t))
        # 请求 2：第 3 次 502 → 触发 15s
        self._req_ok_via_c2([_res(status=503)])
        self.assertTrue(self.cd.is_cooling("cloud:c1", now=self.clock.t + 14))
        self.assertFalse(self.cd.is_cooling("cloud:c1", now=self.clock.t + 16))

    def test_5xx_streak_counts_only_502_503_504(self):
        # 500 不计入（设计钉 502/503/504）；连接失败与 5xx 各自独立计
        self._req_ok_via_c2([_conn_fail()])
        self._req_ok_via_c2([_res(status=500)])
        self.assertFalse(self.cd.is_cooling("cloud:c1", now=self.clock.t))

    def test_success_resets_streaks(self):
        self._req_ok_via_c2([_conn_fail()])
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([_res(ok=True, status=200)])
        pools.run_attempts(_pool_body(), acs, tr, cooldowns=self.cd,
                           monotonic=self.clock.mono, sleep=self.clock.sleep)
        # 成功清零：下一次单独失败不触发
        self._req_ok_via_c2([_conn_fail()])
        self.assertFalse(self.cd.is_cooling("cloud:c1", now=self.clock.t))

    def test_ladder_escalates_15_30_60_and_caps(self):
        ttls = []
        for _ in range(4):
            self._req_ok_via_c2([_conn_fail()])
            self.clock.t += 61  # 越过探测失败重冷窗（≤60s），streak 保留 1
            self._req_ok_via_c2([_conn_fail()])   # 第 2 次 → 触发本级
            evs = [e for e in self._last_events
                   if e["code"] == "pool_breaker_open"]
            ttls.append(evs[-1]["ttl_s"] if evs else None)
            self.clock.t += 61  # 越过本级冷却
        self.assertEqual(ttls, [15.0, 30.0, 60.0, 60.0])  # 封顶 60s

    def test_breaker_open_event_shape(self):
        out, _ = self._req_ok_via_c2([_conn_fail()])
        self.assertEqual(out.cooldown_events, ())
        out, _ = self._req_ok_via_c2([_conn_fail()])
        self.assertEqual(len(out.cooldown_events), 1)
        ev = out.cooldown_events[0]
        self.assertEqual(ev["code"], "pool_breaker_open")
        self.assertEqual(ev["fingerprint"], "cloud:c1")
        self.assertEqual(ev["kind"], "connect")
        self.assertEqual(ev["level"], 1)
        self.assertEqual(ev["ttl_s"], 15.0)

    def test_breaker_admission_blocks_same_endpoint_new_attempts(self):
        self._req_ok_via_c2([_res(status=None, error="conn", phase="connect")])
        self._req_ok_via_c2([_res(status=None, error="conn", phase="connect")])
        # 触发后：同端点键的新尝试准入被拒（cooldown_admission 不占槽位），
        # 异端点候选照常服务
        c1a = _ac("c1a", fingerprint="cloud:c1", target="cloud:c1/ma")
        c1b = _ac("c1b", fingerprint="cloud:c1", target="cloud:c1/mb")
        acs = [c1a, c1b, _ac("c2")]
        tr = self.make_transport([_res(ok=True, status=200)])
        n_before = len(self.events)
        out = pools.run_attempts(_pool_body(max_attempts=3), acs, tr,
                                 cooldowns=self.cd, monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        self.assertTrue(out.ok)
        self.assertEqual([e[0] for e in self.events[n_before:]], ["c2"])
        skipped = [r for r in out.attempts if r.error == "cooldown_admission"]
        self.assertEqual([r.candidate_id for r in skipped], ["c1a", "c1b"])

    def test_half_open_probe_failure_recools_at_ladder_level(self):
        self._req_ok_via_c2([_conn_fail()])
        self._req_ok_via_c2([_conn_fail()])
        t_trip = self.clock.t
        self.assertTrue(self.cd.is_cooling("cloud:c1", now=t_trip + 14))
        # 过期 → 半开单飞探测 → 探测失败按当前阶梯级（15s）重冷，非全量 60s
        self.assertTrue(self.cd.claim_probe("cloud:c1", now=t_trip + 16))
        self.cd.finish_probe("cloud:c1", ok=False, now=t_trip + 16)
        self.assertTrue(self.cd.is_cooling("cloud:c1", now=t_trip + 29))
        self.assertFalse(self.cd.is_cooling("cloud:c1", now=t_trip + 32))

    def test_probe_success_recovers_and_resets_ladder(self):
        self._req_ok_via_c2([_conn_fail()])
        out, _ = self._req_ok_via_c2([_conn_fail()])
        t_trip = self.clock.t
        self.clock.t = t_trip + 16  # 过期
        acs = [_ac("c1"), _ac("c2")]
        tr = self.make_transport([_res(ok=True, status=200)])
        out = pools.run_attempts(_pool_body(), acs, tr, cooldowns=self.cd,
                                 monotonic=self.clock.mono,
                                 sleep=self.clock.sleep)
        recovered = [e for e in out.cooldown_events
                     if e["code"] == "pool_breaker_recovered"]
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["fingerprint"], "cloud:c1")
        # 阶梯清零：再次触发从 15s 起步（中间快进越过探测失败重冷窗）
        self._req_ok_via_c2([_conn_fail()])
        self.clock.t += 61
        self._req_ok_via_c2([_conn_fail()])
        evs = [e for e in self._last_events
               if e["code"] == "pool_breaker_open"]
        self.assertEqual(evs[-1]["ttl_s"], 15.0)
        self.assertEqual(evs[-1]["level"], 1)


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
        # 首请求尚未结束，第二个请求也须放行，否则仍处于半开单飞。
        self.assertTrue(cd.claim_probe("fp", now=1121.0))

    def test_late_success_preserves_new_cooldown(self):
        cd = pools.CooldownStore()
        self.assertTrue(cd.claim_probe("fp", now=0))
        cd.add("fp", now=1)
        cd.finish_probe("fp", ok=True, now=2)
        self.assertFalse(cd.claim_probe("fp", now=3))

    def test_quarantine_long_ttl(self):
        cd = pools.CooldownStore()
        cd.quarantine("fp", now=1000.0)
        self.assertTrue(cd.is_cooling("fp", now=2000.0))
        self.assertFalse(cd.is_cooling("fp", now=2900.0))
        self.assertTrue(cd.claim_probe("fp", now=2900.0))
        cd.finish_probe("fp", ok=True, now=2901.0)
        self.assertTrue(cd.claim_probe("fp", now=2902.0))
        self.assertTrue(cd.claim_probe("fp", now=2902.0))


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
