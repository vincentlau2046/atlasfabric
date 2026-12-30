# 能力包线契约（0.1.5 P3 Step 2+3）：/admin/packs/* 逐字段对照 console schema.ts
# + 桥（install → engines.json spec CAS / uninstall → 移除）。
import json
import os
import signal
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from atlasfabric_gateway import packs as packs_mod

from tests._harness import GatewayFixture, put_upstreams_http


def call(url: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        # 引擎 start/stop/uninstall 走此 helper：服务端含 stop 宽限 + ready 预算
        #（默认 60s，S-2 Mac 评审：客户端超时须 ≥ 就绪预算，防慢机假失败）
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def wait_installed(base: str, pack_id: str, timeout: float = 15.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        _, status = call(f"{base}/admin/packs/status")
        rec = next((r for r in status["packs"] if r["pack_id"] == pack_id), None)
        if rec and rec.get("stage") in ("installed", "failed"):
            return rec
        time.sleep(0.2)
    raise AssertionError(f"timeout waiting terminal stage: {status}")


class PacksHttpTest(unittest.TestCase):
    def setUp(self):
        self.f = GatewayFixture()
        self.base = self.f.base_url
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": "gw-pack-key"}]})
        put_upstreams_http(self.base, {"u1": {"base_url": "http://127.0.0.1:9",
                                              "api_key": "k",
                                              "models": ["demo-model"]}})

    def tearDown(self):
        # 卫生：best-effort 卸载（停 stub 引擎 + 清 engines.json），防跨轮进程泄漏
        try:
            call(f"{self.base}/admin/packs/uninstall", "POST",
                 {"pack_id": "llm.stub-echo", "confirmed": True})
        except Exception:
            pass
        self.f.stop()
        self.f.cleanup()

    # ---------- catalog / status / policy ----------

    def test_catalog_shape(self):
        code, body = call(f"{self.base}/admin/packs/catalog")
        self.assertEqual(code, 200)
        # 块9 O3 S5：容器形态条目入列（stub-docker/ninfer/darwin-stub）——
        # 按 pack_id 查断言（条目数随块演进而增）
        entry = next(e for e in body["packs"]
                     if e["pack_id"] == "llm.stub-echo")
        self.assertEqual(entry["capability"], "llm")
        self.assertIs(entry["builtin"], True)
        self.assertIsInstance(entry["manifest"], dict)
        self.assertNotIn("decision", entry)  # 目录渲染绝不探测设备

    def test_status_initial_empty(self):
        _, body = call(f"{self.base}/admin/packs/status")
        self.assertEqual(body["packs"], [])

    def test_policy_default_and_validation(self):
        # A-B10（D4-5）：默认对齐 IF（4B/8192MiB）；区间下限 1（4B 可达）
        _, body = call(f"{self.base}/admin/packs/policy")
        self.assertEqual(body, {"max_model_parameters_b": 4,
                                "system_reserved_memory_mb": 8192})
        code, saved = call(f"{self.base}/admin/packs/policy", "POST",
                           {"max_model_parameters_b": 4096,
                            "system_reserved_memory_mb": 2048})
        self.assertEqual(code, 200)
        self.assertEqual(saved["max_model_parameters_b"], 4096)
        code, saved = call(f"{self.base}/admin/packs/policy", "POST",
                           {"max_model_parameters_b": 1, "system_reserved_memory_mb": 8192})
        self.assertEqual(code, 200)
        self.assertEqual(saved["max_model_parameters_b"], 1)
        code, _ = call(f"{self.base}/admin/packs/policy", "POST",
                       {"max_model_parameters_b": 0, "system_reserved_memory_mb": 8192})
        self.assertEqual(code, 400)

    # ---------- install（桥） ----------

    def test_install_writes_engine_spec_and_routes(self):
        code, body = call(f"{self.base}/admin/packs/install", "POST",
                          {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 202)
        self.assertEqual(body, {"pack_id": "llm.stub-echo", "status": "preflight"})
        rec = wait_installed(self.base, "llm.stub-echo")
        self.assertEqual(rec["stage"], "installed")
        self.assertIs(rec["sandbox_degraded"], False)
        self.assertIsNotNone(rec["installed_at"])
        # 桥：engines.json 出现 spec（revision+1）
        _, engines = call(f"{self.base}/admin/engines")
        self.assertIn("llm.stub-echo", engines["engines"])
        spec = engines["engines"]["llm.stub-echo"]
        self.assertEqual(spec["models"], ["stub-pack-model"])
        self.assertEqual(spec["type"], "generic")
        self.assertEqual(spec["gpu_role"], "none")
        # 数据面零新路由：启动引擎 → 既有引擎路由直达
        code, _ = call(f"{self.base}/admin/engines/llm.stub-echo/start", "POST")
        self.assertEqual(code, 200)
        data = json.dumps({"model": "stub-pack-model", "messages": []}).encode()
        req = urllib.request.Request(f"{self.base}/v1/chat/completions", data=data,
                                     method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": "Bearer gw-pack-key"})
        with urllib.request.urlopen(req, timeout=10) as r:
            out = json.loads(r.read())
        self.assertEqual(out["choices"][0]["message"]["content"], "atlasfabric-pack-ok")

    def test_install_conflicts_and_errors(self):
        call(f"{self.base}/admin/packs/install", "POST", {"pack_id": "llm.stub-echo"})
        wait_installed(self.base, "llm.stub-echo")
        code, body = call(f"{self.base}/admin/packs/install", "POST",
                          {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 409)
        code, body = call(f"{self.base}/admin/packs/install", "POST",
                          {"pack_id": "nope.pack"})
        self.assertEqual(code, 404)
        code, body = call(f"{self.base}/admin/packs/install", "POST",
                          {"pack_id": "llm.stub-echo", "gpu_devices": "0,1"})
        self.assertEqual(code, 400)

    def test_install_native_form_rejects_image_override(self):
        # S7 并办 (b)：进程形态条目（manifest.runtime.engine != "docker"）
        # 无镜像可覆盖——image_override 一律 400（现状被静默受理，RED）
        code, body = call(f"{self.base}/admin/packs/install", "POST",
                          {"pack_id": "llm.stub-echo",
                           "image_override": "af-synthetic/never:1"})
        self.assertEqual(code, 400, body)
        self.assertEqual(body["error"], "image_override_unsupported", body)
        # 拒收零半态：无 installing 记录
        _, status = call(f"{self.base}/admin/packs/status")
        self.assertFalse(any(r["pack_id"] == "llm.stub-echo"
                             for r in status["packs"]))

    def test_install_model_name_shared_with_upstream_now_allowed(self):
        # D4（#92 裁决 + ledger S5，替代原 model_conflict fail-closed 契约）：
        # 包引擎模型与 upstream 声明同名 → 正常装配（local/<m> 寻址消解）
        put_upstreams_http(self.base, {"u1": {"base_url": "http://127.0.0.1:9",
                                              "api_key": "k",
                                              "models": ["stub-pack-model"]}})
        call(f"{self.base}/admin/packs/install", "POST", {"pack_id": "llm.stub-echo"})
        rec = wait_installed(self.base, "llm.stub-echo")
        self.assertEqual(rec["stage"], "installed")
        _, engines = call(f"{self.base}/admin/engines")
        self.assertIn("llm.stub-echo", engines["engines"])

    # ---------- install 平台维（A-B9 / D4-4） ----------

    def _declared_catalog(self, platforms):
        """注入带 platforms 声明的目录条目（builtin stub 本体 + 声明覆盖；
        launch_argv 复用 stub 引擎，兼容路径可真实装配）。fixture 脱敏：
        不含真实模型名/provider 组合。"""
        base = packs_mod.load_catalog()[0]
        entry = json.loads(json.dumps(base))
        entry["manifest"]["platforms"] = platforms
        return [entry]

    def _anomaly_causes(self):
        # S7 钥匙面同批：/api/anomalies 受限态只留事件骨架（自由文本面在
        # detail 门内）——断言 full detail 的读取带已 seed 凭据（读者=操作者
        # 语义不变，S3e 批同先例）。
        req = urllib.request.Request(
            f"{self.base}/api/anomalies?category=config",
            headers={"Authorization": "Bearer gw-pack-key"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return [e["possible_cause"] for e in json.loads(r.read())["events"]]

    def test_install_platform_mismatch_409(self):
        # platform∉声明 → 409 platform_mismatch（fail-visible：异常面告警；
        # 零 worker、零 state 写入、零 engines.json 写入）
        with mock.patch.object(packs_mod, "load_catalog",
                               return_value=self._declared_catalog(["darwin-arm"])), \
             mock.patch.object(packs_mod, "detect_platform",
                               return_value="linux-cpu"):
            code, body = call(f"{self.base}/admin/packs/install", "POST",
                              {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 409)
        self.assertEqual(body["error"], "platform_mismatch")
        self.assertEqual(body["decision"]["dimension"], "platform")
        _, engines = call(f"{self.base}/admin/engines")
        self.assertNotIn("llm.stub-echo", engines["engines"])
        _, status = call(f"{self.base}/admin/packs/status")
        self.assertEqual(status["packs"], [])
        self.assertIn("platform_mismatch", self._anomaly_causes())

    def test_install_platform_unverified_409(self):
        # 本机平台事实不足（unknown）+ 有声明 → 无法核验 → 409 platform_unverified
        # （同样零 state 写入）
        with mock.patch.object(packs_mod, "load_catalog",
                               return_value=self._declared_catalog(["linux-nvidia"])), \
             mock.patch.object(packs_mod, "detect_platform",
                               return_value="unknown"):
            code, body = call(f"{self.base}/admin/packs/install", "POST",
                              {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 409)
        self.assertEqual(body["error"], "platform_unverified")
        _, status = call(f"{self.base}/admin/packs/status")
        self.assertEqual(status["packs"], [])
        self.assertIn("platform_unverified", self._anomaly_causes())

    def test_install_memory_unknown_fail_closed(self):
        # 评审处置 R-T9-4：物理内存探测失败 → 422 resource_unknown 拒绝，
        # 不放行、不启 worker、零 state 写入（撤回降级放行）
        with mock.patch.object(packs_mod, "detect_total_memory_mb",
                               return_value=None):
            code, body = call(f"{self.base}/admin/packs/install", "POST",
                              {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 422)
        self.assertEqual(body["error"], "admission_rejected")
        self.assertEqual(body["decision"]["reason"], "resource_unknown")
        _, status = call(f"{self.base}/admin/packs/status")
        self.assertEqual(status["packs"], [])
        self.assertIn("resource_unknown", self._anomaly_causes())

    def test_install_memory_insufficient_422(self):
        # available = max(0, total − reserved)；total 1024 − 8192 → 0 <
        # 声明峰值 256 → 422 insufficient_memory，零 state 写入
        with mock.patch.object(packs_mod, "detect_total_memory_mb",
                               return_value=1024):
            code, body = call(f"{self.base}/admin/packs/install", "POST",
                              {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 422)
        self.assertEqual(body["decision"]["reason"], "insufficient_memory")
        _, status = call(f"{self.base}/admin/packs/status")
        self.assertEqual(status["packs"], [])

    def test_install_undeclared_emits_downgrade_event(self):
        # builtin stub 无 platforms 声明 → 降级放行 + platform_undeclared
        # 告警（fail-visible），装配不受影响；peak 已声明 → 无内存缺事实告警
        code, _ = call(f"{self.base}/admin/packs/install", "POST",
                       {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 202)
        rec = wait_installed(self.base, "llm.stub-echo")
        self.assertEqual(rec["stage"], "installed")
        causes = self._anomaly_causes()
        self.assertIn("platform_undeclared", causes)
        self.assertNotIn("resource_unknown", causes)

    def test_install_declared_compatible_no_platform_warning(self):
        with mock.patch.object(packs_mod, "load_catalog",
                               return_value=self._declared_catalog(
                                   ["darwin-arm", "linux-nvidia", "linux-cpu"])), \
             mock.patch.object(packs_mod, "detect_platform",
                               return_value="linux-cpu"):
            code, _ = call(f"{self.base}/admin/packs/install", "POST",
                           {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 202)
        rec = wait_installed(self.base, "llm.stub-echo")
        self.assertEqual(rec["stage"], "installed")
        self.assertNotIn("platform_undeclared", self._anomaly_causes())

    # ---------- uninstall（序列 + 安全默认） ----------

    def _install_and_start(self):
        call(f"{self.base}/admin/packs/install", "POST", {"pack_id": "llm.stub-echo"})
        wait_installed(self.base, "llm.stub-echo")
        call(f"{self.base}/admin/engines/llm.stub-echo/start", "POST")

    def test_uninstall_sequence(self):
        self._install_and_start()
        code, body = call(f"{self.base}/admin/packs/uninstall-preview?pack_id=llm.stub-echo")
        self.assertEqual(code, 200)
        self.assertEqual(body["affected_pools"], [])
        code, body = call(f"{self.base}/admin/packs/uninstall", "POST",
                          {"pack_id": "llm.stub-echo", "confirmed": False})
        self.assertEqual(code, 409)  # 安全默认：未确认拒绝（E4）
        code, body = call(f"{self.base}/admin/packs/uninstall", "POST",
                          {"pack_id": "llm.stub-echo", "confirmed": True})
        self.assertEqual(code, 200)
        self.assertEqual(body["status"], "removed")
        self.assertEqual(body["affected_pools"], [])
        _, engines = call(f"{self.base}/admin/engines")
        self.assertNotIn("llm.stub-echo", engines["engines"])
        _, status = call(f"{self.base}/admin/packs/status")
        rec = next(r for r in status["packs"] if r["pack_id"] == "llm.stub-echo")
        self.assertEqual(rec["stage"], "removed")
        # removed 后可重装
        code, _ = call(f"{self.base}/admin/packs/install", "POST",
                       {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 202)

    # ---------- 卸载在途 503（E7） ----------

    def test_uninstalling_returns_503(self):
        self._install_and_start()
        # 直接置 removing 模拟在途窗口（卸载请求体量大时数据面可见）
        from atlasfabric_gateway import packs as packs_mod
        state = packs_mod.read_state(self.f.root)
        state["packs"]["llm.stub-echo"]["stage"] = "removing"
        packs_mod.write_state(self.f.root, state["packs"])
        data = json.dumps({"model": "stub-pack-model", "messages": []}).encode()
        req = urllib.request.Request(f"{self.base}/v1/chat/completions", data=data,
                                     method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": "Bearer gw-pack-key"})
        try:
            urllib.request.urlopen(req, timeout=10)
            code = 200
        except urllib.error.HTTPError as e:
            code, payload = e.code, json.loads(e.read())
        self.assertEqual(code, 503)
        self.assertEqual(payload["error"], "pack_uninstalling")


    # ---------- 终审修复（C2/I-A）：所有权与并发防护 ----------

    def _put_engine(self, eid: str, spec: dict, revision: int):
        return call(f"{self.base}/admin/engines", "PUT",
                    {"expected_revision": revision, "engines": {eid: spec}})

    def test_install_rejects_occupied_engine_id(self):
        from tests._harness import engine_spec, fresh_port
        user_spec = engine_spec(fresh_port())
        _, eng = call(f"{self.base}/admin/engines")
        code, _ = self._put_engine("llm.stub-echo", user_spec, eng["revision"])
        self.assertEqual(code, 200)
        code, body = call(f"{self.base}/admin/packs/install", "POST",
                          {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 409)
        self.assertEqual(body["error"], "engine_id_occupied")
        # 装配不得推进：要么无行，要么终态 failed=engine_id_occupied；
        # engines.json 不得被包桥覆盖（C2）
        deadline = time.time() + 3
        rec = None
        while time.time() < deadline:
            _, status = call(f"{self.base}/admin/packs/status")
            rec = next((r for r in status["packs"]
                        if r["pack_id"] == "llm.stub-echo"), None)
            if rec is None or rec.get("stage") in ("failed", "installed"):
                break
            time.sleep(0.1)
        self.assertTrue(rec is None or (rec["stage"] == "failed"
                                        and rec.get("reason") == "engine_id_occupied"),
                        f"装配不得占用既有引擎（rec={rec}）")
        _, eng2 = call(f"{self.base}/admin/engines")
        self.assertEqual(eng2["engines"]["llm.stub-echo"], user_spec)

    def test_failed_row_allows_reinstall(self):
        # failed 终态不占用：恢复冲突源后可重装（I-A：failed 行不得永久 409）。
        # 块7 O1 S5（D4）：原外部触发源（包模型与 upstream 同名 → model_conflict
        # fail-closed）已随跨源同名硬写禁解除退役——改以无效引擎 spec（装配
        # 校验失败）触发 failed 行，重装恢复语义不变。
        with mock.patch.object(packs_mod, "build_engine_spec",
                               lambda manifest, **kw: {"type": "vllm"}):
            call(f"{self.base}/admin/packs/install", "POST",
                 {"pack_id": "llm.stub-echo"})
            rec = wait_installed(self.base, "llm.stub-echo")
        self.assertEqual(rec["stage"], "failed")
        # failed 未写入引擎域 → 无可卸载（404），重装是恢复路径
        code, body = call(f"{self.base}/admin/packs/uninstall", "POST",
                          {"pack_id": "llm.stub-echo", "confirmed": True})
        self.assertEqual(code, 404)
        code, _ = call(f"{self.base}/admin/packs/install", "POST",
                       {"pack_id": "llm.stub-echo"})
        self.assertEqual(code, 202)
        rec = wait_installed(self.base, "llm.stub-echo")
        self.assertEqual(rec["stage"], "installed")

    def test_uninstall_engine_modified_409(self):
        # C2 所有权核验：engines 声明在安装后被外部改动 → 拒卸且保留现场
        self._install_and_start()
        _, eng = call(f"{self.base}/admin/engines")
        spec = dict(eng["engines"]["llm.stub-echo"])
        spec["port"] = spec["port"] + 1
        code, _ = self._put_engine("llm.stub-echo", spec, eng["revision"])
        self.assertEqual(code, 200)
        code, body = call(f"{self.base}/admin/packs/uninstall", "POST",
                          {"pack_id": "llm.stub-echo", "confirmed": True})
        self.assertEqual(code, 409)
        self.assertEqual(body["error"], "engine_modified_since_install")
        _, eng2 = call(f"{self.base}/admin/engines")
        self.assertIn("llm.stub-echo", eng2["engines"])  # 外部改动保留
        _, status = call(f"{self.base}/admin/packs/status")
        rec = next(r for r in status["packs"] if r["pack_id"] == "llm.stub-echo")
        self.assertEqual(rec["status"], "installed")  # 不误删、不回退
        # 现场清理：先停引擎（进程归我），声明留给临时根
        call(f"{self.base}/admin/engines/llm.stub-echo/stop", "POST")

    def test_uninstall_rejects_in_progress_states(self):
        # 装配/卸载在途 → 卸载拒绝（并发窗口不与 worker 争写）
        from atlasfabric_gateway import packs as packs_mod
        state = packs_mod.read_state(self.f.root)
        state["packs"]["llm.stub-echo"] = {"pack_version": "0.1.0",
                                           "status": "installing",
                                           "stage": "writing_config",
                                           "installed_at": None}
        packs_mod.write_state(self.f.root, state["packs"])
        code, body = call(f"{self.base}/admin/packs/uninstall", "POST",
                          {"pack_id": "llm.stub-echo", "confirmed": True})
        self.assertEqual(code, 409)
        self.assertEqual(body["error"], "install_in_progress")
        state = packs_mod.read_state(self.f.root)
        state["packs"]["llm.stub-echo"] = {"pack_version": "0.1.0",
                                           "status": "removing",
                                           "stage": "removing",
                                           "installed_at": None}
        packs_mod.write_state(self.f.root, state["packs"])
        code, body = call(f"{self.base}/admin/packs/uninstall", "POST",
                          {"pack_id": "llm.stub-echo", "confirmed": True})
        self.assertEqual(code, 409)
        self.assertEqual(body["error"], "uninstall_in_progress")

    def test_uninstall_cas_exhaust_503(self):
        # CAS 耗尽 ≠ removed：503 + 回滚 installed（可重试），engines 不动
        from unittest import mock
        from atlasfabric_gateway import config as cfg
        self._install_and_start()
        call(f"{self.base}/admin/engines/llm.stub-echo/stop", "POST")
        with mock.patch.object(cfg, "write_engines",
                               side_effect=cfg.RevisionConflict(current_revision=99)):
            code, body = call(f"{self.base}/admin/packs/uninstall", "POST",
                              {"pack_id": "llm.stub-echo", "confirmed": True})
        self.assertEqual(code, 503)
        self.assertEqual(body["error"], "remove_failed")
        _, eng = call(f"{self.base}/admin/engines")
        self.assertIn("llm.stub-echo", eng["engines"])
        _, status = call(f"{self.base}/admin/packs/status")
        rec = next(r for r in status["packs"] if r["pack_id"] == "llm.stub-echo")
        self.assertEqual(rec["status"], "installed")  # 回滚，可重试
        code, _ = call(f"{self.base}/admin/packs/uninstall", "POST",
                       {"pack_id": "llm.stub-echo", "confirmed": True})
        self.assertEqual(code, 200)

    # ---------- T7 引擎声明语义（块1，定稿路线图 §1.2） ----------

    def _pack_chat(self):
        data = json.dumps({"model": "stub-pack-model", "messages": []}).encode()
        req = urllib.request.Request(f"{self.base}/v1/chat/completions", data=data,
                                     method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": "Bearer gw-pack-key"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_t7a_declaration_edit_while_running_leaves_runtime_alone(self):
        """T7/R3 记录钉（声明≠运行值）：运行中只改声明——运行进程不受影响
        （原端口仍在服务、无人重启或迁移它），数据面新请求跟随新声明寻址
        （新端口无人持有 → 503 engine_unavailable），管理面已见新声明；
        显式重新部署（stop+start）后才应用新声明。"""
        self._install_and_start()
        _, eng = call(f"{self.base}/admin/engines")
        spec = dict(eng["engines"]["llm.stub-echo"])
        old_port = spec["port"]
        _, runtime = call(f"{self.base}/api/engines")
        pid_p = runtime["engines"]["llm.stub-echo"]["pid"]
        code, _ = self._pack_chat()
        self.assertEqual(code, 200)  # 基线：运行中正常服务
        spec2 = dict(spec)
        spec2["port"] = old_port + 1
        # 端口同时进 launch argv（包引擎 spec 形状：argv 以 "--port <port>" 携带
        # 端口，须一致地改；按旧端口串整体替换，不依赖下标）
        spec2["launch"] = {**spec2["launch"],
                           "argv": [str(old_port + 1) if a == str(old_port) else a
                                    for a in spec2["launch"]["argv"]]}
        code, _ = self._put_engine("llm.stub-echo", spec2, eng["revision"])
        self.assertEqual(code, 200)
        # 运行进程不受影响：原端口仍在服务（无 watchdog、无自动重启）
        with urllib.request.urlopen(f"http://127.0.0.1:{old_port}/health",
                                    timeout=5) as r:
            self.assertEqual(r.status, 200)
        # 数据面新请求跟随新声明：新端口无进程 → 503 engine_unavailable
        code, body = self._pack_chat()
        self.assertEqual(code, 503)
        self.assertEqual(body["error"], "engine_unavailable")
        # 显式重新部署后新声明才成为运行值
        call(f"{self.base}/admin/engines/llm.stub-echo/stop", "POST")
        code, _ = call(f"{self.base}/admin/engines/llm.stub-echo/start", "POST")
        self.assertEqual(code, 200)
        with urllib.request.urlopen(f"http://127.0.0.1:{old_port + 1}/health",
                                    timeout=5) as r:
            self.assertEqual(r.status, 200)
        code, _ = self._pack_chat()
        self.assertEqual(code, 200)
        # 卫生：改声明前捕获的旧进程 best-effort 清掉（stop 修复前会被孤儿化）
        try:
            os.kill(pid_p, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass

    def test_t7c_stop_after_declaration_edit_still_controls_running_process(self):
        """T7 裁决（E7 语义）：账本 pid 仍活着 = 我们 start/adopt 的进程，归我们
        停——声明被改（端口失配）不得使运行进程失控。现行实现 classify 按声明
        端口探测 → "stopped" → 只清账本不杀进程（孤儿化，旧端口继续服务）：RED。"""
        self._install_and_start()
        _, eng = call(f"{self.base}/admin/engines")
        spec = dict(eng["engines"]["llm.stub-echo"])
        old_port = spec["port"]
        spec2 = dict(spec)
        spec2["port"] = old_port + 1
        spec2["launch"] = {**spec2["launch"],
                           "argv": [str(old_port + 1) if a == str(old_port) else a
                                    for a in spec2["launch"]["argv"]]}
        code, _ = self._put_engine("llm.stub-echo", spec2, eng["revision"])
        self.assertEqual(code, 200)
        code, body = call(f"{self.base}/admin/engines/llm.stub-echo/stop", "POST")
        self.assertEqual(code, 200)
        self.assertEqual(body["status"], "stopped")  # 非 already_stopped
        # 运行进程被停：旧端口不再服务
        with self.assertRaises(urllib.error.URLError):
            urllib.request.urlopen(f"http://127.0.0.1:{old_port}/health", timeout=3)

    def test_t7b_uninstall_conflicts_when_declaration_changes_midway(self):
        """T7（E7 终审）：卸载窗内（所有权核验后、CAS 移除前）声明被并发修改
        （PUT /admin/engines 只靠文件 CAS、不持管理写锁）→ 卸包报冲突、保留
        新声明、状态回滚 installed 可重试。现行实现 CAS 循环按 ID 无条件 pop
        → 新声明被静默吞掉：RED。"""
        self._install_and_start()
        _, eng = call(f"{self.base}/admin/engines")
        spec = dict(eng["engines"]["llm.stub-echo"])
        old_port = spec["port"]
        from unittest import mock
        from atlasfabric_gateway import config as cfg
        real_we = cfg.write_engines
        fired = []

        def racing(root, engines, expected):
            if not fired:
                fired.append(True)
                # 并发编辑者在卸载窗内抢先：合法改动同一声明（port+argv 一致地改）
                cur = cfg.read_engines(root)
                mod = dict(cur["engines"])
                s = dict(mod["llm.stub-echo"])
                s["port"] = old_port + 1
                s["launch"] = {**s["launch"],
                               "argv": [str(old_port + 1) if a == str(old_port) else a
                                        for a in s["launch"]["argv"]]}
                mod["llm.stub-echo"] = s
                real_we(root, mod, cur["revision"])
            return real_we(root, engines, expected)  # stale → RevisionConflict

        with mock.patch.object(cfg, "write_engines", racing):
            code, body = call(f"{self.base}/admin/packs/uninstall", "POST",
                              {"pack_id": "llm.stub-echo", "confirmed": True})
        self.assertEqual(code, 409, body)
        self.assertEqual(body["error"], "engine_modified_since_install")
        _, eng2 = call(f"{self.base}/admin/engines")
        self.assertEqual(eng2["engines"]["llm.stub-echo"]["port"],
                         old_port + 1)  # 新声明保留（未被吞）
        _, status = call(f"{self.base}/admin/packs/status")
        rec = next(r for r in status["packs"] if r["pack_id"] == "llm.stub-echo")
        self.assertEqual(rec["status"], "installed")  # 回滚，可重试

    def test_uninstall_managed_stop_failure_not_swallowed(self):
        # ③5A（整体层 8207054716⑤A）+④（8209367197）：受管对象走统一回收
        # 面（action=uninstall）；回收失败（含 docker_stop_failed）按原码
        # 显式回执不吞——包保持 removing 恢复态、声明保留
        self._install_and_start()
        from atlasfabric_gateway.engines import EngineOpError
        mgr = self.f.server.mgr
        with mock.patch.object(mgr, "is_managed_object",
                               lambda *a, **k: True), \
             mock.patch.object(mgr, "managed_reclaim",
                               side_effect=EngineOpError(
                                   "docker stop 失败（exit=1）",
                                   code="docker_stop_failed", http=502)):
            code, body = call(f"{self.base}/admin/packs/uninstall", "POST",
                              {"pack_id": "llm.stub-echo",
                               "confirmed": True})
        self.assertEqual(code, 502, body)
        self.assertEqual(body["error"], "docker_stop_failed")
        _, eng = call(f"{self.base}/admin/engines")
        self.assertIn("llm.stub-echo", eng["engines"])   # 声明保留
        _, status = call(f"{self.base}/admin/packs/status")
        rec = next(r for r in status["packs"]
                   if r["pack_id"] == "llm.stub-echo")
        self.assertEqual(rec["status"], "removing")      # 可恢复态（非 removed）

    def test_uninstall_es_none_managed_still_reclaims(self):
        # ④F4 追加：声明缺失（es=None）但对象仍受管——直接卸载不得跳过
        # 受管回收即 removed；按持久身份走统一回收面，pending_reclaim 时
        # 409 保留可恢复态（租约原样由回收面保证）
        from atlasfabric_gateway import config as cfg
        from atlasfabric_gateway import packs as packs_mod
        from atlasfabric_gateway.engines import EngineOpError
        self._install_and_start()
        # 声明整体移除（es=None），包记录 installed+快照在
        view = cfg.read_engines(self.f.root)
        cfg.write_engines(self.f.root,
                          {k: v for k, v in view["engines"].items()
                           if k != "llm.stub-echo"}, view["revision"])
        calls = {"n": 0}
        mgr = self.f.server.mgr

        def reclaim_spy(pid, spec, *, actor, action="stop"):
            calls["n"] += 1
            raise EngineOpError("受管回收 verifier 不齐——保留阻断",
                                code="pending_reclaim", http=409)

        with mock.patch.object(mgr, "is_managed_object",
                               lambda *a, **k: True), \
             mock.patch.object(mgr, "managed_reclaim",
                               side_effect=reclaim_spy):
            code, body = call(f"{self.base}/admin/packs/uninstall", "POST",
                              {"pack_id": "llm.stub-echo",
                               "confirmed": True})
        self.assertEqual(calls["n"], 1, "es=None 受管对象须走统一回收面")
        self.assertEqual(code, 409, body)
        self.assertEqual(body["error"], "pending_reclaim")
        _, status = call(f"{self.base}/admin/packs/status")
        rec = next(r for r in status["packs"]
                   if r["pack_id"] == "llm.stub-echo")
        self.assertNotEqual(rec["status"], "removed")    # 未报 removed
        # 恢复态可见（removing=重启收敛可续；不得静默落 removed）
        self.assertEqual(rec["status"], "removing")
        packs_mod.read_state(self.f.root)

    def test_startup_reconcile_marks_orphan_installing_failed(self):
        # 重启孤儿：上次进程的 installing 行随进程消亡 → 启动时标 failed（可重装）。
        # 同根起新服务实例（GatewayFixture 会换临时根，不能用）。
        import threading
        from atlasfabric_gateway import packs as packs_mod
        from atlasfabric_gateway import server as server_mod
        state = packs_mod.read_state(self.f.root)
        state["packs"]["llm.stub-echo"] = {"pack_version": "0.1.0",
                                           "status": "installing",
                                           "stage": "preparing_runtime",
                                           "installed_at": None}
        packs_mod.write_state(self.f.root, state["packs"])
        self.f.stop()  # 保留下临时根与 state 文件
        s2 = server_mod.make_server(self.f.root, "127.0.0.1", 0, "test-token", None)
        base2 = f"http://127.0.0.1:{s2.server_address[1]}"
        t2 = threading.Thread(target=s2.serve_forever, daemon=True)
        t2.start()
        try:
            _, status = call(f"{base2}/admin/packs/status")
            rec = next((r for r in status["packs"]
                        if r["pack_id"] == "llm.stub-echo"), None)
            self.assertIsNotNone(rec)
            self.assertEqual(rec["status"], "failed")
            self.assertEqual(rec.get("reason"), "interrupted")
            code, _ = call(f"{base2}/admin/packs/install", "POST",
                           {"pack_id": "llm.stub-echo"})
            self.assertEqual(code, 202)
        finally:
            s2.shutdown()
            s2.server_close()
            t2.join(timeout=3)
            self.f.cleanup()


if __name__ == "__main__":
    unittest.main()
