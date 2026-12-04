# 环境隔离契约（实施计划 Task 2 / Review Focus 1）：
# 旧 InferFabric 环境变量一律不参与 AF 数据根解析；优先级 --root > ATLASFABRIC_HOME > ~/.atlasfabric。
import unittest
from pathlib import Path

from atlasfabric_gateway.config import resolve_root

SENTINEL = "/sentinel/iff-state"


class EnvIsolationTest(unittest.TestCase):
    def test_legacy_env_ignored(self):
        env = {
            "IFF_STATE_DIR": SENTINEL,
            "MACFABRIC_STATE_DIR": SENTINEL,
            "IFF_MODELS_DIR": SENTINEL,
            "MACFABRIC_MODELS_DIR": SENTINEL,
            "IFF_DATA_DIR": SENTINEL,
        }
        home = Path("/tmp/fake-home-for-test")
        self.assertEqual(resolve_root(None, env=env, home=home), home / ".atlasfabric")

    def test_atlasfabric_home_wins_over_default(self):
        env = {"ATLASFABRIC_HOME": "/custom/af", "IFF_STATE_DIR": SENTINEL}
        self.assertEqual(resolve_root(None, env=env, home=Path("/tmp/fake-home-for-test")), Path("/custom/af"))

    def test_explicit_arg_wins_over_env(self):
        env = {"ATLASFABRIC_HOME": "/custom/af"}
        self.assertEqual(resolve_root("/explicit/root", env=env, home=None), Path("/explicit/root"))

    def test_empty_env_falls_back_to_home(self):
        self.assertEqual(resolve_root(None, env={}, home=Path("/tmp/fake-home-for-test")), Path("/tmp/fake-home-for-test/.atlasfabric"))


if __name__ == "__main__":
    unittest.main()
