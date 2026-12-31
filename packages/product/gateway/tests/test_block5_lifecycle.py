# 块5a T1/T2（方案定稿 v2；Ruling B5-7 stub 契约：tests/_stub_engine.py 位置参数
# <port> <mode>，unreachable=hang / starting=slowbind / healthy=healthy，无 dead）。
# T1 回归钉：switch/start 异常路径（回滚矩阵 + F2/F3 短路 + 账本无残留）。
# T2 回归钉：probe_health 与 /api/engines 视图同源（两方一致，B5-7 收缩口径）。
import subprocess
import sys
import time
import unittest

from tests._harness import GatewayFixture, engine_spec, fresh_port
from tests.test_lifecycle import call

AUTH = {"Authorization": "Bearer sk-test-0000000000000000"}
SWITCH = "/admin/engines/switch"


class Block5LifecycleBase(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        call(f"{self.gw.base_url}/admin/keys", "PUT",
             {"expected_revision": 0,
              "keys": [{"id": "acc", "key": "sk-test-0000000000000000"}]})
        self.ports = {"e1": fresh_port(), "e2": fresh_port()}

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

    def _anomalies(self):
        """S7 钥匙面同批：异常 message/detail 在 detail 门内——full detail
        断言带已 seed 凭据读（读者=操作者语义不变，S3e 批同先例）。"""
        return call(f"{self.gw.base_url}/api/anomalies?limit=50",
                    headers={"Authorization": "Bearer sk-test-0000000000000000"})

    def start(self, eid: str) -> tuple:
        return call(f"{self.gw.base_url}/admin/engines/{eid}/start", "POST")

    def ownership(self, eid: str) -> str:
        _, view, _ = call(f"{self.gw.base_url}/api/engines")
        return view["engines"].get(eid, {}).get("ownership")


class T1SwitchRollbackTest(Block5LifecycleBase):
    """T1：switch 目标 start 失败 → 自动回滚旧引擎；互斥清空；账本无残留。"""

    def setUp(self):
        super().setUp()
        self.put_engines({
            "e1": engine_spec(self.ports["e1"], "healthy", models=["m1"]),
            "e2": engine_spec(self.ports["e2"], "hang", ready_timeout=2,
                              models=["m2"])})
        code, out, _ = self.start("e1")
        self.assertEqual(code, 200, out)

    def test_switch_to_hang_rolls_back_old_engine(self):
        code, out, _ = call(f"{self.gw.base_url}{SWITCH}", "POST",
                            {"target": "e2"})
        self.assertEqual(code, 502, out)
        self.assertEqual(out["error"], "engine_start_failed")
        rolled = {r["engine"]: r["status"] for r in out.get("rollback", [])}
        self.assertEqual(rolled.get("e1"), "succeeded")
        self.assertEqual(self.ownership("e1"), "owned")   # 旧引擎已回拉
        self.assertEqual(self.ownership("e2"), "stopped")
        # 互斥清空：后续 switch 可用（switch_target 清空）
        code2, out2, _ = call(f"{self.gw.base_url}{SWITCH}", "POST",
                              {"target": "idle"})
        self.assertEqual(code2, 200, out2)
        self.assertEqual(self.ownership("e1"), "stopped")

    def test_switch_to_foreign_short_circuit_keeps_old(self):
        """评审 F2/F3 钉：目标 foreign 先短路——不得先停自有引擎再回滚。"""
        p3 = fresh_port()
        holder = subprocess.Popen(
            [sys.executable, "-c",
             "import socket,time;s=socket.socket();"
             f"s.bind(('127.0.0.1',{p3}));s.listen(1);time.sleep(30)"])
        try:
            time.sleep(0.4)  # holder bind 稳定
            self.put_engines({
                "e1": engine_spec(self.ports["e1"], "healthy", models=["m1"]),
                "e3": engine_spec(p3, "healthy", models=["m3"])})
            code, out, _ = call(f"{self.gw.base_url}{SWITCH}", "POST",
                                {"target": "e3"})
            self.assertEqual(code, 409, out)
            self.assertEqual(out["error"], "engine_port_foreign")
            self.assertEqual(self.ownership("e1"), "owned")  # 短路：旧引擎未停
        finally:
            holder.terminate()
            holder.wait(timeout=5)

    def test_start_failure_no_ledger_residue(self):
        code, out, _ = self.start("e2")
        self.assertEqual(code, 502, out)
        self.assertEqual(self.ownership("e2"), "stopped")
        # 账本不楔死：e1 stop → start 循环正常
        code, out, _ = call(f"{self.gw.base_url}/admin/engines/e1/stop", "POST")
        self.assertEqual(code, 200, out)
        code, out, _ = self.start("e1")
        self.assertEqual(code, 200, out)
        self.assertEqual(self.ownership("e1"), "owned")


class T2ReadinessGateTest(Block5LifecycleBase):
    """T2（B5-7 收缩口径）：probe_health 与 /api/engines 视图同源两方一致。"""

    def test_healthy_owned_and_probe_agree(self):
        self.put_engines({"e1": engine_spec(self.ports["e1"], "healthy",
                                            models=["m1"])})
        code, out, _ = self.start("e1")
        self.assertEqual(code, 200, out)
        _, view, _ = call(f"{self.gw.base_url}/api/engines")
        e = view["engines"]["e1"]
        self.assertEqual(e["ownership"], "owned")
        self.assertEqual(e.get("health"), "healthy")
        mgr = self.gw.server.mgr
        self.assertEqual(mgr.probe_health(
            {"port": self.ports["e1"]}), "healthy")

    def test_unreachable_and_failed_start_agree(self):
        self.put_engines({
            "e2": engine_spec(self.ports["e2"], "hang", ready_timeout=2,
                              models=["m2"])})
        mgr = self.gw.server.mgr
        # 未启动：端口自由 → probe unreachable（与视图 stopped 同义侧）
        self.assertEqual(mgr.probe_health({"port": self.ports["e2"]}),
                         "unreachable")
        code, out, _ = self.start("e2")
        self.assertEqual(code, 502, out)
        self.assertEqual(self.ownership("e2"), "stopped")

    def test_slowbind_becomes_owned_after_window(self):
        # slowbind 1.5s 后 bind：ready_timeout 足够 → owned + healthy
        p3 = fresh_port()
        self.put_engines({"e3": engine_spec(p3, "slowbind", ready_timeout=6,
                                            models=["m3"])})
        code, out, _ = self.start("e3")
        self.assertEqual(code, 200, out)
        self.assertEqual(self.ownership("e3"), "owned")
        mgr = self.gw.server.mgr
        self.assertEqual(mgr.probe_health({"port": p3}), "healthy")


if __name__ == "__main__":
    unittest.main()


class T3PackRecoveryTest(Block5LifecycleBase):
    """T3 卸包恢复：E7 removing 窗口回归 + failed 重装 + 孤儿 removing 收敛。"""

    PID = "llm.stub-echo"
    MODEL = "stub-pack-model"

    def _seed_state(self, status: str) -> None:
        from atlasfabric_gateway import packs as packs_mod
        rec = {"pack_id": self.PID, "status": status, "stage": status,
               "engine_spec": {"type": "generic", "models": [self.MODEL],
                               "port": self.ports["e1"], "gpu_role": "none",
                               "launch": {"argv": ["x"]}}}
        packs_mod.write_state(self.gw.root, {self.PID: rec})  # 裸 map（write_state 自包）

    def test_e7_removing_window_503(self):
        from atlasfabric_gateway import config, packs as packs_mod
        self._seed_state("removing")
        # engines 声明在场（包桥写入形态）→ 数据面命中引擎分支的 removing 窗口
        view = config.read_engines(self.gw.root)
        config.write_engines(self.gw.root, {
            **view["engines"],
            self.PID: {"type": "generic", "models": [self.MODEL],
                       "port": self.ports["e1"], "gpu_role": "none",
                       "launch": {"argv": ["x"]}}}, view["revision"])
        code, out, _ = call(f"{self.gw.base_url}/v1/chat/completions", "POST",
                            {"model": self.MODEL, "messages": []}, AUTH)
        self.assertEqual(code, 503, out)
        self.assertEqual(out["error"], "pack_uninstalling")

    def test_failed_record_reinstall_recovers(self):
        self._seed_state("failed")
        code, out, _ = call(f"{self.gw.base_url}/admin/packs/install", "POST",
                            {"pack_id": self.PID})
        self.assertIn(code, (200, 202), out)
        deadline = time.time() + 30
        stage = ""
        while time.time() < deadline:
            _, st, _ = call(f"{self.gw.base_url}/admin/packs/status")
            rec = (st.get("packs") or [{}])
            rec = next((r for r in st.get("packs", [])
                        if r.get("pack_id") == self.PID), {})
            stage = rec.get("stage", "")
            if stage in ("installed", "failed"):
                break
            time.sleep(0.5)
        self.assertEqual(stage, "installed")

    def test_orphan_removing_converged_by_reconcile(self):
        """T3 RED：网关重启后 stage=removing 无 worker——孤儿账本永久
        pack_uninstalling。reconcile 须收敛：停-if-owned、摘声明（snap 相同）、
        记录收敛 removed。"""
        from atlasfabric_gateway import config, packs as packs_mod
        spec = {"type": "generic", "models": [self.MODEL],
                "port": self.ports["e1"], "gpu_role": "none",
                "launch": {"argv": ["x"]}}
        self._seed_state("removing")
        view = config.read_engines(self.gw.root)
        config.write_engines(self.gw.root, {**view["engines"], self.PID: spec},
                             view["revision"])
        code, out, _ = call(f"{self.gw.base_url}/admin/ops/reconcile", "POST")
        self.assertEqual(code, 200, out)
        state = packs_mod.read_state(self.gw.root)["packs"][self.PID]
        self.assertEqual(state["status"], "removed")
        _, ev, _ = call(f"{self.gw.base_url}/admin/engines")
        self.assertNotIn(self.PID, ev["engines"])   # 声明已摘（snap 相同）

    def test_orphan_removing_modified_spec_fails_closed(self):
        """T3 RED：孤儿 removing + 声明被外部改 → 收敛 failed，不删他人声明。"""
        from atlasfabric_gateway import config, packs as packs_mod
        self._seed_state("removing")
        view = config.read_engines(self.gw.root)
        config.write_engines(self.gw.root, {
            **view["engines"],
            self.PID: {"type": "generic", "models": [" externally-kept"],
                       "port": self.ports["e1"], "gpu_role": "none",
                       "launch": {"argv": ["y"]}}}, view["revision"])
        code, out, _ = call(f"{self.gw.base_url}/admin/ops/reconcile", "POST")
        self.assertEqual(code, 200, out)
        state = packs_mod.read_state(self.gw.root)["packs"][self.PID]
        self.assertEqual(state["status"], "failed")
        _, ev, _ = call(f"{self.gw.base_url}/admin/engines")
        self.assertIn(self.PID, ev["engines"])      # 他人声明保留


class T4ConfigDriftTest(Block5LifecycleBase):
    """T4：配置变更不自动重启（既有语义钉）+ 声明漂移诊断事件（RED）。"""

    def test_put_engines_does_not_restart_owned(self):
        self.put_engines({"e1": engine_spec(self.ports["e1"], "healthy",
                                            models=["m1"])})
        code, out, _ = self.start("e1")
        self.assertEqual(code, 200, out)
        _, v1, _ = call(f"{self.gw.base_url}/api/engines")
        pid1 = v1["engines"]["e1"]["pid"]
        self.put_engines({"e1": engine_spec(self.ports["e1"], "healthy",
                                            models=["m1-renamed"])})
        _, v2, _ = call(f"{self.gw.base_url}/api/engines")
        self.assertEqual(v2["engines"]["e1"]["ownership"], "owned")
        self.assertEqual(v2["engines"]["e1"]["pid"], pid1)  # 未重启

    def test_put_engines_emits_drift_event(self):
        self.put_engines({"e1": engine_spec(self.ports["e1"], "healthy",
                                            models=["m1"])})
        code, out, _ = self.start("e1")
        self.assertEqual(code, 200, out)
        self.put_engines({"e1": engine_spec(self.ports["e1"], "healthy",
                                            models=["m1-renamed"])})
        deadline = time.time() + 3
        found = False
        while time.time() < deadline and not found:
            _, an, _ = self._anomalies()
            for e in an.get("events", []):
                if e.get("category") == "config" and "漂移" in (e.get("message") or ""):
                    found = True
            if not found:
                time.sleep(0.2)
        self.assertTrue(found, "PUT 改 owned 引擎声明应发漂移诊断事件")


if __name__ == "__main__":
    unittest.main()


class T4RemovedDriftTest(Block5LifecycleBase):
    """评审 F-1：删除 owned 引擎声明 → 漂移事件（对称遍历）+ 不重启。"""

    def test_remove_owned_declaration_emits_drift(self):
        self.put_engines({"e1": engine_spec(self.ports["e1"], "healthy",
                                            models=["m1"])})
        code, out, _ = self.start("e1")
        self.assertEqual(code, 200, out)
        _, v1, _ = call(f"{self.gw.base_url}/api/engines")
        pid1 = v1["engines"]["e1"]["pid"]
        self.put_engines({})   # 声明整体删除（payload 不再有 e1）
        _, v2, _ = call(f"{self.gw.base_url}/api/engines")
        self.assertNotIn("e1", v2["engines"])   # 声明已删（漂移前提）
        mgr = self.gw.server.mgr
        self.assertEqual(mgr.probe_health({"port": self.ports["e1"]}),
                         "healthy")   # 进程未被杀/未被重启——仍在跑
        self.assertEqual(pid1, v1["engines"]["e1"]["pid"])
        _, an, _ = self._anomalies()
        self.assertTrue(any(
            e.get("category") == "config"
            and "removed_drift" in (e.get("message") or "")
            for e in an.get("events", [])),
            "删除 owned 声明应发 removed_drift 事件")


class T3ConvergeIncompleteTest(Block5LifecycleBase):
    """评审 F-2：CAS 耗尽 → converge_incomplete 可见（不再静默）。"""

    PID = "llm.stub-echo"

    def test_cas_exhaustion_reports_incomplete(self):
        from atlasfabric_gateway import config, packs as packs_mod
        spec = {"type": "generic", "models": ["stub-pack-model"],
                "port": self.ports["e1"], "gpu_role": "none",
                "launch": {"argv": ["x"]}}
        packs_mod.write_state(self.gw.root,
                              {self.PID: {"pack_id": self.PID,
                                          "status": "removing",
                                          "stage": "removing",
                                          "engine_spec": spec}})
        view = config.read_engines(self.gw.root)
        config.write_engines(self.gw.root,
                             {**view["engines"], self.PID: spec},
                             view["revision"])
        calls = {"n": 0}
        real = config.write_engines

        def always_conflict(*a, **k):
            calls["n"] += 1
            raise config.RevisionConflict(99)

        config.write_engines = always_conflict
        try:
            actions = packs_mod.converge_orphan_uninstalls(self.gw.root,
                                                           self.gw.server.mgr)
        finally:
            config.write_engines = real
        self.assertGreaterEqual(calls["n"], 3)
        self.assertTrue(any("converge_incomplete" in a for a in actions),
                        actions)
        state = packs_mod.read_state(self.gw.root)["packs"][self.PID]
        self.assertEqual(state["status"], "removing")  # 未收敛，留待下次


class T3OrphanManagedNoDeclarationTest(Block5LifecycleBase):
    """补充小注③（8198579476）：受管判定前置——es=None（声明被外部移除）
    但实例记录在的受管对象不得落 removed（统一 pending_reclaim 保留）。"""

    PID = "llm.stub-echo"

    def test_orphan_managed_without_declaration_not_removed(self):
        from atlasfabric_gateway import packs as packs_mod
        from atlasfabric_gateway import launch_txn
        from atlasfabric_gateway.engines import PENDING_RECLAIM_CODE
        spec = {"type": "generic", "models": ["stub-pack-model"],
                "port": self.ports["e1"], "gpu_role": "none",
                "launch": {"argv": ["x"]}}
        packs_mod.write_state(self.gw.root,
                              {self.PID: {"pack_id": self.PID,
                                          "status": "removing",
                                          "stage": "removing",
                                          "engine_spec": spec}})
        # 声明整体移除（es=None）；实例记录在案（受管凭据）
        inst_dir = self.gw.root / "data" / "engine-instances"
        inst_dir.mkdir(parents=True, exist_ok=True)
        rec = launch_txn.new_instance_record("fp-orphan",
                                             clock=lambda: 1000.0)
        inst_path = str(inst_dir / f"{self.PID}.json")
        launch_txn.save_instance_record(inst_path, rec)
        actions = packs_mod.converge_orphan_uninstalls(
            self.gw.root, self.gw.server.mgr)
        self.assertTrue(
            any("converged to failed" in a for a in actions), actions)
        state = packs_mod.read_state(self.gw.root)["packs"][self.PID]
        self.assertEqual(state["status"], "failed")      # 不 removed
        self.assertEqual(state.get("error"), PENDING_RECLAIM_CODE)
        self.assertIsNotNone(
            launch_txn.load_instance_record(inst_path))  # 记录保留


class T5ConcurrencyPinTest(Block5LifecycleBase):
    """块6 T3（A08 矩阵补齐格）：CLI/HTTP 并发切换只启动一次——两个并发 switch
    打同一目标：互斥门保证不双启动（409 concurrent_switch 或时序上顺序重入为
    no-op/already_running），终态一致（目标 owned 恰一、旧引擎让位、网关存活）。"""

    def setUp(self):
        super().setUp()
        self.put_engines({
            "e1": engine_spec(self.ports["e1"], "healthy", models=["m1"]),
            "e2": engine_spec(self.ports["e2"], "healthy", models=["m2"])})
        code, out, _ = self.start("e1")
        self.assertEqual(code, 200, out)

    def test_concurrent_switch_starts_target_once(self):
        import threading
        results = []
        barrier = threading.Barrier(2)

        def go():
            barrier.wait()
            results.append(call(f"{self.gw.base_url}{SWITCH}", "POST",
                                {"target": "e2"}))

        threads = [threading.Thread(target=go) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(len(results), 2, "两线程都须返回")
        codes = [code for code, _, _ in results]
        self.assertEqual(codes.count(200) + codes.count(409), 2, codes)
        self.assertEqual(codes.count(200), 1,
                         "恰一次成功（不双启动、不双 409 死锁）" if 409 in codes else codes)
        self.assertEqual(self.ownership("e2"), "owned")
        self.assertEqual(self.ownership("e1"), "stopped")
        # 网关存活：互斥已释放（后续 switch 可用）
        code3, out3, _ = call(f"{self.gw.base_url}{SWITCH}", "POST",
                              {"target": "idle"})
        self.assertEqual(code3, 200, out3)
