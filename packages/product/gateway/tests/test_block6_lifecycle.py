# 块6 T9 生命周期组（A-ENG1..A-ENG4）：A 类等价性回归收口（基线 IF 冻结 main 8c9f490）。
# 出处：state.py:47-60 转移表 + manager.py:492-505（A-ENG1）；health_checker.py:28-35
# 就绪口径（A-ENG2）；config.py:30,776-782 env 保护键（A-ENG3）；process_manager
# 启动轮询 poll + 失败带日志尾（A-ENG4，excluded-domains A-3）。
# TDD：先 RED 后 GREEN；stub 契约见 tests/_stub_engine.py（A-ENG2 增 unhealthy mode）。
# 本文件按项分批落盘：A-ENG3（T9）先行；T6/T7/T8 随 engines.py 实施提交。
import time
import unittest

from tests._harness import GatewayFixture, engine_spec, fresh_port
from tests.test_lifecycle import call

SWITCH = "/admin/engines/switch"


class Block6LifecycleBase(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        call(f"{self.gw.base_url}/admin/keys", "PUT",
             {"expected_revision": 0,
              "keys": [{"id": "acc", "key": "sk-test-0000000000000000"}]})
        self.ports = {"e1": fresh_port(), "e2": fresh_port(), "e3": fresh_port()}

    def tearDown(self):
        try:
            call(f"{self.gw.base_url}/admin/ops/reset", "POST")
        except Exception:
            pass
        self.gw.stop()
        self.gw.cleanup()

    def put_engines(self, engines: dict) -> None:
        _, view, _ = call(f"{self.gw.base_url}/admin/engines")
        code, out, _ = call(f"{self.gw.base_url}/admin/engines", "PUT",
                            {"expected_revision": view["revision"],
                             "engines": engines})
        self.assertEqual(code, 200, out)

    def start(self, eid: str) -> tuple:
        return call(f"{self.gw.base_url}/admin/engines/{eid}/start", "POST")

    def ownership(self, eid: str) -> str:
        _, view, _ = call(f"{self.gw.base_url}/api/engines")
        return view["engines"].get(eid, {}).get("ownership")


class T9ProtectedEnvKeysTest(Block6LifecycleBase):
    """A-ENG3（IF config.py@8c9f490:30,776-782）：launch.env 禁止覆盖保护键——
    声明校验 fail-closed 400 invalid_config，错误列出拒绝键；非保护键照常。"""

    def put_env(self, env: dict) -> tuple:
        _, view, _ = call(f"{self.gw.base_url}/admin/engines")
        spec = engine_spec(self.ports["e1"], "healthy", models=["m1"],
                           launch={"argv": ["/bin/true"], "env": env})
        return call(f"{self.gw.base_url}/admin/engines", "PUT",
                    {"expected_revision": view["revision"],
                     "engines": {"e1": spec}})

    def test_protected_keys_rejected_with_key_list(self):
        for key in ("PATH", "HOME", "PYTHONPATH", "CONDA_DEFAULT_ENV",
                    "CUDA_VISIBLE_DEVICES", "ASCEND_RT_VISIBLE_DEVICES",
                    "ASCEND_VISIBLE_DEVICES", "LD_LIBRARY_PATH", "LD_PRELOAD"):
            code, out, _ = self.put_env({key: "/x"})
            self.assertEqual((code, out["error"]), (400, "invalid_config"), key)
            self.assertTrue(any(key in i for i in out["issues"]), key)

    def test_ld_prefix_rejected(self):
        code, out, _ = self.put_env({"LD_DEBUG": "all"})
        self.assertEqual((code, out["error"]), (400, "invalid_config"), out)
        self.assertTrue(any("LD_DEBUG" in i for i in out["issues"]))

    def test_plain_env_still_accepted(self):
        code, out, _ = self.put_env({"MY_APP_FLAG": "1", "HF_HOME": "/tmp/hf"})
        self.assertEqual(code, 200, out)


if __name__ == "__main__":
    unittest.main()
