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
        s = _state(self._tmp)
        self._seed_pending(s)
        row = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                         instance_id="i", generation=1,
                                         holder={"pid": 4242, "start_time": 55.0},
                                         liveness=lambda h: "alive", clock=_CLK)
        self.assertEqual(row["state"], "lease")
        self.assertEqual(row["holder"], {"pid": 4242, "start_time": 55.0})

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

    def test_resolve_full_verifier_reclaims(self):
        # R4c-a 正例：三证据齐（holder 双核 exited+资源 clear+identity
        # match）→ reclaimed 删行，资源可再预留（回收不改新代）
        s = _state(self._tmp)
        self._seed_pending(s)
        r = launch_txn.resolve_pending(s, resource_key="k", root="/rA",
                                       instance_id="i", generation=1,
                                       holder={"pid": 4242, "start_time": 55.0},
                                       liveness=lambda h: "exited",
                                       stat_reader=lambda pid: 55.0,
                                       exists=lambda pid: False,
                                       occupancy_prober=lambda: [],
                                       resource_probes={"port": True,
                                                        "proc": True},
                                       clock=_CLK)
        self.assertEqual(r["resolved"], "reclaimed", r)
        self.assertIsNone(host_leases.lookup(s, "k"))
        row = host_leases.reserve(s, root="/rA", resource_key="k",
                                  instance_id="i", port=1, generation=2,
                                  clock=_CLK)
        self.assertEqual(row["state"], "reserved")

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
        s = _state(self._tmp)
        self._seed_expired_reserved(s)
        before = _ledger_bytes(s)
        r = launch_txn.reconcile_pending(
            s, "k", holder={"pid": 4242, "start_time": 1.0},
            liveness=lambda h: "alive", clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "busy")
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

    def test_expired_reserved_full_verifier_reclaims(self):
        # R4c-a 正例：reconcile 三证据齐 → reclaimed 删行可再预留
        s = _state(self._tmp)
        self._seed_expired_reserved(s)
        r = launch_txn.reconcile_pending(
            s, "k", holder={"pid": 4242, "start_time": 1.0},
            liveness=lambda h: "exited",
            stat_reader=lambda pid: 1.0, exists=lambda pid: False,
            occupancy_prober=lambda: [],
            resource_probes={"port": True, "proc": True},
            clock=lambda: 2000.0)
        self.assertEqual(r["decision"], "reclaimed", r)
        self.assertIsNone(host_leases.lookup(s, "k"))
        row = host_leases.reserve(s, root="/rA", resource_key="k",
                                  instance_id="i", port=1, generation=2,
                                  clock=_CLK)
        self.assertEqual(row["state"], "reserved")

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
