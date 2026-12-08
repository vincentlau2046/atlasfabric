# 配置服务契约（实施计划 Task 2）：CAS 修订、fail-closed、未知字段保留、权限位。
import json
import stat
import tempfile
import unittest
from pathlib import Path

from atlasfabric_gateway import config
from atlasfabric_gateway.config import ConfigError, RevisionConflict


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_load_root_creates_isolated_structure(self):
        for d in ("config", "secrets", "data", "logs"):
            self.assertTrue((self.root / d).is_dir(), d)
        self.assertEqual(
            stat.S_IMODE((self.root / "secrets").stat().st_mode) & 0o777, 0o700
        )

    def test_first_write_revision_one(self):
        rev = config.write_profiles(self.root, {"u1": {"kind": "cloud", "models": ["demo-model"], "credential_ref": None, "ingress": {"openai": True, "anthropic": True}, "enabled": True, "source": "user", "note": ""}}, 0)
        self.assertEqual(rev, 1)
        self.assertEqual(config.read_profiles(self.root)["revision"], 1)
        self.assertIn("u1", config.read_profiles(self.root)["profiles"])

    def test_revision_conflict(self):
        body = {"u1": {"kind": "cloud", "models": ["demo-model"], "credential_ref": None, "ingress": {"openai": True, "anthropic": True}, "enabled": True, "source": "user", "note": ""}}
        config.write_profiles(self.root, body, 0)
        with self.assertRaises(RevisionConflict) as ctx:
            config.write_profiles(self.root, body, 0)
        self.assertEqual(ctx.exception.current_revision, 1)
        # 冲突后现状不变（不半写）
        self.assertEqual(config.read_profiles(self.root)["profiles"]["u1"]["models"], ["demo-model"])

    def test_truncated_json_fail_closed(self):
        (self.root / "config" / "profiles.json").write_text('{"revision": 1, "prof', encoding="utf-8")
        with self.assertRaises(ConfigError):
            config.read_profiles(self.root)

    def test_keys_cas_and_permissions(self):
        self.assertEqual(config.write_keys(self.root, [{"id": "k1", "key": "sk-e2e-local-0000000000000000"}], 0), 1)
        self.assertEqual(config.write_keys(self.root, [{"id": "k1", "key": "sk-e2e-local-0000000000000000"}, {"id": "k2", "key": "sk-e2e-local-0000000000000001"}], 1), 2)
        with self.assertRaises(RevisionConflict):
            config.write_keys(self.root, [], 0)
        view = config.read_keys(self.root)
        self.assertEqual(view["revision"], 2)
        self.assertEqual(len(view["keys"]), 2)
        mode = stat.S_IMODE((self.root / "config" / "keys.json").stat().st_mode) & 0o777
        self.assertEqual(mode, 0o600)

    def test_atomic_write_no_tmp_leftover(self):
        config.write_profiles(self.root, {"u1": {"kind": "cloud", "models": ["demo-model"], "credential_ref": None, "ingress": {"openai": True, "anthropic": True}, "enabled": True, "source": "user", "note": ""}}, 0)
        leftovers = [p.name for p in (self.root / "config").iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])

    def test_concurrent_cas_exactly_one_winner(self):
        # 终审修复（Review Focus 6）：同实例双线程并发同 revision PUT——
        # 契约要求恰一个 200、其余 409，revision 严格单调、无静默丢失。
        import threading
        results: list[tuple[str, int]] = []
        errors: list[str] = []

        def put(tag: str, expected: int, body: dict):
            try:
                rev = config.write_profiles(self.root, body, expected)
                results.append((tag, rev))
            except RevisionConflict as exc:
                errors.append(f"{tag}:{exc.current_revision}")

        def body(tag: str):
            return {"u1": {"kind": "cloud", "models": ["demo-model"], "credential_ref": None,
                           "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                           "source": "user", "note": tag}}

        threads = [threading.Thread(target=put, args=(t, 0, body(t)))
                   for t in ("a", "b")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(results), 1, f"应恰一个胜者，实得 {results}")
        self.assertEqual(results[0][1], 1)
        self.assertEqual(len(errors), 1, f"应恰一个 409，实得 {errors}")
        view = config.read_profiles(self.root)
        self.assertEqual(view["revision"], 1)
        self.assertEqual(view["profiles"]["u1"]["note"], results[0][0])  # 落盘者=胜者


class SecurityConfigTest(unittest.TestCase):
    """P2 安全深化：security.json CAS 域 + keys 域扩展字段（计划 Task P2 Step 1）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_security_domain_default_and_roundtrip(self):
        # 缺省：policy 为 null（数据面视 null ≡ all，fail-closed 不变）
        view = config.read_security(self.root)
        self.assertEqual(view, {"revision": 0, "security": {"policy": None}})
        rev = config.write_security(self.root, {"policy": "all"}, 0)
        self.assertEqual(rev, 1)
        view = config.read_security(self.root)
        self.assertEqual(view["security"]["policy"], "all")
        with self.assertRaises(RevisionConflict) as ctx:
            config.write_security(self.root, {"policy": "off"}, 0)
        self.assertEqual(ctx.exception.current_revision, 1)

    def test_security_domain_corrupt_fail_closed(self):
        (self.root / "config" / "security.json").write_text('{"revision": 1, "secu', encoding="utf-8")
        with self.assertRaises(ConfigError):
            config.read_security(self.root)

    def test_security_domain_unknown_fields_preserved(self):
        config.write_security(self.root, {"policy": "all", "future_field": 1}, 0)
        self.assertEqual(config.read_security(self.root)["security"].get("future_field"), 1)

    def test_load_root_validates_security_json(self):
        (self.root / "config" / "security.json").write_text("not-json", encoding="utf-8")
        with self.assertRaises(ConfigError):
            config.load_root(self.root)

    def test_keys_extended_fields_roundtrip(self):
        entry = {"id": "k1", "key": "sk-af-test", "name": "ops",
                 "created_at": "2026-12-05T00:00:00+00:00",
                 "expires_at": "2027-01-01T00:00:00+00:00", "enabled": True}
        config.write_keys(self.root, [entry], 0)
        read_back = config.read_keys(self.root)["keys"][0]
        self.assertEqual(read_back, entry)

    def test_keys_legacy_entry_tolerance(self):
        # 0.1.x 旧条目只有 {id, key}：读取不容错失败
        (self.root / "config" / "keys.json").write_text(
            json.dumps({"revision": 3, "keys": [{"id": "k1", "key": "sk-legacy"}]}), encoding="utf-8")
        view = config.read_keys(self.root)
        self.assertEqual(view["revision"], 3)
        self.assertEqual(view["keys"][0]["key"], "sk-legacy")


if __name__ == "__main__":
    unittest.main()
