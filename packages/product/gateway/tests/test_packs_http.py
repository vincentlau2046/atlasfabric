# 能力包线契约（0.1.5 P3 Step 2+3）：/admin/packs/* 逐字段对照 console schema.ts
# + 桥（install → engines.json spec CAS / uninstall → 移除）。
import json
import os
import time
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import engines as engine_mod, packs as packs_mod
from tests._harness import GatewayFixture


def call(url: str, method: str = "GET", body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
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
        call(f"{self.base}/admin/upstreams", "PUT",
             {"expected_revision": 0,
              "upstreams": {"u1": {"base_url": "http://127.0.0.1:9", "api_key": "k",
                                   "models": ["demo-model"]}}})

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
        # 0.1.10 Task 4：真实条目入库（stub + ninfer 容器 + llama 两包）
        self.assertEqual(len(body["packs"]), 4)
        stub = next(e for e in body["packs"] if e["pack_id"] == "llm.stub-echo")
        self.assertEqual(stub["capability"], "llm")
        self.assertIs(stub["builtin"], True)
        self.assertIsInstance(stub["manifest"], dict)
        for entry in body["packs"]:
            self.assertNotIn("decision", entry)  # 目录渲染绝不探测设备

    def test_status_initial_empty(self):
        _, body = call(f"{self.base}/admin/packs/status")
        self.assertEqual(body["packs"], [])

    def test_policy_default_and_validation(self):
        _, body = call(f"{self.base}/admin/packs/policy")
        self.assertEqual(body, {"max_model_parameters_b": 65536,
                                "system_reserved_memory_mb": 8192})
        code, saved = call(f"{self.base}/admin/packs/policy", "POST",
                           {"max_model_parameters_b": 4096,
                            "system_reserved_memory_mb": 2048})
        self.assertEqual(code, 200)
        self.assertEqual(saved["max_model_parameters_b"], 4096)
        code, _ = call(f"{self.base}/admin/packs/policy", "POST",
                       {"max_model_parameters_b": 1, "system_reserved_memory_mb": 8192})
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

    def test_install_model_conflict_fail_closed(self):
        # 模型已被 upstream 声明 → 桥的复用校验拒绝 → failed 行（自解释）
        call(f"{self.base}/admin/upstreams", "PUT",
             {"expected_revision": 1,
              "upstreams": {"u1": {"base_url": "http://127.0.0.1:9", "api_key": "k",
                                   "models": ["stub-pack-model"]}}})
        call(f"{self.base}/admin/packs/install", "POST", {"pack_id": "llm.stub-echo"})
        rec = wait_installed(self.base, "llm.stub-echo")
        self.assertEqual(rec["stage"], "failed")
        self.assertTrue(rec.get("message"))
        _, engines = call(f"{self.base}/admin/engines")
        self.assertNotIn("llm.stub-echo", engines["engines"])

    def test_concurrent_install_keeps_both_pack_records_and_specs(self):
        # 受理与阶段推进都走 packs.update_record（锁内单包 CAS），并发装两包互不丢行。
        template = next(e for e in packs_mod.load_catalog() if e["pack_id"] == "llm.stub-echo")
        ids = ("llm.fixture-a", "llm.fixture-b")
        entries = [dict(template, pack_id=pid, manifest=dict(template["manifest"],
                        pack_id=pid, model={"id": pid, "parameter_count_b": 1})) for pid in ids]

        def install(pid):
            return call(f"{self.base}/admin/packs/install", "POST", {"pack_id": pid})[0]

        with mock.patch.object(packs_mod, "load_catalog", return_value=entries), \
                ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(install, ids)), [202, 202])
            deadline = time.monotonic() + 3
            rows = {}
            while time.monotonic() < deadline:
                _, body = call(f"{self.base}/admin/packs/status")
                rows = {r["pack_id"]: r["stage"] for r in body["packs"]}
                if len(rows) == 2 and all(v in ("installed", "failed") for v in rows.values()):
                    break
                time.sleep(0.02)
        self.assertEqual(rows, {pid: "installed" for pid in ids})
        _, body = call(f"{self.base}/admin/engines")
        self.assertEqual(set(body["engines"]), set(ids))

    def _llama_entries(self):
        return [e for e in packs_mod.load_catalog()
                if e["manifest"]["runtime"].get("launch_argv", [""])[0] == "{llama_server}"]

    def test_llama_catalog_packs_use_original_assets_and_can_start(self):
        entries = self._llama_entries()
        self.assertEqual(len(entries), 2)
        lib = self.f.root.parent / "original weights"
        lib.mkdir()
        runner = self.f.root.parent / "fixture runtime"
        runner.write_text(
            "#!/usr/bin/env python3\n"
            "import sys\n"
            "from pathlib import Path\n"
            "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
            "assert Path(sys.argv[sys.argv.index('-m') + 1]).read_text() == 'fixture'\n"
            "class H(BaseHTTPRequestHandler):\n"
            "    def do_GET(self):\n"
            "        self.send_response(200)\n"
            "        self.send_header('Content-Length', '0')\n"
            "        self.end_headers()\n"
            "HTTPServer(('127.0.0.1', int(sys.argv[sys.argv.index('--port') + 1])), H).serve_forever()\n",
            encoding="utf-8")
        runner.chmod(0o700)
        with mock.patch.dict(os.environ, {"ATLASFABRIC_MODEL_LIB": str(lib),
                                         "ATLASFABRIC_LLAMA_SERVER": str(runner),
                                         "HOME": str(self.f.root.parent / "other-home")}), \
                mock.patch("atlasfabric_gateway.server._disk_free_mb", return_value=100000):
            for entry in entries:
                pid = entry["pack_id"]
                with self.subTest(pack_id=pid):
                    argv = entry["manifest"]["runtime"]["launch_argv"]
                    weight = lib / Path(argv[argv.index("-m") + 1]).name
                    weight.write_text("fixture", encoding="utf-8")
                    code, _ = call(f"{self.base}/admin/packs/install", "POST", {"pack_id": pid})
                    self.assertEqual(code, 202)
                    self.assertEqual(wait_installed(self.base, pid)["stage"], "installed")
                    _, view = call(f"{self.base}/admin/engines")
                    argv = view["engines"][pid]["launch"]["argv"]
                    self.assertEqual(argv[0], str(runner))
                    self.assertEqual(argv[argv.index("-m") + 1], str(weight))
                    try:
                        code, out = call(f"{self.base}/admin/engines/{pid}/start", "POST")
                        self.assertEqual((code, out["health"]), (200, "healthy"))
                    finally:
                        call(f"{self.base}/admin/engines/{pid}/stop", "POST")
                    self.assertEqual(weight.read_text(encoding="utf-8"), "fixture")

    def test_llama_missing_original_assets_fails_without_registering_spec(self):
        (entry, *_) = self._llama_entries()
        pid = entry["pack_id"]
        with mock.patch.dict(os.environ, {"ATLASFABRIC_MODEL_LIB": str(self.f.root / "absent"),
                                         "ATLASFABRIC_LLAMA_SERVER": str(self.f.root / "absent-exe")}), \
                mock.patch("atlasfabric_gateway.server._disk_free_mb", return_value=100000):
            self.assertEqual(call(f"{self.base}/admin/packs/install", "POST", {"pack_id": pid})[0], 202)
            rec = wait_installed(self.base, pid)
        self.assertEqual((rec["stage"], rec.get("reason")), ("failed", "runtime_asset_missing"))
        self.assertTrue(rec.get("action"))
        self.assertNotIn(pid, call(f"{self.base}/admin/engines")[1]["engines"])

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
        # failed 终态不占用：恢复冲突源后可重装（I-A：failed 行不得永久 409）
        call(f"{self.base}/admin/upstreams", "PUT",
             {"expected_revision": 1,
              "upstreams": {"u1": {"base_url": "http://127.0.0.1:9", "api_key": "k",
                                   "models": ["stub-pack-model"]}}})
        call(f"{self.base}/admin/packs/install", "POST", {"pack_id": "llm.stub-echo"})
        rec = wait_installed(self.base, "llm.stub-echo")
        self.assertEqual(rec["stage"], "failed")
        # failed 未写入引擎域 → 无可卸载（404），重装是恢复路径
        code, body = call(f"{self.base}/admin/packs/uninstall", "POST",
                          {"pack_id": "llm.stub-echo", "confirmed": True})
        self.assertEqual(code, 404)
        call(f"{self.base}/admin/upstreams", "PUT",
             {"expected_revision": 2,
              "upstreams": {"u1": {"base_url": "http://127.0.0.1:9", "api_key": "k",
                                   "models": ["demo-model"]}}})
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

    def test_uninstall_preserves_management_when_stop_is_not_confirmed(self):
        pid = "llm.stub-echo"
        self.assertEqual(call(f"{self.base}/admin/packs/install", "POST", {"pack_id": pid})[0], 202)
        before = wait_installed(self.base, pid)
        self.assertEqual(before["stage"], "installed")
        code, current = call(f"{self.base}/admin/engines")
        self.assertEqual(code, 200)
        with mock.patch.object(engine_mod.EngineManager, "stop", side_effect=
                               engine_mod.EngineOpError("synthetic stop failure", http=502)):
            code, out = call(f"{self.base}/admin/packs/uninstall", "POST",
                             {"pack_id": pid, "confirmed": True})
        self.assertEqual(code, 502)
        self.assertIn("synthetic stop failure", out["detail"])
        self.assertEqual(call(f"{self.base}/admin/engines")[1], current)
        self.assertEqual(wait_installed(self.base, pid)["stage"], "installed")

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
