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
#   证据面（8188515400③：holder/现场/_block→LaunchEvidenceUnknown→
#   pending_reclaim 409 原链保留）；reserve/提交冲突面分别 StartFailed/
#   pending_reclaim 分流（CommitConflict）；
# ⑥就绪失败=全保留阻断（对象/声明/账本/租约 pending_reclaim；R4c 处置；
#   一次性 commit 重排=设计稿 §3.2 另票）；
# ⑦受管对象旧 stop/reconcile/卸载收敛阻断（声明/账本/租约保留，R4c 处置）；
# ⑧指纹统一：受管 entry.spec_fp=normalized 有效配置指纹；声明漂移在
#   _spec_match 暴露（同义大小写不漂移，8188515400①）；
# ⑨测试夹具：引擎捕获按 stub argv（Mac 根因票 8189232282——macOS ps 带
#   env 非引擎判据）；teardown 直接清本测登记 pid。
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

import time

from atlasfabric_gateway import device_contract as dc
from atlasfabric_gateway import engines
from atlasfabric_gateway import host_leases, launch_txn, reclaim_txn
from atlasfabric_gateway.engines import (EngineManager, EngineOpError,
                                         LaunchEvidenceUnknown, pid_alive,
                                         ProbeError, StartFailed)

STUB = str(Path(__file__).parent / "_stub_engine.py")
_HEX64 = "ab" * 32
# 合成 canonical UUID（白名单定形面；公开仓 fixture 脱敏合成值）
GPU_A = "GPU-12345678-abcd-ef01-2345-6789abcdef01"
GPU_B = "GPU-22345678-abcd-ef01-2345-6789abcdef02"
GPU_C = "GPU-32345678-abcd-ef01-2345-6789abcdef03"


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
                rows.append({"pid": s_["pid"], "uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"})
            return rows
        kw = {"lease_state_dir": self.lease_dir,
              "occupancy_prober": prober, "platform": "linux",
              # Mac 票 8189232282：受控 stat_reader（避免伪平台/真 reader
              # 混合；darwin 真实 ps 面由契约层专项用例与 Mac 同头复验）
              "stat_reader": lambda pid: 1700000000.0 + pid}
        kw.update(over)
        return EngineManager(self.root, **kw)

    def _capture_popen(self, argv, **kw):
        proc = self._real_popen(argv, **kw)
        # Mac 根因票 8189232282（实机实证）：macOS 上 ps/subprocess 探测
        # 也带 env——env 非 None 不是引擎判据；按明确引擎 stub argv 捕获
        #（保留真实 Popen 返回身份；不宽泛过滤丢真实发射）
        if any(isinstance(a, str) and "stub_engine" in a for a in argv):
            self._spawned.append({"argv": list(argv),
                                  "env": dict(kw.get("env") or {}),
                                  "pid": proc.pid})
        return proc

    def tearDown(self):
        self._popen_patch.stop()
        # Mac 票 8189232282：本测登记的真实受管子进程直接清理（不经旧
        # stop 绕过生产保护；防 skip-device_key 面孤儿泄漏）
        for s_ in self._spawned:
            try:
                os.kill(s_["pid"], signal.SIGTERM)
            except OSError:
                pass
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
        s = spec(self.port, device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"})
        r = self.mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        entry = self.mgr.store.read()["engines"]["e1"]
        self.assertEqual(entry["device_key"], "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        self.assertTrue(entry["instance_id"])
        self.assertEqual(entry["generation"], 1)
        spawned = self._spawned[-1]
        self.assertEqual(spawned["env"].get("CUDA_VISIBLE_DEVICES"),
                         "GPU-12345678-abcd-ef01-2345-6789abcdef01")     # 裸值投影（F4 钉①）
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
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
            {**s, "device": {"selector": "uuid", "uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}})
        self.assertEqual(rec["config_fingerprint"], norm_fp)
        self.assertEqual(entry["spec_fp"], norm_fp)
        # spec_match：同 spec=match；声明漂移/文本漂移=drift
        self.assertEqual(self.mgr._spec_match("e1", s, "owned"), "match")
        self.assertEqual(self.mgr._spec_match(
            "e1", {**s, "port": self.port + 1}, "owned"), "drift")
        self.assertEqual(self.mgr._spec_match(
            "e1", {**s, "device": {"uuid": "GPU-22345678-abcd-ef01-2345-6789abcdef02"}}, "owned"), "drift")

    def test_ready_failure_preserves_all_pending_reclaim(self):
        # ⑥就绪失败：不 kill/不清账/不删租约——对象/声明/账本/租约全保留
        # （统一 pending_reclaim；R4c 完整 verifier 处置，Mac 冻结无删除面）
        s = spec(self.port, device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}, ready_timeout=1)
        unhealthy = self._make_mgr()
        with mock.patch.object(unhealthy, "probe_health",
                               return_value="unreachable"):
            with self.assertRaises(EngineOpError) as cm:
                unhealthy.start("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        # §3.2 一次性 commit：就绪失败发生在 commit 前——对象/声明/实例
        # 记录保留，但 lease 未写（pending_verify）、entry 未发布（不可
        # 路由）——「未就绪不写 lease 或可路由」（8191181818）
        self.assertNotIn("e1", unhealthy.store.read()["engines"])
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        self.assertEqual(row["state"], "pending_verify")      # 预留转待核验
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
        s = spec(self.port, device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"})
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
        s = spec(self.port, device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"},
                 launch={"argv": [sys.executable, STUB, str(self.port),
                                  "healthy"],
                         "env": {"CUDA_VISIBLE_DEVICES": "0"}})
        with self.assertRaises(StartFailed):
            self.mgr.start("e1", s)
        self.assertEqual(self._spawned, [])

    def test_occupancy_gate_occupied_refuses_pre_reserve(self):
        # ③占用闸：外部 compute pid → 拒发射零 spawn 零账（无租约行≠空闲）
        s = spec(self.port, device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"})
        mgr = self._make_mgr(occupancy_prober=lambda: [
            {"pid": 111111, "uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}])
        with self.assertRaises(StartFailed):
            mgr.start("e1", s)
        self.assertEqual(self._spawned, [])
        self.assertFalse(os.path.exists(os.path.join(
            self.lease_dir, "leases.json")))

    def test_occupancy_gate_unobservable_refuses(self):
        # ③不可观测 → 不抢占（StartFailed，零账）
        s = spec(self.port, device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"})
        mgr = self._make_mgr(occupancy_prober=lambda: None)
        with self.assertRaises(StartFailed):
            mgr.start("e1", s)
        self.assertEqual(self._spawned, [])

    def test_onsite_mismatch_blocks_pending(self):
        # ④现场设备与声明不一致 → 已创建失败：pending_verify 阻断留证
        s = spec(self.port, device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"})

        def prober():
            rows = [{"pid": s_["pid"], "uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}
                    for s_ in self._spawned]
            if rows:
                rows[-1]["uuid"] = "GPU-32345678-abcd-ef01-2345-6789abcdef03"   # 现场漂移
            return rows

        mgr = self._make_mgr(occupancy_prober=prober)
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", s)
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertEqual(row["state"], "pending_verify")
        self.assertNotIn("e1", mgr.store.read()["engines"])
        self.assertTrue(self._spawned)           # 对象已创建（保留不杀）
        # F4 票②：spawn 后任何失败绝不删实例记录（证据保留，R4c 处置）
        self.assertTrue((self.root / "data" / "engine-instances"
                         / "e1.json").exists())

    def test_occupancy_gate_other_gpu_occupied_launches(self):
        # 票①正例：他卡外部占用不阻断本卡分配（按目标 UUID 过滤，非全局拒）
        def prober():
            rows = [{"pid": 111111, "uuid": GPU_C}]     # 他卡外部占用恒在
            for s_ in self._spawned:                    # 本卡=stub 自己
                try:
                    os.kill(s_["pid"], 0)
                except OSError:
                    continue
                rows.append({"pid": s_["pid"], "uuid": GPU_A})
            return rows

        mgr = self._make_mgr(occupancy_prober=prober)
        r = mgr.start("e1", spec(self.port, device={"uuid": GPU_A}))
        self.assertEqual(r["status"], "started")
        self.assertEqual(mgr.store.read()["engines"]["e1"]["device_key"],
                         f"gpu:{GPU_A}")

    def test_occupancy_gate_multirow_same_pid_by_row(self):
        # 票①同 PID 多 GPU 行按行计：同 PID 持目标卡=occupied，持他卡=clear
        s = spec(self.port, device={"uuid": GPU_A})
        mgr = self._make_mgr(occupancy_prober=lambda: [
            {"pid": 111111, "uuid": GPU_A}, {"pid": 111111, "uuid": GPU_C}])
        with self.assertRaises(StartFailed):
            mgr.start("e1", s)
        self.assertEqual(self._spawned, [])

    def test_default_prober_malformed_row_unknown(self):
        # 票⑤缺省采集器负例：非空行畸形（短行/非整数 pid）→ None（unknown），
        # 不静默 continue 把全畸形响应变 clear
        class _R:
            def __init__(self, out):
                self.returncode, self.stdout = 0, out

        for out in ("1234\n",                       # 短行缺 uuid
                    "abc, GPU-12345678-abcd-ef01-2345-6789abcdef01\n",
                    "123, \n"):
            mgr = self._make_mgr(
                occupancy_prober=None,
                device_runner=lambda a, _o=out, **k: _R(_o))
            self.assertIsNone(mgr._probe_occupancy(), out)
        mgr = self._make_mgr(
            occupancy_prober=None,
            device_runner=lambda a, **k: _R("123, GPU-12345678-abcd-ef01-2345-6789abcdef01\n"))
        self.assertEqual(mgr._probe_occupancy(),
                         [{"pid": 123, "uuid": GPU_A}])

    def test_onsite_definite_mismatch_no_retry(self):
        # 票⑥：definite mismatch（pid 挂他卡）即断不重试（确定证据不等待）
        calls = {"n": 0}

        def prober():
            calls["n"] += 1
            return [{"pid": 4242, "uuid": GPU_C}]

        mgr = self._make_mgr(occupancy_prober=prober)
        # 8188515400③：post-spawn 证据面异常类型=LaunchEvidenceUnknown
        #（engines.start 兜底翻译 409；本单测断言证据面类型）
        with self.assertRaises(LaunchEvidenceUnknown):
            mgr._onsite_evidence_check(4242, GPU_A, attempts=5, poll=0.01,
                                       sleep_fn=lambda s: None)
        self.assertEqual(calls["n"], 1)

    def test_onsite_absent_retries_window_then_blocks(self):
        # 票⑥：absent 在窗内重试（CUDA 上下文延迟属正常），窗尽未证 → 阻断
        calls = {"n": 0}
        sleeps = []

        def prober():
            calls["n"] += 1
            return []

        mgr = self._make_mgr(occupancy_prober=prober)
        with self.assertRaises(RuntimeError) as cm:
            mgr._onsite_evidence_check(4242, GPU_A, attempts=3, poll=0.01,
                                       sleep_fn=sleeps.append)
        self.assertIn("窗尽", str(cm.exception))
        self.assertEqual(calls["n"], 3)
        self.assertEqual(sleeps, [0.01, 0.01])

    def test_onsite_absent_then_appears_within_window(self):
        # 票⑥正例：首采 absent、窗内第二采现场成立 → 通过
        calls = {"n": 0}
        sleeps = []

        def prober():
            calls["n"] += 1
            if calls["n"] == 1:
                return []
            return [{"pid": 4242, "uuid": GPU_A}]

        mgr = self._make_mgr(occupancy_prober=prober)
        mgr._onsite_evidence_check(4242, GPU_A, attempts=5, poll=0.01,
                                   sleep_fn=sleeps.append)
        self.assertEqual(calls["n"], 2)
        self.assertEqual(sleeps, [0.01])

    def test_popen_sync_failure_revokes_reservation(self):
        # 票⑦：Popen 同步失败=可证未创建（pre-spawn）→ StartFailed 且预留
        # 撤销（零账零进程零 entry）
        s = spec(self.port, device={"uuid": GPU_A})

        def boom(argv, **kw):
            if kw.get("env") is not None:
                raise OSError("spawn failed (synthetic)")
            return self._capture_popen(argv, **kw)

        with mock.patch("atlasfabric_gateway.engines.subprocess.Popen",
                        side_effect=boom):
            with self.assertRaises(StartFailed):
                self.mgr.start("e1", s)
        self.assertEqual(self._spawned, [])
        self.assertIsNone(host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}"))
        self.assertNotIn("e1", self.mgr.store.read()["engines"])

    def test_default_stat_reader_wiring_not_masked(self):
        # engine 缺省 wiring 属性：stat_reader 缺省=生产契约函数，
        # holder start_time 经其落账（darwin lstart 分派本体由契约层
        # runner 注入用例覆盖；Mac 真机 ps 面随同头复验/真机验收）
        with mock.patch.object(dc, "stat_start_time",
                               return_value=91515.0) as fake:
            mgr = self._make_mgr(platform="linux", stat_reader=None)
            mgr.start("e1", spec(self.port, device={"uuid": GPU_A}))
        self.assertTrue(fake.called)
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["holder"]["start_time"], 91515.0)

    def test_darwin_device_declaration_refused(self):
        # Mac 票 8184409413：darwin 上 uuid/index 声明显式 unsupported——
        # engines 消费面拒发射（不落 legacy、不宣称 Mac 受管发射已通）
        dmgr = self._make_mgr(platform="darwin")
        with self.assertRaises(StartFailed) as cm:
            dmgr.start("e1", spec(self.port, device={"uuid": GPU_A}))
        self.assertIn("device_selector_unsupported_on_darwin",
                      str(cm.exception))
        self.assertEqual(self._spawned, [])
        self.assertFalse(os.path.exists(os.path.join(
            self.lease_dir, "leases.json")))

    def test_stat_reader_injection_feeds_holder(self):
        # Mac 票 8184409413 阻塞①：holder start_time 经注入 reader 采集
        #（测试不依赖真机 /proc；生产缺省 device_contract.stat_start_time）
        mgr = self._make_mgr(stat_reader=lambda pid: 4242.5)
        mgr.start("e1", spec(self.port, device={"uuid": GPU_A}))
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["holder"]["start_time"], 4242.5)

    def test_non_dict_device_declaration_refused_not_legacy(self):
        # 整体层 8186073205 票①：device 键在即声明意图——非 dict/空 dict
        # 形状非法 = malformed 拒发射，不得当「无声明」滑入 legacy 裸跑
        for decl in ("all", "0", "", None, {},
                     ["GPU-12345678-abcd-ef01-2345-6789abcdef01"]):
            with self.assertRaises(StartFailed):
                self.mgr.start("e1", spec(self.port, device=decl))
        self.assertEqual(self._spawned, [])
        self.assertFalse(os.path.exists(os.path.join(
            self.lease_dir, "leases.json")))

    def test_entry_none_means_caller_determined_absent(self):
        # F4 点核轮二：entry=None=调用方已判定查无 entry（**不重读**）；
        # 省参（sentinel）才自读账本——避免重读掩盖「已判定无运行账」语义
        s = spec(self.port, device={"uuid": GPU_A})
        self.mgr.start("e1", s)
        self.assertTrue(self.mgr.is_managed_object("e1"))    # 省参自读命中
        (self.root / "data" / "engine-instances" / "e1.json").unlink()
        self.assertFalse(self.mgr.is_managed_object("e1", None))
        self.assertTrue(self.mgr.is_managed_object("e1"))    # 省参仍自读

    def test_record_not_persisted_before_reservation(self):
        # 整体层 8186073205 票②：实例记录落盘推迟到 commit 面——reserve
        # 冲突/可证 pre-spawn 撤销后不得留下「无对象但全入口阻断」的死锁
        #（R4c 前无删除原语）
        # 场景 A：锁内 validator 冲突（LeaseConflict→StartFailed）
        calls = {"n": 0}

        def prober():
            calls["n"] += 1
            if calls["n"] <= 1:
                return []
            return [{"pid": 111111, "uuid": GPU_A}]

        mgr = self._make_mgr(occupancy_prober=prober)
        s = spec(self.port, device={"uuid": GPU_A})
        with self.assertRaises(StartFailed):
            mgr.start("e1", s)
        self.assertFalse((self.root / "data" / "engine-instances"
                          / "e1.json").exists())
        self.assertFalse(mgr.is_managed_object("e1"))
        # 场景 B：Popen OSError（可证 pre-spawn，预留撤销）
        mgr2 = self._make_mgr()

        def boom(argv, **kw):
            if kw.get("env") is not None:
                raise OSError("spawn failed (synthetic)")
            return self._capture_popen(argv, **kw)

        with mock.patch("atlasfabric_gateway.engines.subprocess.Popen",
                        side_effect=boom):
            with self.assertRaises(StartFailed):
                mgr2.start("e1", s)
        # 票②落盘点=launcher 前：Popen 失败时记录已在=证据保留（F4：不
        # unlink 丢证据）；预留已撤销、无 entry、无进程——孤儿记录归 R4c
        # 孤儿处置面（reserve 冲突/持久化失败两路径才无记录）
        self.assertTrue((self.root / "data" / "engine-instances"
                         / "e1.json").exists())
        self.assertIsNone(host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}"))
        self.assertNotIn("e1", mgr2.store.read()["engines"])
        # 场景 C：reserve 成功后持久化失败=可证 pre-spawn——撤销预留、
        # 无 entry 无对象、不写半记录（F4：不得 unlink 丢证据路径替代；
        # 独立 engine_id 与场景 B 的证据记录隔离）
        mgr3 = self._make_mgr()
        with mock.patch(
                "atlasfabric_gateway.engines.launch_txn.save_instance_record",
                side_effect=OSError("disk full (synthetic)")):
            with self.assertRaises(StartFailed):
                mgr3.start("e3", s)
        self.assertFalse((self.root / "data" / "engine-instances"
                          / "e3.json").exists())
        self.assertIsNone(host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}"))
        # 场景 C2：权限失败同撤销面；save 层原子 tmp 失败清理（except
        # BaseException unlink）——目录零 e4.json* 残留
        mgr4 = self._make_mgr()
        with mock.patch(
                "atlasfabric_gateway.engines.launch_txn.save_instance_record",
                side_effect=PermissionError("read-only fs (synthetic)")):
            with self.assertRaises(StartFailed):
                mgr4.start("e4", s)
        rec_dir = self.root / "data" / "engine-instances"
        self.assertEqual(list(rec_dir.glob("e4.json*")), [])
        self.assertIsNone(host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}"))
        # 正常发射后记录在（落盘点=reserve 成功后、launcher 内）
        mgr2.start("e1", s)
        self.assertTrue((self.root / "data" / "engine-instances"
                         / "e1.json").exists())
        self.assertTrue(mgr2.is_managed_object("e1"))

    def test_occupancy_gate_malformed_injected_row_unknown(self):
        # 安全扫描 F1（并入本票）：注入观测面同形状门——缺 uuid 键/非 dict
        # 行/非列表/空 uuid 一律 None（unknown）拒发射；无 uuid 行不得当
        # 「非目标卡」放行（fail-open）
        for rows in ([{"pid": 111111}],
                     [{"pid": 111111, "uuid": ""}],
                     [{"pid": 111111, "uuid": GPU_A}, {"nope": 1}],
                     [{"pid": True, "uuid": GPU_A}],
                     "nonsense"):
            mgr = self._make_mgr(occupancy_prober=lambda r=rows: r)
            with self.assertRaises(StartFailed):
                mgr.start("e1", spec(self.port, device={"uuid": GPU_A}))
        self.assertEqual(self._spawned, [])
        self.assertFalse(os.path.exists(os.path.join(
            self.lease_dir, "leases.json")))

    def test_onsite_undeclared_device_row_blocks(self):
        # 整体层 8187195850 裁决（覆盖此前票③「目标行优先」）：mine 全行
        # 集校验——任一行 uuid≠声明值即 holder_on_undeclared_device 阻断
        #（目标行存在不足为凭：同一进程在他卡闸面即占用者，两处身份判定
        # 不得矛盾；「驱动层不可能持他卡」是假设非证据；多设备需求另审）
        for rows in ([{"pid": 4242, "uuid": GPU_A},
                      {"pid": 4242, "uuid": GPU_C}],
                     [{"pid": 4242, "uuid": GPU_C},
                      {"pid": 4242, "uuid": GPU_A}],
                     [{"pid": 4242, "uuid": GPU_C}]):
            mgr = self._make_mgr(occupancy_prober=lambda r=rows: r)
            with self.assertRaises(RuntimeError) as cm:
                mgr._onsite_evidence_check(4242, GPU_A, attempts=2,
                                           poll=0.01,
                                           sleep_fn=lambda s: None)
            self.assertIn("holder_on_undeclared_device", str(cm.exception))
        # 单目标行正例：全行==声明值 → 现场证据成立
        mgr = self._make_mgr(occupancy_prober=lambda: [
            {"pid": 4242, "uuid": GPU_A}])
        mgr._onsite_evidence_check(4242, GPU_A, attempts=2, poll=0.01,
                                   sleep_fn=lambda s: None)   # 不抛=过

    def test_entryless_guard_loads_ledger_self(self):
        # 安全扫描 F3：entry 缺省时 helper 自读账本——device_key 在而实例
        # 记录文件被外删，adopt/sleep/收敛（无 entry 调用面）仍阻断
        s = spec(self.port, device={"uuid": GPU_A})
        self.mgr.start("e1", s)
        (self.root / "data" / "engine-instances" / "e1.json").unlink()
        entry = self.mgr.store.read()["engines"]["e1"]
        self.assertIn("device_key", entry)
        self.assertTrue(self.mgr.is_managed_object("e1"))          # 无 entry
        self.assertTrue(self.mgr.is_managed_object("e1", entry))   # 显式 entry
        with self.assertRaises(EngineOpError) as cm:
            self.mgr.adopt("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        with self.assertRaises(EngineOpError) as cm2:
            self.mgr.sleep("e1", s)
        self.assertEqual(cm2.exception.code, "pending_reclaim")

    def test_commit_conflict_post_spawn_pending_reclaim(self):
        # 补充票8187298149①：post-spawn 提交面冲突=运行对象已在跑——转
        # pending_reclaim 409（保留运行对象+账面行），不笼统 StartFailed
        s = spec(self.port, device={"uuid": GPU_A})
        with mock.patch("atlasfabric_gateway.host_leases.commit",
                        side_effect=host_leases.LeaseConflict(
                            "跨身份提交冲突")):
            with self.assertRaises(EngineOpError) as cm:
                self.mgr.start("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertTrue(self._spawned)                    # 运行对象保留
        self.assertIsNotNone(host_leases.lookup(
            self.lease_dir, f"gpu:{GPU_A}"))              # 账面行保留

    def test_logprep_failure_revokes_reservation(self):
        # 补充票③：log_dir.mkdir/open 在 Popen 前，OSError（含权限失败）
        # 确定未创建 → LaunchNotStarted 撤销；已 spawn 后失败仍 pending
        (self.root / "lease-state").mkdir(parents=True, exist_ok=True)
        (self.root / "data" / "engine-instances").mkdir(parents=True,
                                                        exist_ok=True)
        os.chmod(self.root, 0o500)      # 根只读：新建 logs/ 必权限失败
        try:
            with self.assertRaises(StartFailed):
                self.mgr.start("e1", spec(self.port,
                                          device={"uuid": GPU_A}))
        finally:
            os.chmod(self.root, 0o700)
        self.assertEqual(self._spawned, [])
        self.assertIsNone(host_leases.lookup(self.lease_dir,
                                             f"gpu:{GPU_A}"))

    def test_occupancy_gate_case_insensitive_blocks(self):
        # 8188515400①（实机 nvidia-smi 实出小写 hex）：大写声明+同卡小写
        # 实占行 → 拒发射（unsafe 放行堵住；比较 casefold 双向免疫）
        upper = "GPU-12345678-ABCD-EF01-2345-6789ABCDEF01"
        mgr = self._make_mgr(occupancy_prober=lambda: [
            {"pid": 111111, "uuid": GPU_A}])
        with self.assertRaises(StartFailed):
            mgr.start("e1", spec(self.port, device={"uuid": upper}))
        self.assertEqual(self._spawned, [])

    def test_legacy_entry_case_insensitive_no_drift(self):
        # 8188515400①：legacy 同义大小写 entry 比对不误报 drift——旧
        # 混合形声明 entry vs 新 canonical 声明 spec = 一致
        upper = "GPU-12345678-ABCD-EF01-2345-6789ABCDEF01"
        s = spec(self.port, device={"uuid": upper})
        self.mgr.start("e1", s)
        entry = self.mgr.store.read()["engines"]["e1"]
        self.assertEqual(entry["device_declared"], {"uuid": upper})
        match = self.mgr._spec_match(
            "e1", spec(self.port, device={"uuid": GPU_A}), "owned")
        self.assertNotEqual(match, "drift")

    def test_declared_case_carrier_canonical(self):
        # ①canonical 全链：大写声明 → 键/normalized/carrier（env 载体）
        # 全 canonical 小写——禁止声明大写时 env 仍大写
        upper = "GPU-12345678-ABCD-EF01-2345-6789ABCDEF01"
        r = self.mgr.start("e1", spec(self.port, device={"uuid": upper}))
        self.assertEqual(r["status"], "started")
        entry = self.mgr.store.read()["engines"]["e1"]
        self.assertEqual(entry["device_key"], f"gpu:{GPU_A}")
        spawned_env = self._spawned[-1]["env"]
        self.assertEqual(spawned_env.get("CUDA_VISIBLE_DEVICES"), GPU_A)

    def test_onsite_mismatch_pending_reclaim_409(self):
        # 8188515400③：post-spawn 证据失败统一 pending_reclaim 409，
        # 原始异常类型保留在 __cause__；reserve 面 StartFailed 不变
        s = spec(self.port, device={"uuid": GPU_A})

        def prober():
            rows = [{"pid": s_["pid"], "uuid": GPU_A} for s_ in self._spawned]
            if rows:
                rows[-1]["uuid"] = GPU_C          # 现场漂移
            return rows

        mgr = self._make_mgr(occupancy_prober=prober)
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertIsInstance(cm.exception.__cause__,
                              LaunchEvidenceUnknown)
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["state"], "pending_verify")

    def test_holder_unreadable_pending_reclaim_409(self):
        # ③holder 不可读（post-spawn 证据面）同 409，不裸 RuntimeError
        mgr = self._make_mgr(stat_reader=lambda pid: None)
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", spec(self.port, device={"uuid": GPU_A}))
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertIsInstance(cm.exception.__cause__,
                              LaunchEvidenceUnknown)

    def test_binding_conflict_case_insensitive_same_card(self):
        # 8189978360②：用户 env 大写同卡 ≠ 绑定冲突（canonicalize 后
        # value 全小写）——冲突判定 _same_uuid 同源；异卡仍拒
        upper = "GPU-12345678-ABCD-EF01-2345-6789ABCDEF01"
        s = spec(self.port, device={"uuid": GPU_A},
                 launch={"argv": [sys.executable, STUB, str(self.port),
                                  "healthy"],
                         "env": {"CUDA_VISIBLE_DEVICES": upper}})
        r = self.mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        # 异卡仍拒（casefold 不是放行）
        port2 = fresh_port()
        s_bad = spec(port2, device={"uuid": GPU_A},
                     launch={"argv": [sys.executable, STUB, str(port2),
                                      "healthy"],
                             "env": {"CUDA_VISIBLE_DEVICES":
                                     "GPU-FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF"}})
        with self.assertRaises(StartFailed):
            self.mgr.start("e2", s_bad)

    def test_late_commit_not_promoted(self):
        # §3.2（8191181818/Mac 8191445106）：就绪通过但窗已尽——迟到 commit
        # 不晋升（恰到期 >= 拒），行转 pending_verify、entry 不发布
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=1)

        def _slow_probe(spec, *, budget=None):
            import time as _t
            _t.sleep(1.2)                        # 探测起点在窗内、返回已越窗
            return "healthy"

        mgr = self._make_mgr()
        with mock.patch.object(mgr, "probe_health", side_effect=_slow_probe):
            with self.assertRaises(EngineOpError) as cm:
                mgr.start("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        # 两脸皆拒晋升：slow probe 越窗 → 终检刷新窗尽 或 迟到 commit
        #（锁内 commit_validator 兜底）；共用「不晋升+留证」语义
        msg = str(cm.exception)
        self.assertTrue(("迟到" in msg) or ("窗尽" in msg), msg)
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["state"], "pending_verify")
        self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_early_exit_leaves_evidence_immediately(self):
        # §3.2：等待窗内进程提前退出立即留证（不空等 ready_timeout）
        import time as _t
        port2 = fresh_port()
        s = spec(port2, device={"uuid": GPU_A}, ready_timeout=10,
                 launch={"argv": [sys.executable, "-c",
                                  "import sys; sys.exit(3)"]})
        t0 = _t.monotonic()
        with self.assertRaises(EngineOpError) as cm:
            self.mgr.start("e1", s)
        elapsed = _t.monotonic() - t0
        self.assertLess(elapsed, 5)                  # 不等满 10s
        self.assertEqual(cm.exception.code, "pending_reclaim")
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["state"], "pending_verify")

    def test_port_takeover_barrier_precommit(self):
        # §3.2：ready 后同代终检——B 抢注端口 → 留证阻断（commit 前屏障）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=3)
        flag = {"ready": False}
        real_po = port_owner if False else None   # noqa — 真件经 mock 自动透传
        def _fake_po(port, _real=None):
            if flag["ready"]:
                return 999999                     # B 接管面（ready 后）
            try:
                from atlasfabric_gateway.engines import port_owner as _po
            except Exception:
                return None
            # 真件已被打补丁——classify 阶段端口本空闲，返回 None 语义
            return None
        class _FlagReady(_HealthyManager):
            def probe_health(self, spec, *, budget=None):
                flag["ready"] = True
                return "healthy"
        def prober():
            rows = []
            for s_ in self._spawned:
                try:
                    os.kill(s_["pid"], 0)
                except OSError:
                    continue
                rows.append({"pid": s_["pid"], "uuid": GPU_A})
            return rows

        mgr = _FlagReady(self.root, lease_state_dir=self.lease_dir,
                         occupancy_prober=prober, platform="linux",
                         stat_reader=lambda pid: 1700000000.0 + pid)
        with mock.patch("atlasfabric_gateway.engines.port_owner",
                        side_effect=_fake_po):
            with self.assertRaises(EngineOpError) as cm:
                mgr.start("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertIn("同代终检", str(cm.exception))
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["state"], "pending_verify")
        self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_onsite_deadline_window_no_count_truncation(self):
        # Mac 8194160325①：deadline 模式以共享单调窗为唯一上限——1.2s 出现
        # 的证据在 2s 窗内不因旧 5 次截断而 0.8s 误拒（受控单调时钟注入）
        class _StepClock:
            """每次调用 +0.05s（循环每轮 3 次采样）；deadline=2.0s。"""
            n = 0

            def __call__(self):
                _StepClock.n += 1
                return (_StepClock.n - 1) * 0.05

        calls = {"n": 0}

        def prober():
            calls["n"] += 1
            if calls["n"] < 5:               # t≈0.7s（第 5 采样）才出现
                return []
            return [{"pid": 4242, "uuid": GPU_A}]

        mgr = self._make_mgr(occupancy_prober=prober)
        mgr._monotonic = _StepClock()
        # 窗内出现（0.7s < 2.0s）→ 通过；旧 5 次截断会在此前误拒
        mgr._onsite_evidence_check(4242, GPU_A, deadline=2.0,
                                   sleep_fn=lambda s: None)
        # 合计超时负例：现场恒不出现 → 窗尽（采样次数 >5 证明不截断）
        calls2 = {"n": 0}

        def prober_empty():
            calls2["n"] += 1
            return []

        mgr2 = self._make_mgr(occupancy_prober=prober_empty)
        mgr2._monotonic = _StepClock()
        with self.assertRaises(LaunchEvidenceUnknown) as cm:
            mgr2._onsite_evidence_check(4242, GPU_A, deadline=2.0,
                                        sleep_fn=lambda s: None)
        self.assertIn("窗尽", str(cm.exception))
        self.assertGreater(calls2["n"], 5)          # 不受 5 次截断

    def test_process_terminal_recheck_resamples(self):
        # 整体层 8194631122①/Mac 8194160325②：提交前 ready 窗内终检重采样
        #——holder 双核一致+port 同一+同卡外部占用变化拒；观测丢失拒
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=3)
        external = {"on": False}

        def prober():
            rows = []
            for s_ in self._spawned:
                try:
                    os.kill(s_["pid"], 0)
                except OSError:
                    continue
                rows.append({"pid": s_["pid"], "uuid": GPU_A})
            if external["on"]:
                rows.append({"pid": 222222, "uuid": GPU_A})   # 同卡外部占用
            return rows

        mgr = self._make_mgr(occupancy_prober=prober)
        flag = {"ready": False}

        class _Ready(_HealthyManager):
            def probe_health(self, spec, *, budget=None):
                flag["ready"] = True
                external["on"] = True            # ready 后外部占用漂移
                return "healthy"

        mgr.__class__ = _Ready

        def _po(port):
            # port 真实监听时序竞态屏蔽：终检语义=「端口仍归本进程」
            if self._spawned:
                return self._spawned[-1]["pid"]
            return None

        with mock.patch("atlasfabric_gateway.engines.port_owner",
                        side_effect=_po):
            with self.assertRaises(EngineOpError) as cm:
                mgr.start("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertIn("外部占用", str(cm.exception))
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["state"], "pending_verify")
        # 观测丢失（None）同拒（unknown 不放行）
        external["on"] = False
        mgr2 = self._make_mgr(occupancy_prober=lambda: None)
        with self.assertRaises(EngineOpError):
            mgr2.start("e2", spec(fresh_port(), device={"uuid": GPU_A},
                                  ready_timeout=2))

    def test_health_failure_compensation_write_also_fails(self):
        # 安全扫描①（HIGH）：note 失败+补偿写也失败——两阶段发布下
        # 候选形（unknown+pending_reclaim）保留，无 healthy 残留恒成立
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=3)
        mgr = self._make_mgr()
        calls = {"n": 0}
        real_set = mgr.store.set_engine

        def flaky_set(eid, entry):
            calls["n"] += 1
            if calls["n"] == 1:
                return real_set(eid, entry)          # 首写=候选形成功
            raise OSError("store down again (synthetic)")  # 补偿写失败

        with mock.patch.object(mgr, "note_health",
                               side_effect=OSError("sink down")):
            with mock.patch.object(mgr.store, "set_engine",
                                   side_effect=flaky_set):
                with self.assertRaises(EngineOpError) as cm:
                    mgr.start("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        entry = mgr.store.read()["engines"].get("e1") or {}
        self.assertNotEqual(entry.get("health"), "healthy")   # 无残留
        self.assertEqual(entry.get("health"), "unknown")
        self.assertTrue(entry.get("pending_reclaim"))
        for s_ in self._spawned:
            try:
                os.kill(s_["pid"], 9)
            except OSError:
                pass

    def test_exit_check_error_no_log_tail(self):
        # 安全扫描②：确证退场错误不附引擎日志尾（结构化原因；
        # 原始诊断留授权面）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10,
                 launch={"argv": [sys.executable, "-c",
                                  "import sys; sys.exit(3)"]})
        with self.assertRaises(EngineOpError) as cm:
            self.mgr.start("e1", s)
        self.assertNotIn("日志尾", str(cm.exception))

    def test_start_note_failure_no_healthy_residue(self):
        # 整体层 8194631122②/Mac 8194160325④：note 失败 → entry/health
        # 一并 pending_reclaim——路由面无 healthy 残留（lease/对象保留）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=3)
        mgr = self._make_mgr()
        with mock.patch.object(mgr, "note_health",
                               side_effect=OSError("sink down (synthetic)")):
            with self.assertRaises(EngineOpError) as cm:
                mgr.start("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        entry = mgr.store.read()["engines"].get("e1") or {}
        self.assertNotEqual(entry.get("health"), "healthy")   # 无 healthy 残留
        self.assertTrue(entry.get("pending_reclaim"))         # 标志面
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["state"], "lease")               # lease/对象保留

    def test_bounded_callbacks_recompute_remaining(self):
        # Mac 8197805886③/整体层小注②：exit_check 回调耗尽预算后零下一
        # 探针——_wait_ready 检查/实参同一正值采样（不得负 budget）
        s = spec(self.port, device={"uuid": GPU_A})
        mgr = self._make_mgr()
        probes = []

        def prober(spec_, budget=None):
            probes.append(budget)
            return "unreachable"

        def hog_exit():
            time.sleep(0.08)             # 占满 0.06s 窗
            return False

        with mock.patch.object(mgr, "probe_health", side_effect=prober):
            with self.assertRaises(StartFailed):
                mgr._wait_ready("e1", s,
                                deadline=mgr._monotonic() + 0.06,
                                exit_check=hog_exit)
        self.assertTrue(all((b or 0) > 0 for b in probes),
                        f"负预算探测: {probes}")

    def test_onsite_exit_hog_no_probe_after(self):
        # Mac 8197805886③：onsite exit_check 占满窗后不得沿用旧 remaining
        # 发占用探测（回调后重算、<=0 即拒）
        mgr = self._make_mgr()
        occ_calls = []

        def spy(timeout_s=5.0):
            occ_calls.append(timeout_s)
            return None

        def hog_exit():
            time.sleep(0.08)
            return False

        with mock.patch.object(mgr, "_probe_occupancy", side_effect=spy):
            with self.assertRaises(LaunchEvidenceUnknown):
                mgr._onsite_evidence_check(
                    os.getpid(), GPU_A, deadline=mgr._monotonic() + 0.06,
                    exit_check=hog_exit)
        self.assertEqual(occ_calls, [],
                         f"回调耗尽预算后仍发占用探测: {occ_calls}")

    def test_admission_true_after_real_publish(self):
        # Mac 2653ac5 点核+整体层值域票：真实发布成功路径（不 mock probe
        # 健康词）——entry.health=="healthy"+admission_ready=True+
        # request_begin 准入+probe_once 记 healthy+pool 可入
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        r = self.mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        entry = self.mgr.store.read()["engines"]["e1"]
        self.assertEqual(entry.get("health"), "healthy")   # 真实健康词
        self.assertNotIn("pending_reclaim", entry)
        self.assertTrue(self.mgr.admission_ready("e1"))
        self.assertIsNotNone(self.mgr.request_begin("e1"))
        mon = engines.EngineHealthMonitor(
            self.mgr, prober=lambda eid, spec_, budget: "healthy")
        self.assertEqual(mon.probe_once({"e1": s}).get("e1"), "healthy")
        from atlasfabric_gateway.pools import build_runtime_view
        view = build_runtime_view(self.root, engine_states={
            "e1": {"ownership": "owned", "sleeping": False,
                   "switching": False, "removing": False,
                   "health": self.mgr.cached_health("e1", s)}},
            engines={"e1": s})
        self.assertIn("stub-model", view.active_services)   # pool 可入

    def test_request_begin_full_gate_unified(self):
        # Mac 同源票：request_begin 走完整 admission_ready（非仅查
        # pending/unknown）——健康词域内非 healthy（starting）同拒
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        entry = self.mgr.store.read()["engines"]["e1"]
        self.mgr.store.set_engine("e1", {**entry, "health": "starting"})
        self.assertIsNone(self.mgr.request_begin("e1"))   # 同源拒绝
        # 账本行转 pending_verify（state!=lease）同拒
        self.mgr.store.set_engine("e1", entry)
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        leases = host_leases._load_leases(self.lease_dir)
        leases[f"gpu:{GPU_A}"] = {**row, "state": "pending_verify"}
        host_leases._save_leases(self.lease_dir, leases)
        self.assertIsNone(self.mgr.request_begin("e1"))

    def test_admission_identity_evidence_gate(self):
        # 安全扫描②加强：准入门核账本行同代身份证据——root/instance_id
        # 不符（跨根/接管）fail-closed
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        self.assertTrue(self.mgr.admission_ready("e1"))
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        leases = host_leases._load_leases(self.lease_dir)
        for field, bad in (("root", "/elsewhere"), ("instance_id", "inst-OTHER"),
                           ("generation", row["generation"] + 1)):
            leases[f"gpu:{GPU_A}"] = {**row, field: bad}
            host_leases._save_leases(self.lease_dir, leases)
            self.assertFalse(self.mgr.admission_ready("e1"),
                             f"{field} 不符应拒")
            leases[f"gpu:{GPU_A}"] = row
            host_leases._save_leases(self.lease_dir, leases)
        self.assertTrue(self.mgr.admission_ready("e1"))   # 恢复后准入

    def test_pending_reclaim_entry_not_admitted(self):
        # F4 钉①：候选/待回收形 entry 数据面 fail-closed 不吸流
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=3)
        mgr = self._make_mgr()
        with mock.patch.object(mgr, "note_health",
                               side_effect=OSError("sink down")):
            with self.assertRaises(EngineOpError):
                mgr.start("e1", s)
        self.assertIsNone(mgr.request_begin("e1"))       # 不吸流

    def test_prespawn_non_oserror_revokes(self):
        # 追加票①：pre-spawn 确定未创建阶段非 OSError（argv TypeError 等）
        # → LaunchNotStarted 撤销（StartFailed 族），不泛化 post-spawn
        s = spec(self.port, device={"uuid": GPU_A})
        with mock.patch("atlasfabric_gateway.engines.resolve_launch_argv",
                        side_effect=TypeError("bad params (synthetic)")):
            with self.assertRaises(StartFailed):
                self.mgr.start("e1", s)
        self.assertEqual(self._spawned, [])
        self.assertIsNone(host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}"))

    def test_pending_row_persists_holder(self):
        # 追加票②：holder 算出即存 ctx——证据失败转 pending_verify 时行内
        # 持久化有效 holder 白名单（凭账可核）
        s = spec(self.port, device={"uuid": GPU_A})

        def prober():
            rows = [{"pid": s_["pid"], "uuid": GPU_C} for s_ in self._spawned]
            return rows                                   # 现场漂移→留证

        mgr = self._make_mgr(occupancy_prober=prober)
        with self.assertRaises(EngineOpError):
            mgr.start("e1", s)
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["state"], "pending_verify")
        self.assertIsInstance(row.get("holder"), dict)    # holder 已持久化
        self.assertIn("pid", row["holder"])

    def test_commit_save_oserror_classified(self):
        # 追加票③/B：commit 写账 OSError=post-spawn 写账失败——尽力 pending
        # 留 holder+原链 → CommitConflict → pending_reclaim 409
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=3)
        mgr = self._make_mgr()
        orig = host_leases._save_leases
        n = {"n": 0}

        def flaky(state_dir, leases):
            n["n"] += 1
            if n["n"] == 2:
                raise OSError("disk full at commit")
            return orig(state_dir, leases)

        with mock.patch("atlasfabric_gateway.host_leases._save_leases",
                        side_effect=flaky):
            with self.assertRaises(EngineOpError) as cm:
                mgr.start("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertIsInstance(cm.exception.__cause__,
                              launch_txn.CommitConflict)

    def test_ownership_busy_classified(self):
        # 补充票②B：acquire_decision_lock 超时 OwnershipBusy 非
        # LeaseConflict——同族分流（尽力 pending+CommitConflict→409）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=3)
        mgr = self._make_mgr()
        from atlasfabric_gateway.host_leases import OwnershipBusy
        orig = host_leases.acquire_decision_lock
        n = {"n": 0}

        def flaky(state_dir):
            n["n"] += 1
            if n["n"] == 2:              # reserve 放行，commit 段锁忙
                raise OwnershipBusy("锁忙 10s (synthetic)")
            return orig(state_dir)

        with mock.patch("atlasfabric_gateway.host_leases.acquire_decision_lock",
                        side_effect=flaky):
            with self.assertRaises(EngineOpError) as cm:
                mgr.start("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")

    def test_commit_gate_lockin_resample_barrier(self):
        # 补充票②A：锁内有界单样本终检重核——锁等待窗内同卡外部占用出现
        # → 不晋升（屏障负例；holder/端口同族）。翻转点=commit 入口（重取
        # 锁后、gate 单样本前）——锁外 onsite 终检全程干净，仅锁内见
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=3)
        ext = {"on": False}

        def prober():
            rows = []
            for s_ in self._spawned:
                try:
                    os.kill(s_["pid"], 0)
                except OSError:
                    continue
                rows.append({"pid": s_["pid"], "uuid": GPU_A})
            if ext["on"]:                # 仅锁内 gate 单样本见（commit 后）
                rows.append({"pid": 222222, "uuid": GPU_A})
            return rows

        mgr = self._make_mgr(occupancy_prober=prober)
        orig_commit = host_leases.commit

        def flipping_commit(*a, **kw):
            ext["on"] = True             # 锁等待窗内外部占用出现
            return orig_commit(*a, **kw)

        with mock.patch("atlasfabric_gateway.host_leases.commit",
                        side_effect=flipping_commit):
            with self.assertRaises(EngineOpError) as cm:
                mgr.start("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["state"], "pending_verify")   # 不晋升
        self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_admission_gate_blocked_everywhere(self):
        # Mac 同头票 8195660402①：reserved/候选形受管对象——直路由就绪门、
        # 采集拍、runtime view 三面统一不开门（不只 request_begin 一面）；
        # 断言真实就绪/池路由面，不只 entry 字段
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=3)
        mgr = self._make_mgr()
        with mock.patch.object(mgr, "note_health",
                               side_effect=OSError("sink down")):
            with self.assertRaises(EngineOpError):
                mgr.start("e1", s)               # 候选形留在 entry
        # ① 直路由/池统一准入口径：未完整发布 → False
        self.assertFalse(mgr.admission_ready("e1"))
        # ② 采集拍：probe_once 探到健康也不得记 healthy（采集拍不开门）
        mon = engines.EngineHealthMonitor(
            mgr, prober=lambda eid, spec_, budget: "healthy")
        noted = mon.probe_once({"e1": s})
        self.assertEqual(noted.get("e1"), "unhealthy")
        # ③ 快照面（build_runtime_view 数据源）：非 healthy → 不吸池
        self.assertNotEqual(mgr.cached_health("e1", s), "healthy")
        from atlasfabric_gateway.pools import build_runtime_view
        view = build_runtime_view(self.root, engine_states={
            "e1": {"ownership": "owned", "sleeping": False,
                   "switching": False, "removing": False,
                   "health": mgr.cached_health("e1", s)}},
            engines={"e1": s})
        self.assertNotIn("stub-model", view.active_services)

    def test_wait_ready_no_probe_past_deadline(self):
        # Mac 同头票 8195660402②：probe 前窗尽立即退出——负预算探测不发
        #（exit_check 慢查询拖过 deadline 不得继续 probe_health）
        s = spec(self.port, device={"uuid": GPU_A})
        calls = []

        def prober(spec_, budget=None):
            calls.append(budget)
            return "unreachable"

        def slow_exit():
            time.sleep(0.05)             # 首轮即拖越 0.04s 窗——负预算探测
            return False

        mgr = self._make_mgr()
        with mock.patch.object(mgr, "probe_health", side_effect=prober):
            with self.assertRaises(StartFailed):
                mgr._wait_ready("e1", s,
                                deadline=self.mgr._monotonic() + 0.04,
                                exit_check=slow_exit)
        self.assertTrue(all((b or 0) > 0 for b in calls),
                        f"负预算探测发出: {calls}")

    def test_r4cb_stop_full_transaction_completes(self):
        # R4c-b §3：受管 stop verifier 全序——信号→退场→资源→identity→
        # 收据→账面→物理删最后；实例记录/device 声明保留；新代可 start
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        r = self.mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        inst_path = self.root / "data" / "engine-instances" / "e1.json"
        self.assertTrue(inst_path.exists())
        row_before = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row_before["state"], "lease")
        r = self.mgr.stop("e1", s)
        self.assertEqual(r["status"], "stopped")
        self.assertIsNone(self.mgr.store.read()["engines"].get("e1"))
        self.assertIsNone(host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}"))
        self.assertTrue(inst_path.exists())               # 实例记录保留
        # 声明保留（stop 不删 spec——重新 start 成功=新代可再部署）
        r = self.mgr.start("e1", spec(self.port, device={"uuid": GPU_A},
                                      ready_timeout=10))
        self.assertEqual(r["status"], "started")

    def test_r4cb_stop_resource_not_released_keeps_blocked(self):
        # R4c-b：退场但资源未释放（端口仍被占）→ 409 保留阻断（标记+
        # 收据 sent 在=恢复面），零删行
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        with mock.patch.object(self.mgr, "occupancy_prober",
                               lambda: [{"pid": 999999, "uuid": GPU_A}]):
            with self.assertRaises(EngineOpError) as cm:
                self.mgr.stop("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["state"], "lease")           # 零删
        self.assertEqual(row["reclaiming"]["generation"],
                         row["generation"])
        receipt = (self.root / "data" / "engine-instances" / "receipts"
                   / "e1.reclaim.json")
        self.assertTrue(receipt.exists())

    def test_r4cb_stop_signal_never_repeated_across_reentry(self):
        # R4c-b §3.1：信号仅首次——崩溃/重入恢复不重发不补发
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        kills = {"n": 0}
        orig_kill = self.mgr._kill_process_group

        def counting_kill(pid, grace=3):
            kills["n"] += 1
            return orig_kill(pid, grace=grace)

        with mock.patch.object(self.mgr, "_kill_process_group",
                               side_effect=counting_kill):
            # 第一次 stop：信号发+退场核+完成（真 stub 退场链）
            r = self.mgr.stop("e1", s)
            self.assertEqual(r["status"], "stopped")
            self.assertEqual(kills["n"], 1)
            # 重入（行已删→旧路径 already_stopped——信号零重复）
            r = self.mgr.stop("e1", s)
            self.assertEqual(r["status"], "already_stopped")
            self.assertEqual(kills["n"], 1)               # 零重复

    def test_r4cb_stop_identity_drift_refused_zero_write(self):
        # R4c-b §3.3：同 instance 漂移（记录 generation≠行 generation）
        # → 409 零写零信号（防误回收新代）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        # 篡改实例记录 generation（模拟漂移）
        import json as _json
        inst_path = self.root / "data" / "engine-instances" / "e1.json"
        rec = _json.loads(inst_path.read_text(encoding="utf-8"))
        rec["generation"] = rec["generation"] + 5
        inst_path.write_text(_json.dumps(rec), encoding="utf-8")
        kills = {"n": 0}
        with mock.patch.object(self.mgr, "_kill_process_group",
                               side_effect=lambda pid, grace=3:
                               kills.__setitem__("n", kills["n"] + 1)):
            with self.assertRaises(EngineOpError) as cm:
                self.mgr.stop("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertEqual(kills["n"], 0)                   # 零信号
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["state"], "lease")           # 原账不变

    def test_stop_managed_full_reclaim_keeps_record_and_decl(self):
        # RED 迁移（R4c-b）：受管 stop=事务全序完成（旧「阻断保留租约」
        # 语义被 verifier 完成面取代）——实例记录/声明保留、租约解除
        s = spec(self.port, device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"},
                 ready_timeout=10)
        self.mgr.start("e1", s)
        r = self.mgr.stop("e1", s)
        self.assertEqual(r["status"], "stopped")
        self.assertTrue((self.root / "data" / "engine-instances"
                         / "e1.json").exists())           # 实例记录保留
        self.assertIsNone(host_leases.lookup(
            self.lease_dir, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01"))
        r = self.mgr.start("e1", spec(self.port,
                                      device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"},
                                      ready_timeout=10))
        self.assertEqual(r["status"], "started")          # 声明保留可重部署

    def test_r4cb_reconcile_managed_exited_reclaims(self):
        # R4c-b §3：reconcile 命中受管已退对象——verifier 收口 defer 解除
        #（无信号——已退；资源+identity 全量核）→ 租约删+entry 摘+记录保留
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        entry = self.mgr.store.read()["engines"]["e1"]
        os.kill(entry["pid"], signal.SIGKILL)             # 对象已退
        for _ in range(50):
            try:
                os.waitpid(entry["pid"], os.WNOHANG)      # reap zombie
            except ChildProcessError:
                break
            if not pid_alive(entry["pid"]):
                break
            time.sleep(0.02)
        acts = self.mgr.reconcile({"e1": s})["actions"]
        self.assertTrue(any("reclaimed" in a for a in acts), acts)
        self.assertIsNone(host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}"))
        self.assertIsNone(self.mgr.store.read()["engines"].get("e1"))
        self.assertTrue((self.root / "data" / "engine-instances"
                         / "e1.json").exists())           # 记录保留

    def test_r4cb_reconcile_recovers_interrupted_reclaim(self):
        # R4c-b §3.1 恢复面：stop 中断（信号已发+资源未释放 409）后
        # reconcile 重核四件——不重发信号，完成收据→账面→删行
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        entry = self.mgr.store.read()["engines"]["e1"]
        kills = {"n": 0}
        orig_kill = self.mgr._kill_process_group

        def counting_kill(pid, grace=3):
            kills["n"] += 1
            return orig_kill(pid, grace=grace)

        with mock.patch.object(self.mgr, "occupancy_prober",
                               lambda: [{"pid": 999999, "uuid": GPU_A}]):
            with mock.patch.object(self.mgr, "_kill_process_group",
                                   side_effect=counting_kill):
                with self.assertRaises(EngineOpError):
                    self.mgr.stop("e1", s)                # 中断：资源未释放
        self.assertEqual(kills["n"], 1)                   # 信号已发一次
        for _ in range(50):
            if not pid_alive(entry["pid"]):
                break
            time.sleep(0.02)
        for _ in range(50):
            try:
                os.waitpid(entry["pid"], os.WNOHANG)      # reap zombie
            except ChildProcessError:
                break
            time.sleep(0.02)
        acts = self.mgr.reconcile({"e1": s})["actions"]   # 恢复面
        self.assertTrue(any("reclaimed" in a for a in acts), acts)
        self.assertEqual(kills["n"], 1)                   # 信号零重复
        self.assertIsNone(host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}"))

    def test_r4cb_admission_rejects_reclaiming_row(self):
        # 安全扫描③：reclaiming 标记行 fail-closed 不吸流（admission/
        # request_begin 同源）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        self.assertTrue(self.mgr.admission_ready("e1"))
        host_leases.mark_reclaiming(
            self.mgr.lease_state_dir, resource_key=f"gpu:{GPU_A}",
            root=str(self.root),
            instance_id=self.mgr.store.read()["engines"]["e1"]["instance_id"],
            generation=self.mgr.store.read()["engines"]["e1"]["generation"],
            actor="stop", clock=self.mgr._clock)
        self.assertFalse(self.mgr.admission_ready("e1"))
        self.assertIsNone(self.mgr.request_begin("e1"))

    def test_r4cb_stop_holder_mismatch_zero_signal(self):
        # 安全扫描①：entry.pid 与行内 holder.pid 不符——不信号零写
        #（防 PID 复用后误杀无关进程组）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        entry = self.mgr.store.read()["engines"]["e1"]
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        if isinstance(row.get("holder"), dict) and \
                row["holder"].get("pid") != entry["pid"]:
            pass  # 行内 holder 与 entry 天然一致（同事务写）——构造差异：
        leases = host_leases._load_leases(self.lease_dir)
        leases[f"gpu:{GPU_A}"]["holder"] = {"pid": entry["pid"] + 1,
                                            "start_time": 1.0}
        host_leases._save_leases(self.lease_dir, leases)
        kills = {"n": 0}
        with mock.patch.object(self.mgr, "_kill_process_group",
                               side_effect=lambda pid, grace=3:
                               kills.__setitem__("n", kills["n"] + 1)):
            with self.assertRaises(EngineOpError) as cm:
                self.mgr.stop("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertEqual(kills["n"], 0)                   # 零信号

    def test_r4cb_stop_other_gpu_busy_not_blocking(self):
        # 安全扫描⑥：资源核按声明卡过滤——他卡 compute 行不阻断本卡回收
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        other = "GPU-beef0000-0000-0000-0000-00000000beef"
        with mock.patch.object(self.mgr, "occupancy_prober",
                               lambda: [{"pid": 888888, "uuid": other}]):
            r = self.mgr.stop("e1", s)
        self.assertEqual(r["status"], "stopped")

    def test_r4cb_stop_corrupt_receipt_zero_signal(self):
        # 扫描①（8205808144）：收据损坏≠missing——零写零信号（不重写 sent）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        rp = self.root / "data" / "engine-instances" / "receipts" \
            / "e1.reclaim.json"
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text("{corrupt", encoding="utf-8")
        kills = {"n": 0}
        with mock.patch.object(self.mgr, "_kill_process_group",
                               side_effect=lambda pid, grace=3:
                               kills.__setitem__("n", kills["n"] + 1)):
            with self.assertRaises(EngineOpError) as cm:
                self.mgr.stop("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertEqual(kills["n"], 0)                   # 零信号

    def test_r4cb_stop_double_root_single_signal(self):
        # 整体层 8205700450①A：双 root 同代并发——claim 唯一领取，
        # 非 owner 只恢复核不发信号（signal_count=1）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        # root1 mark+claim+sent（模拟已领取——返修③轮起 claim+sent 为同一
        # 锁内原子事务，裸 claim 非生产形态）——root2 stop 须 409 不信号
        entry = self.mgr.store.read()["engines"]["e1"]
        host_leases.mark_reclaiming(
            self.mgr.lease_state_dir, resource_key=f"gpu:{GPU_A}",
            root=str(self.root), instance_id=entry["instance_id"],
            generation=entry["generation"], actor="root1",
            clock=self.mgr._clock)
        host_leases.claim_and_persist(
            self.mgr.lease_state_dir, resource_key=f"gpu:{GPU_A}",
            owner="root1-token", root=str(self.root),
            instance_id=entry["instance_id"],
            generation=entry["generation"],
            receipt={"instance_id": entry["instance_id"],
                     "generation": entry["generation"],
                     "action": "stop", "attempt": "sent",
                     "actor": "root1", "resource_key": f"gpu:{GPU_A}"},
            clock=self.mgr._clock)
        kills = {"n": 0}
        with mock.patch.object(self.mgr, "_kill_process_group",
                               side_effect=lambda pid, grace=3:
                               kills.__setitem__("n", kills["n"] + 1)):
            with self.assertRaises(EngineOpError) as cm:
                self.mgr.stop("e1", s)                    # root2 面
        self.assertEqual(cm.exception.code, "pending_reclaim")
        # 返修③轮：root1 领取+sent 原子在案 → root2 走 sent 恢复核
        #（不重发不补发）；两形均零信号零收口
        self.assertIn("不重发", str(cm.exception))
        self.assertEqual(kills["n"], 0)                   # 零信号

    def test_r4cb_stop_release_failure_recoverable(self):
        # 整体层 8205700450②+⑤轮：完成事务注入失败——行保留（sent 在）
        # →重入 stop 按持久收据 resource_key 定位恢复完成（不误报
        # already_stopped）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        entry = self.mgr.store.read()["engines"]["e1"]
        with mock.patch.object(
                reclaim_txn, "reclaim_completion",
                side_effect=lambda *a, **kw: {"released": False,
                                              "stage": "injected"}):
            with self.assertRaises(EngineOpError) as cm:
                self.mgr.stop("e1", s)                    # 完成事务注入失败
        self.assertEqual(cm.exception.code, "pending_reclaim")
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertIsNotNone(row)
        self.assertEqual(row["reclaim_receipt"]["attempt"], "sent")
        self.assertIsNotNone(self.mgr.store.read()["engines"].get("e1"))
        # 重入→恢复完成
        r = self.mgr.stop("e1", s)
        self.assertEqual(r["status"], "stopped")
        self.assertIsNone(host_leases.lookup(self.lease_dir,
                                             f"gpu:{GPU_A}"))

    def test_r4cb_orphan_record_three_buckets(self):
        # R4c-b §5 三桶：记录在+无 lease+无 entry——a) confirmed 收据=
        # 合法终态；c) 无收据=orphan_record 可见；不自动 orphan
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        self.mgr.stop("e1", s)                            # 完成态（a 桶）
        self.mgr.store.set_engine("e1", None)
        acts = self.mgr.reconcile({"e1": s})["actions"]
        self.assertTrue(any("completed_record" in a for a in acts), acts)
        # c 桶：无收据（新记录无收据文件）——fresh 记录
        self.mgr._write_reclaim_receipt("e2", {"attempt": "sent",
                                               "instance_id": "x",
                                               "generation": 1}) if False else None
        import json as _json
        inst2 = self.root / "data" / "engine-instances" / "e3.json"
        inst2.write_text(_json.dumps({"instance_id": "i3", "generation": 1,
                                      "config_fingerprint": "0123456789abcdef",
                                      "created_at": 1.0, "updated_at": 2.0}),
                         encoding="utf-8")
        acts = self.mgr.reconcile({"e3": s})["actions"]
        self.assertTrue(any("orphan_record" in a for a in acts), acts)

    # ---- R4c-b 返修③轮（整体层 8207054716 六组）----

    def test_r4cb_guard_failure_after_sent_retracts_to_not_sent(self):
        # ③1B：最终 holder 拒止（alive→exited）确定未发信号——须撤 sent 为
        # not_sent 并释放 claim，不得留下 sent；再次 stop 亦零信号零 sent
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        kills = {"n": 0}
        verdicts = {"n": 0}
        real_hv = engines.device_contract.holder_verdict

        def seq_verdict(pid, start_time, stat_reader=None, **kw):
            verdicts["n"] += 1
            if verdicts["n"] == 1:
                return "alive"                     # 信号前双核（pre）
            return "exited"                        # 临界区前双核（final）

        with mock.patch.object(engines.device_contract, "holder_verdict",
                               side_effect=seq_verdict), \
             mock.patch.object(self.mgr, "_kill_process_group",
                               side_effect=lambda pid, grace=3:
                               kills.__setitem__("n", kills["n"] + 1)):
            with self.assertRaises(EngineOpError) as cm:
                self.mgr.stop("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertEqual(kills["n"], 0)                   # 零信号
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        receipt = row.get("reclaim_receipt") or {}
        self.assertNotEqual(receipt.get("attempt"), "sent")
        self.assertEqual(receipt.get("attempt"), "not_sent")
        self.assertNotIn("signal_owner", row.get("reclaiming") or {})
        # 再次 stop（仍 holder 非 alive）→ 409，行内保持 not_sent（无 sent 残留）
        with mock.patch.object(engines.device_contract, "holder_verdict",
                               side_effect=lambda *a, **kw: "exited"), \
             mock.patch.object(self.mgr, "_kill_process_group",
                               side_effect=lambda pid, grace=3:
                               kills.__setitem__("n", kills["n"] + 1)):
            with self.assertRaises(EngineOpError):
                self.mgr.stop("e1", s)
        self.assertEqual(kills["n"], 0)
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual((row.get("reclaim_receipt") or {}).get("attempt"),
                         "not_sent")

    def test_r4cb_finish_file_copy_failure_keeps_entry(self):
        # ③2+⑤轮：账面阶段（副本→标记→entry 摘除）写失败=保留阻断——
        # 行内 confirmed 收据在（恢复定位），租约不删、entry 不摘
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        entry = self.mgr.store.read()["engines"]["e1"]

        def boom(engine_id, receipt):
            raise OSError("injected copy failure")

        with mock.patch.object(self.mgr, "_write_reclaim_receipt",
                               side_effect=boom):
            with self.assertRaises(EngineOpError) as cm:
                self.mgr.stop("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        # entry 保留 + 行内 confirmed（收据持久先于账面阶段）
        self.assertIsNotNone(self.mgr.store.read()["engines"].get("e1"))
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["reclaim_receipt"]["attempt"], "confirmed_exit")
        for _ in range(50):
            if not pid_alive(entry["pid"]):
                break
            time.sleep(0.02)
        for _ in range(50):
            try:
                os.waitpid(entry["pid"], os.WNOHANG)
            except ChildProcessError:
                break
            time.sleep(0.02)
        # 重入：无 entry 摘除、文件副本失败过（无文件收据）——凭行内
        # confirmed 收据+实例记录 resource_key 完成收口
        r = self.mgr.stop("e1", s)
        self.assertEqual(r["status"], "stopped")
        self.assertIsNone(host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}"))

    def test_r4cb_record_carries_resource_key_from_reserve(self):
        # ③2：实例记录自 reserve 起携带 resource_key（恢复定位不依赖
        # best-effort 文件收据）；换代后随新声明更新
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        import json as _json
        inst_path = self.root / "data" / "engine-instances" / "e1.json"
        rec = _json.loads(inst_path.read_text(encoding="utf-8"))
        self.assertEqual(rec.get("resource_key"), f"gpu:{GPU_A}")
        self.mgr.stop("e1", s)
        r = self.mgr.start("e1", spec(self.port, device={"uuid": GPU_A},
                                      ready_timeout=10))
        self.assertEqual(r["status"], "started")
        rec = _json.loads(inst_path.read_text(encoding="utf-8"))
        self.assertEqual(rec.get("resource_key"), f"gpu:{GPU_A}")
        self.assertEqual(rec["generation"], 2)

    def test_r4cb_postspawn_no_entry_no_receipt_reconcile_recovers(self):
        # ③2（原 post-spawn 面）：同代 pending_verify 行+实例记录、无 entry
        # 无收据——reconcile 凭记录 resource_key 定位恢复，不归 orphan
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        entry = self.mgr.store.read()["engines"]["e1"]
        os.kill(entry["pid"], signal.SIGKILL)
        for _ in range(50):
            try:
                os.waitpid(entry["pid"], os.WNOHANG)
            except ChildProcessError:
                break
            if not pid_alive(entry["pid"]):
                break
            time.sleep(0.02)
        # 模拟 post-spawn 未发布面：entry 摘除+行转 pending_verify
        self.mgr.store.set_engine("e1", None)
        leases = host_leases._load_leases(self.lease_dir)
        leases[f"gpu:{GPU_A}"]["state"] = "pending_verify"
        host_leases._save_leases(self.lease_dir, leases)
        rp = (self.root / "data" / "engine-instances" / "receipts"
              / "e1.reclaim.json")
        if rp.exists():
            rp.unlink()
        acts = self.mgr.reconcile({"e1": s})["actions"]
        self.assertTrue(any("reclaimed" in a for a in acts), acts)
        self.assertIsNone(host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}"))

    def test_r4cb_reconcile_stale_row_identity_precheck_no_probe(self):
        # ③小项：定位后尽早核 row identity——记录与行异身份时先 defer，
        # 不对错误对象做现场探针（prober 零调用）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        import json as _json
        rec_dir = self.root / "data" / "engine-instances"
        rec_dir.mkdir(parents=True, exist_ok=True)
        (rec_dir / "e9.json").write_text(_json.dumps(
            {"instance_id": "inst-rec", "generation": 2,
             "config_fingerprint": "0123456789abcdef",
             "resource_key": f"gpu:{GPU_A}",
             "created_at": 1.0, "updated_at": 2.0}), encoding="utf-8")
        # 行在声明键上但身份异代（他代接管形）
        host_leases.reserve(self.lease_dir, root=str(self.root),
                            resource_key=f"gpu:{GPU_A}", instance_id="inst-row",
                            port=self.port, generation=5,
                            clock=lambda: 1000.0)
        host_leases.commit(self.lease_dir, root=str(self.root),
                           resource_key=f"gpu:{GPU_A}",
                           instance_id="inst-row", generation=5,
                           holder={"pid": 424242, "start_time": 1.0},
                           clock=lambda: 1000.0)
        prober = mock.MagicMock(return_value=[])
        mgr = self._make_mgr(occupancy_prober=prober)
        acts = mgr.reconcile({"e9": s})["actions"]
        self.assertTrue(any("managed_deferred" in a for a in acts), acts)
        self.assertEqual(prober.call_count, 0,
                         "异身份行不得进入现场探针")

    def test_r4cb_reconcile_corrupt_receipt_deferred_receipt_unusable(self):
        # ③6：文件收据损坏/有效 JSON 非 dict=收据不可读（证据不足 defer
        # 保留现场），不得当无收据误归 orphan 误导人工处置
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        rp = self.root / "data" / "engine-instances" / "receipts" \
            / "e9.reclaim.json"
        rp.parent.mkdir(parents=True, exist_ok=True)
        import json as _json
        rec_dir = self.root / "data" / "engine-instances"
        (rec_dir / "e9.json").write_text(_json.dumps(
            {"instance_id": "inst-e9", "generation": 1,
             "config_fingerprint": "0123456789abcdef",
             "created_at": 1.0, "updated_at": 2.0}), encoding="utf-8")
        for payload in ("{corrupt", "[1, 2]"):
            rp.write_text(payload, encoding="utf-8")
            acts = self.mgr.reconcile({"e9": s})["actions"]
            self.assertTrue(
                any("receipt_unusable" in a and "managed_deferred" in a
                    for a in acts), (payload, acts))
            self.assertFalse(any("orphan_record" in a for a in acts),
                             (payload, acts))

    # ---- R4c-b 返修④轮（整体层 8209308884 三组 + F4 追加）----

    def test_r4cb_reconcile_confirmed_row_completes_without_reclaim(self):
        # ⑤轮：账面阶段失败→行内 confirmed 恢复定位——reconcile 纯收口
        #（不重领信号：claim_and_persist 不得被调用；owner 链保持原样）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        entry = self.mgr.store.read()["engines"]["e1"]
        with mock.patch.object(self.mgr, "_write_reclaim_receipt",
                               side_effect=OSError("injected")):
            with self.assertRaises(EngineOpError):
                self.mgr.stop("e1", s)                # 账面副本失败→阻断
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        orig_owner = row["reclaim_receipt"]["signal_owner"]
        self.assertEqual(row["reclaim_receipt"]["attempt"], "confirmed_exit")

        def forbidden(*a, **kw):
            raise AssertionError("confirmed 行恢复不得重领信号"
                                 "（claim_and_persist 被调用）")

        for _ in range(50):
            if not pid_alive(entry["pid"]):
                break
            time.sleep(0.02)
        for _ in range(50):
            try:
                os.waitpid(entry["pid"], os.WNOHANG)
            except ChildProcessError:
                break
            time.sleep(0.02)
        with mock.patch.object(host_leases, "claim_and_persist",
                               side_effect=forbidden):
            acts = self.mgr.reconcile({"e1": s})["actions"]
        self.assertTrue(any("reclaimed" in a for a in acts), acts)
        self.assertIsNone(host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}"))
        # 文件收据副本保持原 owner 链（未换 owner 重写）
        import json as _json
        fr = _json.loads((self.root / "data" / "engine-instances" / "receipts"
                          / "e1.reclaim.json").read_text(encoding="utf-8"))
        self.assertEqual(fr.get("signal_owner"), orig_owner)

    def test_r4cb_spec_fingerprint_drift_zero_signal(self):
        # ⑥安全复核：本次声明规范化指纹恒重算——同端口漂移声明（env 变更）
        # 与记录/entry 不一致→零信号零写（陈旧 entry 存量不得替代现声明）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        kills = {"n": 0}
        drifted = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        drifted = {**drifted, "launch": {**drifted["launch"],
                                         "env": {"AF_DRIFT": "1"}}}
        with mock.patch.object(self.mgr, "_kill_process_group",
                               side_effect=lambda pid, grace=3:
                               kills.__setitem__("n", kills["n"] + 1)):
            with self.assertRaises(EngineOpError) as cm:
                self.mgr.stop("e1", drifted)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertEqual(kills["n"], 0)               # 零信号
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["state"], "lease")       # 零写（无标记）
        self.assertNotIn("reclaiming", row)


    def test_r4cb_cold_start_row_present_not_already_stopped(self):
        # ⑥（8211658691①）：最终删行落盘失败→冷启动（重建 EngineManager）
        # stop 见同代行=恢复优先，不得凭 reclaim_completed 报
        # already_stopped；恢复完成租约解除
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        entry = self.mgr.store.read()["engines"]["e1"]
        real_save = host_leases._save_leases
        rkey = f"gpu:{GPU_A}"

        def fail_delete_save(state_dir, leases):
            if rkey not in leases:
                raise OSError("injected delete failure")
            return real_save(state_dir, leases)

        with mock.patch.object(host_leases, "_save_leases",
                               side_effect=fail_delete_save):
            with self.assertRaises(EngineOpError):
                self.mgr.stop("e1", s)
        # 磁盘态：entry 已摘+标记在+同代 lease 仍在
        self.assertIsNone(self.mgr.store.read()["engines"].get("e1"))
        self.assertIsNotNone(host_leases.lookup(self.lease_dir, rkey))
        for _ in range(50):
            if not pid_alive(entry["pid"]):
                break
            time.sleep(0.02)
        for _ in range(50):
            try:
                os.waitpid(entry["pid"], os.WNOHANG)
            except ChildProcessError:
                break
            time.sleep(0.02)
        # 冷启动：重建 manager——同代行在→恢复（非 already_stopped）
        mgr2 = self._make_mgr()
        r = mgr2.stop("e1", s)
        self.assertEqual(r["status"], "stopped")
        self.assertIsNone(host_leases.lookup(self.lease_dir, rkey))

    def test_r4cb_entryless_fingerprint_drift_refused(self):
        # ⑥（F4 巡检）：无 entry 恢复面配置指纹绑定——同端口同代但声明
        # 规范化指纹漂移=拒绝保留租约；同配置正例完成
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        entry = self.mgr.store.read()["engines"]["e1"]
        real_save = host_leases._save_leases
        rkey = f"gpu:{GPU_A}"

        def fail_delete_save(state_dir, leases):
            if rkey not in leases:
                raise OSError("injected delete failure")
            return real_save(state_dir, leases)

        with mock.patch.object(host_leases, "_save_leases",
                               side_effect=fail_delete_save):
            with self.assertRaises(EngineOpError):
                self.mgr.stop("e1", s)
        self.assertIsNotNone(host_leases.lookup(self.lease_dir, rkey))
        for _ in range(50):
            if not pid_alive(entry["pid"]):
                break
            time.sleep(0.02)
        for _ in range(50):
            try:
                os.waitpid(entry["pid"], os.WNOHANG)
            except ChildProcessError:
                break
            time.sleep(0.02)
        # 指纹漂移（同端口：launch.env 变更→规范化指纹不同）→拒绝零删，
        # 且原账逐字节不变（不推进 reclaiming/sent——Mac 票⑤身份先验）
        drifted = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        drifted = {**drifted, "launch": {**drifted["launch"],
                                         "env": {"AF_DRIFT": "1"}}}
        row_before = host_leases.lookup(self.lease_dir, rkey)
        kills = {"n": 0}
        with mock.patch.object(self.mgr, "_kill_process_group",
                               side_effect=lambda pid, grace=3:
                               kills.__setitem__("n", kills["n"] + 1)):
            with self.assertRaises(EngineOpError) as cm:
                self.mgr.stop("e1", drifted)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertEqual(kills["n"], 0)               # 零信号
        self.assertEqual(host_leases.lookup(self.lease_dir, rkey),
                         row_before)                  # 逐字节不变（不推进）
        # 全新行漂移（无旧 mark/attempt）——身份先验于 CAS：零置位零收据
        GPU_C = "GPU-beef0000-0000-0000-0000-00000000beef"

        def prober_c():
            rows = []
            for s_ in self._spawned:
                try:
                    os.kill(s_["pid"], 0)
                except OSError:
                    continue
                u = (s_["env"] or {}).get("CUDA_VISIBLE_DEVICES")
                if u:
                    rows.append({"pid": s_["pid"], "uuid": u})
            return rows

        mgr2 = self._make_mgr(occupancy_prober=prober_c)
        mgr2.start("e2", spec(self.port + 7, device={"uuid": GPU_C},
                              ready_timeout=10))
        drifted2 = spec(self.port + 7, device={"uuid": GPU_C},
                        ready_timeout=10)
        drifted2 = {**drifted2, "launch": {**drifted2["launch"],
                                           "env": {"AF_DRIFT": "1"}}}
        rkey2 = f"gpu:{GPU_C}"
        with mock.patch.object(mgr2, "_kill_process_group",
                               side_effect=lambda pid, grace=3:
                               kills.__setitem__("n", kills["n"] + 1)):
            with self.assertRaises(EngineOpError) as cm:
                mgr2.stop("e2", drifted2)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        row2 = host_leases.lookup(self.lease_dir, rkey2)
        self.assertIsNotNone(row2)
        self.assertNotIn("reclaiming", row2)          # 零置位
        self.assertNotIn("reclaim_receipt", row2)     # 零收据
        self.assertEqual(host_leases.lookup(self.lease_dir, rkey2),
                         host_leases.lookup(self.lease_dir, rkey2))
        # 同配置正例→完成（e2 活桩在 GPU_C——用按声明投影的 mgr2 资源面）
        r = mgr2.stop("e1", s)
        self.assertEqual(r["status"], "stopped")
        self.assertIsNone(host_leases.lookup(self.lease_dir, rkey))

    def test_r4cb_final_delete_failure_cold_recovery(self):
        # ⑤（F4）：最终删行失败→行内 confirmed 保留；冷启动重入完成
        #（verifier 重跑+阶段幂等+删行）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        real_save = host_leases._save_leases
        rkey = f"gpu:{GPU_A}"

        def fail_delete_save(state_dir, leases):
            if rkey not in leases:                    # 删行保存（键移除）失败
                raise OSError("injected delete failure")
            return real_save(state_dir, leases)

        entry = self.mgr.store.read()["engines"]["e1"]
        with mock.patch.object(host_leases, "_save_leases",
                               side_effect=fail_delete_save):
            with self.assertRaises(EngineOpError):
                self.mgr.stop("e1", s)
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertIsNotNone(row)
        self.assertEqual(row["reclaim_receipt"]["attempt"], "confirmed_exit")
        # 账面阶段已完成（entry 已摘+完成标记在）——冷启动重入仅剩删行
        self.assertIsNone(self.mgr.store.read()["engines"].get("e1"))
        import json as _json
        rec = _json.loads((self.root / "data" / "engine-instances"
                           / "e1.json").read_text(encoding="utf-8"))
        self.assertIn("reclaim_completed", rec)
        for _ in range(50):
            if not pid_alive(entry["pid"]):
                break
            time.sleep(0.02)
        for _ in range(50):
            try:
                os.waitpid(entry["pid"], os.WNOHANG)
            except ChildProcessError:
                break
            time.sleep(0.02)
        acts = self.mgr.reconcile({"e1": s})["actions"]
        self.assertTrue(any("reclaimed" in a for a in acts), acts)
        self.assertIsNone(host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}"))

    def test_r4cb_record_marker_classifies_completed(self):
        # ⑤：完成标记入实例记录（必持久定位信号）——文件收据缺失时
        # 三桶面凭记录标记分类 completed_record（不误标 orphan）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        self.mgr.stop("e1", s)
        self.mgr.store.set_engine("e1", None)
        rp = (self.root / "data" / "engine-instances" / "receipts"
              / "e1.reclaim.json")
        if rp.exists():
            rp.unlink()                               # 文件收据缺失
        acts = self.mgr.reconcile({"e1": s})["actions"]
        self.assertTrue(any("completed_record" in a for a in acts), acts)
        self.assertFalse(any("orphan_record" in a for a in acts), acts)

    def test_r4cb_finish_uses_mark_captured_at_claim(self):
        # ④1：完成段 release 用**claim 时捕获的 mark**——claim 后 mark 被
        # 并发改写（actor 篡位）→ release 全等失败零删，行保留可恢复
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        real_cap = host_leases.claim_and_persist

        def intruder(*a, **kw):
            r = real_cap(*a, **kw)
            if r.get("claimed"):
                leases = host_leases._load_leases(self.lease_dir)
                leases[f"gpu:{GPU_A}"]["reclaiming"]["actor"] = "intruder"
                host_leases._save_leases(self.lease_dir, leases)
            return r

        with mock.patch.object(host_leases, "claim_and_persist",
                               side_effect=intruder):
            with self.assertRaises(EngineOpError) as cm:
                self.mgr.stop("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertIsNotNone(row)                     # 零删（mark 全等失败）
        self.assertEqual(row["reclaiming"]["actor"], "intruder")

    def test_r4cb_invalid_uuid_occupancy_blocks_reclaim(self):
        # ④3：非法 UUID 观测行=不可归属——目标卡不可判 free，两入口
        # 原租约不删（不得当「他卡」放行）
        s = spec(self.port, device={"uuid": GPU_A}, ready_timeout=10)
        self.mgr.start("e1", s)
        entry = self.mgr.store.read()["engines"]["e1"]
        with mock.patch.object(
                self.mgr, "occupancy_prober",
                lambda: [{"pid": 999999, "uuid": "not-a-gpu-uuid"}]):
            with self.assertRaises(EngineOpError) as cm:
                self.mgr.stop("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertIsNotNone(row)                     # 原租约保留
        self.assertEqual(row["state"], "lease")
        # reconcile 入口同面：退场已证但观测不可归属 → recovering 保留行
        #（首次 stop 已在资源门前发出信号——进程已亡，补 reap 即可）
        if pid_alive(entry["pid"]):
            os.kill(entry["pid"], signal.SIGKILL)
        for _ in range(50):
            try:
                os.waitpid(entry["pid"], os.WNOHANG)
            except ChildProcessError:
                break
            if not pid_alive(entry["pid"]):
                break
            time.sleep(0.02)
        # ⑦：畸形观测全谱（缺 uuid/非 dict 行）直接注入——两入口原账字节
        # 不变（判据本身拒不可归属行，不当作他卡）
        row_before = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        for bad in ({"pid": 999999}, 999999,
                    [{"pid": 999999, "uuid": "not-a-gpu-uuid"}]):
            with mock.patch.object(self.mgr, "occupancy_prober",
                                   lambda b=bad: b):
                acts = self.mgr.reconcile({"e1": s})["actions"]
            self.assertTrue(any("recovering" in a for a in acts), (bad, acts))
            self.assertEqual(host_leases.lookup(self.lease_dir,
                                                f"gpu:{GPU_A}"), row_before)
        with mock.patch.object(
                self.mgr, "occupancy_prober",
                lambda: [{"pid": 999999, "uuid": "not-a-gpu-uuid"}]):
            acts = self.mgr.reconcile({"e1": s})["actions"]
        self.assertTrue(any("recovering" in a for a in acts), acts)
        self.assertIsNotNone(host_leases.lookup(self.lease_dir,
                                                f"gpu:{GPU_A}"))

    def test_port_owner_rc2_is_probe_failure(self):
        # ④3：lsof rc=2（工具失败）空输出=读失败非空闲——ProbeError，
        # 不得解析成 None 放行
        fake = subprocess.CompletedProcess(["lsof"], 2, stdout="",
                                           stderr="lsof: warning")
        with mock.patch.object(engines.subprocess, "run",
                               return_value=fake), \
             mock.patch("shutil.which", return_value="/usr/bin/lsof"):
            with self.assertRaises(ProbeError):
                engines.port_owner(12345)

    def test_reconcile_managed_deferred(self):
        # ⑦受管对象旧 reconcile 阻断：managed_deferred，账/租约保留
        s = spec(self.port, device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"})
        self.mgr.start("e1", s)
        actions = self.mgr.reconcile({"e1": s})["actions"]
        self.assertTrue(any("managed_deferred" in a for a in actions))
        entry = self.mgr.store.read()["engines"]["e1"]
        self.assertEqual(entry["device_key"], "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        self.assertEqual(row["state"], "lease")

    def test_adopt_managed_refused_pending_reclaim(self):
        # 票③：受管对象旧 adopt 阻断（写点③无 device_key 也不得重写账本）
        s = spec(self.port, device={"uuid": GPU_A})
        self.mgr.start("e1", s)
        with self.assertRaises(EngineOpError) as cm:
            self.mgr.adopt("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        entry = self.mgr.store.read()["engines"]["e1"]
        self.assertEqual(entry["device_key"], f"gpu:{GPU_A}")
        self.assertEqual(host_leases.lookup(
            self.lease_dir, f"gpu:{GPU_A}")["state"], "lease")

    def test_adopt_rewritten_entry_still_blocked_via_record(self):
        # 票③交错面：即使账本被旧写点③重写（无 device_key），实例记录仍在
        # ——is_managed_object 经记录面仍阻断（不自动接管）
        s = spec(self.port, device={"uuid": GPU_A})
        self.mgr.start("e1", s)
        rewritten = {"pid": self.mgr.store.read()["engines"]["e1"]["pid"],
                     "port": self.port, "started_at": "2026-01-01T00:00:00Z",
                     "adopted": True}
        self.assertTrue(self.mgr.is_managed_object("e1", rewritten))

    def test_is_managed_object_unreadable_record_blocks(self):
        # 票③：实例记录不可读=受管阻断非忽略（fail-closed）
        rec_dir = self.root / "data" / "engine-instances"
        rec_dir.mkdir(parents=True, exist_ok=True)
        (rec_dir / "e1.json").write_bytes(b"\x00 not-json")
        self.assertTrue(self.mgr.is_managed_object("e1"))

    def test_is_managed_object_identity_mismatch_blocks(self):
        # 票③：记录与 entry 身份不符=阻断（不自动接管）——用显式无
        # device_key entry（adopt 重写形）触达记录比对分支
        s = spec(self.port, device={"uuid": GPU_A})
        self.mgr.start("e1", s)
        inst_path = str(self.root / "data" / "engine-instances" / "e1.json")
        rec = launch_txn.load_instance_record(inst_path)
        rec["instance_id"] = "inst-forged"
        launch_txn.save_instance_record(inst_path, rec)
        rewritten = {"pid": self.mgr.store.read()["engines"]["e1"]["pid"],
                     "port": self.port, "started_at": "2026-01-01T00:00:00Z",
                     "adopted": True}
        self.assertTrue(self.mgr.is_managed_object("e1", rewritten))

    def test_reap_idle_managed_full_reclaim(self):
        # RED 迁移（R4c-b）：idle reaper 命中受管对象 → 走统一回收事务
        #（idle 归还=合法回收路径）——进程退场+租约解除+实例记录保留
        import time as _time
        s = spec(self.port, device={"uuid": GPU_A}, idle_timeout_s=1,
                 ready_timeout=10)
        self.mgr.start("e1", s)
        stopped = self.mgr.reap_idle_once(
            {"e1": s}, now=_time.time() + 3600)
        self.assertEqual(stopped, ["e1"])
        self.assertIsNone(self.mgr.store.read()["engines"].get("e1"))
        self.assertIsNone(host_leases.lookup(self.lease_dir,
                                             f"gpu:{GPU_A}"))
        self.assertTrue((self.root / "data" / "engine-instances"
                         / "e1.json").exists())        # 实例记录保留

    def test_sleep_managed_refused(self):
        # 生命周期入口：睡眠面不处置受管对象（其唯一出口 wake=kill+重部署
        # 被 stop 阻断——入睡前阻断避免滞留睡眠态滞留租约）
        s = spec(self.port, device={"uuid": GPU_A})
        self.mgr.start("e1", s)
        with self.assertRaises(EngineOpError) as cm:
            self.mgr.sleep("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")

    def test_wake_managed_fail_closed(self):
        # 生命周期入口：wake=stop+重部署——stop 阻断使 wake 失败关闭
        #（不重部署、不杀进程、租约保留）
        s = spec(self.port, device={"uuid": GPU_A})
        self.mgr.start("e1", s)
        self.mgr.store.set_sleeping("e1")
        spawned_before = len(self._spawned)
        with self.assertRaises(EngineOpError) as cm:
            self.mgr.wake("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertEqual(len(self._spawned), spawned_before)
        entry = self.mgr.store.read()["engines"]["e1"]
        self.assertEqual(entry["device_key"], f"gpu:{GPU_A}")
        self.assertEqual(host_leases.lookup(
            self.lease_dir, f"gpu:{GPU_A}")["state"], "lease")

    def test_occupancy_validator_inlock_barrier(self):
        # F4 barrier：锁外采样仅优化——锁内重采样发现被抢 → LeaseConflict
        # 零写（launcher 零调用，抢占方未写账）
        calls = {"n": 0}

        def prober():
            calls["n"] += 1
            if calls["n"] <= 1:
                return []                                # 锁外采样=clear
            return [{"pid": 111111, "uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}]   # 锁内重采样=被抢

        mgr = self._make_mgr(occupancy_prober=prober)
        s = spec(self.port, device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"})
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
        s = spec(self.port, device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"})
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
        self.kw_calls = []

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        self.kw_calls.append((list(argv), dict(kw)))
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
                      "daemon_down_on_run": False, "running_stdout_empty":
                      False}
        self.port = 9299

    def tearDown(self):
        self._tmp.cleanup()

    def dspec(self, **over):
        s = {"type": "docker", "models": ["stub-model"], "port": self.port,
             "gpu_role": "exclusive", "image": "af-synthetic/stub:latest",
             "ready_timeout": 2}
        s.update(over)
        return s

    def test_container_gone_empty_stdout_not_confirmed(self):
        # Mac 同头票 8195660402②：rc0 空 stdout=unknown——不得判确证退场
        #（只明确 Running=false 确证）；探测不通时应等就绪门自然窗尽
        self.state["running_stdout_empty"] = True
        runner = self.runner()

        class _Unhealthy(_HealthyManager):
            def probe_health(self, spec, *, budget=None):
                return "unreachable"

        def prober():
            if not self.state["running"]:
                return []                     # run 前=clear（不误触占用闸）
            return [{"pid": os.getpid(), "uuid": GPU_A}]

        mgr = _Unhealthy(self.root, lease_state_dir=self.lease_dir,
                         occupancy_prober=prober, platform="linux",
                         stat_reader=lambda pid: 1700000000.0 + pid)
        mgr._runner = runner
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", self.dspec(device={"uuid": GPU_A},
                                       ready_timeout=2))
        self.assertIn("就绪门超时", str(cm.exception))
        self.assertNotIn("确证退场", str(cm.exception))

    def test_onsite_exit_check_bounded_docker(self):
        # Mac 同头票 8195660402②：docker onsite 共用有界确证退场——容器
        # 退场+现场占用不出现 → 立即留证，不耗满窗
        self.state["container_died"] = True
        runner = self.runner()

        def prober():
            if not self.state["running"] or self.state.get("container_died"):
                return []                     # 退场：现场占用不再出现
            return [{"pid": os.getpid(), "uuid": GPU_A}]

        mgr = _HealthyManager(self.root, lease_state_dir=self.lease_dir,
                              occupancy_prober=prober, platform="linux",
                              stat_reader=lambda pid: 1700000000.0 + pid)
        mgr._runner = runner
        t0 = time.monotonic()
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", self.dspec(device={"uuid": GPU_A},
                                       ready_timeout=3))
        elapsed = time.monotonic() - t0
        self.assertIn("已退出", str(cm.exception))
        self.assertLess(elapsed, 1.5, f"未确证退场耗满窗: {elapsed:.2f}s")

    def test_inspect_verify_bounded_timeout(self):
        # Mac 8195660402②/整体层小注A：首/二检 inspect 按 remaining 钳
        #（不得默认 10s）——ready_timeout=2 时 inspect timeout ≤ 窗
        s = self.dspec(device={"uuid": GPU_A}, ready_timeout=2)
        runner = self.runner()
        mgr = self.make_mgr()
        mgr._runner = runner
        r = mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        ins = [(kw.get("timeout"), a) for a, kw in runner.kw_calls
               if "inspect" in a and "{{json .}}" in " ".join(a)]
        self.assertTrue(ins, "无 {{json .}} inspect 调用")
        for timeout, _ in ins:
            self.assertIsNotNone(timeout, "inspect 未传 timeout（默认 10s）")
            self.assertLessEqual(timeout, 2.5, f"inspect 超窗: {timeout}")

    def test_commit_gate_docker_full_evidence(self):
        # Mac/整体层小注B：锁内 gate 完整同代 inspect 核（Id/实例代标签/
        # DeviceRequests/HostPort）——终检后绑定/身份变化不晋升（屏障负例）
        for flip in ("label_mismatch", "id_mismatch", "hostport_mismatch"):
            self.setUp()
            try:
                s = self.dspec(device={"uuid": GPU_A}, ready_timeout=3)
                state_ref = self.state
                runner = self.runner()
                mgr = self.make_mgr()
                mgr._runner = runner
                orig_commit = host_leases.commit

                def flipping_commit(*a, **kw):
                    state_ref[flip] = True     # 锁等待窗内身份/绑定变化
                    return orig_commit(*a, **kw)

                with mock.patch("atlasfabric_gateway.host_leases.commit",
                                side_effect=flipping_commit):
                    with self.assertRaises(EngineOpError, msg=flip) as cm:
                        mgr.start("e1", s)
                self.assertEqual(cm.exception.code, "pending_reclaim", msg=flip)
                row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
                self.assertEqual(row["state"], "pending_verify", msg=flip)
            finally:
                self.tearDown()

    def test_commit_gate_docker_pid_change_barrier(self):
        # Mac 8197805886②/整体层小注①：锁内 gate 新 pid 须与 holder.pid
        # 双值一致——同 tick 异 PID（start_time 同值）不得晋升
        s = self.dspec(device={"uuid": GPU_A}, ready_timeout=3)
        other_pid = os.getpid() + 1

        def prober():
            if not self.state["running"]:
                return []
            return [{"pid": self.state.get("state_pid") or os.getpid(),
                     "uuid": GPU_A}]

        mgr = _HealthyManager(self.root, lease_state_dir=self.lease_dir,
                              occupancy_prober=prober, platform="linux",
                              stat_reader=lambda pid: 1700000000.0)  # 常量
        mgr._runner = self.runner()
        orig_commit = host_leases.commit

        def flipping_commit(*a, **kw):
            self.state["state_pid"] = other_pid   # 锁等待窗内进程更替
            return orig_commit(*a, **kw)

        with mock.patch("atlasfabric_gateway.host_leases.commit",
                        side_effect=flipping_commit):
            with self.assertRaises(EngineOpError) as cm:
                mgr.start("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["state"], "pending_verify")

    def test_pool_snapshot_admission_synced(self):
        # Mac 8197805886④/整体层小注③：候选/预览快照与准入同源——账本行
        # 转 pending_verify（下一采集拍未到）时池快照立即 not-ready
        s = self.dspec(device={"uuid": GPU_A}, ready_timeout=3)
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        r = mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        from atlasfabric_gateway import pools_http

        class _D:
            pass

        d = _D()
        d.mgr = mgr
        d.root = self.root
        eng = object.__new__(pools_http.PoolsHandlersMixin)
        eng.deps = d
        states = eng._engine_runtime_states({"e1": s})
        self.assertEqual(states["e1"]["health"], "healthy")   # 发布后可入
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        leases = host_leases._load_leases(self.lease_dir)
        leases[f"gpu:{GPU_A}"] = {**row, "state": "pending_verify"}
        host_leases._save_leases(self.lease_dir, leases)
        states = eng._engine_runtime_states({"e1": s})
        self.assertIsNone(states["e1"]["health"])             # 不等下一拍

    def test_commit_gate_no_reverse_extend(self):
        # 整体层小注A：剩余<0.1s 不得 max(0.1,·) 反扩——probe 预算按
        # 剩余本值钳；remaining<=0 即拒不设下限
        mgr = self.make_mgr()
        proc = subprocess.Popen(["sleep", "2"], start_new_session=True)
        try:
            c = {"deadline": mgr._monotonic() + 0.05,
                 "proc": proc,
                 "holder": {"pid": proc.pid,
                            "start_time": mgr._stat_reader(proc.pid)},
                 "port": self.port, "device_value": GPU_A}
            seen = {}
            orig_probe = mgr._probe_occupancy

            def spy(timeout_s=5.0):
                seen["t"] = timeout_s
                return orig_probe(timeout_s=timeout_s)

            with mock.patch.object(mgr, "_probe_occupancy", side_effect=spy), \
                    mock.patch("atlasfabric_gateway.engines.port_owner",
                               return_value=proc.pid):
                mgr._commit_gate(c)
            self.assertLessEqual(seen.get("t", 0.0), 0.05,
                                 f"probe 预算反扩窗: {seen}")
        finally:
            proc.kill()
            proc.wait()

    def make_mgr(self, **over):
        def prober():
            if not self.state["running"]:
                return []
            return [{"pid": os.getpid(), "uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}]
        kw = {"lease_state_dir": self.lease_dir,
              "occupancy_prober": prober, "platform": "linux",
              # Mac 票 8189232282：受控 stat_reader（避免伪平台/真 reader
              # 混合；darwin 真实 ps 面由契约层专项用例与 Mac 同头复验）
              "stat_reader": lambda pid: 1700000000.0 + pid}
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
                self.state["rm_done"] = False       # 新容器→inspect 可见
                labels = {}
                for i, a in enumerate(argv):
                    if a == "--label" and i + 1 < len(argv):
                        k_, _, v_ = argv[i + 1].partition("=")
                        labels[k_] = v_
                self.state["labels"] = labels
                return (0, _HEX64 + "\n", "")
            if cmd == "stop":
                # 返修③轮：stop 后容器仍在（存在非 running）——显式
                # Running=false 供退场核三态（None=不存在语义不变）
                self.state["running"] = False
                self.state["exited_container"] = True
                return (0, "", "")
            if cmd == "rm" and self.state.get("rm_ghost"):
                return (0, "", "")             # 谎报成功（容器仍在）
            if cmd == "inspect":
                fmt = argv[argv.index("--format") + 1]
                if fmt == "{{json .State}}":
                    # classify 面（_docker_inspect_running）：名不存在按
                    # no such object 语义返回
                    if self.state.get("exited_container"):
                        return (0, json.dumps({"Running": False}), "")
                    if not self.state["running"]:
                        return (1, "", "Error: No such object: x")
                    return (0, json.dumps({"Running": True}), "")
                if self.state["inspect_fail"]:
                    return (1, "", "No such object")
                if self.state.get("rm_done"):
                    return (1, "", "Error: No such object: af-e1")
                if self.state.get("payload_override") is not None \
                        and fmt == "{{json .}}":
                    # 返修③轮：not-running 全载荷面（reconcile 四元组核）——
                    # 调用方给定 verbatim 载荷
                    return (0, json.dumps(self.state["payload_override"]), "")
                if fmt == "{{.State.Running}}":
                    if self.state.get("running_stdout_empty"):
                        return (0, "", "")       # rc0 空 stdout=unknown
                    if self.state.get("container_died"):
                        return (0, "false\n", "")
                    return (0, "true\n", "")
                if self.state.get("rm_done"):
                    return (1, "", "Error: No such object: af-e1")
                if not self.state["running"] \
                        and not self.state.get("exited_container"):
                    return (1, "", "No such object")
                if fmt == "{{json .}}":
                    pid = self.state["state_pid"] or os.getpid()
                    dev_ids = ["GPU-32345678-abcd-ef01-2345-6789abcdef03"] if self.state["device_mismatch"] \
                        else ["GPU-12345678-abcd-ef01-2345-6789abcdef01"]
                    host_port = "9999" if self.state["hostport_mismatch"] \
                        else str(self.port)
                    instance = "inst-OTHER" if self.state["label_mismatch"] \
                        else self.state["labels"].get("af.instance")
                    ident = "b" * 64 if self.state["id_mismatch"] else _HEX64
                    running = bool(self.state["running"])
                    return (0, json.dumps({
                        "Id": ident,
                        "State": {"Running": running, "Pid": pid},
                        "Config": {"Labels": {
                            "af.managed": "1",
                            "af.instance": instance,
                            "af.generation": self.state["labels"].get(
                                "af.generation", "1"),
                            "af.device": self.state["labels"].get(
                                "af.device", "GPU-12345678-abcd-ef01-2345-6789abcdef01")}},
                        "HostConfig": {"DeviceRequests": [
                            {"DeviceIDs": dev_ids}]},
                        "NetworkSettings": {"Ports": {
                            f"{self.port}/tcp": [{"HostPort": host_port}]}}},
                    ), "")
                return (0, "", "")
            if cmd == "rm":
                self.state["running"] = False
                if not self.state.get("rm_ghost"):
                    self.state["rm_done"] = True    # 容器移除→inspect 缺席
                return (0, "af-e1\n", "")
            return (0, "", "")

        return FakeDocker(script)

    def test_docker_managed_happy_path_binds_device_with_labels(self):
        runner = self.runner()
        mgr = self.make_mgr()
        mgr._runner = runner
        s = self.dspec(device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"})
        r = mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        run_argv = next(c for c in runner.calls if c[1] == "run")
        joined = " ".join(run_argv)
        self.assertIn("--gpus device=GPU-12345678-abcd-ef01-2345-6789abcdef01", joined)      # 裸值绑定
        self.assertNotIn("--gpus all", joined)             # 声明覆盖 gpu_role
        self.assertIn("--label af.managed=1", joined)
        self.assertIn("--label af.device=GPU-12345678-abcd-ef01-2345-6789abcdef01", joined)
        entry = mgr.store.read()["engines"]["e1"]
        self.assertEqual(entry["device_key"], "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        self.assertEqual(entry["container_id"], _HEX64)    # 完整 64-hex
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        self.assertEqual(row["state"], "lease")
        self.assertEqual(row["holder"]["pid"], os.getpid())

    def test_docker_managed_run_failure_blocks_pending_not_cancel(self):
        # ⑤非零 rc≠未创建——阻断留证（pending_verify），不撤销预留
        self.state["run_fail"] = (1, "boom")
        runner = self.runner()
        mgr = self.make_mgr()
        mgr._runner = runner
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", self.dspec(device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}))
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertEqual(row["state"], "pending_verify")
        self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_docker_managed_daemon_down_on_run_blocks_pending(self):
        # ⑤DockerUnavailable≠未创建——阻断留证
        self.state["daemon_down_on_run"] = True
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", self.dspec(device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}))
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        self.assertEqual(row["state"], "pending_verify")

    def test_docker_managed_id_mismatch_blocks(self):
        self.state["id_mismatch"] = True
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", self.dspec(device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}))
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        self.assertEqual(row["state"], "pending_verify")

    def test_docker_managed_label_mismatch_blocks(self):
        self.state["label_mismatch"] = True
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", self.dspec(device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}))
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        self.assertEqual(row["state"], "pending_verify")

    def test_docker_managed_device_requests_not_unique_blocks(self):
        # ②af.device 标签仅辅助——DeviceRequests 与目标 UUID 唯一对应才是
        # 权威绑定证据
        self.state["device_mismatch"] = True
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", self.dspec(device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}))
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        self.assertEqual(row["state"], "pending_verify")

    def test_docker_managed_hostport_mismatch_blocks(self):
        self.state["hostport_mismatch"] = True
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", self.dspec(device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}))
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        self.assertEqual(row["state"], "pending_verify")

    def test_docker_managed_holder_unreadable_blocks_without_kill(self):
        # holder 不可读（StatePid 指向不存在进程）→ 阻断留证，rm 零调用
        self.state["state_pid"] = 999999999
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", self.dspec(device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}))
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertEqual(row["state"], "pending_verify")
        self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_docker_managed_occupancy_gate_occupied_refuses(self):
        # ③占用闸（容器形）：外部 compute pid → 拒发射零容器零账
        mgr = self.make_mgr(occupancy_prober=lambda: [
            {"pid": 111111, "uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}])
        mgr._runner = self.runner()
        with self.assertRaises(StartFailed):
            mgr.start("e1", self.dspec(device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}))
        run_calls = [c for c in mgr._runner.calls if c[1] == "run"]
        self.assertEqual(run_calls, [])
        self.assertFalse(os.path.exists(os.path.join(
            self.lease_dir, "leases.json")))

    def test_docker_managed_inspect_error_preserves_diagnostic(self):
        # 票⑧：inspect 异常=创建未知——阻断留证且原始诊断保留（不以工厂
        # 函数掩蔽现场证据）
        self.state["inspect_fail"] = True
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", self.dspec(device={"uuid": GPU_A}))
        self.assertIn("No such object", str(cm.exception))
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertEqual(row["state"], "pending_verify")
        self.assertNotIn("e1", mgr.store.read()["engines"])

    def test_docker_managed_inlock_conflict_startfailed(self):
        # 票⑨：容器形锁内 validator 重采样被抢 → LeaseConflict 转
        # StartFailed（launcher 零调用、零账——不误报 pending_verify）
        calls = {"n": 0}

        def prober():
            calls["n"] += 1
            if calls["n"] <= 1:
                return []
            return [{"pid": 111111, "uuid": GPU_A}]

        mgr = self.make_mgr(occupancy_prober=prober)
        mgr._runner = self.runner()
        with self.assertRaises(StartFailed):
            mgr.start("e1", self.dspec(device={"uuid": GPU_A}))
        run_calls = [c for c in mgr._runner.calls if c[1] == "run"]
        self.assertEqual(run_calls, [])
        self.assertFalse(os.path.exists(os.path.join(
            self.lease_dir, "leases.json")))

    def test_reconcile_docker_defers_on_ledger_or_record(self):
        # 补充票②：_reconcile_docker 顶部统一判定——entry.device_key 在而
        # 实例记录缺失/损坏同 defer（零清账零收编）
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        s = self.dspec(device={"uuid": GPU_A})
        mgr.start("e1", s)
        rec_path = self.root / "data" / "engine-instances" / "e1.json"
        rec_path.unlink()                     # 记录缺失而 device_key 在
        actions = mgr.reconcile({"e1": s})["actions"]
        self.assertTrue(any("managed_deferred" in a for a in actions),
                        actions)
        self.assertTrue(self.state["running"])     # 容器零收编处置
        rec_path.write_bytes(b"\x00 junk")         # 损坏记录同阻断
        actions = mgr.reconcile({"e1": s})["actions"]
        self.assertTrue(any("managed_deferred" in a for a in actions))

    def test_stop_exit_check_addresses_verified_cid(self):
        # ③4a：stop 完成段退场核按已核 container_id 寻址（非可变名）——
        # 同名替换后不得按新对象 State 判退场
        runner = self.runner()
        mgr = self.make_mgr()
        mgr._runner = runner
        s = self.dspec(device={"uuid": GPU_A}, ready_timeout=3)
        r = mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        r = mgr.stop("e1", s)
        self.assertEqual(r["status"], "stopped")
        stop_idx = next(i for i, c in enumerate(runner.calls)
                        if c[1] == "stop")
        post = [c for c in runner.calls[stop_idx + 1:] if c[1] == "inspect"]
        self.assertTrue(post, "stop 后应有退场核 inspect")
        for c in post:
            self.assertEqual(c[-1], _HEX64,
                             f"退场核须按已核 cid 寻址: {c}")

    def test_reconcile_not_running_requires_persisted_identity(self):
        # ③4b：reconcile Running=False 同样核持久期望四元组（Id/af.instance/
        # generation/HostPort/DeviceRequests）；缺 persisted expected identity
        # （记录无 container_id）= defer，不得以 name+not-running 收口
        GPU_B = "GPU-beef0000-0000-0000-0000-00000000beef"

        def payload(cid, inst, gen, uuid_, host_port, running):
            return {"Id": cid,
                    "State": {"Running": running, "Pid": os.getpid()},
                    "Config": {"Labels": {"af.managed": "1",
                                          "af.instance": inst,
                                          "af.generation": str(gen),
                                          "af.device": uuid_}},
                    "HostConfig": {"DeviceRequests":
                                   [{"DeviceIDs": [uuid_]}]},
                    "NetworkSettings": {"Ports": {
                        f"{self.port}/tcp": [{"HostPort": str(host_port)}]}}}

        def craft(eid, inst, gen, uuid_, with_cid):
            # 记录指纹=发射沿同源计算（spec_device_key 规范化+canonical）——
            # 完成入口的配置指纹绑定按此实核；平台解析参数与测试
            # EngineManager 同源（make_mgr platform="linux"，Mac 票
            # 8215284301：darwin 默认解析会得出 normalized=None 指纹漂移）
            norm = dc.spec_device_key({**s, "device": {"uuid": uuid_}},
                                      platform="linux")["normalized"]
            fp = launch_txn.canonical_fingerprint({**s, "device": norm})
            host_leases.reserve(self.lease_dir, root=str(self.root),
                                resource_key=f"gpu:{uuid_}",
                                instance_id=inst, port=self.port,
                                generation=gen, clock=lambda: 1000.0)
            host_leases.commit(self.lease_dir, root=str(self.root),
                               resource_key=f"gpu:{uuid_}",
                               instance_id=inst, generation=gen,
                               holder={"pid": os.getpid(),
                                       "start_time": 1.0},
                               clock=lambda: 1000.0)
            rec = {"instance_id": inst, "generation": gen,
                   "config_fingerprint": fp,
                   "created_at": 1.0, "updated_at": 2.0,
                   "resource_key": f"gpu:{uuid_}"}
            if with_cid:
                rec["container_id"] = _HEX64
            launch_txn.save_instance_record(
                str(self.root / "data" / "engine-instances"
                    / f"{eid}.json"), rec)

        mgr = self.make_mgr()
        mgr._runner = self.runner()
        s = self.dspec(device={"uuid": GPU_B})
        # A：记录无 container_id（缺持久期望身份）→ defer 不收口
        self.state["payload_override"] = payload(
            _HEX64, "inst-a", 2, GPU_B, self.port, False)
        craft("e_a", "inst-a", 2, GPU_B, with_cid=False)
        acts = mgr.reconcile({"e_a": s})["actions"]
        self.assertTrue(any("managed_deferred" in a for a in acts), acts)
        self.assertIsNotNone(host_leases.lookup(self.lease_dir,
                                                f"gpu:{GPU_B}"))
        # B：持久期望身份齐全且四元组相符 → verifier 收口
        leases = host_leases._load_leases(self.lease_dir)
        leases.pop(f"gpu:{GPU_B}", None)
        host_leases._save_leases(self.lease_dir, leases)
        self.state["payload_override"] = payload(
            _HEX64, "inst-b", 3, GPU_B, self.port, False)
        craft("e_b", "inst-b", 3, GPU_B, with_cid=True)
        acts = mgr.reconcile({"e_b": s})["actions"]
        self.assertTrue(any("reclaimed" in a for a in acts), acts)
        # C：Id 与持久期望不符（同名替换容器）→ defer 不收口
        self.state["payload_override"] = payload(
            "c" * 64, "inst-c", 4, GPU_B, self.port, False)
        craft("e_c", "inst-c", 4, GPU_B, with_cid=True)
        acts = mgr.reconcile({"e_c": s})["actions"]
        self.assertTrue(any("managed_deferred" in a for a in acts), acts)
        self.assertIsNotNone(host_leases.lookup(self.lease_dir,
                                                f"gpu:{GPU_B}"))
    def test_r4cb_reconcile_form_drift_refused(self):
        # ⑥安全复核：持久形 docker 而声明 process=形态漂移——完成拒绝
        #（exited holder 不得绕过容器形态核验）
        runner = self.runner()
        mgr = self.make_mgr()
        mgr._runner = runner
        s = self.dspec(device={"uuid": GPU_A}, ready_timeout=3)
        r = mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        proc_spec = {**s}
        proc_spec.pop("type")
        proc_spec["launch"] = {"argv": ["x"]}
        mgr.store.set_engine("e1", {**mgr.store.read()["engines"]["e1"],
                                    "pid": os.getpid()})
        acts = mgr.reconcile({"e1": proc_spec})["actions"]
        self.assertTrue(any("recovering" in a or "managed_deferred" in a
                            for a in acts), acts)
        self.assertIsNotNone(host_leases.lookup(self.lease_dir,
                                                f"gpu:{GPU_A}"))


    def test_r4cb_stale_mark_zero_side_effects(self):
        # ⑤（8210729022②）：事务归属失守（mark 并发改写）→**全链零副作用**
        # ——不推进收据（行/文件仍 sent）、零 Docker 调用（rm 零次）、
        # entry 不摘、租约不删
        s = self.dspec(device={"uuid": GPU_A}, ready_timeout=3)
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        r = mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        entry = mgr.store.read()["engines"]["e1"]
        row_before = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        real_cap = host_leases.claim_and_persist

        def intruder(*a, **kw):
            rr = real_cap(*a, **kw)
            if rr.get("claimed"):
                leases = host_leases._load_leases(self.lease_dir)
                leases[f"gpu:{GPU_A}"]["reclaiming"]["actor"] = "intruder"
                host_leases._save_leases(self.lease_dir, leases)
            return rr

        with mock.patch.object(host_leases, "claim_and_persist",
                               side_effect=intruder):
            with self.assertRaises(EngineOpError) as cm:
                mgr.stop("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        calls = [c[1] for c in mgr._runner.calls]
        self.assertNotIn("rm", calls)                 # 零容器移除副作用
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertIsNotNone(row)                     # 租约不删
        self.assertEqual(row["reclaim_receipt"]["attempt"], "sent")
        import json as _json
        rp = (self.root / "data" / "engine-instances" / "receipts"
              / "e1.reclaim.json")
        if rp.exists():
            self.assertEqual(
                _json.loads(rp.read_text(encoding="utf-8")).get("attempt"),
                "sent")                               # 文件收据不推进
        self.assertIsNotNone(mgr.store.read()["engines"].get("e1"))

    def test_r4cb_ledger_stage_failure_keeps_confirmed_row(self):
        # ⑤（F4）：entry/落账失败=租约仍在（行内 confirmed 可恢复），
        # 冷启动（reconcile 重入）按同代重核完成
        s = self.dspec(device={"uuid": GPU_A}, ready_timeout=3)
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        r = mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        with mock.patch.object(mgr, "_write_reclaim_receipt",
                               side_effect=OSError("injected")):
            with self.assertRaises(EngineOpError):
                mgr.stop("e1", s)
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertIsNotNone(row)                     # 租约仍在
        self.assertEqual(row["reclaim_receipt"]["attempt"], "confirmed_exit")
        # 冷启动恢复：reconcile 重入（confirmed 行）→完成
        acts = mgr.reconcile({"e1": s})["actions"]
        self.assertTrue(any("reclaimed" in a for a in acts), acts)
        self.assertIsNone(host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}"))

    def test_docker_inspect_running_strict_shape(self):
        # ④2：{}/Running:null=退场不可判定（fail-closed），不得解释为 False
        for payload in ("{}", '{"Running": null}'):
            self.state["running"] = True
            runner = self.runner()
            orig = runner.script

            def script(argv, _o=orig, _p=payload):
                if argv[1] == "inspect" and \
                        argv[argv.index("--format") + 1] == "{{json .State}}":
                    return (0, _p, "")
                return _o(argv)

            runner.script = script
            mgr = self.make_mgr()
            mgr._runner = runner
            with self.assertRaises(ProbeError):
                mgr._docker_inspect_running(_HEX64)

    def test_r4cb_stop_malformed_exit_evidence_keeps_lease(self):
        # ④2：stop 退场核畸形载荷（{}）→ 409 保留租约（不判退场不收口）
        s = self.dspec(device={"uuid": GPU_A}, ready_timeout=3)
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        r = mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        entry = mgr.store.read()["engines"]["e1"]
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        host_leases.mark_reclaiming(
            self.lease_dir, resource_key=f"gpu:{GPU_A}", root=str(self.root),
            instance_id=entry["instance_id"],
            generation=entry["generation"], actor="root1",
            clock=mgr._clock)
        host_leases.claim_and_persist(
            self.lease_dir, resource_key=f"gpu:{GPU_A}", owner="root1-token",
            root=str(self.root), instance_id=entry["instance_id"],
            generation=entry["generation"],
            receipt={"instance_id": entry["instance_id"],
                     "generation": entry["generation"], "action": "stop",
                     "attempt": "sent"},
            clock=mgr._clock)
        self.state["payload_override"] = {}           # 退场核见畸形载荷
        with self.assertRaises(EngineOpError) as cm:
            mgr.stop("e1", s)
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertIsNotNone(host_leases.lookup(self.lease_dir,
                                                f"gpu:{GPU_A}"))
        self.assertIsNotNone(mgr.store.read()["engines"].get("e1"))

    def test_r4cb_stop_entryless_docker_uses_record_identity(self):
        # ④2：entry 缺失的 docker stop——guard 面按记录持久 cid+记录
        # resource_key 派生目标 uuid 核验，事务全序完成（不再 409 卡死）
        s = self.dspec(device={"uuid": GPU_A}, ready_timeout=3)
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        r = mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        mgr.store.set_engine("e1", None)              # entry 缺失
        rp = (self.root / "data" / "engine-instances" / "receipts"
              / "e1.reclaim.json")
        if rp.exists():
            rp.unlink()
        r = mgr.stop("e1", s)
        self.assertEqual(r["status"], "stopped")
        self.assertIsNone(host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}"))
        runner = mgr._runner
        self.assertTrue(any(c[1] == "rm" for c in runner.calls),
                        "完成段应移除已核停机容器")

    def test_r4cb_container_id_persisted_at_first_inspect(self):
        # ④2：提交前已创建容器——CID 首检即入实例记录（提交冲突恢复面
        # 有持久期望身份），reconcile 按记录 CID 寻址核身份
        mgr = self.make_mgr()
        runner = self.runner()
        mgr._runner = runner
        # 提交写失败（OwnershipBusy→_mark_pending）：容器已创建、行转
        # pending_verify——恢复面须凭首检持久 CID 定位核身份
        with mock.patch("atlasfabric_gateway.host_leases.commit",
                        side_effect=host_leases.OwnershipBusy(
                            "锁忙 (synthetic)")):
            with self.assertRaises(EngineOpError) as cm:
                mgr.start("e1", self.dspec(device={"uuid": GPU_A},
                                           ready_timeout=3))
        self.assertEqual(cm.exception.code, "pending_reclaim")
        import json as _json
        rec = _json.loads((self.root / "data" / "engine-instances"
                           / "e1.json").read_text(encoding="utf-8"))
        self.assertEqual(rec.get("container_id"), _HEX64)   # 首检即持久
        # reconcile 恢复面（受管退场/身份核）按记录 CID 寻址（{{json .}}
        # 精确形；{{json .State}} 预分类面按名属 S4 三态、不在本断言）
        acts = mgr.reconcile({"e1": self.dspec(device={"uuid": GPU_A})})[
            "actions"]
        self.assertTrue(any("managed_deferred" in a for a in acts), acts)
        ins_targets = [c[-1] for c in runner.calls
                       if c[1] == "inspect"
                       and c[c.index("--format") + 1] == "{{json .}}"]
        self.assertIn(_HEX64, ins_targets)

    def test_r4cb_stop_completion_removes_verified_container(self):
        # ④2：受管完成段移除已核停机容器（rm 按已核 cid）；正常 stop 后
        # 同名重启可再部署（固定 --name 不被残留容器顶死）
        runner = self.runner()
        mgr = self.make_mgr()
        mgr._runner = runner
        s = self.dspec(device={"uuid": GPU_A}, ready_timeout=3)
        r = mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        r = mgr.stop("e1", s)
        self.assertEqual(r["status"], "stopped")
        rm_calls = [c for c in runner.calls if c[1] == "rm"]
        self.assertTrue(rm_calls, "完成段未移除已核停机容器")
        self.assertEqual(rm_calls[0][-1], _HEX64)     # 按已核 cid
        r = mgr.start("e1", self.dspec(device={"uuid": GPU_A},
                                       ready_timeout=3))
        self.assertEqual(r["status"], "started")      # 同名重启成功

    def test_r4cb_docker_delete_failure_cold_recovery_zero_rm(self):
        # ⑧（Mac 8215284301）：docker 形最终删行失败→行内 confirmed 保留；
        # 冷启动重入原 CID 已缺席（rm 已毕）→**零 rm**：退场/资源/身份/
        # 账面核对照走后删行释放（②已核明确缺席不重发 rm——对旧代码本
        # 用例 RED：旧完成路径无条件重发 rm）
        s = self.dspec(device={"uuid": GPU_A}, ready_timeout=3)
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        r = mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        rkey = f"gpu:{GPU_A}"
        real_save = host_leases._save_leases

        def fail_delete_save(state_dir, leases):
            if rkey not in leases:                    # 删行保存（键移除）失败
                raise OSError("injected delete failure")
            return real_save(state_dir, leases)

        with mock.patch.object(host_leases, "_save_leases",
                               side_effect=fail_delete_save):
            with self.assertRaises(EngineOpError):
                mgr.stop("e1", s)
        row = host_leases.lookup(self.lease_dir, rkey)
        self.assertIsNotNone(row)
        self.assertEqual(row["reclaim_receipt"]["attempt"],
                         "confirmed_exit")
        self.assertEqual([c[1] for c in mgr._runner.calls].count("rm"), 1)
        # 冷启动重入：重建 manager（假 docker 守护态保留——rm_done=缺席）
        mgr2 = self.make_mgr()
        mgr2._runner = self.runner()
        acts = mgr2.reconcile({"e1": s})["actions"]
        self.assertTrue(any("reclaimed" in a for a in acts), acts)
        self.assertEqual([c[1] for c in mgr2._runner.calls].count("rm"), 0)
        self.assertIsNone(host_leases.lookup(self.lease_dir, rkey))

    def test_r4cb_reconcile_docker_inspects_by_cid(self):
        # ④2：reconcile docker 面按完整 CID 寻址（非可变名）
        runner = self.runner()
        mgr = self.make_mgr()
        mgr._runner = runner
        s = self.dspec(device={"uuid": GPU_A}, ready_timeout=3)
        r = mgr.start("e1", s)
        self.assertEqual(r["status"], "started")
        acts = mgr.reconcile({"e1": s})["actions"]
        self.assertTrue(any("managed_deferred" in a for a in acts), acts)
        ins = [c[-1] for c in runner.calls
               if c[1] == "inspect" and "{{json .}}" in c]
        self.assertTrue(ins)
        self.assertEqual(ins[-1], _HEX64)             # 全量 json 核按 CID

    def test_docker_managed_commit_conflict_pending_reclaim(self):
        # 补充票①容器形同构：post-spawn 提交冲突 → pending_reclaim 409
        #（容器保留、rm 零调用、账面行保留）
        mgr = self.make_mgr()
        mgr._runner = self.runner()
        with mock.patch("atlasfabric_gateway.host_leases.commit",
                        side_effect=host_leases.LeaseConflict(
                            "跨身份提交冲突")):
            with self.assertRaises(EngineOpError) as cm:
                mgr.start("e1", self.dspec(device={"uuid": GPU_A}))
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertFalse(any(c[1] == "rm" for c in mgr._runner.calls))
        self.assertIsNotNone(host_leases.lookup(self.lease_dir,
                                                f"gpu:{GPU_A}"))

    def test_docker_inspect_nested_shape_blocks(self):
        # 8189978360①：inspect 嵌套证据（State/Config/HostConfig/
        # NetworkSettings/DeviceRequests 条目）非 dict → 形状先校验走
        # _block（pending_reclaim 409），不抛 AttributeError 逃逸兜底
        for i, field in enumerate(("State", "Config", "HostConfig",
                                   "NetworkSettings")):
            eid = f"e_shape{i}"
            # 独立场景：清上一迭代遗留的"运行容器"态（FakeDocker 共享 state）
            self.state["running"] = False
            self.state["labels"] = {}
            runner = self.runner()
            orig = runner.script

            def script(argv, _f=field, _orig=orig):
                out = _orig(argv)
                if isinstance(out, tuple) and out[0] == 0 and \
                        argv[1] == "inspect" and \
                        argv[argv.index("--format") + 1] == "{{json .}}":
                    import json as _json
                    data = _json.loads(out[1])
                    data[_f] = "not-a-dict"
                    return (0, _json.dumps(data), "")
                return out

            runner.script = script
            # 独立租约域：前迭代失败留 pending_verify 行会占住同键
            mgr = self.make_mgr(lease_state_dir=str(
                self.root / f"lease-state-{i}"))
            mgr._runner = runner
            with self.assertRaises(EngineOpError) as cm:
                mgr.start(eid, self.dspec(device={"uuid": GPU_A}))
            self.assertEqual(cm.exception.code, "pending_reclaim")
            self.assertIn("形状", str(cm.exception))
        # DeviceRequests 条目非 dict 同面
        runner = self.runner()
        orig = runner.script

        def script2(argv, _orig=orig):
            out = _orig(argv)
            if isinstance(out, tuple) and out[0] == 0 and argv[1] == "inspect" \
                    and argv[argv.index("--format") + 1] == "{{json .}}":
                import json as _json
                data = _json.loads(out[1])
                data["HostConfig"]["DeviceRequests"] = ["not-a-dict"]
                return (0, _json.dumps(data), "")
            return out

        self.state["running"] = False
        self.state["labels"] = {}
        runner.script = script2
        mgr = self.make_mgr(lease_state_dir=str(self.root / "lease-state-dr"))
        mgr._runner = runner
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e_dr", self.dspec(device={"uuid": GPU_A}))
        self.assertEqual(cm.exception.code, "pending_reclaim")
        # Mac 8191254203①：根 JSON 非 dict / Ports 非 dict / 绑定缺空或
        # HostPort 无效 → 形状拒（_block→pending_reclaim，不 AttributeError）
        def _mut_root(d):
            d.clear()
            d["x"] = 1

        def _mut_ports(d):
            d["NetworkSettings"]["Ports"] = "not-a-dict"

        def _mut_bind_missing(d):
            d["NetworkSettings"]["Ports"].pop(f"{self.port}/tcp", None)

        def _mut_bind_empty(d):
            d["NetworkSettings"]["Ports"][f"{self.port}/tcp"] = []

        def _mut_bind_item(d):
            d["NetworkSettings"]["Ports"][f"{self.port}/tcp"] = ["not-a-dict"]

        def _mut_hostport(d):
            d["NetworkSettings"]["Ports"][f"{self.port}/tcp"] = [
                {"HostPort": "not-a-number"}]

        shape_cases = [(_mut_root, "root"), (_mut_ports, "ports"),
                       (_mut_bind_missing, "bind-missing"),
                       (_mut_bind_empty, "bind-empty"),
                       (_mut_bind_item, "bind-item"),
                       (_mut_hostport, "hostport")]
        for i, (mutate, tag) in enumerate(shape_cases):
            self.state["running"] = False
            self.state["labels"] = {}
            runner = self.runner()
            orig = runner.script

            def script(argv, _m=mutate, _orig=orig):
                out = _orig(argv)
                if isinstance(out, tuple) and out[0] == 0 and argv[1] == "inspect" \
                        and argv[argv.index("--format") + 1] == "{{json .}}":
                    import json as _json
                    data = _json.loads(out[1])
                    _m(data)
                    return (0, _json.dumps(data), "")
                return out

            runner.script = script
            mgr = self.make_mgr(lease_state_dir=str(
                self.root / f"lease-state-shape-{i}"))
            mgr._runner = runner
            with self.assertRaises(EngineOpError) as cm:
                mgr.start(f"e_sh{i}", self.dspec(device={"uuid": GPU_A}))
            self.assertEqual(cm.exception.code, "pending_reclaim", tag)

        # 8190175564④：DeviceIDs 非 list / 空串项 → 形状拒（迭代前守卫）
        for bad_ids in ("GPU-12345678-abcd-ef01-2345-6789abcdef01",
                        ["GPU-12345678-abcd-ef01-2345-6789abcdef01", ""],
                        [42]):
            self.state["running"] = False
            self.state["labels"] = {}

            def script3(argv, _ids=bad_ids, _orig=orig):
                out = _orig(argv)
                if isinstance(out, tuple) and out[0] == 0 and argv[1] == "inspect" \
                        and argv[argv.index("--format") + 1] == "{{json .}}":
                    import json as _json
                    data = _json.loads(out[1])
                    data["HostConfig"]["DeviceRequests"] = [
                        {"DeviceIDs": _ids}]
                    return (0, _json.dumps(data), "")
                return out

            runner.script = script3
            mgr = self.make_mgr(lease_state_dir=str(
                self.root / f"lease-state-dr-{bad_ids}"))
            mgr._runner = runner
            with self.assertRaises(EngineOpError) as cm:
                mgr.start("e_dr2", self.dspec(device={"uuid": GPU_A}))
            self.assertEqual(cm.exception.code, "pending_reclaim")

    def test_docker_holder_substitution_rejected(self):
        # 安全扫描②（§3.2 推送后）：首检 holder 不可变——二检 pid/start_time
        # 任一变更（容器重启换进程）= 同代终检失败，不悄悄接受替换进程
        runner = self.runner()
        orig = runner.script

        def script(argv, _orig=orig):
            out = _orig(argv)
            if isinstance(out, tuple) and out[0] == 0 and argv[1] == "inspect" \
                    and argv[argv.index("--format") + 1] == "{{json .}}":
                import json as _json
                data = _json.loads(out[1])
                n = sum(1 for c in runner.calls if c[1] == "inspect"
                        and "{{json .}}" in " ".join(c))
                if n >= 2:
                    # 二检：容器重启换 pid（首检 pid+1）
                    data["State"]["Pid"] = data["State"]["Pid"] + 1
                return (0, _json.dumps(data), "")
            return out

        runner.script = script
        mgr = self.make_mgr()
        mgr._runner = runner
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", self.dspec(device={"uuid": GPU_A}))
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertIn("更替", str(cm.exception))
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["state"], "pending_verify")

    def test_container_exit_leaves_evidence_immediately(self):
        # Mac 8194160325③：容器确证 State.Running=False → 立即留证
        #（exit_check 回调有界 inspect，不等满窗、不高频 docker）
        import time as _t
        self.state["container_died"] = True
        runner = self.runner()

        class _Unhealthy(_HealthyManager):
            def probe_health(self, spec, *, budget=None):
                return "unreachable"

        def prober():
            # phase-aware：run 后现场=容器 StatePid（本进程代称）+声明
            if not self.state["running"]:
                return []
            return [{"pid": os.getpid(), "uuid": GPU_A}]

        mgr = _Unhealthy(self.root, lease_state_dir=self.lease_dir,
                         occupancy_prober=prober, platform="linux")
        mgr._runner = runner
        t0 = _t.monotonic()
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", self.dspec(device={"uuid": GPU_A},
                                       ready_timeout=10))
        elapsed = _t.monotonic() - t0
        self.assertLess(elapsed, 8)                  # 不等满 10s 窗
        self.assertEqual(cm.exception.code, "pending_reclaim")
        row = host_leases.lookup(self.lease_dir, f"gpu:{GPU_A}")
        self.assertEqual(row["state"], "pending_verify")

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
            return [{"pid": os.getpid(), "uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}]
        mgr = _Unhealthy(self.root, lease_state_dir=self.lease_dir,
                         occupancy_prober=prober, platform="linux")
        mgr._runner = runner
        with self.assertRaises(EngineOpError) as cm:
            mgr.start("e1", self.dspec(device={"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}))
        self.assertEqual(cm.exception.code, "pending_reclaim")
        self.assertFalse(any(c[1] == "rm" for c in runner.calls))  # 容器保留
        row = host_leases.lookup(self.lease_dir, "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01")
        self.assertEqual(row["state"], "pending_verify")           # pre-commit 待核验
        self.assertNotIn("e1", mgr.store.read()["engines"])        # 未发布 entry


class OrphanConvergeManagedTest(unittest.TestCase):
    """R4b 停止条件票：孤儿卸载收敛命中受管对象 → failed/pending_reclaim
    （旧卸载破坏性路径不处置受管对象；声明/账本/租约保留，R4c 处置）。"""

    PID = "llm.stub-managed"

    def test_converge_managed_failed_pending_reclaim(self):
        from atlasfabric_gateway import config
        from atlasfabric_gateway import packs as packs_mod
        with TempRoot() as root:
            # 生产根由网关启动建好 data/ 与 config/；测试根自建（原子写
            # 不代建目录）
            (root / "data").mkdir(parents=True, exist_ok=True)
            (root / "config").mkdir(parents=True, exist_ok=True)
            spec_ = {"type": "generic", "models": ["stub-pack-model"],
                     "port": fresh_port(), "gpu_role": "none",
                     "launch": {"argv": ["x"]}}
            packs_mod.write_state(root, {self.PID: {
                "pack_id": self.PID, "status": "removing",
                "stage": "removing", "engine_spec": spec_}})
            view = config.read_engines(root)
            config.write_engines(root, {self.PID: spec_}, view["revision"])

            class _StubMgr:
                def is_managed_object(self, pid):
                    return True

                def stop(self, pid, spec):
                    raise AssertionError("受管对象不得走旧破坏性 stop")

                def managed_reclaim(self, pid, spec, *, actor,
                                    action="stop"):
                    # R4c-b⑥：verifier 不齐=pending_reclaim 409（统一面）
                    from atlasfabric_gateway.engines import EngineOpError
                    raise EngineOpError(
                        "受管回收 verifier 不齐——保留阻断",
                        code="pending_reclaim", http=409)

            actions = packs_mod.converge_orphan_uninstalls(root, _StubMgr())
            self.assertTrue(any("converged to failed" in a for a in actions),
                            actions)
            state = packs_mod.read_state(root)["packs"][self.PID]
            self.assertEqual(state["status"], "failed")
            self.assertEqual(state["error"], "pending_reclaim")
            self.assertIn(self.PID, config.read_engines(root)["engines"])

    def test_converge_managed_removed_pops_declaration(self):
        # ③5B：managed 成功=removed 且必须同时摘安装快照对应声明（CAS 写
        # 成功后才落 removed）；action=uninstall 与正常 stop 保声明区分
        from atlasfabric_gateway import config
        from atlasfabric_gateway import packs as packs_mod
        with TempRoot() as root:
            (root / "data").mkdir(parents=True, exist_ok=True)
            (root / "config").mkdir(parents=True, exist_ok=True)
            spec_ = {"type": "generic", "models": ["stub-pack-model"],
                     "port": fresh_port(), "gpu_role": "none",
                     "launch": {"argv": ["x"]}}
            packs_mod.write_state(root, {self.PID: {
                "pack_id": self.PID, "status": "removing",
                "stage": "removing", "engine_spec": spec_}})
            view = config.read_engines(root)
            config.write_engines(root, {self.PID: spec_}, view["revision"])
            seen = {}

            class _StubMgr:
                def is_managed_object(self, pid):
                    return True

                def stop(self, pid, spec):
                    raise AssertionError("受管对象不得走旧破坏性 stop")

                def managed_reclaim(self, pid, spec, *, actor,
                                    action="stop"):
                    seen["action"] = action
                    seen["actor"] = actor
                    return {"handled": True, "status": "stopped"}

            actions = packs_mod.converge_orphan_uninstalls(root, _StubMgr())
            self.assertTrue(any("converged to removed" in a for a in actions),
                            actions)
            self.assertEqual(seen["action"], "uninstall",
                             "卸载收敛须以 action=uninstall 区分正常 stop")
            self.assertNotIn(self.PID,
                             config.read_engines(root)["engines"])
            state = packs_mod.read_state(root)["packs"][self.PID]
            self.assertEqual(state["status"], "removed")


if __name__ == "__main__":
    unittest.main()
