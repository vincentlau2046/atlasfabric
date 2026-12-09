# 云端块（0.1.5 P1）Step 3+4：/admin/cloud/* 线契约（IF 形状逐字保留）+ 第三路由类。
# 客户端 src/api/cloud.ts 的 34 项测试钉死请求/响应形状——本文件是网关侧同契约会审。
import json
import stat
import threading
import unittest
import unittest.mock
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tests._harness import GatewayFixture, seed_upstreams
from tests.test_bridge_http import BodyStub, _SSE_STREAM
from atlasfabric_gateway import __version__ as gw_version
from atlasfabric_gateway import server as server_mod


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
    completion_posts = 0  # 探针次数观测（终审 C1：受影响目的地逐一探测）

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
            type(self).completion_posts += 1
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            auth = self._hdrs().get("authorization", "")
            self._json(200, {"id": "chatcmpl-stub", "echo_auth": auth,
                             "seen_path": self.path,
                             "choices": [{"message": {"role": "assistant", "content": "cloud-stub-ok"}}],
                             "usage": {"prompt_tokens": 3, "completion_tokens": 1}})
        elif self.path.endswith("/messages"):
            type(self).completion_posts += 1
            n = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(n)
            self._json(200, {"id": "msg-stub", "content": [{"type": "text", "text": "ok"}]})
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


class _RetryStubHandler(BaseHTTPRequestHandler):
    """A-B3（块6 T9，R-T9-1）测试桩：POST 前 fail_first 次按 fail_status
    响应（可携 Retry-After 头），其后 200；hits 累计。conn_fail=True 时失败
    尝试不回任何字节直接断连（连接错 → UpstreamUnreachable 形态）。"""
    protocol_version = "HTTP/1.1"
    hits = 0
    fail_first = 0
    fail_status = 429
    retry_after: str | None = None
    conn_fail = False

    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        type(self).hits += 1
        if type(self).hits <= type(self).fail_first:
            if type(self).conn_fail:
                self.close_connection = True
                try:
                    self.connection.close()
                except OSError:
                    pass
                return
            body = json.dumps({"error": {"message": "retry-me"}}).encode()
            self.send_response(type(self).fail_status)
            if type(self).retry_after is not None:
                self.send_header("Retry-After", type(self).retry_after)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        body = json.dumps({"id": "chatcmpl-retry-ok", "choices": [
            {"message": {"role": "assistant", "content": "ok"}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def start_retry_stub():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _RetryStubHandler)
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
        # 终审 I-E5：线形状 = 数组（console CloudModelSpec[]，id 为主键）
        spec = next(s for s in p["model_specs"] if s["id"] == "spec-x")
        self.assertEqual(spec["manual"], True)
        self.assertEqual(spec["supports_tools"], True)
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
        # 终审 I-E9：cloud_models=计数，models=行数组
        self.assertIsInstance(out["cloud_models"], int)
        names = [m.get("id") for m in out["models"]]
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
        seed_upstreams(self.gw.root,
                       {"u1": {"base_url": self.stub_base + "/v1", "api_key": "up-key",
                               "models": ["cloud-model-1"]}})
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

    # ---------- A1b 统一判定序（云分支） ----------

    def _post_data(self, path, body):
        """数据面请求（带推理 key）；SSE 时返回 (status, text, ctype)。"""
        req = urllib.request.Request(
            f"{self.gw.base_url}{path}",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer gw-test-key"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read()
                ctype = r.headers.get("Content-Type", "")
                if "event-stream" in ctype:
                    return r.status, raw.decode(), ctype
                return r.status, json.loads(raw)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_cloud_anthropic_openai_only_bridged(self):
        # 判定序 3（云分支废止 per-protocol 不转换）：仅 openai_base 的
        # 云 provider 服务 /v1/messages → 网关桥接，不再 404 no_route。
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay-oo", "api_key": "cloud-key-9",
              "openai_base": self.stub_base + "/v1"})
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": "relay-oo", "action": "enable", "model": "cloud-model-1"})
        status, out = self._post_data(
            "/v1/messages",
            {"model": "cloud-model-1", "max_tokens": 5,
             "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(status, 200)
        self.assertEqual(out["type"], "message")
        self.assertEqual(out["content"][0]["text"], "cloud-stub-ok")
        self.assertEqual(out["stop_reason"], "end_turn")
        self.assertEqual(out["usage"]["input_tokens"], 3)
        self.assertEqual(out["usage"]["output_tokens"], 1)
        self.assertEqual(_StubUpstream.seen_path[-1], "/v1/chat/completions")

    def test_cloud_anthropic_dual_base_native_passthrough(self):
        # 判定序 2（云分支）：双 base provider → anthropic_base 原生直通
        # （/messages 端点，不经转换）——0.1.7 契约钉，桥接化不得破坏。
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay-dual", "api_key": "cloud-key-9",
              "openai_base": self.stub_base + "/v1",
              "anthropic_base": self.stub_base + "/v1"})
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": "relay-dual", "action": "enable", "model": "cloud-model-1"})
        status, out = self._post_data(
            "/v1/messages",
            {"model": "cloud-model-1", "max_tokens": 5,
             "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(status, 200)
        self.assertEqual(out["id"], "msg-stub")  # 桩 /messages 原样响应
        self.assertEqual(_StubUpstream.seen_path[-1], "/v1/messages")

    def test_cloud_anthropic_bare_base_sdk_convention(self):
        # A-B11（块6 T9，IF forwarder.py:375-379 同构）：裸 anthropic_base
        # （用户照抄厂商文档、无 /v1 尾）→ 拼 /v1/messages（Anthropic SDK
        # 惯例）。无条件拼 /messages 会拼出错误 URL（直路与池路径同病）。
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay-bare", "api_key": "cloud-key-9",
              "openai_base": self.stub_base + "/v1",
              "anthropic_base": self.stub_base})
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": "relay-bare", "action": "enable", "model": "cloud-model-1"})
        status, out = self._post_data(
            "/v1/messages",
            {"model": "cloud-model-1", "max_tokens": 5,
             "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(status, 200)
        self.assertEqual(out["id"], "msg-stub")
        # RED：现状无条件拼 /messages——裸 base 应拼 /v1/messages
        self.assertEqual(_StubUpstream.seen_path[-1], "/v1/messages")

    def test_cloud_native_passthrough_bytes_verbatim(self):
        # 终审 I5：原生直通逐字节 verbatim——客户端已用全名时不得重序列化
        #（json 重排会改分隔符/转义等字节形；Review Focus：直通绝不经过转换）。
        stub3 = BodyStub({"/v1/messages": ("json", (200, {"id": "msg-stub"}))})
        stub3.start()
        self.addCleanup(stub3.stop)
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay-raw", "api_key": "cloud-key-9",
              "openai_base": stub3.base_url + "/v1",
              "anthropic_base": stub3.base_url + "/v1"})
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": "relay-raw", "action": "enable", "model": "cloud-model-1"})
        raw = json.dumps({"model": "cloud-model-1", "max_tokens": 5,
                          "messages": [{"role": "user", "content": "x"}]},
                         separators=(",", ":")).encode()  # 紧凑形——重序列化即变
        req = urllib.request.Request(f"{self.gw.base_url}/v1/messages", data=raw,
                                     method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": "Bearer gw-test-key"})
        with urllib.request.urlopen(req, timeout=10) as r:
            self.assertEqual(r.status, 200)
        self.assertEqual(stub3.received[-1]["body"], raw)  # 逐字节相同

    def test_cloud_anthropic_sse_bridged(self):
        # OpenAI-only 云 provider + stream → 桥 SSE：openai chunk 流 →
        # anthropic 事件序列（message_start…message_stop），不漏 openai 事件名。
        stub2 = BodyStub({"/v1/chat/completions": ("sse", _SSE_STREAM)})
        stub2.start()
        self.addCleanup(stub2.stop)
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay-sse", "api_key": "cloud-key-9",
              "openai_base": stub2.base_url + "/v1"})
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": "relay-sse", "action": "enable", "model": "cloud-model-1"})
        status, text, ctype = self._post_data(
            "/v1/messages",
            {"model": "cloud-model-1", "max_tokens": 5, "stream": True,
             "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(status, 200)
        self.assertIn("event-stream", ctype)
        events = [line[len("event: "):] for block in text.split("\n\n")
                  for line in block.splitlines() if line.startswith("event: ")]
        self.assertEqual(events, ["message_start", "content_block_start",
                                  "content_block_delta", "content_block_delta",
                                  "content_block_stop", "message_delta",
                                  "message_stop"])
        self.assertNotIn("chat.completion.chunk", text)

    # ---------- A-B3（块6 T9，R-T9-1）：直路云分支同目标重试+退避 ----------

    def _reset_retry_stub(self, fail_first, fail_status=429,
                          retry_after=None, conn_fail=False):
        h = _RetryStubHandler
        h.hits = 0
        h.fail_first = fail_first
        h.fail_status = fail_status
        h.retry_after = retry_after
        h.conn_fail = conn_fail

    def _start_retry_stub(self):
        stub, base = start_retry_stub()
        self.addCleanup(stub.server_close)
        self.addCleanup(stub.shutdown)
        return base

    def _add_cloud_provider(self, name, base, model):
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": name, "api_key": "cloud-key-retry",
              "openai_base": base + "/v1"})
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": name, "action": "enable", "model": model})

    def _post_retry(self, model):
        return self._post_data("/v1/chat/completions",
                               {"model": model, "messages": []})

    def test_cloud_direct_retry_on_429_then_success(self):
        # R-T9-1：429 → 同目标重试（指数退避后 200）——旧「单次尝试失败即
        # 透传」删除；客户端只见最终 200
        self._reset_retry_stub(fail_first=1, fail_status=429)
        base = self._start_retry_stub()
        self._add_cloud_provider("relay-retry", base, "retry-model")
        status, out = self._post_retry("retry-model")
        self.assertEqual(status, 200, out)
        self.assertEqual(_RetryStubHandler.hits, 2)   # 初次 + 1 重试

    def test_cloud_direct_retry_on_5xx(self):
        self._reset_retry_stub(fail_first=1, fail_status=503)
        base = self._start_retry_stub()
        self._add_cloud_provider("relay-retry5", base, "retry-model")
        status, out = self._post_retry("retry-model")
        self.assertEqual(status, 200, out)
        self.assertEqual(_RetryStubHandler.hits, 2)

    def test_cloud_direct_no_retry_on_terminal_4xx(self):
        # 终止类 4xx 不重试（R-T9-1 重试态 = 429/5xx/连接错；400 换请求
        # 也无解，重试即重打）
        self._reset_retry_stub(fail_first=5, fail_status=400)
        base = self._start_retry_stub()
        self._add_cloud_provider("relay-retry4", base, "retry-model")
        status, out = self._post_retry("retry-model")
        self.assertEqual(status, 400, out)
        self.assertEqual(_RetryStubHandler.hits, 1)   # 单次尝试，零重试

    def test_cloud_direct_429_honors_retry_after(self):
        # A-B4 协同：429 带 Retry-After: 0 → 按其等待（0s 即重试）——退避
        # 常量放大到 30s，实现若走退避本用例将等满 30s 超时失败（语义钉）
        self._reset_retry_stub(fail_first=1, fail_status=429, retry_after="0")
        base = self._start_retry_stub()
        self._add_cloud_provider("relay-retry-ra", base, "retry-model")
        with unittest.mock.patch.object(server_mod, "CLOUD_BACKOFF_BASE_S", 30.0), \
                unittest.mock.patch.object(server_mod, "CLOUD_BACKOFF_MAX_S", 30.0):
            status, out = self._post_retry("retry-model")
        self.assertEqual(status, 200, out)
        self.assertEqual(_RetryStubHandler.hits, 2)

    def test_cloud_direct_retry_on_connection_error(self):
        # 连接错（UpstreamUnreachable）同样同目标重试：首个连接断而不答 →
        # 重试得 200；旧行为 502 直接透出
        self._reset_retry_stub(fail_first=1, conn_fail=True)
        base = self._start_retry_stub()
        self._add_cloud_provider("relay-retry-conn", base, "retry-model")
        status, out = self._post_retry("retry-model")
        self.assertEqual(status, 200, out)
        self.assertEqual(_RetryStubHandler.hits, 2)

    def test_cloud_direct_route_sends_explicit_user_agent(self):
        # A-B1（块6 T9，D3-6）：云出站显式 User-Agent——IF 实证缺 UA 被云入口
        # 边缘 CDN 判客户端签名封禁（403/1010，forwarder.py:33-36）。形态=
        # 产品标识+版本号，不含版本号以外可识别主机信息（脱敏口径）；
        # 仅云分支携带（IF local 分支无 UA 同构）。
        stub = BodyStub({"/v1/chat/completions":
                         ("json", (200, {"id": "chatcmpl-ua"}))})
        stub.start()
        self.addCleanup(stub.stop)
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay-ua", "api_key": "cloud-key-ua",
              "openai_base": stub.base_url + "/v1"})
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": "relay-ua", "action": "enable", "model": "ua-model"})
        status, out = self._post_data(
            "/v1/chat/completions", {"model": "ua-model", "messages": []})
        self.assertEqual(status, 200, out)
        self.assertEqual(len(stub.received), 1)
        ua = stub.received[0]["headers"].get("user-agent")
        self.assertEqual(ua, server_mod.CLOUD_USER_AGENT)
        self.assertEqual(ua, f"atlasfabric-gateway/{gw_version}")

    def test_cloud_anthropic_upstream_error_mapped(self):
        # 桥接错误映射：上游 429 → anthropic error 信封（rate_limit_error）。
        stub2 = BodyStub({"/v1/chat/completions":
                          ("json", (429, {"error": {"message": "quota"}}))})
        stub2.start()
        self.addCleanup(stub2.stop)
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay-err", "api_key": "cloud-key-9",
              "openai_base": stub2.base_url + "/v1"})
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": "relay-err", "action": "enable", "model": "cloud-model-1"})
        status, out = self._post_data(
            "/v1/messages",
            {"model": "cloud-model-1", "max_tokens": 5,
             "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(status, 429)
        self.assertEqual(out["type"], "error")
        self.assertEqual(out["error"]["type"], "rate_limit_error")
        self.assertIn("quota", out["error"]["message"])

    def test_discovery_anthropic_capability_not_url_derived(self):
        # A1b：能力记录 anthropic 不再从 anthropic_base URL 推导——
        # OpenAI-only provider 经桥也能服务 anthropic 入口 → 恒可声明接受。
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay-cap", "api_key": "k3",
              "openai_base": self.stub_base + "/v1"})
        code, out = call(f"{self.gw.base_url}/admin/cloud/discover", "POST", {})
        self.assertEqual(code, 200)
        row = next(r for r in out["models"] if r["provider"] == "relay-cap")
        self.assertTrue(row["openai"])
        self.assertTrue(row["anthropic"])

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


class _ListOnlyUpstream(BaseHTTPRequestHandler):
    """只提供列模型的上游桩：补全端点恒 404（onboarding listing-only 语义）。"""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        b = json.dumps({"data": [{"id": "lo-model"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        b = json.dumps({"error": "not_found"}).encode()
        self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


def start_list_only():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _ListOnlyUpstream)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    import contextlib

    @contextlib.contextmanager
    def ctx():
        try:
            yield f"http://127.0.0.1:{srv.server_address[1]}"
        finally:
            srv.shutdown()
    return ctx()


class CloudReviewFixTest(unittest.TestCase):
    """终审修复（C1/C3/I-B/I-E）：凭据门禁 + env 槽碰撞 + 指纹原子 + 线形状对齐。"""

    def setUp(self):
        self.gw = GatewayFixture()
        self.stub, self.stub_base = start_stub()
        _StubUpstream.completion_posts = 0
        call(f"{self.gw.base_url}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": "gw-test-key"}]})
        code, out = call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
                         {"name": "relay", "api_key": "sk-relay",
                          "openai_base": self.stub_base + "/v1"})
        self.assertEqual(code, 200)
        self.fp = self._fp("relay")

    def tearDown(self):
        self.stub.shutdown()
        self.gw.stop()
        self.gw.cleanup()

    def _fp(self, name: str) -> str:
        _, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        return next(x for x in raw["providers"] if x["name"] == name)["config_fingerprint"]

    def _pv(self, name: str) -> dict:
        _, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        return next(x for x in raw["providers"] if x["name"] == name)

    # ---------- C1：凭据门禁 ----------

    def test_update_base_change_with_keep_rejected(self):
        # 换域 + keep + 有钥 → 400 destination_key_unconfirmed；零写入零探针
        code, body = call(f"{self.gw.base_url}/admin/cloud/provider-update", "POST",
                          {"name": "relay", "expected_config_fingerprint": self.fp,
                           "openai_base": self.stub_base + "/v2"})
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "destination_key_unconfirmed")
        pv = self._pv("relay")
        self.assertEqual(pv["openai_base"], self.stub_base + "/v1")
        self.assertEqual(pv["config_fingerprint"], self.fp)
        self.assertEqual(_StubUpstream.completion_posts, 0)

    def test_replace_key_probes_every_configured_base(self):
        # 换 key（不换域）→ 每个已配置 base 各一次 1-token 探针（拟应用值）
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "duo", "api_key": "k2",
              "openai_base": self.stub_base + "/v1",
              "anthropic_base": self.stub_base + "/v1"})
        _StubUpstream.completion_posts = 0
        code, body = call(f"{self.gw.base_url}/admin/cloud/provider-update", "POST",
                          {"name": "duo", "expected_config_fingerprint": self._fp("duo"),
                           "key_action": "replace", "api_key": "sk-new"})
        self.assertEqual(code, 200, body)
        self.assertEqual(_StubUpstream.completion_posts, 2)

    def test_key_action_none_clears_managed_secret(self):
        import os
        from atlasfabric_gateway import cloud as cloud_mod
        # 无环境回退：拟应用 key 为空 → 探针走空钥（桩放行）→ 置空成功 → unset
        code, body = call(f"{self.gw.base_url}/admin/cloud/provider-update", "POST",
                          {"name": "relay", "expected_config_fingerprint": self.fp,
                           "key_action": "none"})
        self.assertEqual(code, 200, body)
        self.assertIsNone(cloud_mod.secrets_get(self.gw.root, "ATLASFABRIC_RELAY_KEY"))
        self.assertEqual(self._pv("relay")["key_source"], "unset")
        # 环境回退存在：置空后 key_source=external（env 仍在）
        os.environ["ATLASFABRIC_RELAY2_KEY"] = "sk-env"
        try:
            call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
                 {"name": "relay2", "api_key": "k9", "openai_base": self.stub_base + "/v1"})
            fp2 = self._fp("relay2")
            code, body = call(f"{self.gw.base_url}/admin/cloud/provider-update", "POST",
                              {"name": "relay2", "expected_config_fingerprint": fp2,
                               "key_action": "none"})
            self.assertEqual(code, 200, body)
            self.assertEqual(self._pv("relay2")["key_source"], "external")
        finally:
            os.environ.pop("ATLASFABRIC_RELAY2_KEY", None)

    # ---------- I-B：指纹 CAS 原子化（mutate 内重查） ----------

    def test_update_fingerprint_rechecked_in_mutate(self):
        from unittest import mock
        from atlasfabric_gateway import cloud as cloud_mod
        real_fp = cloud_mod.provider_fingerprint
        calls = {"n": 0}

        def racing(rec):
            calls["n"] += 1
            return real_fp(rec) if calls["n"] == 1 else "raced-away"

        with mock.patch.object(cloud_mod, "provider_fingerprint", racing):
            code, body = call(f"{self.gw.base_url}/admin/cloud/provider-update", "POST",
                              {"name": "relay", "expected_config_fingerprint": self.fp,
                               "display_name": "X"})
        self.assertEqual(code, 409)
        self.assertEqual(body["error"], "config_conflict")

    # ---------- C3：env 槽碰撞 + provider 名白名单 ----------

    def test_env_slot_collision_rejected(self):
        code, body = call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
                          {"name": "a-b", "api_key": "k1", "openai_base": self.stub_base + "/v1"})
        self.assertEqual(code, 200)
        code, body = call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
                          {"name": "a_b", "api_key": "k2", "openai_base": self.stub_base + "/v1"})
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "secret_slot_conflict")
        from atlasfabric_gateway import cloud as cloud_mod
        self.assertEqual(cloud_mod.secrets_get(self.gw.root, "ATLASFABRIC_A_B_KEY"), "k1")

    def test_provider_name_charset_enforced(self):
        for bad in ("a b", "a.b", "中文名"):
            code, body = call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
                              {"name": bad, "api_key": "k", "openai_base": self.stub_base + "/v1"})
            self.assertEqual(code, 400, bad)
            self.assertEqual(body["error"], "invalid_name", bad)

    # ---------- I-E7：enabled 入 update 白名单 ----------

    def test_update_enabled_toggle(self):
        code, body = call(f"{self.gw.base_url}/admin/cloud/provider-update", "POST",
                          {"name": "relay", "expected_config_fingerprint": self.fp,
                           "enabled": False})
        self.assertEqual(code, 200, body)
        self.assertIs(self._pv("relay")["enabled"], False)
        code, body = call(f"{self.gw.base_url}/admin/cloud/provider-update", "POST",
                          {"name": "relay", "expected_config_fingerprint": self._fp("relay"),
                           "enabled": "yes"})
        self.assertEqual(code, 400)

    # ---------- I-E9：discover/reload 计数形状 ----------

    def test_discover_response_counts(self):
        code, body = call(f"{self.gw.base_url}/admin/cloud/discover", "POST", {})
        self.assertEqual(code, 200)
        self.assertEqual(body["status"], "ok")
        self.assertIsInstance(body["cloud_models"], int)
        self.assertGreaterEqual(body["cloud_models"], 2)
        rows = body.get("models") or []
        self.assertTrue(all("id" in m and "provider" in m for m in rows))

    def test_reload_response_counts(self):
        code, body = call(f"{self.gw.base_url}/admin/cloud/reload", "POST", {})
        self.assertEqual(code, 200)
        self.assertEqual(body["status"], "reloaded")
        self.assertIsInstance(body["providers"], int)
        self.assertIsInstance(body["cloud_models"], int)

    # ---------- I-E5：model_specs 线形状 = 数组 ----------

    def test_model_specs_wire_is_array(self):
        code, _ = call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
                       {"provider": "relay", "action": "add", "model": "extra-model"})
        self.assertEqual(code, 200)
        specs = self._pv("relay")["model_specs"]
        self.assertIsInstance(specs, list)
        s = next(s for s in specs if s["id"] == "extra-model")
        self.assertIs(s["manual"], True)

    # ---------- I-E6：onboarding 连通性测试（无 probe_model → 列模型即可） ----------

    def test_cloud_test_listing_only_without_probe_model(self):
        with start_list_only() as lo_base:
            code, body = call(f"{self.gw.base_url}/admin/cloud/test", "POST",
                              {"url": lo_base + "/v1", "api_key": "k", "protocol": "openai"})
        self.assertEqual(code, 200)
        self.assertTrue(body["pass"], body)
        self.assertEqual(body["status"], "ok")

    # ---------- I-E8：别名让位 + 退役名显式重设 ----------

    def test_alias_reset_displaces_previous(self):
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": "relay", "action": "enable", "model": "stub-model-a"})
        fp = self._fp("relay")
        code, body = call(f"{self.gw.base_url}/admin/cloud/provider-alias", "POST",
                          {"provider": "relay", "model_id": "stub-model-a",
                           "alias": "nick-a", "expected_config_fingerprint": fp})
        self.assertEqual(code, 200, body)
        fp = self._fp("relay")
        code, body = call(f"{self.gw.base_url}/admin/cloud/provider-alias", "POST",
                          {"provider": "relay", "model_id": "stub-model-a",
                           "alias": "nick-b", "expected_config_fingerprint": fp})
        self.assertEqual(code, 200, body)
        self.assertEqual(self._pv("relay")["aliases"], {"nick-b": "stub-model-a"})

    def test_alias_retired_name_explicit_reset(self):
        from atlasfabric_gateway import cloud as cloud_mod
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": "relay", "action": "enable", "model": "stub-model-a"})
        fp = self._fp("relay")
        call(f"{self.gw.base_url}/admin/cloud/provider-alias", "POST",
             {"provider": "relay", "model_id": "stub-model-a",
              "alias": "nick-a", "expected_config_fingerprint": fp})
        code, _ = call(f"{self.gw.base_url}/admin/cloud/providers", "DELETE",
                       {"name": "relay"})
        self.assertEqual(code, 200)
        code, body = call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
                          {"name": "relay", "api_key": "sk-relay",
                           "openai_base": self.stub_base + "/v1"})
        self.assertEqual(code, 200)
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": "relay", "action": "enable", "model": "stub-model-a"})
        fp = self._fp("relay")
        code, body = call(f"{self.gw.base_url}/admin/cloud/provider-alias", "POST",
                          {"provider": "relay", "model_id": "stub-model-a",
                           "alias": "nick-a", "expected_config_fingerprint": fp})
        self.assertEqual(code, 200, body)
        retired = cloud_mod.read_cloud(self.gw.root)["retired_aliases"]
        self.assertNotIn("nick-a", retired.get("relay", {}))


class BridgedErrorScrubTest(unittest.TestCase):
    """终审 I11：桥接错误出站脱敏——上游会把鉴权信息回显进错误 message
    （回显 Bearer / 网关误配把密钥送进模型字段）。JSON 错误信封与 SSE
    event:error 帧出站前对已知凭据值一律 [redacted]。"""

    def setUp(self):
        self.gw = GatewayFixture()
        call(f"{self.gw.base_url}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": "gw-test-key"}]})

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def _wire(self, stub):
        call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
             {"name": "relay-scrub", "api_key": "sk-upstream-credential-9",
              "openai_base": stub.base_url + "/v1"})
        call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
             {"provider": "relay-scrub", "action": "enable", "model": "cloud-model-1"})

    def _post_data(self, path, body):
        req = urllib.request.Request(
            f"{self.gw.base_url}{path}",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer gw-test-key"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                raw = r.read()
                ctype = r.headers.get("Content-Type", "")
                if "event-stream" in ctype:
                    return r.status, raw.decode(), ctype
                return r.status, json.loads(raw)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_json_error_envelope_scrubs_upstream_echoed_credential(self):
        stub = BodyStub({"/v1/chat/completions":
                         ("json", (401, {"error": {"message":
                          "bad Bearer sk-upstream-credential-9 for acct 7"}}))})
        stub.start()
        self.addCleanup(stub.stop)
        self._wire(stub)
        status, out = self._post_data(
            "/v1/messages",
            {"model": "cloud-model-1", "max_tokens": 5,
             "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(status, 401)
        self.assertEqual(out["type"], "error")
        self.assertNotIn("sk-upstream-credential-9", json.dumps(out))
        self.assertIn("[redacted]", out["error"]["message"])
        self.assertIn("acct 7", out["error"]["message"])  # 其余内容照常透传

    def test_sse_error_frame_scrubs_upstream_echoed_credential(self):
        stream = (b'data: {"error": {"message": '
                  b'"key sk-upstream-credential-9 rejected"}}\n\n')
        stub = BodyStub({"/v1/chat/completions": ("sse", stream)})
        stub.start()
        self.addCleanup(stub.stop)
        self._wire(stub)
        status, text, ctype = self._post_data(
            "/v1/messages",
            {"model": "cloud-model-1", "max_tokens": 5, "stream": True,
             "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual(status, 200)
        self.assertIn("event-stream", ctype)
        self.assertNotIn("sk-upstream-credential-9", text)
        self.assertIn("[redacted]", text)


class DuplicateModelKeyTest(unittest.TestCase):
    """自动评审（终审修复批次后）#3：路由按 json.loads（重复成员后者胜）取 model，
    直通路径转发原始字节——上游解析器可能取前者，路由判定与上游实际执行的模型
    可差分化绕过 per-profile 模型约束。重复成员名一律 400 duplicate_json：
    不路由、不转发（保真直通只在无歧义模型选择子上进行）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_duplicate_model_member_rejected_before_routing(self):
        call(f"{self.gw.base_url}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": "gw-test-key"}]})
        stub = BodyStub({"/v1/chat/completions":
                         ("json", (200, {"id": "x", "choices": []}))})
        stub.start()
        try:
            call(f"{self.gw.base_url}/admin/cloud/providers", "POST",
                 {"name": "relay-dup", "api_key": "sk-upstream-dup",
                  "openai_base": stub.base_url + "/v1"})
            call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
                 {"provider": "relay-dup", "action": "enable",
                  "model": "cloud-model-1"})
            # 字节级重复成员名（dumps 会去重，必须手拼）：路由解析取后者可路由，
            # 直通转发原文时上游解析器可取前者——差分面。
            raw = (b'{"model":"no-such-model","model":"cloud-model-1",'
                   b'"messages":[{"role":"user","content":"hi"}]}')
            req = urllib.request.Request(
                f"{self.gw.base_url}/v1/chat/completions", data=raw,
                headers={"Content-Type": "application/json",
                         "Authorization": "Bearer gw-test-key"})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    status, out = r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                status, out = e.code, json.loads(e.read())
            self.assertEqual(status, 400)
            self.assertEqual(out["error"], "duplicate_json")
            self.assertEqual(stub.received, [])
        finally:
            stub.stop()
