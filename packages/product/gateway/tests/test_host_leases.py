# 本地推理 P1（0.1.70）RED-1：宿主资源锁与租约账本（plan §3 P1「宿主资源事务」
# + acceptance K04）。共享决定锁=同用户各根共用 ownership.lock（持久文件 flock，
# 复用 upgrade_verify.py 语义：内核代持、进程死自动释放、永不开锁文件本身）；
# 租约账本按资源键区分设备（Linux GPU UUID / Mac 统一内存单一资源域）。
# 三定形点（台账 Ruling）：锁忙退避上限 10s / 单一决定锁+按键账本（不设每设备
# 锁文件）/ 预留 TTL 300s——均以本文件断言定形，state_dir 可注入（测试隔离）。
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from atlasfabric_gateway import host_leases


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
            now=self.now, ttl_s=300.0)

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
                now=self.now + 1, ttl_s=300.0)
        self.assertEqual(
            host_leases.lookup(self.s, "gpu-UUID-A")["root"],
            "/tmp/af-root-a")

    def test_reservation_ttl_expiry_frees_key(self):
        """定形点③：预留 TTL 300s——过期后同资源可被另一根预留。"""
        self._reserve_a()
        rec = host_leases.reserve(
            self.s, root="/tmp/af-root-b", resource_key="gpu-UUID-A",
            instance_id="af-local-2", port=18902, generation=1,
            now=self.now + 301.0, ttl_s=300.0)
        self.assertEqual(rec["root"], "/tmp/af-root-b")

    def test_commit_promotes_reservation_to_lease(self):
        self._reserve_a()
        rec = host_leases.commit(
            self.s, resource_key="gpu-UUID-A", root="/tmp/af-root-a",
            instance_id="af-local-1", generation=1,
            holder={"pid": 4242, "start_time": 999.0}, now=self.now + 2)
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


if __name__ == "__main__":
    unittest.main()
