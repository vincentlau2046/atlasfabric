"""P2 (0.1.72) 双端真实受管引擎与模型级就绪 TDD 测试套。

覆盖：
1. readiness.py：/v1/models 模型级证据（matched/mismatch/unverifiable、禁重定向、限体积）、
   Mac Metal -lv 4 日志核验（同代偏移隔离 + 拒绝 CPU-only 0/N 层）、资产非符号链接+SHA256 核验；
2. device_contract.py & reclaim_txn.py：Darwin 统一内存域声明（UUID/index 仍拒）、
   M02 预算准入（防重复扣预留、高压拒、未知拒）、R4c-c footprint+pgid 独立释放核验；
3. engines.py：Mac llama_cpp_metal 全链（资产重验、Metal+served_name 门禁、K03/M03 跨根争抢、
   footprint+pgid 释放）；Linux AtlasInfer 受管适配（回环双口、非 root --read-only/--cap-drop=ALL、
   0600 --config 无明文令牌零 -e/--admin-token、管理口降级隔离数据面、工作站桌面白名单显式策略）；
4. packs_catalog.json / packs.py / engine_handlers.py：正式条目 llm.llama-cpp-metal 与 llm.atlasinfer
   安装校验与视图 model_evidence 投影。
"""
from __future__ import annotations

import hashlib
import http.server
import json
import os
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import (
    device_contract,
    engine_handlers,
    engines,
    host_leases,
    packs as packs_mod,
    readiness,
)


class _StubModelServer:
    """可控本地回环 HTTP 桩，用于 /health、/v1/models 与 :admin/v1/status 实测。"""

    def __init__(self, *, models=None, health_code=200, models_code=200,
                 redirect_to=None, raw_models_body=None, admin_status=200):
        self.models = models if models is not None else ["qwen3-4b-q4km"]
        self.health_code = health_code
        self.models_code = models_code
        self.redirect_to = redirect_to
        self.raw_models_body = raw_models_body
        self.admin_status = admin_status
        outer = self

        class _H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if outer.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", outer.redirect_to)
                    self.end_headers()
                    return
                if self.path == "/health":
                    body = json.dumps({"status": "ok"}).encode()
                    self.send_response(outer.health_code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/v1/models":
                    if outer.raw_models_body is not None:
                        body = outer.raw_models_body
                    else:
                        body = json.dumps({
                            "object": "list",
                            "data": [{"id": m, "object": "model"} for m in outer.models],
                        }).encode()
                    self.send_response(outer.models_code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if self.path == "/v1/status":
                    body = json.dumps({
                        "build_version": "0.2.26+test",
                        "state": "L0_ACTIVE",
                        "model_id": outer.models[0] if outer.models else "",
                        "queued_requests": 0,
                    }).encode()
                    self.send_response(outer.admin_status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def log_message(self, *args):
                pass

        self._srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
        self.port = self._srv.server_address[1]
        self._th = threading.Thread(target=self._srv.serve_forever, daemon=True)

    def __enter__(self):
        self._th.start()
        return self

    def __exit__(self, *exc):
        self._srv.shutdown()
        self._srv.server_close()


class ReadinessModuleTest(unittest.TestCase):
    def test_probe_served_models_matched_mismatch_and_unverifiable(self):
        with _StubModelServer(models=["qwen3-4b-q4km"]) as srv:
            p = readiness.probe_served_models(srv.port, timeout_s=2.0)
            self.assertTrue(p["ok"])
            self.assertEqual(p["models"], ["qwen3-4b-q4km"])

            ev_ok = readiness.evaluate_model_evidence(
                ["qwen3-4b-q4km"], p, instance_id="inst-1", generation=2, task="llm"
            )
            self.assertEqual(ev_ok["state"], "matched")
            self.assertEqual(ev_ok["served_name"], "qwen3-4b-q4km")
            self.assertEqual(ev_ok["instance_id"], "inst-1")
            self.assertEqual(ev_ok["generation"], 2)
            self.assertEqual(ev_ok["task"], "llm")

            ev_bad = readiness.evaluate_model_evidence(
                ["other-model"], p, instance_id="inst-1", generation=2, task="llm"
            )
            self.assertEqual(ev_bad["state"], "mismatch")

        with _StubModelServer(redirect_to="http://127.0.0.1:1/v1/models") as srv:
            p_redir = readiness.probe_served_models(srv.port, timeout_s=2.0)
            self.assertFalse(p_redir["ok"])
            ev_u = readiness.evaluate_model_evidence(["m"], p_redir)
            self.assertEqual(ev_u["state"], "unverifiable")

        oversized = b'{"object":"list","data":[{"id":"' + (b"x" * (300 * 1024)) + b'"}]}'
        with _StubModelServer(raw_models_body=oversized) as srv:
            p_big = readiness.probe_served_models(srv.port, timeout_s=2.0)
            self.assertFalse(p_big["ok"])

    def test_metal_log_evidence_verifies_offload_and_rejects_cpu_or_stale_offset(self):
        with tempfile.TemporaryDirectory() as td:
            log_path = Path(td) / "llama.log"
            # 先写入上代 Metal 成功日志
            prev_log = (
                "0.00.1 I llama_prepare_model_devices: using device MTL0 (Apple M3 Pro) - 28753 MiB free\n"
                "0.00.3 I load_tensors: offloaded 37/37 layers to GPU\n"
            )
            log_path.write_text(prev_log, encoding="utf-8")
            ok_ev = readiness.probe_metal_log_evidence(log_path, start_offset=0)
            self.assertTrue(ok_ev["verified"])
            self.assertEqual(ok_ev["offloaded_layers"], 37)
            self.assertEqual(ok_ev["total_layers"], 37)

            # 新代从 offset 起步，但实际仅 CPU（0/37）：严禁被上代日志欺骗
            offset = log_path.stat().st_size
            with open(log_path, "a", encoding="utf-8") as f:
                f.write("0.00.2 I load_tensors: offloaded 0/37 layers to GPU\n")
            cpu_ev = readiness.probe_metal_log_evidence(log_path, start_offset=offset)
            self.assertFalse(cpu_ev["verified"])

    def test_verify_asset_sha256_rejects_symlink_and_mismatch(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "model.gguf"
            data = b"synthetic-gguf-payload"
            p.write_bytes(data)
            h = hashlib.sha256(data).hexdigest()

            res_ok = readiness.verify_asset_sha256(str(p), h.upper())
            self.assertTrue(res_ok["ok"])
            self.assertEqual(res_ok["sha256"], h)

            res_bad = readiness.verify_asset_sha256(str(p), "0" * 64)
            self.assertFalse(res_bad["ok"])

            sym = Path(td) / "link.gguf"
            sym.symlink_to(p)
            res_sym = readiness.verify_asset_sha256(str(sym), h)
            self.assertFalse(res_sym["ok"])
            self.assertIn("symlink", res_sym["reason"])


class DarwinUnifiedMemoryContractTest(unittest.TestCase):
    def test_spec_device_key_accepts_darwin_unified_memory_and_keeps_cuda_rejected(self):
        spec = {
            "type": "generic",
            "device": {
                "domain": device_contract.UNIFIED_MEMORY_DOMAIN,
                "peak_memory_bytes": 4 * 1024 ** 3,
            },
        }
        res_mac = device_contract.spec_device_key(spec, platform="darwin")
        self.assertEqual(res_mac["key"], device_contract.UNIFIED_MEMORY_DOMAIN)
        self.assertEqual(res_mac["reason"], "declared_unified_memory")
        self.assertEqual(res_mac["normalized"]["peak_memory_bytes"], 4 * 1024 ** 3)

        # Linux 上声明 darwin-unified-memory 必须 fail-closed
        res_lin = device_contract.spec_device_key(spec, platform="linux")
        self.assertIsNone(res_lin["key"])

        # Darwin 上声明 CUDA uuid/index 仍维持原拒判
        cuda_spec = {"type": "generic", "device": {"index": 0}}
        res_cuda = device_contract.spec_device_key(cuda_spec, platform="darwin")
        self.assertIsNone(res_cuda["key"])
        self.assertEqual(res_cuda["reason"], "device_selector_unsupported_on_darwin")

    def test_darwin_budget_verdict_gates_pressure_ceiling_and_unknown(self):
        ok_profile = {
            "source": "sysctl+vm_stat",
            "state": "ok",
            "mem_total_bytes": 36 * 1024 ** 3,
            "mem_used_bytes": 14 * 1024 ** 3,
            "inference_budget_bytes": 28 * 1024 ** 3,
        }
        # 4 GiB <= min(28, 36-14=22) -> allow
        v1 = device_contract.darwin_budget_verdict(ok_profile, 4 * 1024 ** 3)
        self.assertTrue(v1["allowed"])
        # 30 GiB > inference_budget 28 GiB -> reject
        v2 = device_contract.darwin_budget_verdict(ok_profile, 30 * 1024 ** 3)
        self.assertFalse(v2["allowed"])
        # 高压态（34 GiB 已用，余量 2 GiB < 4 GiB 请求）-> reject
        high_pressure = {**ok_profile, "mem_used_bytes": 34 * 1024 ** 3}
        v3 = device_contract.darwin_budget_verdict(high_pressure, 4 * 1024 ** 3)
        self.assertFalse(v3["allowed"])
        # 探测未知 -> fail-closed
        v4 = device_contract.darwin_budget_verdict({"state": "unknown"}, 4 * 1024 ** 3)
        self.assertFalse(v4["allowed"])

    def test_darwin_process_release_verdict_requires_footprint_and_pgid_clear(self):
        def fake_released(argv, **_kw):
            if argv[0] == "footprint":
                return subprocess.CompletedProcess(
                    argv, 66, stdout="",
                    stderr="footprint: Unable to find pid for process matching '12345'\n",
                )
            if argv[0] == "ps":
                return subprocess.CompletedProcess(argv, 0, stdout="  1   1\n999 999\n", stderr="")
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="")

        ev_ok = device_contract.darwin_process_release_verdict(
            12345, pgid=12345, runner=fake_released
        )
        self.assertTrue(ev_ok["released"])

        # footprint 仍在（rc=0）-> 不可释放
        def fake_still_graphics(argv, **_kw):
            if argv[0] == "footprint":
                return subprocess.CompletedProcess(
                    argv, 0, stdout="llama-server [12345]: 64-bit Footprint: 715 MB\n", stderr=""
                )
            return subprocess.CompletedProcess(argv, 0, stdout="  1   1\n", stderr="")

        ev_busy = device_contract.darwin_process_release_verdict(
            12345, pgid=12345, runner=fake_still_graphics
        )
        self.assertIs(ev_busy["released"], False)

        # pgid 仍有子进程残留 -> 不可释放
        def fake_pgid_survivor(argv, **_kw):
            if argv[0] == "footprint":
                return subprocess.CompletedProcess(
                    argv, 66, stdout="",
                    stderr="footprint: Unable to find pid for process matching '12345'\n",
                )
            return subprocess.CompletedProcess(argv, 0, stdout="12346 12345\n", stderr="")

        ev_pgid = device_contract.darwin_process_release_verdict(
            12345, pgid=12345, runner=fake_pgid_survivor
        )
        self.assertIs(ev_pgid["released"], False)

        # footprint 工具异常（非 66 / FileNotFoundError）-> unknown (None)
        def fake_tool_err(argv, **_kw):
            raise FileNotFoundError("footprint missing")

        ev_unk = device_contract.darwin_process_release_verdict(
            12345, pgid=12345, runner=fake_tool_err
        )
        self.assertIsNone(ev_unk["released"])


class AtlasInferHardenedLaunchAndWorkstationPolicyTest(unittest.TestCase):
    _GPU_UUID = "GPU-11112222-3333-4444-5555-666677778888"

    def test_workstation_occupancy_policy_default_fail_closed_and_optin_strict(self):
        desktop_row = (
            f"4201, {self._GPU_UUID}, /usr/libexec/xdg-desktop-portal-gnome, 128\n"
            f"4203, {self._GPU_UUID}, /opt/google/chrome/chrome --type=gpu-process --ozone-platform=wayland, 155\n"
        )
        compute_row = f"5201, {self._GPU_UUID}, python3, 4096\n"
        big_gui_row = f"4202, {self._GPU_UUID}, /opt/google/chrome/chrome, 4096\n"

        def make_runner(detailed_stdout, basic_stdout):
            def runner(argv, **_kw):
                joined = " ".join(argv)
                if "process_name,used_gpu_memory" in joined:
                    return subprocess.CompletedProcess(argv, 0, stdout=detailed_stdout, stderr="")
                if "--query-compute-apps=pid,gpu_uuid" in joined:
                    return subprocess.CompletedProcess(argv, 0, stdout=basic_stdout, stderr="")
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="unexpected")
            return runner

        with tempfile.TemporaryDirectory() as td:
            # 默认（未开 allow_desktop_gui）：桌面 GUI 仍按 occupied 拒绝
            mgr = engines.EngineManager(
                Path(td),
                device_runner=make_runner(desktop_row, f"4201, {self._GPU_UUID}\n"),
                platform="linux",
            )
            with self.assertRaises(engines.StartFailed):
                mgr._occupancy_gate_pre_reserve(self._GPU_UUID, spec={})

            # 显式开启 allow_desktop_gui + 上限 1024 MiB：128 MiB 桌面进程放行
            opt_spec = {"occupancy_policy": {"allow_desktop_gui": True, "max_desktop_process_mib": 1024}}
            mgr._occupancy_gate_pre_reserve(self._GPU_UUID, spec=opt_spec)

            # 显式开启但遇到未知计算进程 python3：仍严拒！
            mgr2 = engines.EngineManager(
                Path(td),
                device_runner=make_runner(desktop_row + compute_row, f"4201, {self._GPU_UUID}\n5201, {self._GPU_UUID}\n"),
                platform="linux",
            )
            with self.assertRaises(engines.StartFailed):
                mgr2._occupancy_gate_pre_reserve(self._GPU_UUID, spec=opt_spec)

            # 显式开启但 GUI 进程显存超上限 1024 MiB：仍严拒！
            mgr3 = engines.EngineManager(
                Path(td),
                device_runner=make_runner(big_gui_row, f"4202, {self._GPU_UUID}\n"),
                platform="linux",
            )
            with self.assertRaises(engines.StartFailed):
                mgr3._occupancy_gate_pre_reserve(self._GPU_UUID, spec=opt_spec)

    def test_atlasinfer_hardened_docker_argv_zero_plaintext_token_and_admin_degrade_isolation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "root"
            lease_dir = Path(td) / "leases"
            model_dir = Path(td) / "models"
            model_dir.mkdir(parents=True)
            model_file = model_dir / "demo-model.ninfer"
            model_file.write_bytes(b"synthetic-ninfer-weights")
            model_sha = hashlib.sha256(b"synthetic-ninfer-weights").hexdigest()

            # 启动可控数据面（正常）+ 不可达管理口（测 L02 管理口降级不拖垮数据面）
            with _StubModelServer(models=["demo-served"]) as data_srv:
                captured_run_argv: list[str] = []
                secret_conf_seen: list[Path] = []
                fake_cid = "a" * 64
                running = {"alive": False}

                def fake_docker(argv, timeout=None):
                    cmd = argv[1] if len(argv) > 1 else ""
                    if cmd == "version":
                        return subprocess.CompletedProcess(argv, 0, stdout="29.1.3\n", stderr="")
                    if cmd == "run":
                        captured_run_argv[:] = list(argv)
                        for idx, a in enumerate(argv):
                            if a == "--mount" and idx + 1 < len(argv) and "/run/af-secrets/serve.conf" in argv[idx + 1]:
                                src = argv[idx + 1].split("source=")[1].split(",")[0]
                                secret_conf_seen.append(Path(src))
                        running["alive"] = True
                        return subprocess.CompletedProcess(argv, 0, stdout=fake_cid + "\n", stderr="")
                    if cmd == "inspect":
                        if not captured_run_argv:
                            return subprocess.CompletedProcess(
                                argv, 1, stdout="", stderr="Error: No such object: af-ai1"
                            )
                        inst = next((captured_run_argv[i + 1].split("=", 1)[1]
                                     for i, a in enumerate(captured_run_argv)
                                     if a == "--label" and captured_run_argv[i + 1].startswith("af.instance=")), "")
                        gen = next((captured_run_argv[i + 1].split("=", 1)[1]
                                    for i, a in enumerate(captured_run_argv)
                                    if a == "--label" and captured_run_argv[i + 1].startswith("af.generation=")), "1")
                        if "--format" in argv and "{{json .State}}" in argv:
                            return subprocess.CompletedProcess(
                                argv, 0, stdout=json.dumps({"Running": running["alive"]}), stderr=""
                            )
                        if "--format" in argv and "{{.State.Running}}" in argv:
                            return subprocess.CompletedProcess(
                                argv, 0, stdout=("true\n" if running["alive"] else "false\n"), stderr=""
                            )
                        payload = {
                            "Id": fake_cid,
                            "State": {"Running": running["alive"], "Pid": 55555 if running["alive"] else 0},
                            "Config": {"Labels": {
                                "af.managed": "1",
                                "af.instance": inst,
                                "af.generation": gen,
                                "af.device": self._GPU_UUID,
                            }},
                            "HostConfig": {
                                "DeviceRequests": [{"DeviceIDs": [self._GPU_UUID]}],
                                "PortBindings": {
                                    "8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(data_srv.port)}],
                                    "8081/tcp": [{"HostIp": "127.0.0.1", "HostPort": "1"}],
                                },
                            },
                            "NetworkSettings": {
                                "Ports": (
                                    {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": str(data_srv.port)}]}
                                    if running["alive"] else {}
                                )
                            },
                        }
                        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(payload), stderr="")
                    if cmd == "stop":
                        running["alive"] = False
                        return subprocess.CompletedProcess(argv, 0, stdout=fake_cid + "\n", stderr="")
                    if cmd == "rm":
                        running["alive"] = False
                        return subprocess.CompletedProcess(argv, 0, stdout=fake_cid + "\n", stderr="")
                    return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

                occ_state = {"pids": []}

                def occ_prober():
                    if running["alive"]:
                        return [{"pid": 55555, "uuid": self._GPU_UUID}]
                    return list(occ_state["pids"])

                mgr = engines.EngineManager(
                    root,
                    lease_state_dir=lease_dir,
                    occupancy_prober=occ_prober,
                    stat_reader=lambda _pid: 1700000000.0,
                    platform="linux",
                )
                mgr._docker = fake_docker

                spec = {
                    "type": "docker",
                    "managed_adapter": "atlasinfer",
                    "image": "atlasinfer:0.2.26-sm120a",
                    "pull_policy": "never",
                    "port": data_srv.port,
                    "container_port": 8080,
                    "admin_port": 1,  # 故意指向不可达端口，验证 L02 管理口降级不阻断数据面
                    "admin_container_port": 8081,
                    "models": ["demo-served"],
                    "anthropic_native": True,
                    "openai_native": True,
                    "gpu_role": "exclusive",
                    "device": {"uuid": self._GPU_UUID},
                    "assets": {"model": {"path": str(model_file), "sha256": model_sha}},
                    "params": {"ctx_size": 8192},
                    "ready_timeout": 10,
                }

                with mock.patch.object(
                    engines, "port_owner",
                    side_effect=lambda _p: 55555 if running["alive"] else None,
                ):
                    res = mgr.start("ai1", spec)
                    self.assertEqual(res["status"], "started")
                    # 验证安全加固与零明文令牌
                    self.assertIn("--read-only", captured_run_argv)
                    self.assertIn("--cap-drop=ALL", captured_run_argv)
                    self.assertIn("--stop-timeout", captured_run_argv)
                    self.assertIn("--user", captured_run_argv)
                    self.assertIn(f"127.0.0.1:{data_srv.port}:8080", captured_run_argv)
                    self.assertIn("127.0.0.1:1:8081", captured_run_argv)
                    self.assertEqual(len(secret_conf_seen), 1)
                    conf_path = secret_conf_seen[0]
                    self.assertTrue(conf_path.exists())
                    self.assertEqual(stat.S_IMODE(conf_path.stat().st_mode), 0o600)
                    conf_text = conf_path.read_text(encoding="utf-8")
                    tok_line = [ln for ln in conf_text.splitlines() if ln.startswith("admin-token = ")]
                    self.assertEqual(len(tok_line), 1)
                    token_val = tok_line[0].split(" = ", 1)[1].strip()
                    self.assertEqual(len(token_val), 64)
                    # 零明文令牌在命令行或 -e 环境变量
                    joined_argv = " ".join(captured_run_argv)
                    self.assertNotIn(token_val, joined_argv)
                    self.assertNotIn("ATLASINFER_ADMIN_TOKEN", joined_argv)
                    self.assertNotIn("--admin-token", joined_argv)
                    # L02：管理口不可达时数据面仍就绪，管理面标注 degraded
                    self.assertEqual(res.get("model_evidence", {}).get("state"), "matched")
                    self.assertEqual(res.get("admin_plane", {}).get("state"), "degraded")

                    # 视图投影 model_evidence 与 admin_plane
                    vw = mgr.view({"ai1": spec})["engines"]["ai1"]
                    self.assertEqual(vw["model_evidence"]["state"], "matched")
                    self.assertEqual(vw["admin_plane"]["state"], "degraded")

                    # 停止后令牌文件必须被原子清理
                    orig_docker = fake_docker
                    removed = {"done": False}

                    def fake_docker_stop(argv, timeout=None):
                        if len(argv) > 1 and argv[1] == "rm":
                            removed["done"] = True
                            running["alive"] = False
                            return subprocess.CompletedProcess(argv, 0, stdout=fake_cid + "\n", stderr="")
                        if len(argv) > 1 and argv[1] == "inspect" and removed["done"]:
                            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="Error: No such object")
                        return orig_docker(argv, timeout=timeout)

                    mgr._docker = fake_docker_stop
                    st = mgr.stop("ai1", spec)
                    self.assertEqual(st["status"], "stopped")
                self.assertFalse(conf_path.exists())


class DarwinManagedLifecycleTest(unittest.TestCase):
    """Mac Darwin 统一内存受管生命周期（R4c-c / M01 / M02 / M03）端到端测试。"""

    def test_darwin_metal_start_cross_root_contention_and_footprint_pgid_reclaim(self):
        import sys as _sys
        with tempfile.TemporaryDirectory() as td:
            root_a = Path(td) / "root-a"
            root_b = Path(td) / "root-b"
            lease_dir = Path(td) / "leases"
            assets_dir = Path(td) / "assets"
            assets_dir.mkdir(parents=True)

            # 构造一个最小可运行的 Python stub 冒充 llama-server：输出 Metal -lv 4 日志并伺服 /health + /v1/models
            stub_bin = assets_dir / "fake_llama_server.py"
            stub_bin.write_text(
                "import http.server, json, signal, sys\n"
                "port = int(sys.argv[sys.argv.index('--port') + 1])\n"
                "alias = sys.argv[sys.argv.index('--alias') + 1]\n"
                "mode = sys.argv[sys.argv.index('--mode') + 1] if '--mode' in sys.argv else 'metal'\n"
                "if mode == 'metal':\n"
                "    print('0.00.1 I llama_prepare_model_devices: using device MTL0 (Apple M3 Pro) - 28753 MiB free', flush=True)\n"
                "    print('0.00.2 I load_tensors: offloaded 37/37 layers to GPU', flush=True)\n"
                "else:\n"
                "    print('0.00.2 I load_tensors: offloaded 0/37 layers to GPU', flush=True)\n"
                "class H(http.server.BaseHTTPRequestHandler):\n"
                "    def do_GET(self):\n"
                "        body = json.dumps({'status':'ok','object':'list','data':[{'id':alias,'object':'model'}]}).encode()\n"
                "        self.send_response(200)\n"
                "        self.send_header('Content-Type','application/json')\n"
                "        self.send_header('Content-Length', str(len(body)))\n"
                "        self.end_headers()\n"
                "        self.wfile.write(body)\n"
                "    def log_message(self, *a): pass\n"
                "srv = http.server.HTTPServer(('127.0.0.1', port), H)\n"
                "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
                "srv.serve_forever()\n",
                encoding="utf-8",
            )
            gguf = assets_dir / "qwen3-4b.gguf"
            gguf.write_bytes(b"synthetic-gguf-v1")
            bin_sha = hashlib.sha256(stub_bin.read_bytes()).hexdigest()
            gguf_sha = hashlib.sha256(gguf.read_bytes()).hexdigest()

            import socket as _sock
            with _sock.socket() as s1, _sock.socket() as s2:
                s1.bind(("127.0.0.1", 0))
                s2.bind(("127.0.0.1", 0))
                port_a = s1.getsockname()[1]
                port_b = s2.getsockname()[1]

            def fake_darwin_runner(argv, **_kw):
                if argv[0] == "sysctl":
                    if "machdep.cpu.brand_string" in argv:
                        return subprocess.CompletedProcess(argv, 0, stdout="Apple M3 Pro\n", stderr="")
                    if "hw.memsize" in argv:
                        return subprocess.CompletedProcess(argv, 0, stdout=str(36 * 1024 ** 3) + "\n", stderr="")
                if argv[0] == "vm_stat":
                    # 14 GiB used
                    pages = (14 * 1024 ** 3) // 16384
                    txt = (
                        "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
                        f"Pages active: {pages}.\n"
                        "Pages wired down: 0.\n"
                        "Pages compressed: 0.\n"
                    )
                    return subprocess.CompletedProcess(argv, 0, stdout=txt, stderr="")
                if argv[0] == "footprint":
                    pid_arg = int(argv[2])
                    if engines.pid_alive(pid_arg):
                        return subprocess.CompletedProcess(argv, 0, stdout=f"llama [{pid_arg}]: Footprint: 700 MB\n", stderr="")
                    return subprocess.CompletedProcess(
                        argv, 66, stdout="",
                        stderr=f"footprint: Unable to find pid for process matching '{pid_arg}'\n",
                    )
                if argv[0] == "ps":
                    if "-o" in argv and "pid=,pgid=" in argv:
                        # 仅当目标进程已死时返回无残留 pgid
                        return subprocess.CompletedProcess(argv, 0, stdout="  1   1\n", stderr="")
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="unexpected")

            spec_a = {
                "type": "generic",
                "managed_adapter": "llama_cpp_metal",
                "models": ["qwen3-4b-q4km"],
                "port": port_a,
                "gpu_role": "exclusive",
                "anthropic_native": True,
                "openai_native": True,
                "verify_served_model": True,
                "device": {
                    "domain": device_contract.UNIFIED_MEMORY_DOMAIN,
                    "peak_memory_bytes": 4 * 1024 ** 3,
                },
                "assets": {
                    "binary": {"path": str(stub_bin), "sha256": bin_sha},
                    "model": {"path": str(gguf), "sha256": gguf_sha},
                },
                "launch": {"argv": [_sys.executable, str(stub_bin), "--port", str(port_a), "--alias", "qwen3-4b-q4km"]},
                "ready_timeout": 15,
            }
            spec_b = {**spec_a, "port": port_b,
                      "launch": {"argv": [_sys.executable, str(stub_bin), "--port", str(port_b), "--alias", "qwen3-4b-q4km"]}}

            mgr_a = engines.EngineManager(
                root_a, lease_state_dir=lease_dir,
                device_runner=fake_darwin_runner,
                stat_reader=lambda p: 1700000123.0 if engines.pid_alive(p) else None,
                platform="darwin",
            )
            mgr_b = engines.EngineManager(
                root_b, lease_state_dir=lease_dir,
                device_runner=fake_darwin_runner,
                stat_reader=lambda p: 1700000123.0 if engines.pid_alive(p) else None,
                platform="darwin",
            )

            try:
                res = mgr_a.start("metal1", spec_a)
                self.assertEqual(res["status"], "started")
                self.assertEqual(res["device_key"], device_contract.UNIFIED_MEMORY_DOMAIN)
                self.assertTrue(res["metal_evidence"]["verified"])
                self.assertEqual(res["model_evidence"]["state"], "matched")
                row = host_leases.lookup(lease_dir, device_contract.UNIFIED_MEMORY_DOMAIN)
                self.assertIsNotNone(row)
                self.assertEqual(row["state"], "lease")

                # K03/M03 跨根争抢：Root B 拒绝且零写账零信号
                with self.assertRaises(engines.StartFailed):
                    mgr_b.start("metal1", spec_b)
                self.assertTrue(engines.pid_alive(res["pid"]))

                # 正常受管停止：footprint + pgid + holder + port 齐证释放租约
                st = mgr_a.stop("metal1", spec_a)
                self.assertEqual(st["status"], "stopped")
                self.assertIsNone(host_leases.lookup(lease_dir, device_contract.UNIFIED_MEMORY_DOMAIN))

                # 负例①：符号链接替换 GGUF -> 发射前拒
                sym_gguf = assets_dir / "symlink.gguf"
                sym_gguf.symlink_to(gguf)
                bad_sym_spec = {
                    **spec_a,
                    "assets": {
                        "binary": {"path": str(stub_bin), "sha256": bin_sha},
                        "model": {"path": str(sym_gguf), "sha256": gguf_sha},
                    },
                }
                with self.assertRaises(engines.StartFailed):
                    mgr_a.start("metal_sym", bad_sym_spec)

                # 负例②：仅 CPU (offloaded 0/37) -> Metal 就绪门拒绝，保留 pending_reclaim（不标就绪）
                cpu_spec = {
                    **spec_a,
                    "launch": {"argv": [_sys.executable, str(stub_bin), "--port", str(port_a),
                                        "--alias", "qwen3-4b-q4km", "--mode", "cpu"]},
                }
                with self.assertRaises(engines.EngineOpError) as ctx_err:
                    mgr_a.start("metal_cpu", cpu_spec)
                self.assertEqual(ctx_err.exception.http, 409)
                self.assertEqual(ctx_err.exception.code, engines.PENDING_RECLAIM_CODE)
            finally:
                # 兜底清理任何仍在跑的测试子进程
                for rdir in (root_a, root_b):
                    data = engines.StateStore(rdir).read().get("engines") or {}
                    for ent in data.values():
                        if isinstance(ent, dict) and ent.get("pid") and engines.pid_alive(ent["pid"]):
                            try:
                                os.kill(ent["pid"], 15)
                            except OSError:
                                pass
                row_left = host_leases.lookup(lease_dir, device_contract.UNIFIED_MEMORY_DOMAIN)
                if row_left and isinstance(row_left.get("holder"), dict):
                    p_left = row_left["holder"].get("pid")
                    if p_left and engines.pid_alive(p_left):
                        try:
                            os.kill(p_left, 15)
                        except OSError:
                            pass


class FormalPacksCatalogTest(unittest.TestCase):
    def test_catalog_contains_formal_llama_cpp_metal_and_atlasinfer_entries(self):
        cat = packs_mod.load_catalog()
        by_id = {p["pack_id"]: p for p in cat}
        self.assertIn("llm.llama-cpp-metal", by_id)
        self.assertIn("llm.atlasinfer", by_id)
        # 既有合成占位条目继续保留
        self.assertIn("llm.llama-cpp-metal-synth", by_id)
        self.assertIn("llm.ninfer", by_id)
        self.assertEqual(by_id["llm.llama-cpp-metal"]["platforms"], ["darwin"])
        self.assertFalse(by_id["llm.llama-cpp-metal"].get("synthetic_placeholder", False))
        self.assertEqual(by_id["llm.atlasinfer"]["platforms"], ["linux"])

    def test_validate_engines_accepts_p2_fields_and_rejects_malformed(self):
        valid = {
            "e_ok": {
                "type": "generic",
                "models": ["m1"],
                "port": 18080,
                "gpu_role": "exclusive",
                "anthropic_native": True,
                "openai_native": True,
                "managed_adapter": "llama_cpp_metal",
                "verify_served_model": True,
                "task": "llm",
                "launch": {"argv": ["/usr/bin/true"]},
            }
        }
        self.assertEqual(engine_handlers._validate_engines(valid), [])
        bad = {
            "e_bad": {
                **valid["e_ok"],
                "managed_adapter": "unknown_adapter",
                "admin_port": "not-int",
                "occupancy_policy": {"allow_desktop_gui": "yes", "max_desktop_process_mib": 99999},
            }
        }
        issues = engine_handlers._validate_engines(bad)
        self.assertGreaterEqual(len(issues), 4)

    def test_packs_install_http_llama_cpp_metal_and_atlasinfer(self):
        import urllib.error
        import urllib.request
        from tests._harness import GatewayFixture

        def req(url, method="GET", body=None):
            data = json.dumps(body).encode() if body is not None else None
            r = urllib.request.Request(url, data=data, method=method)
            if data:
                r.add_header("Content-Type", "application/json")
            try:
                with urllib.request.urlopen(r, timeout=15) as resp:
                    return resp.status, json.loads(resp.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())

        def wait_done(base, pid):
            deadline = time.time() + 10
            while time.time() < deadline:
                _, st = req(f"{base}/admin/packs/status")
                rec = next((x for x in st["packs"] if x["pack_id"] == pid), None)
                if rec and rec.get("stage") in ("installed", "failed"):
                    return rec
                time.sleep(0.1)
            raise AssertionError("pack install timeout")

        with tempfile.TemporaryDirectory() as td:
            bin_f = Path(td) / "llama-server"
            bin_f.write_bytes(b"fake-llama-binary")
            bin_sha = hashlib.sha256(bin_f.read_bytes()).hexdigest()
            mdl_f = Path(td) / "qwen3-4b.gguf"
            mdl_f.write_bytes(b"fake-gguf-weights")
            mdl_sha = hashlib.sha256(mdl_f.read_bytes()).hexdigest()
            sym_f = Path(td) / "sym.gguf"
            sym_f.symlink_to(mdl_f)

            # 1) Mac darwin 平台安装 llm.llama-cpp-metal
            fx = GatewayFixture()
            try:
                with mock.patch.object(engine_handlers, "_host_platform_key", return_value="darwin"), \
                        mock.patch.object(packs_mod, "detect_platform", return_value="darwin-arm"), \
                        mock.patch.object(packs_mod, "detect_total_memory_mb", return_value=36864):
                    # 缺资产 -> 422
                    code, _ = req(f"{fx.base_url}/admin/packs/install", "POST",
                                  {"pack_id": "llm.llama-cpp-metal"})
                    self.assertEqual(code, 422)
                    # symlink 资产 -> 422
                    code, _ = req(f"{fx.base_url}/admin/packs/install", "POST", {
                        "pack_id": "llm.llama-cpp-metal",
                        "binary_path": str(bin_f),
                        "binary_sha256": bin_sha,
                        "model_path": str(sym_f),
                        "model_sha256": mdl_sha,
                    })
                    self.assertEqual(code, 422)
                    # 合法资产 -> 202 并写出服务端安全模板 spec
                    code, _ = req(f"{fx.base_url}/admin/packs/install", "POST", {
                        "pack_id": "llm.llama-cpp-metal",
                        "binary_path": str(bin_f),
                        "binary_sha256": bin_sha,
                        "model_path": str(mdl_f),
                        "model_sha256": mdl_sha,
                        "model_alias": "qwen3-4b-q4km",
                        "ctx_size": 4096,
                    })
                    self.assertEqual(code, 202)
                    rec = wait_done(fx.base_url, "llm.llama-cpp-metal")
                    self.assertEqual(rec["stage"], "installed", rec)
                    _, eng_cfg = req(f"{fx.base_url}/admin/engines")
                    sp = eng_cfg["engines"]["llm.llama-cpp-metal"]
                    self.assertEqual(sp["managed_adapter"], "llama_cpp_metal")
                    self.assertTrue(sp["anthropic_native"])
                    self.assertTrue(sp["openai_native"])
                    self.assertEqual(sp["device"]["domain"], device_contract.UNIFIED_MEMORY_DOMAIN)
                    self.assertIn("--device", sp["launch"]["argv"])
                    self.assertIn("MTL0", sp["launch"]["argv"])
                    self.assertIn("-lv", sp["launch"]["argv"])
            finally:
                fx.stop()
                fx.cleanup()

            # 2) Linux 平台安装 llm.atlasinfer
            fx2 = GatewayFixture()
            try:
                with mock.patch.object(engine_handlers, "_host_platform_key", return_value="linux"), \
                        mock.patch.object(packs_mod, "detect_platform", return_value="linux-nvidia"), \
                        mock.patch.object(packs_mod, "detect_total_memory_mb", return_value=65536):
                    code, _ = req(f"{fx2.base_url}/admin/packs/install", "POST", {
                        "pack_id": "llm.atlasinfer",
                        "image_override": "atlasinfer:0.2.26-sm120a",
                        "model_path": str(mdl_f),
                        "model_sha256": mdl_sha,
                        "model_alias": "muse-glimmer-30b",
                        "device": {"uuid": "GPU-11112222-3333-4444-5555-666677778888"},
                        "ctx_size": 8192,
                    })
                    self.assertEqual(code, 202)
                    rec2 = wait_done(fx2.base_url, "llm.atlasinfer")
                    self.assertEqual(rec2["stage"], "installed", rec2)
                    _, eng_cfg2 = req(f"{fx2.base_url}/admin/engines")
                    sp2 = eng_cfg2["engines"]["llm.atlasinfer"]
                    self.assertEqual(sp2["managed_adapter"], "atlasinfer")
                    self.assertTrue(sp2["anthropic_native"])
                    self.assertTrue(sp2["openai_native"])
                    self.assertIsInstance(sp2["admin_port"], int)
                    self.assertNotEqual(sp2["admin_port"], sp2["port"])
            finally:
                fx2.stop()
                fx2.cleanup()


if __name__ == "__main__":
    unittest.main()
