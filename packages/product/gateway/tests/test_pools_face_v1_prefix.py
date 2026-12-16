# A2 池半边 URL 归一钉（2026-12-16，PC-4 记名/契约 §5 首批续，fix/a2-pool-face-v1）：
# 池 cloud 候选两处转发分支（openai 入站直连 + anthropic 入站桥）的
# upstream_path 必须经 /v1 归一双约定（_openai_chat_path 同款规则）——
# 现状无条件 CHAT_COMPLETIONS：裸 base 正确、/v1 尾 base 双写 /v1/v1
# （与直路由修复前互为镜像，#151 A2 实测表）。profile/local 分支不动
# （binding=host 根契约，CHAT_COMPLETIONS 对其为正确值）。
# 另含 G1 承诺的 base×suffix 参数化矩阵（URL 形 upstream_face_path
# path 段 == path 形 helper+suffix——P0-1 契约 §3 双形判据机制钉）。
# 全部夹具合成（host.example/stub-*），脱敏红线。
import json
import unittest

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway.cloud_handlers import (
    _anthropic_messages_path,
    _openai_chat_path,
)
from tests._harness import GatewayFixture
from tests.test_bridge_http import KEY, BodyStub, call
from tests.test_pools_config import _pool
from tests.test_pools_dataplane import _cloud

MSG = "/v1/messages"
CHAT = "/v1/chat/completions"

OPENAI_OK = {"id": "pool-a2-ok", "choices": [
    {"message": {"role": "assistant", "content": "pool-ok"},
     "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 3, "completion_tokens": 2}}

ROUTES = {"/v1/chat/completions": ("json", (200, OPENAI_OK)),
          "/chat/completions": ("json", (200, OPENAI_OK))}


class PoolCloudFaceV1PrefixTest(unittest.TestCase):
    """A2 池半边：裸 base 与 /v1 尾 base 双形态下，池 cloud 候选转发
    线缆路径恒为 /v1/chat/completions（不双写、不少前缀）。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = BodyStub(ROUTES)
        self.stub.start()

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _seed_pool(self, openai_base):
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                "prov-a2": {"enabled": True,
                            "openai_base": openai_base,
                            "anthropic_base": None,
                            "enabled_models": ["stub-model"],
                            "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, 0)
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-a2": _pool(candidates=[
                              _cloud("c1", 1, "prov-a2", "stub-model")])}})
        self.assertEqual(code, 200, out)

    def _post(self, path):
        return call(f"{self.gw.base_url}{path}", "POST",
                    {"model": "fabric-a2", "max_tokens": 16,
                     "messages": [{"role": "user", "content": "hi"}]})

    # ---------- openai 入站直连 ----------

    def test_bare_base_openai_hits_v1_chat_completions(self):
        self._seed_pool(self.stub.base_url)  # 裸 base
        code, out = self._post(CHAT)
        self.assertEqual(code, 200, out)
        self.assertEqual(self.stub.received[0]["path"], CHAT)

    def test_v1_tail_base_openai_no_double_prefix(self):
        self._seed_pool(self.stub.base_url + "/v1")  # /v1 尾 base
        code, out = self._post(CHAT)
        self.assertEqual(code, 200, out)
        # A2 本体：现状无条件 CHAT_COMPLETIONS 对 /v1 尾 base 双写
        # /v1/v1/chat/completions（#151 实测表）
        self.assertEqual(self.stub.received[0]["path"], CHAT)

    # ---------- anthropic 入站（无 anthropic_base → 经桥） ----------

    def test_bare_base_anthropic_bridge_hits_v1_chat_completions(self):
        self._seed_pool(self.stub.base_url)
        code, out = self._post(MSG)
        self.assertEqual(code, 200, out)
        self.assertEqual(self.stub.received[0]["path"], CHAT)
        self.assertEqual(out.get("content", [{}])[0].get("text"), "pool-ok", out)

    def test_v1_tail_base_anthropic_bridge_no_double_prefix(self):
        self._seed_pool(self.stub.base_url + "/v1")
        code, out = self._post(MSG)
        self.assertEqual(code, 200, out)
        self.assertEqual(self.stub.received[0]["path"], CHAT)


class FacePathMatrixAlignmentTest(unittest.TestCase):
    """G1 承诺（契约 §3 双形判据机制钉）：URL 形 upstream_face_path 的
    path 段 == path 形衍生 helper + suffix，全 base×suffix 矩阵逐格同。"""

    BASES = ["https://host.example/maas-api",
             "https://host.example/maas-api/v1",
             "http://127.0.0.1:8443",
             "http://127.0.0.1:8443/v1"]
    SUFFIXES = ["/models", "/chat/completions", "/messages"]

    def test_url_form_matches_path_form_helpers(self):
        for base in self.BASES:
            v1_tail = base.rstrip("/").endswith("/v1")
            for suffix in self.SUFFIXES:
                url = cloud_mod.upstream_face_path(base, suffix)
                self.assertTrue(url.startswith(base), (base, suffix, url))
                tail = url[len(base):]
                self.assertEqual(tail, suffix if v1_tail else "/v1" + suffix,
                                 (base, suffix, url))
            chat_tail = cloud_mod.upstream_face_path(
                base, "/chat/completions")[len(base):]
            self.assertEqual(chat_tail, _openai_chat_path(base), base)
            msg_tail = cloud_mod.upstream_face_path(
                base, "/messages")[len(base):]
            self.assertEqual(msg_tail, _anthropic_messages_path(base), base)


if __name__ == "__main__":
    unittest.main()
