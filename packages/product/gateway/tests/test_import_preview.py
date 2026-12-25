# S2 RED（FR-25/AC-25/AC-25a；s2-diff-preview-design.md v1.2 六钉+两链票实现期澄清）：
# POST /admin/config/import/preview 受保护零写端点——
#   ①服务端原始校验先行（重复对象键 object_pairs_hook 拒/413 按解析后 file_raw
#     UTF-8 字节/409 仅 corrupted+external_unversioned、unknown=正常态）
#   ②五组静态唯一归属（added/identical/conflict/blocked/local_only；仅比
#     id/kind/models；行级 replace_allowed；悬空依赖源=pools kind=profile 候选
#     model 字段+enabled 阻断）
#   ③本地补全（source=user/enabled=false/双 ingress=false/default_route=false/
#     无 credential_ref；替换只变 models 且内存权威变更集保留本机真实
#     credential_ref——J5 不回显仅 UI 投影）
#   ④内存标识表（preview_id 绑完整 config_version 四域+内容摘要分字段/15min TTL
#     惰性清理/容量上限 256/存完整变更集）
#   ⑤基线漂移=200 新代不 409；零写断言=四域 revision+磁盘字节严格不变
# J7 钉（RED 定形）：400 首错格式={"error":"invalid_file","issues":[<首错带字段路径>,...]}
#   （沿用仓内 invalid_config+issues 惯例；UI 取 issues[0]）。
# 全部 fixture 合成（synth-* 名），脱敏红线；不触真实 provider/凭据。
import json
import unittest

from atlasfabric_gateway import config
from tests._harness import GatewayFixture, http_call

PREVIEW = "/admin/config/import/preview"


def _export_file(profiles, *, source_version="0.1.64",
                 exported_at="2026-12-26T00:00:00Z", schema_version=1, **extra):
    doc = {
        "atlasfabric_profile_export": 1,
        "schema_version": schema_version,
        "source_version": source_version,
        "exported_at": exported_at,
        "profiles": profiles,
    }
    doc.update(extra)
    return json.dumps(doc)


def _entry(pid, models=("synth-model-a",), kind="cloud"):
    return {"id": pid, "kind": kind, "models": list(models)}


def _local_profile(models=("demo-model",), *, enabled=True, source="user",
                   credential_ref=None, note="", kind="cloud", default_route=False):
    return {"kind": kind, "models": list(models), "credential_ref": credential_ref,
            "ingress": {"openai": True, "anthropic": True}, "enabled": enabled,
            "source": source, "note": note, "default_route": default_route}


def _pool(cands=None, *, enabled=True):
    return {"enabled": enabled, "strategy": "priority_failover",
            "allowed_locations": ["cloud"], "allow_cross_location": False,
            "max_attempts": 3, "deadline_ms": 60000,
            "candidates": cands if cands is not None else []}


def _cand(cid, pid, model, *, enabled=True, priority=0):
    return {"id": cid, "priority": priority, "kind": "profile",
            "profile": pid, "model": model, "enabled": enabled}


def _seed_locals(gw, profiles: dict):
    """写本机 profiles（经基线三域 CAS 提交通道，expected 取当前 revision）。"""
    exp = {}
    for dom, path in (("profiles", "/admin/profiles"),
                      ("bindings", "/admin/bindings"),
                      ("keys", "/admin/keys")):
        _, view = http_call(gw.base_url, "GET", path)
        exp[dom] = view["revision"]
    code, out = http_call(gw.base_url, "PUT", "/admin/config",
                          {"expected": exp, "profiles": profiles})
    assert code == 200, out


def _preview(gw, file_raw, selections=None):
    body = {"file_raw": file_raw}
    if selections is not None:
        body["selections"] = selections
    return http_call(gw.base_url, "POST", PREVIEW, body)


def _snapshot(gw):
    """四域 config_version+磁盘配置字节快照（零写断言用）。"""
    _, ver = http_call(gw.base_url, "GET", "/admin/config/version")
    blobs = {}
    for name in ("profiles", "bindings", "keys", "pools"):
        p = config.profiles_path(gw.root).parent / f"{name}.json"
        try:
            blobs[name] = p.read_bytes()
        except OSError:
            blobs[name] = None
    return ver["config_version"], ver["revisions"], blobs


class PreviewBase(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()


class PreviewFileValidationTest(PreviewBase):
    """①文件校验矩阵（先于任何本机配置读取；校验失败零写）。"""

    def test_minimal_valid_file_200_groups_and_file_meta(self):
        _seed_locals(self.gw, {"local-a": _local_profile()})
        code, out = _preview(self.gw, _export_file([_entry("synth-add")]))
        self.assertEqual(code, 200, out)
        self.assertIn("preview_id", out)
        self.assertEqual(out["expires_in"], 900)
        fm = out["file_meta"]
        self.assertEqual(fm["source_version"], "0.1.64")
        self.assertEqual(fm["exported_at"], "2026-12-26T00:00:00Z")
        self.assertEqual(fm["entry_count"], 1)
        self.assertTrue(len(fm["file_sha256"]) == 64)
        self.assertEqual(out["groups"]["added"], ["synth-add"])
        self.assertEqual(out["differs"], False)  # 空选择=零变更

    def test_duplicate_object_key_400(self):
        raw = ('{"atlasfabric_profile_export": 1, "schema_version": 1,'
               ' "schema_version": 1, "source_version": "0.1.64",'
               ' "exported_at": "2026-12-26T00:00:00Z", "profiles": []}')
        code, out = _preview(self.gw, raw)
        self.assertEqual(code, 400, out)
        self.assertEqual(out["error"], "invalid_file")
        self.assertTrue(out["issues"])

    def test_unknown_top_level_key_400(self):
        code, out = _preview(self.gw, _export_file([], extra="x"))
        self.assertEqual(code, 400, out)

    def test_unknown_schema_version_400(self):
        code, out = _preview(self.gw, _export_file([], schema_version=2))
        self.assertEqual(code, 400, out)

    def test_legacy_name_400(self):
        raw = _export_file([]).replace("atlasfabric_profile_export",
                                       "atlasfabric_export", 1)
        code, out = _preview(self.gw, raw)
        self.assertEqual(code, 400, out)

    def test_duplicate_id_case_fold_400(self):
        code, out = _preview(self.gw, _export_file(
            [_entry("Synth-P1"), _entry("synth-p1")]))
        self.assertEqual(code, 400, out)

    def test_duplicate_model_in_entry_400(self):
        code, out = _preview(self.gw, _export_file(
            [_entry("synth-p1", models=("m1", "m1"))]))
        self.assertEqual(code, 400, out)

    def test_empty_profiles_400(self):
        code, out = _preview(self.gw, _export_file([]))
        self.assertEqual(code, 400, out)

    def test_413_over_one_mib_by_file_raw_bytes(self):
        pad = "a" * 1_048_600
        raw = ('{"atlasfabric_profile_export": 1, "schema_version": 1,'
               ' "source_version": "0.1.64", "exported_at": "2026-12-26T00:00:00Z",'
               ' "profiles": [], "pad": "' + pad + '"}')
        code, out = _preview(self.gw, raw)
        self.assertEqual(code, 413, out)

    def test_400_first_issue_carries_field_path_j7(self):
        code, out = _preview(self.gw, _export_file(
            [_entry("synth-p1", kind="warp")]))
        self.assertEqual(code, 400, out)
        self.assertEqual(out["error"], "invalid_file")
        first = out["issues"][0]
        self.assertIn("kind", first)

    def test_selections_invalid_matrix_400(self):
        _seed_locals(self.gw, {"local-a": _local_profile()})
        raw = _export_file([_entry("synth-add"), _entry("local-a",
                                                     models=("demo-model",))])
        cases = [
            [{"id": "synth-add", "action": "delete"}],            # 未知 action
            [{"id": "no-such-id", "action": "add"}],              # 文件外 id
            [{"id": "synth-add", "action": "rename"}],            # 缺 rename_to
            [{"id": "synth-add", "action": "rename", "rename_to": "BAD ID"}],
            [{"id": "synth-add", "action": "add"},
             {"id": "synth-add", "action": "add"}],               # 重复选择
        ]
        for sel in cases:
            code, out = _preview(self.gw, raw, selections=sel)
            self.assertEqual(code, 400, (sel, out))

    def test_integrity_unknown_ok_corrupted_409(self):
        # 全新 root：profiles 未部署=unknown（正常态）→ 可预览
        code, out = _preview(self.gw, _export_file([_entry("synth-add")]))
        self.assertEqual(code, 200, out)
        self.assertEqual(out["target"]["integrity"]["profiles"], "unknown")
        # 外部直改损坏 → corrupted → 409
        _seed_locals(self.gw, {"local-a": _local_profile()})
        pf = config.profiles_path(self.gw.root)
        pf.write_bytes(b"{not json")
        code, out = _preview(self.gw, _export_file([_entry("synth-add")]))
        self.assertEqual(code, 409, out)
        self.assertEqual(out["error"], "integrity_degraded")

    def test_integrity_external_unversioned_409(self):
        _seed_locals(self.gw, {"local-a": _local_profile()})
        # 外部直改内容但保持侧车 revision 不变（external_unversioned）
        pf = config.profiles_path(self.gw.root)
        view = json.loads(pf.read_bytes())
        view["profiles"]["local-a"]["note"] = "external touch"
        pf.write_bytes(json.dumps(view).encode())
        code, out = _preview(self.gw, _export_file([_entry("synth-add")]))
        self.assertEqual(code, 409, out)

    def test_fabric_model_prefix_rejected_r1(self):
        # R1：模型标识禁 fabric- 前缀（池命名空间保留，S1 客户端同源）
        code, out = _preview(self.gw, _export_file(
            [_entry("synth-p1", models=("fabric-flash",))]))
        self.assertEqual(code, 400, out)
        self.assertTrue(any("fabric-" in i for i in out["issues"]))

    def test_bool_marker_rejected_r1(self):
        # 顺手项：bool 是 int 子类——True 冒充 1 须 type 级拒（marker+schema 双钉）
        raw = _export_file([_entry("synth-p1")]).replace(
            '"atlasfabric_profile_export": 1', '"atlasfabric_profile_export": true')
        code, out = _preview(self.gw, raw)
        self.assertEqual(code, 400, out)
        raw2 = _export_file([_entry("synth-p1")]).replace(
            '"schema_version": 1', '"schema_version": true')
        code, out = _preview(self.gw, raw2)
        self.assertEqual(code, 400, out)


class PreviewGroupingTest(PreviewBase):
    """②五组静态唯一归属+悬空依赖（pools kind=profile 候选 model 口径）。"""

    def setUp(self):
        super().setUp()
        # 本机：local-a（user，会被文件同名同 kind 异 models=conflict）
        #        local-b（user，文件给 kind=engine→blocked 禁原位替换）
        #        builtin-x（builtin→blocked）
        #        local-only-z（文件不含→local_only）
        _seed_locals(self.gw, {
            "local-a": _local_profile(models=("demo-model",), note="keep-me"),
            "local-b": _local_profile(models=("demo-model",), kind="cloud"),
            "builtin-x": _local_profile(models=("demo-model",), source="builtin"),
            "local-only-z": _local_profile(models=("demo-model",)),
            "conflict-a": _local_profile(models=("old-m",)),
        })

    def test_five_groups_static_assignment(self):
        raw = _export_file([
            _entry("synth-add"),
            _entry("local-a", models=("demo-model",)),
            _entry("conflict-a", models=("new-m",)),
            _entry("local-b", models=("demo-model",), kind="engine"),
            _entry("builtin-x", models=("demo-model",)),
        ])
        code, out = _preview(self.gw, raw)
        self.assertEqual(code, 200, out)
        g = out["groups"]
        self.assertEqual(g["added"], ["synth-add"])
        self.assertEqual(g["identical"], ["builtin-x", "local-a"])  # R3①：builtin 同内容→identical
        self.assertEqual(g["conflict"], ["conflict-a"])
        self.assertEqual(g["blocked"], ["local-b"])   # kind 不同→blocked
        self.assertEqual(g["local_only"], ["local-only-z"])
        # 行级可行性与默认动作
        ca = out["impacts"]["conflict-a"]
        self.assertTrue(ca["replace_allowed"])
        self.assertEqual(ca["default_action"], "keep")

    def test_identical_ignores_local_fields(self):
        # local-a 本机 note/enabled/source 与文件无关——只比 id/kind/models
        raw = _export_file([_entry("local-a", models=("demo-model",))])
        code, out = _preview(self.gw, raw)
        self.assertEqual(code, 200, out)
        self.assertEqual(out["groups"]["identical"], ["local-a"])
        self.assertNotIn("local-a", out["groups"]["conflict"])

    def test_replace_dangling_pool_ref_blocked(self):
        code, _ = http_call(self.gw.base_url, "PUT", "/admin/pools", {
            "expected_revision": 0,
            "pools": {"fabric-test": _pool([_cand("c1", "conflict-a", "old-m")])},
        })
        self.assertEqual(code, 200)
        raw = _export_file([_entry("conflict-a", models=("new-m",))])
        # 行级可行性与引用清单（无选择时预览即示）
        code, out = _preview(self.gw, raw)
        self.assertEqual(code, 200, out)
        self.assertFalse(out["impacts"]["conflict-a"]["replace_allowed"])
        self.assertTrue(any(c["pool"] == "fabric-test"
                            for c in out["impacts"]["conflict-a"]["pools_refs"]))
        # 悬空依赖下 replace 意图严格拒（phase-5：存在悬空依赖时拒绝）
        code, out = _preview(self.gw, raw, selections=[
            {"id": "conflict-a", "action": "replace"}])
        self.assertEqual(code, 400, out)
        self.assertTrue(any("悬空" in i or "replace" in i
                            for i in out["issues"]))

    def test_replace_without_refs_allowed(self):
        _seed_locals(self.gw, {"conflict-a": _local_profile(models=("old-m",))})
        raw = _export_file([_entry("conflict-a", models=("new-m",))])
        code, out = _preview(self.gw, raw, selections=[
            {"id": "conflict-a", "action": "replace"}])
        self.assertEqual(code, 200, out)
        self.assertTrue(out["impacts"]["conflict-a"]["replace_allowed"])

    def test_builtin_identical_not_blocked_r3(self):
        # R3①：受保护内置对象与本机同 kind/models → identical（非 blocked）
        _seed_locals(self.gw, {"builtin-x": _local_profile(
            models=("demo-model",), source="builtin")})
        raw = _export_file([_entry("builtin-x", models=("demo-model",))])
        code, out = _preview(self.gw, raw)
        self.assertEqual(code, 200, out)
        self.assertEqual(out["groups"]["identical"], ["builtin-x"])
        self.assertNotIn("builtin-x", out["groups"]["blocked"])
        # 内容不同仍禁原位替换（blocked 二选：保留/改名）
        raw2 = _export_file([_entry("builtin-x", models=("other-m",))])
        code, out = _preview(self.gw, raw2)
        self.assertEqual(code, 200, out)
        self.assertEqual(out["groups"]["blocked"], ["builtin-x"])
        self.assertFalse(out["impacts"]["builtin-x"]["replace_allowed"])

    def test_rename_idempotent_skip_r2(self):
        # R2/AC-25a 尾段：本机预置改名后对象（同内容夹具）→ 同映射再预览
        # 应无差异（skipped_identical+differs=false 禁提交语义）
        _seed_locals(self.gw, {"dst": _local_profile(models=("synth-model-a",))})
        raw = _export_file([_entry("synth-add", models=("synth-model-a",))])
        code, out = _preview(self.gw, raw, selections=[
            {"id": "synth-add", "action": "rename", "rename_to": "dst"}])
        self.assertEqual(code, 200, out)
        self.assertEqual(out["skipped_identical"], ["synth-add"])
        self.assertEqual(out["changeset"], {})
        self.assertEqual(out["differs"], False)

    def test_rename_conflict_different_content_r2(self):
        # R2：撞不同内容才冲突
        _seed_locals(self.gw, {"dst": _local_profile(models=("other-m",))})
        raw = _export_file([_entry("synth-add", models=("synth-model-a",))])
        code, out = _preview(self.gw, raw, selections=[
            {"id": "synth-add", "action": "rename", "rename_to": "dst"}])
        self.assertEqual(code, 400, out)


class PreviewCompletionTest(PreviewBase):
    """③本地补全+changeset 权威对象（J5：内存保真实 credential_ref）。"""

    def setUp(self):
        super().setUp()
        _seed_locals(self.gw, {
            "local-a": _local_profile(models=("demo-model",),
                                      credential_ref="upstreams/cred-a",
                                      note="keep-note", default_route=True),
            "conflict-a": _local_profile(models=("old-m",),
                                         credential_ref="upstreams/cred-a"),
        })

    def test_add_completion_fields(self):
        raw = _export_file([_entry("synth-add")])
        code, out = _preview(self.gw, raw, selections=[
            {"id": "synth-add", "action": "add"}])
        self.assertEqual(code, 200, out)
        self.assertTrue(out["differs"])
        cand = out["changeset"]["synth-add"]
        self.assertEqual(cand["source"], "user")
        self.assertFalse(cand["enabled"])
        self.assertFalse(cand["default_route"])
        self.assertEqual(cand["ingress"], {"openai": False, "anthropic": False})
        self.assertNotIn("credential_ref", cand)  # 新增条目无凭据引用（J5 缺省）
        # 组装后过基线校验器：无 issues 才允许进 changeset
        self.assertEqual(out["changeset_issues"], [])

    def test_replace_keeps_local_fields_and_real_credential_ref(self):
        raw = _export_file([_entry("conflict-a", models=("new-m",))])
        code, out = _preview(self.gw, raw, selections=[
            {"id": "conflict-a", "action": "replace"}])
        self.assertEqual(code, 200, out)
        cand = out["changeset"]["conflict-a"]
        self.assertEqual(cand["models"], ["new-m"])          # 只变 models
        self.assertEqual(cand["credential_ref"], "upstreams/cred-a")  # 内存权威保真实值
        self.assertEqual(cand["note"], "")
        self.assertEqual(cand["ingress"], {"openai": True, "anthropic": True})
        self.assertTrue(cand["enabled"])
        self.assertEqual(cand["source"], "user")

    def test_rename_produces_new_id_and_keeps_add_semantics(self):
        raw = _export_file([_entry("synth-add")])
        code, out = _preview(self.gw, raw, selections=[
            {"id": "synth-add", "action": "rename", "rename_to": "synth-renamed"}])
        self.assertEqual(code, 200, out)
        self.assertIn("synth-renamed", out["changeset"])
        self.assertNotIn("synth-add", out["changeset"])
        cand = out["changeset"]["synth-renamed"]
        self.assertFalse(cand["enabled"])

    def test_rename_case_collision_rejected(self):
        raw = _export_file([_entry("synth-add")])
        code, out = _preview(self.gw, raw, selections=[
            {"id": "synth-add", "action": "rename", "rename_to": "Local-A"}])
        # 与本机 local-a 大小写折叠碰撞 → 400（fail-closed）
        self.assertEqual(code, 400, out)


class PreviewTokenAndZeroWriteTest(PreviewBase):
    """④标识表（TTL/上限/漂移 200 新代）+⑤零写断言。"""

    def test_preview_writes_nothing_disk_and_revisions(self):
        _seed_locals(self.gw, {"local-a": _local_profile()})
        http_call(self.gw.base_url, "PUT", "/admin/pools", {
            "expected_revision": 0,
            "pools": {"fabric-test": _pool([])}})
        before = _snapshot(self.gw)
        raw = _export_file([_entry("synth-add")])
        code, _ = _preview(self.gw, raw, selections=[
            {"id": "synth-add", "action": "add"}])
        self.assertEqual(code, 200)
        after = _snapshot(self.gw)
        self.assertEqual(before[0], after[0])       # config_version 不变
        self.assertEqual(before[1], after[1])       # 四域 revision 不变
        self.assertEqual(before[2], after[2])       # 磁盘字节不变

    def test_baseline_drift_returns_200_new_generation(self):
        _seed_locals(self.gw, {"local-a": _local_profile()})
        raw = _export_file([_entry("synth-add")])
        code1, out1 = _preview(self.gw, raw)
        self.assertEqual(code1, 200)
        # 两次 preview 间注入并发 PUT（基线漂移）→ 第二次 200 新代
        _seed_locals(self.gw, {"local-a": _local_profile(note="changed"),
                               "local-b": _local_profile()})
        code2, out2 = _preview(self.gw, raw)
        self.assertEqual(code2, 200, out2)
        self.assertNotEqual(out1["target"]["revisions"],
                            out2["target"]["revisions"])
        self.assertNotEqual(out1["preview_id"], out2["preview_id"])

    def test_store_ttl_and_capacity(self):
        # 存储单元直测（实现=ImportPreviewStore(ttl, capacity)）
        from atlasfabric_gateway.config_handlers import ImportPreviewStore
        import time as _time
        store = ImportPreviewStore(ttl_seconds=0.05, capacity=3)
        ids = [store.put({"k": i}) for i in range(5)]      # 超 3 条→旧者被逐
        self.assertEqual(len(store), 3)
        self.assertIsNone(store.peek(ids[0]))              # 最早两条被逐
        self.assertIsNone(store.peek(ids[1]))
        self.assertIsNotNone(store.peek(ids[2]))
        self.assertIsNotNone(store.peek(ids[-1]))
        _time.sleep(0.06)                                   # TTL 过期→惰性清理
        self.assertIsNone(store.peek(ids[-1]))
        self.assertEqual(len(store), 0)

    def test_preview_id_repeatable_same_inputs_new_id(self):
        _seed_locals(self.gw, {"local-a": _local_profile()})
        raw = _export_file([_entry("synth-add")])
        _, out1 = _preview(self.gw, raw, selections=[{"id": "synth-add", "action": "add"}])
        _, out2 = _preview(self.gw, raw, selections=[{"id": "synth-add", "action": "add"}])
        self.assertEqual(out1["changeset"], out2["changeset"])   # 幂等变更集
        self.assertNotEqual(out1["preview_id"], out2["preview_id"])


if __name__ == "__main__":
    unittest.main()
