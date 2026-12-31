"""P3 (0.1.73) 三入口统一受管资格、任务防串、别名碰撞与零出站保障 TDD 测试套（K07–K09, K11）。"""
from __future__ import annotations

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
from atlasfabric_gateway import device_contract, engines, host_leases, pools as pools_mod
from tests._harness import GatewayFixture, put_upstreams_http


def _http(url: str, method: str = "GET", body: dict | None = None,
          headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw.decode("utf-8", errors="replace")}


class _CountingStub:
    def __init__(self, *, model_id: str = "shared-chat"):
        self.model_id = model_id
        self.chat_hits = 0
        self.msg_hits = 0
        outer = self

        class _H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps({
                    "status": "ok",
                    "object": "list",
                    "data": [{"id": outer.model_id, "object": "model"}],
                }).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                ln = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(ln)
                if self.path.endswith("/messages"):
                    outer.msg_hits += 1
                    resp = {
                        "id": "msg_1", "type": "message", "role": "assistant",
                        "model": outer.model_id,
                        "content": [{"type": "text", "text": "ok"}],
                        "stop_reason": "end_turn",
                        "usage": {"input_tokens": 1, "output_tokens": 1},
                    }
                else:
                    outer.chat_hits += 1
                    resp = {
                        "id": "chatcmpl_1", "object": "chat.completion",
                        "created": 1700000000, "model": outer.model_id,
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                    }
                raw = json.dumps(resp).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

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


class P3UnifiedManagedEligibilityTest(unittest.TestCase):
    """P3 三入口统一受管资格、零出站、任务防串与别名碰撞门禁。"""

    def setUp(self):
        self.fx = GatewayFixture()
        self.base = self.fx.base_url
        _http(f"{self.base}/admin/keys", "PUT",
              {"expected_revision": 0, "keys": [{"id": "k1", "key": "gw-p3-key"}]})
        self.auth = {"Authorization": "Bearer gw-p3-key"}

    def tearDown(self):
        self.fx.stop()
        self.fx.cleanup()

    def _write_managed_engine_direct(self, eid: str, spec: dict, *,
                                     ready: bool = False,
                                     model_evidence: dict | None = None,
                                     entry_gen: int = 1,
                                     lease_gen: int = 1,
                                     inst_id: str = "inst-p3-001"):
        """直接写盘构造受管引擎配置、实例记录、运行账本与宿主租约（隔离单测）。"""
        view = config_mod.read_engines(self.fx.root)
        engs = dict(view["engines"])
        engs[eid] = spec
        config_mod.write_engines(self.fx.root, engs, view["revision"])
        if ready:
            key = f"gpu:{spec['device']['uuid']}" if "uuid" in (spec.get("device") or {}) \
                else device_contract.UNIFIED_MEMORY_DOMAIN
            inst_dir = self.fx.root / "data" / "engine-instances"
            inst_dir.mkdir(parents=True, exist_ok=True)
            (inst_dir / f"{eid}.json").write_text(json.dumps({
                "instance_id": inst_id,
                "generation": entry_gen,
                "resource_key": key,
                "config_fingerprint": "fp-test",
            }), encoding="utf-8")
            # 写宿主租约行
            lease_dir = self.fx.server.mgr.lease_state_dir
            os.makedirs(lease_dir, mode=0o700, exist_ok=True)
            leases_path = Path(lease_dir) / "leases.json"
            leases = json.loads(leases_path.read_text()) if leases_path.exists() else {}
            leases[key] = {
                "resource_key": key,
                "state": "lease",
                "root": str(self.fx.root),
                "instance_id": inst_id,
                "generation": lease_gen,
                "port": spec["port"],
                "holder": {"pid": os.getpid(), "start_time": 1700000000.0},
            }
            leases_path.write_text(json.dumps(leases), encoding="utf-8")
            ent = {
                "pid": os.getpid(),
                "port": spec["port"],
                "started_at": "2026-12-31T00:00:00+00:00",
                "device_key": key,
                "device_declared": spec.get("device"),
                "instance_id": inst_id,
                "generation": entry_gen,
                "health": "healthy",
            }
            if model_evidence is not None:
                ent["model_evidence"] = model_evidence
            self.fx.server.mgr.store.set_engine(eid, ent)
            self.fx.server.mgr.note_health(eid, "healthy", spec=spec)

    def test_managed_bare_and_local_prefix_zero_outbound_when_unready_or_stale_evidence(self):
        with _CountingStub(model_id="managed-chat") as remote_spy, \
                _CountingStub(model_id="managed-chat") as local_spy:
            # 远端也有同名模型 managed-chat
            put_upstreams_http(self.base, {
                "remote1": {
                    "base_url": f"http://127.0.0.1:{remote_spy.port}",
                    "api_key": "rem-key",
                    "models": ["managed-chat"],
                }
            })
            spec = {
                "type": "generic",
                "managed_adapter": "llama_cpp_metal",
                "task": "llm",
                "models": ["managed-chat"],
                "port": local_spy.port,
                "gpu_role": "exclusive",
                "anthropic_native": True,
                "openai_native": True,
                "verify_served_model": True,
                "device": {"domain": device_contract.UNIFIED_MEMORY_DOMAIN, "peak_memory_bytes": 1024 ** 3},
                "launch": {"argv": ["/usr/bin/true"]},
            }
            # 1) 受管本地未启动（stopped）：裸名与 local/ 前缀均严禁落到同名远端！
            self._write_managed_engine_direct("m1", spec, ready=False)
            c1, b1 = _http(
                f"{self.base}/v1/chat/completions", "POST",
                {"model": "managed-chat", "messages": [{"role": "user", "content": "hi"}]},
                self.auth,
            )
            self.assertEqual(c1, 503, b1)
            c2, b2 = _http(
                f"{self.base}/v1/chat/completions", "POST",
                {"model": "local/managed-chat", "messages": [{"role": "user", "content": "hi"}]},
                self.auth,
            )
            self.assertEqual(c2, 503, b2)
            c3, b3 = _http(
                f"{self.base}/v1/messages", "POST",
                {"model": "managed-chat", "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}]},
                {**self.auth, "anthropic-version": "2023-06-01"},
            )
            self.assertEqual(c3, 503, b3)
            self.assertEqual(remote_spy.chat_hits, 0)
            self.assertEqual(remote_spy.msg_hits, 0)

            # 2) 受管本地已启但模型证据 mismatch 或 generation 过期：三入口一致拒绝且零出站
            self._write_managed_engine_direct(
                "m1", spec, ready=True, entry_gen=2, lease_gen=2,
                model_evidence={
                    "state": "mismatch",
                    "served_name": "wrong-model",
                    "instance_id": "inst-p3-001",
                    "generation": 2,
                    "task": "llm",
                },
            )
            with mock.patch.object(self.fx.server.mgr, "classify", return_value=("owned", os.getpid())):
                c4, b4 = _http(
                    f"{self.base}/v1/chat/completions", "POST",
                    {"model": "managed-chat", "messages": [{"role": "user", "content": "hi"}]},
                    self.auth,
                )
                self.assertEqual(c4, 503, b4)
                self.assertEqual(remote_spy.chat_hits, 0)

                # 换代过期证据（generation=1 != entry_gen=2）同样拒绝且零出站
                self._write_managed_engine_direct(
                    "m1", spec, ready=True, entry_gen=2, lease_gen=2,
                    model_evidence={
                        "state": "matched",
                        "served_name": "managed-chat",
                        "instance_id": "inst-p3-001",
                        "generation": 1,
                        "task": "llm",
                    },
                )
                c5, b5 = _http(
                    f"{self.base}/v1/chat/completions", "POST",
                    {"model": "managed-chat", "messages": [{"role": "user", "content": "hi"}]},
                    self.auth,
                )
                self.assertEqual(c5, 503, b5)
                self.assertEqual(remote_spy.chat_hits, 0)

                # 3) 证据 matched 且同代 -> 200 命中本地受管引擎，远端依然 0 命中！
                self._write_managed_engine_direct(
                    "m1", spec, ready=True, entry_gen=2, lease_gen=2,
                    model_evidence={
                        "state": "matched",
                        "served_name": "managed-chat",
                        "instance_id": "inst-p3-001",
                        "generation": 2,
                        "task": "llm",
                    },
                )
                c6, b6 = _http(
                    f"{self.base}/v1/chat/completions", "POST",
                    {"model": "managed-chat", "messages": [{"role": "user", "content": "hi"}]},
                    self.auth,
                )
                self.assertEqual(c6, 200, b6)
                self.assertEqual(local_spy.chat_hits, 1)
                self.assertEqual(remote_spy.chat_hits, 0)

    def test_task_classification_excludes_embedding_rerank_across_all_three_entries(self):
        with _CountingStub(model_id="bge-m3") as emb_spy:
            emb_spec = {
                "type": "generic",
                "managed_adapter": "llama_cpp_metal",
                "task": "embedding",
                "models": ["bge-m3"],
                "port": emb_spy.port,
                "gpu_role": "exclusive",
                "verify_served_model": True,
                "device": {"domain": device_contract.UNIFIED_MEMORY_DOMAIN, "peak_memory_bytes": 512 * 1024 * 1024},
                "launch": {"argv": ["/usr/bin/true"]},
            }
            self._write_managed_engine_direct(
                "emb1", emb_spec, ready=True, entry_gen=1, lease_gen=1,
                model_evidence={
                    "state": "matched", "served_name": "bge-m3",
                    "instance_id": "inst-p3-001", "generation": 1, "task": "embedding",
                },
            )
            # 建 local-only 池引用 bge-m3
            pool_put, _ = _http(f"{self.base}/admin/pools", "PUT", {
                "expected_revision": 0,
                "pools": {
                    "fabric-emb-test": {
                        "enabled": True,
                        "strategy": "priority_failover",
                        "max_attempts": 3,
                        "allowed_locations": ["local"],
                        "allow_cross_location": False,
                        "candidates": [{"id": "c-emb", "kind": "local", "model_name": "bge-m3", "priority": 1}],
                    }
                },
            })
            self.assertEqual(pool_put, 200)

            with mock.patch.object(self.fx.server.mgr, "classify", return_value=("owned", os.getpid())):
                # 1) 直连裸名 Chat -> task_mismatch 拒，零转发
                c1, b1 = _http(
                    f"{self.base}/v1/chat/completions", "POST",
                    {"model": "bge-m3", "messages": [{"role": "user", "content": "hi"}]},
                    self.auth,
                )
                self.assertIn(c1, (400, 503), b1)
                self.assertEqual(b1.get("error"), "task_mismatch", b1)

                # 2) local/bge-m3 Chat -> task_mismatch 拒，零转发
                c2, b2 = _http(
                    f"{self.base}/v1/chat/completions", "POST",
                    {"model": "local/bge-m3", "messages": [{"role": "user", "content": "hi"}]},
                    self.auth,
                )
                self.assertIn(c2, (400, 503), b2)
                self.assertEqual(b2.get("error"), "task_mismatch", b2)

                # 3) 池 dry-run 排除原因为 task_mismatch + 实发 503 零转发
                cd, bd = _http(f"{self.base}/admin/pools/dry-run", "POST",
                               {"pool": "fabric-emb-test", "protocol": "openai"})
                self.assertEqual(cd, 200, bd)
                self.assertEqual(bd["decisions"][0]["reason"], "task_mismatch")
                self.assertFalse(bd["decisions"][0]["included"])

                cp, bp = _http(
                    f"{self.base}/v1/chat/completions", "POST",
                    {"model": "fabric-emb-test", "messages": [{"role": "user", "content": "hi"}]},
                    self.auth,
                )
                self.assertEqual(cp, 503, bp)
                self.assertEqual(emb_spy.chat_hits, 0)

    def test_pool_local_only_zero_outbound_vs_cross_location_fallback(self):
        with _CountingStub(model_id="remote-chat") as remote_spy, \
                _CountingStub(model_id="local-chat") as local_spy:
            put_upstreams_http(self.base, {
                "rem_p": {
                    "base_url": f"http://127.0.0.1:{remote_spy.port}",
                    "api_key": "rem-key",
                    "models": ["remote-chat"],
                }
            })
            spec = {
                "type": "generic",
                "managed_adapter": "llama_cpp_metal",
                "task": "llm",
                "models": ["local-chat"],
                "port": local_spy.port,
                "gpu_role": "exclusive",
                "verify_served_model": True,
                "device": {"domain": device_contract.UNIFIED_MEMORY_DOMAIN, "peak_memory_bytes": 1024 ** 3},
                "launch": {"argv": ["/usr/bin/true"]},
            }
            # 受管引擎运行中但模型证据不匹配 -> 池预览与实发一致视为 local_not_ready
            self._write_managed_engine_direct(
                "m2", spec, ready=True, entry_gen=1, lease_gen=1,
                model_evidence={
                    "state": "mismatch", "served_name": "other",
                    "instance_id": "inst-p3-001", "generation": 1, "task": "llm",
                },
            )
            code, _ = _http(f"{self.base}/admin/pools", "PUT", {
                "expected_revision": 0,
                "pools": {
                    "fabric-local-only": {
                        "enabled": True,
                        "strategy": "priority_failover",
                        "max_attempts": 3,
                        "allowed_locations": ["local"],
                        "allow_cross_location": False,
                        "candidates": [{"id": "l1", "kind": "local", "model_name": "local-chat", "priority": 1}],
                    },
                    "fabric-hybrid": {
                        "enabled": True,
                        "strategy": "priority_failover",
                        "max_attempts": 3,
                        "allowed_locations": ["local", "cloud"],
                        "allow_cross_location": True,
                        "candidates": [
                            {"id": "l1-hyb", "kind": "local", "model_name": "local-chat", "priority": 1},
                            {"id": "r1-hyb", "kind": "profile", "profile": "rem_p", "model": "remote-chat", "priority": 2},
                        ],
                    },
                },
            })
            self.assertEqual(code, 200)

            with mock.patch.object(self.fx.server.mgr, "classify", return_value=("owned", os.getpid())):
                # local-only 池：预览 local_not_ready（带 hint）+ 实发 503 零出站
                cd, bd = _http(f"{self.base}/admin/pools/dry-run", "POST",
                               {"pool": "fabric-local-only", "protocol": "openai"})
                self.assertEqual(cd, 200)
                self.assertEqual(bd["decisions"][0]["reason"], "local_not_ready")
                self.assertIn("hint", bd["decisions"][0])

                cp1, _ = _http(
                    f"{self.base}/v1/chat/completions", "POST",
                    {"model": "fabric-local-only", "messages": [{"role": "user", "content": "hi"}]},
                    self.auth,
                )
                self.assertEqual(cp1, 503)
                self.assertEqual(remote_spy.chat_hits, 0)
                self.assertEqual(local_spy.chat_hits, 0)

                # hybrid 跨位置池：允许按预算回退至远端
                cp2, _ = _http(
                    f"{self.base}/v1/chat/completions", "POST",
                    {"model": "fabric-hybrid", "messages": [{"role": "user", "content": "hi"}]},
                    self.auth,
                )
                self.assertEqual(cp2, 200)
                self.assertEqual(remote_spy.chat_hits, 1)
                self.assertEqual(local_spy.chat_hits, 0)

    def test_managed_alias_collision_rejected_at_registration(self):
        put_upstreams_http(self.base, {
            "u_rem": {"base_url": "http://127.0.0.1:9", "api_key": "k", "models": ["clash-model"]}
        })
        c_pool, _ = _http(f"{self.base}/admin/pools", "PUT", {
            "expected_revision": 0,
            "pools": {
                "fabric-clash-pool": {
                    "enabled": True,
                    "strategy": "priority_failover",
                    "max_attempts": 3,
                    "allowed_locations": ["cloud"],
                    "allow_cross_location": False,
                    "candidates": [{"id": "c1", "kind": "profile", "profile": "u_rem", "model": "clash-model", "priority": 1}],
                }
            },
        })
        self.assertEqual(c_pool, 200)

        # 受管引擎声明与远程裸名冲突 -> 409 alias_conflict，零写入
        c_rem, b_rem = _http(f"{self.base}/admin/engines", "PUT", {
            "expected_revision": 0,
            "engines": {
                "m_clash": {
                    "type": "generic",
                    "managed_adapter": "llama_cpp_metal",
                    "models": ["clash-model"],
                    "port": 18411,
                    "gpu_role": "exclusive",
                    "device": {"domain": device_contract.UNIFIED_MEMORY_DOMAIN, "peak_memory_bytes": 1024 ** 3},
                    "launch": {"argv": ["/usr/bin/true"]},
                }
            },
        })
        self.assertEqual(c_rem, 409, b_rem)
        self.assertEqual(b_rem.get("error"), "alias_conflict")

        # 受管引擎声明与现有池名冲突 -> 409 alias_conflict
        c_p, b_p = _http(f"{self.base}/admin/engines", "PUT", {
            "expected_revision": 0,
            "engines": {
                "m_clash2": {
                    "type": "generic",
                    "managed_adapter": "llama_cpp_metal",
                    "models": ["fabric-clash-pool"],
                    "port": 18412,
                    "gpu_role": "exclusive",
                    "device": {"domain": device_contract.UNIFIED_MEMORY_DOMAIN, "peak_memory_bytes": 1024 ** 3},
                    "launch": {"argv": ["/usr/bin/true"]},
                }
            },
        })
        self.assertEqual(c_p, 409, b_p)
        self.assertEqual(b_p.get("error"), "alias_conflict")

        # 确认零写入（revision 仍为 0，engines 为空）
        c_get, b_get = _http(f"{self.base}/admin/engines")
        self.assertEqual(c_get, 200)
        self.assertEqual(b_get["revision"], 0)
        self.assertEqual(b_get["engines"], {})

    def test_rerank_exclusion_and_routing_explain_consistency(self):
        with _CountingStub(model_id="rerank-v1") as rr_spy, \
                _CountingStub(model_id="m-explain-chat") as rem_spy:
            put_upstreams_http(self.base, {
                "rem_exp": {
                    "base_url": f"http://127.0.0.1:{rem_spy.port}",
                    "api_key": "k",
                    "models": ["m-explain-chat"],
                }
            })
            rr_spec = {
                "type": "generic",
                "managed_adapter": "llama_cpp_metal",
                "task": "rerank",
                "models": ["rerank-v1"],
                "port": rr_spy.port,
                "gpu_role": "exclusive",
                "verify_served_model": True,
                "device": {"domain": device_contract.UNIFIED_MEMORY_DOMAIN, "peak_memory_bytes": 512 * 1024 * 1024},
                "launch": {"argv": ["/usr/bin/true"]},
            }
            chat_spec = {
                "type": "generic",
                "managed_adapter": "llama_cpp_metal",
                "task": "llm",
                "models": ["m-explain-chat"],
                "port": 18419,
                "gpu_role": "exclusive",
                "verify_served_model": True,
                "device": {"domain": device_contract.UNIFIED_MEMORY_DOMAIN, "peak_memory_bytes": 512 * 1024 * 1024},
                "launch": {"argv": ["/usr/bin/true"]},
            }
            self._write_managed_engine_direct(
                "rr1", rr_spec, ready=True, entry_gen=1, lease_gen=1,
                model_evidence={
                    "state": "matched", "served_name": "rerank-v1",
                    "instance_id": "inst-p3-001", "generation": 1, "task": "rerank",
                },
            )
            self._write_managed_engine_direct(
                "mc1", chat_spec, ready=True, entry_gen=3, lease_gen=3,
                model_evidence={
                    "state": "mismatch", "served_name": "wrong",
                    "instance_id": "inst-p3-001", "generation": 3, "task": "llm",
                },
            )
            with mock.patch.object(self.fx.server.mgr, "classify", return_value=("owned", os.getpid())):
                # rerank 引擎严禁进入 /v1/messages 会话面
                c_rr, b_rr = _http(
                    f"{self.base}/v1/messages", "POST",
                    {"model": "rerank-v1", "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}]},
                    {**self.auth, "anthropic-version": "2023-06-01"},
                )
                self.assertEqual(c_rr, 400, b_rr)
                self.assertEqual(b_rr.get("error"), "task_mismatch")
                self.assertEqual(rr_spy.msg_hits, 0)

                # routing/explain 与实发同真值：受管引擎证据失配时仍命中 engine 层（不漂移到 rem_exp），且标 serviceable=False
                c_ex, b_ex = _http(f"{self.base}/admin/routing/explain?model=m-explain-chat&protocol=openai")
                self.assertEqual(c_ex, 200, b_ex)
                eng_layer = next(l for l in b_ex["resolution"] if l["tier"] == "engine")
                prof_layer = next(l for l in b_ex["resolution"] if l["tier"] == "profile")
                self.assertTrue(eng_layer["hit"], b_ex)
                self.assertFalse(eng_layer["evidence"]["serviceable"], b_ex)
                self.assertFalse(prof_layer["hit"], b_ex)

    def test_packs_install_managed_alias_collision_rejected_zero_write(self):
        put_upstreams_http(self.base, {
            "u_pack_clash": {"base_url": "http://127.0.0.1:9", "api_key": "k", "models": ["pack-clash-alias"]}
        })
        with tempfile.TemporaryDirectory() as td:
            bin_p = Path(td) / "llama-server"
            mdl_p = Path(td) / "qwen.gguf"
            bin_p.write_bytes(b"bin-stub")
            mdl_p.write_bytes(b"mdl-stub")
            import hashlib
            bin_sha = hashlib.sha256(bin_p.read_bytes()).hexdigest()
            mdl_sha = hashlib.sha256(mdl_p.read_bytes()).hexdigest()
            with mock.patch("atlasfabric_gateway.engine_handlers._host_platform_key", return_value="darwin"), \
                    mock.patch("atlasfabric_gateway.packs.detect_platform", return_value="darwin-arm"), \
                    mock.patch("atlasfabric_gateway.packs.detect_total_memory_mb", return_value=36864):
                c_inst, b_inst = _http(f"{self.base}/admin/packs/install", "POST", {
                    "pack_id": "llm.llama-cpp-metal",
                    "binary_path": str(bin_p),
                    "binary_sha256": bin_sha,
                    "model_path": str(mdl_p),
                    "model_sha256": mdl_sha,
                    "model_alias": "pack-clash-alias",
                    "ctx_size": 4096,
                    "peak_memory_mb": 4096,
                })
                self.assertEqual(c_inst, 409, b_inst)
                self.assertEqual(b_inst.get("error"), "alias_conflict")
                # 零写入：packs status 中无记录
                c_st, b_st = _http(f"{self.base}/admin/packs/status")
                self.assertEqual(c_st, 200)
                self.assertEqual(b_st["packs"], [])


if __name__ == "__main__":
    unittest.main()
