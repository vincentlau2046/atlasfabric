# A1 schema 分层（0.1.9 Task 1）：profiles+bindings 双文件、ingress 接入声明、
# 自动迁移（.bak、旧字段映射、回滚闭环）、装载 unbound 语义、admin GET/PUT 改造。
# fixture 一律合成占位（脱敏红线）。
import hashlib
import json
import os
import shutil
import stat
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from atlasfabric_gateway import config, server as server_mod
from tests._harness import seed_upstreams
from tests._harness import GatewayFixture


def call(url: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


LEGACY = {
    "revision": 5,
    "upstreams": {
        "prov-a": {"api_key": "k-test-a", "base_url": "https://prov-a.example/openai",
                   "models": ["demo-model-a", "demo-model-a2"]},
        "prov-b": {"api_key": "k-test-b", "base_url": "https://prov-b.example/v1",
                   "models": ["demo-model-b"], "anthropic_native": True},
    },
}


def write_legacy(root: Path, doc: dict) -> bytes:
    raw = json.dumps(doc, ensure_ascii=False, indent=2).encode()
    p = config.upstreams_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(raw)
    return raw


class SchemaTest(unittest.TestCase):
    """profiles/bindings 双文件读写 + CAS。"""

    def setUp(self):
        self._tmp = __import__("tempfile").TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_read_empty(self):
        self.assertEqual(config.read_profiles(self.root), {"revision": 0, "profiles": {}})
        self.assertEqual(config.read_bindings(self.root), {"revision": 0, "bindings": {}})

    def test_write_and_cas(self):
        prof = {"p1": {"kind": "cloud", "models": ["demo-model-a"], "credential_ref": None,
                       "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                       "source": "user", "note": ""}}
        rev = config.write_profiles(self.root, prof, 0)
        self.assertEqual(rev, 1)
        self.assertEqual(config.read_profiles(self.root)["profiles"], prof)
        with self.assertRaises(config.RevisionConflict) as cm:
            config.write_profiles(self.root, prof, 0)
        self.assertEqual(cm.exception.current_revision, 1)

        bnd = {"p1": {"openai_base_url": "https://prov-a.example/openai",
                      "host_scope": "this-host"}}
        self.assertEqual(config.write_bindings(self.root, bnd, 0), 1)
        self.assertEqual(config.read_bindings(self.root)["bindings"], bnd)
        with self.assertRaises(config.RevisionConflict):
            config.write_bindings(self.root, bnd, 0)

    def test_config_files_0600(self):
        config.write_profiles(self.root, {"p1": {"kind": "cloud", "models": ["m"],
                                                 "credential_ref": None,
                                                 "ingress": {"openai": True, "anthropic": True},
                                                 "enabled": True, "source": "user",
                                                 "note": ""}}, 0)
        self.assertEqual(oct(os.stat(config.profiles_path(self.root)).st_mode & 0o777), "0o600")
        config.write_bindings(self.root, {"p1": {"openai_base_url": "https://x.example/v1",
                                                 "host_scope": "this-host"}}, 0)
        self.assertEqual(oct(os.stat(config.bindings_path(self.root)).st_mode & 0o777), "0o600")


class SecretStoreTest(unittest.TestCase):
    """secrets 相对名存取：0600、roundtrip、ref 校验 fail-closed。"""

    def setUp(self):
        self._tmp = __import__("tempfile").TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_roundtrip_and_mode(self):
        config.write_secret(self.root, "upstreams/p1", "k-test-a")
        self.assertEqual(config.read_secret(self.root, "upstreams/p1"), "k-test-a")
        self.assertEqual(oct(os.stat(self.root / "secrets" / "upstreams" / "p1").st_mode & 0o777),
                         "0o600")
        self.assertIsNone(config.read_secret(self.root, "upstreams/absent"))

    def test_ref_validation(self):
        for ref in ("upstreams/p1", "keys/k1", "a/b/c"):
            self.assertTrue(config.secret_ref_valid(ref), ref)
        for ref in ("../escape", "/abs", "a/../b", "", "a//b", ".", "a/b/../c", "x" * 300):
            self.assertFalse(config.secret_ref_valid(ref), ref)
        with self.assertRaises(config.ConfigError):
            config.write_secret(self.root, "../escape", "v")

    def test_write_secret_rejects_if_template_shape(self):
        # H1（0.1.31 D4/C3）：secrets 第一写口拒收 ${ 模板形态（IF 代模板
        # 串非密值，AF 不解析）；$ 非 ${ 形态=明文合法值放行。双写口
        # 同则（cloud.secrets_set 见 test_cloud）。
        with self.assertRaises(config.SecretTemplateError):
            config.write_secret(self.root, "upstreams/p1", "${RELAY_KEY}")
        with self.assertRaises(config.SecretTemplateError):
            config.write_secret(self.root, "upstreams/p1", "sk-${x}-tail")
        config.write_secret(self.root, "upstreams/p1", "sk-$plain-dollar")
        self.assertEqual(config.read_secret(self.root, "upstreams/p1"),
                         "sk-$plain-dollar")


class MigrationTest(unittest.TestCase):
    """0.1.7 upstreams.json → 首启自动拆分；.bak 保留；回滚闭环。"""

    def setUp(self):
        self._tmp = __import__("tempfile").TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        (self.root / "config").mkdir(parents=True)
        self.legacy_raw = write_legacy(self.root, LEGACY)

    def tearDown(self):
        self._tmp.cleanup()

    def test_split_mapping_and_bak(self):
        self.assertTrue(config.migrate_legacy_upstreams(self.root))
        profs = config.read_profiles(self.root)
        bnds = config.read_bindings(self.root)
        self.assertEqual(profs["revision"], 1)
        self.assertEqual(bnds["revision"], 1)

        pa = profs["profiles"]["prov-a"]
        self.assertEqual(pa["kind"], "cloud")
        self.assertEqual(pa["models"], ["demo-model-a", "demo-model-a2"])
        self.assertEqual(pa["credential_ref"], "upstreams/prov-a")
        self.assertEqual(pa["ingress"], {"openai": True, "anthropic": True})  # 默认 true
        self.assertTrue(pa["enabled"])
        self.assertEqual(pa["source"], "user")
        self.assertEqual(pa["note"], "")

        ba = bnds["bindings"]["prov-a"]
        self.assertEqual(ba["openai_base_url"], "https://prov-a.example/openai")
        self.assertNotIn("anthropic_base_url", ba)  # 无 anthropic 端点 → 仅 openai
        self.assertEqual(ba["host_scope"], "this-host")

        # anthropic_native:true → 双端点直通（anthropic_base_url = 原 base_url）
        pb = profs["profiles"]["prov-b"]
        self.assertEqual(pb["credential_ref"], "upstreams/prov-b")
        bb = bnds["bindings"]["prov-b"]
        self.assertEqual(bb["openai_base_url"], "https://prov-b.example/v1")
        self.assertEqual(bb["anthropic_base_url"], "https://prov-b.example/v1")

        # 凭据入 secrets（0600），原值不落在任何新配置文件
        self.assertEqual(config.read_secret(self.root, "upstreams/prov-a"), "k-test-a")
        self.assertEqual(config.read_secret(self.root, "upstreams/prov-b"), "k-test-b")
        for name in ("profiles.json", "bindings.json"):
            self.assertNotIn("k-test-", (self.root / "config" / name).read_text())

        # 原文件改名 .bak，字节保留；upstreams.json 不再存在
        bak = self.root / "config" / "upstreams.json.bak"
        self.assertTrue(bak.is_file())
        self.assertEqual(bak.read_bytes(), self.legacy_raw)
        self.assertFalse(config.upstreams_path(self.root).exists())

    def test_idempotent(self):
        config.migrate_legacy_upstreams(self.root)
        self.assertFalse(config.migrate_legacy_upstreams(self.root))
        self.assertEqual(config.read_profiles(self.root)["revision"], 1)
        baks = list((self.root / "config").glob("upstreams.json.bak*"))
        self.assertEqual(len(baks), 1)

    def test_rollback_closure(self):
        """0.1.7 配置 → 0.1.9 首启迁移 → 回滚 0.1.7 仍可用（.bak 恢复即旧读路径成立）。"""
        config.migrate_legacy_upstreams(self.root)
        bak = self.root / "config" / "upstreams.json.bak"
        restored = self.root / "config" / "upstreams.json"
        shutil.copy(bak, restored)
        # 0.1.7 读路径契约：JSON 对象 {revision:int, upstreams:{id:{api_key,base_url,models}}}
        doc = json.loads(restored.read_text())
        self.assertIsInstance(doc["revision"], int)
        for uid, spec in doc["upstreams"].items():
            self.assertIsInstance(spec["api_key"], str) and self.assertTrue(spec["api_key"])
            self.assertTrue(spec["base_url"].startswith(("http://", "https://")))
            self.assertTrue(spec["models"])
        self.assertEqual(doc, LEGACY)

    def test_unsafe_id_derived(self):
        write_legacy(self.root, {"revision": 1, "upstreams": {
            "bad/id": {"api_key": "k-test-x", "base_url": "https://x.example/v1",
                       "models": ["demo-model-x"]}}})
        self.assertTrue(config.migrate_legacy_upstreams(self.root))
        profs = config.read_profiles(self.root)["profiles"]
        self.assertNotIn("bad/id", profs)
        (pid, pspec), = profs.items()
        self.assertRegex(pid, r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
        self.assertIn("bad/id", pspec["note"])  # 原 id 留痕
        self.assertIn(pid, config.read_bindings(self.root)["bindings"])
        self.assertEqual(config.read_secret(self.root, f"upstreams/{pid}"), "k-test-x")

    def test_corrupt_legacy_fail_closed(self):
        config.upstreams_path(self.root).write_text("{not json")
        with self.assertRaises(config.ConfigError):
            config.load_root(self.root)

    def test_case_ambiguous_legacy_ids_fail_closed(self):
        """安全评审：大小写歧义 id（Foo/foo）在不区分大小写文件系统上会互撞
        secrets 槽位——迁移 fail-closed 拒收，绝不静默共槽。"""
        legacy = {"Foo": dict(LEGACY["upstreams"]["prov-a"]),
                  "foo": dict(LEGACY["upstreams"]["prov-b"])}
        write_legacy(self.root, legacy)
        with self.assertRaises(config.ConfigError):
            config.migrate_legacy_upstreams(self.root)
        # 拒收后无半写：profiles/bindings 均不存在
        self.assertFalse(config.profiles_path(self.root).exists())
        self.assertFalse(config.bindings_path(self.root).exists())

    def test_incomplete_state_restarts_migration(self):
        """崩溃恢复：迁移中 profiles 已写、bindings 未写且旧文件未改名 → 重拆收敛。

        （迁移完成后旧文件已改名 .bak——此后删 bindings 不自动复活，避免旧数据
        覆盖较新的 profiles 编辑；复活只发生在迁移中断窗口内，旧文件仍在。）"""
        config.migrate_legacy_upstreams(self.root)
        config.bindings_path(self.root).unlink()
        self.assertFalse(config.migrate_legacy_upstreams(self.root))  # 旧文件已 .bak → no-op
        # 真实中断窗口：旧文件在、profiles 在、bindings 缺
        write_legacy(self.root, LEGACY)
        self.assertTrue(config.migrate_legacy_upstreams(self.root))
        self.assertEqual(config.read_bindings(self.root)["bindings"]["prov-a"]["host_scope"],
                         "this-host")
        self.assertEqual(config.read_profiles(self.root)["revision"], 1)  # 重拆为全新 revision 1


class EffectiveViewTest(unittest.TestCase):
    """装载规则：有效上游 = enabled ⨝ binding(openai_base_url 在位)；unbound 不入路由视图。"""

    def setUp(self):
        self._tmp = __import__("tempfile").TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def _prof(self, pid, *, enabled=True, ref=None):
        if ref is None:
            ref = f"upstreams/{pid}"
        return {"kind": "cloud", "models": [f"demo-model-{pid}"], "credential_ref": ref,
                "ingress": {"openai": True, "anthropic": True}, "enabled": enabled,
                "source": "user", "note": ""}

    def test_join_rules(self):
        config.write_secret(self.root, "upstreams/p1", "k-test-1")
        config.write_profiles(self.root, {
            "p1": self._prof("p1"),                       # 有效
            "p2": self._prof("p2"),                       # unbound：无 binding
            "p3": self._prof("p3", enabled=False),        # disabled：有 binding 也不路由
            "p4": self._prof("p4"),                       # binding 缺 openai_base_url → unbound
        }, 0)
        config.write_bindings(self.root, {
            "p1": {"openai_base_url": "https://prov-a.example/openai", "host_scope": "this-host"},
            "p3": {"openai_base_url": "https://prov-c.example/openai", "host_scope": "this-host"},
            "p4": {"openai_base_url": "", "host_scope": "this-host"},
        }, 0)
        view = config.read_effective_upstreams(self.root)["upstreams"]
        self.assertEqual(set(view), {"p1"})
        e = view["p1"]
        self.assertEqual(e["api_key"], "k-test-1")  # secrets 解析
        self.assertEqual(e["openai_base_url"], "https://prov-a.example/openai")
        self.assertNotIn("anthropic_base_url", e)
        self.assertFalse(e["anthropic_native"])
        self.assertEqual(e["models"], ["demo-model-p1"])
        self.assertEqual(e["ingress"], {"openai": True, "anthropic": True})

    def test_dual_endpoint_native_flag(self):
        config.write_profiles(self.root, {"p1": self._prof("p1")}, 0)
        config.write_bindings(self.root, {"p1": {
            "openai_base_url": "https://prov-b.example/v1",
            "anthropic_base_url": "https://prov-b.example/v1",
            "host_scope": "this-host"}}, 0)
        e = config.read_effective_upstreams(self.root)["upstreams"]["p1"]
        self.assertEqual(e["anthropic_base_url"], "https://prov-b.example/v1")
        self.assertTrue(e["anthropic_native"])  # 直通语义由端点存在性吸收

    def test_missing_secret_still_routes_with_empty_key(self):
        """credential_ref 指向的 secrets 缺失 → 仍入视图、api_key 为空（端点事实不变）。"""
        config.write_profiles(self.root, {"p1": self._prof("p1")}, 0)
        config.write_bindings(self.root, {"p1": {
            "openai_base_url": "https://prov-a.example/openai", "host_scope": "this-host"}}, 0)
        e = config.read_effective_upstreams(self.root)["upstreams"]["p1"]
        self.assertEqual(e["api_key"], "")


class AdminApiTest(unittest.TestCase):
    """admin GET/PUT 改造：/admin/profiles、/admin/bindings；/admin/upstreams 退役。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_profiles_get_put(self):
        # 块1 T4：域 GET 折入 instance + config_version（代令牌），其余形状不变
        code, out = call(f"{self.gw.base_url}/admin/profiles")
        self.assertEqual((code, out["revision"], out["profiles"]), (200, 0, {}))
        self.assertIn("instance", out)
        self.assertIn("config_version", out)
        body = {"expected_revision": 0, "profiles": {"p1": {
            "kind": "cloud", "models": ["demo-model-a"], "credential_ref": None,
            "ingress": {"openai": True, "anthropic": True}, "enabled": True,
            "source": "user", "note": ""}}}
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT", body)
        self.assertEqual((code, out["revision"]), (200, 1))
        code, out = call(f"{self.gw.base_url}/admin/profiles")
        self.assertEqual((code, out["revision"]), (200, 1))
        self.assertEqual(out["profiles"]["p1"]["kind"], "cloud")
        # stale CAS → 409
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT", body)
        self.assertEqual((code, out["error"], out["current_revision"]),
                         (409, "revision_conflict", 1))

    def test_profiles_validation_400(self):
        base = {"kind": "cloud", "models": ["demo-model-a"], "credential_ref": None,
                "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                "source": "user", "note": ""}
        bad_bodies = [
            {"p1": dict(base, kind="vm")},                       # kind 非法
            {"p1": dict(base, models=[])},                       # models 空
            {"p1": dict(base, ingress={"openai": True})},        # ingress 缺 anthropic
            {"p1": dict(base, enabled="yes")},                   # 非 bool
            {"p1": dict(base, source="elsewhere")},              # source 非法
            {"p1": dict(base, credential_ref="../escape")},      # ref 越界
            {"p1": dict(base, typo_field=1)},                    # 未知字段拒收
            {"bad/id": base},                                    # id 非法
        ]
        for profs in bad_bodies:
            code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT",
                             {"expected_revision": 0, "profiles": profs})
            self.assertEqual(code, 400, profs)
            self.assertEqual(out["error"], "invalid_config")

    def test_profiles_case_ambiguous_ids_rejected(self):
        # 安全评审：同 map 内大小写歧义 id（Foo/foo）fail-closed 拒收——
        # 不区分大小写文件系统上两者共写同一 secrets 槽位。
        prof = {"kind": "cloud", "models": ["m"], "credential_ref": None,
                "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                "source": "user", "note": ""}
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT",
                         {"expected_revision": 0,
                          "profiles": {"Foo": dict(prof), "foo": dict(prof)}})
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "invalid_config")
        self.assertTrue(any("大小写歧义" in i for i in out["issues"]), out["issues"])

    def test_bindings_get_put(self):
        body = {"expected_revision": 0, "bindings": {"p1": {
            "openai_base_url": "https://prov-a.example/openai", "host_scope": "this-host"}}}
        code, out = call(f"{self.gw.base_url}/admin/bindings", "PUT", body)
        self.assertEqual((code, out["revision"]), (200, 1))
        code, out = call(f"{self.gw.base_url}/admin/bindings")
        self.assertEqual(out["bindings"]["p1"]["openai_base_url"],
                         "https://prov-a.example/openai")
        code, out = call(f"{self.gw.base_url}/admin/bindings", "PUT", body)
        self.assertEqual((code, out["error"]), (409, "revision_conflict"))

    def test_bindings_validation_400(self):
        bad_bodies = [
            {"p1": {"openai_base_url": "ftp://x", "host_scope": "this-host"}},
            {"p1": {"host_scope": "this-host"}},                              # 缺 openai_base_url
            {"p1": {"openai_base_url": "https://x.example/v1", "host_scope": "other-host"}},
            {"p1": {"openai_base_url": "https://x.example/v1", "host_scope": "this-host",
                    "anthropic_base_url": "ftp://x"}},
            {"p1": {"openai_base_url": "https://x.example/v1", "host_scope": "this-host",
                    "extra": 1}},
        ]
        for bnds in bad_bodies:
            code, out = call(f"{self.gw.base_url}/admin/bindings", "PUT",
                             {"expected_revision": 0, "bindings": bnds})
            self.assertEqual(code, 400, bnds)
            self.assertEqual(out["error"], "invalid_config")

    def test_upstreams_endpoint_retired(self):
        code, _ = call(f"{self.gw.base_url}/admin/upstreams")
        self.assertEqual(code, 404)
        code, _ = call(f"{self.gw.base_url}/admin/upstreams", "PUT",
                       {"expected_revision": 0, "upstreams": {}})
        self.assertEqual(code, 404)

    def test_profiles_engine_model_same_name_accepted(self):
        """D4（#92 裁决 + ledger S5，替代原 R1 冲突 400 契约）：profile 与自有
        引擎声明同一模型 → 写入 200（local/<m> 与 <profile>/<m> 寻址消解）。"""
        seed_upstreams(self.gw.root, {
            "p1": {"base_url": "http://127.0.0.1:9", "api_key": "k",
                   "models": ["demo-model-a"]}})
        _, pview = call(f"{self.gw.base_url}/admin/profiles")
        code, out = call(f"{self.gw.base_url}/admin/profiles", "PUT", {
            "expected_revision": pview["revision"], "profiles": {"p1": {
                "kind": "cloud", "models": ["demo-model-a"], "credential_ref": None,
                "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                "source": "user", "note": ""}}})
        self.assertEqual(code, 200, out)

    def test_status_counts_effective_only(self):
        body = {"expected_revision": 0, "profiles": {"p1": {
            "kind": "cloud", "models": ["demo-model-a"], "credential_ref": None,
            "ingress": {"openai": True, "anthropic": True}, "enabled": True,
            "source": "user", "note": ""}, "pu": {
            "kind": "cloud", "models": ["demo-model-u"], "credential_ref": None,
            "ingress": {"openai": True, "anthropic": True}, "enabled": True,
            "source": "user", "note": ""}}}
        call(f"{self.gw.base_url}/admin/profiles", "PUT", body)  # pu 无 binding → unbound
        call(f"{self.gw.base_url}/admin/bindings", "PUT", {"expected_revision": 0, "bindings": {
            "p1": {"openai_base_url": "https://prov-a.example/openai",
                   "host_scope": "this-host"}}})
        _code, status = call(f"{self.gw.base_url}/api/status")
        self.assertEqual(status["upstreams"], 1)  # 仅有效（bound）计数

    def test_admin_get_leaks_no_secrets(self):
        """GET /admin/profiles|bindings 不出现凭据值（只有 credential_ref 引用名）。"""
        write_legacy(self.gw.root, LEGACY)
        config.load_root(self.gw.root)  # fixture 已 load 过一次；再次触发迁移
        for path in ("/admin/profiles", "/admin/bindings"):
            _code, out = call(f"{self.gw.base_url}{path}")
            self.assertNotIn("k-test-", json.dumps(out))
        code, out = call(f"{self.gw.base_url}/admin/profiles")
        self.assertEqual(out["profiles"]["prov-a"]["credential_ref"], "upstreams/prov-a")


class MigrationHttpTest(unittest.TestCase):
    """迁移后网关装载：/api/status 计数与 /admin/profiles 呈现迁移结果。"""

    def setUp(self):
        import tempfile
        import threading

        from atlasfabric_gateway import server as srv

        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        (self.root / "config").mkdir(parents=True)
        write_legacy(self.root, LEGACY)
        config.load_root(self.root)  # 首启迁移
        self.server = srv.make_server(self.root, "127.0.0.1", 0, "test-token", None)
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=3)
        self._tmp.cleanup()

    def test_status_after_migration(self):
        _code, status = call(f"{self.base_url}/api/status")
        self.assertEqual(status["upstreams"], 2)  # 两条全部有效（都有 binding）


KEYS_LEGACY = {"revision": 4, "keys": [
    {"id": "kid-1", "key": "sk-legacy-key-one", "name": "ops",
     "created_at": "2026-12-01T00:00:00Z"},
    {"id": "kid-2", "key": "sk-legacy-key-two", "enabled": False},
]}


def _write_legacy_keys(root: Path, data) -> Path:
    p = config.keys_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.chmod(p, 0o600)
    return p


class KeysExternalizationTest(unittest.TestCase):
    """A2：keys.json 值外移 secrets/keys/<id>（0600），条目只留 ref + 识别摘要。

    活动配置零明文；keys.json.bak 字节保留（0.1.7 回滚材料，与 upstreams 同则）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        (self.root / "config").mkdir(parents=True)
        _write_legacy_keys(self.root, KEYS_LEGACY)

    def tearDown(self):
        self._tmp.cleanup()

    def test_migration_moves_values_to_secrets(self):
        self.assertTrue(config.migrate_legacy_keys(self.root))
        view = config.read_keys(self.root)
        self.assertEqual(view["revision"], 4)  # revision 保留
        e1 = view["keys"][0]
        self.assertEqual(e1["ref"], "keys/kid-1")
        self.assertNotIn("key", e1)
        self.assertEqual(e1["key_digest"],
                         hashlib.sha256(b"sk-legacy-key-one").hexdigest()[:16])
        self.assertEqual(e1["name"], "ops")  # 其余字段原样保留
        # 值入 secrets（0600）
        sec = self.root / "secrets" / "keys" / "kid-1"
        self.assertTrue(sec.is_file())
        self.assertEqual(stat.S_IMODE(sec.stat().st_mode), 0o600)
        self.assertEqual(sec.read_text(encoding="utf-8"), "sk-legacy-key-one")
        # 活动配置零明文；.bak 字节保留（回滚材料）
        live = config.keys_path(self.root).read_text(encoding="utf-8")
        self.assertNotIn("sk-legacy-key", live)
        bak = self.root / "config" / "keys.json.bak"
        self.assertTrue(bak.is_file())
        self.assertIn("sk-legacy-key-one", bak.read_text(encoding="utf-8"))

    def test_migration_idempotent_and_value_resolved(self):
        self.assertTrue(config.migrate_legacy_keys(self.root))
        self.assertFalse(config.migrate_legacy_keys(self.root))  # 二次 no-op
        self.assertEqual(config.key_value(
            self.root, config.read_keys(self.root)["keys"][0]), "sk-legacy-key-one")
        # .bak 不因二次运行翻倍
        self.assertFalse((self.root / "config" / "keys.json.bak-1").exists())

    def test_migration_keeps_disabled_flag(self):
        self.assertTrue(config.migrate_legacy_keys(self.root))
        e2 = config.read_keys(self.root)["keys"][1]
        self.assertEqual(e2["ref"], "keys/kid-2")
        self.assertIs(e2["enabled"], False)

    def test_load_root_runs_keys_migration(self):
        config.load_root(self.root)
        self.assertNotIn("sk-legacy-key",
                         config.keys_path(self.root).read_text(encoding="utf-8"))
        self.assertEqual(config.key_value(
            self.root, config.read_keys(self.root)["keys"][0]), "sk-legacy-key-one")

    def test_migration_bak_mode_is_0600(self):
        # 安全评审 #9：明文回滚件 0600 起步——不继承源文件宽松权限
        # （旧代 keys.json 可能 0644，copy2 不得照搬）。
        os.chmod(config.keys_path(self.root), 0o644)
        self.assertTrue(config.migrate_legacy_keys(self.root))
        bak = self.root / "config" / "keys.json.bak"
        self.assertEqual(stat.S_IMODE(bak.stat().st_mode), 0o600)

    def test_upstreams_migration_bak_mode_is_0600(self):
        # 安全评审 #9 同则（upstreams 迁移）：os.replace 改名保留源 mode——
        # 旧文件若 0644，改名后的明文回滚件须收紧到 0600。
        up = self.root / "config" / "upstreams.json"
        up.write_text(json.dumps({"upstreams": {"u1": {
            "base_url": "http://127.0.0.1:9", "models": ["m1"],
            "api_key": "sk-legacy-up"}}}), encoding="utf-8")
        os.chmod(up, 0o644)
        self.assertTrue(config.migrate_legacy_upstreams(self.root))
        bak = self.root / "config" / "upstreams.json.bak"
        self.assertEqual(stat.S_IMODE(bak.stat().st_mode), 0o600)


class KeysMigrationIntegrityTest(unittest.TestCase):
    """终审修复批1：迁移对 keys 的三条完整性红线。

    C1 同 id 不难并存（0.1.7 按内联值鉴权）；外移后共写一槽——disabled 值借
    enabled 元数据复活 = fail-open，迁移与 PUT 都必须拒绝。I2 旧 id 越界字符
    不得 brick 升级（与 upstream 迁移 derive 同则）。I1 .bak 存在≠完整，
    中断残件必须在重启时被完整副本替换。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        (self.root / "config").mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, entries):
        return _write_legacy_keys(self.root, {"revision": 1, "keys": entries})

    def test_duplicate_legacy_ids_fail_closed(self):
        # 终审 C1：同 id 两记录（一 enabled 一 disabled，值不同）→ 外移后
        # 后写值占槽、先写条目的 enabled 元数据仍在 = disabled 凭据复活。
        self._write([
            {"id": "dup", "key": "sk-legacy-key-one", "enabled": True},
            {"id": "dup", "key": "sk-legacy-key-two", "enabled": False},
        ])
        with self.assertRaises(config.ConfigError):
            config.migrate_legacy_keys(self.root)
        # fail-closed 零副作用：槽位未写、活动配置未改写
        self.assertFalse((self.root / "secrets" / "keys" / "dup").exists())
        self.assertIn("sk-legacy-key-one",
                      config.keys_path(self.root).read_text(encoding="utf-8"))

    def test_legacy_unsafe_key_id_derived(self):
        # 终审 I2：0.1.7 接受任意非空 id；升级不得因越界字符拒绝启动——
        # 派生稳定安全段（与 upstream 迁移 derive_profile_id 同则）。
        self._write([{"id": "ops key/1", "key": "sk-legacy-key-one"}])
        self.assertTrue(config.migrate_legacy_keys(self.root))
        entry = config.read_keys(self.root)["keys"][0]
        self.assertNotEqual(entry["ref"], "keys/ops key/1")
        self.assertTrue(config.secret_ref_valid(entry["ref"]))
        self.assertEqual(config.key_value(self.root, entry), "sk-legacy-key-one")
        # 原始 id 留痕（展示名），回滚材料 .bak 保留原文
        self.assertEqual(entry.get("name"), "ops key/1")

    def test_truncated_bak_repaired_on_restart(self):
        # 终审 I1：.bak 直写中断 → 存在≠完整；重启迁移不得拿残缺回滚件
        # 换走仍完好的 inline keys.json（temp+replace 原子落盘后以完整副本修复）。
        self._write(KEYS_LEGACY["keys"])
        bak = self.root / "config" / "keys.json.bak"
        bak.write_text('{"revision": 2, "keys": [{"id": "trunc"', encoding="utf-8")
        self.assertTrue(config.migrate_legacy_keys(self.root))
        self.assertIn("sk-legacy-key-one", bak.read_text(encoding="utf-8"))
        self.assertIn("sk-legacy-key-two", bak.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
