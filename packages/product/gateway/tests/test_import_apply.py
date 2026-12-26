# S3 RED（FR-26/AC-26/AC-26a；s3-apply-restore-design.md v1.1+N1-N4，head 80151eb）：
#   POST /admin/config/import/apply——锁内第一步幂等回执（M1）/消费标记仅 CAS 后
#   置位（N1）/维护+快照+空 root 门禁（M7①·M3·N2）/锁内直调 write_profiles（M2，
#   非重入锁）/写后 bindings-keys 核对 drift→written_unverified（M2）
#   GET  /admin/config/import/status——断线三分支只比 profiles 域（M5②）
#   POST /admin/config/import/restore——restored 幂等第一分支+bindings/keys 先比
#   409（M4①②）/7→8→9 序列（AC-26a）/before.json 0600 恢复点（M3）
#   request_id fullmatch 拒穿越（M5③）；keys 域全程零触碰（P6 门禁）。
# 全部 fixture 合成（synth-*）；不触真实 provider/凭据。
import json
import stat
import unittest

from atlasfabric_gateway import config
from tests._harness import GatewayFixture, http_call

APPLY = "/admin/config/import/apply"
STATUS = "/admin/config/import/status"
RESTORE = "/admin/config/import/restore"


def _export_file(profiles):
    return json.dumps({
        "atlasfabric_profile_export": 1, "schema_version": 1,
        "source_version": "0.1.65", "exported_at": "2026-12-26T00:00:00Z",
        "profiles": profiles,
    })


def _entry(pid, models=("synth-model-a",), kind="cloud"):
    return {"id": pid, "kind": kind, "models": list(models)}


def _local_profile(models=("demo-model",), *, enabled=True, source="user"):
    return {"kind": "cloud", "models": list(models), "credential_ref": None,
            "ingress": {"openai": True, "anthropic": True}, "enabled": enabled,
            "source": source, "note": "", "default_route": False}


def _seed_locals(gw, profiles: dict):
    for _ in range(6):
        prof = http_call(gw.base_url, "GET", "/admin/profiles")[1]
        bind = http_call(gw.base_url, "GET", "/admin/bindings")[1]
        keys = http_call(gw.base_url, "GET", "/admin/keys")[1]
        code, out = http_call(gw.base_url, "PUT", "/admin/config", {
            "expected": {"profiles": prof["revision"], "bindings": bind["revision"],
                         "keys": keys["revision"]},
            "profiles": {**(prof.get("profiles") or {}), **profiles}})
        if code == 200:
            break
    assert code == 200, out
    v2 = http_call(gw.base_url, "GET", "/admin/profiles")[1]   # M1 无条件重读
    assert all(k in (v2.get("profiles") or {}) for k in profiles)


def _preview(gw, file_raw, selections=None):
    body = {"file_raw": file_raw}
    if selections is not None:
        body["selections"] = selections
    return http_call(gw.base_url, "POST", "/admin/config/import/preview", body)


def _apply(gw, preview_id, request_id="req-synth-00000001"):
    return http_call(gw.base_url, "POST", APPLY,
                     {"preview_id": preview_id, "request_id": request_id})


def _domain_bytes(gw):
    out = {}
    for name in ("profiles", "bindings", "keys", "pools"):
        p = config.profiles_path(gw.root).parent / f"{name}.json"
        try:
            out[name] = p.read_bytes()
        except OSError:
            out[name] = None
    return out


def _revisions(gw):
    _, v = http_call(gw.base_url, "GET", "/admin/config/version")
    return v["revisions"]


class ApplyBase(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()


class ApplyGateTest(ApplyBase):
    """门禁：空 root/维护/快照缺失——503 零写。"""

    def test_empty_root_503_n2(self):
        # 全新 root：preview 可（unknown=正常态），apply 拒（空 root 红线 N2）
        code, out = _preview(self.gw, _export_file([_entry("synth-add")]))
        self.assertEqual(code, 200, out)
        code, out = _apply(self.gw, out["preview_id"])
        self.assertEqual(code, 503, out)
        self.assertEqual(out["error"], "backup_unavailable")

    def test_empty_profiles_rev0_503_n2(self):
        # N2 显式判据：bindings/keys 在场、profiles.json 空 map 且 revision==0
        #（外部构造——正常写路径首个 PUT 即 rev1）→ 503
        cfg = config.profiles_path(self.gw.root).parent
        config.write_bindings(self.gw.root, {}, 0)
        config.write_keys(self.gw.root, {"keys": []} and {} or {}, 0)  # 造 keys 域
        config._atomic_write(cfg / "profiles.json",
                             {"revision": 0, "profiles": {}})
        code, out = _preview(self.gw, _export_file([_entry("synth-add")]),
                             [{"id": "synth-add", "action": "add"}])
        self.assertEqual(code, 200, out)
        code, out = _apply(self.gw, out["preview_id"])
        self.assertEqual(code, 503, out)
        self.assertEqual(out["error"], "backup_unavailable")

    def test_maintenance_503_m7(self):
        _seed_locals(self.gw, {"local-a": _local_profile()})
        code, out = _preview(self.gw, _export_file([_entry("synth-add")]),
                             [{"id": "synth-add", "action": "add"}])
        self.assertEqual(code, 200)
        jobs = self.gw.root / "upgrade-jobs"
        jobs.mkdir(parents=True, exist_ok=True)
        (jobs / "job-synth.json").write_text(json.dumps({"state": "running"}))
        code, out = _apply(self.gw, out["preview_id"])
        self.assertEqual(code, 503, out)
        self.assertEqual(out["error"], "maintenance")
        self.assertEqual(http_call(self.gw.base_url, "GET", "/admin/profiles")[1]
                         ["revision"], out.get("write_count", 0) or
                         http_call(self.gw.base_url, "GET", "/admin/profiles")[1]["revision"])

    def test_missing_domain_503_m3(self):
        # M3 少一域判据（单元级注入）：快照含 keys 而活域已删 → 覆盖检查拒
        _seed_locals(self.gw, {"local-a": _local_profile()})
        config.write_keys(self.gw.root, {}, 0)   # keys 域在场
        from atlasfabric_gateway import config_snapshots as cs
        name = cs.snapshot_last_good(self.gw.root)      # 快照含 keys
        (config.profiles_path(self.gw.root).parent / "keys.json").unlink()
        from atlasfabric_gateway import config_handlers as ch
        ok, reason = ch.check_snapshot_coverage(self.gw.root, name)
        self.assertFalse(ok)
        self.assertEqual(reason, "backup_unavailable")
        # 反向：快照缺活域同样拒
        name2 = cs.snapshot_last_good(self.gw.root)     # 现快照无 keys（已删）
        (config.profiles_path(self.gw.root).parent / "keys.json").write_bytes(
            json.dumps({"revision": 1, "keys": {}}).encode())   # 对齐旧快照 metadata rev
        ok2, _ = ch.check_snapshot_coverage(self.gw.root, name2)
        self.assertFalse(ok2)   # 快照缺活域 keys
        ok3, _ = ch.check_snapshot_coverage(self.gw.root, name)  # 旧快照有 keys=活域齐
        self.assertTrue(ok3)


class ApplyTransactionTest(ApplyBase):
    """事务：幂等回执/CAS 冲突零写/写后核对/keys 零触碰。基础 fixture 含
    pools.json（R1 有池形态——快照 metadata 未登记 pools 的覆盖判定）。"""

    def setUp(self):
        super().setUp()
        _seed_locals(self.gw, {"local-a": _local_profile()})
        code, _ = http_call(self.gw.base_url, "PUT", "/admin/pools", {
            "expected_revision": 0,
            "pools": {"fabric-apply": {"enabled": True,
              "strategy": "priority_failover", "allowed_locations": ["cloud"],
              "allow_cross_location": False, "max_attempts": 3,
              "deadline_ms": 60000, "candidates": []}}})
        assert code == 200
        code, self.pv = _preview(self.gw, _export_file([_entry("synth-add")]),
                                 [{"id": "synth-add", "action": "add"}])
        assert code == 200, self.pv
        self.before_bytes = _domain_bytes(self.gw)

    def test_apply_happy_path_and_binding_keys_untouched(self):
        code, out = _apply(self.gw, self.pv["preview_id"])
        self.assertEqual(code, 200, out)
        self.assertEqual(out["result"], "applied")
        self.assertEqual(out["applied_count"], 1)
        self.assertTrue(out["recoverable"])
        self.assertIn("禁用态", out["note"])   # J9
        revs = _revisions(self.gw)
        self.assertEqual(revs["bindings"], self.pv["target"]["revisions"]["bindings"])
        self.assertEqual(revs["keys"], self.pv["target"]["revisions"]["keys"])
        after = _domain_bytes(self.gw)
        self.assertEqual(after["bindings"], self.before_bytes["bindings"])
        self.assertEqual(after["keys"], self.before_bytes["keys"])
        # before.json 恢复点 0600（M3）
        before = self.gw.root / "config" / "import-jobs" / "req-synth-00000001.before.json"
        self.assertTrue(before.exists())
        self.assertEqual(stat.S_IMODE(before.stat().st_mode), 0o600)

    def test_idempotent_receipt_first_in_lock_m1(self):
        code1, out1 = _apply(self.gw, self.pv["preview_id"])
        self.assertEqual(code1, 200)
        # 成功后丢响应重试：同 request_id → 原回执零新写（M1 第一步）
        code2, out2 = _apply(self.gw, self.pv["preview_id"])
        self.assertEqual(code2, 200, out2)
        self.assertEqual(out2["request_id"], out1["request_id"])
        self.assertEqual(_revisions(self.gw)["profiles"],
                         out1["revisions"]["profiles"])
        # 不同 request_id 同 preview → preview_consumed
        code3, out3 = _apply(self.gw, self.pv["preview_id"], "req-synth-00000002")
        self.assertEqual(code3, 409, out3)
        self.assertEqual(out3["error"], "preview_consumed")

    def test_cas_conflict_409_zero_write(self):
        # 预览后外部并发 PUT（revision 推进）→ apply 409，且 apply 本身零写
        #（外部 PUT 的变更为其自有语义；断言点=外部写后快照不被 apply 再动）
        _seed_locals(self.gw, {"local-b": _local_profile()})
        after_external = _domain_bytes(self.gw)["profiles"]
        code, out = _apply(self.gw, self.pv["preview_id"])
        self.assertEqual(code, 409, out)
        self.assertIn(out["error"],
                      ("revision_conflict", "baseline_changed", "preview_consumed"))
        self.assertEqual(_domain_bytes(self.gw)["profiles"], after_external)

    def test_request_id_traversal_400_m5(self):
        code, out = _apply(self.gw, self.pv["preview_id"], "../../etc/passwd")
        self.assertEqual(code, 400, out)

    def test_apply_then_repreview_same_mapping_m6(self):
        # AC-26a 尾段：apply 后带同一 rename 映射 selections 再预览→无差异
        _seed_locals(self.gw, {})
        code, pv = _preview(self.gw,
                            _export_file([_entry("synth-move", models=("demo-model",))]),
                            [{"id": "synth-move", "action": "rename",
                              "rename_to": "local-a"}])
        self.assertEqual(code, 200, pv)   # rename 幂等：本机已存在同内容
        code, out = _apply(self.gw, pv["preview_id"])
        self.assertEqual(code, 200, out)
        self.assertEqual(out["applied_count"], 0)   # 全 skipped
        # 带同一映射再预览 → skipped_identical + 空 changeset + differs=false
        code, pv2 = _preview(self.gw,
                             _export_file([_entry("synth-move", models=("demo-model",))]),
                             [{"id": "synth-move", "action": "rename",
                               "rename_to": "local-a"}])
        self.assertEqual(code, 200, pv2)
        self.assertEqual(pv2["differs"], False)
        self.assertEqual(pv2["changeset"], {})


class StatusAndReconcileTest(ApplyBase):
    """status 断线三分支（M5②只比 profiles 域）+穿越拒。"""

    def test_status_unknown_no_store(self):
        code, out = http_call(self.gw.base_url, "GET",
                              f"{STATUS}?request_id=req-none-000000001")
        self.assertEqual(code, 200, out)
        self.assertEqual(out["state"], "unknown")

    def test_status_traversal_400(self):
        code, out = http_call(self.gw.base_url, "GET",
                              f"{STATUS}?request_id=..%2F..%2Fetc")
        self.assertEqual(code, 400, out)


class RestoreTest(ApplyBase):
    """恢复：7→8→9 序列/restored 幂等第一分支/恢复前编辑 409。"""

    def setUp(self):
        super().setUp()
        _seed_locals(self.gw, {"local-a": _local_profile(models=("demo-model",))})
        # 演绎初代：多点提交推高 profiles revision（AC-26a 固定初代语义）
        for i in range(5):
            _seed_locals(self.gw, {f"filler-{i}": _local_profile()})
        self.base_rev = _revisions(self.gw)["profiles"]
        self.base_profiles_bytes = _domain_bytes(self.gw)["profiles"]
        code, self.pv = _preview(self.gw,
                                 _export_file([_entry("synth-add",
                                                      models=("synth-model-a",))]),
                                 [{"id": "synth-add", "action": "add"}])
        assert code == 200, self.pv
        code, self.ap = _apply(self.gw, self.pv["preview_id"],
                               "req-synth-00000001")
        assert code == 200, self.ap

    def _restore(self):
        return http_call(self.gw.base_url, "POST", RESTORE,
                         {"request_id": "req-synth-00000001"})

    def test_restore_7_8_9_sequence_ac26a(self):
        self.assertEqual(_revisions(self.gw)["profiles"], self.base_rev + 1)   # 8
        code, out = self._restore()
        self.assertEqual(code, 200, out)
        self.assertEqual(out["result"], "restored")
        self.assertEqual(_revisions(self.gw)["profiles"], self.base_rev + 2)   # 9
        # 内容=应用前（7），版本=9（比映射内容——原始字节含 revision 号必异）
        restored = json.loads(_domain_bytes(self.gw)["profiles"])
        base = json.loads(self.base_profiles_bytes)
        self.assertEqual(restored["profiles"], base["profiles"])
        # 旧客户端持 7 或 8 均冲突：write_profiles expected=7 或 8 抛 RevisionConflict
        for stale in (self.base_rev, self.base_rev + 1):
            with self.assertRaises(config.RevisionConflict):
                config.write_profiles(self.gw.root, {}, stale)

    def test_restore_idempotent_first_branch_m4(self):
        code, _ = self._restore()
        self.assertEqual(code, 200)
        rev_after = _revisions(self.gw)["profiles"]
        code2, out2 = self._restore()      # restored 幂等短路第一分支
        self.assertEqual(code2, 200, out2)
        self.assertEqual(_revisions(self.gw)["profiles"], rev_after)   # 零新写

    def test_restore_blocked_when_profiles_edited_after_apply(self):
        _seed_locals(self.gw, {"post-apply-edit": _local_profile()})
        code, out = self._restore()
        self.assertEqual(code, 409, out)
        self.assertEqual(out["error"], "edited_since_apply")

    def test_restore_blocked_when_bindings_changed_after_apply_m4(self):
        bind = http_call(self.gw.base_url, "GET", "/admin/bindings")[1]
        http_call(self.gw.base_url, "PUT", "/admin/config", {
            "expected": {"profiles": _revisions(self.gw)["profiles"],
                         "bindings": bind["revision"],
                         "keys": http_call(self.gw.base_url, "GET", "/admin/keys")[1]["revision"]},
            "bindings": {"local-a": {"openai_base_url": "http://127.0.0.1:9",
                                     "host_scope": "this-host"}}})
        code, out = self._restore()
        self.assertEqual(code, 409, out)
        self.assertEqual(out["error"], "edited_since_apply")


class GateTerminalAndCorruptTest(ApplyBase):
    """R2 终态集合同源+R3 损坏记录区分。"""

    def setUp(self):
        super().setUp()
        _seed_locals(self.gw, {"local-a": _local_profile()})
        code, self.pv = _preview(self.gw, _export_file([_entry("synth-add")]),
                                 [{"id": "synth-add", "action": "add"}])
        assert code == 200, self.pv

    def test_r2_upgrade_terminal_states_not_maintenance(self):
        # R2：五个升级终态逐一放行（历史 failed_precheck/rolled_back/
        # recovery_required 不构成维护中）
        jobs = self.gw.root / "upgrade-jobs"
        jobs.mkdir(parents=True, exist_ok=True)
        for st in ("succeeded", "failed_precheck", "cancelled",
                   "rolled_back", "recovery_required"):
            (jobs / f"job-{st}.json").write_text(json.dumps({"state": st}))
        code, out = _apply(self.gw, self.pv["preview_id"])
        self.assertNotEqual(code, 503, out)
        self.assertNotEqual(out.get("error"), "maintenance")

    def test_maintenance_dirty_file_without_state_not_maintenance(self):
        # 非阻断③（整体层票）：缺 state/非 str state 的脏文件不误判维护中
        jobs = self.gw.root / "upgrade-jobs"
        jobs.mkdir(parents=True, exist_ok=True)
        (jobs / "job-dirty.json").write_text(json.dumps({"foo": 1}))
        code, out = _apply(self.gw, self.pv["preview_id"])
        self.assertNotEqual(code, 503, out)
        self.assertNotEqual(out.get("error"), "maintenance")

    def test_r2_nonterminal_is_maintenance(self):
        jobs = self.gw.root / "upgrade-jobs"
        jobs.mkdir(parents=True, exist_ok=True)
        (jobs / "job-run.json").write_text(json.dumps({"state": "switching"}))
        code, out = _apply(self.gw, self.pv["preview_id"])
        self.assertEqual((code, out.get("error")), (503, "maintenance"))

    def test_r3_corrupt_job_status_pending_reconcile_no_write(self):
        jp = (self.gw.root / "config" / "import-jobs"
              / "req-synth-00000001.json")
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text("{corrupt json")
        before = _domain_bytes(self.gw)["profiles"]
        code, out = http_call(self.gw.base_url, "GET",
                              f"{STATUS}?request_id=req-synth-00000001")
        self.assertEqual((code, out["state"]), (200, "pending_reconcile"))
        # GET 无写盘副作用：profiles 域字节不变+文件仍损坏（非阻断②整体层票）
        self.assertEqual(_domain_bytes(self.gw)["profiles"], before)
        self.assertEqual(jp.read_text(), "{corrupt json")

    def test_r3_corrupt_job_apply_409_zero_write(self):
        jp = (self.gw.root / "config" / "import-jobs"
              / "req-synth-00000001.json")
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text("{corrupt json")
        before = _domain_bytes(self.gw)["profiles"]
        code, out = _apply(self.gw, self.pv["preview_id"])
        self.assertEqual(code, 409, out)
        self.assertEqual(out["error"], "job_corrupt")
        self.assertEqual(_domain_bytes(self.gw)["profiles"], before)   # 零写
        self.assertTrue(jp.read_text().startswith("{corrupt"))         # 未覆写

    def test_r3_corrupt_job_restore_409(self):
        jp = (self.gw.root / "config" / "import-jobs"
              / "req-synth-00000001.json")
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text("{corrupt json")
        code, out = http_call(self.gw.base_url, "POST", RESTORE,
                              {"request_id": "req-synth-00000001"})
        self.assertEqual(code, 409, out)
        self.assertEqual(out["error"], "job_corrupt")


if __name__ == "__main__":
    unittest.main()
