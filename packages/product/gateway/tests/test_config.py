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
        rev = config.write_upstreams(self.root, {"u1": {"base_url": "http://127.0.0.1:9", "api_key": "k", "models": ["demo-model"]}}, 0)
        self.assertEqual(rev, 1)
        self.assertEqual(config.read_upstreams(self.root)["revision"], 1)
        self.assertIn("u1", config.read_upstreams(self.root)["upstreams"])

    def test_revision_conflict(self):
        config.write_upstreams(self.root, {"u1": {"base_url": "http://127.0.0.1:9", "api_key": "k", "models": ["demo-model"]}}, 0)
        with self.assertRaises(RevisionConflict) as ctx:
            config.write_upstreams(self.root, {"u1": {"base_url": "http://127.0.0.1:9", "api_key": "k2", "models": ["demo-model"]}}, 0)
        self.assertEqual(ctx.exception.current_revision, 1)
        # 冲突后现状不变（不半写）
        self.assertEqual(config.read_upstreams(self.root)["upstreams"]["u1"]["api_key"], "k")

    def test_truncated_json_fail_closed(self):
        (self.root / "config" / "upstreams.json").write_text('{"revision": 1, "upst', encoding="utf-8")
        with self.assertRaises(ConfigError):
            config.read_upstreams(self.root)

    def test_unknown_fields_preserved(self):
        entry = {"base_url": "http://127.0.0.1:9", "api_key": "k", "models": ["demo-model"], "future_field": {"x": 1}}
        config.write_upstreams(self.root, {"u1": entry}, 0)
        read_back = config.read_upstreams(self.root)["upstreams"]["u1"]
        self.assertEqual(read_back.get("future_field"), {"x": 1})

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
        config.write_upstreams(self.root, {"u1": {"base_url": "http://127.0.0.1:9", "api_key": "k", "models": ["demo-model"]}}, 0)
        leftovers = [p.name for p in (self.root / "config").iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
