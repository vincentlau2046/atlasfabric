"""R1 · T-10（FR-10）——CooldownStore 证据快照与统一健康投影（只读面）。

纪律（phase-2 R1 设计）：
· 复用现有运行时状态，不引入第二份决定准入的状态表——证据字段由既有
  note_success/note_failure 写入点顺带记账（零新写口）；
· 内部单调钟计算，快照同时给出墙钟 observed_at 与剩余毫秒 remaining_ms；
· 同一观察时间、同一配置代次取快照（快照函数一次性派生）；
· 投影零副作用（反复读取不改写任何状态）。
"""

import json
import threading
import unittest

from atlasfabric_gateway import pool_health
from atlasfabric_gateway.pools import CooldownStore


def store(**kw):
    """wall 时钟注入（确定性）：默认恒 1_000_000。"""
    kw.setdefault("wall", lambda: 1_000_000)
    return CooldownStore(**kw)


class CooldownEvidenceTest(unittest.TestCase):
    def test_note_success_records_evidence(self):
        cd = store()
        cd.note_failure("ep-1", "connect", now=100.0)
        cd.note_success("ep-1", now=200.0)
        snap = cd.evidence_snapshot(now=250.0)
        ev = snap["ep-1"]
        self.assertEqual(ev["last_success_at"], 1_000_000)
        self.assertEqual(ev["last_success_mono"], 200.0)
        self.assertEqual(ev["last_failure_kind"], "connect")
        self.assertIsNone(ev["until_mono"], "成功清零冷却——无生效阻断")

    def test_note_failure_records_kind_and_cooldown_deadline(self):
        cd = store()
        cd.note_failure("ep-2", "http5xx", now=100.0)  # streak 1（未达阈值）
        cd.add("ep-2", now=100.0, ttl=60.0)            # 显式冷却（如 401/403）
        snap = cd.evidence_snapshot(now=110.0)
        ev = snap["ep-2"]
        self.assertEqual(ev["last_failure_kind"], "http5xx")
        self.assertEqual(ev["last_failure_mono"], 100.0)
        self.assertEqual(ev["until_mono"], 160.0)
        self.assertEqual(ev["remaining_ms"], 50_000)

    def test_probe_in_flight_reflected(self):
        cd = store()
        cd.add("ep-3", now=0.0, ttl=10.0)
        cd.claim_probe("ep-3", now=11.0)  # 到期领取半开探测
        snap = cd.evidence_snapshot(now=11.5)
        self.assertTrue(snap["ep-3"]["probe_in_flight"])

    def test_snapshot_is_read_only_and_repeatable(self):
        cd = store()
        cd.add("ep-4", now=0.0, ttl=30.0)
        a = cd.evidence_snapshot(now=5.0)
        b = cd.evidence_snapshot(now=5.0)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))
        # 快照不改写状态（后续读取冷却依旧）
        self.assertTrue(cd.is_cooling("ep-4", now=5.0))
        self.assertEqual(cd.evidence_snapshot(now=5.0), a)

    def test_evidence_snapshot_thread_safe_under_concurrent_writes(self):
        cd = store()
        stop = threading.Event()
        def churn():
            i = 0
            while not stop.is_set():
                cd.note_failure(f"ep-x{i % 3}", "connect", now=float(i))
                i += 1
        t = threading.Thread(target=churn, daemon=True)
        t.start()
        try:
            for _ in range(50):
                cd.evidence_snapshot(now=1.0)
        finally:
            stop.set()
            t.join(5)


class HealthProjectionTest(unittest.TestCase):
    """状态优先级表（phase-2 R1）：已停用 > 冷却 > 可试探 > 异常 > 健康 > 未知。"""

    def _cand(self, cid, *, kind="cloud", provider="prov", model_id="m"):
        return {"id": cid, "kind": kind, "enabled": True,
                "provider": provider, "model_id": model_id,
                "priority": 1, "location": "cloud",
                "fingerprint": f"fp-{cid}", "target_fingerprint": f"tg-{cid}"}

    def _derive(self, cd, cand, *, now=100.0, wall=5_000_000):
        return pool_health.derive_candidate_health(
            cand, cd.evidence_snapshot(now=now), now=now, wall=wall)

    def test_disabled_state_wins(self):
        cd = store()
        cand = self._cand("c1")
        cand["enabled"] = False
        cd.add("fp-c1", now=0.0, ttl=60.0)
        h = self._derive(cd, cand)
        self.assertEqual(h["state"], "disabled")
        self.assertEqual(h["reason_code"], "candidate_disabled")

    def test_cooling_with_remaining_and_scope(self):
        cd = store()
        cd.add("fp-c1", now=0.0, ttl=60.0)  # 端点键冷却
        h = self._derive(cd, self._cand("c1"), now=10.0, wall=5_000_000)
        self.assertEqual(h["state"], "cooling")
        self.assertEqual(h["scope"], "endpoint")
        self.assertEqual(h["remaining_ms"], 50_000)
        self.assertEqual(h["observed_at"], 5_000_000)

    def test_quarantine_scope_is_target(self):
        cd = store()
        cd.quarantine("tg-c1", now=0.0)  # 404 目标键
        h = self._derive(cd, self._cand("c1"), now=10.0)
        self.assertEqual(h["state"], "cooling")
        self.assertEqual(h["scope"], "target")

    def test_probe_eligible_after_cooldown_expiry(self):
        cd = store()
        cd.add("fp-c1", now=0.0, ttl=10.0)
        h = self._derive(cd, self._cand("c1"), now=20.0)  # 已到期
        self.assertEqual(h["state"], "probe_eligible")
        self.assertEqual(h["remaining_ms"], 0)

    def test_probe_in_flight_state(self):
        cd = store()
        cd.add("fp-c1", now=0.0, ttl=10.0)
        cd.claim_probe("fp-c1", now=20.0)
        h = self._derive(cd, self._cand("c1"), now=20.5)
        self.assertEqual(h["state"], "probe_eligible")
        self.assertTrue(h["probe_in_flight"])

    def test_unhealthy_recent_failure_without_cooldown(self):
        cd = store(wall=lambda: 6_000_000)
        cd.note_failure("fp-c1", "connect", now=90.0)  # streak 未达阈值，无冷却
        h = self._derive(cd, self._cand("c1"), now=100.0)
        self.assertEqual(h["state"], "unhealthy")
        self.assertEqual(h["reason_code"], "recent_failure")
        self.assertEqual(h["last_success_at"], None)

    def test_healthy_recent_success_no_newer_failure(self):
        wall = {"t": 5_000_000}
        cd = store(wall=lambda: wall["t"])
        cd.note_failure("fp-c1", "connect", now=50.0)
        wall["t"] = 6_000_000  # 成功发生在更晚墙钟
        cd.note_success("fp-c1", now=90.0)
        h = self._derive(cd, self._cand("c1"), now=100.0)
        self.assertEqual(h["state"], "healthy")
        self.assertEqual(h["last_success_at"], 6_000_000)

    def test_unknown_when_no_evidence(self):
        cd = store()
        h = self._derive(cd, self._cand("c1"))
        self.assertEqual(h["state"], "unknown")

    def test_multi_key_cooldown_all_must_clear(self):
        cd = store()
        cd.add("fp-c1", now=0.0, ttl=60.0)   # 端点键到 60
        cd.quarantine("tg-c1", now=0.0)      # 目标键到 1800
        h = self._derive(cd, self._cand("c1"), now=70.0)
        self.assertEqual(h["state"], "cooling", "多重冷却以全部解除为可试探前提")
        self.assertEqual(h["scope"], "target", "剩余更长的键决定 scope 展示")
        self.assertGreater(h["remaining_ms"], 1_700_000)


if __name__ == "__main__":
    unittest.main()

    def test_account_scope_evidence_attached_without_state_change(self):
        """AC-10 隔离域：同服务商两账号，单账号 429 冷却——候选状态不变
        （准入仍由 select_pool/端点冷却决定），账号面仅作证据附注。"""
        cd = store()
        cd.note_success("fp-c1", now=90.0)
        h = pool_health.derive_candidate_health(
            self._cand("c1"), cd.evidence_snapshot(now=100.0),
            now=100.0, wall=6_000_000, accounts={"total": 2, "cooled": 1})
        self.assertEqual(h["state"], "healthy", "账号冷却不改写候选状态")
        self.assertEqual(h["evidence"]["accounts"], {"total": 2, "cooled": 1})
        # 双账号全冷：仍不改状态（账号选择发生在请求层，准入语义不动）
        h2 = pool_health.derive_candidate_health(
            self._cand("c1"), cd.evidence_snapshot(now=100.0),
            now=100.0, wall=6_000_000, accounts={"total": 2, "cooled": 2})
        self.assertEqual(h2["state"], "healthy")
        self.assertEqual(h2["evidence"]["accounts"]["cooled"], 2)
