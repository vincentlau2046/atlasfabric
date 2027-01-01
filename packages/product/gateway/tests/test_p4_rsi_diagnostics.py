"""P4 (0.1.74) 只读 9 字段 RSI 诊断、负例注入矩阵与架构边界 TDD 测试套（L04 / K12）。"""
from __future__ import annotations

import ast
import http.server
import json
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import config as config_mod
from atlasfabric_gateway import device_contract, readiness
from tests._harness import GatewayFixture

EXPECTED_RSI_KEYS = frozenset({
    "deployment_id",
    "runtime_generation",
    "observed_at",
    "collection_state",
    "reason_code",
    "engine_version",
    "runtime_state",
    "served_model",
    "queue_depth",
})


def _http_raw(url: str, headers: dict | None = None):
    req = urllib.request.Request(url, method="GET")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, dict(r.headers), json.loads(r.read())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            body = json.loads(raw)
        except Exception:
            body = {"raw": raw.decode("utf-8", errors="replace")}
        return e.code, dict(e.headers), body


class _AdminStubServer:
    def __init__(self, handler_fn):
        self.handler_fn = handler_fn
        self.hits = 0
        self.last_auth = None
        outer = self

        class _H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.hits += 1
                outer.last_auth = self.headers.get("Authorization")
                outer.handler_fn(self)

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


class P4RsiDiagnosticsTest(unittest.TestCase):
    def setUp(self):
        self.fx = GatewayFixture()
        self.base = self.fx.base_url

    def tearDown(self):
        self.fx.stop()
        self.fx.cleanup()

    def _seed_atlasinfer_engine(self, eid: str, admin_port: int | None, *,
                                running: bool = True,
                                inst_id: str = "inst-rsi-001",
                                gen: int = 2,
                                token_file: str | None = None):
        view = config_mod.read_engines(self.fx.root)
        engs = dict(view["engines"])
        spec = {
            "type": "docker",
            "managed_adapter": "atlasinfer",
            "task": "llm",
            "models": ["glimmer-30b"],
            "port": 18520,
            "gpu_role": "exclusive",
            "image": "atlasinfer:0.2.26-sm120a",
            "device": {"uuid": "GPU-11111111-2222-3333-4444-555555555555"},
            "launch": {"argv": ["serve"]},
        }
        if admin_port is not None:
            spec["admin_port"] = admin_port
        engs[eid] = spec
        config_mod.write_engines(self.fx.root, engs, view["revision"])
        if running:
            ent = {
                "container_id": "a" * 64,
                "port": 18520,
                "started_at": "2026-12-31T00:00:00+00:00",
                "instance_id": inst_id,
                "generation": gen,
                "health": "healthy",
            }
            if token_file is not None:
                ent["admin_config_path"] = token_file
            self.fx.server.mgr.store.set_engine(eid, ent)
            self.fx.server.mgr.note_health(eid, "healthy", spec=spec)
        return spec

    def test_live_schema_mapping_strict_9_field_whitelist_and_no_side_effects(self):
        """实测 atlasinfer:0.2.26 字段映射 + 剥离全部额外内部字段 + 零写健康账本。"""
        raw_status = {
            "build_version": "0.2.26+0015d7881",
            "state": "L0_ACTIVE",
            "model_id": "Glimmer-30B-NVFP4",
            "queued_requests": 3,
            # 必须被白名单彻底剥离的额外敏感/调试字段
            "cgroup_memory_limit": 999999999,
            "host_cache_bytes": 123456,
            "specstitch": {"enabled": True},
            "admin_token": "SECRET-MUST-NOT-LEAK",
            "model_path": "/srv/internal/secret/model.ninfer",
            "debug_trace": "raw-internal-dump",
        }

        def _ok(h):
            body = json.dumps(raw_status).encode()
            h.send_response(200)
            h.send_header("Content-Type", "application/json")
            h.send_header("Content-Length", str(len(body)))
            h.end_headers()
            h.wfile.write(body)

        with _AdminStubServer(_ok) as admin_srv:
            cfg_info = readiness.prepare_atlasinfer_config_file(
                self.fx.root, "inst-rsi-001", max_context=8192, model_id="glimmer-30b")
            cfg_path = cfg_info["path"]
            tok = next(
                ln.split("=", 1)[1].strip()
                for ln in Path(cfg_path).read_text(encoding="utf-8").splitlines()
                if ln.startswith("admin-token")
            )
            try:
                spec = self._seed_atlasinfer_engine(
                    "ai1", admin_srv.port, running=True,
                    inst_id="inst-rsi-001", gen=2, token_file=str(cfg_path))
                health_before = self.fx.server.mgr.cached_health("ai1", spec)
                rev_before = config_mod.read_engines(self.fx.root)["revision"]

                with mock.patch.object(self.fx.server.mgr, "classify", return_value=("owned", "af-ai1")):
                    code, hdrs, body = _http_raw(f"{self.base}/admin/diagnostics/rsi/ai1")

                self.assertEqual(code, 200, body)
                self.assertIn("no-store", hdrs.get("Cache-Control", "").lower())
                self.assertEqual(set(body.keys()), EXPECTED_RSI_KEYS)
                self.assertEqual(body["deployment_id"], "ai1")
                self.assertEqual(body["runtime_generation"], 2)
                self.assertTrue(isinstance(body["observed_at"], str) and body["observed_at"])
                self.assertEqual(body["collection_state"], "ok")
                self.assertIsNone(body["reason_code"])
                self.assertEqual(body["engine_version"], "0.2.26+0015d7881")
                self.assertEqual(body["runtime_state"], "L0_ACTIVE")
                self.assertEqual(body["served_model"], "Glimmer-30B-NVFP4")
                self.assertEqual(body["queue_depth"], 3)
                # 令牌仅发向回环管理口，响应零泄露
                self.assertEqual(admin_srv.last_auth, f"Bearer {tok}")
                self.assertNotIn(tok, json.dumps(body))
                self.assertNotIn("SECRET-MUST-NOT-LEAK", json.dumps(body))
                # 零副作用：不改配置修订与路由健康账本
                self.assertEqual(config_mod.read_engines(self.fx.root)["revision"], rev_before)
                self.assertEqual(self.fx.server.mgr.cached_health("ai1", spec), health_before)
            finally:
                readiness.cleanup_atlasinfer_config_file(self.fx.root, "ai1")

    def test_l04_negative_injection_matrix_and_health_ledger_isolation(self):
        """L04 全负例矩阵：失联、重定向、超限、超时、过期代、错实例、结构失配；且均不污染健康账本。"""
        from atlasfabric_gateway import rsi_diagnostics

        # 1) 重定向拒绝（不跟随 302）
        def _redir(h):
            h.send_response(302)
            h.send_header("Location", "http://127.0.0.1:9/evil")
            h.end_headers()

        with _AdminStubServer(_redir) as srv:
            spec = self._seed_atlasinfer_engine("ai_r", srv.port, running=True, gen=2)
            with mock.patch.object(self.fx.server.mgr, "classify", return_value=("owned", "af-ai_r")):
                code, _, body = _http_raw(f"{self.base}/admin/diagnostics/rsi/ai_r")
            self.assertEqual(code, 200, body)
            self.assertEqual(set(body.keys()), EXPECTED_RSI_KEYS)
            self.assertEqual(body["collection_state"], "degraded")
            self.assertEqual(body["reason_code"], "redirect_rejected")
            self.assertEqual(self.fx.server.mgr.cached_health("ai_r", spec), "healthy")

        # 2) 响应超限 (>256 KiB)
        def _oversize(h):
            big = (b'{"build_version":"0.2.26","pad":"' + b"A" * (300 * 1024) + b'"}')
            h.send_response(200)
            h.send_header("Content-Type", "application/json")
            h.send_header("Content-Length", str(len(big)))
            h.end_headers()
            h.wfile.write(big)

        with _AdminStubServer(_oversize) as srv:
            spec = self._seed_atlasinfer_engine("ai_big", srv.port, running=True, gen=2)
            with mock.patch.object(self.fx.server.mgr, "classify", return_value=("owned", "af-ai_big")):
                code, _, body = _http_raw(f"{self.base}/admin/diagnostics/rsi/ai_big")
            self.assertEqual(code, 200, body)
            self.assertEqual(body["collection_state"], "degraded")
            self.assertEqual(body["reason_code"], "response_too_large")
            self.assertIsNone(body["engine_version"])

        # 3) 管理口超时
        def _slow(h):
            time.sleep(0.5)
            h.send_response(200)
            h.end_headers()

        with _AdminStubServer(_slow) as srv:
            spec = self._seed_atlasinfer_engine("ai_slow", srv.port, running=True, gen=2)
            with mock.patch.object(self.fx.server.mgr, "classify", return_value=("owned", "af-ai_slow")):
                res = rsi_diagnostics.collect_rsi_diagnostics(
                    "ai_slow", spec, mgr=self.fx.server.mgr, timeout_s=0.1)
            self.assertEqual(set(res.keys()), EXPECTED_RSI_KEYS)
            self.assertEqual(res["collection_state"], "degraded")
            self.assertEqual(res["reason_code"], "admin_timeout")
            self.assertEqual(self.fx.server.mgr.cached_health("ai_slow", spec), "healthy")

        # 4) 管理口失联
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        closed_port = s.getsockname()[1]
        s.close()
        spec = self._seed_atlasinfer_engine("ai_down", closed_port, running=True, gen=2)
        with mock.patch.object(self.fx.server.mgr, "classify", return_value=("owned", "af-ai_down")):
            code, _, body = _http_raw(f"{self.base}/admin/diagnostics/rsi/ai_down")
        self.assertEqual(code, 200, body)
        self.assertEqual(body["collection_state"], "unavailable")
        self.assertEqual(body["reason_code"], "admin_unreachable")
        self.assertEqual(self.fx.server.mgr.cached_health("ai_down", spec), "healthy")

        # 5) 过期代 (?generation=1 != 2) 与 6) 错实例 (?instance_id=wrong) -> 零探测
        def _never(h):
            h.send_response(200)
            h.end_headers()

        with _AdminStubServer(_never) as srv:
            self._seed_atlasinfer_engine("ai_gen", srv.port, running=True, inst_id="inst-ok", gen=2)
            with mock.patch.object(self.fx.server.mgr, "classify", return_value=("owned", "af-ai_gen")):
                c_g, _, b_g = _http_raw(f"{self.base}/admin/diagnostics/rsi/ai_gen?generation=1")
                self.assertEqual(c_g, 200, b_g)
                self.assertEqual(b_g["collection_state"], "stale_generation")
                self.assertEqual(b_g["reason_code"], "stale_generation")

                c_i, _, b_i = _http_raw(f"{self.base}/admin/diagnostics/rsi/ai_gen?instance_id=inst-other")
                self.assertEqual(c_i, 200, b_i)
                self.assertEqual(b_i["collection_state"], "ineligible")
                self.assertEqual(b_i["reason_code"], "instance_mismatch")
                self.assertEqual(srv.hits, 0)

        # 7) 结构失配（无任何已验证字段）+ 部分缺失诚实置 None
        def _bad_schema(h):
            raw = json.dumps({"foo": "bar", "nested": {"x": 1}}).encode()
            h.send_response(200)
            h.send_header("Content-Type", "application/json")
            h.send_header("Content-Length", str(len(raw)))
            h.end_headers()
            h.wfile.write(raw)

        with _AdminStubServer(_bad_schema) as srv:
            self._seed_atlasinfer_engine("ai_schema", srv.port, running=True, gen=2)
            with mock.patch.object(self.fx.server.mgr, "classify", return_value=("owned", "af-ai_schema")):
                c_s, _, b_s = _http_raw(f"{self.base}/admin/diagnostics/rsi/ai_schema")
            self.assertEqual(c_s, 200, b_s)
            self.assertEqual(b_s["collection_state"], "degraded")
            self.assertEqual(b_s["reason_code"], "schema_mismatch")
            self.assertIsNone(b_s["engine_version"])
            self.assertIsNone(b_s["queue_depth"])

    def test_non_atlasinfer_ineligible_unknown_404_and_k12_architecture_boundary(self):
        # 非 AtlasInfer 引擎（如 Mac llama_cpp_metal）-> ineligible 且零探测
        view = config_mod.read_engines(self.fx.root)
        engs = dict(view["engines"])
        engs["mac_llama"] = {
            "type": "generic",
            "managed_adapter": "llama_cpp_metal",
            "models": ["qwen-4b"],
            "port": 18599,
            "gpu_role": "exclusive",
            "device": {"domain": device_contract.UNIFIED_MEMORY_DOMAIN, "peak_memory_bytes": 1024 ** 3},
            "launch": {"argv": ["/usr/bin/true"]},
        }
        config_mod.write_engines(self.fx.root, engs, view["revision"])

        c1, h1, b1 = _http_raw(f"{self.base}/admin/diagnostics/rsi/mac_llama")
        self.assertEqual(c1, 200, b1)
        self.assertIn("no-store", h1.get("Cache-Control", "").lower())
        self.assertEqual(set(b1.keys()), EXPECTED_RSI_KEYS)
        self.assertEqual(b1["collection_state"], "ineligible")
        self.assertEqual(b1["reason_code"], "not_atlasinfer")

        # 未知引擎 -> 404
        c2, h2, b2 = _http_raw(f"{self.base}/admin/diagnostics/rsi/nonexistent")
        self.assertEqual(c2, 404, b2)
        self.assertEqual(b2.get("error"), "no_such_engine")
        self.assertIn("no-store", h2.get("Cache-Control", "").lower())

        # 非法 generation -> 400
        c3, _, b3 = _http_raw(f"{self.base}/admin/diagnostics/rsi/mac_llama?generation=notanint")
        self.assertEqual(c3, 400, b3)

        # K12 架构边界：rsi_diagnostics.py 独立于 server / pools / cloud_handlers
        src_path = Path(__file__).resolve().parent.parent / "atlasfabric_gateway" / "rsi_diagnostics.py"
        tree = ast.parse(src_path.read_text(encoding="utf-8"))
        forbidden = {"server", "pools", "pools_http", "cloud_handlers", "engine_handlers", "config_handlers"}
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".")[-1])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported.add(node.module.split(".")[-1])
                for alias in node.names:
                    imported.add(alias.name)
        self.assertEqual(imported & forbidden, set(), f"rsi_diagnostics 违反 K12 分层边界: {imported & forbidden}")


if __name__ == "__main__":
    unittest.main()
