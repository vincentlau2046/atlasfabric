# A5 凭据事务钉（2026-12-16，契约 §3 凭据提交行目标形：CAS 成功后才提交凭据）：
# provider-update 的 secrets_set/delete 现状在 _cloud_mutate(CAS) 之前执行——
# 指纹预检之后的 probe 窗口期内若配置被并发变更，CAS 复查 409 时凭据已实际
# 变更（#151 实测：被拒请求不得轮换活跃凭据）。
# 目标形：凭据写移入 CAS 成功后提交段——拒绝路径零副作用。
# 三组：①预检 409 零副作用钉（现状即过）②probe 窗口竞态 409 零副作用
# （A5 本体 RED）③成功路径凭据生效钉（重排后语义不变）。
# 全部夹具合成（sk-a5-* / host.example），脱敏红线。
import json
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from atlasfabric_gateway import cloud as cloud_mod
from tests._harness import GatewayFixture, fresh_port
from tests.test_bridge_http import KEY, call


def _env(name: str) -> str:
    return cloud_mod.env_key_for_provider(name)


class _ListingStubHandler(BaseHTTPRequestHandler):
    """列模型桩：可配置响应延迟（probe 窗口撑开用）；全 GET 记录并 200。"""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        self.server.reqs.append(self.path)
        delay = getattr(self.server, "delay", 0.0)
        if delay:
            time.sleep(delay)
        b = json.dumps({"data": []}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


class _ListingStub:
    def __init__(self):
        port = fresh_port()
        self.reqs = []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), _ListingStubHandler)
        self.httpd.reqs = self.reqs
        self.httpd.delay = 0.0
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{port}"

    def set_delay(self, seconds: float):
        self.httpd.delay = seconds

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class A5CredentialTransactionTest(unittest.TestCase):
    """A5：凭据写与配置 CAS 的事务序——被拒请求零凭据副作用。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self.stub = _ListingStub()
        code, out = call(f"{self.gw.base_url}/admin/cloud/providers", "POST", {
            "name": "a5p", "api_key": "sk-a5-old",
            "openai_base": self.stub.base})
        self.assertEqual(code, 200, out)
        self.slot = _env("a5p")

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _fp(self) -> str:
        _, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        return next(x for x in raw["providers"]
                    if x["name"] == "a5p")["config_fingerprint"]

    def _secret(self):
        return cloud_mod.secrets_get(self.gw.root, self.slot)

    # ---------- ①预检 409 零副作用钉（指纹预检先于 probe，现状即过） ----------

    def test_precheck_409_replace_keeps_secret(self):
        stale = self._fp()
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-models",
                         "POST", {"provider": "a5p", "action": "enable",
                                  "model": "drift-model"})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-update",
                         "POST", {"name": "a5p", "key_action": "replace",
                                  "api_key": "sk-a5-new",
                                  "expected_config_fingerprint": stale})
        self.assertEqual(code, 409, out)
        self.assertEqual(self._secret(), "sk-a5-old")

    def test_precheck_409_clear_keeps_secret(self):
        stale = self._fp()
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-models",
                         "POST", {"provider": "a5p", "action": "enable",
                                  "model": "drift-model"})
        self.assertEqual(code, 200, out)
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-update",
                         "POST", {"name": "a5p", "key_action": "none",
                                  "expected_config_fingerprint": stale})
        self.assertEqual(code, 409, out)
        self.assertEqual(self._secret(), "sk-a5-old")

    # ---------- ②probe 窗口竞态 409 零副作用（A5 本体） ----------

    def test_probe_window_race_409_keeps_secret(self):
        """probe 阻塞窗内并发变更配置 → CAS 复查 409 → 凭据必须仍是旧值。
        现状 secrets_set 已在 probe 后、CAS 前执行 → RED。"""
        fp = self._fp()
        self.stub.set_delay(1.5)
        result: dict = {}

        def _update():
            result["out"] = call(
                f"{self.gw.base_url}/admin/cloud/provider-update", "POST",
                {"name": "a5p", "key_action": "replace",
                 "api_key": "sk-a5-new",
                 "expected_config_fingerprint": fp})

        t = threading.Thread(target=_update)
        t.start()
        time.sleep(0.6)  # 让线程 A 进入 probe 阻塞窗
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-update",
                         "POST", {"name": "a5p", "display_name": "drifted",
                                  "expected_config_fingerprint": fp})
        self.assertEqual(code, 200, out)
        t.join(timeout=20)
        self.assertFalse(t.is_alive())
        code_a, out_a = result["out"]
        self.assertEqual(code_a, 409, out_a)
        self.assertEqual(out_a["error"], "config_conflict", out_a)
        # A5 本体断言：409 拒绝路径凭据零副作用（现状已被换 → RED）
        self.assertEqual(self._secret(), "sk-a5-old")

    # ---------- ③成功路径钉（凭据随 CAS 提交段生效，重排后语义不变） ----------

    def test_replace_success_swaps_secret(self):
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-update",
                         "POST", {"name": "a5p", "key_action": "replace",
                                  "api_key": "sk-a5-new",
                                  "expected_config_fingerprint": self._fp()})
        self.assertEqual(code, 200, out)
        self.assertEqual(self._secret(), "sk-a5-new")

    def test_none_success_removes_secret(self):
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-update",
                         "POST", {"name": "a5p", "key_action": "none",
                                  "expected_config_fingerprint": self._fp()})
        self.assertEqual(code, 200, out)
        self.assertIsNone(self._secret())


if __name__ == "__main__":
    unittest.main()
