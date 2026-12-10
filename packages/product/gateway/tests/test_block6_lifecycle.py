# 块6 T9 生命周期组（A-ENG1..A-ENG4）：A 类等价性回归收口（基线 IF 冻结 main 8c9f490）。
# 出处：state.py:47-60 转移表 + manager.py:492-505（A-ENG1）；health_checker.py:28-35
# 就绪口径（A-ENG2）；config.py:30,776-782 env 保护键（A-ENG3）；process_manager
# 启动轮询 poll + 失败带日志尾（A-ENG4，excluded-domains A-3）。
# TDD：先 RED 后 GREEN；stub 契约见 tests/_stub_engine.py（A-ENG2 增 unhealthy mode）。
import sys
import time
import unittest

from tests._harness import GatewayFixture, STUB_ENGINE, engine_spec, fresh_port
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


class T6SwitchTransitionTableTest(Block6LifecycleBase):
    """A-ENG1：转移表按 IF 基线——exclusive 在跑时 switch 到 shared/none 目标
    409 拒绝并指引先显式 switch idle；shared 在跑时 switch 到 exclusive 目标同拒。
    旧「先停全部自有 exclusive 再启动」路径删除；exclusive→exclusive 换血与
    shared→shared 热插拔保留。"""

    def test_exclusive_to_shared_rejected(self):
        self.put_engines({
            "e1": engine_spec(self.ports["e1"], "healthy", models=["m1"]),
            "e2": engine_spec(self.ports["e2"], "healthy", gpu_role="shared",
                              models=["m2"])})
        code, out, _ = self.start("e1")
        self.assertEqual(code, 200, out)
        code, out, _ = call(f"{self.gw.base_url}{SWITCH}", "POST", {"target": "e2"})
        self.assertEqual((code, out["error"]), (409, "invalid_gpu_transition"), out)
        self.assertIn("idle", out.get("detail", ""))   # 指引先显式 idle/stop
        self.assertEqual(self.ownership("e1"), "owned")  # 无副作用：旧引擎未被停

    def test_exclusive_to_none_rejected(self):
        self.put_engines({
            "e1": engine_spec(self.ports["e1"], "healthy", models=["m1"]),
            "e2": engine_spec(self.ports["e2"], "healthy", gpu_role="none",
                              models=["m2"])})
        code, out, _ = self.start("e1")
        self.assertEqual(code, 200, out)
        code, out, _ = call(f"{self.gw.base_url}{SWITCH}", "POST", {"target": "e2"})
        self.assertEqual((code, out["error"]), (409, "invalid_gpu_transition"), out)
        self.assertEqual(self.ownership("e1"), "owned")

    def test_shared_to_exclusive_rejected(self):
        self.put_engines({
            "e1": engine_spec(self.ports["e1"], "healthy", gpu_role="shared",
                              models=["m1"]),
            "e2": engine_spec(self.ports["e2"], "healthy", models=["m2"])})
        code, out, _ = self.start("e1")
        self.assertEqual(code, 200, out)
        code, out, _ = call(f"{self.gw.base_url}{SWITCH}", "POST", {"target": "e2"})
        self.assertEqual((code, out["error"]), (409, "invalid_gpu_transition"), out)
        self.assertEqual(self.ownership("e1"), "owned")

    def test_shared_hotplug_allowed(self):
        self.put_engines({
            "e1": engine_spec(self.ports["e1"], "healthy", gpu_role="shared",
                              models=["m1"]),
            "e2": engine_spec(self.ports["e2"], "healthy", gpu_role="shared",
                              models=["m2"])})
        code, out, _ = self.start("e1")
        self.assertEqual(code, 200, out)
        code, out, _ = call(f"{self.gw.base_url}{SWITCH}", "POST", {"target": "e2"})
        self.assertEqual(out.get("status"), "started", out)
        self.assertEqual(self.ownership("e1"), "owned")   # 热插拔：互不停
        self.assertEqual(self.ownership("e2"), "owned")

    def test_already_active_shared_target_hands_off_exclusive(self):
        # already_active（目标已 owned）不再触碰 GPU 态：shared 目标不停自有 exclusive
        self.put_engines({
            "e1": engine_spec(self.ports["e1"], "healthy", models=["m1"]),
            "e2": engine_spec(self.ports["e2"], "healthy", gpu_role="shared",
                              models=["m2"])})
        self.assertEqual(self.start("e1")[0], 200)
        self.assertEqual(self.start("e2")[0], 200)  # start 无排他闸，UI 可达状态
        code, out, _ = call(f"{self.gw.base_url}{SWITCH}", "POST", {"target": "e2"})
        self.assertEqual(out.get("status"), "already_active", out)
        self.assertEqual(self.ownership("e1"), "owned")   # 未被顺手停掉
        self.assertEqual(self.ownership("e2"), "owned")


class T7ReadinessGateTest(Block6LifecycleBase):
    """A-ENG2：start/switch 提交判据 = ready_timeout 内 probe_health==healthy
    （HTTP 200），「TCP 端口监听即提交」删除；超时 → StartFailed 走既有回滚。
    unhealthy stub（新 mode）= 端口已监听、HTTP 永不就绪。"""

    def test_start_unhealthy_engine_fails_not_commits(self):
        self.put_engines({"e1": engine_spec(self.ports["e1"], "unhealthy",
                                            ready_timeout=3, models=["m1"])})
        code, out, _ = self.start("e1")
        self.assertEqual((code, out["error"]), (502, "engine_start_failed"), out)
        self.assertIn("HTTP", out.get("detail", ""))   # 判据是健康，非端口监听
        self.assertEqual(self.ownership("e1"), "stopped")

    def test_switch_to_unhealthy_rolls_back(self):
        self.put_engines({
            "e1": engine_spec(self.ports["e1"], "healthy", models=["m1"]),
            "e2": engine_spec(self.ports["e2"], "unhealthy", ready_timeout=3,
                              models=["m2"])})
        code, out, _ = self.start("e1")
        self.assertEqual(code, 200, out)
        code, out, _ = call(f"{self.gw.base_url}{SWITCH}", "POST", {"target": "e2"})
        self.assertEqual((code, out["error"]), (502, "engine_start_failed"), out)
        rolled = {r["engine"]: r["status"] for r in out.get("rollback", [])}
        self.assertEqual(rolled.get("e1"), "succeeded")
        self.assertEqual(self.ownership("e1"), "owned")   # 旧引擎已回拉
        self.assertEqual(self.ownership("e2"), "stopped")


class T8StartFailFastLogTailTest(Block6LifecycleBase):
    """A-ENG4（excluded A-3）：等待窗内进程退出 → 立即 StartFailed（不等满
    ready_timeout），detail 附 logs/engines/<id>.log 尾部（既有捕获面）。"""

    def test_die_mode_fails_fast_with_log_tail(self):
        self.put_engines({"e1": engine_spec(self.ports["e1"], "die",
                                            ready_timeout=10, models=["m1"])})
        t0 = time.monotonic()
        code, out, _ = self.start("e1")
        elapsed = time.monotonic() - t0
        self.assertEqual((code, out["error"]), (502, "engine_start_failed"), out)
        self.assertLess(elapsed, 5.0,
                        f"秒退应快失败（实际 {elapsed:.1f}s = 等满 ready_timeout）")
        self.assertIn("stub dying immediately", out.get("detail", ""))  # 日志尾在场
        self.assertEqual(self.ownership("e1"), "stopped")


class T9HealthUrlOverrideTest(Block6LifecycleBase):
    """A-ENG5（excluded A-2 收口）：spec 可选 health_url 覆盖探活端点——IF 每
    引擎健康端点不同（/system_stats、自定义路径等），AF 通用端点集（/health、
    /v1/models）覆盖不了 → 该类引擎就绪门恒超时回滚。有 health_url 则只探它
    （IF 同构：cfg.health_url or 默认端点——覆盖而非追加）；否则走既有端点集
    （回归钉：不带 health_url 的引擎判定不变）。"""

    def test_start_with_custom_health_url_succeeds(self):
        self.put_engines({"e1": engine_spec(
            self.ports["e1"], "custom-health", models=["m1"],
            health_url="/custom/health")})
        code, out, _ = self.start("e1")
        self.assertEqual(code, 200, out)
        self.assertEqual(out.get("health"), "healthy")   # 就绪经自定义端点判定
        self.assertEqual(self.ownership("e1"), "owned")

    def test_custom_endpoint_engine_fails_without_health_url(self):
        # 回归钉：同一 stub 不带 health_url → 通用端点集不覆盖自定义端点
        # → 就绪门超时回滚（证明 200 判定来自 health_url 而非 stub 形态）
        self.put_engines({"e1": engine_spec(
            self.ports["e1"], "custom-health", models=["m1"], ready_timeout=3)})
        code, out, _ = self.start("e1")
        self.assertEqual((code, out["error"]), (502, "engine_start_failed"), out)
        self.assertIn("HTTP", out.get("detail", ""))
        self.assertEqual(self.ownership("e1"), "stopped")

    def test_redirect_health_not_followed(self):
        # 安全评审 M2①（随 A-ENG5 处置）：健康探针不跟随重定向——
        # /health 302 → /ok-health 200，跟随即误判 healthy；3xx = 非就绪
        self.put_engines({"e1": engine_spec(
            self.ports["e1"], "redirect-health", models=["m1"],
            ready_timeout=3)})
        code, out, _ = self.start("e1")
        self.assertEqual((code, out["error"]), (502, "engine_start_failed"), out)
        self.assertEqual(self.ownership("e1"), "stopped")

    def test_probe_budget_not_exceed_ready_timeout(self):
        # 安全评审 M2③（随 A-ENG5 处置）：双端点慢响应——累计探测耗时
        # 不得拖穿 ready_timeout（探测绝对截止 = min(累计探针, 剩余预算)；
        # 超时回滚收场，而非探针回来后误判 healthy 拖 3s 提交）
        self.put_engines({"e1": engine_spec(
            self.ports["e1"], "slow-health", models=["m1"], ready_timeout=2,
            launch={"argv": [sys.executable, STUB_ENGINE,
                             str(self.ports["e1"]), "slow-health", "3"]})})
        t0 = time.monotonic()
        code, out, _ = self.start("e1")
        elapsed = time.monotonic() - t0
        self.assertEqual((code, out["error"]), (502, "engine_start_failed"), out)
        self.assertLess(elapsed, 4.0,
                        f"探针不得拖穿 ready_timeout（实际 {elapsed:.1f}s）")
        self.assertEqual(self.ownership("e1"), "stopped")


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
