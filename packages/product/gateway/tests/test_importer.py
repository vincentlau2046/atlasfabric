# 0.1.6 Task 3：IF → AF 显式导入首批（importer.py）。
# fixture 全合成凭据；security.db 只有 digest（不可迁移）——预览如实声明。
import json
import os
import sqlite3
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from atlasfabric_gateway import config, importer
from tests._harness import seed_upstreams


IF_YAML = """\
# IF 导出快照（合成数据）
providers:
  relay-a:
    openai_base: https://relay-a.example/v1
    api_key: sk-if-synthetic-0001
    enabled_models:
      - model-a
      - model-b
    routing_default: model-a
  relay-b:
    openai_base: https://relay-b.example/v1
    api_key: sk-if-synthetic-0002
    enabled_models: []
    models:
      model-c:
        model_id: model-c-full
        supports_vision: true
"""


def _make_if_root(base: Path, yaml_text: str = IF_YAML,
                  keys: int = 2, broken_yaml: bool = False,
                  broken_db: bool = False) -> Path:
    src = base / "ifroot"
    src.mkdir(parents=True, exist_ok=True)
    (src / "cloud_provider.yaml").write_text(
        "providers: [broken\n" if broken_yaml else yaml_text, encoding="utf-8")
    if keys:
        db = src / "security.db"
        if broken_db:
            db.write_bytes(b"this is not a sqlite database")
        else:
            con = sqlite3.connect(db)
            con.execute("CREATE TABLE api_keys (id TEXT, digest TEXT, name TEXT,"
                        " models TEXT, created_at TEXT, expires_at TEXT,"
                        " revoked_at TEXT)")
            for i in range(keys):
                con.execute("INSERT INTO api_keys VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (f"key-{i}", f"digest-{i}", f"keyname-{i}", None,
                             "2026-01-01T00:00:00Z", None, None))
            con.commit()
            con.close()
    return src


def _read_af(root):
    """A1 分层读垫片：profiles⨝bindings⨝secrets → 旧形视图（测试断言用）。"""
    return {"upstreams": importer._af_merged_view(root)}


def _delete_af(root, pid):
    """A1 分层删项垫片：profiles/bindings 全量重写去掉 pid（revision 取当前）。"""
    cur = config.read_profiles(root)
    curb = config.read_bindings(root)
    profs = dict(cur["profiles"])
    bnds = dict(curb["bindings"])
    profs.pop(pid, None)
    bnds.pop(pid, None)
    config.write_profiles(root, profs, cur["revision"])
    config.write_bindings(root, bnds, curb["revision"])


class PreviewTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_yaml_subset_empty_flow_collections(self):
        # IF yaml.safe_dump 把空列表/空映射写成 flow 风格 [] / {} —— 必须接受；
        # 非空 flow 仍拒绝（fail-closed）
        doc = importer._parse_yaml_subset(
            "providers:\n  p:\n    enabled_models: []\n    models: {}\n")
        self.assertEqual(doc, {"providers": {"p": {"enabled_models": [], "models": {}}}})
        with self.assertRaises(importer._YamlError):
            importer._parse_yaml_subset("x: [a, b]")

    def test_preview_upstream_candidates_shape(self):
        src = _make_if_root(self.base)
        p = importer.preview(self.root, src)
        self.assertIn("source_fingerprint", p)
        self.assertEqual([u["name"] for u in p["upstreams"]], ["relay-a", "relay-b"])
        a = p["upstreams"][0]
        self.assertEqual(a["base_url"], "https://relay-a.example")  # /v1 剥离（AF 约定）
        self.assertEqual(a["models"], ["model-a", "model-b"])
        self.assertTrue(a["has_key"])
        # enabled_models 空回退 models 字典键
        self.assertEqual(p["upstreams"][1]["models"], ["model-c"])
        # 密钥值绝不进预览
        self.assertNotIn("sk-if-synthetic-0001", json.dumps(p))

    def test_preview_keys_digest_only_metadata(self):
        src = _make_if_root(self.base, keys=3)
        p = importer.preview(self.root, src)
        self.assertEqual(p["keys"]["count"], 3)
        self.assertFalse(p["keys"]["migratable"])
        self.assertTrue(p["keys"]["note"])

    def test_preview_conflicts_and_idempotent(self):
        src = _make_if_root(self.base)
        # AF 既有同名不同值 → conflict；同值 → 幂等候选（不进 conflicts）
        seed_upstreams(self.root, {
            "relay-a": {"base_url": "https://other.example", "api_key": "x",
                        "models": ["m"]},
            "relay-b": {"base_url": "https://relay-b.example",
                        "api_key": "sk-if-synthetic-0002",
                        "models": ["model-c"]},
        })
        p = importer.preview(self.root, src)
        self.assertEqual([c["name"] for c in p["conflicts"]], ["relay-a"])
        # AF 独有 relay-b 之外还声明了别的 → 不受影响（不在预览里）

    def test_unsafe_source_name_conflict_via_derived_pid(self):
        # 安全评审：冲突判定按派生 pid 对账——源名不安全（含 /）时原名查不到
        # pid 键控视图，overwrite 门会漏判直接覆盖既有配置（预览/apply 同口径）。
        pid = config.derive_profile_id("a/b")
        seed_upstreams(self.root, {pid: {"base_url": "https://other.example",
                                         "api_key": "x", "models": ["m"]}})
        yaml_unsafe = """\
# IF 导出快照（合成数据）
providers:
  a/b:
    openai_base: https://unsafe.example/v1
    api_key: sk-if-synthetic-9999
    enabled_models:
      - m
"""
        src = _make_if_root(self.base, yaml_text=yaml_unsafe)
        p = importer.preview(self.root, src)
        self.assertEqual([c["name"] for c in p["conflicts"]], ["a/b"])

    def test_preview_engine_model_conflict_fail_closed(self):
        src = _make_if_root(self.base)
        config.write_engines(self.root, {
            "e1": {"type": "vllm", "models": ["model-a"], "port": 28001,
                   "gpu_role": "exclusive",
                   "launch": {"argv": ["x"]}, "ready_timeout": 10}}, 0)
        p = importer.preview(self.root, src)
        relay_a = next(c for c in p["conflicts"] if c["name"] == "relay-a")
        self.assertIn("engine", relay_a["reason"])

    def test_preview_unparseable_fail_closed(self):
        src = _make_if_root(self.base, broken_yaml=True, broken_db=True)
        p = importer.preview(self.root, src)
        files = [u["file"] for u in p["unparseable"]]
        self.assertIn("cloud_provider.yaml", files)
        self.assertIn("security.db", files)
        self.assertEqual(p["upstreams"], [])

    def test_preview_empty_source_dir(self):
        src = self.base / "empty"
        src.mkdir()
        p = importer.preview(self.root, src)
        self.assertEqual(p["upstreams"], [])
        self.assertEqual(p["keys"]["count"], 0)
        self.assertEqual(p["conflicts"], [])


class ApplyTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)
        self.src = _make_if_root(self.base)

    def tearDown(self):
        self._tmp.cleanup()

    def test_apply_requires_confirmation(self):
        with self.assertRaises(importer.ImportConfirmationRequired):
            importer.apply(self.root, self.src, confirmed=False)

    def test_apply_writes_upstreams_and_state(self):
        out = importer.apply(self.root, self.src, confirmed=True)
        self.assertEqual(out["status"], "applied")
        self.assertEqual(sorted(out["imported_upstreams"]), ["relay-a", "relay-b"])
        view = _read_af(self.root)
        self.assertEqual(view["upstreams"]["relay-a"]["base_url"],
                         "https://relay-a.example")
        self.assertEqual(view["upstreams"]["relay-a"]["api_key"],
                         "sk-if-synthetic-0001")
        self.assertEqual(view["upstreams"]["relay-b"]["models"], ["model-c"])
        state = json.loads(
            (self.root / "data" / "import_state.json").read_text())
        self.assertEqual(state["source_fingerprint"], out["fingerprint"])
        # keys 域绝不写入（digest 不可迁移）
        self.assertEqual(config.read_keys(self.root).get("keys", []) or [], [])

    def test_apply_same_fingerprint_noop(self):
        importer.apply(self.root, self.src, confirmed=True)
        out = importer.apply(self.root, self.src, confirmed=True)
        self.assertEqual(out["status"], "noop")
        view = _read_af(self.root)
        self.assertEqual(len(view["upstreams"]), 2)  # 无副本

    def test_apply_conflict_needs_overwrite_and_zero_write(self):
        seed_upstreams(self.root, {
            "relay-a": {"base_url": "https://other.example", "api_key": "x",
                        "models": ["m"]}})
        with self.assertRaises(importer.ImportConflict) as ctx:
            importer.apply(self.root, self.src, confirmed=True)
        self.assertEqual([c["name"] for c in ctx.exception.conflicts], ["relay-a"])
        # 零写入
        view = _read_af(self.root)
        self.assertEqual(view["upstreams"]["relay-a"]["base_url"],
                         "https://other.example")
        out = importer.apply(self.root, self.src, confirmed=True, overwrite=True)
        self.assertEqual(out["status"], "applied")
        view = _read_af(self.root)
        self.assertEqual(view["upstreams"]["relay-a"]["base_url"],
                         "https://relay-a.example")

    def test_apply_engine_model_conflict_never_bypassed(self):
        config.write_engines(self.root, {
            "e1": {"type": "vllm", "models": ["model-a"], "port": 28002,
                   "gpu_role": "exclusive",
                   "launch": {"argv": ["x"]}, "ready_timeout": 10}}, 0)
        with self.assertRaises(importer.ImportConflict):
            importer.apply(self.root, self.src, confirmed=True, overwrite=True)
        view = _read_af(self.root)
        self.assertEqual(view["upstreams"], {})  # 零写入

    def test_apply_unparseable_source_refused(self):
        bad = _make_if_root(self.base / "b", broken_yaml=True)
        with self.assertRaises(importer.ImportSourceError):
            importer.apply(self.root, bad, confirmed=True)

# ── 块4 T5 步骤4（B4-1）：导入器 apply 路径守卫收口 ──
#   D6：跨 profile 同名模型 fail-closed（写时显式消解，与 profiles PUT 同语义）；
#   I3：物理模型名占用 fabric- 池名空间 fail-closed（命名空间互斥由写校验保证）。

FABRIC_YAML = """\
# IF 导出快照（合成数据）：物理模型名占用保留前缀
providers:
  relay-f:
    openai_base: https://relay-f.example/v1
    api_key: sk-if-synthetic-0009
    enabled_models:
      - fabric-reserved
"""


class ApplyGuardTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)
        self.src = _make_if_root(self.base)

    def tearDown(self):
        self._tmp.cleanup()

    def test_apply_cross_profile_model_conflict_now_allowed(self):
        """D4（#92 裁决 + ledger S5，替代原 D6 fail-closed 契约）：导入后
        profiles 域跨 profile 同名模型 → 正常写入（<profile>/<m> 寻址消解）；
        fabric- 前缀写禁仍由下一用例守卫。"""
        seed_upstreams(self.root, {
            "local-p": {"base_url": "https://local.example/v1", "api_key": "x",
                        "models": ["model-a"]}})
        importer.apply(self.root, self.src, confirmed=True)
        view = _read_af(self.root)
        self.assertIn("local-p", view["upstreams"])
        self.assertIn("relay-a", view["upstreams"])   # 跨 profile 同名共存写入

    def test_apply_fabric_namespace_model_refused(self):
        """源声明 fabric- 前缀物理模型 → ImportConflict（池名空间保留）。"""
        src = _make_if_root(self.base / "fx", yaml_text=FABRIC_YAML)
        with self.assertRaises(importer.ImportConflict) as ctx:
            importer.apply(self.root, src, confirmed=True)
        self.assertTrue(any("fabric-" in c["name"] for c in ctx.exception.conflicts))
        view = _read_af(self.root)
        self.assertEqual(view["upstreams"], {})  # 零写入

    def test_apply_overwrite_cannot_bypass_fabric_guard(self):
        """D4 后守卫语义收窄（原 D6 分支退役；importer.py 内 fabric- 守卫不动）：
        fabric- 前缀占用仍 ImportConflict，overwrite 不可旁路。"""
        seed_upstreams(self.root, {
            "local-p": {"base_url": "https://local.example/v1", "api_key": "x",
                        "models": ["model-a"]}})
        src = _make_if_root(self.base / "fx2", yaml_text=FABRIC_YAML)
        with self.assertRaises(importer.ImportConflict):
            importer.apply(self.root, src, confirmed=True, overwrite=True)
        view = _read_af(self.root)
        self.assertEqual(sorted(view["upstreams"]), ["local-p"])


if __name__ == "__main__":
    unittest.main()


# ── 终审修复通道（0.1.6 fresh review）──


class RefResolutionTest(unittest.TestCase):
    """C1：IF 导出器把明文密钥转 ${ENV_VAR} 引用 + secrets.env 明文——
    导入只从显式提供的快照解析引用（secrets.env），绝不回落网关进程环境；
    不可解析 fail-closed 拒写。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_reference_resolved_from_source_secrets_env(self):
        src = _make_if_root(self.base)
        yaml_text = (src / "cloud_provider.yaml").read_text().replace(
            "api_key: sk-if-synthetic-0001", "api_key: ${IF_RELAY_A_KEY}")
        (src / "cloud_provider.yaml").write_text(yaml_text, encoding="utf-8")
        (src / "secrets.env").write_text("IF_RELAY_A_KEY=sk-resolved-0001\n", encoding="utf-8")
        p = importer.preview(self.root, src)
        self.assertTrue(p["upstreams"][0]["has_key"])
        self.assertNotIn("sk-resolved-0001", json.dumps(p))  # 预览仍无密钥值
        out = importer.apply(self.root, src, confirmed=True)
        self.assertEqual(out["status"], "applied")
        view = _read_af(self.root)
        self.assertEqual(view["upstreams"]["relay-a"]["api_key"], "sk-resolved-0001")

    def test_unresolvable_reference_fails_closed(self):
        src = _make_if_root(self.base)
        yaml_text = (src / "cloud_provider.yaml").read_text().replace(
            "api_key: sk-if-synthetic-0001", "api_key: ${IF_MISSING_KEY}")
        (src / "cloud_provider.yaml").write_text(yaml_text, encoding="utf-8")
        p = importer.preview(self.root, src)
        self.assertFalse(p["upstreams"][0]["has_key"])
        self.assertTrue(any(i["name"] == "relay-a" for i in p["invalid"]), p)
        with self.assertRaises(importer.ImportSourceError):
            importer.apply(self.root, src, confirmed=True)
        self.assertEqual(_read_af(self.root)["upstreams"], {})


class PermTest(unittest.TestCase):
    """A2：secrets/<ref> 承载明文凭据（0600）；profiles.json 无明文。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_secret_and_profiles_mode_0600(self):
        """A1/A2：凭据明文只存 secrets/<ref>（0600）；profiles.json 不含明文仍 0600。"""
        seed_upstreams(self.root, {
            "u": {"base_url": "https://x.example", "api_key": "sk-x", "models": ["m"]}})
        self.assertEqual(
            (self.root / "secrets" / "upstreams" / "u").stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            (self.root / "config" / "profiles.json").stat().st_mode & 0o777, 0o600)
        self.assertNotIn("sk-x", (self.root / "config" / "profiles.json").read_text())
        # 既有 0644 文件被后续重写收紧（原子写统一 chmod）
        p = self.root / "config" / "profiles.json"
        p.chmod(0o644)
        seed_upstreams(self.root, {
            "u": {"base_url": "https://x.example", "api_key": "sk-x", "models": ["m"]}})
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)


class EngineConflictRegressionTest(unittest.TestCase):
    """C3：同名 upstream 冲突曾使引擎模型检查被 continue 跳过——
    overwrite 从此旁路了「引擎冲突永不可覆盖」。修复后引擎检查独立成立。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)
        self.src = _make_if_root(self.base)
        # relay-a（源模型 model-a）与 AF 引擎 e1 的 model-a 冲突；
        # 同时 relay-a 在 AF 已有同名不同值 upstream（触发旧缺陷的 continue 路径）
        seed_upstreams(self.root, {
            "relay-a": {"base_url": "https://other.example", "api_key": "x", "models": ["m"]}})
        config.write_engines(self.root, {
            "e1": {"type": "vllm", "models": ["model-a"], "port": 28003,
                   "gpu_role": "exclusive",
                   "launch": {"argv": ["x"]}, "ready_timeout": 10}}, 0)

    def tearDown(self):
        self._tmp.cleanup()

    def test_both_conflicts_listed(self):
        p = importer.preview(self.root, self.src)
        kinds = sorted(c["kind"] for c in p["conflicts"] if c["name"] == "relay-a")
        self.assertEqual(kinds, ["engine", "upstream"])

    def test_overwrite_still_refused(self):
        with self.assertRaises(importer.ImportConflict) as ctx:
            importer.apply(self.root, self.src, confirmed=True, overwrite=True)
        self.assertTrue(any(c["kind"] == "engine" for c in ctx.exception.conflicts))
        self.assertEqual(
            _read_af(self.root)["upstreams"]["relay-a"]["base_url"],
            "https://other.example")  # 零写入


class KeyConflictTest(unittest.TestCase):
    """I5：同名同址同模型但密钥不同 → 冲突（密钥值内部比较、预览不显示）；
    overwrite 写入时保留 AF 侧专有字段（anthropic_native 等）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)
        self.src = _make_if_root(self.base)
        seed_upstreams(self.root, {
            "relay-a": {"base_url": "https://relay-a.example",
                        "api_key": "sk-different-key",
                        "models": ["model-a", "model-b"],
                        "anthropic_native": True}})

    def tearDown(self):
        self._tmp.cleanup()

    def test_key_only_difference_is_conflict(self):
        p = importer.preview(self.root, self.src)
        self.assertEqual([c["name"] for c in p["conflicts"]], ["relay-a"])
        self.assertNotIn("sk-different-key", json.dumps(p))  # 冲突理由不含密钥值

    def test_overwrite_preserves_af_only_fields(self):
        out = importer.apply(self.root, self.src, confirmed=True, overwrite=True)
        self.assertEqual(out["status"], "applied")
        rec = _read_af(self.root)["upstreams"]["relay-a"]
        self.assertEqual(rec["api_key"], "sk-if-synthetic-0001")
        self.assertTrue(rec.get("anthropic_native"))  # AF 专有字段不丢


class CasRaceTest(unittest.TestCase):
    """I6：冲突判定绑定被提交的 revision——每次 CAS 尝试内重分析（引擎域同查），
    累加器逐次重置；重试后用新视图判定。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)
        self.src = _make_if_root(self.base)

    def tearDown(self):
        self._tmp.cleanup()

    def test_retry_reanalyzes_against_new_revision(self):
        real_read_profiles = config.read_profiles
        real_write_profiles = config.write_profiles
        state = {"writes": 0}

        def read_profiles(root):
            view = real_read_profiles(root)
            if state["writes"] >= 1:
                # 第一次写入被并发顶掉后：新 revision 里出现同名不同值 → 应判冲突
                view["profiles"]["relay-a"] = {
                    "kind": "cloud", "models": ["z"], "credential_ref": None,
                    "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                    "source": "user", "note": ""}
            return view

        def write_profiles(root, next_map, expected_revision):
            state["writes"] += 1
            if state["writes"] == 1:
                raise config.RevisionConflict(expected_revision + 1)
            return real_write_profiles(root, next_map, expected_revision)

        with unittest.mock.patch.object(config, "read_profiles", read_profiles), \
                unittest.mock.patch.object(config, "write_profiles", write_profiles):
            with self.assertRaises(importer.ImportConflict):
                importer.apply(self.root, self.src, confirmed=True)
        # 零写入：被顶掉的 revision 之后没有再写
        self.assertEqual(state["writes"], 1)
        self.assertNotIn("relay-a", real_read_profiles(self.root)["profiles"])


class FingerprintBindingTest(unittest.TestCase):
    """I7：确认绑定预览——apply 携带 expected_fingerprint，与源现状不符即拒。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)
        self.src = _make_if_root(self.base)

    def tearDown(self):
        self._tmp.cleanup()

    def test_stale_fingerprint_refused(self):
        p = importer.preview(self.root, self.src)
        (self.src / "cloud_provider.yaml").write_text(
            (self.src / "cloud_provider.yaml").read_text() + "\n# touched\n",
            encoding="utf-8")
        with self.assertRaises(importer.ImportSourceError):
            importer.apply(self.root, self.src, confirmed=True,
                           expected_fingerprint=p["source_fingerprint"])

    def test_matching_fingerprint_applies(self):
        p = importer.preview(self.root, self.src)
        out = importer.apply(self.root, self.src, confirmed=True,
                             expected_fingerprint=p["source_fingerprint"])
        self.assertEqual(out["status"], "applied")


class SnapshotConsistencyTest(unittest.TestCase):
    """I8：指纹与被导入数据同源——解析与指纹来自同一次读取（含 -wal 变更）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)
        self.src = _make_if_root(self.base)

    def tearDown(self):
        self._tmp.cleanup()

    def test_whitespace_change_invalidates_fingerprint(self):
        importer.apply(self.root, self.src, confirmed=True)
        (self.src / "cloud_provider.yaml").write_text(
            (self.src / "cloud_provider.yaml").read_text() + "\n", encoding="utf-8")
        out = importer.apply(self.root, self.src, confirmed=True)
        self.assertEqual(out["status"], "applied")  # 不再伪 noop

    def test_wal_change_invalidates_fingerprint(self):
        importer.apply(self.root, self.src, confirmed=True)
        con = sqlite3.connect(self.src / "security.db")
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("INSERT INTO api_keys VALUES ('k-9','d-9','w',NULL,"
                    "'2026-01-01T00:00:00Z',NULL,NULL)")
        con.commit()
        con.close()
        out = importer.apply(self.root, self.src, confirmed=True)
        self.assertEqual(out["status"], "applied")  # -wal 变了 → 不 noop


class NoopContentVerifyTest(unittest.TestCase):
    """I9：noop 需内容复核——导入后被删的 upstream 再次 apply 必须真导入。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)
        self.src = _make_if_root(self.base)

    def tearDown(self):
        self._tmp.cleanup()

    def test_deleted_upstream_reimports_not_noop(self):
        importer.apply(self.root, self.src, confirmed=True)
        _delete_af(self.root, "relay-b")
        out = importer.apply(self.root, self.src, confirmed=True)
        self.assertEqual(out["status"], "applied")
        self.assertIn("relay-b", out["imported_upstreams"])
        self.assertEqual(_read_af(self.root)["upstreams"]["relay-b"]["models"],
                         ["model-c"])


class EnabledAndInvalidTest(unittest.TestCase):
    """I10：IF enabled:false 如实跳过（不激活）；无 base/无模型的坏 provider
    进 invalid 清单，apply 拒写（导入不绕过 AF 校验语义）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_disabled_provider_skipped(self):
        src = self.base / "ifroot"
        src.mkdir()
        (src / "cloud_provider.yaml").write_text(
            "providers:\n"
            "  off-relay:\n"
            "    openai_base: https://off.example/v1\n"
            "    api_key: sk-off-0001\n"
            "    enabled: false\n"
            "    enabled_models:\n"
            "      - m1\n"
            "  on-relay:\n"
            "    openai_base: https://on.example/v1\n"
            "    api_key: sk-on-0001\n"
            "    enabled_models:\n"
            "      - m2\n", encoding="utf-8")
        p = importer.preview(self.root, src)
        self.assertEqual([u["name"] for u in p["upstreams"]], ["on-relay"])
        self.assertIn("off-relay", [s["name"] for s in p["skipped"]])
        out = importer.apply(self.root, src, confirmed=True)
        view = _read_af(self.root)["upstreams"]
        self.assertNotIn("off-relay", view)
        self.assertIn("on-relay", view)

    def test_provider_without_base_is_invalid(self):
        src = self.base / "ifroot2"
        src.mkdir()
        (src / "cloud_provider.yaml").write_text(
            "providers:\n"
            "  broken-relay:\n"
            "    api_key: sk-broken\n"
            "    enabled_models:\n"
            "      - m1\n", encoding="utf-8")
        p = importer.preview(self.root, src)
        self.assertTrue(any(i["name"] == "broken-relay" for i in p["invalid"]))
        with self.assertRaises(importer.ImportSourceError):
            importer.apply(self.root, src, confirmed=True)


class ParserHardeningTest(unittest.TestCase):
    """I11：锚点/别名/多行指示符/重复键一律拒绝（fail-closed 边界补全）。"""

    def test_anchor_rejected(self):
        with self.assertRaises(importer._YamlError):
            importer._parse_yaml_subset("a: &cred secret\nb: *cred\n")

    def test_alias_rejected(self):
        with self.assertRaises(importer._YamlError):
            importer._parse_yaml_subset("a: *alias\n")

    def test_bare_multiline_indicator_rejected(self):
        with self.assertRaises(importer._YamlError):
            importer._parse_yaml_subset("a: |\n")

    def test_duplicate_key_rejected(self):
        with self.assertRaises(importer._YamlError):
            importer._parse_yaml_subset("a: 1\na: 2\n")


class SourceAccessTest(unittest.TestCase):
    """I19：源访问边界——URI 转义（?/# 目录名）、symlink 成员拒、
    不可读成员入 unparseable 而非崩、预览 base_url 脱 userinfo。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_path_with_special_chars_readable(self):
        weird = self.base / "we?rd#dir"
        src = _make_if_root(weird, keys=0)
        p = importer.preview(self.root, src)  # 不抛 = URI 转义正确
        self.assertEqual(p["keys"]["count"], 0)

    def test_symlinked_member_rejected(self):
        src = _make_if_root(self.base, keys=0)
        real = self.base / "real.db"
        real.write_bytes(b"x")
        (src / "security.db").symlink_to(real)
        p = importer.preview(self.root, src)
        self.assertIn("security.db", [u["file"] for u in p["unparseable"]])

    def test_unreadable_yaml_is_unparseable_not_crash(self):
        src = _make_if_root(self.base, keys=0)
        (src / "cloud_provider.yaml").chmod(0o000)
        try:
            p = importer.preview(self.root, src)
            self.assertIn("cloud_provider.yaml", [u["file"] for u in p["unparseable"]])
        finally:
            (src / "cloud_provider.yaml").chmod(0o644)

    def test_userinfo_redacted_in_preview(self):
        src = self.base / "ifroot3"
        src.mkdir()
        (src / "cloud_provider.yaml").write_text(
            "providers:\n"
            "  cred-url:\n"
            "    openai_base: https://user:pass99@cred.example/v1\n"
            "    api_key: sk-x\n"
            "    enabled_models:\n"
            "      - m1\n", encoding="utf-8")
        p = importer.preview(self.root, src)
        self.assertNotIn("pass99", json.dumps(p))
        self.assertEqual(p["upstreams"][0]["base_url"], "https://cred.example")


# ---------- 0.1.8 Task 1：观测数据域只读预览（metadata-only，合成数据） ----------

# IF request_log.db 真实表形（vince-pc 现网取证；列子集按本域消费面钉契约）
_IF_REQUEST_LOG_DDL = """
CREATE TABLE request_log (
  id INTEGER PRIMARY KEY, req_id TEXT NOT NULL, key_name TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL, status INTEGER NOT NULL, ttft_ms REAL,
  tokens_in INTEGER NOT NULL DEFAULT 0, tokens_out INTEGER NOT NULL DEFAULT 0,
  duration_ms REAL NOT NULL DEFAULT 0.0, route TEXT NOT NULL DEFAULT 'local',
  cloud_provider TEXT, error TEXT, timestamp REAL NOT NULL, ts TEXT NOT NULL DEFAULT '',
  tokens_in_cached INTEGER NOT NULL DEFAULT 0, agent TEXT NOT NULL DEFAULT '',
  ua TEXT NOT NULL DEFAULT '', x_app TEXT NOT NULL DEFAULT '',
  cost TEXT NOT NULL DEFAULT 'local', metadata TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE device_power_samples (
  ts INTEGER PRIMARY KEY, platform TEXT NOT NULL, accelerator TEXT NOT NULL DEFAULT '',
  device_id TEXT NOT NULL DEFAULT '', watts REAL NOT NULL, source TEXT NOT NULL
);
CREATE TABLE gpu_power_samples (ts INTEGER, watts REAL);
"""


def _make_obs_root(base: Path, *, with_request_log: bool = True,
                   with_power: bool = True, with_token_stats: bool = True,
                   corrupt_db: bool = False, wal: bool = False,
                   security_keys: int = 0) -> Path:
    src = base / "obsroot"
    src.mkdir(parents=True, exist_ok=True)
    if with_request_log:
        db = src / "request_log.db"
        if corrupt_db:
            db.write_bytes(b"truncated-not-sqlite")
        else:
            con = sqlite3.connect(db)
            con.executescript(_IF_REQUEST_LOG_DDL)
            con.execute("INSERT INTO request_log (req_id, model, status, tokens_in,"
                        " tokens_out, tokens_in_cached, timestamp, ts)"
                        " VALUES ('r1','if-model-a',200,100,20,50,1.0,'2026-12-01T00:00:01Z')")
            con.execute("INSERT INTO request_log (req_id, model, status, tokens_in,"
                        " tokens_out, tokens_in_cached, timestamp, ts)"
                        " VALUES ('r2','if-model-a',200,60,10,30,2.0,'2026-12-01T00:00:02Z')")
            con.execute("INSERT INTO request_log (req_id, model, status, tokens_in,"
                        " tokens_out, tokens_in_cached, timestamp, ts)"
                        " VALUES ('r3','if-model-b',200,5,1,0,3.0,'2026-12-02T00:00:03Z')")
            if with_power:
                con.execute("INSERT INTO device_power_samples VALUES"
                            " (1000,'linux','npu','0',55.5,'test')")
                con.execute("INSERT INTO device_power_samples VALUES"
                            " (2000,'linux','npu','0',60.0,'test')")
            con.commit()
            con.close()
        if wal:
            (src / "request_log.db-wal").write_bytes(b"")
    if security_keys:
        db = src / "security.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE api_keys (id TEXT, digest TEXT, name TEXT,"
                    " models TEXT, created_at TEXT, expires_at TEXT, revoked_at TEXT)")
        for i in range(security_keys):
            con.execute("INSERT INTO api_keys VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (f"k-{i}", f"digest-{i}", f"key-{i}", None,
                         "2026-01-01T00:00:00Z", None, None))
        con.commit()
        con.close()
    if with_token_stats:
        (src / "token-stats.json").write_text(json.dumps({
            "local": {
                "2026-11-07": {"if-model-a": {"prompt_tokens": 10, "generation_tokens": 2,
                                              "requests": 3}},
                "2026-11-08": {"if-model-a": {"prompt_tokens": 5, "generation_tokens": 1,
                                              "requests": 1}},
            },
            "cloud": {
                "2026-11-07": {"if-model-b": {"prompt_tokens": 0, "generation_tokens": 0,
                                              "requests": 2}},
            },
        }), encoding="utf-8")
    return src


class ObservabilityPreviewTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_preview_readonly_with_wal_leaves_source_untouched(self):
        # Review 1：IF 网关可能带 -wal 在跑 —— 只读打开，源文件 mtime 不得变化
        src = _make_obs_root(self.base, wal=True)
        before = {p.name: p.stat().st_mtime_ns
                  for p in src.iterdir() if p.is_file()}
        out = importer.preview_observability(self.root, src)
        self.assertEqual(out["domain"], "observability")
        self.assertEqual(out["request_log"]["rows"], 3)
        after = {p.name: p.stat().st_mtime_ns
                 for p in src.iterdir() if p.is_file()}
        self.assertEqual(before, after)

    def test_preview_metadata_shape(self):
        src = _make_obs_root(self.base)
        out = importer.preview_observability(self.root, src)
        self.assertEqual(out["request_log"]["rows"], 3)
        self.assertEqual(out["request_log"]["first_ts"], "2026-12-01T00:00:01Z")
        self.assertEqual(out["request_log"]["last_ts"], "2026-12-02T00:00:03Z")
        top = out["request_log"]["models"][0]           # 按 requests 降序
        self.assertEqual(top["model"], "if-model-a")
        self.assertEqual(top["requests"], 2)
        self.assertEqual(top["tokens_in"], 160)
        self.assertEqual(top["tokens_in_cached"], 80)
        self.assertEqual(top["tokens_out"], 30)
        self.assertFalse(out["request_log"]["truncated"])
        self.assertEqual(out["power"]["device_rows"], 2)
        self.assertEqual(out["power"]["gpu_rows"], 0)
        self.assertEqual(sorted(out["token_stats"]["sources"]), ["cloud", "local"])
        self.assertEqual(out["token_stats"]["days"], 2)
        self.assertEqual(out["partial"], [])
        self.assertIsNone(out["previous"])
        # metadata-only：无密钥值、无原始行字段
        blob = json.dumps(out)
        self.assertNotIn("api_key", blob)
        self.assertNotIn("req_id", blob)

    def test_preview_models_truncated_at_200(self):
        # Review 3：40 万行级 —— models 封顶 200，SQL 聚合不在 Python 逐行装载
        src = _make_obs_root(self.base)
        con = sqlite3.connect(src / "request_log.db")
        for i in range(210):
            con.execute("INSERT INTO request_log (req_id, model, status, tokens_in,"
                        " tokens_out, tokens_in_cached, timestamp, ts)"
                        " VALUES (?, ?, 200, 1, 1, 0, ?, ?)",
                        (f"rx{i}", f"if-model-{i:03d}", float(i),
                         f"2026-12-03T00:00:{i:02d}Z"))
        con.commit()
        con.close()
        out = importer.preview_observability(self.root, src)
        self.assertTrue(out["request_log"]["truncated"])
        self.assertEqual(len(out["request_log"]["models"]), 200)

    def test_preview_missing_sources(self):
        both = _make_obs_root(self.base, with_request_log=False,
                              with_token_stats=False)
        with self.assertRaises(importer.ImportSourceError):
            importer.preview_observability(self.root, both)
        part = _make_obs_root(self.base / "p2", with_token_stats=False)
        out = importer.preview_observability(self.root, part)
        self.assertTrue(out["partial"])
        self.assertIn("token-stats.json", out["partial"][0])

    def test_preview_corrupt_db(self):
        src = _make_obs_root(self.base, corrupt_db=True)
        with self.assertRaises(importer.ImportSourceError):
            importer.preview_observability(self.root, src)

    def test_preview_fingerprint_content_bound(self):
        # 指纹 = 源内容摘要（安全评审）：纯 mtime/size 触碰不改指纹；
        # 内容变化（追加行）必改指纹
        src = _make_obs_root(self.base)
        fp1 = importer.preview_observability(self.root, src)["source_fingerprint"]
        fp2 = importer.preview_observability(self.root, src)["source_fingerprint"]
        self.assertEqual(fp1, fp2)
        os.utime(src / "token-stats.json", ns=(1_000_000_000, 1_000_000_000))
        os.utime(src / "request_log.db", ns=(1_000_000_000, 1_000_000_000))
        fp3 = importer.preview_observability(self.root, src)["source_fingerprint"]
        self.assertEqual(fp1, fp3)
        con = sqlite3.connect(src / "request_log.db")
        con.execute("INSERT INTO request_log (req_id, model, status, tokens_in,"
                    " tokens_out, tokens_in_cached, timestamp, ts)"
                    " VALUES ('r9','if-model-a',200,1,1,0,9.0,'2026-12-05T00:00:00Z')")
        con.commit()
        con.close()
        fp4 = importer.preview_observability(self.root, src)["source_fingerprint"]
        self.assertNotEqual(fp1, fp4)

    def test_preview_security_metadata(self):
        # PR-61 评审 #2（2026-12-04 用户裁定）：security.db 随观测数据域转换导入
        src = _make_obs_root(self.base, security_keys=2)
        out = importer.preview_observability(self.root, src)
        self.assertEqual(out["security"]["count"], 2)
        self.assertFalse(out["security"]["migratable"])
        bare = _make_obs_root(self.base / "b2", security_keys=0)
        out2 = importer.preview_observability(self.root, bare)
        self.assertEqual(out2["security"]["count"], 0)


class ObservabilityApplyTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)
        self.src = _make_obs_root(self.base)
        self.fp = importer.preview_observability(self.root, self.src)["source_fingerprint"]
        self.ledger = self.root / "data" / "import_observability.json"

    def tearDown(self):
        self._tmp.cleanup()

    def test_apply_unconfirmed_rejected(self):
        with self.assertRaises(importer.ImportConfirmationRequired):
            importer.apply_observability(self.root, self.src)
        self.assertFalse(self.ledger.exists())

    def test_apply_writes_metadata_ledger_only(self):
        out = importer.apply_observability(self.root, self.src, confirmed=True,
                                           expected_fingerprint=self.fp)
        self.assertEqual(out["status"], "applied")
        self.assertEqual(out["fingerprint"], self.fp)
        self.assertEqual(out["summary"]["rows"], 3)
        self.assertEqual(out["summary"]["device_rows"], 2)
        self.assertEqual(out["summary"]["days"], 2)
        led = json.loads(self.ledger.read_text(encoding="utf-8"))
        self.assertEqual(led["status"], "applied")
        self.assertEqual(led["source_fingerprint"], self.fp)
        self.assertIn("applied_at", led)
        # metadata-only 红线：AF 根除台账外无新增文件（无原始行落库、无 .db）
        data_files = {p.name for p in (self.root / "data").iterdir()}
        self.assertEqual(data_files, {"import_observability.json"})
        dbs = [p for p in self.root.rglob("*") if p.suffix in (".db", ".sqlite")]
        self.assertEqual(dbs, [])

    def test_apply_reruns_after_ledger_deleted(self):
        # Review 4：台账被手工删除 → 不误报 noop，幂等重写
        first = importer.apply_observability(self.root, self.src, confirmed=True,
                                             expected_fingerprint=self.fp)
        self.ledger.unlink()
        again = importer.apply_observability(self.root, self.src, confirmed=True)
        self.assertEqual(again["status"], "applied")
        self.assertEqual(again["fingerprint"], first["fingerprint"])
        self.assertEqual(again["summary"], first["summary"])

    def test_apply_same_source_noop(self):
        first = importer.apply_observability(self.root, self.src, confirmed=True,
                                             expected_fingerprint=self.fp)
        out = importer.apply_observability(self.root, self.src, confirmed=True)
        self.assertEqual(out["status"], "noop")
        self.assertEqual(out["applied_at"], first["applied_at"])
        self.assertEqual(out["summary"], first["summary"])

    def test_apply_stale_fingerprint_rejected(self):
        importer.apply_observability(self.root, self.src, confirmed=True,
                                     expected_fingerprint=self.fp)
        con = sqlite3.connect(self.src / "request_log.db")
        con.execute("INSERT INTO request_log (req_id, model, status, tokens_in,"
                    " tokens_out, tokens_in_cached, timestamp, ts)"
                    " VALUES ('ra','if-model-a',200,1,1,0,9.5,'2026-12-05T00:00:09Z')")
        con.commit()
        con.close()
        with self.assertRaises(importer.ImportSourceError):
            importer.apply_observability(self.root, self.src, confirmed=True,
                                         expected_fingerprint=self.fp)


# ---------- 0.1.8 Task 3：已装能力包清单导入域（catalog 比对处置） ----------

def _make_packs_root(base: Path) -> Path:
    """IF 侧 packs/state.json —— 形态对齐 vince-pc 现网取证（含 failed 条目）。"""
    src = base / "packsroot"
    (src / "packs").mkdir(parents=True, exist_ok=True)
    (src / "packs" / "state.json").write_text(json.dumps({
        "llm.stub-echo": {
            "pack_id": "llm.stub-echo", "pack_version": "1.0.0",
            "status": "installed", "stage": "ready",
            "installed_at": "2026-11-20T10:00:00Z",
            "ownership": {"marker_version": 1, "role": "owned",
                          "gpu_devices": ["0"]},
        },
        "vl.demo-pack": {
            "pack_id": "vl.demo-pack", "pack_version": "0.9.0",
            "status": "failed", "stage": "isolated_healthcheck",
            "error": "healthcheck_error: exec format error",
            "installed_at": None, "ownership": None,
        },
    }), encoding="utf-8")
    return src


class PacksImportTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)
        self.src = _make_packs_root(self.base)
        self.fp = importer.preview_packs(self.root, self.src)["source_fingerprint"]
        self.ledger = self.root / "data" / "import_packs.json"

    def tearDown(self):
        self._tmp.cleanup()

    def test_preview_lists_entries_with_failed_shape(self):
        out = importer.preview_packs(self.root, self.src)
        self.assertEqual(out["domain"], "packs")
        self.assertEqual(len(out["packs"]), 2)
        by_id = {p["pack_id"]: p for p in out["packs"]}
        ok = by_id["llm.stub-echo"]
        self.assertEqual(ok["status"], "installed")
        self.assertEqual(ok["gpu_devices"], ["0"])
        bad = by_id["vl.demo-pack"]
        self.assertEqual(bad["status"], "failed")
        self.assertEqual(bad["stage"], "isolated_healthcheck")
        self.assertIn("exec format error", bad["error"])
        self.assertIsNone(bad["installed_at"])
        self.assertIsNone(bad["gpu_devices"])

    def test_preview_failed_entry_recorded_only(self):
        # Review 2：vince-pc 现网真实形态（failed + null installed_at/ownership）
        out = importer.preview_packs(self.root, self.src)
        match = {m["pack_id"]: m for m in out["catalog_match"]}
        self.assertIn("仅记录", match["vl.demo-pack"]["guidance"])

    def test_preview_catalog_match(self):
        out = importer.preview_packs(self.root, self.src)
        match = {m["pack_id"]: m for m in out["catalog_match"]}
        self.assertTrue(match["llm.stub-echo"]["in_af_catalog"])
        self.assertIn("已有条目", match["llm.stub-echo"]["guidance"])
        self.assertFalse(match["vl.demo-pack"]["in_af_catalog"])
        self.assertIn("无对应条目", match["vl.demo-pack"]["guidance"])

    def test_preview_missing_state(self):
        empty = self.base / "emptyroot"
        empty.mkdir()
        with self.assertRaises(importer.ImportSourceError):
            importer.preview_packs(self.root, empty)

    def test_preview_bad_state_json(self):
        bad = self.base / "badroot"
        (bad / "packs").mkdir(parents=True)
        (bad / "packs" / "state.json").write_text("{not json", encoding="utf-8")
        with self.assertRaises(importer.ImportSourceError):
            importer.preview_packs(self.root, bad)

    def test_apply_full_chain(self):
        with self.assertRaises(importer.ImportConfirmationRequired):
            importer.apply_packs(self.root, self.src)
        self.assertFalse(self.ledger.exists())
        out = importer.apply_packs(self.root, self.src, confirmed=True,
                                   expected_fingerprint=self.fp)
        self.assertEqual(out["status"], "applied")
        self.assertEqual(out["summary"]["packs"], 2)
        self.assertEqual(out["summary"]["installed"], 1)
        self.assertEqual(json.loads(self.ledger.read_text(encoding="utf-8"))["status"],
                         "applied")
        again = importer.apply_packs(self.root, self.src, confirmed=True)
        self.assertEqual(again["status"], "noop")
        self.assertEqual(again["applied_at"], out["applied_at"])
        self.ledger.unlink()
        rerun = importer.apply_packs(self.root, self.src, confirmed=True)
        self.assertEqual(rerun["status"], "applied")
        self.assertEqual(rerun["fingerprint"], out["fingerprint"])

    def test_packs_fingerprint_content_bound(self):
        # 同 size + 同 mtime 的内容替换 → 指纹必变（内容摘要，非 stat）
        fp1 = importer.preview_packs(self.root, self.src)["source_fingerprint"]
        sp = self.src / "packs" / "state.json"
        doc = json.loads(sp.read_text(encoding="utf-8"))
        before = sp.read_bytes()
        # 字节级等长替换（"ready"→"read0"）：size 不变，纯内容变化
        assert b'"stage": "ready"' in before
        after = before.replace(b'"stage": "ready"', b'"stage": "read0"', 1)
        assert len(after) == len(before)
        sp.write_bytes(after)
        os.utime(sp, ns=(1_000_000_000, 1_000_000_000))
        st = sp.stat()
        assert (st.st_size, st.st_mtime_ns) == (
            len(after), 1_000_000_000)
        fp2 = importer.preview_packs(self.root, self.src)["source_fingerprint"]
        self.assertNotEqual(fp1, fp2)

    def test_pack_error_bounded(self):
        sp = self.src / "packs" / "state.json"
        doc = json.loads(sp.read_text(encoding="utf-8"))
        doc["vl.demo-pack"]["error"] = "E" * 500
        sp.write_text(json.dumps(doc), encoding="utf-8")
        out = importer.preview_packs(self.root, self.src)
        bad = next(p for p in out["packs"] if p["pack_id"] == "vl.demo-pack")
        self.assertLessEqual(len(bad["error"]), 200)

    def test_ledger_permissions_0600(self):
        importer.apply_packs(self.root, self.src, confirmed=True,
                             expected_fingerprint=self.fp)
        mode = (self.root / "data" / "import_packs.json").stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)
        obs_src = _make_obs_root(self.base / "obs")
        obs_fp = importer.preview_observability(self.root, obs_src)["source_fingerprint"]
        importer.apply_observability(self.root, obs_src, confirmed=True,
                                     expected_fingerprint=obs_fp)
        mode2 = (self.root / "data" / "import_observability.json").stat().st_mode & 0o777
        self.assertEqual(mode2, 0o600)

    def test_apply_never_touches_engines(self):
        # 包清单红线：不写 engines.json / 不碰权重与 runtime
        before = sorted(str(p.relative_to(self.root))
                        for p in self.root.rglob("*") if p.is_file())
        importer.apply_packs(self.root, self.src, confirmed=True,
                             expected_fingerprint=self.fp)
        after = sorted(str(p.relative_to(self.root))
                       for p in self.root.rglob("*") if p.is_file())
        self.assertEqual(after, before + ["data/import_packs.json"])
        self.assertFalse((self.root / "config" / "engines.json").exists())


class ObservabilityHardeningTest(unittest.TestCase):
    """0.1.8 安全评审修复：symlink 拒绝 / URI 无歧义 / 聚合输入界。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_symlinked_db_rejected(self):
        # 评审 1：源成员是符号链接 → fail-closed（不追随到源目录之外）
        src = _make_obs_root(self.base / "s1")
        outside = self.base / "outside.db"
        (src / "request_log.db").rename(outside)   # 真库挪到源目录之外
        (src / "request_log.db").symlink_to(outside)  # 源内留符号链接
        with self.assertRaises(importer.ImportSourceError):
            importer.preview_observability(self.root, src)

    def test_symlinked_packs_state_rejected(self):
        src = _make_packs_root(self.base / "s2")
        real = src / "packs" / "state.json"
        (src / "packs" / "state.real.json").write_text(
            real.read_text(encoding="utf-8"), encoding="utf-8")
        real.unlink()
        (src / "packs" / "state.json").symlink_to(src / "packs" / "state.real.json")
        with self.assertRaises(importer.ImportSourceError):
            importer.preview_packs(self.root, src)

    def test_oversized_model_name_rejected(self):
        # 评审 6：模型名超长 → fail-closed（GROUP BY 键不受输入界约束则临时存储无界）
        src = _make_obs_root(self.base / "s3")
        con = sqlite3.connect(src / "request_log.db")
        con.execute("INSERT INTO request_log (req_id, model, status, tokens_in,"
                    " tokens_out, tokens_in_cached, timestamp, ts)"
                    " VALUES ('rz', ?, 200, 1, 1, 0, 9.0, '2026-12-04T00:00:00Z')",
                    ("m" * 300,))
        con.commit()
        con.close()
        with self.assertRaises(importer.ImportSourceError):
            importer.preview_observability(self.root, src)

    def test_uri_special_chars_in_source_path(self):
        # 评审 2：路径含 ? # 空格 与非 ASCII → URI 序列化无歧义，预览可用
        src = _make_obs_root(self.base / "od d?x#y 统")
        out = importer.preview_observability(self.root, src)
        self.assertEqual(out["request_log"]["rows"], 3)
        fp1 = out["source_fingerprint"]
        fp2 = importer.preview_observability(self.root, src)["source_fingerprint"]
        self.assertEqual(fp1, fp2)


class ObservabilitySnapshotIntegrityTest(unittest.TestCase):
    """安全评审 R3：WAL 帧入快照与指纹 / 成员上限 / 暂存失败清理。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_wal_frames_included_in_snapshot(self):
        # 未 checkpoint 的已提交行只存在于 -wal —— 快照必须包含（此前漏写 staged wal）
        src = _make_obs_root(self.base / "w1")
        con = sqlite3.connect(src / "request_log.db")
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("INSERT INTO request_log (req_id, model, status, tokens_in,"
                    " tokens_out, tokens_in_cached, timestamp, ts)"
                    " VALUES ('rw','if-model-a',200,1,1,0,9.9,'2026-12-06T00:00:00Z')")
        con.commit()
        try:
            out = importer.preview_observability(self.root, src)
            self.assertEqual(out["request_log"]["rows"], 4)
        finally:
            con.close()

    def test_security_wal_in_fingerprint_and_count(self):
        src = _make_obs_root(self.base, security_keys=1)
        con = sqlite3.connect(src / "security.db")
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("INSERT INTO api_keys VALUES"
                    " ('kx','dx','key-x',NULL,'2026-01-01T00:00:00Z',NULL,NULL)")
        con.commit()
        try:
            out1 = importer.preview_observability(self.root, src)
            self.assertEqual(out1["security"]["count"], 2)
            self.assertTrue((src / "security.db-wal").stat().st_size > 0)
            (src / "security.db-wal").write_bytes(b"")   # 仅 -wal 内容变化
            out2 = importer.preview_observability(self.root, src)
            self.assertEqual(out2["security"]["count"], 1)
            self.assertNotEqual(out1["source_fingerprint"],
                                out2["source_fingerprint"])
        finally:
            con.close()

    def test_stage_member_cap(self):
        src = _make_obs_root(self.base / "cap")
        (src / "token-stats.json").write_bytes(b"x" * 4096)
        with unittest.mock.patch.object(importer, "_OBS_MEMBER_MAX", 1024):
            with self.assertRaises(importer.ImportSourceError):
                importer.preview_observability(self.root, src)

    def test_stage_cleanup_on_failure(self):
        import glob
        src = _make_obs_root(self.base / "cl")
        pattern = str(Path(tempfile.gettempdir()) / "af-import-obs-*")
        before = set(glob.glob(pattern))
        with unittest.mock.patch.object(importer.hashlib, "sha256",
                                        side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                importer.preview_observability(self.root, src)
        self.assertEqual(set(glob.glob(pattern)), before)  # 无新增残留

    def test_oversized_json_member_rejected(self):
        # 安全复审⑤：JSON 成员（token-stats / packs-state）按台账级文件设独立
        # 上限（_OBS_JSON_MAX），8GiB 快照上限不得成为 JSON 解析的峰值内存口子
        root = _make_obs_root(self.base / "js")
        (root / "token-stats.json").write_bytes(b'{"x": "' + b"a" * 4096 + b'"}')
        with unittest.mock.patch.object(importer, "_OBS_JSON_MAX", 1024):
            with self.assertRaises(importer.ImportSourceError):
                importer.preview_observability(self.root, root)

    def test_oversized_packs_json_rejected(self):
        root = _make_packs_root(self.base / "pjs")
        (root / "packs" / "state.json").write_bytes(b'{"p": "' + b"a" * 4096 + b'"}')
        with unittest.mock.patch.object(importer, "_OBS_JSON_MAX", 1024):
            with self.assertRaises(importer.ImportSourceError):
                importer.preview_packs(self.root, root)


class FinalReviewFixTest(unittest.TestCase):
    """终审修复通道：快照一致性/台账完整性/security 界与翻译/源成员拒绝/
    包记录校验/账本临时件。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_snapshot_coherence_verified(self):
        # 终审 I2：main/wal 独立读取窗口内源 checkpoint → 摘要复核不一致拒收
        src = self.base / "src"
        src.mkdir()
        dbp = src / "request_log.db"
        con = sqlite3.connect(dbp)
        con.execute("PRAGMA journal_mode=wal")
        con.execute("CREATE TABLE request_log (ts TEXT, model TEXT, tokens_in INTEGER,"
                    " tokens_in_cached INTEGER, tokens_out INTEGER, status INTEGER)")
        con.execute("INSERT INTO request_log VALUES ('2026-12-01T00:00:00Z','m',1,0,1,200)")
        con.commit()  # 连接保持打开：wal 存活（close 会 checkpoint 掉 wal）
        try:
            real_copy = importer._copy_member
            state = {"n": 0}

            def copying_then_checkpoint(src_path, dst_path):
                out = real_copy(src_path, dst_path)
                state["n"] += 1
                if state["n"] == 1:  # main 已暂存 → 源 checkpoint（wal 归并+截断）
                    c2 = sqlite3.connect(dbp)
                    c2.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    c2.close()
                return out

            with unittest.mock.patch.object(importer, "_copy_member",
                                            side_effect=copying_then_checkpoint):
                with self.assertRaises(importer.ImportSourceError):
                    importer.preview_observability(self.root, src)
        finally:
            con.close()

    def test_ledger_persists_full_aggregates(self):
        # 终审 I3：台账保全部转换元数据（时间范围/模型聚合/token 源/migratable）
        root = _make_obs_root(self.base / "obs")
        importer.apply_observability(self.root, root, confirmed=True)
        ledger = json.loads((self.root / "data" / "import_observability.json")
                            .read_text(encoding="utf-8"))
        rl = ledger["request_log"]
        self.assertEqual(rl["rows"], 3)
        self.assertTrue(rl["first_ts"])
        m0 = rl["models"][0]
        self.assertIn("tokens_in", m0)
        self.assertGreater(m0["tokens_in"], 0)
        self.assertIn("migratable", ledger["security"])
        self.assertFalse(ledger["security"]["migratable"])
        self.assertIn("sources", ledger["token_stats"])

    def test_security_oversized_rejected(self):
        # 终审 I5a：security.db 主/wal 用台账级上限（8GiB 不得成内存口子）
        root = _make_obs_root(self.base / "obs")
        (root / "security.db").write_bytes(b"x" * 4096)
        with unittest.mock.patch.object(importer, "_OBS_JSON_MAX", 1024):
            with self.assertRaises(importer.ImportSourceError):
                importer.preview_observability(self.root, root)

    def test_security_corrupt_translated_to_400(self):
        # 终审 I5b：security.db 损坏 → ImportSourceError（端点 400），不炸处理器
        root = _make_obs_root(self.base / "obs")
        (root / "security.db").write_bytes(b"truncated-not-sqlite")
        with self.assertRaises(importer.ImportSourceError):
            importer.preview_observability(self.root, root)

    def test_symlinked_wal_rejected(self):
        # 终审 I6：sidecar 符号链接必须拒收（当缺席 = 静默缺行）
        src = _make_obs_root(self.base / "obs")
        real = tempfile.mkdtemp(prefix="af-wal-target-")
        target = Path(real) / "elsewhere.db-wal"
        target.write_bytes(b"x" * 32)
        wal = src / "request_log.db-wal"
        wal.unlink(missing_ok=True)
        wal.symlink_to(target)
        with self.assertRaises(importer.ImportSourceError):
            importer.preview_observability(self.root, src)

    def test_symlinked_packs_dir_rejected(self):
        # 终审 I6：O_NOFOLLOW 只护末段 —— packs/ 目录本身为链接须拒收
        src = _make_packs_root(self.base / "psrc")
        outside = tempfile.mkdtemp(prefix="af-packs-target-")
        (Path(outside) / "state.json").write_text("{}", encoding="utf-8")
        real_dir = src / "packs-real"
        src.joinpath("packs").rename(real_dir)
        (src / "packs").symlink_to(outside)
        with self.assertRaises(importer.ImportSourceError):
            importer.preview_packs(self.root, src)

    def test_pack_records_validated(self):
        # 终审 I7：非对象记录 / 非字符串 pack_id → 400（不得空导入或排序炸）
        for bad in ('{"x": "not-a-dict"}',
                    '{"x": {"pack_id": 123, "status": "installed"}}'):
            root = _make_packs_root(self.base / "pk")
            (root / "packs" / "state.json").write_text(bad, encoding="utf-8")
            with self.subTest(bad=bad):
                with self.assertRaises(importer.ImportSourceError):
                    importer.preview_packs(self.root, root)

    def test_pack_gpu_devices_normalized(self):
        # 终审 I7（顺带）：gpu_devices 元素规范化为字符串列表（线格式稳定）
        root = _make_packs_root(self.base / "pk")
        state = json.loads((root / "packs" / "state.json").read_text(encoding="utf-8"))
        first = next(iter(state.values()))
        first["ownership"] = {"gpu_devices": [0, 1]}
        (root / "packs" / "state.json").write_text(json.dumps(state), encoding="utf-8")
        out = importer.preview_packs(self.root, root)
        row = next(p for p in out["packs"] if p["gpu_devices"] is not None)
        self.assertEqual(row["gpu_devices"], ["0", "1"])

    def test_state_write_survives_orphan_tmp(self):
        # 终审 I8：遗留 .tmp 孤儿（旧固定命名）不得挡后续写入；replace 失败即清理
        obs = _make_obs_root(self.base / "obs")
        (self.root / "data").mkdir(parents=True, exist_ok=True)
        (self.root / "data" / "import_observability.json.tmp").write_text("orphan")
        importer.apply_observability(self.root, obs, confirmed=True)  # 成功即过
        ledger = self.root / "data" / "import_observability.json"
        self.assertTrue(ledger.exists())
        real_replace = os.replace
        with unittest.mock.patch.object(importer.os, "replace",
                                        side_effect=[OSError("boom"), real_replace]):
            with self.assertRaises(OSError):
                importer.apply_packs(self.root, _make_packs_root(self.base / "pk"),
                                     confirmed=True)
        leftovers = list((self.root / "data").glob("import_packs.json.tmp*"))
        self.assertEqual(leftovers, [])
        importer.apply_packs(self.root, _make_packs_root(self.base / "pk2"),
                             confirmed=True)  # 重试成功


class UpstreamWriteNamespaceTest(unittest.TestCase):
    """安全评审 #7：上游凭据命名空间隔离——_write_af_upstreams 对既有条目
    的 credential_ref 不得把明文写进 keys/（网关鉴权域）；污染一并消毒。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_existing_keys_ref_rewritten_to_upstreams_domain(self):
        config.write_secret(self.root, "keys/auth-key", "sk-auth-value")
        cur = {"u1": {
            "base_url": "https://relay-a.example", "api_key": "sk-if-new",
            "models": ["m1"],
            "_prof": {"kind": "cloud", "credential_ref": "keys/auth-key",
                      "ingress": {"openai": True, "anthropic": True},
                      "enabled": True, "source": "user", "note": ""},
            "_bnd": {"openai_base_url": "https://relay-a.example",
                     "host_scope": "this-host"},
        }}
        importer._write_af_upstreams(self.root, cur, 0, 0)
        prof = config.read_profiles(self.root)["profiles"]["u1"]
        self.assertEqual(prof["credential_ref"], "upstreams/u1")
        self.assertEqual(config.read_secret(self.root, "upstreams/u1"),
                         "sk-if-new")
        # 鉴权域槽位不被上游写路径触碰
        self.assertEqual(config.read_secret(self.root, "keys/auth-key"),
                         "sk-auth-value")


# 0.1.9 B 导入分类 fixture：cloud 双端点 / cloud openai-only / 本地引擎（回环）三形态
IF_YAML_CLASSIFIED = """\
providers:
  relay-a:
    openai_base: https://relay-a.example/v1
    anthropic_base: https://relay-a.example/anthropic/v1
    api_key: sk-if-synthetic-0001
    enabled_models:
      - model-a
  relay-oo:
    openai_base: https://relay-oo.example/v1
    api_key: sk-if-synthetic-0002
    enabled_models:
      - model-oo
  local-engine:
    openai_base: http://127.0.0.1:10100/v1
    anthropic_base: http://127.0.0.1:10100/v1
    api_key: sk-if-synthetic-0003
    enabled_models:
      - engine-model-x
"""


class ImportClassificationTest(unittest.TestCase):
    """0.1.9 B 导入分类：IF 本地引擎 upstream（回环端点 provider）默认禁用 +
    来源标注；anthropic 接入声明随导入落值；preview 逐条展示分类/ingress/直通桥接。

    分类判据（实测 IF ~/.inferfabric/cloud_provider.yaml 形态）：openai_base
    host 为回环（127.* / localhost / ::1）的 provider = IF 本机引擎适配端
    （如 opencodex → 127.0.0.1:10100）；非回环 = 云 relay。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        self.src = _make_if_root(self.base / "ifsrc",
                                 yaml_text=IF_YAML_CLASSIFIED)
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def _row(self, preview, name):
        return next(u for u in preview["upstreams"] if u["name"] == name)

    def test_preview_classifies_cloud_vs_engine_with_mode(self):
        p = importer.preview(self.root, self.src)
        a = self._row(p, "relay-a")
        self.assertEqual(a["category"], "cloud")
        self.assertIs(a["enabled"], True)
        self.assertIs(a["ingress_anthropic"], True)
        self.assertEqual(a["anthropic_mode"], "passthrough")  # 双端点 → 直通
        self.assertEqual(a["anthropic_base_url"],
                         "https://relay-a.example/anthropic/v1")
        oo = self._row(p, "relay-oo")
        self.assertEqual(oo["category"], "cloud")
        self.assertEqual(oo["anthropic_mode"], "bridge")  # OpenAI-only → 桥接
        self.assertIsNone(oo["anthropic_base_url"])
        eng = self._row(p, "local-engine")
        self.assertEqual(eng["category"], "engine")
        self.assertIs(eng["enabled"], False)  # 引擎条目默认禁用
        self.assertIs(eng["ingress_anthropic"], True)
        self.assertEqual(eng["anthropic_mode"], "passthrough")
        # 密钥值绝不进预览
        self.assertNotIn("sk-if-synthetic-0003", json.dumps(p))

    def test_apply_engine_entry_disabled_with_source_note(self):
        importer.apply(self.root, self.src, confirmed=True, source_host="mac-a")
        prof = config.read_profiles(self.root)["profiles"]
        eng = prof[config.derive_profile_id("local-engine")]
        self.assertIs(eng["enabled"], False)
        self.assertEqual(eng["source"], "if-import")
        self.assertIn("本地引擎", eng["note"])
        self.assertIn("mac-a", eng["note"])  # note 标注来源机器
        self.assertIs(eng["ingress"]["anthropic"], True)  # 接入声明落值
        bnd = config.read_bindings(self.root)["bindings"]
        eb = bnd[config.derive_profile_id("local-engine")]
        self.assertEqual(eb["openai_base_url"], "http://127.0.0.1:10100")
        self.assertEqual(eb["anthropic_base_url"], "http://127.0.0.1:10100")
        # 云条目照常启用
        self.assertIs(prof[config.derive_profile_id("relay-oo")]["enabled"], True)
        self.assertEqual(prof[config.derive_profile_id("relay-oo")]["note"], "")

    def test_apply_dual_endpoint_gets_stripped_anthropic_origin(self):
        importer.apply(self.root, self.src, confirmed=True)
        bnd = config.read_bindings(self.root)["bindings"]
        ab = bnd[config.derive_profile_id("relay-a")]
        self.assertEqual(ab["anthropic_base_url"],
                         "https://relay-a.example/anthropic")  # /v1 剥离（AF 约定）
        ob = bnd[config.derive_profile_id("relay-oo")]
        self.assertNotIn("anthropic_base_url", ob)  # openai-only 不派生端点

    def test_apply_without_source_host_note_unlabeled_but_disabled(self):
        importer.apply(self.root, self.src, confirmed=True)
        eng = config.read_profiles(self.root)["profiles"][
            config.derive_profile_id("local-engine")]
        self.assertIs(eng["enabled"], False)
        self.assertIn("本地引擎", eng["note"])
        self.assertIn("未标注", eng["note"])

    def test_apply_reimport_after_admin_toggle_stays_enabled(self):
        # 幂等重导不翻管理员改过的开关：同内容（_record_equal）→ skipped，
        # admin 手动 enable 的引擎条目保持启用
        importer.apply(self.root, self.src, confirmed=True)
        pid = config.derive_profile_id("local-engine")
        profs = config.read_profiles(self.root)["profiles"]
        profs[pid]["enabled"] = True
        config.write_profiles(self.root, profs,
                              config.read_profiles(self.root)["revision"])
        out = importer.apply(self.root, self.src, confirmed=True)
        self.assertIn("local-engine", out["skipped"])
        self.assertIs(config.read_profiles(self.root)["profiles"][pid]["enabled"],
                      True)


IF_YAML_SEC = """\
providers:
  relay-sh:
    openai_base: https://user:secret9@relay-sh.example/v1
    anthropic_base: https://user:secret9@relay-sh.example/anthropic/v1
    api_key: sk-if-synthetic-0007
    enabled_models:
      - model-sh
  loop-dec:
    openai_base: http://2130706433:10100/v1
    enabled_models:
      - model-dec
  loop-hex:
    openai_base: http://0x7f.0.0.1:10100/v1
    enabled_models:
      - model-hex
  loop-mapped:
    openai_base: "http://[::ffff:127.0.0.1]:10100/v1"
    enabled_models:
      - model-mapped
"""


class ImportClassificationSecurityTest(unittest.TestCase):
    """Task 4 安全评审 #3：分类绕过/明文落盘/noop 目的地失真/source_host 深度防御。

    - 回环判定必须覆盖数值缩写（十进制 2130706433、hex 0x7f.*、IPv4-mapped ::ffff:127.x）
      ——只认 "127." 前缀/localhost/::1 时，伪装成云的回环端点默认启用（串机黑洞）。
    - base URL 携带 userinfo（user:pass@）时绝不能落 bindings.json（凭据明文不进配置文件）。
    - 源声明的 anthropic 目的地计入内容等价：变了就是冲突/noop 失效，不得静默沿用旧落点。
    - source_host 在 importer 层再验一道（HTTP 层之外的直接库调用方）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_loopback_numeric_shorthand_classified_engine(self):
        src = _make_if_root(self.base / "ifsec", yaml_text=IF_YAML_SEC)
        p = importer.preview(self.root, src)
        rows = {u["name"]: u for u in p["upstreams"]}
        for name in ("loop-dec", "loop-hex", "loop-mapped"):
            self.assertEqual(rows[name]["category"], "engine", name)
            self.assertIs(rows[name]["enabled"], False, name)
        self.assertEqual(rows["relay-sh"]["category"], "cloud")

    def test_userinfo_never_persisted_and_never_in_preview(self):
        src = _make_if_root(self.base / "ifsec", yaml_text=IF_YAML_SEC)
        p = importer.preview(self.root, src)
        self.assertNotIn("secret9", json.dumps(p))  # 预览零明文
        importer.apply(self.root, src, confirmed=True)
        bnds = config.read_bindings(self.root)["bindings"]
        sh = bnds[config.derive_profile_id("relay-sh")]
        self.assertEqual(sh["openai_base_url"], "https://relay-sh.example")
        self.assertEqual(sh["anthropic_base_url"], "https://relay-sh.example/anthropic")
        self.assertNotIn("secret9", json.dumps(config.read_bindings(self.root)))

    def test_reimport_detects_changed_anthropic_destination(self):
        src1 = _make_if_root(self.base / "ifsec1", yaml_text=IF_YAML_CLASSIFIED)
        importer.apply(self.root, src1, confirmed=True)
        changed = IF_YAML_CLASSIFIED.replace(
            "https://relay-a.example/anthropic/v1", "https://other.example/anthropic/v1")
        src2 = _make_if_root(self.base / "ifsec2", yaml_text=changed)
        with self.assertRaises(importer.ImportConflict):
            importer.apply(self.root, src2, confirmed=True)  # 目的地变了 ≠ noop/skip
        bnd = config.read_bindings(self.root)["bindings"][
            config.derive_profile_id("relay-a")]
        self.assertEqual(bnd["anthropic_base_url"],
                         "https://relay-a.example/anthropic")  # 旧落点未被静默沿用误报

    def test_apply_rejects_unsafe_source_host_at_library_layer(self):
        src = _make_if_root(self.base / "ifsec", yaml_text=IF_YAML_CLASSIFIED)
        for bad in ("bad\nhost", "x" * 101, "", 123):
            with self.assertRaises(importer.ImportSourceError, msg=repr(bad)):
                importer.apply(self.root, src, confirmed=True, source_host=bad)


class ImportUrlHardeningTest(unittest.TestCase):
    """Task 4 安全评审 #4：URL 硬化——/v1 双剥不等价、query/fragment 不落盘、
    端口/主机名校验 fail-closed（不 500）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_stored_v1_form_is_not_equivalent_to_af_form(self):
        # 既有 binding 的 anthropic 端点带 /v1（非 AF 约定形）≠ 源声明（剥离形）：
        # 逐字直通落点不同 → 冲突，overwrite 时归一为 AF 形；不得二次剥离后判等
        seed_upstreams(self.root, {
            "relay-a": {"base_url": "https://relay-a.example",
                        "api_key": "sk-if-synthetic-0001", "models": ["model-a"],
                        "anthropic_base_url": "https://relay-a.example/anthropic/v1"}})
        src = _make_if_root(self.base / "ifv1", yaml_text=IF_YAML_CLASSIFIED)
        with self.assertRaises(importer.ImportConflict):
            importer.apply(self.root, src, confirmed=True)
        importer.apply(self.root, src, confirmed=True, overwrite=True)
        bnd = config.read_bindings(self.root)["bindings"][
            config.derive_profile_id("relay-a")]
        self.assertEqual(bnd["anthropic_base_url"],
                         "https://relay-a.example/anthropic")  # 归一为 AF 形

    def test_query_and_fragment_dropped_from_binding(self):
        yaml_q = IF_YAML.replace(
            "openai_base: https://relay-a.example/v1",
            "openai_base: https://relay-a.example/v1?api_token=sk-query-secret#frag")
        src = _make_if_root(self.base / "ifq", yaml_text=yaml_q)
        p = importer.preview(self.root, src)
        self.assertNotIn("sk-query-secret", json.dumps(p))
        importer.apply(self.root, src, confirmed=True)
        bnd = config.read_bindings(self.root)["bindings"][
            config.derive_profile_id("relay-a")]
        self.assertEqual(bnd["openai_base_url"], "https://relay-a.example")

    def test_port_and_hostname_problems_fail_closed_as_invalid(self):
        yaml_bad = """\
providers:
  bad-port:
    openai_base: http://relay-bad.example:99999/v1
    enabled_models:
      - model-bp
  no-host:
    openai_base: http:///v1
    enabled_models:
      - model-nh
"""
        src = _make_if_root(self.base / "ifbad", yaml_text=yaml_bad)
        p = importer.preview(self.root, src)  # 预览不炸（原实现端口取值抛 ValueError）
        reasons = {i["name"]: i["reason"] for i in p["invalid"]}
        self.assertIn("端口", reasons["bad-port"])
        self.assertIn("主机名", reasons["no-host"])
        with self.assertRaises(importer.ImportSourceError):  # apply 拒写
            importer.apply(self.root, src, confirmed=True)


class ImportUrlHardening2Test(unittest.TestCase):
    """安全评审 #5：空白/控制字符在 urlsplit 前拒收（urlsplit 会静默剥
    tab/换行——原始串带垃圾就该 invalid，而非清洗后入库）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_whitespace_and_control_chars_fail_closed(self):
        yaml_ws = (
            "providers:\n"
            "  sp:\n"
            "    openai_base: \"http://ho st:8080/v1\"\n"
            "    enabled_models:\n      - model-sp\n"
            "  ctrl:\n"
            "    openai_base: \"http://host\tevil/v1\"\n"  # 字面 TAB（mini-parser 不处理转义）
            "    enabled_models:\n      - model-ctrl\n"
        )
        src = _make_if_root(self.base / "ifws", yaml_text=yaml_ws)
        p = importer.preview(self.root, src)
        reasons = {i["name"]: i["reason"] for i in p["invalid"]}
        self.assertIn("空白", reasons["sp"])
        self.assertIn("控制", reasons["ctrl"])
        with self.assertRaises(importer.ImportSourceError):
            importer.apply(self.root, src, confirmed=True)
        # 清洗后入库的形态绝不出现（tab 被 urlsplit 静默剥除的 differential 封死）
        self.assertNotIn("hostevil", json.dumps(p))


class FinalReviewImportTest(unittest.TestCase):
    """终审修复回归：I7 凭据槽位写后置（CAS 全过后落盘）、I8 overwrite 保管理
    员态（enabled/ingress/source/note 随身）、I9 既有 unbound 档案不拦无关导入。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.root = self.base / "afroot"
        config.load_root(self.root)
        self.src = _make_if_root(self.base)

    def tearDown(self):
        self._tmp.cleanup()

    def test_cas_conflict_leaves_existing_secret_slot_untouched(self):
        # I7：bindings 域 CAS 冲突时不得已把活跃凭据换成导入值（槽位写在双 CAS 后）
        seed_upstreams(self.root, {
            "relay-a": {"base_url": "https://relay-a.example",
                        "api_key": "sk-live-credential", "models": ["model-a"]},
        })

        def write_bindings(root, next_map, expected_revision):
            raise config.RevisionConflict(expected_revision + 1)

        with unittest.mock.patch.object(config, "write_bindings", write_bindings):
            # 重试 3 次未成功 → ImportSourceError（CAS 争用）
            with self.assertRaises(importer.ImportSourceError):
                importer.apply(self.root, self.src, confirmed=True, overwrite=True)
        self.assertEqual(config.read_secret(self.root, "upstreams/relay-a"),
                         "sk-live-credential")

    def test_overwrite_keeps_admin_state_when_content_changes(self):
        # I8：密钥轮换触发的 overwrite 不得复活已停用路由/重开已关接入/改署名
        seed_upstreams(self.root, {
            "relay-a": {"base_url": "https://relay-a.example",
                        "api_key": "sk-if-synthetic-0001", "models": ["model-a"],
                        "ingress": {"openai": True, "anthropic": False}},
        })
        cur = config.read_profiles(self.root)
        profs = dict(cur["profiles"])
        profs["relay-a"]["enabled"] = False
        profs["relay-a"]["source"] = "user"
        profs["relay-a"]["note"] = "运维停用"
        config.write_profiles(self.root, profs, cur["revision"])
        self.src.joinpath("cloud_provider.yaml").write_text(
            IF_YAML.replace("sk-if-synthetic-0001", "sk-if-synthetic-rot"),
            encoding="utf-8")
        out = importer.apply(self.root, self.src, confirmed=True, overwrite=True)
        self.assertEqual(out["status"], "applied")
        self.assertEqual(_read_af(self.root)["upstreams"]["relay-a"]["api_key"],
                         "sk-if-synthetic-rot")
        prof = config.read_profiles(self.root)["profiles"]["relay-a"]
        self.assertFalse(prof["enabled"])
        self.assertFalse(prof["ingress"]["anthropic"])
        self.assertTrue(prof["ingress"]["openai"])
        self.assertEqual(prof["source"], "user")
        self.assertEqual(prof["note"], "运维停用")

    def test_preview_reports_post_apply_enabled_for_overwrite(self):
        # 自动评审 #9：overwrite 保留管理员态（I8），但预览行 enabled 按分类给
        # 新条目默认——既有停用云条目被预览成「云 · 启用」，确认表失真。
        # 预览必须如实报告落盘后状态（既有档案 enabled 为 bool 时以其为准）。
        seed_upstreams(self.root, {
            "relay-a": {"base_url": "https://relay-a.example",
                        "api_key": "sk-if-synthetic-0001", "models": ["model-a"]},
        })
        cur = config.read_profiles(self.root)
        profs = dict(cur["profiles"])
        profs["relay-a"]["enabled"] = False
        config.write_profiles(self.root, profs, cur["revision"])
        self.src.joinpath("cloud_provider.yaml").write_text(
            IF_YAML.replace("sk-if-synthetic-0001", "sk-if-synthetic-rot"),
            encoding="utf-8")
        p = importer.preview(self.root, self.src)
        rows = {r["name"]: r for r in p["upstreams"]}
        self.assertFalse(rows["relay-a"]["enabled"])

    def test_loopback_anthropic_endpoint_classified_engine(self):
        # 终审 I15：分类判据含 anthropic 端点——公网 openai_base + 回环
        # anthropic_base 同样是源机引擎适配（落点机无此回环，启用即黑洞），
        # 不得按云启用
        self.src.joinpath("cloud_provider.yaml").write_text("""\
# IF 导出快照（合成数据）
providers:
  hybrid:
    openai_base: https://public-relay.example/v1
    anthropic_base: http://127.0.0.1:10100/v1
    api_key: sk-if-synthetic-0007
    enabled_models:
      - model-h
""", encoding="utf-8")
        p = importer.preview(self.root, self.src)
        row = p["upstreams"][0]
        self.assertEqual(row["category"], "engine")
        self.assertFalse(row["enabled"])

    def test_unbound_profile_does_not_block_unrelated_import(self):
        # I9：既有 unbound 档案（可携域在、本机无 binding）原样保留——
        # 全量重序化不得因无端点拒绝无关导入，也不得替它造 binding
        cur = config.read_profiles(self.root)
        config.write_profiles(self.root, {
            **cur["profiles"],
            "manual-local": {"kind": "cloud", "models": ["local-m"],
                             "credential_ref": None,
                             "ingress": {"openai": True, "anthropic": False},
                             "enabled": False, "source": "user",
                             "note": "手工建档未绑定"},
        }, cur["revision"])
        out = importer.apply(self.root, self.src, confirmed=True)
        self.assertEqual(out["status"], "applied")
        prof = config.read_profiles(self.root)["profiles"]["manual-local"]
        self.assertEqual(prof["note"], "手工建档未绑定")
        self.assertNotIn("manual-local", config.read_bindings(self.root)["bindings"])
        self.assertIn("relay-a", config.read_bindings(self.root)["bindings"])
