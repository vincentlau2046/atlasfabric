# Q37 视觉缺省翻转钉（2026-12-16 用户裁）：带图请求的云候选按**允许名单**
# 参与——未标 supports_vision=true 一律视为不支持（排除族 vision_unsupported，
# 全排除 → no_ready_target 503）；显式 false 同判；vision=false 请求与
# local 候选不受影响；dry-run/explain 与实发同判（同一选择函数）。
# 打标入口=云导入面（console 视觉勾选 / models action=add|tag），闭环钉。
# 全部夹具合成（host.example/stub-*），图像=结构化合成 base64（脱敏红线）。
import json
import unittest
import urllib.error
import urllib.request

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import config
from tests._harness import GatewayFixture
from tests.test_bridge_http import KEY, BodyStub, call
from tests.test_pools_config import _pool

CHAT = "/v1/chat/completions"

UP_OK = {"id": "chatcmpl-flip", "choices": [
    {"message": {"role": "assistant", "content": "flip-ok"},
     "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 3, "completion_tokens": 2}}

IMG_MSG = {"role": "user", "content": [
    {"type": "text", "text": "hi"},
    {"type": "image_url",
     "image_url": {"url": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg=="}}]}
TEXT_MSG = {"role": "user", "content": "hi"}


def _post(url, msg):
    data = json.dumps({"model": "fabric-f", "max_tokens": 16,
                       "messages": [msg]}).encode()
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", f"Bearer {KEY}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class VisionDefaultFlipTest(unittest.TestCase):
    """未打标=视为不支持；允许名单制。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub_unk = BodyStub({CHAT: ("json", (200, UP_OK))})
        self.stub_yes = BodyStub({CHAT: ("json", (200, UP_OK))})
        self.stub_unk.start()
        self.stub_yes.start()
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                # 未打标（无 caps）——翻转后带图不参与
                "prov-unk": {"enabled": True,
                             "openai_base": self.stub_unk.base_url,
                             "anthropic_base": None,
                             "enabled_models": ["m-unk"],
                             "model_specs": {}, "aliases": {}},
                # 显式标 yes——允许名单内
                "prov-yes": {"enabled": True,
                             "openai_base": self.stub_yes.base_url,
                             "anthropic_base": None,
                             "enabled_models": ["m-yes"],
                             "model_specs": {"m-yes": {
                                 "model_id": "m-yes",
                                 "supports_vision": True}},
                             "aliases": {}}},
            "retired_aliases": {}}, 0)

    def tearDown(self):
        self.stub_unk.stop()
        self.stub_yes.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _seed(self, cands):
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-f": _pool(candidates=cands)}})
        self.assertEqual(code, 200, out)

    def test_unlabeled_alone_excluded_no_ready_target(self):
        self._seed([{"id": "a1", "priority": 1, "kind": "cloud",
                     "provider": "prov-unk", "model_id": "m-unk"}])
        status, out = _post(f"{self.gw.base_url}{CHAT}", IMG_MSG)
        self.assertEqual(status, 503, out)
        self.assertEqual(out["status"], "no_ready_target", out)  # 机读码
        self.assertIn("vision_unsupported", out["error"], out)  # 排除原因可见
        self.assertEqual(len(self.stub_unk.received), 0)  # 未派发

    def test_ladder_falls_through_unlabeled_to_labeled(self):
        self._seed([{"id": "a1", "priority": 1, "kind": "cloud",
                     "provider": "prov-unk", "model_id": "m-unk"},
                    {"id": "b1", "priority": 2, "kind": "cloud",
                     "provider": "prov-yes", "model_id": "m-yes"}])
        status, out = _post(f"{self.gw.base_url}{CHAT}", IMG_MSG)
        self.assertEqual(status, 200, out)
        self.assertEqual(len(self.stub_unk.received), 0)   # 未打标跳过
        self.assertEqual(len(self.stub_yes.received), 1)   # 名单内服务
        # 文本请求不受影响：a1 照常首选
        status, out = _post(f"{self.gw.base_url}{CHAT}", TEXT_MSG)
        self.assertEqual(status, 200, out)
        self.assertEqual(len(self.stub_unk.received), 1)

    def test_dry_run_and_explain_reflect_flip(self):
        self._seed([{"id": "a1", "priority": 1, "kind": "cloud",
                     "provider": "prov-unk", "model_id": "m-unk"},
                    {"id": "b1", "priority": 2, "kind": "cloud",
                     "provider": "prov-yes", "model_id": "m-yes"}])
        code, out = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                         {"pool": "fabric-f", "protocol": "openai",
                          "vision": True})
        self.assertEqual(code, 200, out)
        reasons = {d["candidate_id"]: d["reason"] for d in out["decisions"]}
        self.assertEqual(reasons["a1"], "vision_unsupported", out)
        self.assertEqual(reasons["b1"], "ok", out)
        code, out = call(f"{self.gw.base_url}"
                         f"/admin/routing/explain?model=fabric-f&vision=true")
        self.assertEqual(code, 200, out)
        reasons = {d["candidate_id"]: d["reason"]
                   for d in out["pools"]["fabric-f"]["decisions"]}
        self.assertEqual(reasons["a1"], "vision_unsupported", out)
        self.assertEqual(reasons["b1"], "ok", out)

    def test_vision_false_default_unaffected(self):
        self._seed([{"id": "a1", "priority": 1, "kind": "cloud",
                     "provider": "prov-unk", "model_id": "m-unk"}])
        code, out = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                         {"pool": "fabric-f", "protocol": "openai"})
        self.assertEqual(code, 200, out)
        reasons = {d["candidate_id"]: d["reason"] for d in out["decisions"]}
        self.assertEqual(reasons["a1"], "ok", out)  # 不带图不筛选


if __name__ == "__main__":
    unittest.main()
