# 本地推理 P1（0.1.70）RED-3：发射事务——发射预留→核验→提交（plan §3 P1
# 「宿主资源事务」第三段 + acceptance K03/K06）。
# 序列（plan.md:55）：锁内预留（实例/端口/运行代）→ 发射（launcher 回调，
# 决定锁外）→ 重取锁按预留身份核验（实际 PID/启动时间/运行代）→ 提交运行
# 租约；之间预留持续有效。
# 失败处置定形（F4 修正 plan.md:55 / acceptance.md:22）：launcher 异常≠未发射
# ——仅确定未创建运行对象（LaunchNotStarted）且仍为本次预留时可撤销；
# 已创建后抛错/超时/身份不足一律保留阻断证据转 pending_verify（无法写账时
# 原预留仍阻断）；核实旧代结束且资源可用后才可回收（回收不改新代）。
# 另一根（B）对 A 的预留/租约/待核验：零写账、零信号。
import os
import tempfile
import unittest

from atlasfabric_gateway import host_leases, launch_txn
from atlasfabric_gateway.host_leases import LeaseConflict


def _state(tmp: str) -> str:
    return os.path.join(tmp, "state", "resource-locks")


class _TmpDirTestCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="af-p1-red3-")

    def tearDown(self):
        import shutil
        shutil.rmtree(self._tmp, ignore_errors=True)


def _ledger_bytes(s):
    p = os.path.join(s, "leases.json")
    if not os.path.exists(p):
        return None
    with open(p, "rb") as f:
        return f.read()


_T0 = 1000.0
_CLK = lambda: _T0  # noqa: E731


def _ok_launcher(_ctx):
    return {"pid": 4242, "start_time": 999.0}


class LaunchHappyPathTest(_TmpDirTestCase):
    """plan.md:55 主链：锁内预留→发射→重取锁核验→提交运行租约。"""

    def test_reserve_spawn_commit_promotes_lease(self):
        s = _state(self._tmp)
        seen = {}

        def launcher(ctx):
            seen.update(ctx)
            return {"pid": 4242, "start_time": 999.0}

        row = launch_txn.launch(
            s, root="/tmp/af-root-a", resource_key="gpu-UUID-A",
            instance_id="inst-a", port=9201, generation=3,
            launcher=launcher, clock=_CLK)
        # launcher 收到预留身份上下文（实例/端口/运行代/资源键/根）
        self.assertEqual(seen, {"resource_key": "gpu-UUID-A",
                                "root": "/tmp/af-root-a",
                                "instance_id": "inst-a", "port": 9201,
                                "generation": 3})
        # 提交行=运行租约：holder 白名单、预留期限字段退场
        self.assertEqual(row["state"], "lease")
        self.assertEqual(row["holder"], {"pid": 4242, "start_time": 999.0})
        self.assertNotIn("expires_at", row)
        self.assertEqual(row["instance_id"], "inst-a")
        self.assertEqual(row["generation"], 3)
        # 账本终态一致
        self.assertEqual(host_leases.lookup(s, "gpu-UUID-A")["state"], "lease")


class BRootZeroWriteZeroSignalTest(_TmpDirTestCase):
    """K03：B 对 A 的预留/租约零写账零信号（launcher 不被调用）。"""

    def test_conflict_on_active_reservation_blocks_b(self):
        s = _state(self._tmp)
        host_leases.reserve(s, root="/tmp/af-root-a", resource_key="gpu-UUID-A",
                            instance_id="inst-a", port=9201, generation=1,
                            clock=_CLK)
        before = _ledger_bytes(s)
        calls = []

        def b_launcher(ctx):
            calls.append(ctx)
            return {"pid": 1, "start_time": 0}

        with self.assertRaises(LeaseConflict):
            launch_txn.launch(s, root="/tmp/af-root-b",
                              resource_key="gpu-UUID-A",
                              instance_id="inst-b", port=9202, generation=1,
                              launcher=b_launcher, clock=_CLK)
        self.assertEqual(calls, [])                 # B 零信号
        self.assertEqual(_ledger_bytes(s), before)  # B 零写账

    def test_conflict_on_lease_row_blocks_b(self):
        s = _state(self._tmp)
        launch_txn.launch(s, root="/tmp/af-root-a", resource_key="k",
                          instance_id="i", port=1, generation=1,
                          launcher=_ok_launcher, clock=_CLK)
        before = _ledger_bytes(s)
        calls = []

        def b_launcher(ctx):
            calls.append(ctx)
            return {"pid": 1, "start_time": 0}

        with self.assertRaises(LeaseConflict):
            launch_txn.launch(s, root="/tmp/af-root-b", resource_key="k",
                              instance_id="j", port=2, generation=1,
                              launcher=b_launcher, clock=_CLK)
        self.assertEqual(calls, [])
        self.assertEqual(_ledger_bytes(s), before)


class LaunchFailureDispositionTest(_TmpDirTestCase):
    """失败处置定形（F4 修正）：未创建才可撤销；已创建/身份不足转
    pending_verify 保留阻断证据。"""

    def test_not_started_failure_cancels_own_reservation(self):
        s = _state(self._tmp)

        def launcher(ctx):
            raise launch_txn.LaunchNotStarted("镜像缺失——未创建运行对象")

        with self.assertRaises(launch_txn.LaunchNotStarted):
            launch_txn.launch(s, root="/rA", resource_key="k",
                              instance_id="i", port=1, generation=1,
                              launcher=launcher, clock=_CLK)
        self.assertIsNone(host_leases.lookup(s, "k"))  # 本次预留已撤销
        # 资源立即可再预留（换代重试收敛）
        row = host_leases.reserve(s, root="/rA", resource_key="k",
                                  instance_id="i", port=1, generation=2,
                                  clock=_CLK)
        self.assertEqual(row["state"], "reserved")

    def test_post_spawn_failure_marks_pending_verify_blocks_b(self):
        s = _state(self._tmp)
        spawned = []

        def launcher(ctx):
            spawned.append(ctx["port"])       # 运行对象已创建
            raise RuntimeError("健康检查超时")

        with self.assertRaises(RuntimeError):
            launch_txn.launch(s, root="/rA", resource_key="k",
                              instance_id="i", port=1, generation=1,
                              launcher=launcher, clock=_CLK)
        row = host_leases.lookup(s, "k")
        self.assertEqual(row["state"], "pending_verify")
        self.assertEqual(row["pending_reason"], "launch_failed_after_spawn")
        # B 不能重用：零写账零信号
        before = _ledger_bytes(s)
        calls = []

        def b_launcher(ctx):
            calls.append(ctx)

        with self.assertRaises(LeaseConflict):
            launch_txn.launch(s, root="/rB", resource_key="k",
                              instance_id="j", port=2, generation=1,
                              launcher=b_launcher, clock=_CLK)
        self.assertEqual(calls, [])
        self.assertEqual(_ledger_bytes(s), before)
        # 行保留（阻断证据在账，不删除）
        self.assertEqual(host_leases.lookup(s, "k")["state"], "pending_verify")

    def test_insufficient_evidence_marks_pending_verify(self):
        s = _state(self._tmp)
        with self.assertRaises(LeaseConflict):
            launch_txn.launch(s, root="/rA", resource_key="k",
                              instance_id="i", port=1, generation=1,
                              launcher=lambda ctx: {"pid": 4242},  # 缺 start_time
                              clock=_CLK)
        row = host_leases.lookup(s, "k")
        self.assertEqual(row["state"], "pending_verify")
        self.assertEqual(row["pending_reason"], "identity_insufficient")

    def test_insufficient_evidence_mark_failure_message_truthful(self):
        # 点核票 8179127039 小修：标记失败时异常文案不得谎称「已转」——
        # 如实注明「标记未完成，原预留仍阻断」，行停留 reserved
        from unittest import mock
        s = _state(self._tmp)
        real_load = host_leases._load_leases
        calls = []

        def flaky_load(sd):
            calls.append(1)
            if len(calls) >= 2:      # launch 自身 reserve 的读放行，mark 的读炸
                raise host_leases.LedgerUnusable("boom")
            return real_load(sd)

        with mock.patch.object(host_leases, "_load_leases", flaky_load):
            with self.assertRaises(LeaseConflict) as cm:
                launch_txn.launch(s, root="/rA", resource_key="k",
                                  instance_id="i", port=1, generation=1,
                                  launcher=lambda ctx: {"pid": 4242},
                                  clock=_CLK)
        self.assertIn("标记未完成", str(cm.exception))
        self.assertNotIn("已转", str(cm.exception))
        # 行停留 reserved（阻断保留）
        self.assertEqual(host_leases.lookup(s, "k")["state"], "reserved")

    def test_cancel_reservation_only_own_identity(self):
        s = _state(self._tmp)
        host_leases.reserve(s, root="/rA", resource_key="k", instance_id="i",
                            port=1, generation=1, clock=_CLK)
        # 他人身份撤销 → 拒绝且原行保留（零写）
        r = launch_txn.cancel_reservation(s, resource_key="k", root="/rA",
                                          instance_id="OTHER", generation=1)
        self.assertFalse(r["cancelled"])
        r = launch_txn.cancel_reservation(s, resource_key="k", root="/rB",
                                          instance_id="i", generation=1)
        self.assertFalse(r["cancelled"])
        self.assertIsNotNone(host_leases.lookup(s, "k"))
        # 本身份撤销 → 行移除
        r = launch_txn.cancel_reservation(s, resource_key="k", root="/rA",
                                          instance_id="i", generation=1)
        self.assertTrue(r["cancelled"])
        self.assertIsNone(host_leases.lookup(s, "k"))


class PendingResolutionTest(_TmpDirTestCase):
    """待核验处置（同身份核验面）：alive 晋升 / exited 回收 / unknown 与
    形状不足保留阻断；跨身份零写。"""

    def _seed_pending(self, s):
        def launcher(ctx):
            raise RuntimeError("boom")
        with self.assertRaises(RuntimeError):
            launch_txn.launch(s, root="/rA", resource_key="k",
                              instance_id="i", port=1, generation=1,
                              launcher=launcher, clock=_CLK)

    def test_resolve_alive_promotes_lease(self):
        # R4c-a 修复④+复核②：alive 晋升同走双核——reader 齐+start_time
        # 一致+行内 holder 绑定在案才 lease
        s = _state(self._tmp)
        self._seed_pending_with_row_holder(s, key=self._KEY)
        row = launch_txn.resolve_pending(
            s, resource_key=self._KEY, root="/rA", instance_id="i",
            generation=1, holder={"pid": 4242, "start_time": 55.0},
            liveness=lambda h: "alive", stat_reader=lambda pid: 55.0,
            exists=lambda pid: True,
            occupancy_prober=lambda: [
                {"pid": 4242,
                 "uuid": "GPU-cccc0000-0000-0000-0000-00000000000c"}],
            expected_fingerprint="0123456789abcdef",
            observed_identity=dict(self._OBS_ID), clock=_CLK)
        self.assertEqual(row["state"], "lease", row)
        self.assertEqual(row["holder"], {"pid": 4242, "start_time": 55.0})

    def test_resolve_alive_doublecore_mismatch_keeps_pending(self):
        # R4c-a 修复④负例：PID 复用（账 55 现核 66）不得晋升 lease
        s = _state(self._tmp)
        self._seed_pending(s)
        before = _ledger_bytes(s)
        r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                       instance_id="i", generation=1,
                                       holder={"pid": 4242, "start_time": 55.0},
                                       liveness=lambda h: "alive",
                                       stat_reader=lambda pid: 66.0,
                                       exists=lambda pid: True, clock=_CLK)
        self.assertEqual(r["resolved"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)
        self.assertEqual(host_leases.lookup(s, "k")["state"], "pending_verify")

    def test_resolve_alive_missing_reader_keeps_pending(self):
        # R4c-a 修复④：缺 reader 不晋升（PID-only 不构成晋升证据）
        s = _state(self._tmp)
        self._seed_pending(s)
        before = _ledger_bytes(s)
        r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                       instance_id="i", generation=1,
                                       holder={"pid": 4242, "start_time": 55.0},
                                       liveness=lambda h: "alive", clock=_CLK)
        self.assertEqual(r["resolved"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

    def test_resolve_exited_single_evidence_keeps_block(self):
        # R4c-a（§2/§5.1 RED 迁移）：旧「exited 单证据删行」替换为完整
        # verifier——缺 reader/资源探针=unknown 保留（失败关闭），不删行
        s = _state(self._tmp)
        self._seed_pending(s)
        before = _ledger_bytes(s)
        r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                       instance_id="i", generation=1,
                                       holder={"pid": 4242, "start_time": 55.0},
                                       liveness=lambda h: "exited", clock=_CLK)
        self.assertEqual(r["resolved"], "unknown")
        self.assertTrue(r.get("reasons"), r)          # reasons 可见
        self.assertEqual(_ledger_bytes(s), before)    # 零写
        self.assertEqual(host_leases.lookup(s, "k")["state"], "pending_verify")

    _OBS_ID = {"instance_id": "i", "generation": 1,
               "device_key": "gpu:GPU-cccc0000-0000-0000-0000-00000000000c",
               "port": 1, "config_fingerprint": "0123456789abcdef"}
    _KEY = "gpu:GPU-cccc0000-0000-0000-0000-00000000000c"
    _UUID = "GPU-cccc0000-0000-0000-0000-00000000000c"

    def test_resolve_row_holder_missing_or_malformed_keeps_block(self):
        # R4c-a 复核②：行内 holder 缺失/畸形——显式证据不得单独替代账面
        # 身份（两入口齐资源/identity 也不得 reclaimed）
        for mutate in ("missing", "malformed"):
            s = _state(self._tmp + "/rh-" + mutate)
            self._seed_pending_with_row_holder(s)
            leases = host_leases._load_leases(s)
            if mutate == "missing":
                leases["k"].pop("holder")
            else:
                leases["k"]["holder"] = {"pid": "malformed",
                                         "start_time": 55.0}
            host_leases._save_leases(s, leases)
            before = _ledger_bytes(s)
            r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                           instance_id="i", generation=1,
                                           holder={"pid": 4242,
                                                   "start_time": 55.0},
                                           liveness=lambda h: "exited",
                                           stat_reader=lambda pid: 55.0,
                                           exists=lambda pid: False,
                                           occupancy_prober=lambda: [],
                                           resource_probes=[
                                               {"source": "a", "free": True},
                                               {"source": "b", "free": True}],
                                           expected_fingerprint="0123456789abcdef",
                                           observed_identity=dict(self._OBS_ID),
                                           clock=_CLK)
            self.assertEqual(r["resolved"], "unknown", mutate)
            self.assertEqual(_ledger_bytes(s), before, mutate)
            s2 = _state(self._tmp + "/rc-" + mutate)
            self._seed_pending_with_row_holder(s2)
            leases = host_leases._load_leases(s2)
            if mutate == "missing":
                leases["k"].pop("holder")
            else:
                leases["k"]["holder"] = {"pid": "malformed",
                                         "start_time": 55.0}
            host_leases._save_leases(s2, leases)
            before = _ledger_bytes(s2)
            r = launch_txn.reconcile_pending(
                s2, "k", holder={"pid": 4242, "start_time": 55.0},
                liveness=lambda h: "exited",
                stat_reader=lambda pid: 55.0, exists=lambda pid: False,
                occupancy_prober=lambda: [],
                resource_probes=[{"source": "a", "free": True},
                                 {"source": "b", "free": True}],
                expected_fingerprint="0123456789abcdef",
                observed_identity=dict(self._OBS_ID), clock=_CLK)
            self.assertEqual(r["decision"], "unknown", mutate)
            self.assertEqual(_ledger_bytes(s2), before, mutate)

    def test_resolve_full_verifier_reclaims(self):
        # R4c-a 正例（复核②迁移：有效行内 holder 为绑定基——显式与行内
        # 一致）：三证据齐 → reclaimed 删行，资源可再预留
        s = _state(self._tmp)
        self._seed_pending_with_row_holder(s, key=self._KEY)
        r = launch_txn.resolve_pending(
            s, resource_key=self._KEY, root="/rA", instance_id="i",
            generation=1, holder={"pid": 4242, "start_time": 55.0},
            liveness=lambda h: "exited", stat_reader=lambda pid: 55.0,
            exists=lambda pid: False, occupancy_prober=lambda: [],
            resource_probes=[{"source": "port_check", "free": True},
                             {"source": "proc_scan", "free": True}],
            expected_fingerprint="0123456789abcdef",
            observed_identity=dict(self._OBS_ID), clock=_CLK)
        self.assertEqual(r["resolved"], "reclaimed", r)
        self.assertIsNone(host_leases.lookup(s, self._KEY))
        row = host_leases.reserve(s, root="/rA", resource_key=self._KEY,
                                  instance_id="i", port=1, generation=2,
                                  clock=_CLK)
        self.assertEqual(row["state"], "reserved")

    def test_resolve_alive_external_occupancy_refused(self):
        # R4c-a 复核①：alive 晋升核现场归属/外部占用——他 compute PID
        # 在场（自身 PID 之外）→ 拒晋升零写
        s = _state(self._tmp)
        self._seed_pending_with_row_holder(s)
        before = _ledger_bytes(s)
        r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                       instance_id="i", generation=1,
                                       holder={"pid": 4242, "start_time": 55.0},
                                       liveness=lambda h: "alive",
                                       stat_reader=lambda pid: 55.0,
                                       exists=lambda pid: True,
                                       occupancy_prober=lambda: [
                                           {"pid": 9999, "uuid": "u"}],
                                       clock=_CLK)
        self.assertEqual(r["resolved"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

    def test_resolve_alive_own_occupancy_promotes(self):
        # 复核①：自身占用（compute 行恰为 holder PID）→ 可晋升
        s = _state(self._tmp)
        self._seed_pending_with_row_holder(s, key=self._KEY)
        r = launch_txn.resolve_pending(
            s, resource_key=self._KEY, root="/rA", instance_id="i",
            generation=1, holder={"pid": 4242, "start_time": 55.0},
            liveness=lambda h: "alive", stat_reader=lambda pid: 55.0,
            exists=lambda pid: True,
            occupancy_prober=lambda: [{"pid": 4242, "uuid": self._UUID}],
            clock=_CLK)
        self.assertEqual(r["resolved"], "unknown")   # 缺现场 identity→unknown
        # 齐 observed_identity 后晋升
        r = launch_txn.resolve_pending(
            s, resource_key=self._KEY, root="/rA", instance_id="i",
            generation=1, holder={"pid": 4242, "start_time": 55.0},
            liveness=lambda h: "alive", stat_reader=lambda pid: 55.0,
            exists=lambda pid: True,
            occupancy_prober=lambda: [{"pid": 4242, "uuid": self._UUID}],
            expected_fingerprint="0123456789abcdef",
            observed_identity=dict(self._OBS_ID), clock=_CLK)
        self.assertEqual(r["state"], "lease", r)   # 晋升返回 lease 行

    def test_resolve_alive_no_occupancy_face_unknown(self):
        # 复核①：缺现场占用证据（prober 缺/None/空行集）→ unknown
        s = _state(self._tmp)
        self._seed_pending_with_row_holder(s)
        before = _ledger_bytes(s)
        for prober in (None, lambda: None, lambda: []):
            kw = dict(resource_key="k", root="/rA", instance_id="i",
                      generation=1,
                      holder={"pid": 4242, "start_time": 55.0},
                      liveness=lambda h: "alive",
                      stat_reader=lambda pid: 55.0, exists=lambda pid: True,
                      clock=_CLK)
            if prober is not None:
                kw["occupancy_prober"] = prober
            r = launch_txn.resolve_pending(s, **kw)
            self.assertEqual(r["resolved"], "unknown", prober)
        self.assertEqual(_ledger_bytes(s), before)

    def test_reconcile_alive_external_occupancy_unknown(self):
        # 复核①：reconcile alive 面同源——外部 compute PID→unknown 非 busy
        s = _state(self._tmp)
        host_leases.reserve(s, root="/rA", resource_key="k",
                            instance_id="i", port=1, generation=1,
                            clock=_CLK)          # TTL 过期预留行
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(
            s, "k", holder={"pid": 4242, "start_time": 1.0},
            liveness=lambda h: "alive",
            stat_reader=lambda pid: 1.0, exists=lambda pid: True,
            occupancy_prober=lambda: [{"pid": 9999, "uuid": "u"}],
            clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

    def test_resolve_observed_identity_missing_keeps_block(self):
        # R4c-a 修复②：identity 无独立现核（observed_identity 缺省 None）
        # → unknown 保留（账面自证不构成回收证据）
        s = _state(self._tmp)
        self._seed_pending_with_row_holder(s)
        before = _ledger_bytes(s)
        r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                       instance_id="i", generation=1,
                                       holder={"pid": 4242, "start_time": 55.0},
                                       liveness=lambda h: "exited",
                                       stat_reader=lambda pid: 55.0,
                                       exists=lambda pid: False,
                                       occupancy_prober=lambda: [],
                                       resource_probes=[
                                           {"source": "port_check",
                                            "free": True},
                                           {"source": "proc_scan",
                                            "free": True}],
                                       clock=_CLK)
        self.assertEqual(r["resolved"], "unknown")
        self.assertTrue(any("identity" in x for x in r.get("reasons", [])), r)
        self.assertEqual(_ledger_bytes(s), before)

    def test_resolve_resource_unknown_keeps_block(self):
        # R4c-a 负例：exited+资源 unknown（探针缺/单探针）→ 保留零写
        s = _state(self._tmp)
        self._seed_pending(s)
        before = _ledger_bytes(s)
        r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                       instance_id="i", generation=1,
                                       holder={"pid": 4242, "start_time": 55.0},
                                       liveness=lambda h: "exited",
                                       stat_reader=lambda pid: 55.0,
                                       exists=lambda pid: False,
                                       occupancy_prober=lambda: [],
                                       resource_probes={"port": True},
                                       clock=_CLK)
        self.assertEqual(r["resolved"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

    def _seed_pending_with_row_holder(self, s, pid=4242, st=55.0,
                                      key="k"):
        # TTL 迟到 commit→pending_verify+行内 holder 白名单持久化
        host_leases.reserve(s, root="/rA", resource_key=key,
                            instance_id="i", port=1, generation=1,
                            clock=_CLK)
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.commit(s, root="/rA", resource_key=key,
                               instance_id="i", generation=1,
                               holder={"pid": pid, "start_time": st},
                               clock=lambda: 2000.0)

    def test_resolve_explicit_holder_pid_conflict_refused(self):
        # Mac 8200193721：holder 证据绑定待回收行——显式与有效行内 holder
        # PID 冲突=零写零信号（不得借无关已退出对象删行内旧 holder 的行）
        s = _state(self._tmp)
        self._seed_pending_with_row_holder(s)
        before = _ledger_bytes(s)
        r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                       instance_id="i", generation=1,
                                       holder={"pid": 9999, "start_time": 55.0},
                                       liveness=lambda h: "exited",
                                       stat_reader=lambda pid: 55.0,
                                       exists=lambda pid: False,
                                       occupancy_prober=lambda: [],
                                       resource_probes=[
                                           {"source": "a", "free": True},
                                           {"source": "b", "free": True}],
                                       expected_fingerprint="0123456789abcdef",
                                       observed_identity=dict(self._OBS_ID),
                                       clock=_CLK)
        self.assertEqual(r["resolved"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)
        row = host_leases.lookup(s, "k")
        self.assertEqual(row["state"], "pending_verify")
        self.assertEqual(row["holder"]["pid"], 4242)   # 行内 holder 未动

    def test_resolve_explicit_holder_start_time_conflict_refused(self):
        # 同面：start_time 冲突（PID 同）必拒
        s = _state(self._tmp)
        self._seed_pending_with_row_holder(s)
        before = _ledger_bytes(s)
        r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                       instance_id="i", generation=1,
                                       holder={"pid": 4242, "start_time": 66.0},
                                       liveness=lambda h: "exited",
                                       stat_reader=lambda pid: 66.0,
                                       exists=lambda pid: False,
                                       occupancy_prober=lambda: [],
                                       resource_probes=[
                                           {"source": "a", "free": True},
                                           {"source": "b", "free": True}],
                                       expected_fingerprint="0123456789abcdef",
                                       observed_identity=dict(self._OBS_ID),
                                       clock=_CLK)
        self.assertEqual(r["resolved"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

    def test_reconcile_explicit_holder_conflict_refused(self):
        # reconcile 同面：显式 holder 与行内 holder 冲突→unknown 零写
        s = _state(self._tmp)
        self._seed_pending_with_row_holder(s)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(
            s, "k", holder={"pid": 9999, "start_time": 55.0},
            liveness=lambda h: "exited",
            stat_reader=lambda pid: 55.0, exists=lambda pid: False,
            occupancy_prober=lambda: [],
            resource_probes=[{"source": "a", "free": True},
                             {"source": "b", "free": True}],
            expected_fingerprint="0123456789abcdef",
            observed_identity=dict(self._OBS_ID),
            clock=_CLK)
        self.assertEqual(r["decision"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

    def test_resolve_explicit_holder_matching_row_reclaims(self):
        # 组合正例：显式=行内（PID/start_time 一致）+资源齐+identity 现核
        # → reclaimed（绑定成立不误伤）
        s = _state(self._tmp)
        self._seed_pending_with_row_holder(s, key=self._KEY)
        r = launch_txn.resolve_pending(
            s, resource_key=self._KEY, root="/rA", instance_id="i",
            generation=1, holder={"pid": 4242, "start_time": 55.0},
            liveness=lambda h: "exited", stat_reader=lambda pid: 55.0,
            exists=lambda pid: False, occupancy_prober=lambda: [],
            resource_probes=[{"source": "a", "free": True},
                             {"source": "b", "free": True}],
            expected_fingerprint="0123456789abcdef",
            observed_identity=dict(self._OBS_ID), clock=_CLK)
        self.assertEqual(r["resolved"], "reclaimed", r)

    def test_alive_occupancy_uuid_card_binding(self):
        # Mac 第三头①：alive 占用核保留并校验目标资源 UUID——同 PID 错卡
        # （holder 实际在卡 B、identity 目标卡 A）不得 lease/busy；同卡过
        _GPU_A = "GPU-aaaa0000-0000-0000-0000-00000000000a"
        _GPU_B = "GPU-bbbb0000-0000-0000-0000-00000000000b"

        def _seed(s, key):
            host_leases.reserve(s, root="/rA", resource_key=key,
                                instance_id="i", port=1, generation=1,
                                clock=_CLK)
            with self.assertRaises(host_leases.LeaseConflict):
                host_leases.commit(s, root="/rA", resource_key=key,
                                   instance_id="i", generation=1,
                                   holder={"pid": 4242, "start_time": 55.0},
                                   clock=lambda: 2000.0)

        obs = {"instance_id": "i", "generation": 1, "port": 1,
               "config_fingerprint": "0123456789abcdef"}
        for entry in ("resolve", "reconcile"):
            # 同 PID 错卡 → 拒
            s = _state(self._tmp + f"/card-{entry}-wrong")
            _seed(s, f"gpu:{_GPU_A}")
            obs_wrong = {**obs, "device_key": f"gpu:{_GPU_A}"}
            if entry == "resolve":
                r = launch_txn.resolve_pending(
                    s, resource_key=f"gpu:{_GPU_A}", root="/rA",
                    instance_id="i", generation=1,
                    holder={"pid": 4242, "start_time": 55.0},
                    liveness=lambda h: "alive",
                    stat_reader=lambda pid: 55.0, exists=lambda pid: True,
                    occupancy_prober=lambda: [{"pid": 4242,
                                               "uuid": _GPU_B}],
                    expected_fingerprint="0123456789abcdef",
                    observed_identity=obs_wrong, clock=_CLK)
                self.assertEqual(r["resolved"], "unknown", entry)
            else:
                r = launch_txn.reconcile_pending(
                    s, f"gpu:{_GPU_A}",
                    holder={"pid": 4242, "start_time": 55.0},
                    liveness=lambda h: "alive",
                    stat_reader=lambda pid: 55.0, exists=lambda pid: True,
                    occupancy_prober=lambda: [{"pid": 4242,
                                               "uuid": _GPU_B}],
                    expected_fingerprint="0123456789abcdef",
                    observed_identity=obs_wrong,
                    clock=lambda: 2000.0)
                self.assertEqual(r["decision"], "unknown", entry)
            # 同卡 → 通过占用面（resolve 晋升/reconcile busy）
            s = _state(self._tmp + f"/card-{entry}-right")
            _seed(s, f"gpu:{_GPU_A}")
            obs_right = {**obs, "device_key": f"gpu:{_GPU_A}"}
            if entry == "resolve":
                r = launch_txn.resolve_pending(
                    s, resource_key=f"gpu:{_GPU_A}", root="/rA",
                    instance_id="i", generation=1,
                    holder={"pid": 4242, "start_time": 55.0},
                    liveness=lambda h: "alive",
                    stat_reader=lambda pid: 55.0, exists=lambda pid: True,
                    occupancy_prober=lambda: [{"pid": 4242,
                                               "uuid": _GPU_A}],
                    expected_fingerprint="0123456789abcdef",
                    observed_identity=obs_right, clock=_CLK)
                self.assertEqual(r["state"], "lease", entry)
            else:
                r = launch_txn.reconcile_pending(
                    s, f"gpu:{_GPU_A}",
                    holder={"pid": 4242, "start_time": 55.0},
                    liveness=lambda h: "alive",
                    stat_reader=lambda pid: 55.0, exists=lambda pid: True,
                    occupancy_prober=lambda: [{"pid": 4242,
                                               "uuid": _GPU_A}],
                    expected_fingerprint="0123456789abcdef",
                    observed_identity=obs_right,
                    clock=lambda: 2000.0)
                self.assertEqual(r["decision"], "busy", entry)

    def test_alive_mixed_cards_refused_both_entries(self):
        # F4 486e3e1 复核①：holder 同 PID 混合目标卡+他卡行——两入口均拒
        #（mine 全行 UUID 均属目标卡；resolve/reconcile 同构）
        GA = "GPU-aaaa0000-0000-0000-0000-00000000000a"
        GB = "GPU-bbbb0000-0000-0000-0000-00000000000b"
        K = "gpu:" + GA
        obs = {"instance_id": "i", "generation": 1, "port": 1,
               "config_fingerprint": "0123456789abcdef",
               "device_key": K}

        def _seed(s):
            host_leases.reserve(s, root="/rA", resource_key=K,
                                instance_id="i", port=1, generation=1,
                                clock=_CLK)
            with self.assertRaises(host_leases.LeaseConflict):
                host_leases.commit(s, root="/rA", resource_key=K,
                                   instance_id="i", generation=1,
                                   holder={"pid": 4242, "start_time": 55.0},
                                   clock=lambda: 2000.0)

        s = _state(self._tmp + "/mixed-resolve")
        _seed(s)
        before = _ledger_bytes(s)
        r = launch_txn.resolve_pending(
            s, resource_key=K, root="/rA", instance_id="i", generation=1,
            holder={"pid": 4242, "start_time": 55.0},
            liveness=lambda h: "alive", stat_reader=lambda pid: 55.0,
            exists=lambda pid: True,
            occupancy_prober=lambda: [{"pid": 4242, "uuid": GA},
                                      {"pid": 4242, "uuid": GB}],
            expected_fingerprint="0123456789abcdef",
            observed_identity=obs, clock=_CLK)
        self.assertEqual(r["resolved"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

        s = _state(self._tmp + "/mixed-reconcile")
        _seed(s)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(
            s, K, holder={"pid": 4242, "start_time": 55.0},
            liveness=lambda h: "alive", stat_reader=lambda pid: 55.0,
            exists=lambda pid: True,
            occupancy_prober=lambda: [{"pid": 4242, "uuid": GA},
                                      {"pid": 4242, "uuid": GB}],
            expected_fingerprint="0123456789abcdef",
            observed_identity=obs, clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

    def test_alive_invalid_target_uuid_refused_both_entries(self):
        # 整体层 8203178145②/Mac 8203271649：resource_key 非法 UUID
        #（gpu:not-a-uuid）+同文观测——_same_uuid 同文不构成合法设备证据，
        # is_valid_device_uuid 先行——两入口均 unknown
        for entry in ("resolve", "reconcile"):
            s = _state(self._tmp + f"/bad-uuid-{entry}")
            host_leases.reserve(s, root="/rA", resource_key="gpu:not-a-uuid",
                                instance_id="i", port=1, generation=1,
                                clock=_CLK)
            with self.assertRaises(host_leases.LeaseConflict):
                host_leases.commit(s, root="/rA",
                                   resource_key="gpu:not-a-uuid",
                                   instance_id="i", generation=1,
                                   holder={"pid": 4242, "start_time": 55.0},
                                   clock=lambda: 2000.0)
            obs = {"instance_id": "i", "generation": 1, "port": 1,
                   "config_fingerprint": "0123456789abcdef",
                   "device_key": "gpu:not-a-uuid"}
            if entry == "resolve":
                r = launch_txn.resolve_pending(
                    s, resource_key="gpu:not-a-uuid", root="/rA",
                    instance_id="i", generation=1,
                    holder={"pid": 4242, "start_time": 55.0},
                    liveness=lambda h: "alive",
                    stat_reader=lambda pid: 55.0, exists=lambda pid: True,
                    occupancy_prober=lambda: [{"pid": 4242,
                                               "uuid": "not-a-uuid"}],
                    expected_fingerprint="0123456789abcdef",
                    observed_identity=obs, clock=_CLK)
                self.assertEqual(r["resolved"], "unknown", entry)
            else:
                r = launch_txn.reconcile_pending(
                    s, "gpu:not-a-uuid",
                    holder={"pid": 4242, "start_time": 55.0},
                    liveness=lambda h: "alive",
                    stat_reader=lambda pid: 55.0, exists=lambda pid: True,
                    occupancy_prober=lambda: [{"pid": 4242,
                                               "uuid": "not-a-uuid"}],
                    expected_fingerprint="0123456789abcdef",
                    observed_identity=obs,
                    clock=lambda: 2000.0)
                self.assertEqual(r["decision"], "unknown", entry)

    def test_resolve_row_key_mismatch_refused_zero_write(self):
        # Mac 8201542924①：持锁读取后核原行 rec.resource_key 与查找键
        # 一致——缺失/不符不得晋升或删行（齐套证据也零写，原账不变）
        for mutate in ("missing", "mismatch"):
            s = _state(self._tmp + "/rk-" + mutate)
            self._seed_pending_with_row_holder(s)
            leases = host_leases._load_leases(s)
            if mutate == "missing":
                leases["k"].pop("resource_key")
            else:
                leases["k"]["resource_key"] = "k-other"
            host_leases._save_leases(s, leases)
            before = _ledger_bytes(s)
            r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                           instance_id="i", generation=1,
                                           holder={"pid": 4242,
                                                   "start_time": 55.0},
                                           liveness=lambda h: "exited",
                                           stat_reader=lambda pid: 55.0,
                                           exists=lambda pid: False,
                                           occupancy_prober=lambda: [],
                                           resource_probes=[
                                               {"source": "a", "free": True},
                                               {"source": "b", "free": True}],
                                           expected_fingerprint="0123456789abcdef",
                                           observed_identity=dict(self._OBS_ID),
                                           clock=_CLK)
            self.assertEqual(r["resolved"], "unknown", mutate)
            self.assertEqual(_ledger_bytes(s), before, mutate)

    def test_reconcile_row_key_mismatch_refused_zero_write(self):
        # Mac 8201542924①：reconcile 同面——原行键不符零写不删
        s = _state(self._tmp)
        self._seed_pending_with_row_holder(s)
        leases = host_leases._load_leases(s)
        leases["k"]["resource_key"] = "k-other"
        host_leases._save_leases(s, leases)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(
            s, "k", holder={"pid": 4242, "start_time": 55.0},
            liveness=lambda h: "exited",
            stat_reader=lambda pid: 55.0, exists=lambda pid: False,
            occupancy_prober=lambda: [],
            resource_probes=[{"source": "a", "free": True},
                             {"source": "b", "free": True}],
            expected_fingerprint="0123456789abcdef",
            observed_identity=dict(self._OBS_ID), clock=_CLK)
        self.assertEqual(r["decision"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

    def test_resolve_prober_crash_and_malformed_keeps_block(self):
        # R4c-a 修复③+Mac 第三头②：prober 异常/畸形统一 unknown 零写——
        # 合法行内 holder 夹具+spy 断言实际到达 reader（非 holder 门先拦）
        for i, prober in enumerate((lambda: [None], lambda: "not-a-list",
                                    lambda: [{"pid": "x", "uuid": "u"}],
                                    lambda: (_ for _ in ()).throw(
                                        OSError("boom")),
                                    lambda: (_ for _ in ()).throw(
                                        RuntimeError("bad")))):
            s2 = _state(self._tmp + f"/probe-{i}")
            self._seed_pending_with_row_holder(s2)
            before = _ledger_bytes(s2)
            calls = {"n": 0}

            def counting_prober(_p=prober):
                calls["n"] += 1
                return _p()

            r = launch_txn.resolve_pending(
                s2, resource_key="k", root="/rA", instance_id="i",
                generation=1, holder={"pid": 4242, "start_time": 55.0},
                liveness=lambda h: "exited",
                stat_reader=lambda pid: 55.0, exists=lambda pid: False,
                occupancy_prober=counting_prober,
                resource_probes=[{"source": "a", "free": True},
                                 {"source": "b", "free": True}],
                expected_fingerprint="0123456789abcdef",
                observed_identity=dict(self._OBS_ID), clock=_CLK)
            self.assertEqual(calls["n"], 1, prober)      # 实际到达 reader
            self.assertEqual(r["resolved"], "unknown", prober)
            self.assertTrue(any("occupancy" in x
                                for x in r.get("reasons", [])), r)
            self.assertEqual(_ledger_bytes(s2), before)

    def test_resolve_liveness_exited_but_holder_doublecore_unknown(self):
        # §5.1 负例：注入 liveness=exited 但 holder 双核不齐（stat_reader
        # 返回不一致→PID 复用 unknown）→ 仍不回收
        s = _state(self._tmp)
        self._seed_pending(s)
        before = _ledger_bytes(s)
        r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                       instance_id="i", generation=1,
                                       holder={"pid": 4242, "start_time": 55.0},
                                       liveness=lambda h: "exited",
                                       stat_reader=lambda pid: 66.0,
                                       exists=lambda pid: True,
                                       occupancy_prober=lambda: [],
                                       resource_probes={"port": True,
                                                        "proc": True},
                                       clock=_CLK)
        self.assertEqual(r["resolved"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

    def test_resolve_unknown_keeps_block_zero_write(self):
        s = _state(self._tmp)
        self._seed_pending(s)
        before = _ledger_bytes(s)
        r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                       instance_id="i", generation=1,
                                       holder={"pid": 4242, "start_time": 5.0},
                                       liveness=lambda h: "unknown", clock=_CLK)
        self.assertEqual(r["resolved"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)
        self.assertEqual(host_leases.lookup(s, "k")["state"], "pending_verify")

    def test_resolve_alive_but_malformed_holder_keeps_block(self):
        # holder 证据形状边界：形状门先于 liveness——畸形入参=无证据，
        # 不调 liveness、不晋升、零写（仅有 PID 不足以核验）
        s = _state(self._tmp)
        self._seed_pending(s)
        before = _ledger_bytes(s)
        seen = []
        r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                       instance_id="i", generation=1,
                                       holder={"pid": 4242},
                                       liveness=lambda h:
                                       (seen.append(h), "alive")[1], clock=_CLK)
        self.assertEqual(r["resolved"], "unknown")   # 形状门拦截
        self.assertEqual(seen, [])                   # liveness 零调用
        self.assertEqual(_ledger_bytes(s), before)

    def test_resolve_cross_identity_refused_zero_write(self):
        s = _state(self._tmp)
        self._seed_pending(s)
        before = _ledger_bytes(s)
        with self.assertRaises(LeaseConflict):
            launch_txn.resolve_pending(s, resource_key="k", root="/rB",
                                       instance_id="i", generation=1,
                                       holder={"pid": 4242, "start_time": 5.0},
                                       liveness=lambda h: "alive", clock=_CLK)
        self.assertEqual(_ledger_bytes(s), before)


class ReconcilePendingTest(_TmpDirTestCase):
    """他根核验面（K04：持锁进程 SIGKILL 后另一根进入核验）：expired 预留/
    待核验按现场三态——alive busy / exited 回收 / unknown 保留；活跃预留与
    租约恒 busy；全部零 credential。"""

    def _seed_expired_reserved(self, s):
        host_leases.reserve(s, root="/rA", resource_key="k", instance_id="i",
                            port=1, generation=1, clock=_CLK)  # expires 1300

    def test_expired_reserved_alive_busy_zero_write(self):
        # R4c-a 修复④：alive/busy 面同源——双核一致才 busy（reader 齐）
        s = _state(self._tmp)
        host_leases.reserve(s, root="/rA", resource_key=self._KEY,
                            instance_id="i", port=1, generation=1,
                            clock=_CLK)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(
            s, self._KEY, holder={"pid": 4242, "start_time": 1.0},
            liveness=lambda h: "alive",
            stat_reader=lambda pid: 1.0, exists=lambda pid: True,
            occupancy_prober=lambda: [{"pid": 4242, "uuid": self._UUID}],
            expected_fingerprint="0123456789abcdef",
            observed_identity=dict(self._OBS_ID),
            clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "busy", r)
        self.assertEqual(_ledger_bytes(s), before)

    def test_reconcile_alive_missing_reader_unknown(self):
        # R4c-a 修复④：reconcile 缺 reader → unknown（非 busy）
        s = _state(self._tmp)
        self._seed_expired_reserved(s)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(
            s, "k", holder={"pid": 4242, "start_time": 1.0},
            liveness=lambda h: "alive", clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

    def test_expired_reserved_exited_single_evidence_keeps(self):
        # R4c-a RED 迁移：reconcile exited 单证据不再删行（缺 reader=unknown）
        s = _state(self._tmp)
        self._seed_expired_reserved(s)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(
            s, "k", holder={"pid": 4242, "start_time": 1.0},
            liveness=lambda h: "exited", clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)
        self.assertEqual(host_leases.lookup(s, "k")["state"], "reserved")

    _OBS_ID = {"instance_id": "i", "generation": 1,
               "device_key": "gpu:GPU-cccc0000-0000-0000-0000-00000000000c",
               "port": 1, "config_fingerprint": "0123456789abcdef"}
    _KEY = "gpu:GPU-cccc0000-0000-0000-0000-00000000000c"
    _UUID = "GPU-cccc0000-0000-0000-0000-00000000000c"

    def test_expired_reserved_full_verifier_reclaims(self):
        # R4c-a 正例（复核②迁移：行内 holder 在案为绑定基）：三证据齐+
        # identity 现核 → reclaimed
        s = _state(self._tmp)
        host_leases.reserve(s, root="/rA", resource_key=self._KEY,
                            instance_id="i", port=1, generation=1,
                            clock=_CLK)
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.commit(s, root="/rA", resource_key=self._KEY,
                               instance_id="i", generation=1,
                               holder={"pid": 4242, "start_time": 1.0},
                               clock=lambda: 2000.0)   # TTL→pending+holder
        r = launch_txn.reconcile_pending(
            s, self._KEY, holder={"pid": 4242, "start_time": 1.0},
            liveness=lambda h: "exited",
            stat_reader=lambda pid: 1.0, exists=lambda pid: False,
            occupancy_prober=lambda: [],
            resource_probes=[{"source": "port_check", "free": True},
                             {"source": "proc_scan", "free": True}],
            expected_fingerprint="0123456789abcdef",
            observed_identity=dict(self._OBS_ID),
            clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "reclaimed", r)
        self.assertIsNone(host_leases.lookup(s, self._KEY))
        row = host_leases.reserve(s, root="/rA", resource_key=self._KEY,
                                  instance_id="i", port=1, generation=2,
                                  clock=_CLK)
        self.assertEqual(row["state"], "reserved")

    def test_reconcile_observed_identity_missing_keeps(self):
        # R4c-a 修复②：reconcile identity 无独立现核 → unknown 保留
        s = _state(self._tmp)
        self._seed_expired_reserved(s)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(
            s, "k", holder={"pid": 4242, "start_time": 1.0},
            liveness=lambda h: "exited",
            stat_reader=lambda pid: 1.0, exists=lambda pid: False,
            occupancy_prober=lambda: [],
            resource_probes=[{"source": "port_check", "free": True},
                             {"source": "proc_scan", "free": True}],
            clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

    def test_reconcile_prober_crash_and_malformed_keeps(self):
        # R4c-a 修复③+Mac 第三头②：reconcile reader 边界——row holder
        # 夹具+spy 到达断言（unknown reason=occupancy 不可观测，原账不变）
        for i, prober in enumerate((lambda: [None],
                                    lambda: (_ for _ in ()).throw(
                                        RuntimeError("bad")))):
            s = _state(self._tmp + f"/r-{i}")
            host_leases.reserve(s, root="/rA", resource_key=self._KEY,
                                instance_id="i", port=1, generation=1,
                                clock=_CLK)
            with self.assertRaises(host_leases.LeaseConflict):
                host_leases.commit(s, root="/rA", resource_key=self._KEY,
                                   instance_id="i", generation=1,
                                   holder={"pid": 4242, "start_time": 1.0},
                                   clock=lambda: 2000.0)  # TTL→pending+holder
            before = _ledger_bytes(s)
            calls = {"n": 0}

            def counting_prober(_p=prober):
                calls["n"] += 1
                return _p()

            r = launch_txn.reconcile_pending(
                s, self._KEY, holder={"pid": 4242, "start_time": 1.0},
                liveness=lambda h: "exited",
                stat_reader=lambda pid: 1.0, exists=lambda pid: False,
                occupancy_prober=counting_prober,
                resource_probes=[{"source": "a", "free": True},
                                 {"source": "b", "free": True}],
                observed_identity=dict(self._OBS_ID),
                expected_fingerprint="0123456789abcdef",
                clock=lambda: 2000.0)
            self.assertEqual(calls["n"], 1, prober)      # 实际到达 reader
            self.assertEqual(r["decision"], "unknown", prober)
            # F4 486e3e1 复核②：原因断言——verifier unknown 非 前置门伪绿
            self.assertEqual(r.get("reason"),
                             "reclaim_verifier_not_satisfied", prober)
            self.assertTrue(any("occupancy" in x
                                for x in r.get("reasons", [])), prober)
            self.assertEqual(_ledger_bytes(s), before)

    def test_reconcile_alive_doublecore_mismatch_unknown(self):
        # R4c-a 修复④：reconcile alive/busy 面同源——双核不齐 → unknown
        #（非 busy，不构成在跑证据）
        s = _state(self._tmp)
        self._seed_expired_reserved(s)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(
            s, "k", holder={"pid": 4242, "start_time": 1.0},
            liveness=lambda h: "alive",
            stat_reader=lambda pid: 66.0, exists=lambda pid: True,
            clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

    def test_reconcile_alive_doublecore_match_busy(self):
        # R4c-a 修复④+复核①：reconcile 双核一致+现场 identity match → busy
        s = _state(self._tmp)
        host_leases.reserve(s, root="/rA", resource_key=self._KEY,
                            instance_id="i", port=1, generation=1,
                            clock=_CLK)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(
            s, self._KEY, holder={"pid": 4242, "start_time": 1.0},
            liveness=lambda h: "alive",
            stat_reader=lambda pid: 1.0, exists=lambda pid: True,
            occupancy_prober=lambda: [{"pid": 4242, "uuid": self._UUID}],
            expected_fingerprint="0123456789abcdef",
            observed_identity=dict(self._OBS_ID),
            clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "busy", r)
        self.assertEqual(_ledger_bytes(s), before)

    def test_reconcile_alive_identity_missing_or_mismatch_unknown(self):
        # F4 8201321800①两入口：reconcile alive 现场身份缺失/不符→
        # unknown 非 busy（同代现场 identity 同核）
        for mutate in ("missing", "mismatch"):
            s = _state(self._tmp + "/ai-" + mutate)
            host_leases.reserve(s, root="/rA", resource_key="k",
                                instance_id="i", port=1, generation=1,
                                clock=_CLK)
            before = _ledger_bytes(s)
            kw = dict(holder={"pid": 4242, "start_time": 1.0},
                      liveness=lambda h: "alive",
                      stat_reader=lambda pid: 1.0, exists=lambda pid: True,
                      occupancy_prober=lambda: [{"pid": 4242, "uuid": "u"}],
                      expected_fingerprint="0123456789abcdef",
                      clock=lambda: 2000.0)
            if mutate == "mismatch":
                kw["observed_identity"] = {**self._OBS_ID, "generation": 3}
            r = launch_txn.reconcile_pending(s, "k", **kw)
            self.assertEqual(r["decision"], "unknown", mutate)
            self.assertEqual(_ledger_bytes(s), before, mutate)

    def test_resolve_alive_identity_mismatch_refused(self):
        # 复核①两入口（resolve 面）：现场身份不符→unknown 零写
        s = _state(self._tmp)
        host_leases.reserve(s, root="/rA", resource_key="k",
                            instance_id="i", port=1, generation=1,
                            clock=_CLK)
        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.commit(s, root="/rA", resource_key="k",
                               instance_id="i", generation=1,
                               holder={"pid": 4242, "start_time": 55.0},
                               clock=lambda: 2000.0)   # TTL→pending+holder
        before = _ledger_bytes(s)
        r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                       instance_id="i", generation=1,
                                       holder={"pid": 4242, "start_time": 55.0},
                                       liveness=lambda h: "alive",
                                       stat_reader=lambda pid: 55.0,
                                       exists=lambda pid: True,
                                       occupancy_prober=lambda: [
                                           {"pid": 4242, "uuid": "u"}],
                                       expected_fingerprint="0123456789abcdef",
                                       observed_identity={**self._OBS_ID,
                                                          "generation": 3},
                                       clock=_CLK)
        self.assertEqual(r["resolved"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

    def test_pending_verify_exited_reclaimed(self):
        s = _state(self._tmp)

        def launcher(ctx):
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            launch_txn.launch(s, root="/rA", resource_key="k",
                              instance_id="i", port=1, generation=1,
                              launcher=launcher, clock=_CLK)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(s, "k",
                                         holder={"pid": 4242, "start_time": 1.0},
                                         liveness=lambda h: "exited",
                                         clock=lambda: 2000.0)
        # R4c-a RED 迁移：exited 单证据不再删行（缺 reader=unknown 保留）
        self.assertEqual(r["decision"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)
        self.assertEqual(host_leases.lookup(s, "k")["state"], "pending_verify")

    def test_pending_verify_unknown_keeps_zero_write(self):
        s = _state(self._tmp)

        def launcher(ctx):
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            launch_txn.launch(s, root="/rA", resource_key="k",
                              instance_id="i", port=1, generation=1,
                              launcher=launcher, clock=_CLK)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(
            s, "k", holder={"pid": 4242, "start_time": 5.0},
            liveness=lambda h: "unknown", clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "unknown")
        self.assertEqual(_ledger_bytes(s), before)

    def test_active_reservation_is_busy_zero_write(self):
        s = _state(self._tmp)
        self._seed_expired_reserved(s)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(
            s, "k", holder=None, liveness=lambda h: "exited",
            clock=lambda: 1001.0)  # 未过期——即便现场报 exited 也不回收
        self.assertEqual(r["decision"], "busy")
        self.assertEqual(_ledger_bytes(s), before)

    def test_lease_row_is_busy_zero_write(self):
        s = _state(self._tmp)
        launch_txn.launch(s, root="/rA", resource_key="k", instance_id="i",
                          port=1, generation=1, launcher=_ok_launcher,
                          clock=_CLK)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(s, "k", holder=None,
                                         liveness=lambda h: "exited",
                                         clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "busy")
        self.assertEqual(_ledger_bytes(s), before)

    def test_no_record(self):
        s = _state(self._tmp)
        r = launch_txn.reconcile_pending(s, "k", holder=None,
                                         liveness=lambda h: "exited",
                                         clock=_CLK)
        self.assertEqual(r["decision"], "no_record")


class InstanceIdentityTest(_TmpDirTestCase):
    """实例身份/配置指纹/运行代（plan.md:51）：指纹与 engines._spec_fp 同源
    （canonical json sha256 前 16 位）；记录持久化（原子写、损坏拒绝）。"""

    def test_fingerprint_matches_engine_spec_fp_form(self):
        from atlasfabric_gateway.engines import _spec_fp
        spec = {"b": 1, "a": {"d": [1, 2], "c": "x"}, "e": None}
        self.assertEqual(launch_txn.canonical_fingerprint(spec), _spec_fp(spec))
        self.assertEqual(
            launch_txn.canonical_fingerprint({"a": 1, "b": 2}),
            launch_txn.canonical_fingerprint({"b": 2, "a": 1}))  # 键序无关
        self.assertNotEqual(
            launch_txn.canonical_fingerprint(spec),
            launch_txn.canonical_fingerprint({"b": 2, "a": spec["a"]}))

    def test_instance_record_roundtrip_and_shape(self):
        rec = launch_txn.new_instance_record("fp01", clock=_CLK)
        self.assertEqual(rec["generation"], 1)
        self.assertEqual(len(rec["instance_id"]), 32)
        p = os.path.join(self._tmp, "inst.json")
        launch_txn.save_instance_record(p, rec)
        self.assertEqual(launch_txn.load_instance_record(p), rec)

    def test_load_missing_none_and_corrupt_refused(self):
        p = os.path.join(self._tmp, "inst.json")
        self.assertIsNone(launch_txn.load_instance_record(p))
        with open(p, "w", encoding="utf-8") as f:
            f.write("{corrupt")
        bad = open(p, "rb").read()
        with self.assertRaises(launch_txn.InstanceRecordUnusable):
            launch_txn.load_instance_record(p)
        self.assertEqual(open(p, "rb").read(), bad)

    def test_load_instance_record_required_fields(self):
        # 追加票⑤（8195600399④）：必填字段校验——缺/空/类型非法 →
        # InstanceRecordUnusable（原件字节不变），不产出半身记录
        rec = launch_txn.new_instance_record("fp01", clock=_CLK)
        p = os.path.join(self._tmp, "ok.json")
        launch_txn.save_instance_record(p, rec)
        self.assertEqual(launch_txn.load_instance_record(p), rec)
        bad_values = [
            ("instance_id", ""), ("instance_id", 5), ("instance_id", None),
            ("generation", 0), ("generation", -1), ("generation", True),
            ("generation", "1"), ("config_fingerprint", ""), 
            ("config_fingerprint", 9), ("config_fingerprint", None),
            ("created_at", "x"), ("created_at", None), ("created_at", True),
            ("updated_at", "x"), ("updated_at", None), ("updated_at", True),
        ]
        for i, (field, bad) in enumerate(bad_values):
            p2 = os.path.join(self._tmp, f"bad{i}.json")
            launch_txn.save_instance_record(p2, {**rec, field: bad})
            raw = open(p2, "rb").read()
            with self.assertRaises(
                    launch_txn.InstanceRecordUnusable,
                    msg=f"{field}={bad!r} 应拒"):
                launch_txn.load_instance_record(p2)
            self.assertEqual(open(p2, "rb").read(), raw)   # 原件不变

    def test_bump_generation_returns_new_record(self):
        rec = launch_txn.new_instance_record("fp01", clock=_CLK)
        rec2 = launch_txn.bump_generation(rec, fingerprint="fp02",
                                          clock=lambda: 2000.0)
        self.assertEqual(rec2["generation"], 2)
        self.assertEqual(rec2["config_fingerprint"], "fp02")
        self.assertEqual(rec["generation"], 1)  # 原件不可变

    def test_save_bare_filename_writes_without_dir_side_effect(self):
        # Mac 票 8178517219 nit：裸文件名不触发 makedirs("")/chmod cwd
        import os as _os
        rec = launch_txn.new_instance_record("fp01", clock=_CLK)
        cwd = _os.getcwd()
        try:
            _os.chdir(self._tmp)
            launch_txn.save_instance_record("inst-bare.json", rec)
            self.assertEqual(launch_txn.load_instance_record(
                _os.path.join(self._tmp, "inst-bare.json")), rec)
        finally:
            _os.chdir(cwd)


class CommitTtlFinalHopTest(_TmpDirTestCase):
    """补充票③①（8197775877）：TTL 判定为晋升前最后一跳——validator
    自身耗时（docker inspect 等）跨 expires_at 不得仍晋升 lease。"""

    def test_commit_ttl_rechecked_after_validator(self):
        t = {"now": 1000.0}
        clock = lambda: t["now"]  # noqa: E731
        state_dir = os.path.join(self._tmp, "lease")
        host_leases.reserve(state_dir, root="/r", resource_key="gpu:X",
                            instance_id="i1", port=1, generation=1,
                            clock=clock, ttl_s=50.0)     # expires_at=1050

        def slow_validator():
            t["now"] = 1100.0            # validator 耗时跨 TTL
            return True

        with self.assertRaises(host_leases.LeaseConflict):
            host_leases.commit(state_dir, root="/r", resource_key="gpu:X",
                               instance_id="i1", generation=1,
                               holder={"pid": 4242, "start_time": 999.0},
                               clock=clock, commit_validator=slow_validator)
        row = host_leases.lookup(state_dir, "gpu:X")
        self.assertEqual(row["state"], "pending_verify")
        self.assertEqual(row.get("pending_reason"), "late_commit_after_ttl")


class CleanupExceptionMaskingTest(_TmpDirTestCase):
    """分段票 8178444674①：清理路径失败不得顶替 launcher 原始异常——原异常
    类型与 traceback 保留，清理失败只附加（__notes__）；改不动的行保留
    （仍阻断），绝不因清理失败转回收或清除占用。"""

    def test_cancel_ledger_failure_does_not_mask_launch_not_started(self):
        from unittest import mock
        s = _state(self._tmp)
        real_load = host_leases._load_leases
        calls = []

        def flaky_load(sd):
            calls.append(1)
            if len(calls) >= 2:      # launch 自身 reserve 的读放行，cancel 的读炸
                raise host_leases.LedgerUnusable("boom")
            return real_load(sd)

        def launcher(ctx):
            raise launch_txn.LaunchNotStarted("未创建")

        with mock.patch.object(host_leases, "_load_leases", flaky_load):
            with self.assertRaises(launch_txn.LaunchNotStarted) as cm:
                launch_txn.launch(s, root="/rA", resource_key="k",
                                  instance_id="i", port=1, generation=1,
                                  launcher=launcher, clock=_CLK)
        self.assertTrue(any("撤销" in n
                            for n in getattr(cm.exception, "__notes__", [])))
        # 原行保留（改不动即保留阻断，不转回收）
        self.assertEqual(host_leases.lookup(s, "k")["state"], "reserved")

    def test_mark_pending_ledger_failure_does_not_mask_post_spawn_error(self):
        from unittest import mock
        s = _state(self._tmp)
        real_load = host_leases._load_leases
        calls = []

        def flaky_load(sd):
            calls.append(1)
            if len(calls) >= 2:      # reserve 的读放行，mark 的读炸
                raise host_leases.LedgerUnusable("boom")
            return real_load(sd)

        def launcher(ctx):
            raise RuntimeError("健康检查超时")

        with mock.patch.object(host_leases, "_load_leases", flaky_load):
            with self.assertRaises(RuntimeError):
                launch_txn.launch(s, root="/rA", resource_key="k",
                                  instance_id="i", port=1, generation=1,
                                  launcher=launcher, clock=_CLK)
        # 原行保留（仍阻断）
        self.assertEqual(host_leases.lookup(s, "k")["state"], "reserved")

    def test_mark_lock_busy_does_not_mask_post_spawn_error(self):
        from unittest import mock
        s = _state(self._tmp)
        real_acquire = host_leases.acquire_decision_lock
        calls = []

        def flaky_acquire(sd, **kw):
            calls.append(1)
            if len(calls) >= 2:      # reserve 的取锁放行，mark 的取锁忙
                raise host_leases.OwnershipBusy("busy")
            return real_acquire(sd, **kw)

        def launcher(ctx):
            raise RuntimeError("健康检查超时")

        with mock.patch.object(host_leases, "acquire_decision_lock",
                               flaky_acquire):
            with self.assertRaises(RuntimeError):
                launch_txn.launch(s, root="/rA", resource_key="k",
                                  instance_id="i", port=1, generation=1,
                                  launcher=launcher, clock=_CLK)
        self.assertEqual(host_leases.lookup(s, "k")["state"], "reserved")


class EvidenceGateTest(_TmpDirTestCase):
    """分段票 8178444674②收严：证据形状门先于 liveness——无有效证据（无
    入参且行内无/畸形 holder）=unknown 零写，**不调 liveness**（注入判定
    也不得无证据回收，任意行内值不交 os.kill）。"""

    def test_reconcile_without_evidence_never_calls_liveness_or_reclaims(self):
        s = _state(self._tmp)

        def launcher(ctx):
            raise RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            launch_txn.launch(s, root="/rA", resource_key="k",
                              instance_id="i", port=1, generation=1,
                              launcher=launcher, clock=_CLK)  # 行无 holder
        before = _ledger_bytes(s)
        seen = []
        r = launch_txn.reconcile_pending(
            s, "k", holder=None,
            liveness=lambda h: (seen.append(h), "exited")[1],
            clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "unknown")   # 无证据拒绝回收
        self.assertEqual(seen, [])                   # liveness 零调用
        self.assertEqual(_ledger_bytes(s), before)

    def test_reconcile_malformed_row_holder_is_not_evidence(self):
        from atlasfabric_gateway import host_leases as hl
        s = _state(self._tmp)
        hl.reserve(s, root="/rA", resource_key="k", instance_id="i",
                   port=1, generation=1, clock=_CLK)
        # 手工置畸形 holder 的过期预留行（模拟损坏面：形状门拦截）
        p = __import__("os").path.join(s, "leases.json")
        with open(p, encoding="utf-8") as f:
            data = __import__("json").load(f)
        data["k"]["holder"] = {"pid": 2 ** 40}   # 形外 PID
        with open(p, "w", encoding="utf-8") as f:
            __import__("json").dump(data, f)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(s, "k", holder=None,
                                         clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "unknown")   # 畸形=无证据，零写
        self.assertEqual(_ledger_bytes(s), before)
