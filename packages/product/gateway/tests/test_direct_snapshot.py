# T2（v0.1.40 用户工作单）：直连路径单锁快照钉——upstreams/engines/cloud
# 路由三读须在单次 _ADMIN_WRITE_LOCK 保持期内（S5b #2 同代纪律对齐
# _handle_pool_inference；管理写在途提交不产出混代直连出站）。
# 仪表：包三读函数、栈过滤（do_POST 帧内才记录——后台健康采集线程的
# 周期读不计入，s5b 计数器教训同族），记录调用瞬间锁态。
# RED=现状 engines/cloud 两读无锁（直连三代混用：auth 代 upstreams +
# 无锁代 engines/cloud）。全部夹具合成（*.example），脱敏红线。
import json
import unittest
import unittest.mock
import traceback

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import config
from atlasfabric_gateway import server as server_mod
from tests._harness import GatewayFixture
from tests.test_bridge_http import CHAT, KEY, BodyStub, call

UP_OK = {"id": "chatcmpl-d1", "model": "d-model",
         "choices": [{"finish_reason": "stop",
                      "message": {"role": "assistant", "content": "d-ok"}}],
         "usage": {"prompt_tokens": 2, "completion_tokens": 1}}


class DirectSnapshotLockTest(unittest.TestCase):
    """直连（裸名→cloud 直路由）路由三读单锁化钉。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = BodyStub({CHAT: ("json", (200, UP_OK))})
        self.stub.start()
        rev = cloud_mod.read_cloud(self.gw.root)["revision"]
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"prov-d": {"enabled": True,
                                     "openai_base": self.stub.base_url,
                                     "anthropic_base": None,
                                     "enabled_models": ["d-model"],
                                     "model_specs": {}, "aliases": {}}},
            "retired_aliases": {}}, rev)
        self.records: list[tuple[str, bool]] = []
        lock = server_mod._ADMIN_WRITE_LOCK
        reals = {"engines": config.read_engines,
                 "cloud": cloud_mod.read_cloud,
                 "upstreams": config.read_effective_upstreams}

        def _in_request_path() -> bool:
            stack = traceback.format_stack()
            return any("do_POST" in f or "do_GET" in f for f in stack)

        def wrap(name, real_fn):
            def w(*a, **k):
                if _in_request_path():
                    stack = traceback.format_stack()
                    # 记账脱敏读（_known_secrets 收集 api_key 集合）属安全
                    # 关注点，代际一致性不适用于路由快照纪律——显式排除。
                    scrub = any("_known_secrets" in f for f in stack)
                    self.records.append((name, lock.locked(), scrub))
                return real_fn(*a, **k)
            return w

        patches = [
            unittest.mock.patch.object(config, "read_engines",
                                       wrap("engines", reals["engines"])),
            unittest.mock.patch.object(cloud_mod, "read_cloud",
                                       wrap("cloud", reals["cloud"])),
            unittest.mock.patch.object(
                config, "read_effective_upstreams",
                wrap("upstreams", reals["upstreams"])),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def test_direct_routing_trio_under_one_lock(self):
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "d-model", "messages": [
                             {"role": "user", "content": "hi"}]})
        self.assertEqual(code, 200, out)
        routing = [r for r in self.records if not r[2]]  # 非脱敏读
        names = {n for n, _, _ in routing}
        # 三读齐到（请求路径确实穿过路由快照面）
        self.assertTrue({"engines", "cloud", "upstreams"} <= names,
                        f"仪表未捕获路由三读：{names}")
        # T2 核心：路由读全部在锁内（单锁快照；脱敏读除外——安全关注点
        # 另有自己的语义，见 wrap 注记）
        off = [n for n, st, _ in routing
               if n in ("engines", "cloud") and not st]
        self.assertFalse(off, f"路由读在管理写锁外（混代窗口）：{off}")


if __name__ == "__main__":
    unittest.main()
