# Q37R follow-up 锁纪律钉（2026-12-17，routing 域）：管理面/数据面四处
# 运行态组装（_engine_runtime_states→mgr.classify→port_owner lsof/fuser
# timeout=5s/引擎）不得押管理写锁——Q37R-1 已修 explain 面（1129 锁外），
# 本钉把同款纪律覆盖到存量三面+数据面热路径：
#   ① /admin/pools/servable-models（_pool_servable_view，管理+数据面共用）
#   ② /admin/pools/dry-run（块4 T3 同型存量）
#   ③ /admin/pools/status（块4 T5 同型存量）
#   ④ /v1/chat/completions 池转发（数据面热路径——每请求×每引擎押锁最劣）
# 仪表：包 _engine_runtime_states 记录调用瞬间 _ADMIN_WRITE_LOCK.locked()；
# 任一 True = 锁内押锁（RED）。请求本身 200 + 仪表非空防假绿。
# 全部夹具合成（stub upstream / host.example），脱敏红线。
import threading
import unittest
import unittest.mock

from atlasfabric_gateway import pools_http
from tests._harness import GatewayFixture, seed_upstreams
from tests.test_bridge_http import CHAT, KEY, BodyStub, call
from tests.test_pools_config import _pool
from tests.test_s5b_security_fixes import _STUB_BEHAVIOR, _profile_cand


class _LockDisciplineBase(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = BodyStub(_STUB_BEHAVIOR)
        self.stub.start()
        seed_upstreams(self.gw.root, {
            "pa": {"base_url": self.stub.base_url, "api_key": "pk-gen1",
                   "models": ["prof-model"]}})
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": 0,
                          "pools": {"fabric-web": _pool(candidates=[
                              _profile_cand("p1", 1, "pa", "prof-model")])}})
        self.assertEqual(code, 200, out)
        self.lock_flags: list[bool] = []
        real = pools_http.PoolsHandlersMixin._engine_runtime_states

        def spy(hdl, *args, **kwargs):
            self.lock_flags.append(hdl.deps._ADMIN_WRITE_LOCK.locked())
            return real(hdl, *args, **kwargs)

        patcher = unittest.mock.patch.object(
            pools_http.PoolsHandlersMixin, "_engine_runtime_states", spy)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _assert_classify_outside_lock(self, code, out):
        self.assertEqual(code, 200, out)
        self.assertTrue(self.lock_flags,
                        "仪表未捕获任何运行态组装调用（面未到达）")
        self.assertFalse(
            any(self.lock_flags),
            f"classify/运行态组装在管理写锁内执行：{self.lock_flags}")


class ServableModelsLockTest(_LockDisciplineBase):
    """① 管理面可服务清单（_pool_servable_view：管理+数据面共用投影）。"""

    def test_classify_outside_admin_lock(self):
        code, out = call(f"{self.gw.base_url}/admin/pools/servable-models",
                         "POST", {"pool": "fabric-web"})
        self._assert_classify_outside_lock(code, out)


class DryRunLockTest(_LockDisciplineBase):
    """② dry-run（块4 T3 同型存量）。"""

    def test_classify_outside_admin_lock(self):
        code, out = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                         {"pool": "fabric-web", "protocol": "openai"})
        self._assert_classify_outside_lock(code, out)


class PoolsStatusLockTest(_LockDisciplineBase):
    """③ status（块4 T5 同型存量）。"""

    def test_classify_outside_admin_lock(self):
        code, out = call(f"{self.gw.base_url}/admin/pools/status", "GET")
        self._assert_classify_outside_lock(code, out)


class PoolForwardLockTest(_LockDisciplineBase):
    """④ 数据面池转发热路径（每请求押管理写锁跑 lsof——最劣面）。"""

    def test_classify_outside_admin_lock(self):
        code, out = call(f"{self.gw.base_url}{CHAT}", "POST",
                         {"model": "fabric-web", "messages": []})
        self._assert_classify_outside_lock(code, out)


if __name__ == "__main__":
    unittest.main()
