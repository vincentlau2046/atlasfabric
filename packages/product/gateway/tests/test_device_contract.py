# 本地推理 P1（0.1.70）R4a：设备/持有者/回收证据契约（整体层 8179669896 六边界
# + F4 comment-8179641916，分段裁决）。纯契约与失败关闭负例——**零接线**：
# 不接发射/回收路径、不改存量 legacy 引擎语义（R4b/R4c 按段送审）。
# 定形点：
# ①资源键=spec 声明的设备身份（uuid 直declared/index 解析一次同键）；无声明
#   **不得默认首卡**（负例：GPU 宿主上无声明 → None，探测零发起）；
# ②显式 selector 贯穿：spec fingerprint 含设备声明（改设备即改指纹）、发射
#   argv/env 含同键 selector（binding_in_launch 失败关闭）；
# ③holder 双核=PID+系统启动时间（复用→unknown；缺省 PID-only 不构成完整证据）；
# ④容器身份=ID+受管标签（实例/运行代）+端口，缺任一/mismatch → unknown；
# ⑤回收=旧实例退出与资源可用**两独立证据同时成立**（单探针不足）；
# ⑥生产缺省路径禁回收（注入 exited 也不删行；测试 seam=显式 allow_reclaim）。
import os
import unittest
from unittest import mock

from atlasfabric_gateway import device_contract as dc
from atlasfabric_gateway.engines import _spec_fp


class _Base(unittest.TestCase):
    pass


class SpecDeviceKeyTest(_Base):
    def test_uuid_declaration_derives_key_without_probe(self):
        calls = []

        def run(argv, **kw):
            calls.append(argv)
            raise AssertionError("uuid 直声明不得探测")

        r = dc.spec_device_key(
            {"device": {"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}},
            runner=run, platform="linux")
        self.assertEqual(
            r, {"key": "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01",
                "reason": "declared_uuid",
                "normalized": {"selector": "uuid",
                               "uuid": "GPU-12345678-abcd-ef01-2345-"
                                       "6789abcdef01"}})
        self.assertEqual(calls, [])

    def test_index_declaration_resolves_via_single_probe(self):
        calls = []

        def run(argv, **kw):
            calls.append(list(argv))
            class _R:
                returncode = 0
                stdout = ("0, GPU-12345678-abcd-ef01-2345-6789abcdef01\n"
                          "1, GPU-22345678-abcd-ef01-2345-6789abcdef02\n")
            return _R()

        r = dc.spec_device_key({"device": {"index": 1}}, runner=run,
                        platform="linux")
        self.assertEqual(
            r, {"key": "gpu:GPU-22345678-abcd-ef01-2345-6789abcdef02",
                "reason": "declared_index_resolved",
                "normalized": {
                    "selector": "index",
                    "uuid": "GPU-22345678-abcd-ef01-2345-6789abcdef02",
                    "declared_index": 1}})
        self.assertEqual(len(calls), 1)
        self.assertIn("--query-gpu=index,uuid", calls[0])
        self.assertIn("--format=csv,noheader", calls[0])

    def test_duplicate_index_rows_unknown(self):
        # 重名（同 index 多条稳定记录）→ unknown 拒发射（F4 增补）
        def run(argv, **kw):
            class _R:
                returncode = 0
                stdout = ("0, GPU-12345678-abcd-ef01-2345-6789abcdef01\n"
                          "1, GPU-22345678-abcd-ef01-2345-6789abcdef02\n"
                          "1, GPU-32345678-abcd-ef01-2345-6789abcdef03\n")
            return _R()

        r = dc.spec_device_key({"device": {"index": 1}}, runner=run,
                        platform="linux")
        self.assertIsNone(r["key"])
        self.assertEqual(r["reason"], "index_ambiguous")

    def test_index_unresolvable_fail_closed(self):
        def run(argv, **kw):
            class _R:
                returncode = 1
                stdout = ""
            return _R()

        r = dc.spec_device_key({"device": {"index": 3}}, runner=run,
                        platform="linux")
        self.assertIsNone(r["key"])
        self.assertEqual(r["reason"], "index_unresolved")

    def test_index_resolved_uuid_must_pass_same_whitelist(self):
        # F4 R4b 增补：index 查询返回的 UUID 走同一白名单——nvidia-smi 返回
        # 非 canonical 形（如 MIG 标识）不得入键，失败关闭拒发射
        def run(argv, **kw):
            class _R:
                returncode = 0
                stdout = ("1, MIG-GPU-12345678-abcd-ef01-2345-"
                          "6789abcdef01/1/0\n")
            return _R()

        r = dc.spec_device_key({"device": {"index": 1}}, runner=run,
                        platform="linux")
        self.assertIsNone(r["key"])
        self.assertEqual(r["reason"], "index_unresolved")

    def test_uuid_declaration_pronoun_and_noncanonical_rejected(self):
        # 票④负例矩阵：代词（all/0/void）与非 canonical 形均 malformed——
        # CUDA_VISIBLE_DEVICES=all 可把整宿主 GPU 绑进一份租约
        for bad in ("all", "0", "void", "GPU-aaaa-1111",
                    "MIG-GPU-12345678-abcd-ef01-2345-6789abcdef01/1/0",
                    "gpu:GPU-12345678-abcd-ef01-2345-6789abcdef01",
                    "GPU-12345678-abcd-ef01-2345"):
            r = dc.spec_device_key({"device": {"uuid": bad}},
                        platform="linux")
            self.assertIsNone(r["key"], bad)
            self.assertEqual(r["reason"], "malformed_declaration", bad)

    def test_uuid_declaration_canonicalized_lowercase(self):
        # 8188515400①（实机 nvidia-smi 实出小写 hex）：声明 canonicalize=
        # GPU- 前缀保留+hex 全小写——键/normalized 统一；白名单仍收混合
        # 大小写输入
        r = dc.spec_device_key(
            {"device": {"uuid": "GPU-ABCDEF01-2345-5678-9ABC-DEF012345678"}},
            platform="linux")
        self.assertEqual(
            r, {"key": "gpu:GPU-abcdef01-2345-5678-9abc-def012345678",
                "reason": "declared_uuid",
                "normalized": {
                    "selector": "uuid",
                    "uuid": "GPU-abcdef01-2345-5678-9abc-def012345678"}})

    def test_uuid_declaration_canonical_forms_accepted(self):
        # 白名单正例：canonical 8-4-4-4-12 hex、大小写 hex、首尾空白容忍
        for good in ("GPU-12345678-abcd-ef01-2345-6789abcdef01",
                     "GPU-ABCDEF01-2345-5678-9ABC-DEF012345678",
                     "  GPU-12345678-abcd-ef01-2345-6789abcdef01  "):
            r = dc.spec_device_key({"device": {"uuid": good}},
                        platform="linux")
            self.assertEqual(r["reason"], "declared_uuid", good)
            # 8188515400①：键=canonical 形（GPU- 前缀保留+hex 全小写）
            self.assertEqual(r["key"], "gpu:" +
                             dc.canonicalize_device_uuid(good.strip()), good)

    def test_darwin_device_declaration_unsupported(self):
        # Mac 票 8184409413：darwin 上 uuid/index 声明不进受管链——显式
        # unsupported 失败关闭（白名单/探测之前），不宣称 Mac 受管发射已通；
        # engines 白名单消费面将该 reason 拒发射（不落 legacy）
        for decl in ({"uuid": "GPU-12345678-abcd-ef01-2345-6789abcdef01"},
                     {"index": 0}):
            r = dc.spec_device_key({"device": decl}, platform="darwin")
            self.assertIsNone(r["key"], decl)
            self.assertEqual(r["reason"],
                             "device_selector_unsupported_on_darwin", decl)
            self.assertIsNone(r["normalized"], decl)

    def test_darwin_no_declaration_legacy_unchanged(self):
        # 无声明 legacy 逐字不变（darwin 同）：零探测、no_device_declaration
        calls = []

        def run(argv, **kw):
            calls.append(argv)
            raise AssertionError("无声明不得探测")

        r = dc.spec_device_key({"type": "vllm"}, runner=run,
                               platform="darwin")
        self.assertEqual(r["reason"], "no_device_declaration")
        self.assertEqual(calls, [])

    def test_no_declaration_must_not_default_first_card(self):
        # 首卡反例（F4：首卡 RED 保留为「不得默认」负例）——GPU 宿主上无声明
        # 不得自动选卡：探测零发起、键 None
        calls = []

        def run(argv, **kw):
            calls.append(argv)
            class _R:
                returncode = 0
                stdout = ("0, GPU-12345678-abcd-ef01-2345-6789abcdef01\n")
            return _R()

        r = dc.spec_device_key({"type": "vllm"}, runner=run,
                        platform="linux")
        self.assertIsNone(r["key"])
        self.assertEqual(r["reason"], "no_device_declaration")
        self.assertEqual(calls, [])

    def test_malformed_spec_fail_closed(self):
        for bad in (None, {}, {"device": None}, {"device": "GPU-x"},
                    {"device": {"uuid": ""}}, {"device": {"index": "0"}},
                    {"device": {"index": True}}, {"device": {}}):
            r = dc.spec_device_key(bad, runner=lambda a, **k: None,
                        platform="linux")
            self.assertIsNone(r["key"], bad)
            self.assertTrue(r["reason"], bad)

    def test_normalized_shape_feeds_fingerprint(self):
        # 指纹含规范化 selector 类型与值：同 spec 不同解析结果归一后互异
        base = {"type": "vllm", "port": 9201,
                "device": {"index": 1}}

        def run_a(argv, **kw):
            class _R:
                returncode = 0
                stdout = "1, GPU-12345678-abcd-ef01-2345-6789abcdef01\n"
            return _R()

        def run_b(argv, **kw):
            class _R:
                returncode = 0
                stdout = "1, GPU-22345678-abcd-ef01-2345-6789abcdef02\n"
            return _R()

        na = dc.spec_device_key(base, runner=run_a,
                        platform="linux")["normalized"]
        nb = dc.spec_device_key(base, runner=run_b,
                        platform="linux")["normalized"]
        self.assertNotEqual(_spec_fp(na), _spec_fp(nb))   # 类型+值均入指纹
        self.assertEqual(na["selector"], "index")
        self.assertEqual(na["declared_index"], 1)

    def test_unified_memory_domain_constant(self):
        # darwin 单一资源域固定键（R4b 发射接线消费）
        self.assertEqual(dc.UNIFIED_MEMORY_DOMAIN, "darwin-unified-memory")


    def test_binding_carrier_case_insensitive(self):
        # 8188515400①：载体比较 casefold——用户 env 大写同卡 + canonical
        # 键（小写 hex）=bound，不得误断链
        self.assertTrue(dc.binding_in_launch(
            ["llama-server"],
            {"CUDA_VISIBLE_DEVICES": "GPU-ABCDEF01-2345-5678-9ABC-DEF012345678"},
            "gpu:GPU-abcdef01-2345-5678-9abc-def012345678"))
        self.assertTrue(dc.binding_verdict(
            ["docker", "run", "--gpus",
             "device=GPU-ABCDEF01-2345-5678-9ABC-DEF012345678"], None,
            "gpu:GPU-abcdef01-2345-5678-9abc-def012345678",
            form="docker")["binding"] == "bound")
        # 他卡仍断链（casefold 不是放行）
        self.assertFalse(dc.binding_in_launch(
            ["llama-server"],
            {"CUDA_VISIBLE_DEVICES": "GPU-FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF"},
            "gpu:GPU-abcdef01-2345-5678-9abc-def012345678"))


class StatStartTimeTest(_Base):
    """Mac 票 8184409413 阻塞①：平台感知 stat reader——Linux /proc 字段 22、
    darwin `ps -o lstart=`（本地墙钟 → epoch 秒）；单一事实源供发射记账与
    holder 双核共用；测试注入 runner/platform，不依赖真机 /proc。"""

    def test_parse_proc_stat_pure(self):
        # Linux 解析纯函数：comm 含空格/括号仍按字段 22 取 starttime
        # （rpartition(')') 后字段 3..22 共 20 项，starttime=fields[19]）
        line = ("42 (llama-ser) 1 1 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0"
                " 12345 0 0")
        self.assertAlmostEqual(dc._parse_proc_stat(line, 100.0), 123.45)
        self.assertIsNone(dc._parse_proc_stat("42 (x) short", 100.0))
        self.assertIsNone(dc._parse_proc_stat("42 (x) a b", 0))

    def test_darwin_lstart_to_epoch(self):
        from datetime import datetime

        seen = {}

        def run(argv, **kw):
            seen.update(kw)
            self.assertEqual(argv[:3], ["ps", "-p", "42"])
            self.assertIn("lstart=", " ".join(argv))
            class _R:
                returncode = 0
                stdout = "Mon Dec 29 10:23:45 2026\n"
            return _R()

        v = dc.stat_start_time(42, platform="darwin", runner=run)
        self.assertAlmostEqual(
            v, datetime(2026, 12, 29, 10, 23, 45).timestamp(), places=0)
        # 整体层 8185042524：lstart 文本格式钉 LC_ALL=C（locale 漂移会打断
        # strptime）；PID 形 + 显式列形
        self.assertEqual((seen.get("env") or {}).get("LC_ALL"), "C")

    def test_darwin_lstart_day_space_padded(self):
        from datetime import datetime

        def run(argv, **kw):
            class _R:
                returncode = 0
                stdout = "Fri Dec  4 08:00:01 2026\n"
            return _R()

        v = dc.stat_start_time(7, platform="darwin", runner=run)
        self.assertAlmostEqual(
            v, datetime(2026, 12, 4, 8, 0, 1).timestamp(), places=0)

    def test_darwin_failures_none(self):
        # 非零 rc / 空输出 / 畸形 / 探测异常 → None（unknown 不猜）
        class _R:
            def __init__(self, rc, out):
                self.returncode, self.stdout = rc, out

        for run in (lambda a, **k: _R(1, ""),
                    lambda a, **k: _R(0, ""),
                    lambda a, **k: _R(0, "not-a-date\n"),
                    lambda a, **k: (_ for _ in ()).throw(OSError("boom"))):
            self.assertIsNone(dc.stat_start_time(42, platform="darwin",
                                                 runner=run))

    def test_stat_start_time_pid_shape_guard(self):
        # Mac 票 8185168657：PID 形白名单先行（复用 holder 形——非 bool int
        # ∈ [1, _PID_MAX]）——bool/非 int/越界一律 None 且 runner 零调用
        #（不探测 init/任意调用面）
        def run(argv, **kw):
            raise AssertionError(f"runner 不得被调用: {argv}")

        for bad in (True, False, "42", 0, -1, 1.5, None,
                    dc._PID_MAX + 1):
            self.assertIsNone(dc.stat_start_time(
                bad, platform="darwin", runner=run), bad)
            self.assertIsNone(dc.stat_start_time(
                bad, platform="linux", runner=run), bad)
        # 边界内到达 runner：1 与 _PID_MAX（darwin 注入面）
        for good in (1, dc._PID_MAX):
            def run2(argv, **kw):
                class _R:
                    returncode = 0
                    stdout = "Mon Dec 29 10:00:00 2026\n"
                return _R()
            self.assertIsNotNone(dc.stat_start_time(
                good, platform="darwin", runner=run2), good)

    def test_platform_dispatch(self):
        # 分派：linux 走 /proc 面、darwin 走 lstart 面（互不串）、未知平台 None
        calls = []

        class _R:
            def __init__(self, rc, out):
                self.returncode, self.stdout = rc, out

        def fake_linux(pid):
            calls.append(("linux", pid))
            return 55.0

        def run(argv, **kw):
            return _R(0, "Mon Dec 29 10:00:00 2026\n")

        orig = dc._default_stat_start_time
        dc._default_stat_start_time = fake_linux
        try:
            self.assertAlmostEqual(
                dc.stat_start_time(42, platform="linux"), 55.0)
            self.assertEqual(calls, [("linux", 42)])
            v = dc.stat_start_time(42, platform="darwin", runner=run)
            self.assertGreater(v, 1_700_000_000)   # epoch 形
            self.assertEqual(calls, [("linux", 42)])   # darwin 不碰 /proc 面
            self.assertIsNone(dc.stat_start_time(42, platform="win32"))
            self.assertIsNone(dc.stat_start_time(42, platform="darwin",
                                                 runner=lambda a, **k: _R(1, "")))
        finally:
            dc._default_stat_start_time = orig


class SelectorThreadingTest(_Base):
    def test_fingerprint_carries_device_declaration(self):
        # 设备/指纹同键：改设备声明即改指纹（spec_fp 哈希全 spec）
        base = {"type": "vllm", "port": 9201}
        a = {**base, "device": {"uuid": "GPU-aaaa"}}
        b = {**base, "device": {"uuid": "GPU-bbbb"}}
        self.assertNotEqual(_spec_fp(a), _spec_fp(b))
        self.assertNotEqual(_spec_fp(a), _spec_fp(base))

    def test_selector_value_projects_bare_uuid(self):
        # F4 R4b 钉①：gpu: 前缀仅内部资源键——carrier 投影裸 UUID
        self.assertEqual(dc.selector_value("gpu:GPU-aaaa-1111"),
                         "GPU-aaaa-1111")
        self.assertIsNone(dc.selector_value(dc.UNIFIED_MEMORY_DOMAIN))
        self.assertEqual(dc.selector_value("GPU-raw"), "GPU-raw")

    def test_binding_in_launch_docker_form(self):
        key = "gpu:GPU-aaaa-1111"           # 内部键形
        raw = "GPU-aaaa-1111"               # carrier 裸值（投影）
        self.assertTrue(dc.binding_in_launch(
            ["docker", "run", "--gpus", f"device={raw}", "-d"], None, key))
        self.assertTrue(dc.binding_in_launch(
            ["docker", "run", f"--gpus=device={raw}", "-d"], None, key))

    def test_binding_in_launch_env_form(self):
        key = "gpu:GPU-aaaa-1111"
        self.assertTrue(dc.binding_in_launch(
            ["llama-server"], {"CUDA_VISIBLE_DEVICES": "GPU-aaaa-1111"},
            key))

    def test_binding_missing_or_mismatch_fail_closed(self):
        key = "gpu:GPU-aaaa-1111"
        # selector 缺失/错设备/首卡代替 → False
        self.assertFalse(dc.binding_in_launch(
            ["docker", "run", "--gpus", "all", "-d"], None, key))
        self.assertFalse(dc.binding_in_launch(
            ["docker", "run", "--gpus", "device=GPU-bbbb", "-d"], None,
            key))
        self.assertFalse(dc.binding_in_launch(
            ["llama-server"], {"CUDA_VISIBLE_DEVICES": "0"}, key))
        self.assertFalse(dc.binding_in_launch(["llama-server"], None, key))
        self.assertFalse(dc.binding_in_launch(None, None, key))


class BindingVerdictCarrierTest(_Base):
    """Mac 设计票 8179757548 + F4 R4b 钉②：per-engine 证据载体/比对字段/
    断链判据+**权威面分形**——docker 形权威=argv --gpus（容器内
    NVIDIA_VISIBLE_DEVICES 由 runtime 注入序号属合法共现，不断链；但
    nvd 意图载体在而 --gpus 缺=断链）；进程形权威=CUDA_VISIBLE_DEVICES。
    载体错键/语义代词（all/void/裸序号/他设备）=断链；零载体=unverifiable。"""

    _key = "gpu:GPU-aaaa-1111"
    _raw = "GPU-aaaa-1111"

    def test_bound_via_each_carrier(self):
        k, raw = self._key, self._raw
        self.assertEqual(dc.binding_verdict(
            ["docker", "run", "--gpus", f"device={raw}"], None, k),
            {"binding": "bound", "carriers": ["docker_gpus"]})
        self.assertEqual(dc.binding_verdict(
            None, {"CUDA_VISIBLE_DEVICES": raw}, k),
            {"binding": "bound", "carriers": ["cuda_visible_devices"]})

    def test_docker_runtime_ordinal_coexistence_is_legal(self):
        # F4 钉②：docker --gpus 已绑 UUID + 容器内 NVIDIA_VISIBLE_DEVICES=0
        # （runtime 注入）→ bound，不得误判错键
        v = dc.binding_verdict(
            ["docker", "run", "--gpus", f"device={self._raw}"],
            {"NVIDIA_VISIBLE_DEVICES": "0"}, self._key)
        self.assertEqual(v["binding"], "bound")
        self.assertIn("docker_gpus", v["carriers"])

    def test_nvidia_visible_devices_intent_without_docker_gpus_broken(self):
        # nvd 意图载体在而 --gpus 缺 → 断链（GPU 绑定意图无独占绑定）
        v = dc.binding_verdict(["docker", "run", "-d"],
                               {"NVIDIA_VISIBLE_DEVICES": "all"}, self._key)
        self.assertEqual(v["binding"], "broken")
        v = dc.binding_verdict(["llama-server"],
                               {"NVIDIA_VISIBLE_DEVICES": self._raw},
                               self._key)
        self.assertEqual(v["binding"], "broken")   # 进程形 nvd 非权威面

    def test_broken_carrier_semantic_placeholders(self):
        k, raw = self._key, self._raw
        for argv, env in (
                (["docker", "run", "--gpus", "all"], None),      # 代词
                (["docker", "run", "--gpus", "device=GPU-bbbb"], None),
                (None, {"CUDA_VISIBLE_DEVICES": "0"}),           # 裸序号
                (None, {"CUDA_VISIBLE_DEVICES": "GPU-bbbb"}),
                (None, {"CUDA_VISIBLE_DEVICES": f"gpu:{k.split(':', 1)[1]}"}),
        ):
            v = dc.binding_verdict(argv, env, k)
            self.assertEqual(v["binding"], "broken", (argv, env))
            self.assertTrue(v["carriers"], (argv, env))

    def test_no_carrier_unverifiable(self):
        v = dc.binding_verdict(["llama-server"], None, self._key)
        self.assertEqual(v, {"binding": "unverifiable", "carriers": []})
        v = dc.binding_verdict(None, {"OTHER": "x"}, self._key)
        self.assertEqual(v["binding"], "unverifiable")

    def test_binding_in_launch_wraps_bound_only(self):
        k, raw = self._key, self._raw
        self.assertTrue(dc.binding_in_launch(
            ["docker", "run", "--gpus", f"device={raw}"], None, k))
        self.assertFalse(dc.binding_in_launch(
            ["docker", "run", "--gpus", "all"], None, k))     # broken≠bound
        self.assertFalse(dc.binding_in_launch(
            ["llama-server"], None, k))                        # unverifiable


class ExternalOccupancyTest(_Base):
    """Mac 设计票 8179757548：无受管行但 legacy/external compute 占卡——
    分配与回收都拒绝（occupied）；空观测=clear；观测失败=unknown。"""

    def test_external_compute_pid_occupied(self):
        v = dc.external_occupancy_verdict(
            {"compute_pids": [4242, 9999], "managed_pids": [4242]})
        self.assertEqual(v, "occupied")     # 9999 非受管
        v = dc.external_occupancy_verdict(
            {"compute_pids": [4242], "managed_pids": [4242]})
        self.assertEqual(v, "clear")

    def test_no_managed_row_external_pid_still_occupied(self):
        v = dc.external_occupancy_verdict(
            {"compute_pids": [7777], "managed_pids": []})
        self.assertEqual(v, "occupied")     # 无受管行不豁免

    def test_unobservable_unknown(self):
        self.assertEqual(dc.external_occupancy_verdict(
            {"compute_pids": None, "managed_pids": [4242]}), "unknown")
        self.assertEqual(dc.external_occupancy_verdict(
            {"managed_pids": [4242]}), "unknown")

    def test_malformed_managed_pids_never_silent_empty(self):
        # R4a 票②：managed_pids 非 list/tuple/含畸形项=形状非法即 unknown
        # ——compute=[] 也不得 clear（吞掉畸形观测）
        for mp in (4242, None, "4242", [4242, "x"], [True], {"p": 1}):
            self.assertEqual(dc.external_occupancy_verdict(
                {"compute_pids": [], "managed_pids": mp}), "unknown", mp)
            self.assertEqual(dc.external_occupancy_verdict(
                {"compute_pids": [7777], "managed_pids": mp}), "unknown", mp)


class HolderDualCoreTest(_Base):
    def test_alive_when_pid_and_start_time_match(self):
        v = dc.holder_verdict(4242, 999.0,
                              exists=lambda p: True,
                              stat_reader=lambda p: 999.0)
        self.assertEqual(v, "alive")

    def test_pid_reuse_is_unknown_not_occupied(self):
        # 同 PID 异 start_time → unknown（不构成占用/回收证据）
        v = dc.holder_verdict(4242, 999.0,
                              exists=lambda p: True,
                              stat_reader=lambda p: 1234.0)
        self.assertEqual(v, "unknown")

    def test_pid_gone_exited(self):
        v = dc.holder_verdict(4242, 999.0,
                              exists=lambda p: False,
                              stat_reader=lambda p: None)
        self.assertEqual(v, "exited")

    def test_unreadable_or_probe_unknown_fail_closed(self):
        self.assertEqual(dc.holder_verdict(4242, 999.0,
                                           exists=lambda p: None,
                                           stat_reader=lambda p: 999.0),
                         "unknown")
        self.assertEqual(dc.holder_verdict(4242, 999.0,
                                           exists=lambda p: True,
                                           stat_reader=lambda p: None),
                         "unknown")

    def test_malformed_holder_fail_closed(self):
        for bad in ((0, 1.0), (-1, 1.0), (2 ** 40, 1.0), (4242, -5),
                    (4242, float("nan")), (4242, 10 ** 13)):
            self.assertEqual(dc.holder_verdict(bad[0], bad[1],
                                               exists=lambda p: True,
                                               stat_reader=lambda p: 999.0),
                             "unknown", bad)


class ContainerIdentityTest(_Base):
    _labels = {"af.managed": "1", "af.instance": "inst-a",
               "af.generation": "3"}

    def test_verified_full_shape(self):
        v = dc.container_verdict("abc123def", self._labels, 9201,
                                 expect_instance="inst-a",
                                 expect_generation=3, expect_port=9201)
        self.assertEqual(v, "verified")

    def test_label_mismatch_orphan_unknown(self):
        # 容器孤儿负例：标签不符 → unknown 零信任
        v = dc.container_verdict("abc123def",
                                 {"af.managed": "1",
                                  "af.instance": "inst-OTHER",
                                  "af.generation": "3"},
                                 9201, expect_instance="inst-a",
                                 expect_generation=3, expect_port=9201)
        self.assertEqual(v, "unknown")

    def test_port_mismatch_unknown(self):
        # R4a 票①：端口仅形状无比对=同 labels 任意端口 verified——修后
        # expect_port 比对，错端口/缺 expect → unknown
        expect = {"expect_instance": "inst-a", "expect_generation": 3}
        self.assertEqual(dc.container_verdict("abc123def", self._labels,
                                              9300, expect_port=9201,
                                              **expect), "unknown")
        self.assertEqual(dc.container_verdict("abc123def", self._labels,
                                              9201, **expect), "unknown")

    def test_missing_dimension_unknown(self):
        expect = {"expect_instance": "inst-a", "expect_generation": 3,
                  "expect_port": 9201}
        self.assertEqual(dc.container_verdict(None, self._labels, 9201,
                                              **expect), "unknown")
        self.assertEqual(dc.container_verdict("abc123def", {}, 9201,
                                              **expect), "unknown")
        self.assertEqual(dc.container_verdict("abc123def", self._labels,
                                              None, **expect), "unknown")
        self.assertEqual(dc.container_verdict("abc123def", self._labels,
                                              9201,
                                              expect_instance=None,
                                              expect_generation=3,
                                              expect_port=9201),
                         "unknown")


class ResourceAvailableVerdictTest(_Base):
    """R4c-a 修复①（8200220493）：结构化观测+source 身份——任意两布尔键
    不得判 available；同源改键名不得通过。"""

    def test_available_requires_two_sourced_probes_agreeing(self):
        self.assertEqual(dc.resource_available_verdict(
            [{"source": "port_check", "free": True},
             {"source": "proc_scan", "free": True}]), "available")
        self.assertEqual(dc.resource_available_verdict(
            [{"source": "port_check", "free": True},
             {"source": "proc_scan", "free": None}]), "unknown")  # 读取失败
        self.assertEqual(dc.resource_available_verdict(
            [{"source": "port_check", "free": False},
             {"source": "proc_scan", "free": True}]), "occupied")

    def test_source_identity_required(self):
        # 缺 source/空 source/source 重复/非 dict 项 → unknown
        self.assertEqual(dc.resource_available_verdict(
            [{"free": True}, {"source": "b", "free": True}]), "unknown")
        self.assertEqual(dc.resource_available_verdict(
            [{"source": "", "free": True},
             {"source": "b", "free": True}]), "unknown")
        self.assertEqual(dc.resource_available_verdict(
            [{"source": "same", "free": True},
             {"source": "same", "free": True}]), "unknown")  # 同源重复
        self.assertEqual(dc.resource_available_verdict(
            [{"source": "a", "free": True}, "not-a-dict"]), "unknown")
        self.assertEqual(dc.resource_available_verdict(
            [{"source": "a", "free": True},
             {"source": "b", "free": "yes"}]), "unknown")     # free 非 bool

    def test_source_normalized_alias_not_distinct(self):
        # R4c-a 复核③：strip 归一判重——空白别名不得伪装异源
        self.assertEqual(dc.resource_available_verdict(
            [{"source": "same", "free": True},
             {"source": " same ", "free": True}]), "unknown")
        self.assertEqual(dc.resource_available_verdict(
            [{"source": "same", "free": True},
             {"source": "  same", "free": True}]), "unknown")

    def test_single_probe_definite_false_is_occupied(self):
        # 整体层第三头票（8201986072）：单探针确定 False → occupied
        #（False 采集先于数量归并——数量门不得吞 False）
        self.assertEqual(dc.resource_available_verdict(
            [{"source": "only", "free": False}]), "occupied")

    def test_definite_false_collected_before_shape_merge(self):
        # R4c-a 复核④：确定 False 完整采集先于 source/shape unknown 归并
        #（重复 source 不得提前吞 False；False 前/后×重复×None 交叉）
        for probes in (
                [{"source": "same", "free": False},
                 {"source": "same", "free": True}],
                [{"source": "same", "free": True},
                 {"source": "same", "free": False}],
                [{"source": "same", "free": False},
                 {"source": "same", "free": None}],
                [{"source": "a", "free": False}, "not-a-dict"]):
            self.assertEqual(dc.resource_available_verdict(probes),
                             "occupied", probes)

    def test_arbitrary_bool_keys_no_longer_available(self):
        # 旧 dict 形（任意布尔键）不再构成证据；单源/非列表同拒
        self.assertEqual(dc.resource_available_verdict(
            {"a": True, "b": True}), "unknown")
        self.assertEqual(dc.resource_available_verdict(
            [{"source": "only_one", "free": True}]), "unknown")
        self.assertEqual(dc.resource_available_verdict(None), "unknown")

    def test_definite_false_takes_precedence_over_unknown(self):
        # R4a 票③：确定 False=occupied 先于 unknown（与文档一致）
        self.assertEqual(dc.resource_available_verdict(
            [{"source": "port_check", "free": False},
             {"source": "proc_scan", "free": None}]), "occupied")


class ReclaimVerdictTest(_Base):
    def test_reclaim_requires_triple_independent_evidence(self):
        # R4c-a（§2 定形）：holder.exited ∧ resource.clear ∧ identity.match
        # 三独立证据同时成立才 reclaimable；reasons 逐项可见
        ok = {"verdict": "reclaimable", "reasons": []}
        r = dc.reclaim_verdict(
            holder={"verdict": "exited", "detail": ""},
            resource={"occupancy": "clear", "available": "available"},
            identity={"verdict": "match", "detail": ""})
        self.assertEqual(r["verdict"], "reclaimable", r)
        self.assertEqual(r["reasons"], [])
        for holder, resource, identity in (
                ({"verdict": "alive"}, {"occupancy": "clear",
                                        "available": "available"},
                 {"verdict": "match"}),
                ({"verdict": "exited"}, {"occupancy": "unknown",
                                         "available": "available"},
                 {"verdict": "match"}),
                ({"verdict": "exited"}, {"occupancy": "clear",
                                         "available": "unknown"},
                 {"verdict": "match"}),
                ({"verdict": "exited"}, {"occupancy": "clear",
                                         "available": "available"},
                 {"verdict": "unknown"}),
                ({"verdict": "invalid"}, {"occupancy": "clear",
                                          "available": "available"},
                 {"verdict": "match"})):
            r = dc.reclaim_verdict(holder=holder, resource=resource,
                                   identity=identity)
            self.assertEqual(r["verdict"], "unknown",
                             (holder, resource, identity))
            self.assertTrue(r["reasons"])

    def test_resource_false_precedes_unknown(self):
        # R4c-a：resource 任一确定 False → occupied（先于 unknown reasons）
        r = dc.reclaim_verdict(
            holder={"verdict": "exited"},
            resource={"occupancy": "clear", "available": "occupied"},
            identity={"verdict": "match"})
        self.assertEqual(r["verdict"], "unknown")
        self.assertTrue(any("occupied" in x for x in r["reasons"]), r)

    def test_identity_helper_exact_match_required(self):
        # R4c-a 修复②：白名单形状门——进程五键/容器五键恰合+逐键类型
        # 严格+非空才 match；unrelated 相同键/全 None/类型漂移一律 unknown
        proc = {"instance_id": "i1", "generation": 2,
                "device_key": "gpu:GPU-A", "port": 9201,
                "config_fingerprint": "0123456789abcdef"}
        self.assertEqual(dc.reclaim_identity_verdict(proc, dict(proc)),
                         "match")
        self.assertEqual(dc.reclaim_identity_verdict(
            proc, {**proc, "generation": 3}), "unknown")
        self.assertEqual(dc.reclaim_identity_verdict(
            proc, {k: proc[k] for k in list(proc)[:-1]}), "unknown")  # 缺键
        self.assertEqual(dc.reclaim_identity_verdict(
            proc, {**proc, "extra": 1}), "unknown")                   # 未知键
        self.assertEqual(dc.reclaim_identity_verdict(
            {"unrelated": "same"}, {"unrelated": "same"}), "unknown")
        self.assertEqual(dc.reclaim_identity_verdict(
            proc, {**proc, "generation": None}), "unknown")           # None 值
        self.assertEqual(dc.reclaim_identity_verdict(
            proc, {**proc, "generation": 2.0}), "unknown")            # 类型漂移
        self.assertEqual(dc.reclaim_identity_verdict(
            proc, {**proc, "port": True}), "unknown")                 # bool
        self.assertEqual(dc.reclaim_identity_verdict(proc, None),
                         "unknown")
        # 容器形五键
        cont = {"container_id": "a" * 64, "instance_id": "i1",
                "generation": 1, "port": 9201,
                "device_id": "GPU-12345678-abcd-ef01-2345-6789abcdef01"}
        self.assertEqual(dc.reclaim_identity_verdict(cont, dict(cont)),
                         "match")
        self.assertEqual(dc.reclaim_identity_verdict(
            proc, cont), "unknown")                       # 跨形键集拒

    def test_production_default_never_reclaims_even_injected_exited(self):
        # 生产禁注入 exited：allow_reclaim 缺省 False——即便上游证据齐备也
        # 不删行（R4b 过渡闸形不变；完整 verifier 生产接线归 R4c-b）
        r = dc.default_reclaim_guard("exited", "available")
        self.assertEqual(r["decision"], "unknown")
        self.assertEqual(r["reason"], "production_verifier_incomplete")


class ProductionDefaultGuardTest(_Base):
    def test_production_default_never_reclaims_even_injected_exited(self):
        # 生产禁注入 exited：allow_reclaim 缺省 False——即便上游证据齐备也
        # 不删行（完整 verifier 就位前生产 reconcile 只许 unknown/保留阻断）
        r = dc.default_reclaim_guard("exited", "available")
        self.assertEqual(r["decision"], "unknown")
        self.assertEqual(r["reason"], "production_verifier_incomplete")

    def test_explicit_seam_allows_composition_for_tests(self):
        r = dc.default_reclaim_guard("exited", "available", allow_reclaim=True)
        self.assertEqual(r["decision"], "reclaimed")


if __name__ == "__main__":
    unittest.main()
