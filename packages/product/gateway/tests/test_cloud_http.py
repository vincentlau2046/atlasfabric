# 云端块（0.1.5 P1）Step 3+4：/admin/cloud/* 线契约（IF 形状逐字保留）+ 第三路由类。
# 客户端 src/api/cloud.ts 的 34 项测试钉死请求/响应形状——本文件是网关侧同契约会审。
import json
import stat
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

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


class _StubUpstream(BaseHTTPRequestHandler):
    """最小云上游桩：/v1/models 列表 + /v1/chat/completions 回显 Bearer key。
    seen_path 记录最近一次 POST 路径——云转发必须恰好 /v1/chat/completions
    （base 已含 /v1，双前缀 /v1/v1/... 是 bug）。"""
    protocol_version = "HTTP/1.1"
    seen_path: list[str] = []

    def log_message(self, *a):
        pass

    def _hdrs(self):
        return {k.lower(): v for k, v in self.headers.items()}

    def do_GET(self):
        if self.path.endswith("/models"):
            self._json(200, {"data": [{"id": "stub-model-a"}, {"id": "stub-model-b"}]})
        else:
            self._json(404, {"error": "not_found"})

    def do_POST(self):
        self.seen_path.append(self.path)
        if self.path.endswith("/chat/completions"):
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            auth = self._hdrs().get("authorization", "")
            self._json(200, {"id": "chatcmpl-stub", "echo_auth": auth,
                             "seen_path": self.path,
                             "choices": [{"message": {"role": "assistant", "content": "cloud-stub-ok"}}],
                             "usage": {"prompt_tokens": 3, "completion_tokens": 1}})
        else:
            self._json(404, {"error": "not_found"})

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


def start_stub():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _StubUpstream)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


class CloudHttpTest(unittest.TestCase):
    def setUp(self):
        self.gw = GatewayFixture()
        self.stub, self.stub_base = start_stub()
        # 授权 key（推理用）
        call(f"{self.gw.base_url}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": "gw-test-key"}]})

    def tearDown(self):
        self.stub.shutdown()
        self.gw.stop()
        self.gw.cleanup()

    # ---------- 预设 ----------
    def test_presets_shape(self):
        code, out = call(f"{self.gw.base_url}/admin/cloud/presets")
        self.assertEqual(code, 200)
        ids = [p["id"] for p in out["presets"]]
        self.assertEqual(len(ids), 9)
        self.assertIn("deepseek", ids)
        ds = next(p for p in out["presets"] if p["id"] == "deepseek")
        self.assertEqual(ds["env_var"], "ATLASFABRIC_DEEPSEEK_KEY")
        self.assertEqual(ds["openai_base"], "https://api.deepseek.com/v1")
        self.assertIn("model_count", ds)

    # ---------- 加 provider ----------
    def test_add_via_preset_writes_secret_first_and_never_leaks_key(self):
        code, out = call(f"{self.gw.base_url}/admin/cloud/providers",
                         "POST", {"preset": "deepseek", "api_key": "sk-test-123"})
        self.assertEqual((code, out.get("status"), out.get("provider")), (200, "added", "deepseek"))
        # secret 文件 0600 + 内容在位
        sp = self.gw.root / "secrets" / "cloud_secrets.env"
        self.assertEqual(stat.S_IMODE(sp.stat().st_mode), 0o600)
        self.assertIn("ATLASFABRIC_DEEPSEEK_KEY=sk-test-123", sp.read_text())
        # GET 响应不含明文 key，且带指纹/密钥态
        code, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        body = json.dumps(raw)
        self.assertNotIn("sk-test-123", body)
        p = next(x for x in raw["providers"] if x["name"] == "deepseek")
        self.assertEqual(p["key_env_set"], True)
        self.assertEqual(p["key_source"], "managed")
        self.assertEqual(len(p["config_fingerprint"]), 16)
        self.assertEqual(p["preset_id"], "deepseek")

    def test_add_duplicate_and_unknown_preset_400(self):
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST", {"preset": "deepseek", "api_key": "k"})
        code, out = call(f"{self.gw.base_url}/admin/cloud/providers", "POST", {"preset": "deepseek", "api_key": "k"})
        self.assertEqual(code, 400)
        code, out = call(f"{self.gw.base_url}/admin/cloud/providers", "POST", {"preset": "nope", "api_key": "k"})
        self.assertEqual(code, 400)
        code, out = call(f"{self.gw.base_url}/admin/cloud/providers", "POST", {"api_key": "k"})
        self.assertEqual(code, 400)

    def test_add_manual_provider(self):
        code, out = call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
                         {"name": "relay1", "api_key": "k2", "openai_base": self.stub_base + "/v1"})
        self.assertEqual((code, out.get("status")), (200, "added"))
        code, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        p = next(x for x in raw["providers"] if x["name"] == "relay1")
        self.assertEqual(p["enabled"], True)
        self.assertEqual(p["key_source"], "managed")

    # ---------- provider-models ----------
    def test_provider_models_enable_disable_add_remove(self):
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay1", "api_key": "k2", "openai_base": self.stub_base + "/v1"})
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
                         {"provider": "relay1", "action": "enable", "model": "m1"})
        self.assertEqual((code, out["status"], out["routable_count"]), (200, "ok", 1))
        code, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        p = next(x for x in raw["providers"] if x["name"] == "relay1")
        self.assertIn("m1", p["enabled_models"])
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
                         {"provider": "relay1", "action": "disable", "model": "m1"})
        self.assertEqual(out["routable_count"], 0)
        # manual spec：add 带属性 → remove 可移除
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
                         {"provider": "relay1", "action": "add", "model": "spec-x",
                          "supports_tools": True, "context_window": 128000})
        self.assertEqual(out["status"], "ok")
        code, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        p = next(x for x in raw["providers"] if x["name"] == "relay1")
        self.assertEqual(p["model_specs"]["spec-x"]["manual"], True)
        self.assertEqual(p["model_specs"]["spec-x"]["supports_tools"], True)
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
                         {"provider": "relay1", "action": "remove", "model": "spec-x"})
        self.assertEqual(out["status"], "ok")
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
                         {"provider": "ghost", "action": "enable", "model": "m"})
        self.assertEqual(code, 404)

    # ---------- provider-update CAS + probe 门 ----------
    def test_provider_update_fingerprint_cas_and_probe_gate(self):
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay1", "api_key": "k2", "openai_base": self.stub_base + "/v1"})
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay2", "api_key": "k3", "openai_base": self.stub_base + "/v1"})
        _, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        fp1 = next(x for x in raw["providers"] if x["name"] == "relay1")["config_fingerprint"]
        fp2 = next(x for x in raw["providers"] if x["name"] == "relay2")["config_fingerprint"]
        # 错误指纹 → 409 config_conflict（宽通道）
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-update", "POST",
                         {"name": "relay1", "expected_config_fingerprint": "deadbeef" * 2,
                          "display_name": "X"})
        self.assertEqual(code, 409)
        self.assertEqual(out["error"], "config_conflict")
        self.assertEqual(out["config_fingerprint"], fp1)
        # 正确指纹 → updated + 新指纹；无关 provider 指纹不变
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-update", "POST",
                         {"name": "relay1", "expected_config_fingerprint": fp1,
                          "display_name": "中转一号"})
        self.assertEqual((code, out["status"]), (200, "updated"))
        self.assertNotEqual(out["config_fingerprint"], fp1)
        _, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        self.assertEqual(next(x for x in raw["providers"] if x["name"] == "relay2")["config_fingerprint"], fp2)
        # probe 门：base 换到死地址 + replace key → 400 probe 词族，配置不落盘
        fp1b = next(x for x in raw["providers"] if x["name"] == "relay1")["config_fingerprint"]
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-update", "POST",
                         {"name": "relay1", "expected_config_fingerprint": fp1b,
                          "openai_base": "http://127.0.0.1:1/v1", "key_action": "replace",
                          "api_key": "k-new"})
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "probe_failed")
        self.assertEqual(out.get("kind"), "probe")
        _, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        p = next(x for x in raw["providers"] if x["name"] == "relay1")
        self.assertEqual(p["config_fingerprint"], fp1b)  # 失败不落盘

    # ---------- 别名（窄 409） ----------
    def test_provider_alias_set_remove_and_conflict(self):
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay1", "api_key": "k2", "openai_base": self.stub_base + "/v1"})
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": "relay1", "action": "enable", "model": "m1"})
        _, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        fp = next(x for x in raw["providers"] if x["name"] == "relay1")["config_fingerprint"]
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-alias", "POST",
                         {"provider": "relay1", "model_id": "m1", "alias": "m1-alias",
                          "expected_config_fingerprint": fp})
        self.assertEqual((code, out["status"]), (200, "updated"))
        fp_cur = out["config_fingerprint"]
        # 非法：保留前缀 / 目标不可达（400 不改配置，指纹仍有效）
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-alias", "POST",
                         {"provider": "relay1", "model_id": "m1", "alias": "fabric-x",
                          "expected_config_fingerprint": fp_cur})
        self.assertEqual(code, 400)
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-alias", "POST",
                         {"provider": "relay1", "model_id": "not-in-floor", "alias": "a2",
                          "expected_config_fingerprint": fp_cur})
        self.assertEqual(code, 400)
        self.assertEqual(out["error"], "model_not_routable")
        # 移除（空别名，幂等）
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-alias", "POST",
                         {"provider": "relay1", "model_id": "m1", "alias": "",
                          "expected_config_fingerprint": fp_cur})
        self.assertIn(out["status"], ("removed", "not_set"))

    # ---------- 删除 + 退役 ----------
    def test_delete_retires_aliases_and_readd_does_not_revive(self):
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay1", "api_key": "k2", "openai_base": self.stub_base + "/v1"})
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": "relay1", "action": "enable", "model": "m1"})
        _, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        fp = next(x for x in raw["providers"] if x["name"] == "relay1")["config_fingerprint"]
        call(f"{self.gw.base_url}/admin/cloud/provider-alias", "POST",
             {"provider": "relay1", "model_id": "m1", "alias": "m1-alias",
              "expected_config_fingerprint": fp})
        code, out = call(f"{self.gw.base_url}/admin/cloud/providers", "DELETE", {"name": "relay1"})
        self.assertEqual((code, out["status"]), (200, "deleted"))
        code, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        self.assertNotIn("relay1", [x["name"] for x in raw["providers"]])
        from atlasfabric_gateway import cloud as cloud_mod
        data = cloud_mod.read_cloud(self.gw.root)
        self.assertEqual(data["retired_aliases"].get("relay1", {}).get("m1-alias"), "m1")
        # 重加同名：别名不复活
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay1", "api_key": "k2", "openai_base": self.stub_base + "/v1"})
        _, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        p = next(x for x in raw["providers"] if x["name"] == "relay1")
        self.assertEqual(p.get("aliases") or {}, {})

    # ---------- 连通性测试 ----------
    def test_cloud_test_endpoint_pass_and_auth_fail(self):
        code, out = call(f"{self.gw.base_url}/admin/cloud/test", "POST",
                         {"url": self.stub_base + "/v1", "api_key": "sk-any",
                          "protocol": "openai"})
        self.assertEqual(code, 200)
        self.assertEqual(out["pass"], True)
        self.assertIn(out["status"], ("ok", "ok_no_listing", "rate_limited"))
        # 死地址 → error / pass false
        code, out = call(f"{self.gw.base_url}/admin/cloud/test", "POST",
                         {"url": "http://127.0.0.1:1/v1", "api_key": "k", "protocol": "openai"})
        self.assertEqual(out["pass"], False)

    def test_provider_test_uses_stored_key(self):
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay1", "api_key": "k2", "openai_base": self.stub_base + "/v1"})
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-test", "POST", {"provider": "relay1"})
        self.assertEqual(code, 200)
        self.assertEqual(out["key_set"], True)
        self.assertTrue(all(r["pass"] for r in out["results"]))

    # ---------- discover / reload ----------
    def test_discover_lists_stub_models(self):
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay1", "api_key": "k2", "openai_base": self.stub_base + "/v1"})
        code, out = call(f"{self.gw.base_url}/admin/cloud/discover", "POST", {})
        self.assertEqual(code, 200)
        names = [m.get("model_id") or m.get("id") for m in out["cloud_models"]]
        self.assertIn("stub-model-a", names)
        _, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        p = next(x for x in raw["providers"] if x["name"] == "relay1")
        self.assertIn("stub-model-a", p.get("candidates") or [])

    # ---------- 第三路由类：engine → upstream → cloud ----------
    def test_cloud_routing_and_upstream_precedence(self):
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay1", "api_key": "cloud-key-9", "openai_base": self.stub_base + "/v1"})
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": "relay1", "action": "enable", "model": "cloud-model-1"})
        # 云路由命中：请求打桩上游，转发带 provider key
        req = urllib.request.Request(
            f"{self.gw.base_url}/v1/chat/completions",
            data=json.dumps({"model": "cloud-model-1", "messages": []}).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer gw-test-key"})
        with urllib.request.urlopen(req, timeout=10) as r:
            out = json.loads(r.read())
        self.assertEqual(out["choices"][0]["message"]["content"], "cloud-stub-ok")
        self.assertIn("cloud-key-9", out["echo_auth"])
        self.assertEqual(out["seen_path"], "/v1/chat/completions")  # base 含 /v1，转发不得双前缀
        code, rows = call(f"{self.gw.base_url}/api/requests?limit=5")
        self.assertEqual(rows["requests"][0]["upstream"], "cloud:relay1")
        # upstream 优先于 cloud：同名模型双声明 → upstream 赢
        call(f"{self.gw.base_url}/admin/upstreams", "PUT",
             {"expected_revision": 0,
              "upstreams": {"u1": {"base_url": self.stub_base + "/v1", "api_key": "up-key",
                                   "models": ["cloud-model-1"]}}})
        req = urllib.request.Request(
            f"{self.gw.base_url}/v1/chat/completions",
            data=json.dumps({"model": "cloud-model-1", "messages": []}).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer gw-test-key"})
        with urllib.request.urlopen(req, timeout=10) as r:
            out = json.loads(r.read())
        self.assertIn("up-key", out["echo_auth"])
        # 别名路由
        _, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        p = next(x for x in raw["providers"] if x["name"] == "relay1")
        call(f"{self.gw.base_url}/admin/cloud/provider-alias", "POST",
             {"provider": "relay1", "model_id": "cloud-model-1", "alias": "cm1",
              "expected_config_fingerprint": p["config_fingerprint"]})
        req = urllib.request.Request(
            f"{self.gw.base_url}/v1/chat/completions",
            data=json.dumps({"model": "cm1", "messages": []}).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer gw-test-key"})
        with urllib.request.urlopen(req, timeout=10) as r:
            out = json.loads(r.read())
        self.assertEqual(out["choices"][0]["message"]["content"], "cloud-stub-ok")
        code, rows = call(f"{self.gw.base_url}/api/requests?limit=3")
        self.assertEqual(rows["requests"][0]["model"], "cm1")  # 记账用原名

    def test_no_route_when_not_declared_anywhere(self):
        code, out = call(f"{self.gw.base_url}/v1/chat/completions", "POST",
                         {"model": "nope", "messages": []})
        # 无 key 先 401
        self.assertEqual(code, 401)
        # 有合法 key 但三路由类全不命中 → 404 no_route（不静默 fallback）
        req = urllib.request.Request(
            f"{self.gw.base_url}/v1/chat/completions",
            data=json.dumps({"model": "nope", "messages": []}).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer gw-test-key"})
        try:
            urllib.request.urlopen(req, timeout=10)
            self.fail("expected 404")
        except urllib.error.HTTPError as e:
            self.assertEqual(e.code, 404)
            self.assertEqual(json.loads(e.read())["error"], "no_route")

    def test_cloud_secret_value_redacted_in_observations(self):
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay1", "api_key": "sk-cloud-secret-77", "openai_base": self.stub_base + "/v1"})
        # 客户端误把 secret 填进 model 字段 → 观测面 [redacted]
        req = urllib.request.Request(
            f"{self.gw.base_url}/v1/chat/completions",
            data=json.dumps({"model": "sk-cloud-secret-77", "messages": []}).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer gw-test-key"})
        try:
            urllib.request.urlopen(req, timeout=10)  # 未声明模型 → 预期 404
        except urllib.error.HTTPError:
            pass
        code, rows = call(f"{self.gw.base_url}/api/requests?limit=3")
        body = json.dumps(rows)
        self.assertNotIn("sk-cloud-secret-77", body)
