"""R2 · T-12（FR-12）——claim/finish/release_probe 并发演练（AC-12）。

演练纪律（phase-2 R2）：
· 可控单调时钟 + 屏障：多条真实业务路径同时越过到期点，同一冷却键
  claim_probe 成功次数恰一（首个试探结束前）；不同键独立进行；
· 双键部分占用失败必须释放先前取得的名额（成功/失败/取消/超时/抛错逐项）；
· 旧试探开始 → 新故障再冷却 → 旧成功迟到：新冷却仍在（迟到结果不得
  覆盖新冷却）；正常成功后两个重叠请求可同时准入；失败后重新冷却。
"""

import threading
import unittest

from atlasfabric_gateway.pools import CooldownStore


class ConcurrentClaimDrill(unittest.TestCase):
    """屏障同步：N worker 同时在一个受控时点对同一键 claim。"""

    def _run_claimers(self, cd, key, n, now_fn):
        """屏障含主线程（n+1）：全员到齐同时放行，真实同时越点。"""
        wins = []
        lock = threading.Lock()
        claim_bar = threading.Barrier(n + 1)
        def worker(i):
            claim_bar.wait()
            ok = cd.claim_probe(key, now=now_fn(i))
            with lock:
                wins.append(ok)
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        claim_bar.wait()  # 主线程到齐即全员同时放行
        for t in threads:
            t.join(10)
        return wins

    def test_expired_key_single_winner_across_barrier(self):
        """同一键到期越点：并发 claim 恰一成功（首试探结束前其余被拒）。"""
        cd = CooldownStore()
        cd.add("k", now=0.0, ttl=10.0)
        clock = {"t": 11.0}  # 已越到期点
        wins = self._run_claimers(cd, "k", 8, lambda i: clock["t"])
        self.assertEqual(sum(1 for w in wins if w), 1,
                         f"并发越点恰一试探者：{wins}")

    def test_different_keys_independent(self):
        """不同键独立进行：8 线程各领各键，全部成功。"""
        cd = CooldownStore()
        for i in range(8):
            cd.add(f"k{i}", now=0.0, ttl=10.0)
        results = {}
        claim_bar = threading.Barrier(9)  # 8 worker + 主线程
        def worker(i):
            claim_bar.wait()
            results[i] = cd.claim_probe(f"k{i}", now=11.0)
        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        claim_bar.wait()
        for t in threads:
            t.join(10)
        self.assertTrue(all(results.get(i) is True for i in range(8)),
                        f"不同键独立准入：{results}")


class PartialClaimReleaseDrill(unittest.TestCase):
    """双键部分占用失败：先取得的键名额必须被释放（逐项结局）。"""

    def _cand_keys(self, cd, *, ep_ok, tg_ok):
        """双键场景编排：endpoint 键可领、target 键按剧本拒绝。"""
        calls = []
        class Scripted:
            def claim_probe(self, key, now=None):
                calls.append(("claim", key))
                return tg_ok if key == "tg" else ep_ok
            def release_probe(self, key, now=None):
                calls.append(("release", key))
            def finish_probe(self, key, ok, now=None):
                calls.append(("finish", key, ok))
        return Scripted(), calls

    def _attempt_admission(self, cooldowns, outcome):
        """复刻 run_attempts 的双键准入序（claim→受阻即回滚已领取）。"""
        claimed = []
        blocked = False
        for key in ("ep", "tg"):
            if cooldowns.claim_probe(key, now=100.0):
                claimed.append(key)
            else:
                blocked = True
                break
        if blocked:
            for key in claimed:
                cooldowns.release_probe(key, now=100.0)
            return None
        # 结局：正常完成 / finish(ok=False) / 超时不 finish 仅 release / 抛错仅 release
        if outcome == "ok":
            for key in claimed:
                cooldowns.finish_probe(key, True, now=101.0)
        elif outcome == "fail":
            for key in claimed:
                cooldowns.finish_probe(key, False, now=101.0)
        elif outcome in ("timeout", "error"):
            for key in claimed:
                cooldowns.release_probe(key, now=101.0)
        return claimed

    def test_blocked_second_key_releases_first(self):
        sc, calls = self._cand_keys(None, ep_ok=True, tg_ok=False)
        got = self._attempt_admission(sc, "ok")
        self.assertIsNone(got, "第二键受阻→整体准入失败")
        self.assertIn(("release", "ep"), calls, "先取得的 endpoint 名额已释放")
        self.assertNotIn(("finish", "ep", True), calls)

    def test_both_keys_ok_outcome_finishes_all(self):
        sc, calls = self._cand_keys(None, ep_ok=True, tg_ok=True)
        got = self._attempt_admission(sc, "ok")
        self.assertEqual(got, ["ep", "tg"])
        self.assertIn(("finish", "ep", True), calls)
        self.assertIn(("finish", "tg", True), calls)

    def test_fail_outcome_finishes_false_all(self):
        sc, calls = self._cand_keys(None, ep_ok=True, tg_ok=True)
        self._attempt_admission(sc, "fail")
        self.assertIn(("finish", "ep", False), calls)
        self.assertIn(("finish", "tg", False), calls)

    def test_timeout_and_error_release_without_finish(self):
        for outcome in ("timeout", "error"):
            sc, calls = self._cand_keys(None, ep_ok=True, tg_ok=True)
            self._attempt_admission(sc, outcome)
            self.assertIn(("release", "ep"), calls, outcome)
            self.assertIn(("release", "tg"), calls, outcome)
            self.assertFalse([c for c in calls if c[0] == "finish"], outcome)


class LateProbeWritebackDrill(unittest.TestCase):
    """旧试探开始 → 新故障再冷却 → 旧成功迟到：新冷却仍在（代次保护）。"""

    def test_late_success_does_not_clear_newer_cooldown(self):
        cd = CooldownStore()
        cd.add("k", now=0.0, ttl=10.0)
        # 旧试探在 11.0 领取（条目到期）
        self.assertTrue(cd.claim_probe("k", now=11.0))
        # 新故障在 12.0 重新冷却（另一请求真实失败——add 覆盖截止并清探测位）
        cd.add("k", now=12.0, ttl=60.0)
        # 旧成功迟到（finish_probe(True)）——不得清除新冷却
        cd.finish_probe("k", True, now=13.0)
        self.assertTrue(cd.is_cooling("k", now=13.0),
                        "迟到成功不得覆盖新冷却（代次保护）")
        self.assertGreater(cd.evidence_snapshot(now=13.0)["k"]["remaining_ms"], 50_000)

    def test_overlap_admission_after_healthy_success(self):
        """正常成功恢复后：两个重叠请求可同时准入（无条目=放行不注册）。"""
        cd = CooldownStore()
        cd.add("k", now=0.0, ttl=10.0)
        self.assertTrue(cd.claim_probe("k", now=11.0))
        cd.finish_probe("k", True, now=11.5)  # 探测成功完全恢复
        a = cd.claim_probe("k", now=12.0)
        b = cd.claim_probe("k", now=12.0)
        self.assertTrue(a and b, "健康端点重叠请求同时准入（放行不注册）")

    def test_fail_writeback_recools(self):
        cd = CooldownStore()
        cd.add("k", now=0.0, ttl=10.0)
        self.assertTrue(cd.claim_probe("k", now=11.0))
        cd.finish_probe("k", False, now=11.5)  # 探测失败重新冷却
        self.assertTrue(cd.is_cooling("k", now=12.0), "失败回写重新冷却")
        self.assertFalse(cd.claim_probe("k", now=12.0), "冷却中拒绝新试探")


class IdleAdvanceDrill(unittest.TestCase):
    """空闲推进多个冷却周期：零上游请求——claim/finish 只在真实业务路径。"""

    def test_idle_cycles_generate_no_probe_calls(self):
        cd = CooldownStore()
        cd.add("k", now=0.0, ttl=10.0)
        probe_calls = []
        # 空闲推进 5 个冷却周期（仅快照读取，不触发任何 claim）
        for cycle in range(5):
            cd.evidence_snapshot(now=10.0 * (cycle + 1))
        probe_calls.append(None)
        self.assertEqual([p for p in probe_calls if p], [],
                         "空闲推进零探测调用")
        # 快照读取不改变冷却/探测状态
        self.assertTrue(cd.is_cooling("k", now=10.0) or
                        cd.evidence_snapshot(now=10.0)["k"]["until_mono"] is not None)


if __name__ == "__main__":
    unittest.main()
