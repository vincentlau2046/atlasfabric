# Q38 /v1/responses 形直发——T1a 读口集钉（契约 v1.7 激活行）：
# provider 记录 native_responses: bool（D4′/0.1.38 预留位激活）→
# RuntimeView.responses_native = native 且 enabled 的 provider 名集。
# fail-closed：云域读失败=空集（全量回桥语义，与 vision_known_yes 同族）。
# 全部夹具合成（*.example），脱敏红线。
import unittest
from unittest import mock

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import pools as pools_mod
from tests._harness import GatewayFixture


def _seed(root, providers):
    cloud_mod.write_cloud(root, {"providers": providers,
                                 "retired_aliases": {}}, 0)


class ResponsesNativeReadPortTest(unittest.TestCase):
    """T1a：provider 级 native_responses → responses_native 集（enabled 过滤）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_native_set_enabled_filtering(self):
        _seed(self.gw.root, {
            "prov-nat": {"enabled": True, "native_responses": True,
                         "openai_base": "https://nat.example/v1",
                         "anthropic_base": None,
                         "enabled_models": ["m"], "model_specs": {},
                         "aliases": {}},
            "prov-std": {"enabled": True,
                         "openai_base": "https://std.example/v1",
                         "anthropic_base": None,
                         "enabled_models": ["m"], "model_specs": {},
                         "aliases": {}},
            "prov-off": {"enabled": False, "native_responses": True,
                         "openai_base": "https://off.example/v1",
                         "anthropic_base": None,
                         "enabled_models": ["m"], "model_specs": {},
                         "aliases": {}}})
        view = pools_mod.build_runtime_view(self.gw.root)
        # native=true 且 enabled 入集；缺省 false 与 disabled 不入
        self.assertEqual(view.responses_native, frozenset({"prov-nat"}))

    def test_read_failure_fail_closed_empty(self):
        _seed(self.gw.root, {
            "prov-nat": {"enabled": True, "native_responses": True,
                         "openai_base": "https://nat.example/v1",
                         "anthropic_base": None,
                         "enabled_models": ["m"], "model_specs": {},
                         "aliases": {}}})
        with mock.patch("atlasfabric_gateway.cloud.read_cloud",
                        side_effect=RuntimeError("metadata unavailable")):
            view = pools_mod.build_runtime_view(self.gw.root)
        # 读失败=空集 fail-closed：全量回桥语义（与 vision_known_yes 同族）
        self.assertEqual(view.responses_native, frozenset())


if __name__ == "__main__":
    unittest.main()
