# 本地推理 P1（0.1.70）R4b：发射链接线（声明选入受管形；legacy 语义逐字
# 不变；停止条件票 8181999483/8182027647 修订后形）。
# 边界（F4+整体层分段票）：
# ①无声明 → legacy 路径逐字不变（gpu_role/--gpus all 不动、零租约行、
#   entry 无 device_key/instance_id）；
# ②spec.device 声明选入受管形：selector 贯穿（normalized 实例指纹→env/argv
#   载体裸值→inspect/现场同键）、实例身份持久、host_leases 租约同键；
# ③占用闸（reserve 前只读采集）：不可观测/外部占用不抢占（无租约行≠空闲）；
# ④提交前现场证据：进程 pid→uuid≡声明+外部 clear；容器 inspect 全字段
#   （64-hex Id≡run stdout/State/Labels verdict/DeviceRequests 唯一对应/
#   HostPort≡声明端口）+holder 双核+现场占用——任一不足→pending 阻断留证；
# ⑤DockerUnavailable/非零 rc/inspect/compute 异常≠未创建——阻断留证不
#   cancel；仅构造终形断链（可证 pre-spawn）撤销预留；
# ⑥就绪失败=专属回滚事务（可证退出+端口释放→release；任一失败保留阻断
#   全部，报待核验）；
# ⑦受管对象旧 stop/reconcile/卸载收敛阻断（声明/账本/租约保留，R4c 处置）；
# ⑧指纹统一：受管 entry.spec_fp=normalized 有效配置指纹；声明漂移在
#   _spec_match 暴露（legacy entry 兼容不变）。
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from atlasfabric_gateway import device_contract as dc
from atlasfabric_gateway import host_leases, launch_txn
from atlasfabric_gateway.engines import (EngineManager, EngineOpError,
                                         StartFailed)

STUB = str(Path(__file__).parent / "_stub_engine.py")
_HEX64 = "ab" * 32


def fresh_port() -> int:
    for _ in range(64):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]
        finally:
            s.close()
    raise RuntimeError("fresh_port: 64 次探测未得空闲端口（异常环境）")


def spec(port: int, argv=None, **over):
    s = {"type": "vllm", "models": ["stub-model"], "port": port,
         "gpu_role": "exclusive",
         "launch": {"argv": argv or [sys.executable, STUB, str(port),
                                     "healthy"]},
         "ready_timeout": 10}
    s.update(over)
    return s


class TempRoot:
    def __enter__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name)
        return self.path

    def __exit__(self, *exc):
        self._tmp.cleanup()
        return False


class LaunchWiringTest(unittest.TestCase):
    """R4b Slice A：进程形受管发射链（真实 stub 子进程 + 注入租约域/观测面）。"""

    def setUp(self):
        self._tmp = TempRoot()
        self.root = self._tmp.__enter__()
        self.lease_dir = str(self.root / "lease-state")
        self.port = fresh_port()
        self._spawned = []
        self._real_popen = subprocess.Popen   # 先捕获真件：patch 模块级
        # Popen 会拦截 subprocess.run 内部调用（lsof 探测），不能自递归
        self._popen_patch = mock.patch(
            "atlasfabric_gateway.engines.subprocess.Popen",
            side_effect=self._capture_popen)
        self._popen_patch.start()
        self.mgr = self._make_mgr()

    def _make_mgr(self, **over):
        def prober():
            # 现场观测面：**存活**的已发射 stub pid → 声明 uuid（phase-aware：
            # 发射前空表=clear，发射后现场一致；回滚杀掉后不再计入占用）
            rows = []
            for s_ in self._spawned:
                try:
                    os.kill(s_["pid"], 0)
                except OSError:
                    continue
                rows.append({"pid": s_["pid"], "uuid": "GPU-t1"})
            return rows
        kw = {"lease_state_dir": self.lease_dir, "occupancy_prober": prober}
        kw.update(over)
        return EngineManager(self.root, **kw)

    def _capture_popen(self, argv, **kw):
        proc = self._real_popen(argv, **kw)
        if kw.get("env") is not None:   # 只记账引擎发射（lsof 探测无 env）
            self._spawned.append({"argv": list(argv),
                                  "env": dict(kw["env"]),
                                  "pid": proc.pid})
        return proc

    def tearDown(self):
        self._popen_patch.stop()
        for eid, entry in list(self.mgr.store.read()["engines"].items()):
            if entry.get("device_key"):
                continue      # 受管对象不经旧 stop（阻断语义本身在被测面）
            try:
                self.mgr.stop(eid, spec(self.port))
            except Exception:
                pass
        self._tmp.__exit__(None, None, None)

    def test_legacy_without_declaration_unchanged(self):
        # ①无声明 → legacy 逐字不变：gpu_role 照旧、零租约行、entry 无
        # device_key/instance_id、实例记录不落
        s = spec(self.port)
        r = self.mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        entry = self.mgr.store.read()["engines"]["e1"]
        self.assertIn("pid", entry)
        self.assertNotIn("device_key", entry)
        self.assertNotIn("instance_id", entry)
        self.assertFalse(os.path.exists(os.path.join(
            self.lease_dir, "leases.json")))
        inst_dir = self.root / "data" / "engine-instances"
        self.assertFalse(inst_dir.exists() and os.listdir(inst_dir))

    def test_declared_managed_process_launch_full_chain(self):
        # ②声明 uuid → 受管形：env 载体裸 UUID、实例身份持久、租约 lease 行
        s = spec(self.port, device={"uuid": "GPU-t1"})
        r = self.mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        entry = self.mgr.store.read()["engines"]["e1"]
        self.assertEqual(entry["device_key"], "gpu:GPU-t1")
        self.assertTrue(entry["instance_id"])
        self.assertEqual(entry["generation"], 1)
        spawned = self._spawned[-1]
        self.assertEqual(spawned["env"].get("CUDA_VISIBLE_DEVICES"),
                         "GPU-t1")     # 裸值投影（F4 钉①）
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-t1")
        self.assertEqual(row["state"], "lease")
        self.assertEqual(row["root"], str(self.root))
        self.assertEqual(row["instance_id"], entry["instance_id"])
        self.assertEqual(row["generation"], 1)
        self.assertEqual(row["holder"]["pid"], entry["pid"])
        self.assertGreater(row["holder"]["start_time"], 0)
        # 指纹统一：entry.spec_fp=normalized 有效配置指纹
        rec_path = self.root / "data" / "engine-instances" / "e1.json"
        rec = json.loads(rec_path.read_text(encoding="utf-8"))
        self.assertEqual(rec["instance_id"], entry["instance_id"])
        norm_fp = launch_txn.canonical_fingerprint(
            {**s, "device": {"selector": "uuid", "uuid": "GPU-t1"}})
        self.assertEqual(rec["config_fingerprint"], norm_fp)
        self.assertEqual(entry["spec_fp"], norm_fp)
        # spec_match：同 spec=match；声明漂移/文本漂移=drift
        self.assertEqual(self.mgr._spec_match("e1", s, "owned"), "match")
        self.assertEqual(self.mgr._spec_match(
            "e1", {**s, "port": self.port + 1}, "owned"), "drift")
        self.assertEqual(self.mgr._spec_match(
            "e1", {**s, "device": {"uuid": "GPU-other"}}, "owned"), "drift")

    def test_ready_failure_preserves_all_pending_reclaim(self):
        # ⑥就绪失败：不 kill/不清账/不删租约——对象/声明/账本/租约全保留
        # （统一 pending_reclaim；R4c 完整 verifier 处置，Mac 冻结无删除面）
        s = spec(self.port, device={"uuid": "GPU-t1"}, ready_timeout=1)
        unhealthy = self._make_mgr()
        with mock.patch.object(unhealthy, "probe_health",
                               return_value="unreachable"):
            with self.assertRaises(EngineOpError) as cm:
                unhealthy.start("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        entry = unhealthy.store.read()["engines"]["e1"]
        self.assertEqual(entry["device_key"], "gpu:GPU-t1")   # 声明保留
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-t1")
        self.assertEqual(row["state"], "lease")               # 租约保留
        self.assertTrue(self._spawned)
        try:
            os.kill(self._spawned[-1]["pid"], 0)   # 对象保留（未杀）
            alive = True
        except OSError:
            alive = False
        self.assertTrue(alive)
        # 测试收尾：直接终止本测发射的 stub（不经被测语义）
        for s_ in self._spawned:
            try:
                os.kill(s_["pid"], 9)
            except OSError:
                pass

    def test_uuid_declaration_never_touches_probe_face(self):
        # uuid 直声明零采集面触碰（device_runner 不发 index 解析探针）
        s = spec(self.port, device={"uuid": "GPU-t1"})
        with mock.patch.object(
                self.mgr, "device_runner",
                side_effect=AssertionError("uuid 直声明不得触碰采集面")):
            r = self.mgr.start("e1", s)
        self.assertEqual(r["status"], "started")

    def test_index_probe_failure_refuses_launch(self):
        s = spec(self.port, device={"index": 7})

        def run(argv, **kw):
            class _R:
                returncode = 1
                stdout = ""
            return _R()

        with mock.patch.object(self.mgr, "device_runner", side_effect=run):
            with self.assertRaises(StartFailed):
                self.mgr.start("e1", s)
        self.assertEqual(self._spawned, [])
        self.assertFalse(os.path.exists(os.path.join(
            self.lease_dir, "leases.json")))

    def test_binding_conflict_refuses_over_silent_override(self):
        # ④绑定冲突：拒绝静默覆盖（配置级拒绝，先于占用探针）
        s = spec(self.port, device={"uuid": "GPU-t1"},
                 launch={"argv": [sys.executable, STUB, str(self.port),
                                  "healthy"],
                         "env": {"CUDA_VISIBLE_DEVICES": "0"}})
        with self.assertRaises(StartFailed):
            self.mgr.start("e1", s)
        self.assertEqual(self._spawned, [])

    def test_occupancy_gate_occupied_refuses_pre_reserve(self):
        # ③占用闸：外部 compute pid → 拒发射零 spawn 零账（无租约行≠空闲）
        s = spec(self.port, device={"uuid": "GPU-t1"})
        mgr = self._make_mgr(occupancy_prober=lambda: [
            {"pid": 111111, "uuid": "GPU-t1"}])
        with self.assertRaises(StartFailed):
            mgr.start("e1", s)
        self.assertEqual(self._spawned, [])
        self.assertFalse(os.path.exists(os.path.join(
            self.lease_dir, "leases.json")))

    def test_occupancy_gate_unobservable_refuses(self):
        # ③不可观测 → 不抢占（StartFailed，零账）
        s = spec(self.port, device={"uuid": "GPU-t1"})
        mgr = self._make_mgr(occupancy_prober=lambda: None)
        with self.assertRaises(StartFailed):
            mgr.start("e1", s)
        self.assertEqual(self._spawned, [])

    def test_onsite_mismatch_blocks_pending(self):
        # ④现场设备与声明不一致 → 已创建失败：pending_verify 阻断留证
        s = spec(self.port, device={"uuid": "GPU-t1"})

        def prober():
            rows = [{"pid": s_["pid"], "uuid": "GPU-t1"}
                    for s_ in self._spawned]
            if rows:
                rows[-1]["uuid"] = "GPU-OTHER"   # 现场漂移
            return rows

        mgr = self._make_mgr(occupancy_prober=prober)
        with self.assertRaises(RuntimeError):
            mgr.start("e1", s)
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-t1")
        self.assertEqual(row["state"], "pending_verify")
        self.assertNotIn("e1", mgr.store.read()["engines"])
        self.assertTrue(self._spawned)           # 对象已创建（保留不杀）

    def test_stop_managed_refused_preserves_all(self):
        # ⑦受管对象旧 stop 阻断：声明/账本/租约保留（统一 pending_reclaim）
        s = spec(self.port, device={"uuid": "GPU-t1"})
        self.mgr.start("e1", s)
        with self.assertRaises(EngineOpError) as cm:
            self.mgr.stop("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        entry = self.mgr.store.read()["engines"]["e1"]
        self.assertEqual(entry["device_key"], "gpu:GPU-t1")   # 声明保留
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-t1")
        self.assertEqual(row["state"], "lease")               # 租约保留

    def test_reconcile_managed_deferred(self):
        # ⑦受管对象旧 reconcile 阻断：managed_deferred，账/租约保留
        s = spec(self.port, device={"uuid": "GPU-t1"})
        self.mgr.start("e1", s)
        actions = self.mgr.reconcile({"e1": s})["actions"]
        self.assertTrue(any("managed_deferred" in a for a in actions))
        entry = self.mgr.store.read()["engines"]["e1"]
        self.assertEqual(entry["device_key"], "gpu:GPU-t1")
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-t1")
        self.assertEqual(row["state"], "lease")


    def test_occupancy_validator_inlock_barrier(self):
        # F4 barrier：锁外采样仅优化——锁内重采样发现被抢 → LeaseConflict
        # 零写（launcher 零调用，抢占方未写账）
        calls = {"n": 0}

        def prober():
            calls["n"] += 1
            if calls["n"] <= 1:
                return []                                # 锁外采样=clear
            return [{"pid": 111111, "uuid": "GPU-t1"}]   # 锁内重采样=被抢

        mgr = self._make_mgr(occupancy_prober=prober)
        s = spec(self.port, device={"uuid": "GPU-t1"})
        with self.assertRaises(StartFailed):
            mgr.start("e1", s)
        self.assertEqual(self._spawned, [])              # launcher 零调用
        self.assertFalse(os.path.exists(os.path.join(
            self.lease_dir, "leases.json")))             # 零写账

    def test_occupancy_validator_inlock_unknown_refuses(self):
        # 锁内重采样不可观测 → 拒绝零写（不抢占）
        calls = {"n": 0}

        def prober():
            calls["n"] += 1
            return [] if calls["n"] <= 1 else None

        mgr = self._make_mgr(occupancy_prober=prober)
        s = spec(self.port, device={"uuid": "GPU-t1"})
        with self.assertRaises(StartFailed):
            mgr.start("e1", s)
        self.assertEqual(self._spawned, [])
        self.assertFalse(os.path.exists(os.path.join(
            self.lease_dir, "leases.json")))

class _HealthyManager(EngineManager):
    """就绪门直通（docker 受管发射器行为单测的桩面，同 block9 S4 桩形）。"""

    def probe_health(self, spec, *, budget=None):
        return "healthy"


class FakeDocker:
    """docker CLI 桩：script(argv) → (rc, stdout, stderr)；记录全部调用。"""

    def __init__(self, script):
        self.script = script
        self.calls = []

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        out = self.script(argv)
        if isinstance(out, Exception):
            raise out
        rc, so, se = out
        return subprocess.CompletedProcess(argv, rc, stdout=so, stderr=se)


class DockerManagedTest(unittest.TestCase):
    """R4b Slice B：受管容器发射链——占用闸/--gpus device 替换 all/受管标签/
    断链前置/inspect 全字段核（Id/State/Labels/DeviceRequests/HostPort）/
    run 失败与异常阻断留证不 cancel/就绪失败专属回滚事务。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.lease_dir = str(self.root / "lease-state")
        self.state = {"running": False, "labels": {}, "run_fail": None,
                      "inspect_fail": False, "id_mismatch": False,
                      "label_mismatch": False, "device_mismatch": False,
                      "hostport_mismatch": False, "state_pid": None,
                      "daemon_down_on_run": False}
        self.port = 9299

    def tearDown(self):
        self._tmp.cleanup()

    def dspec(self, **over):
        s = {"type": "docker", "models": ["stub-model"], "port": self.port,
             "gpu_role": "exclusive", "image": "af-synthetic/stub:latest",
             "ready_timeout": 2}
        s.update(over)
        return s

    def make_mgr(self, **over):
        def prober():
            if not self.state["running"]:
                return []
            return [{"pid": os.getpid(), "uuid": "GPU-t1"}]
        kw = {"lease_state_dir": self.lease_dir, "occupancy_prober": prober}
        kw.update(over)
        return _HealthyManager(self.root, **kw)

    def runner(self):
        def script(argv):
            cmd = argv[1] if len(argv) > 1 else ""
            if cmd == "version":
                return (0, "24.0.0\n", "")
            if self.state["daemon_down_on_run"] and cmd == "run":
                from atlasfabric_gateway.engines import DockerUnavailable
                return DockerUnavailable("daemon 掉线")
            if cmd == "run":
                if self.state["run_fail"] is not None:
                    rc, se = self.state["run_fail"]
                    return (rc, "", se)
                self.state["running"] = True
                labels = {}
                for i, a in enumerate(argv):
                    if a == "--label" and i + 1 < len(argv):
                        k_, _, v_ = argv[i + 1].partition("=")
                        labels[k_] = v_
                self.state["labels"] = labels
                return (0, _HEX64 + "\n", "")
            if cmd == "inspect":
                fmt = argv[argv.index("--format") + 1]
                if fmt == "{{json .State}}":
                    # classify 面（_docker_inspect_running）：名不存在按
                    # no such object 语义返回
                    if not self.state["running"]:
                        return (1, "", "Error: No such object: x")
                    return (0, json.dumps({"Running": True}), "")
                if self.state["inspect_fail"]:
                    return (1, "", "No such object")
                if fmt == "{{.State.Running}}":
                    return (0, "true\n", "")
                if not self.state["running"]:
                    return (1, "", "No such object")
                if fmt == "{{json .}}":
                    pid = self.state["state_pid"] or os.getpid()
                    dev_ids = ["GPU-OTHER"] if self.state["device_mismatch"] \
                        else ["GPU-t1"]
                    host_port = "9999" if self.state["hostport_mismatch"] \
                        else str(self.port)
                    instance = "inst-OTHER" if self.state["label_mismatch"] \
                        else self.state["labels"].get("af.instance")
                    ident = "b" * 64 if self.state["id_mismatch"] else _HEX64
                    return (0, json.dumps({
                        "Id": ident,
                        "State": {"Running": True, "Pid": pid},
                        "Config": {"Labels": {
                            "af.managed": "1",
                            "af.instance": instance,
                            "af.generation": self.state["labels"].get(
                                "af.generation", "1"),
                            "af.device": self.state["labels"].get(
                                "af.device", "GPU-t1")}},
                        "HostConfig": {"DeviceRequests": [
                            {"DeviceIDs": dev_ids}]},
                        "NetworkSettings": {"Ports": {
                            f"{self.port}/tcp": [{"HostPort": host_port}]}}},
                    ), "")
                return (0, "", "")
            if cmd == "rm":
                self.state["running"] = False
                return (0, "af-e1\n", "")
            return (0, "", "")

        return FakeDocker(script)

    def test_docker_managed_happy_path_binds_device_with_labels(self):
        runner = self.runner()
        mgr = self.make_mgr()
        mgr._runner = runner
        s = self.dspec(device={"uuid": "GPU-t1"})
        r = mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        run_argv = next(c for c in runner.calls if c[1] == "run")
        joined = " ".join(run_argv)
        self.assertIn("--gpus device=GPU-t1", joined)      # 裸值绑定
        self.assertNotIn("--gpus all", joined)             # 声明覆盖 gpu_role
        self.assertIn("--label af.managed=1", joined)
        self.assertIn("--label af.device=GPU-t1", joined)
        entry = mgr.store.read()["engines"]["e1"]
        self.assertEqual(entry["device_key"], "gpu:GPU-t1")
        self.assertEqual(entry["container_id"], _HEX64)    # 完整 64-hex
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-t1")
        self.assertEqual(row["state"], "lease")
        self.assertEqual(row["holder"]["pid"], os.getpid())

    def test_docker_managed_run_failure_blocks_pending_not_cancel(self):
        # ⑤非零 rc≠未创建——阻断留证（pending_verify），不撤销预留
        self.state["run_fail"] = (1, "boom")
        runner = self.runner()
        mgr = self.make_mgr()
        mgr._runner = runner
        with self.assertRaises(RuntimeError):
            mgr.start("e1", self.dspec(device={"uuid": "GPU-t1"}))
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-t1")
        self.assertEqual(row["state"], "pending_verify")
        self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_docker_managed_daemon_down_on_run_blocks_pending(self):
        # ⑤DockerUnavailable≠未创建——阻断留证
        self.state["daemon_down_on_run"] = True
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        with self.assertRaises(RuntimeError):
            mgr.start("e1", self.dspec(device={"uuid": "GPU-t1"}))
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-t1")
        self.assertEqual(row["state"], "pending_verify")

    def test_docker_managed_id_mismatch_blocks(self):
        self.state["id_mismatch"] = True
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        with self.assertRaises(RuntimeError):
            mgr.start("e1", self.dspec(device={"uuid": "GPU-t1"}))
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-t1")
        self.assertEqual(row["state"], "pending_verify")

    def test_docker_managed_label_mismatch_blocks(self):
        self.state["label_mismatch"] = True
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        with self.assertRaises(RuntimeError):
            mgr.start("e1", self.dspec(device={"uuid": "GPU-t1"}))
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-t1")
        self.assertEqual(row["state"], "pending_verify")

    def test_docker_managed_device_requests_not_unique_blocks(self):
        # ②af.device 标签仅辅助——DeviceRequests 与目标 UUID 唯一对应才是
        # 权威绑定证据
        self.state["device_mismatch"] = True
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        with self.assertRaises(RuntimeError):
            mgr.start("e1", self.dspec(device={"uuid": "GPU-t1"}))
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-t1")
        self.assertEqual(row["state"], "pending_verify")

    def test_docker_managed_hostport_mismatch_blocks(self):
        self.state["hostport_mismatch"] = True
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        with self.assertRaises(RuntimeError):
            mgr.start("e1", self.dspec(device={"uuid": "GPU-t1"}))
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-t1")
        self.assertEqual(row["state"], "pending_verify")

    def test_docker_managed_holder_unreadable_blocks_without_kill(self):
        # holder 不可读（StatePid 指向不存在进程）→ 阻断留证，rm 零调用
        self.state["state_pid"] = 999999999
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        with self.assertRaises(RuntimeError):
            mgr.start("e1", self.dspec(device={"uuid": "GPU-t1"}))
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-t1")
        self.assertEqual(row["state"], "pending_verify")
        self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_docker_managed_occupancy_gate_occupied_refuses(self):
        # ③占用闸（容器形）：外部 compute pid → 拒发射零容器零账
        mgr = self.make_mgr(occupancy_prober=lambda: [
            {"pid": 111111, "uuid": "GPU-t1"}])
        mgr._runner = self.runner()
        with self.assertRaises(StartFailed):
            mgr.start("e1", self.dspec(device={"uuid": "GPU-t1"}))
        run_calls = [c for c in mgr._runner.calls if c[1] == "run"]
        self.assertEqual(run_calls, [])
        self.assertFalse(os.path.exists(os.path.join(
            self.lease_dir, "leases.json")))

    def test_docker_managed_ready_failure_preserves_all(self):
        # ⑥就绪失败：不 rm/不清账/不删租约——容器/声明/账本/租约全保留
        # （pending_reclaim；R4c 完整 verifier 处置）
        class _Unhealthy(_HealthyManager):
            def probe_health(self, spec, *, budget=None):
                return "unreachable"

        runner = self.runner()
        # phase-aware 观测面（同 make_mgr）：发射后现场=本容器 StatePid+声明
        def prober():
            if not self.state["running"]:
                return []
            return [{"pid": os.getpid(), "uuid": "GPU-t1"}]
        mgr = _Unhealthy(self.root, lease_state_dir=self.lease_dir,
                         occupancy_prober=prober)
        mgr._runner = runner
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", self.dspec(device={"uuid": "GPU-t1"}))
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertFalse(any(c[1] == "rm" for c in runner.calls))  # 容器保留
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-t1")
        self.assertEqual(row["state"], "lease")                    # 租约保留
        self.assertIn("e1", mgr.store.read()["engines"])           # 声明保留

if __name__ == "__main__":
    unittest.main()
