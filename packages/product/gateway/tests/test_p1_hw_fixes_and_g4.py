# 0.1.71 TDD 回归与契约测试：
# 1) 真机 P0 缺陷①：engines._probe_occupancy 须传 --query-compute-apps=pid,gpu_uuid
#    （RTX 5090 D 驱动 615.71.09 实测 pid,uuid 恒返 RC=2）；
# 2) 真机 P0 缺陷②：device_contract.inspect_payload_verdict 停机容器回查
#    HostConfig.PortBindings（真实 Docker 29.1.3 停机后清空 NetworkSettings.Ports）；
# 3) G4 / #21：本地双协议原生引擎（anthropic_native=True + openai_native=True）
#    直路与池路双协议无损直通、无密钥零伪造鉴权头、防外部伪造 X-Atlas-* 头透传。
import json
import subprocess
import tempfile
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from atlasfabric_gateway import device_contract
from atlasfabric_gateway.engine_handlers import _validate_engines
from atlasfabric_gateway.engines import EngineManager
from tests._harness import GatewayFixture, fresh_port
from tests.test_bridge_http import CHAT, KEY, MSG, call
from tests.test_pools_config import _pool


_GPU_UUID = "GPU-12345678-abcd-ef01-2345-6789abcdef01"
_CID = "a" * 64
_INST = "inst-0171-hw"


def _base_inspect(*, running: bool, net_ports, host_port_bindings,
                  host_port: int = 34733, cport: int = 8080):
    hc = {"DeviceRequests": [{"DeviceIDs": [_GPU_UUID]}]}
    if host_port_bindings is not None:
        hc["PortBindings"] = host_port_bindings
    return {
        "Id": _CID,
        "State": {"Running": running, "Pid": 4242 if running else 0},
        "Config": {
            "Labels": {
                "af.managed": "1",
                "af.instance": _INST,
                "af.generation": "1",
            }
        },
        "HostConfig": hc,
        "NetworkSettings": {"Ports": net_ports},
    }


class ProbeOccupancyNvidiaFieldTest(unittest.TestCase):
    """P0 修复①：真实 NVIDIA 驱动要求 --query-compute-apps=pid,gpu_uuid。"""

    def test_probe_occupancy_queries_gpu_uuid_not_uuid(self):
        seen = []

        def fake_nvidia(argv, **kwargs):
            seen.append(list(argv))
            if "--query-compute-apps=pid,uuid" in argv:
                return subprocess.CompletedProcess(
                    argv, 2, stdout="",
                    stderr='Field "uuid" is not a valid field to query.\n')
            if "--query-compute-apps=pid,gpu_uuid" in argv:
                return subprocess.CompletedProcess(
                    argv, 0, stdout=f"4321, {_GPU_UUID}\n", stderr="")
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="unexpected")

        with tempfile.TemporaryDirectory() as td:
            mgr = EngineManager(Path(td), device_runner=fake_nvidia, platform="linux")
            rows = mgr._probe_occupancy()

        self.assertEqual(rows, [{"pid": 4321, "uuid": _GPU_UUID}])
        self.assertTrue(
            any("--query-compute-apps=pid,gpu_uuid" in cmd for cmd in seen),
            f"expected pid,gpu_uuid query, got {seen!r}",
        )


class StoppedDockerPortBindingsTest(unittest.TestCase):
    """P0 修复②：Docker 停机后清空 NetworkSettings.Ports，应回查 HostConfig.PortBindings。"""

    def test_stopped_container_falls_back_to_hostconfig_port_bindings(self):
        payload = _base_inspect(
            running=False,
            net_ports={},
            host_port_bindings={"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "34733"}]},
        )
        pid = device_contract.inspect_payload_verdict(
            payload, cid=_CID, expect_instance=_INST, expect_generation=1,
            host_port=34733, container_port=8080, device_value=_GPU_UUID,
            require_running=False,
        )
        self.assertEqual(pid, 0)

    def test_running_container_still_requires_live_network_ports(self):
        payload = _base_inspect(
            running=True,
            net_ports={},
            host_port_bindings={"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "34733"}]},
        )
        with self.assertRaises(ValueError):
            device_contract.inspect_payload_verdict(
                payload, cid=_CID, expect_instance=_INST, expect_generation=1,
                host_port=34733, container_port=8080, device_value=_GPU_UUID,
                require_running=True,
            )
        # Running=True 即使 require_running=False 也不允许运行时 Ports 为空
        with self.assertRaises(ValueError):
            device_contract.inspect_payload_verdict(
                payload, cid=_CID, expect_instance=_INST, expect_generation=1,
                host_port=34733, container_port=8080, device_value=_GPU_UUID,
                require_running=False,
            )

    def test_stopped_container_rejects_missing_or_mismatched_port_bindings(self):
        bad_cases = [
            _base_inspect(running=False, net_ports={}, host_port_bindings={}),
            _base_inspect(running=False, net_ports={}, host_port_bindings=None),
            _base_inspect(running=False, net_ports={}, host_port_bindings="bad"),
            _base_inspect(running=False, net_ports={},
                          host_port_bindings={"8080/tcp": [{"HostPort": "99999"}]}),
            _base_inspect(running=False, net_ports={},
                          host_port_bindings={"8080/tcp": [{"HostPort": "abc"}]}),
            _base_inspect(running=False, net_ports="bad",
                          host_port_bindings={"8080/tcp": [{"HostPort": "34733"}]}),
            _base_inspect(running=False, net_ports={"8080/tcp": "corrupt"},
                          host_port_bindings={"8080/tcp": [{"HostPort": "34733"}]}),
        ]
        for payload in bad_cases:
            with self.assertRaises(ValueError):
                device_contract.inspect_payload_verdict(
                    payload, cid=_CID, expect_instance=_INST, expect_generation=1,
                    host_port=34733, container_port=8080, device_value=_GPU_UUID,
                    require_running=False,
                )


class DualProtocolLocalEngineAndG4Test(unittest.TestCase):
    """G4 / #21：双协议原生本地引擎直通、无密钥零伪造头、防伪造 X-Atlas-* 头透传。"""

    def test_validate_engines_config_openai_native_flag(self):
        base = {
            "e1": {
                "type": "process",
                "port": 18990,
                "gpu_role": "none",
                "models": ["m1"],
                "launch": {"argv": ["python3", "-V"]},
                "anthropic_native": True,
                "openai_native": True,
            }
        }
        self.assertEqual(_validate_engines(base), [])
        bad = {"e1": {**base["e1"], "openai_native": "true"}}
        issues = _validate_engines(bad)
        self.assertTrue(any("openai_native" in s for s in issues), issues)

    def _post_with_spoofed_headers(self, url: str, body: dict):
        data = json.dumps(body).encode()
        req = urllib.request.Request(url, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {KEY}")
        req.add_header("X-Atlas-Rsi-Probe", "1")
        req.add_header("X-Atlas-Admin-Token", "spoofed-secret-token")
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode())

    def test_direct_and_pool_dual_protocol_keyless_and_header_isolation(self):
        import sys
        gw = GatewayFixture()
        with tempfile.TemporaryDirectory() as td:
            log_path = Path(td) / "received.jsonl"
            srv_path = Path(td) / "dual_stub.py"
            port = fresh_port()
            srv_path.write_text(
                "import json, sys\n"
                "from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer\n"
                "port = int(sys.argv[1])\n"
                "log_file = sys.argv[2]\n"
                "class H(BaseHTTPRequestHandler):\n"
                "    protocol_version = 'HTTP/1.1'\n"
                "    def log_message(self, *a): pass\n"
                "    def do_GET(self):\n"
                "        b = json.dumps({'status': 'ok'}).encode()\n"
                "        self.send_response(200); self.send_header('Content-Type', 'application/json')\n"
                "        self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)\n"
                "    def do_POST(self):\n"
                "        n = int(self.headers.get('Content-Length') or '0')\n"
                "        raw = self.rfile.read(n)\n"
                "        rec = {'path': self.path, 'headers': {k.lower(): v for k, v in self.headers.items()}, 'body': json.loads(raw.decode())}\n"
                "        with open(log_file, 'a', encoding='utf-8') as f: f.write(json.dumps(rec) + '\\n')\n"
                "        if self.path == '/v1/messages':\n"
                "            resp = {'id': 'msg_dual1', 'type': 'message', 'role': 'assistant', 'model': 'dual-local-model',\n"
                "                    'content': [{'type': 'text', 'text': 'native-anth-ok'}], 'stop_reason': 'end_turn',\n"
                "                    'stop_sequence': None, 'usage': {'input_tokens': 5, 'output_tokens': 3}}\n"
                "        else:\n"
                "            resp = {'id': 'chatcmpl_dual1', 'object': 'chat.completion', 'created': 1700000000, 'model': 'dual-local-model',\n"
                "                    'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': 'native-openai-ok'}}],\n"
                "                    'usage': {'prompt_tokens': 5, 'completion_tokens': 3, 'total_tokens': 8}}\n"
                "        b = json.dumps(resp).encode()\n"
                "        self.send_response(200); self.send_header('Content-Type', 'application/json')\n"
                "        self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b)\n"
                "ThreadingHTTPServer(('127.0.0.1', port), H).serve_forever()\n",
                encoding="utf-8",
            )
            try:
                code, _ = call(f"{gw.base_url}/admin/keys", "PUT",
                               {"expected_revision": 0, "keys": [{"id": "t", "key": KEY}]})
                self.assertEqual(code, 200)

                spec = {
                    "type": "process",
                    "port": port,
                    "gpu_role": "none",
                    "models": ["dual-local-model"],
                    "launch": {"argv": [sys.executable, str(srv_path), str(port), str(log_path)]},
                    "health_url": "/healthz",
                    "anthropic_native": True,
                    "openai_native": True,
                }
                code, out = call(f"{gw.base_url}/admin/engines", "PUT",
                                 {"expected_revision": 0, "engines": {"e_dual": spec}})
                self.assertEqual(code, 200, out)
                code, out = call(f"{gw.base_url}/admin/engines/e_dual/start", "POST")
                self.assertEqual(code, 200, out)

                def latest_rec():
                    lines = [ln for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
                    return json.loads(lines[-1])

                # 1) 直路 OpenAI /v1/chat/completions：应原生直通（不反桥到 /v1/messages）
                st, out = self._post_with_spoofed_headers(
                    f"{gw.base_url}{CHAT}",
                    {"model": "dual-local-model", "stream": False,
                     "x_atlas_final_turn": True,
                     "chat_template_kwargs": {"enable_thinking": False},
                     "messages": [{"role": "user", "content": "hi"}]},
                )
                self.assertEqual(st, 200, out)
                self.assertEqual(out["choices"][0]["message"]["content"], "native-openai-ok")
                rec = latest_rec()
                self.assertEqual(rec["path"], CHAT)
                self.assertTrue(rec["body"].get("x_atlas_final_turn"))
                self.assertEqual(rec["body"].get("chat_template_kwargs"), {"enable_thinking": False})
                self.assertNotIn("authorization", rec["headers"])
                self.assertNotIn("x-api-key", rec["headers"])
                self.assertNotIn("x-atlas-rsi-probe", rec["headers"])
                self.assertNotIn("x-atlas-admin-token", rec["headers"])

                # 2) 直路 Anthropic /v1/messages：应原生直通（零伪造 x-api-key）
                st, out = self._post_with_spoofed_headers(
                    f"{gw.base_url}{MSG}",
                    {"model": "dual-local-model", "max_tokens": 32,
                     "thinking": {"type": "enabled", "budget_tokens": 1024},
                     "x_atlas_final_turn": True,
                     "messages": [{"role": "user", "content": "hi"}]},
                )
                self.assertEqual(st, 200, out)
                self.assertEqual(out["content"][0]["text"], "native-anth-ok")
                rec = latest_rec()
                self.assertEqual(rec["path"], MSG)
                self.assertEqual(rec["headers"].get("anthropic-version"), "2023-06-01")
                self.assertEqual(rec["body"].get("thinking"), {"type": "enabled", "budget_tokens": 1024})
                self.assertTrue(rec["body"].get("x_atlas_final_turn"))
                self.assertNotIn("authorization", rec["headers"])
                self.assertNotIn("x-api-key", rec["headers"])
                self.assertNotIn("x-atlas-rsi-probe", rec["headers"])
                self.assertNotIn("x-atlas-admin-token", rec["headers"])

                # 3) 池路双协议验证（local 候选）
                p = _pool(
                    allowed_locations=["local"],
                    candidates=[{"id": "c1", "priority": 1, "kind": "local", "model_name": "dual-local-model"}],
                )
                code, out = call(f"{gw.base_url}/admin/pools", "PUT",
                                 {"expected_revision": 0, "pools": {"fabric-dualpool": p}})
                self.assertEqual(code, 200, out)

                st, out = self._post_with_spoofed_headers(
                    f"{gw.base_url}{CHAT}",
                    {"model": "fabric-dualpool", "stream": False,
                     "x_atlas_final_turn": True,
                     "messages": [{"role": "user", "content": "pool-chat"}]},
                )
                self.assertEqual(st, 200, out)
                self.assertEqual(out["choices"][0]["message"]["content"], "native-openai-ok")
                rec = latest_rec()
                self.assertEqual(rec["path"], CHAT)
                self.assertNotIn("authorization", rec["headers"])
                self.assertNotIn("x-api-key", rec["headers"])
                self.assertNotIn("x-atlas-rsi-probe", rec["headers"])
                self.assertNotIn("x-atlas-admin-token", rec["headers"])

                st, out = self._post_with_spoofed_headers(
                    f"{gw.base_url}{MSG}",
                    {"model": "fabric-dualpool", "max_tokens": 32,
                     "thinking": {"type": "enabled", "budget_tokens": 1024},
                     "messages": [{"role": "user", "content": "pool-msg"}]},
                )
                self.assertEqual(st, 200, out)
                self.assertEqual(out["content"][0]["text"], "native-anth-ok")
                rec = latest_rec()
                self.assertEqual(rec["path"], MSG)
                self.assertEqual(rec["headers"].get("anthropic-version"), "2023-06-01")
                self.assertNotIn("authorization", rec["headers"])
                self.assertNotIn("x-api-key", rec["headers"])
                self.assertNotIn("x-atlas-rsi-probe", rec["headers"])
                self.assertNotIn("x-atlas-admin-token", rec["headers"])
            finally:
                call(f"{gw.base_url}/admin/engines/e_dual/stop", "POST")
                gw.stop()
                gw.cleanup()


if __name__ == "__main__":
    unittest.main()
