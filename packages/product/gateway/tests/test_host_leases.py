# 本地推理 P1（0.1.70）RED-1：宿主资源锁与租约账本（plan §3 P1「宿主资源事务」
# + acceptance K04）。共享决定锁=同用户各根共用 ownership.lock（持久文件 flock，
# 复用 upgrade_verify.py 语义：内核代持、进程死自动释放、永不开锁文件本身）；
# 租约账本按资源键区分设备（Linux GPU UUID / Mac 统一内存单一资源域）。
# 三定形点（台账 Ruling）：锁忙退避上限 10s / 单一决定锁+按键账本（不设每设备
# 锁文件）/ 预留 TTL 300s——均以本文件断言定形，state_dir 可注入（测试隔离）。
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from atlasfabric_gateway import device_contract, host_leases, reclaim_txn


class _RC:
    """subprocess.CompletedProcess 语义桩（rc/stdout/stderr）。"""

    def __init__(self, rc, stdout, stderr):
        self.returncode = rc
        self.stdout = stdout
        self.stderr = stderr


def _state(tmp: str) -> str:
    import os
    return os.path.join(tmp, "state", "resource-locks")


class _TmpDirTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="af-p1-red-")

    def tearDown(self):
        import shutil
        shutil.rmtree(self._tmp, ignore_errors=True)


class DecisionLockShapeTest(_TmpDirTestCase):
    """K04 基础形：锁文件/目录权限、稳定 inode、跨根共用同一锁域。"""

    def test_lock_file_and_dir_permissions(self):
        s = _state(self._tmp)
        fd = host_leases.acquire_decision_lock(s, timeout_s=0.2)
        try:
            import os
            self.assertEqual(stat.S_IMODE(os.stat(s).st_mode), 0o700)
            lock_file = Path(s) / "ownership.lock"
            self.assertEqual(stat.S_IMODE(lock_file.stat().st_mode), 0o600)
        finally:
            host_leases.release_decision_lock(fd)

    def test_lock_inode_stable_across_acquire_cycles(self):
        s = _state(self._tmp)
        fd1 = host_leases.acquire_decision_lock(s, timeout_s=0.2)
        ino1 = os.fstat(fd1).st_ino
        host_leases.release_decision_lock(fd1)
        fd2 = host_leases.acquire_decision_lock(s, timeout_s=0.2)
        ino2 = os.fstat(fd2).st_ino
        host_leases.release_decision_lock(fd2)
        self.assertEqual(ino1, ino2)  # 持久锁文件语义：绝不 unlink 重建

    def test_two_roots_share_same_lock_domain(self):
        """同用户各根（不同 root、同一共享 state 域）互斥——K04 同根串行点。"""
        s = _state(self._tmp)
        fd_a = host_leases.acquire_decision_lock(s, timeout_s=0.2)
        try:
            with self.assertRaises(host_leases.OwnershipBusy):
                host_leases.acquire_decision_lock(s, timeout_s=0.1)
        finally:
            host_leases.release_decision_lock(fd_a)

    def test_busy_after_backoff_cap_not_deadlock(self):
        """定形点①：锁忙退避上限——超限返回忙而非死等。"""
        s = _state(self._tmp)
        fd = host_leases.acquire_decision_lock(s, timeout_s=0.2)
        try:
            t0 = time.monotonic()
            with self.assertRaises(host_leases.OwnershipBusy):
                host_leases.acquire_decision_lock(s, timeout_s=0.15,
                                                  poll_s=0.02)
            self.assertLess(time.monotonic() - t0, 2.0)
        finally:
            host_leases.release_decision_lock(fd)

    def test_backoff_bounded_by_deadline_simulated_clock(self):
        """③模拟时钟证明：休眠受剩余窗口约束、重试前查截止、到点后不再
        尝试获锁（总休眠恰等于窗口，无过冲）。"""
        s = _state(self._tmp)
        holder_fd = host_leases.acquire_decision_lock(s, timeout_s=0.2)
        try:
            t = {"now": 100.0}
            sleeps = []

            def clock():
                return t["now"]

            def sleep_fn(d):
                sleeps.append(d)
                t["now"] += d

            with self.assertRaises(host_leases.OwnershipBusy):
                host_leases.acquire_decision_lock(s, timeout_s=5.0,
                                                  poll_s=1.0,
                                                  clock=clock,
                                                  sleep_fn=sleep_fn)
            self.assertEqual(t["now"], 105.0)  # 到点即止，无过冲
            self.assertLessEqual(sum(sleeps), 5.0)
            for d in sleeps:
                self.assertLessEqual(d, 1.0)  # 每段休眠 ≤ poll 且 ≤ 剩余
        finally:
            host_leases.release_decision_lock(holder_fd)


def _hold_lock_in_subprocess(state_dir: str, signal_self: bool):
    """独立进程持锁：signal_self=True 时 SIGKILL 自身（K04 内核释放判据）。"""
    here = str(Path(__file__).resolve().parent.parent)
    code = (
        "import os,signal,sys,time;"
        f"sys.path.insert(0, {here!r});"
        "from atlasfabric_gateway import host_leases;"
        f"fd=host_leases.acquire_decision_lock({state_dir!r}, timeout_s=2.0);"
        "print('held', flush=True);"
        + ("os.kill(os.getpid(), signal.SIGKILL);" if signal_self
           else "time.sleep(30);")
    )
    return subprocess.Popen([sys.executable, "-c", code],
                            stdout=subprocess.PIPE, text=True)


class SigkillRecoveryTest(_TmpDirTestCase):
    """K04：持锁进程 SIGKILL 后内核释放 flock，另一根可进入核验阶段。"""

    def test_sigkilled_holder_releases_lock_to_next_root(self):
        s = _state(self._tmp)
        proc = _hold_lock_in_subprocess(s, signal_self=True)
        try:
            self.assertIsNotNone(proc.stdout)
            self.assertEqual(proc.stdout.readline().strip(), "held")
            proc.wait(timeout=10)
            # 子进程已死：flock 由内核释放 → 立即可取（不耗尽退避上限）
            fd = host_leases.acquire_decision_lock(s, timeout_s=2.0)
            host_leases.release_decision_lock(fd)
        finally:
            if proc.poll() is None:
                proc.kill()


class LeaseLedgerTest(_TmpDirTestCase):
    """租约账本：按资源键区分；预留→提交；TTL 过期；三态占用判定
    （存活阻止回收/已退出可回收/未知拒绝分配——K04 三模拟）。"""

    def setUp(self):
        super().setUp()
        self.s = _state(self._tmp)
        self.now = 1_000_000.0

    def _reserve_a(self, key="gpu-UUID-A"):
        return host_leases.reserve(
            self.s, root="/tmp/af-root-a", resource_key=key,
            instance_id="af-local-1", port=18901, generation=1,
            clock=lambda: self.now, ttl_s=300.0)

    def test_reserve_then_lookup_shape(self):
        rec = self._reserve_a()
        self.assertEqual(rec["state"], "reserved")
        self.assertEqual(rec["resource_key"], "gpu-UUID-A")
        self.assertEqual(rec["root"], "/tmp/af-root-a")
        self.assertEqual(rec["instance_id"], "af-local-1")
        self.assertEqual(rec["generation"], 1)
        self.assertEqual(rec["expires_at"], self.now + 300.0)
        self.assertEqual(host_leases.lookup(self.s, "gpu-UUID-A"), rec)

    def test_second_root_reserve_conflicts_and_writes_nothing(self):
        """K03 交错判据（账本面）：A 预留有效期内 B 预留同资源 → 冲突且
        B 零写账（账本仍只见 A 的行——「B 零写账、零信号」）。"""
        self._reserve_a()
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.reserve(
                self.s, root="/tmp/af-root-b", resource_key="gpu-UUID-A",
                instance_id="af-local-2", port=18902, generation=1,
                clock=lambda: self.now + 1, ttl_s=300.0)
        self.assertEqual(
            host_leases.lookup(self.s, "gpu-UUID-A")["root"],
            "/tmp/af-root-a")

    def test_expired_reservation_is_not_free_evidence(self):
        """定形点③修正（复核票 8172936500）：TTL 过期≠资源空闲——B 根在
        过期预留上 reserve → 只读拒绝（冲突+待核验理由），**原账字节不变、
        行不转态**（转态权仅限同一预留身份迟到提交或专门核验路径；
        K03/M03：拒绝方零写账零信号）。"""
        import json as _json
        self._reserve_a()
        path = Path(self.s) / "leases.json"
        before = path.read_bytes()
        with self.assertRaises(host_leases.LeaseConflict) as ctx:
            host_leases.reserve(
                self.s, root="/tmp/af-root-b", resource_key="gpu-UUID-A",
                instance_id="af-local-2", port=18902, generation=1,
                clock=lambda: self.now + 301.0, ttl_s=300.0)
        self.assertIn("待核验", str(ctx.exception))
        self.assertEqual(path.read_bytes(), before)  # B 零写账
        self.assertEqual(
            host_leases.lookup(self.s, "gpu-UUID-A")["state"], "reserved")

    def test_cross_root_boundary_reserve_rejects_readonly(self):
        """复核票追补负例：now == expires_at 跨根 reserve——只读拒绝、
        原账字节不变；与 A 自身迟到提交（转 pending_verify）相区分。"""
        self._reserve_a()
        path = Path(self.s) / "leases.json"
        before = path.read_bytes()
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.reserve(
                self.s, root="/tmp/af-root-b", resource_key="gpu-UUID-A",
                instance_id="af-local-2", port=18902, generation=1,
                clock=lambda: self.now + 300.0, ttl_s=300.0)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(
            host_leases.lookup(self.s, "gpu-UUID-A")["state"], "reserved")
        # 对照：同一预留身份（A）在边界的迟到提交才转 pending_verify
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.commit(
                self.s, resource_key="gpu-UUID-A", root="/tmp/af-root-a",
                instance_id="af-local-1", generation=1,
                holder=self._VALID_HOLDER, clock=lambda: self.now + 300.0)
        self.assertEqual(
            host_leases.lookup(self.s, "gpu-UUID-A")["state"],
            "pending_verify")

    def test_commit_promotes_reservation_to_lease(self):
        self._reserve_a()
        rec = host_leases.commit(
            self.s, resource_key="gpu-UUID-A", root="/tmp/af-root-a",
            instance_id="af-local-1", generation=1,
            holder={"pid": 4242, "start_time": 999.0},
            clock=lambda: self.now + 2)
        self.assertEqual(rec["state"], "lease")
        self.assertEqual(rec["holder"], {"pid": 4242, "start_time": 999.0})

    def test_decide_adoption_three_states(self):
        """K04 三模拟：存活→busy；已退出→reclaimable；未知→拒绝分配。"""
        holder = {"pid": 111, "start_time": 10.0}
        seen = [
            host_leases.decide_adoption(
                self.s, "gpu-UUID-A", holder=holder, now=self.now,
                liveness=lambda h: v)["decision"]
            for v in ("alive", "exited", "unknown")]
        self.assertEqual(seen, ["busy", "reclaimable", "unknown"])
        # 证据面：判定携带资源键与观察时点（回执/账本可追溯）
        rec = host_leases.decide_adoption(
            self.s, "gpu-UUID-A", holder=holder, now=self.now,
            liveness=lambda h: "alive")
        self.assertEqual(rec["resource_key"], "gpu-UUID-A")
        self.assertEqual(rec["observed_at"], self.now)

    # ── 复核票②（8173216759）：键缺失 vs null 行、共用期限校验、持锁采样 ──

    def _write_raw(self, raw: str):
        path = Path(self.s) / "leases.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(raw, encoding="utf-8")
        return path

    def test_null_row_rejects_that_key_readonly(self):
        """①JSON null 行≠键缺失：该键受控拒绝、原账字节不变；他键不受累。"""
        path = self._write_raw(json.dumps({"gpu-UUID-A": None}))
        raw = path.read_bytes()
        with self.assertRaises(host_leases.LeaseConflict):
            self._reserve_a()
        self.assertEqual(path.read_bytes(), raw)
        self.assertIsNone(host_leases.lookup(self.s, "gpu-UUID-A"))

    def test_reserved_row_illegal_expiry_rejects(self):
        """①共用期限校验：缺失/null/布尔/非有限/负数 expires_at → 行非法
        该键拒绝分配（原账不变）。"""
        for bad in ("null", "true", "Infinity", "NaN", "-5"):
            row = json.dumps({"gpu-UUID-A": {"state": "reserved", "root":
                              "/tmp/af-root-a", "instance_id": "af-local-1",
                              "expires_at": json.loads(bad)}})
            path = self._write_raw(row)
            raw = path.read_bytes()
            with self.assertRaises(host_leases.LeaseConflict,
                                   msg=f"expires_at={bad} 应拒绝"):
                host_leases.reserve(
                    self.s, root="/tmp/af-root-b", resource_key="gpu-UUID-A",
                    instance_id="af-local-2", port=18902, generation=1,
                    clock=lambda: self.now + 1, ttl_s=300.0)
            self.assertEqual(path.read_bytes(), raw)

    def test_commit_samples_clock_inside_lock_299_301(self):
        """②299s 请求→301s 获锁：晋升判定以**持锁内采样**为准——入锁前未
        过期不豁免，获锁时已过期 → 同身份迟到 pending_verify。"""
        seq = iter([self.now + 299.0,    # reserve 持锁采样（解耦后每操作一次）
                    self.now + 601.0])   # commit 持锁采样：获锁时已过期
        host_leases.reserve(
            self.s, root="/tmp/af-root-a", resource_key="gpu-UUID-A",
            instance_id="af-local-1", port=18901, generation=1,
            clock=lambda: next(seq), ttl_s=300.0)
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.commit(
                self.s, resource_key="gpu-UUID-A", root="/tmp/af-root-a",
                instance_id="af-local-1", generation=1,
                holder=self._VALID_HOLDER, clock=lambda: next(seq))
        self.assertEqual(
            host_leases.lookup(self.s, "gpu-UUID-A")["state"],
            "pending_verify")  # 若用入锁前 now（299<599）将错误晋升为租约

    def test_reserve_samples_clock_inside_lock(self):
        """②reserve 时点同纪律：expires_at 以持锁内采样为准。"""
        seq = iter([self.now + 100.0])  # 持锁采样（解耦后每操作一次）
        rec = host_leases.reserve(
            self.s, root="/tmp/af-root-a", resource_key="gpu-UUID-A",
            instance_id="af-local-1", port=18901, generation=1,
            clock=lambda: next(seq), ttl_s=300.0)
        self.assertEqual(rec["expires_at"], self.now + 100.0 + 300.0)

    # ── 复核票③（8173522135）：时钟域解耦与溢出受控 ──

    def test_entry_lock_backoff_uses_monotonic_domain(self):
        """①墙钟回拨不进锁退避：账本墙钟序列回拨 + 锁忙 → 单调域有界
        OwnershipBusy（若墙钟驱动退避，回拨使 remaining 恒正 → 永不终止）。"""
        from unittest import mock
        s = _state(self._tmp)
        holder_fd = host_leases.acquire_decision_lock(s, timeout_s=0.2)
        try:
            mono = {"v": 0.0}

            def fake_mono():
                mono["v"] += 1.0
                return mono["v"]

            wall = {"v": 1000.0}

            def rolling_wall():
                wall["v"] -= 100.0
                return wall["v"]

            with mock.patch("atlasfabric_gateway.host_leases.time.monotonic",
                            fake_mono):
                with self.assertRaises(host_leases.OwnershipBusy):
                    host_leases.reserve(
                        self.s, root="/tmp/af-root-b",
                        resource_key="gpu-UUID-A", instance_id="x",
                        port=1, generation=1, clock=rolling_wall)
            self.assertLessEqual(mono["v"], 12.0)  # 单调域到点即止
        finally:
            host_leases.release_decision_lock(holder_fd)

    def test_release_after_deadline_still_rejected(self):
        """①截止后释放不回滚判定（Mac 六票 8177504733 前身建议：注入时钟
        逐刻度精确断言，取代真实时钟 10.05s 裕量；生产上限不放宽）。同进程
        双 fd flock 互斥模拟他根持锁；持锁方在截止后（t≥10.5）才放锁——
        等待方到点即拒，绝不跨截止摘锁。"""
        import fcntl as _fcntl
        s = _state(self._tmp)
        holder_fd = host_leases.acquire_decision_lock(s, timeout_s=0.2)
        cur = [0.0]
        attempts = []
        released = [False]
        real_flock = _fcntl.flock

        def counting(fd, op):
            attempts.append(cur[0])
            return real_flock(fd, op)   # 真实竞争：持锁方在则失败

        def sleep_fn(d):
            cur[0] += d
            if cur[0] >= 10.5 and not released[0]:
                # 模拟「截止后才放锁」：若等待方仍在等则此刻放锁
                released[0] = True
                host_leases.release_decision_lock(holder_fd)

        try:
            with self.assertRaises(host_leases.OwnershipBusy):
                host_leases.acquire_decision_lock(
                    s, timeout_s=10.0, poll_s=1.0,
                    clock=lambda: cur[0], sleep_fn=sleep_fn)
            # 逐刻度精确：到点即止零过冲；截止后零尝试（t≥10 的 flock 零发生）
            self.assertEqual(cur[0], 10.0)
            self.assertEqual([t for t in attempts if t >= 10.0], [])
            self.assertFalse(released[0])   # 等待方先停，放锁动作未触发
        finally:
            if not released[0]:
                host_leases.release_decision_lock(holder_fd)

    def test_huge_int_expiry_rejects_without_overflow(self):
        """②JSON 可解析 10**400：math.isfinite 溢出崩溃修复——受控拒绝且
        原账字节不变。"""
        row = json.dumps({"gpu-UUID-A": {
            "state": "reserved", "root": "/tmp/af-root-a",
            "instance_id": "af-local-1", "expires_at": 10 ** 400}})
        path = self._write_raw(row)
        raw = path.read_bytes()
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.reserve(
                self.s, root="/tmp/af-root-b", resource_key="gpu-UUID-A",
                instance_id="af-local-2", port=18902, generation=1,
                clock=lambda: self.now + 1, ttl_s=300.0)
        self.assertEqual(path.read_bytes(), raw)

    def test_huge_int_start_time_rejects(self):
        """②start_time 同面：10**400 受控拒绝，不晋升、不写账。"""
        self._reserve_a()
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.commit(
                self.s, resource_key="gpu-UUID-A", root="/tmp/af-root-a",
                instance_id="af-local-1", generation=1,
                holder={"pid": 4242, "start_time": 10 ** 400},
                clock=lambda: self.now + 1)
        self.assertEqual(
            host_leases.lookup(self.s, "gpu-UUID-A")["state"], "reserved")

    def test_start_time_malformed_rejects(self):
        """③start_time 拒负数/非有限/畸形：不晋升、原账不变。"""
        self._reserve_a()
        for bad_st in (-1.0, float("inf"), float("nan"), "x", None, True):
            with self.assertRaises(host_leases.LeaseConflict,
                                   msg=f"start_time={bad_st!r} 应拒绝"):
                host_leases.commit(
                    self.s, resource_key="gpu-UUID-A", root="/tmp/af-root-a",
                    instance_id="af-local-1", generation=1,
                    holder={"pid": 4242, "start_time": bad_st},
                    clock=lambda: self.now + 1)
        self.assertEqual(
            host_leases.lookup(self.s, "gpu-UUID-A")["state"], "reserved")

    # ── 复核票修复批（comment 8172936500）：①账本三态 ②commit 收紧 ──

    _VALID_HOLDER = {"pid": 4242, "start_time": 999.0}

    def test_missing_ledger_initializes(self):
        """①仅确实不存在才可初始化（现有行为钉死）。"""
        rec = self._reserve_a()
        self.assertEqual(rec["state"], "reserved")

    def test_corrupted_ledger_rejects_and_preserves_bytes(self):
        """①损坏账本：拒绝分配，原件字节不变。"""
        import os as _os
        _os.makedirs(self.s, mode=0o700)
        path = Path(self.s) / "leases.json"
        path.write_bytes(b"{not-json")
        with self.assertRaises(host_leases.LedgerUnusable):
            self._reserve_a()
        with self.assertRaises(host_leases.LedgerUnusable):
            host_leases.commit(
                self.s, resource_key="gpu-UUID-A", root="/tmp/af-root-a",
                instance_id="af-local-1", generation=1,
                holder=self._VALID_HOLDER, clock=lambda: self.now + 1)
        self.assertEqual(path.read_bytes(), b"{not-json")

    def test_illegal_toplevel_structure_rejects(self):
        """①顶层非法结构（JSON 数组）：整账本拒绝分配。"""
        path = Path(self.s) / "leases.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = json.dumps(["nope"])
        path.write_text(raw, encoding="utf-8")
        with self.assertRaises(host_leases.LedgerUnusable):
            self._reserve_a()
        self.assertEqual(path.read_text(encoding="utf-8"), raw)

    def test_illegal_row_rejects_that_key_only(self):
        """①行级非法：该键拒绝分配，他键不受累、非法行原样保留。"""
        path = Path(self.s) / "leases.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"gpu-UUID-A": 5}), encoding="utf-8")
        with self.assertRaises(host_leases.LeaseConflict):
            self._reserve_a()
        self.assertEqual(host_leases.lookup(self.s, "gpu-UUID-A"), 5)
        rec = host_leases.reserve(
            self.s, root="/tmp/af-root-b", resource_key="gpu-UUID-B",
            instance_id="af-local-2", port=18902, generation=1,
            clock=lambda: self.now, ttl_s=300.0)
        self.assertEqual(rec["state"], "reserved")
        self.assertEqual(host_leases.lookup(self.s, "gpu-UUID-A"), 5)

    def test_unreadable_ledger_rejects(self):
        """①读错（权限）：拒绝分配，原件字节不变。"""
        import os as _os
        _os.makedirs(self.s, mode=0o700)
        path = Path(self.s) / "leases.json"
        raw = json.dumps({"gpu-UUID-A": {"state": "lease"}})
        path.write_text(raw, encoding="utf-8")
        path.chmod(0o000)
        try:
            with self.assertRaises(host_leases.LedgerUnusable):
                host_leases.reserve(
                    self.s, root="/tmp/af-root-b", resource_key="gpu-UUID-C",
                    instance_id="x", port=1, generation=1,
                    clock=lambda: self.now, ttl_s=300.0)
        finally:
            path.chmod(0o600)
        # 字节比对在权限恢复后（chmod 000 也挡测试自身的读）
        self.assertEqual(path.read_text(encoding="utf-8"), raw)

    def test_commit_rejects_invalid_holder(self):
        """②只允许有效 holder 提交：空/非 dict/pid 形异常/超界 PID 拒绝，
        行不晋升。"""
        self._reserve_a()
        bad_holders = [None, {}, "x", {"pid": "abc"},
                       {"pid": 0, "start_time": 1.0},
                       {"pid": -1, "start_time": 1.0},
                       {"pid": 2 ** 40, "start_time": 1.0},
                       {"pid": 4242}]
        for bad in bad_holders:
            with self.assertRaises(host_leases.LeaseConflict,
                                   msg=f"holder={bad!r} 应拒绝"):
                host_leases.commit(
                    self.s, resource_key="gpu-UUID-A", root="/tmp/af-root-a",
                    instance_id="af-local-1", generation=1,
                    holder=bad, clock=lambda: self.now + 1)
        self.assertEqual(
            host_leases.lookup(self.s, "gpu-UUID-A")["state"], "reserved")

    def test_commit_does_not_probe_holder(self):
        """②提交面零探测（活性核验归 RED-3 发射后核验）：畸形 holder 走
        形状拒绝，os.kill 零调用。"""
        from unittest import mock
        self._reserve_a()
        with mock.patch("os.kill", side_effect=AssertionError("不得探测")):
            with self.assertRaises(host_leases.LeaseConflict):
                host_leases.commit(
                    self.s, resource_key="gpu-UUID-A", root="/tmp/af-root-a",
                    instance_id="af-local-1", generation=1,
                    holder={}, clock=lambda: self.now + 1)

    def test_commit_at_ttl_boundary_rejected_marks_pending_verify(self):
        """②默认 300s 边界：now == expires_at 即过期——拒绝晋升，行转
        pending_verify 留痕。"""
        self._reserve_a()
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.commit(
                self.s, resource_key="gpu-UUID-A", root="/tmp/af-root-a",
                instance_id="af-local-1", generation=1,
                holder=self._VALID_HOLDER, clock=lambda: self.now + 300.0)
        self.assertEqual(
            host_leases.lookup(self.s, "gpu-UUID-A")["state"],
            "pending_verify")

    def test_late_commit_marks_pending_verify_and_blocks_reserve(self):
        """②已发射迟到待核验：过期后提交 → 行持久转 pending_verify；
        其上 reserve 仍被阻塞（TTL 非空闲证据）。"""
        self._reserve_a()
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.commit(
                self.s, resource_key="gpu-UUID-A", root="/tmp/af-root-a",
                instance_id="af-local-1", generation=1,
                holder=self._VALID_HOLDER, clock=lambda: self.now + 301.0)
        self.assertEqual(
            host_leases.lookup(self.s, "gpu-UUID-A")["state"],
            "pending_verify")
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.reserve(
                self.s, root="/tmp/af-root-b", resource_key="gpu-UUID-A",
                instance_id="af-local-2", port=18902, generation=1,
                clock=lambda: self.now + 302.0, ttl_s=300.0)
        self.assertEqual(
            host_leases.lookup(self.s, "gpu-UUID-A")["state"],
            "pending_verify")

    def test_default_liveness_abnormal_pid_unknown_without_probe(self):
        """②异常 PID 按 unknown 不探测：形状窗（1..pid_max）外零 os.kill。"""
        from unittest import mock
        with mock.patch("os.kill",
                        side_effect=AssertionError("异常 PID 不得探测")):
            for bad in ({"pid": -5}, {"pid": 0}, {"pid": 2 ** 40}, {}):
                self.assertEqual(
                    host_leases._default_liveness(bad), "unknown")
        seen = []
        with mock.patch("os.kill", side_effect=lambda p, s: seen.append(p)):
            self.assertEqual(
                host_leases._default_liveness({"pid": 12345}), "alive")
        self.assertEqual(seen, [12345])


class SaveLeasesTmpCleanupTest(_TmpDirTestCase):
    """RED-1 遗留 nit①（分列票 8175161257）：os.replace 失败不泄漏 tmp
    ——异常传播（不吞错）且账本原件字节不变。"""

    def test_replace_failure_cleans_tmp_and_propagates(self):
        from unittest import mock
        s = _state(self._tmp)
        host_leases.reserve(s, root="/rA", resource_key="k1", instance_id="i",
                            port=1, generation=1)
        path = os.path.join(s, "leases.json")
        before = open(path, "rb").read()
        with mock.patch("os.replace", side_effect=OSError("replace boom")):
            with self.assertRaises(OSError):
                host_leases.reserve(s, root="/rA", resource_key="k2",
                                    instance_id="i", port=2, generation=1)
        self.assertEqual([f for f in os.listdir(s) if ".tmp-" in f], [])
        self.assertEqual(open(path, "rb").read(), before)


class FirstAttemptDeadlineTest(_TmpDirTestCase):
    """RED-1 遗留 nit②：锁入口首尝试同样受截止约束——「到点后不再尝试
    获锁」按字面成立（缺省单调钟无害，注入钟定形；分列票 8175161257）。"""

    def _counting_flock(self, calls):
        import fcntl as _fcntl
        from unittest import mock
        real = _fcntl.flock

        def counting(fd, op):
            calls.append(op)
            return real(fd, op)

        return mock.patch("atlasfabric_gateway.host_leases.fcntl.flock",
                          side_effect=counting)

    def test_zero_timeout_refuses_entry_without_flock_attempt(self):
        calls = []
        with self._counting_flock(calls):
            with self.assertRaises(host_leases.OwnershipBusy):
                host_leases.acquire_decision_lock(_state(self._tmp),
                                                  timeout_s=0.0,
                                                  clock=lambda: 100.0)
        self.assertEqual(calls, [])

    def test_negative_timeout_treated_as_expired(self):
        calls = []
        with self._counting_flock(calls):
            with self.assertRaises(host_leases.OwnershipBusy):
                host_leases.acquire_decision_lock(_state(self._tmp),
                                                  timeout_s=-1.0,
                                                  clock=lambda: 100.0)
        self.assertEqual(calls, [])


class LateCommitPreservesHolderTest(_TmpDirTestCase):
    """RED-3 分段票 8178444674②：迟到提交的 holder 已过形状校验——持久化
    进行内（reconcile/resolve 凭账回收/晋升的证据面），不得只留
    state/pending_reason。"""

    def test_late_commit_writes_validated_holder_into_pending_row(self):
        s = _state(self._tmp)
        host_leases.reserve(s, root="/rA", resource_key="k", instance_id="i",
                            port=1, generation=1, clock=lambda: 1000.0)
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.commit(s, resource_key="k", root="/rA",
                               instance_id="i", generation=1,
                               holder={"pid": 4242, "start_time": 55.0},
                               clock=lambda: 1301.0)
        row = host_leases.lookup(s, "k")
        self.assertEqual(row["state"], "pending_verify")
        self.assertEqual(row["holder"], {"pid": 4242, "start_time": 55.0})


if __name__ == "__main__":
    unittest.main()


class ReclaimTransactionTest(_TmpDirTestCase):
    """R4c-b §3.1：CAS reclaiming 标记+verifier 通过路径删行原语（非绕过
    ——身份/标记/收据三重绑定才删；同键并发/他代=零写）。"""

    def _seed_lease(self, s, key="k"):
        host_leases.reserve(s, root="/rA", resource_key=key,
                            instance_id="i", port=1, generation=1,
                            clock=lambda: 1000.0)
        host_leases.commit(s, root="/rA", resource_key=key,
                           instance_id="i", generation=1,
                           holder={"pid": 4242, "start_time": 999.0},
                           clock=lambda: 1000.0)

    def test_mark_reclaiming_cas_idempotent(self):
        s = self._tmp + "/lease"
        self._seed_lease(s)
        r = host_leases.mark_reclaiming(s, resource_key="k", root="/rA",
                                        instance_id="i", generation=1,
                                        actor="stop", clock=lambda: 1000.0)
        self.assertTrue(r["marked"])
        row = host_leases.lookup(s, "k")
        self.assertEqual(row["reclaiming"]["generation"], 1)
        self.assertEqual(row["reclaiming"]["actor"], "stop")
        # 重入幂等（同代）
        r = host_leases.mark_reclaiming(s, resource_key="k", root="/rA",
                                        instance_id="i", generation=1,
                                        actor="stop", clock=lambda: 1000.0)
        self.assertTrue(r["marked"])
        self.assertTrue(r.get("already"))

    def test_mark_reclaiming_cross_generation_conflict(self):
        # 他代标记=冲突零写；无行/异身份=拒绝
        s = self._tmp + "/lease"
        self._seed_lease(s)
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.mark_reclaiming(s, resource_key="k", root="/rA",
                                        instance_id="i", generation=2,
                                        actor="stop", clock=lambda: 1000.0)
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.mark_reclaiming(s, resource_key="k", root="/rB",
                                        instance_id="i", generation=1,
                                        actor="stop", clock=lambda: 1000.0)


    def test_signal_claim_unique_owner(self):
        # 整体层 8205700450①A：信号唯一所有权——首领取者发信号，后续
        # 领取返回已领（非 owner 只恢复核不发信号）。8207054716③：claim
        # 携完整行身份核（root/instance/generation/标记同代）
        s = self._tmp + "/lease"
        self._seed_lease(s)
        host_leases.mark_reclaiming(s, resource_key="k", root="/rA",
                                    instance_id="i", generation=1,
                                    actor="stop", clock=lambda: 1000.0)
        r1 = host_leases.claim_signal(s, resource_key="k",
                                      owner="root-aaaa", root="/rA",
                                      instance_id="i", generation=1)
        self.assertTrue(r1["claimed"])
        self.assertEqual(r1["owner"], "root-aaaa")
        r2 = host_leases.claim_signal(s, resource_key="k",
                                      owner="root-bbbb", root="/rA",
                                      instance_id="i", generation=1)
        self.assertFalse(r2["claimed"])       # 非 owner 不发信号
        self.assertEqual(r2["owner"], "root-aaaa")


    def _seed_lease(self, s, key="k"):
        host_leases.reserve(s, root="/rA", resource_key=key,
                            instance_id="i", port=1, generation=1,
                            clock=lambda: 1000.0)
        host_leases.commit(s, root="/rA", resource_key=key,
                           instance_id="i", generation=1,
                           holder={"pid": 4242, "start_time": 999.0},
                           clock=lambda: 1000.0)

    def test_persist_receipt_confirmed_requires_prior_sent(self):
        # 整体层③实证旁路→⑤轮收口：通用收据写入口**一律**拒绝 confirmed
        #（授权完成只经由受约束事务入口；伪造 dict 不构成独立回收依据）
        s = self._tmp + "/lease"
        self._seed_lease(s)
        host_leases.mark_reclaiming(s, resource_key="k", root="/rA",
                                    instance_id="i", generation=1,
                                    actor="stop", clock=lambda: 1000.0)
        r = host_leases.persist_receipt(
            s, resource_key="k",
            receipt={"attempt": "confirmed_exit", "instance_id": "i",
                     "generation": 1, "action": "not-verified"},
            clock=lambda: 1000.0)
        self.assertFalse(r["persisted"])
        self.assertEqual(r["reason"], "confirm_via_transaction_entry")
        row = host_leases.lookup(s, "k")
        self.assertNotIn("reclaim_receipt", row)      # 零写
        self.assertIsNotNone(host_leases.lookup(s, "k"))

    def test_persist_receipt_sent_requires_claim_owner_binding(self):
        # sent 只能由领取者持久：无 signal_owner/异 owner → 拒绝零写
        s = self._tmp + "/lease"
        self._seed_lease(s)
        host_leases.mark_reclaiming(s, resource_key="k", root="/rA",
                                    instance_id="i", generation=1,
                                    actor="stop", clock=lambda: 1000.0)
        # 未领取即持久 sent → 拒
        r = host_leases.persist_receipt(
            s, resource_key="k",
            receipt={"attempt": "sent", "instance_id": "i",
                     "generation": 1, "action": "stop"},
            clock=lambda: 1000.0)
        self.assertFalse(r["persisted"])
        # 领取后异 owner 持久 → 拒
        host_leases.claim_signal(s, resource_key="k", owner="owner-1",
                                 root="/rA", instance_id="i",
                                 generation=1, clock=lambda: 1000.0)
        r = host_leases.persist_receipt(
            s, resource_key="k",
            receipt={"attempt": "sent", "instance_id": "i",
                     "generation": 1, "action": "stop",
                     "signal_owner": "owner-2"},
            clock=lambda: 1000.0)
        self.assertFalse(r["persisted"])
        # 同 owner → 成功；confirmed 重写（再次 confirmed）→ 拒（不可变）
        r = host_leases.persist_receipt(
            s, resource_key="k",
            receipt={"attempt": "sent", "instance_id": "i",
                     "generation": 1, "action": "stop",
                     "signal_owner": "owner-1"},
            clock=lambda: 1000.0)
        self.assertTrue(r["persisted"])
        r = host_leases.persist_receipt(
            s, resource_key="k",
            receipt={"attempt": "sent", "instance_id": "i",
                     "generation": 1, "action": "stop",
                     "signal_owner": "owner-1"},
            clock=lambda: 1001.0)
        self.assertFalse(r["persisted"])

    def test_claim_signal_verifies_row_identity_and_mark_generation(self):
        # 整体层③：claim 核 root/instance/generation/标记同代——异身份/
        # 他代标记=冲突零写，不再只认 key+任意 reclaiming
        s = self._tmp + "/lease"
        self._seed_lease(s)
        host_leases.mark_reclaiming(s, resource_key="k", root="/rA",
                                    instance_id="i", generation=1,
                                    actor="stop", clock=lambda: 1000.0)
        for kw in ({"root": "/rB", "instance_id": "i", "generation": 1},
                   {"root": "/rA", "instance_id": "other", "generation": 1},
                   {"root": "/rA", "instance_id": "i", "generation": 2}):
            with self.assertRaises(host_leases.LeaseConflict):
                host_leases.claim_signal(s, resource_key="k", owner="o1",
                                         clock=lambda: 1000.0, **kw)
        row = host_leases.lookup(s, "k")
        self.assertNotIn("signal_owner", row["reclaiming"])   # 零写
        r = host_leases.claim_signal(s, resource_key="k", owner="o1",
                                     root="/rA", instance_id="i",
                                     generation=1, clock=lambda: 1000.0)
        self.assertTrue(r["claimed"])
        # 无标记行 claim → 拒
        s2 = self._tmp + "/lease2"
        self._seed_lease(s2)
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.claim_signal(s2, resource_key="k", owner="o1",
                                     root="/rA", instance_id="i",
                                     generation=1, clock=lambda: 1000.0)

    def test_retract_signal_rewrites_not_sent_and_releases_claim(self):
        # 整体层③1B：确定未发信号的 guard 失败→撤 sent 为 not_sent+释放
        # claim（后续可证未发接管/重试）；非 owner 撤销=拒绝零写
        s = self._tmp + "/lease"
        self._seed_lease(s)
        host_leases.mark_reclaiming(s, resource_key="k", root="/rA",
                                    instance_id="i", generation=1,
                                    actor="stop", clock=lambda: 1000.0)
        host_leases.claim_signal(s, resource_key="k", owner="o1",
                                 root="/rA", instance_id="i",
                                 generation=1, clock=lambda: 1000.0)
        host_leases.persist_receipt(
            s, resource_key="k",
            receipt={"attempt": "sent", "instance_id": "i",
                     "generation": 1, "action": "stop",
                     "signal_owner": "o1"},
            clock=lambda: 1000.0)
        # 非 owner 撤销 → 拒
        r = host_leases.retract_signal(s, resource_key="k", owner="o2",
                                       root="/rA", instance_id="i",
                                       generation=1, clock=lambda: 1000.0)
        self.assertFalse(r["retracted"])
        self.assertEqual(
            host_leases.lookup(s, "k")["reclaim_receipt"]["attempt"],
            "sent")                                        # 原账不变
        # owner 撤销 → not_sent+claim 释放
        r = host_leases.retract_signal(s, resource_key="k", owner="o1",
                                       root="/rA", instance_id="i",
                                       generation=1, clock=lambda: 1000.0)
        self.assertTrue(r["retracted"])
        row = host_leases.lookup(s, "k")
        self.assertEqual(row["reclaim_receipt"]["attempt"], "not_sent")
        self.assertNotIn("signal_owner", row["reclaiming"])
        # claim 已释放：新 owner 可再领取+重持久 sent（not_sent→sent 迁移）
        host_leases.claim_signal(s, resource_key="k", owner="o2",
                                 root="/rA", instance_id="i",
                                 generation=1, clock=lambda: 1000.0)
        r = host_leases.persist_receipt(
            s, resource_key="k",
            receipt={"attempt": "sent", "instance_id": "i",
                     "generation": 1, "action": "stop",
                     "signal_owner": "o2"},
            clock=lambda: 1000.0)
        self.assertTrue(r["persisted"])

    def test_claim_and_persist_atomic_with_stuck_claim_takeover(self):
        # F4 同票①：claim+sent 同一锁内原子事务（单次落盘）；历史卡死行
        #（claim 在而收据缺=可证未发）允许接管，不永卡
        s = self._tmp + "/lease"
        self._seed_lease(s)
        host_leases.mark_reclaiming(s, resource_key="k", root="/rA",
                                    instance_id="i", generation=1,
                                    actor="stop", clock=lambda: 1000.0)
        r = host_leases.claim_and_persist(
            s, resource_key="k", owner="o1", root="/rA", instance_id="i",
            generation=1,
            receipt={"attempt": "sent", "instance_id": "i",
                     "generation": 1, "action": "stop"},
            clock=lambda: 1000.0)
        self.assertTrue(r["claimed"])
        self.assertTrue(r["persisted"])
        row = host_leases.lookup(s, "k")
        self.assertEqual(row["reclaiming"]["signal_owner"], "o1")
        self.assertEqual(row["reclaim_receipt"]["attempt"], "sent")
        self.assertEqual(row["reclaim_receipt"]["signal_owner"], "o1")
        # 二次领取（异 owner，sent 已在）→ claimed=False 返回在册 owner
        r = host_leases.claim_and_persist(
            s, resource_key="k", owner="o2", root="/rA", instance_id="i",
            generation=1,
            receipt={"attempt": "sent", "instance_id": "i",
                     "generation": 1, "action": "stop"},
            clock=lambda: 1000.0)
        self.assertFalse(r["claimed"])
        self.assertEqual(r["owner"], "o1")
        # 历史卡死行（claim 在、收据缺——可证未发）→ 接管成功不永卡
        s2 = self._tmp + "/lease2"
        self._seed_lease(s2)
        host_leases.mark_reclaiming(s2, resource_key="k", root="/rA",
                                    instance_id="i", generation=1,
                                    actor="stop", clock=lambda: 1000.0)
        leases = host_leases._load_leases(s2)
        leases["k"]["reclaiming"]["signal_owner"] = "dead-owner"
        host_leases._save_leases(s2, leases)
        r = host_leases.claim_and_persist(
            s2, resource_key="k", owner="o2", root="/rA", instance_id="i",
            generation=1,
            receipt={"attempt": "sent", "instance_id": "i",
                     "generation": 1, "action": "stop"},
            clock=lambda: 1000.0)
        self.assertTrue(r["claimed"])
        self.assertTrue(r["persisted"])
        self.assertEqual(
            host_leases.lookup(s2, "k")["reclaiming"]["signal_owner"], "o2")


class ConfirmedImmutableTest(_TmpDirTestCase):
    """R4c-b 返修④轮（整体层 8209308884①）：confirmed 不可回退——已核退场
    恢复=纯收口不重领信号；claim_and_persist 不得把 confirmed 改回 sent 换
    owner（verifier 结论不可被写入面降级）。"""

    def _seed_lease(self, s, key="k"):
        host_leases.reserve(s, root="/rA", resource_key=key,
                            instance_id="i", port=1, generation=1,
                            clock=lambda: 1000.0)
        host_leases.commit(s, root="/rA", resource_key=key,
                           instance_id="i", generation=1,
                           holder={"pid": 4242, "start_time": 999.0},
                           clock=lambda: 1000.0)

    def test_claim_and_persist_refuses_confirmed_row(self):
        s = self._tmp + "/lease"
        gk = "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01"
        self._seed_lease(s, key=gk)
        host_leases.mark_reclaiming(s, resource_key=gk, root="/rA",
                                    instance_id="i", generation=1,
                                    actor="stop", clock=lambda: 1000.0)
        host_leases.claim_and_persist(
            s, resource_key=gk, owner="o1", root="/rA", instance_id="i",
            generation=1,
            receipt={"instance_id": "i", "generation": 1, "action": "stop",
                     "attempt": "sent"},
            clock=lambda: 1000.0)
        # ⑤轮：confirmed 态经账本夹具构造（通用收据写已拒 confirmed）
        leases = host_leases._load_leases(s)
        leases[gk]["reclaim_receipt"] = {
            "instance_id": "i", "generation": 1, "action": "stop",
            "attempt": "confirmed_exit", "signal_owner": "o1"}
        host_leases._save_leases(s, leases)
        # confirmed 行上 claim_and_persist 换 owner → 拒绝零写（不回退 sent）
        r = host_leases.claim_and_persist(
            s, resource_key=gk, owner="o2", root="/rA", instance_id="i",
            generation=1,
            receipt={"instance_id": "i", "generation": 1, "action": "stop",
                     "attempt": "sent"},
            clock=lambda: 1000.0)
        self.assertFalse(r["claimed"])
        row = host_leases.lookup(s, gk)
        self.assertEqual(row["reclaim_receipt"]["attempt"],
                         "confirmed_exit")
        self.assertEqual(row["reclaim_receipt"]["signal_owner"], "o1")
        self.assertEqual(row["reclaiming"]["signal_owner"], "o1")
        # 仍可用原始 owner 链经受约束入口完成（confirmed 未被破坏）——
        # ⑦轮：旧布尔回调入口已删，唯一入口=reclaim_txn（原始读器）
        self.assertFalse(hasattr(host_leases, "reclaim_completion"))
        box = {}

        def record():
            return {"instance_id": "i", "generation": 1,
                    "config_fingerprint": "fp01",
                    "reclaim_completed": box.get("v")}

        rel = reclaim_txn.reclaim_completion(
            s, resource_key="gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01",
            root="/rA", instance_id="i", generation=1,
            mark=dict(row["reclaiming"]),
            receipt={"instance_id": "i", "generation": 1},
            readers={"stat": lambda pid: 1.0, "exists": None,
                     "occupancy": lambda: [], "port": lambda p: None,
                     "docker": None, "record": record,
                     "entry": lambda: None,
                     "receipt_file": lambda: box.get("v")},
            completion={"form": "process", "port": 1,
                        "container_port": None, "device_value": None,
                        "container_id": None, "spec_fp": "fp01"},
            stages={"ledger": lambda receipt:
                    (box.__setitem__("v", receipt) or True)},
            clock=lambda: 1000.0)
        self.assertTrue(rel["released"])
        self.assertIsNone(host_leases.lookup(
            s, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01"))


GPU_KEY = "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01"


class ReclaimCompletionEntryTest(_TmpDirTestCase):
    """R4c-b 返修⑤/⑥轮（8210729022①②/F4⑤⑥巡检）：唯一受约束完成入口
    （reclaim_txn）——事务归属先核→**入口以原始读器自跑**退场/资源/身份
    核验（不消费调用方布尔 verdict）+配置指纹经 record 读器实核（entry
    缺失面不豁免）→confirmed 收据→容器 rm+事后验缺席→账面执行+持久化
    结果核对（不只认布尔返回）→物理删行最后。"""

    FP = "fp0123456789abcd"

    def _seed_reclaiming(self, s, key=GPU_KEY, owner="o1"):
        host_leases.reserve(s, root="/rA", resource_key=key,
                            instance_id="i", port=1, generation=1,
                            clock=lambda: 1000.0)
        host_leases.commit(s, root="/rA", resource_key=key,
                           instance_id="i", generation=1,
                           holder={"pid": 4242, "start_time": 999.0},
                           clock=lambda: 1000.0)
        host_leases.mark_reclaiming(s, resource_key=key, root="/rA",
                                    instance_id="i", generation=1,
                                    actor="stop", clock=lambda: 1000.0)
        host_leases.claim_and_persist(
            s, resource_key=key, owner=owner, root="/rA", instance_id="i",
            generation=1,
            receipt={"instance_id": "i", "generation": 1, "action": "stop",
                     "attempt": "sent", "resource_key": key},
            clock=lambda: 1000.0)
        return host_leases.lookup(s, key)

    def _readers(self, stat=1.0, exists=None, occ=[], port=None,
                 landed=None):
        """occ 语义直通读器（Mac 票④：None=真未知不等于空表 free）；
        landed=None=账面未落定（record/entry/副本均不见证）；landed=box
        dict——ledger 回调把 final 收据存入 box，record 读器据此见证落定。"""
        def record():
            if landed is None:
                return None
            return {"instance_id": "i", "generation": 1,
                    "config_fingerprint": self.FP,
                    "reclaim_completed": landed.get("v")}

        def receipt_file():
            # 副本=本次 final 全等形（json 往返不影响 dict 相等）
            return landed.get("v") if landed is not None else None

        return {"stat": lambda pid: stat,
                "exists": exists,
                "occupancy": lambda: occ,
                "port": lambda p: port,
                "docker": None,
                "record": record,
                "entry": (lambda: None) if landed is not None else None,
                "receipt_file": receipt_file}

    def _completion(self, form="process", **over):
        c = {"form": form, "port": 1, "container_port": None,
             "device_value": None, "container_id": None,
             "spec_fp": self.FP}
        c.update(over)
        return c

    def _stages(self, ledger=True, box=None, calls=None):
        def _ledger(receipt):
            if calls is not None:
                calls.append("ledger")
            if box is not None:
                box["v"] = receipt
            return ledger
        return {"ledger": _ledger}

    def test_missing_readers_refused_zero_write(self):
        # ⑥：原始读器缺失=拒绝零写（不把调用方布尔当核验证据）
        s = self._tmp + "/lease"
        row = self._seed_reclaiming(s)
        for readers in (None, {}):
            r = reclaim_txn.reclaim_completion(
                s, resource_key=GPU_KEY, root="/rA", instance_id="i",
                generation=1, mark=dict(row["reclaiming"]),
                receipt={"instance_id": "i", "generation": 1},
                readers=readers, completion=self._completion(),
                stages=self._stages(), clock=lambda: 1000.0)
            self.assertFalse(r["released"], readers)
        self.assertIsNotNone(host_leases.lookup(s, GPU_KEY))
        self.assertEqual(
            host_leases.lookup(s, GPU_KEY)["reclaim_receipt"]["attempt"],
            "sent")                                        # 原账字节不变

    def test_reader_results_drive_verdict_not_booleans(self):
        # ⑥：占用不可观测/目标卡被占/端口不可判定/进程未退=拒绝零写
        #（入口自跑核验，结果来自原始读器而非调用方断言）
        occupied = [{"pid": 9, "uuid": GPU_KEY[4:]}]
        for i, readers in enumerate(
                (self._readers(occ=None),                   # 占用不可观测
                 self._readers(occ=occupied),               # 目标卡被占
                 self._readers(port=12345),                 # 端口仍被占
                 self._readers(stat=999.0,                  # 进程未退
                               exists=True))):
            s = self._tmp + f"/lease{i}"
            row = self._seed_reclaiming(s)
            r = reclaim_txn.reclaim_completion(
                s, resource_key=GPU_KEY, root="/rA", instance_id="i",
                generation=1, mark=dict(row["reclaiming"]),
                receipt={"instance_id": "i", "generation": 1},
                readers=readers, completion=self._completion(),
                stages=self._stages(), clock=lambda: 1000.0)
            self.assertFalse(r["released"], readers)
            self.assertEqual(
                host_leases.lookup(s, GPU_KEY)["reclaim_receipt"]
                ["attempt"], "sent")

    def test_fingerprint_binding_record_reader(self):
        # ⑥（F4 巡检）：配置身份经 record 读器实核——记录缺失/异代/指纹
        # 漂移/缺证=拒绝零写（entry 缺失面不豁免）
        for i, (record, fp) in enumerate((
                (None, None),
                ({"instance_id": "other", "generation": 1,
                  "config_fingerprint": self.FP}, self.FP),
                ({"instance_id": "i", "generation": 1,
                  "config_fingerprint": "fp-drift"}, self.FP),
                ({"instance_id": "i", "generation": 1}, None))):
            s = self._tmp + f"/lease-fp{i}"
            row = self._seed_reclaiming(s)

            def _record(_r=record):
                return _r

            readers = self._readers()
            readers["record"] = _record
            completion = self._completion(spec_fp=fp)
            r = reclaim_txn.reclaim_completion(
                s, resource_key=GPU_KEY, root="/rA", instance_id="i",
                generation=1, mark=dict(row["reclaiming"]),
                receipt={"instance_id": "i", "generation": 1},
                readers=readers, completion=completion,
                stages=self._stages(), clock=lambda: 1000.0)
            self.assertFalse(r["released"], (record, fp))
            self.assertEqual(
                host_leases.lookup(s, GPU_KEY)["reclaim_receipt"]
                ["attempt"], "sent")

    def test_all_readers_pass_confirms_then_deletes_last(self):
        # ⑥：读器全过+账面落定→confirmed 行内持久→账面回调→物理删行最后
        s = self._tmp + "/lease"
        row = self._seed_reclaiming(s)
        box = {}
        order = []
        stages = self._stages(box=box, calls=order)
        r = reclaim_txn.reclaim_completion(
            s, resource_key=GPU_KEY, root="/rA", instance_id="i",
            generation=1, mark=dict(row["reclaiming"]),
            receipt={"instance_id": "i", "generation": 1, "action": "stop"},
            readers=self._readers(landed=box), completion=self._completion(),
            stages=stages, clock=lambda: 1000.0)
        self.assertTrue(r["released"])
        self.assertIsNone(host_leases.lookup(s, GPU_KEY))
        self.assertEqual(order, ["ledger"])
        fr = r["receipt"]
        self.assertEqual(fr["attempt"], "confirmed_exit")
        self.assertEqual(fr["signal_owner"], "o1")
        self.assertEqual(fr["verifier"], {"exit": "pass", "resource": "pass",
                                          "identity": "pass"})
        self.assertEqual(fr["mark"], dict(row["reclaiming"]))
        self.assertEqual(fr["action"], "stop")

    def test_stale_mark_refused_zero_write(self):
        s = self._tmp + "/lease"
        row = self._seed_reclaiming(s)
        leases = host_leases._load_leases(s)
        leases[GPU_KEY]["reclaiming"]["actor"] = "intruder"
        host_leases._save_leases(s, leases)
        box = {}
        r = reclaim_txn.reclaim_completion(
            s, resource_key=GPU_KEY, root="/rA", instance_id="i",
            generation=1, mark=dict(row["reclaiming"]),
            receipt={"instance_id": "i", "generation": 1},
            readers=self._readers(landed=box),
            completion=self._completion(),
            stages=self._stages(box=box), clock=lambda: 1000.0)
        self.assertFalse(r["released"])
        self.assertEqual(
            host_leases.lookup(s, GPU_KEY)["reclaim_receipt"]["attempt"],
            "sent")

    def test_ledger_not_landed_keeps_lease(self):
        # ⑥（8211658691②/F4）：账面回调报 True 但持久化结果未落定→不删行
        s = self._tmp + "/lease"
        row = self._seed_reclaiming(s)
        runs = {"n": 0}

        def ledger(receipt):
            runs["n"] += 1
            return True                       # 谎报成功（未写任何账面）

        # 身份/指纹面可见（记录在、指纹符）而账面未落定（无标记）——
        # 失败须落在账面核对段
        identity_only = {"instance_id": "i", "generation": 1,
                         "config_fingerprint": self.FP}
        r = reclaim_txn.reclaim_completion(
            s, resource_key=GPU_KEY, root="/rA", instance_id="i",
            generation=1, mark=dict(row["reclaiming"]),
            receipt={"instance_id": "i", "generation": 1},
            readers={**self._readers(), "record": lambda: identity_only},
            completion=self._completion(),
            stages={"ledger": ledger}, clock=lambda: 1000.0)
        self.assertFalse(r["released"])
        self.assertEqual(r["reason"], "ledger_not_landed")
        self.assertEqual(runs["n"], 1)
        row = host_leases.lookup(s, GPU_KEY)
        self.assertIsNotNone(row)             # 租约在
        self.assertEqual(row["reclaim_receipt"]["attempt"],
                         "confirmed_exit")     # 收据在=恢复定位
        # 重入：账面真实落定（landed 读器见证）→删行
        box = {}
        r = reclaim_txn.reclaim_completion(
            s, resource_key=GPU_KEY, root="/rA", instance_id="i",
            generation=1,
            mark=dict(host_leases.lookup(s, GPU_KEY)["reclaiming"]),
            receipt={"instance_id": "i", "generation": 1},
            readers=self._readers(landed=box),
            completion=self._completion(),
            stages=self._stages(box=box), clock=lambda: 1000.0)
        self.assertTrue(r["released"])
        self.assertIsNone(host_leases.lookup(s, GPU_KEY))

    def test_docker_rm_ghost_not_deleted(self):
        # ⑥（8211658691②）：rm 报成功但 inspect 仍见同一 CID=阶段未真实
        # 完成→不删行（账面落定形态下仍拦在容器阶段）
        s = self._tmp + "/lease"
        CID = "ab" * 32
        box = {}

        def docker(argv, timeout=None):
            if argv[1] == "rm":
                return _RC(0, "", "")          # 谎报成功（不移除）
            if argv[1] == "inspect":
                return _RC(0, json.dumps(
                    {"Id": CID, "State": {"Running": False, "Pid": 5},
                     "Config": {"Labels": {"af.managed": "1",
                                           "af.instance": "i",
                                           "af.generation": "1"}},
                     "HostConfig": {"DeviceRequests": [{
                         "DeviceIDs": [GPU_KEY[4:]]}]},
                     "NetworkSettings": {"Ports": {"1/tcp": [
                         {"HostPort": "1"}]}}}), "")
            return _RC(1, "", "no such object")

        self._seed_reclaiming(s)
        r = reclaim_txn.reclaim_completion(
            s, resource_key=GPU_KEY, root="/rA", instance_id="i",
            generation=1,
            mark=dict(host_leases.lookup(s, GPU_KEY)["reclaiming"]),
            receipt={"instance_id": "i", "generation": 1},
            readers={**self._readers(landed=box), "docker": docker},
            completion=self._completion(
                form="docker", container_port=1, device_value=GPU_KEY[4:],
                container_id=CID),
            stages=self._stages(box=box), clock=lambda: 1000.0)
        self.assertFalse(r["released"])
        self.assertEqual(r["reason"], "container_still_there")
        self.assertIsNotNone(host_leases.lookup(s, GPU_KEY))

    def test_docker_rm_then_absent_completes(self):
        s = self._tmp + "/lease"
        CID = "ab" * 32
        box = {}
        removed = {"n": 0}

        def docker(argv, timeout=None):
            if argv[1] == "rm":
                removed["n"] += 1
                return _RC(0, "", "")
            if argv[1] == "inspect":
                if removed["n"] == 0:
                    return _RC(0, json.dumps(
                        {"Id": CID, "State": {"Running": False, "Pid": 5},
                         "Config": {"Labels": {
                             "af.managed": "1", "af.instance": "i",
                             "af.generation": "1"}},
                         "HostConfig": {"DeviceRequests": [{
                             "DeviceIDs": [GPU_KEY[4:]]}]},
                         "NetworkSettings": {"Ports": {"1/tcp": [
                             {"HostPort": "1"}]}}}), "")
                return _RC(1, "", "Error: No such object: x")
            return _RC(1, "", "")

        self._seed_reclaiming(s)
        r = reclaim_txn.reclaim_completion(
            s, resource_key=GPU_KEY, root="/rA", instance_id="i",
            generation=1,
            mark=dict(host_leases.lookup(s, GPU_KEY)["reclaiming"]),
            receipt={"instance_id": "i", "generation": 1},
            readers={**self._readers(landed=box), "docker": docker},
            completion=self._completion(
                form="docker", container_port=1, device_value=GPU_KEY[4:],
                container_id=CID),
            stages=self._stages(box=box), clock=lambda: 1000.0)
        self.assertTrue(r["released"])
        self.assertIsNone(host_leases.lookup(s, GPU_KEY))

    def _seed_confirmed(self, s):
        """confirmed 冷恢复夹具：sent 行的收据覆写为 confirmed_exit
        （通用收据写已拒 confirmed，与⑤轮账本夹具同形）。"""
        self._seed_reclaiming(s)
        leases = host_leases._load_leases(s)
        leases[GPU_KEY]["reclaim_receipt"] = {
            "instance_id": "i", "generation": 1, "action": "stop",
            "attempt": "confirmed_exit", "signal_owner": "o1"}
        host_leases._save_leases(s, leases)

    def test_docker_confirmed_cold_recovery_absent_skips_rm(self):
        # ⑧（8215082169/F4）：confirmed 冷恢复中 ② 已核原 CID 明确缺席
        # （No such object）→ 不重发 rm（对可能已复用 CID 的目标盲发 rm
        # 是越权副作用；rm 退出码/文案不构成证据）——零 rm 直接进账面
        # 阶段，资源/身份/mark/账面全序照走，最后删租约
        s = self._tmp + "/lease"
        CID = "ab" * 32
        box = {}
        order = []
        removed = {"n": 0}

        def docker(argv, timeout=None):
            if argv[1] == "rm":
                removed["n"] += 1
                return _RC(1, "", "Error response from daemon: "
                                  f"No such container: {CID}")
            if argv[1] == "inspect":
                return _RC(1, "", "Error response from daemon: "
                                  f"No such object: {CID}")
            return _RC(1, "", "")

        self._seed_confirmed(s)
        r = reclaim_txn.reclaim_completion(
            s, resource_key=GPU_KEY, root="/rA", instance_id="i",
            generation=1,
            mark=dict(host_leases.lookup(s, GPU_KEY)["reclaiming"]),
            receipt={"instance_id": "i", "generation": 1},
            readers={**self._readers(landed=box), "docker": docker},
            completion=self._completion(
                form="docker", container_port=1, device_value=GPU_KEY[4:],
                container_id=CID),
            stages=self._stages(box=box, calls=order), clock=lambda: 1000.0)
        self.assertTrue(r["released"])
        self.assertEqual(removed["n"], 0)          # 零 rm 调用
        self.assertEqual(order, ["ledger"])        # 账面阶段照走
        self.assertIsNone(host_leases.lookup(s, GPU_KEY))

    def test_docker_exit_inspect_indeterminate_keeps_lease(self):
        # ⑧：② 退场核 inspect 不可判定（daemon 错误，非缺席文案）→保留
        # 租约零副作用（不进 rm；confirmed 行=恢复定位）
        s = self._tmp + "/lease"
        CID = "ab" * 32
        removed = {"n": 0}

        def docker(argv, timeout=None):
            if argv[1] == "rm":
                removed["n"] += 1
                return _RC(0, "", "")
            if argv[1] == "inspect":
                return _RC(1, "", "Cannot connect to the Docker daemon "
                                  "at unix:///var/run/docker.sock. Is "
                                  "the docker daemon running?")
            return _RC(1, "", "")

        self._seed_confirmed(s)
        r = reclaim_txn.reclaim_completion(
            s, resource_key=GPU_KEY, root="/rA", instance_id="i",
            generation=1,
            mark=dict(host_leases.lookup(s, GPU_KEY)["reclaiming"]),
            receipt={"instance_id": "i", "generation": 1},
            readers={**self._readers(), "docker": docker},
            completion=self._completion(
                form="docker", container_port=1, device_value=GPU_KEY[4:],
                container_id=CID),
            stages=self._stages(), clock=lambda: 1000.0)
        self.assertFalse(r["released"])
        self.assertTrue(r["reason"].startswith("exit_verify_failed"))
        self.assertEqual(removed["n"], 0)
        row = host_leases.lookup(s, GPU_KEY)
        self.assertIsNotNone(row)
        self.assertEqual(row["reclaim_receipt"]["attempt"],
                         "confirmed_exit")

    def test_docker_rm_post_inspect_indeterminate_keeps_lease(self):
        # ⑧：rm 后缺席证明不可判定（inspect 报 daemon 错误而非缺席）→
        # 保留租约——rm 退出码/文案不构成证据，缺席只认该 CID inspect
        # 明确缺席
        s = self._tmp + "/lease"
        CID = "ab" * 32
        box = {}
        inspects = {"n": 0}

        def docker(argv, timeout=None):
            if argv[1] == "rm":
                return _RC(0, "", "")
            if argv[1] == "inspect":
                inspects["n"] += 1
                if inspects["n"] == 1:
                    return _RC(0, json.dumps(
                        {"Id": CID, "State": {"Running": False, "Pid": 5},
                         "Config": {"Labels": {
                             "af.managed": "1", "af.instance": "i",
                             "af.generation": "1"}},
                         "HostConfig": {"DeviceRequests": [{
                             "DeviceIDs": [GPU_KEY[4:]]}]},
                         "NetworkSettings": {"Ports": {"1/tcp": [
                             {"HostPort": "1"}]}}}), "")
                return _RC(1, "", "Cannot connect to the Docker daemon")
            return _RC(1, "", "")

        self._seed_reclaiming(s)
        r = reclaim_txn.reclaim_completion(
            s, resource_key=GPU_KEY, root="/rA", instance_id="i",
            generation=1,
            mark=dict(host_leases.lookup(s, GPU_KEY)["reclaiming"]),
            receipt={"instance_id": "i", "generation": 1},
            readers={**self._readers(landed=box), "docker": docker},
            completion=self._completion(
                form="docker", container_port=1, device_value=GPU_KEY[4:],
                container_id=CID),
            stages=self._stages(box=box), clock=lambda: 1000.0)
        self.assertFalse(r["released"])
        self.assertEqual(r["reason"], "container_still_there")
        row = host_leases.lookup(s, GPU_KEY)
        self.assertIsNotNone(row)
        self.assertEqual(row["reclaim_receipt"]["attempt"],
                         "confirmed_exit")

    def test_stale_copy_not_authorized(self):
        # ⑦（8213581255②）：文件副本须与本次 final 收据**全等**——他实例/
        # 他代旧 confirmed 副本不构成账面落定证据（不删行）
        s = self._tmp + "/lease"
        row = self._seed_reclaiming(s)
        box = {}
        stale = {"instance_id": "OTHER", "generation": 9,
                 "attempt": "confirmed_exit", "signal_owner": "o1"}
        # 标记/entry 面"落定"（读器见证本次 final）——仅副本是旧代旧实例：
        # 全等核必须在此单独拦截
        r = reclaim_txn.reclaim_completion(
            s, resource_key=GPU_KEY, root="/rA", instance_id="i",
            generation=1, mark=dict(row["reclaiming"]),
            receipt={"instance_id": "i", "generation": 1},
            readers={**self._readers(landed=box), "record":
                     lambda: {"instance_id": "i", "generation": 1,
                              "config_fingerprint": self.FP,
                              "reclaim_completed": box.get("v")},
                     "entry": lambda: None,
                     "receipt_file": lambda: stale},
            completion=self._completion(),
            stages=self._stages(box=box), clock=lambda: 1000.0)
        self.assertFalse(r["released"])
        self.assertEqual(r["reason"], "ledger_not_landed")
        self.assertIsNotNone(host_leases.lookup(s, GPU_KEY))

    def test_target_card_free_malformed_rows_unknown(self):
        # ⑦（8213581255③）：非 list/行非 dict/pid 形非法/uuid 非 canonical
        # →unknown（不当作他卡放行）
        other_ok = [{"pid": 9,
                     "uuid": "GPU-beef0000-0000-0000-0000-00000000beef"}]
        self.assertTrue(device_contract.target_card_free([], GPU_KEY))
        self.assertTrue(device_contract.target_card_free(other_ok, GPU_KEY))
        for bad in (None, "rows", [{"pid": 9}],
                    [{"uuid": GPU_KEY[4:]}],
                    [{"pid": True, "uuid": GPU_KEY}],
                    [{"pid": 9, "uuid": "not-a-gpu-uuid"}],
                    [other_ok[0], {"pid": 9, "uuid": "x"}]):
            self.assertIsNone(
                device_contract.target_card_free(bad, GPU_KEY), bad)
        # 他卡合法行=不阻断
        other = [{"pid": 9,
                  "uuid": "GPU-beef0000-0000-0000-0000-00000000beef"}]
        self.assertTrue(device_contract.target_card_free(other, GPU_KEY))

    def test_persist_receipt_confirmed_refused(self):
        s = self._tmp + "/lease"
        self._seed_reclaiming(s)
        r = host_leases.persist_receipt(
            s, resource_key=GPU_KEY,
            receipt={"instance_id": "i", "generation": 1,
                     "attempt": "confirmed_exit", "signal_owner": "o1"},
            clock=lambda: 1000.0)
        self.assertFalse(r["persisted"])
        self.assertEqual(
            host_leases.lookup(s, GPU_KEY)["reclaim_receipt"]["attempt"],
            "sent")

    def test_release_reclaimed_primitive_removed(self):
        self.assertFalse(hasattr(host_leases, "release_reclaimed"))
