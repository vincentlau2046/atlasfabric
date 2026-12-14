# 0.1.29 R1+R2 server 批（docs/sdd/2026-12-13-urgent-pools-probe/impl-0.1.29.md r2）。
# F08 探针取值链 / F07 分阶段记录+矩阵 / ④ 列模型 /v1 适配 / F06① 测试期对照 /
# F02 发现补 profile / F05 池端点四态 / F09 dry-run 零上游。脱敏合成夹具。
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tests._harness import GatewayFixture, fresh_port, seed_upstreams
from tests.test_bridge_http import KEY, call
from tests.test_pools_config import _pool
from tests.test_pools_dataplane import _cloud


def call_h(url, method="GET", body=None, headers=None):
    """call 的带头版（test_cloud_http.call 同形）。"""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    for k, v in (headers or {}).items():
        req.add_header(*k.split(": ", 1) if ": " in k else (k, v))
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


class _ProbeStub(BaseHTTPRequestHandler):
    """可编程探测桩：server.behavior 控制 listing/completion 码；全量记录
    GET/POST（路径+体+鉴权头原值——脱敏断言由网关侧 stages 输出承担）。"""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _hdrs(self):
        return {k.lower(): v for k, v in self.headers.items()}

    def do_GET(self):
        self.server.reqs.append({"method": "GET", "path": self.path,
                                 "auth": self._hdrs().get("authorization") or
                                 self._hdrs().get("x-api-key")})
        code = self.server.behavior.get("listing", 200)
        if code == 200:
            self._json(200, {"data": [{"id": "stub-model-a"}, {"id": "stub-model-b"}]})
        else:
            self._json(code, {"error": "stub"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        self.server.reqs.append({"method": "POST", "path": self.path,
                                 "body": json.loads(raw) if raw else {},
                                 "auth": self._hdrs().get("authorization") or
                                 self._hdrs().get("x-api-key"),
                                 "anthropic_version": self._hdrs().get("anthropic-version")})
        code = self.server.behavior.get("completion", 200)
        if code == 200:
            self._json(200, {"id": "probe-ok", "choices": [
                {"message": {"role": "assistant", "content": "ok"}}]})
        else:
            self._json(code, {"error": "stub"})

    def _json(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)


class _StubCtl:
    """桩控制器：base_url + 行为切换 + 请求记录。"""

    def __init__(self, behavior=None, with_v1=False):
        port = fresh_port()
        self.behavior = dict(behavior or {})
        self.reqs = []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), _ProbeStub)
        self.httpd.behavior = self.behavior
        self.httpd.reqs = self.reqs
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{port}" + ("/v1" if with_v1 else "")

    def set(self, **kw):
        self.behavior.update(kw)

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def posts(self):
        return [r for r in self.reqs if r["method"] == "POST"]

    def gets(self):
        return [r for r in self.reqs if r["method"] == "GET"]


class PoolsProbe0129Test(unittest.TestCase):
    """0.1.29 server 批：探测语义 + 池发现/四态/dry-run。"""

    def setUp(self):
        self.gw = GatewayFixture()
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": KEY}]})
        self.assertEqual(code, 200)
        self._rev = 0
        self._stubs = []

    def tearDown(self):
        for s in self._stubs:
            s.stop()
        self.gw.stop()
        self.gw.cleanup()

    def stub(self, behavior=None, with_v1=False):
        s = _StubCtl(behavior, with_v1)
        self._stubs.append(s)
        return s

    def provider(self, name, base, proto="openai", key="k2", models=(),
                 aliases=None, extra=None):
        body = {"name": name, "api_key": key, "enabled": True}
        if base:
            body[f"{proto}_base"] = base
        body.update(extra or {})
        code, out = call(f"{self.gw.base_url}/admin/cloud/providers", "POST", body)
        self.assertEqual(code, 200, out)
        for m in models:
            code, out = call(f"{self.gw.base_url}/admin/cloud/provider-models", "POST",
                             {"provider": name, "action": "enable", "model": m})
            self.assertEqual(code, 200, out)
        for alias, target in (aliases or {}).items():
            fp = self._pv(name)["config_fingerprint"]
            code, out = call(f"{self.gw.base_url}/admin/cloud/provider-alias", "POST",
                             {"provider": name, "model_id": target, "alias": alias,
                              "expected_config_fingerprint": fp})
            self.assertEqual(code, 200, out)

    def _pv(self, name):
        _, raw = call(f"{self.gw.base_url}/admin/cloud/providers")
        return next(x for x in raw["providers"] if x["name"] == name)

    def put_pool(self, pools):
        code, out = call(f"{self.gw.base_url}/admin/pools", "PUT",
                         {"expected_revision": self._rev, "pools": pools})
        self.assertEqual(code, 200, out)
        self._rev += 1

    def ptest(self, provider, **payload):
        return call(f"{self.gw.base_url}/admin/cloud/provider-test", "POST",
                    {"provider": provider, **payload})

    # ---------- F08：探针模型取值链 ----------

    def test_probe_model_from_enabled_models(self):
        s = self.stub()
        self.provider("relay1", s.base + "/v1", models=("stub-model-a",))
        code, out = self.ptest("relay1")
        self.assertEqual(code, 200, out)
        self.assertEqual(s.posts()[-1]["body"]["model"], "stub-model-a")  # 绝非 gpt-4o-mini

    def test_probe_model_alias_resolves_to_actual_id(self):
        s = self.stub()
        self.provider("relay1", s.base + "/v1", models=("stub-model-a",),
                      aliases={"nick-a": "stub-model-a"})
        code, out = self.ptest("relay1")
        self.assertEqual(code, 200, out)
        self.assertEqual(s.posts()[-1]["body"]["model"], "stub-model-a")

    def test_probe_model_explicit_payload_wins(self):
        s = self.stub()
        self.provider("relay1", s.base + "/v1", models=("stub-model-a", "stub-model-b"))
        code, out = self.ptest("relay1", probe_model="stub-model-b")
        self.assertEqual(code, 200, out)
        self.assertEqual(s.posts()[-1]["body"]["model"], "stub-model-b")

    def test_no_models_listing_only_inference_unverified_distinct(self):
        s = self.stub()
        self.provider("relay1", s.base + "/v1", models=())
        code, out = self.ptest("relay1")
        self.assertEqual(code, 200, out)
        self.assertEqual(len(s.posts()), 0)  # 无模型不外发补全
        r = out["results"][0]
        self.assertEqual(r["grade"], "unverified_inference")  # 基础连接≠推理已验证
        self.assertTrue(r["pass"])  # listing-only 语义保持

    def test_update_invalid_probe_zero_write_single_column(self):
        s = self.stub(behavior={"listing": 401})
        self.provider("relay1", s.base + "/v1", models=("stub-model-a",))
        fp = self._pv("relay1")["config_fingerprint"]
        code, out = call(f"{self.gw.base_url}/admin/cloud/provider-update", "POST",
                         {"name": "relay1", "key_action": "replace", "api_key": "k3",
                          "expected_config_fingerprint": fp})
        self.assertEqual(code, 400, out)  # 探针门失败=400 probe_failed（既有契约）
        self.assertEqual(out["error"], "probe_failed")
        self.assertEqual(self._pv("relay1")["config_fingerprint"], fp)  # 零写入：指纹未动

    # ---------- F07：分阶段记录 + 脱敏 ----------

    def test_probe_stages_recorded_and_auth_masked(self):
        s = self.stub()
        self.provider("relay1", s.base + "/v1", key="secret-key-9a", models=("stub-model-a",))
        code, out = self.ptest("relay1")
        self.assertEqual(code, 200, out)
        r = out["results"][0]
        self.assertIn("stages", r)
        st = r["stages"]
        self.assertEqual(st["listing"]["path"], "/models")
        self.assertEqual(st["completion"]["path"], "/chat/completions")
        self.assertTrue(st["listing"]["auth"].startswith("Bearer ****"))
        self.assertNotIn("secret-key-9a", json.dumps(out))  # 全响应零明文 key

    def test_matrix_listing_401_completion_200(self):
        s = self.stub(behavior={"listing": 401})
        self.provider("relay1", s.base + "/v1", models=("stub-model-a",))
        _, out = self.ptest("relay1")
        r = out["results"][0]
        self.assertEqual(r["status"], "auth_failed")
        self.assertEqual(r["stages"]["listing"]["http_status"], 401)
        self.assertEqual(r["grade"], "auth_failed")

    def test_matrix_listing_403_completion_200(self):
        s = self.stub(behavior={"listing": 403})
        self.provider("relay1", s.base + "/v1", models=("stub-model-a",))
        _, out = self.ptest("relay1")
        r = out["results"][0]
        self.assertEqual(r["status"], "auth_failed")
        self.assertEqual(r["stages"]["listing"]["http_status"], 403)

    def test_matrix_listing_404_completion_200(self):
        s = self.stub(behavior={"listing": 404})
        self.provider("relay1", s.base + "/v1", models=("stub-model-a",))
        _, out = self.ptest("relay1")
        r = out["results"][0]
        self.assertEqual(r["status"], "ok_no_listing")  # 补全仍被探
        self.assertEqual(len(s.posts()), 1)
        self.assertEqual(r["stages"]["listing"]["http_status"], 404)

    def test_matrix_listing_200_completion_403(self):
        s = self.stub(behavior={"completion": 403})
        self.provider("relay1", s.base + "/v1", models=("stub-model-a",))
        _, out = self.ptest("relay1")
        r = out["results"][0]
        self.assertEqual(r["status"], "auth_failed")
        self.assertEqual(r["stages"]["completion"]["http_status"], 403)

    def test_matrix_listing_200_completion_404(self):
        s = self.stub(behavior={"completion": 404})
        self.provider("relay1", s.base + "/v1", models=("stub-model-a",))
        _, out = self.ptest("relay1")
        r = out["results"][0]
        self.assertEqual(r["status"], "model_unavailable")
        self.assertEqual(r["grade"], "unavailable")

    def test_matrix_completion_429_limited_not_ok(self):
        s = self.stub(behavior={"completion": 429})
        self.provider("relay1", s.base + "/v1", models=("stub-model-a",))
        _, out = self.ptest("relay1")
        r = out["results"][0]
        self.assertEqual(r["status"], "rate_limited")
        self.assertEqual(r["grade"], "limited")  # 429≠正常（F10）
        self.assertNotEqual(out["overall"], "available")

    def test_matrix_unreachable_error(self):
        port = fresh_port()  # 无服务端口
        self.provider("relay1", f"http://127.0.0.1:{port}/v1", models=("stub-model-a",))
        _, out = self.ptest("relay1")
        r = out["results"][0]
        self.assertEqual(r["status"], "error")
        self.assertIn("不可达", r["message"])

    def test_no_base_unconfigured(self):
        s = self.stub()
        self.provider("relay1", "", models=(), extra={"openai_base": None})
        # 直建一个无 base 的 provider：先建带 base 再删 base（provider-update 移除）
        code, out = self.ptest("relay1")
        self.assertEqual(code, 200)
        self.assertEqual(out["results"][0]["message"], "未配置任何 base")
        self.assertEqual(out["overall"], "unconfigured")

    # ---------- ④：列模型 URL 协议适配 ----------

    def test_anthropic_bare_base_models_gets_v1_prefix(self):
        s = self.stub()
        self.provider("relay1", s.base, proto="anthropic", models=("stub-model-a",))
        self.ptest("relay1")
        self.assertTrue(s.gets()[0]["path"].endswith("/v1/models"), s.gets()[0]["path"])

    def test_anthropic_v1_tail_models_no_double_prefix(self):
        s = self.stub(with_v1=True)
        self.provider("relay1", s.base, proto="anthropic", models=("stub-model-a",))
        self.ptest("relay1")
        self.assertEqual(s.gets()[0]["path"], "/v1/models")  # 免双前缀

    def test_openai_v1_tail_models_total_path(self):
        s = self.stub(with_v1=True)
        self.provider("relay1", s.base, models=("stub-model-a",))
        self.ptest("relay1")
        self.assertEqual(s.gets()[0]["path"], "/v1/models")  # 尾 /v1 base → suffix 直拼

    def test_openai_bare_base_models_v1_prefix(self):
        # 0.1.30 首项（#129 实测后续）：AF 裸 base 约定——openai 列模型也要 /v1 前缀
        s = self.stub()
        self.provider("relay1", s.base, models=("stub-model-a",))
        self.ptest("relay1")
        self.assertEqual(s.gets()[0]["path"], "/v1/models")

    def test_openai_bare_base_completion_v1_prefix(self):
        # 同上：补全面路径镜像（路由桥 /v1/chat/completions 同形——路径层一致门）
        s = self.stub()
        self.provider("relay1", s.base, models=("stub-model-a",))
        self.ptest("relay1")
        self.assertEqual(s.posts()[0]["path"], "/v1/chat/completions")

    def test_openai_v1_tail_completion_no_double(self):
        s = self.stub(with_v1=True)
        self.provider("relay1", s.base, models=("stub-model-a",))
        self.ptest("relay1")
        self.assertEqual(s.posts()[0]["path"], "/v1/chat/completions")  # 免双前缀

    # ---------- F06①：测试期一致性对照（同源锁定，防回落掩盖） ----------

    def test_probe_green_route_green_single_candidate(self):
        s = self.stub()
        self.provider("relay1", s.base + "/v1", key="ck1", models=("stub-model-a",))
        self.put_pool({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "relay1", "stub-model-a")])})
        _, out = self.ptest("relay1")
        self.assertTrue(out["results"][0]["pass"], out)
        req = urllib.request.Request(
            f"{self.gw.base_url}/pool/web/v1/chat/completions",
            data=json.dumps({"model": "web", "messages": [{"role": "user", "content": "hi"}]}).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {KEY}"})
        with urllib.request.urlopen(req, timeout=10) as r:
            self.assertEqual(r.status, 200)
        # 同一 stub/model/protocol 翻红 → 双红（探测与真实路由对齐）
        s.set(completion=401)
        _, out = self.ptest("relay1")
        self.assertEqual(out["results"][0]["status"], "auth_failed")
        code, _ = call_h(f"{self.gw.base_url}/pool/web/v1/chat/completions", "POST",
                       {"model": "web", "messages": [{"role": "user", "content": "hi"}]},
                       headers={"Authorization": f"Bearer {KEY}"})
        self.assertNotEqual(code, 200)

    def test_fallback_not_masked_in_dry_run(self):
        dead, live = self.stub(behavior={"completion": 401}), self.stub()
        self.provider("relay-dead", dead.base + "/v1", models=("stub-model-a",))
        self.provider("relay-live", live.base + "/v1", models=("stub-model-a",))
        self.put_pool({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "relay-dead", "stub-model-a"),
            _cloud("c2", 2, "relay-live", "stub-model-a")])})
        code, out = call_h(f"{self.gw.base_url}/pool/web/v1/chat/completions", "POST",
                         {"model": "web", "messages": [{"role": "user", "content": "hi"}]},
                         headers={"Authorization": f"Bearer {KEY}"})
        self.assertEqual(code, 200)  # 回落成功
        _, probe = self.ptest("relay-dead")
        self.assertEqual(probe["results"][0]["status"], "auth_failed")  # 探测红不掩盖
        _, rows = call_h(f"{self.gw.base_url}/api/requests?limit=5",
                         headers={"Authorization": f"Bearer {KEY}"})
        row = rows["requests"][0]
        self.assertEqual(row["upstream"], "pool:c2")
        s = row.get("pool_summary") or {}
        self.assertEqual(s.get("attempt_count"), 2)   # c1 实败在账（不静默吞）
        self.assertGreaterEqual(s.get("fallback_count", 0), 1)
        self.assertEqual((s.get("final_target") or {}).get("provider"), "relay-live")

    # ---------- F02：池发现补 profile ----------

    def test_pool_models_includes_profile_model(self):
        seed_upstreams(self.gw.root,
                       {"u1": {"base_url": "http://127.0.0.1:1", "api_key": "uk",
                               "models": ["u-model-1"]}})
        self.put_pool({"fabric-web": _pool(candidates=[
            {"id": "c1", "priority": 1, "kind": "profile",
             "profile": "u1", "model": "u-model-1"}])})
        code, out = call_h(f"{self.gw.base_url}/pool/web/v1/models",
                         headers={"Authorization": f"Bearer {KEY}"})
        self.assertEqual(code, 200, out)
        ids = [m["id"] for m in out["data"]]
        self.assertIn("u-model-1", ids)  # profile.model 不得漏（physical_model 三类语义）

    def test_pool_models_mixed_cloud_profile(self):
        s = self.stub()
        self.provider("relay1", s.base + "/v1", models=("stub-model-a",))
        seed_upstreams(self.gw.root,
                       {"u1": {"base_url": "http://127.0.0.1:1", "api_key": "uk",
                               "models": ["u-model-1"]}})
        self.put_pool({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "relay1", "stub-model-a"),
            {"id": "c2", "priority": 2, "kind": "profile",
             "profile": "u1", "model": "u-model-1"}])})
        code, out = call_h(f"{self.gw.base_url}/pool/web/v1/models",
                         headers={"Authorization": f"Bearer {KEY}"})
        self.assertEqual(code, 200, out)
        ids = {m["id"] for m in out["data"]}
        self.assertEqual(ids, {"stub-model-a", "u-model-1"})

    # ---------- F05：池端点四态（不放宽鉴权） ----------

    def test_pool_models_401_without_key(self):
        self.put_pool({"fabric-web": _pool(candidates=[])})
        code, out = call_h(f"{self.gw.base_url}/pool/web/v1/models")
        self.assertEqual(code, 401)
        self.assertEqual(out["error"], "invalid_api_key")

    def test_pool_models_unknown_pool_400(self):
        code, out = call_h(f"{self.gw.base_url}/pool/nope/v1/models",
                         headers={"Authorization": f"Bearer {KEY}"})
        self.assertEqual(code, 400)
        self.assertIn("unknown", str(out.get("error", "")).lower())

    def test_pool_models_disabled_pool_structural_error(self):
        self.put_pool({"fabric-web": dict(_pool(candidates=[
            _cloud("c1", 1, "nobody", "m")]), enabled=False)})
        code, out = call_h(f"{self.gw.base_url}/pool/web/v1/models",
                         headers={"Authorization": f"Bearer {KEY}"})
        self.assertNotEqual(code, 200)  # 不可用态=非 200+错误体（区别 401/unknown）
        self.assertTrue(out.get("error") or out.get("message"))

    # ---------- F05：管理面投影（本机管理不输数据面密钥） ----------

    def test_admin_servable_models_same_view_no_dataplane_key(self):
        s = self.stub()
        self.provider("relay1", s.base + "/v1", models=("stub-model-a",))
        self.put_pool({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "relay1", "stub-model-a")])})
        code, out = call(f"{self.gw.base_url}/admin/pools/servable-models", "POST",
                         {"pool": "web"})
        self.assertEqual(code, 200, out)
        self.assertEqual([m["id"] for m in out["data"]], ["stub-model-a"])
        code2, out2 = call_h(f"{self.gw.base_url}/pool/web/v1/models",
                             headers={"Authorization": f"Bearer {KEY}"})
        self.assertEqual(code2, 200)
        self.assertEqual(out2["data"], out["data"])  # 同一投影

    def test_admin_servable_models_unknown_404(self):
        code, out = call(f"{self.gw.base_url}/admin/pools/servable-models", "POST",
                         {"pool": "nope"})
        self.assertEqual(code, 404)
        self.assertEqual(out["error"], "unknown_pool")

    def test_admin_servable_models_profile_pool(self):
        seed_upstreams(self.gw.root,
                       {"u1": {"base_url": "http://127.0.0.1:1", "api_key": "uk",
                               "models": ["u-model-1"]}})
        self.put_pool({"fabric-web": _pool(candidates=[
            {"id": "c1", "priority": 1, "kind": "profile",
             "profile": "u1", "model": "u-model-1"}])})
        code, out = call(f"{self.gw.base_url}/admin/pools/servable-models", "POST",
                         {"pool": "fabric-web"})
        self.assertEqual(code, 200, out)
        self.assertIn("u-model-1", [m["id"] for m in out["data"]])

    # ---------- MP06①（#133 裁决）：候选级启停——网关侧排除（显示/路由同源） ----------

    def test_selector_skips_disabled_candidate(self):
        s = self.stub()
        dead = self.stub()
        self.provider("relay-mp06-live", s.base + "/v1", models=("stub-model-a",))
        self.provider("relay-mp06-off", dead.base + "/v1", models=("stub-model-a",))
        self.put_pool({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "relay-mp06-off", "stub-model-a"),
            _cloud("c2", 2, "relay-mp06-live", "stub-model-a")])})
        # c1 停用（网关侧字段）→ 选择器跳过，c2 服务
        self.put_pool({"fabric-web": _pool(candidates=[
            dict(_cloud("c1", 1, "relay-mp06-off", "stub-model-a"), enabled=False),
            _cloud("c2", 2, "relay-mp06-live", "stub-model-a")])})
        code, out = call_h(f"{self.gw.base_url}/pool/web/v1/chat/completions", "POST",
                           {"model": "web", "messages": [{"role": "user", "content": "hi"}]},
                           headers={"Authorization": f"Bearer {KEY}"})
        self.assertEqual(code, 200)
        _, rows = call_h(f"{self.gw.base_url}/api/requests?limit=5",
                         headers={"Authorization": f"Bearer {KEY}"})
        self.assertEqual(rows["requests"][0]["upstream"], "pool:c2")  # 停用者不接流

    def test_dryrun_projects_disabled_exclusion(self):
        dead, live = self.stub(), self.stub()
        self.provider("relay-mp06-off", dead.base + "/v1", models=("stub-model-a",))
        self.provider("relay-mp06-live", live.base + "/v1", models=("stub-model-a",))
        self.put_pool({"fabric-web": _pool(candidates=[
            dict(_cloud("c1", 1, "relay-mp06-off", "stub-model-a"), enabled=False),
            _cloud("c2", 2, "relay-mp06-live", "stub-model-a")])})
        _, dr = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                     {"pool": "fabric-web", "protocol": "openai"})
        d1 = next(d for d in dr["decisions"] if d["candidate_id"] == "c1")
        self.assertFalse(d1["included"])
        self.assertEqual(d1["reason"], "candidate_disabled")  # 投影一致（非前端过滤）

    def test_pool_models_excludes_disabled(self):
        live = self.stub()
        self.provider("relay-mp06-off", live.base + "/v1", models=("stub-model-a",))
        self.provider("relay-mp06-live", live.base + "/v1", models=("stub-model-a",))
        self.put_pool({"fabric-web": _pool(candidates=[
            dict(_cloud("c1", 1, "relay-mp06-off", "stub-model-a"), enabled=False),
            _cloud("c2", 2, "relay-mp06-live", "stub-model-a")])})
        code, out = call_h(f"{self.gw.base_url}/pool/web/v1/models",
                           headers={"Authorization": f"Bearer {KEY}"})
        self.assertEqual(code, 200)
        # 两个候选同 model_id=stub-model-a——停用者不参与协议集合；但模型经 c2
        # 仍可服务 → id 在场而 protocols 来自 c2（发现面不因停用漏真实可服务模型）
        self.assertEqual([m["id"] for m in out["data"]], ["stub-model-a"])

    def test_all_disabled_no_ready(self):
        dead = self.stub()
        self.provider("relay-mp06-off", dead.base + "/v1", models=("stub-model-a",))
        self.put_pool({"fabric-web": _pool(candidates=[
            dict(_cloud("c1", 1, "relay-mp06-off", "stub-model-a"), enabled=False)])})
        code, out = call_h(f"{self.gw.base_url}/pool/web/v1/chat/completions", "POST",
                           {"model": "web", "messages": [{"role": "user", "content": "hi"}]},
                           headers={"Authorization": f"Bearer {KEY}"})
        self.assertNotEqual(code, 200)  # 全停=无就绪目标（面板据 dry-run 提示影响）

    # ---------- MP08（D10，#133 契约已批）：管理面实发测试 ----------

    def test_real_test_one_token_via_pool_path(self):
        s = self.stub()
        self.provider("relay-mp08a", s.base + "/v1", models=("stub-model-a",))
        self.put_pool({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "relay-mp08a", "stub-model-a")])})
        n0 = len(s.posts())
        code, out = call(f"{self.gw.base_url}/admin/pools/real-test", "POST",
                         {"pool": "web"})
        self.assertEqual(code, 200, out)
        self.assertEqual(out["status"], "ok")
        # 1-token 强制：桩收到的补全体 max_tokens==1
        self.assertEqual(s.posts()[-1]["body"]["max_tokens"], 1)
        self.assertEqual(len(s.posts()), n0 + 1)  # 恰一次实发
        # 记账对照：账行上游=池:c1（全链真实发生）
        _, rows = call_h(f"{self.gw.base_url}/api/requests?limit=5",
                         headers={"Authorization": f"Bearer {KEY}"})
        self.assertEqual(rows["requests"][0]["upstream"], "pool:c1")

    def test_real_test_unknown_pool_404(self):
        code, out = call(f"{self.gw.base_url}/admin/pools/real-test", "POST",
                         {"pool": "nope"})
        self.assertEqual(code, 404)

    def test_real_test_no_key_409(self):
        # 无数据面 key 的网关：实发不可用（fail-closed，不静默降级 dry-run）
        gw = GatewayFixture()
        try:
            s = self.stub()
            call(f"{gw.base_url}/admin/cloud/providers", "POST",
                 {"name": "relay-nk", "api_key": "k", "openai_base": s.base + "/v1"})
            call(f"{gw.base_url}/admin/cloud/provider-models", "POST",
                 {"provider": "relay-nk", "action": "enable", "model": "stub-model-a"})
            code, out = call(f"{gw.base_url}/admin/pools", "PUT",
                             {"expected_revision": 0, "pools": {"fabric-web": _pool(candidates=[
                                 _cloud("c1", 1, "relay-nk", "stub-model-a")])}})
            self.assertEqual(code, 200, out)
            code, out = call(f"{gw.base_url}/admin/pools/real-test", "POST",
                             {"pool": "web"})
            self.assertEqual(code, 409)
            self.assertEqual(out["error"], "no_dataplane_key")
        finally:
            gw.stop(); gw.cleanup()

    # ---------- F09：dry-run 零上游 ----------

    def test_dry_run_zero_upstream_requests(self):
        s = self.stub()
        self.provider("relay-mp06-live", s.base + "/v1", models=("stub-model-a",))
        self.put_pool({"fabric-web": _pool(candidates=[
            _cloud("c1", 1, "relay-mp06-live", "stub-model-a")])})
        n0 = len(s.reqs)
        for _ in range(2):
            code, out = call(f"{self.gw.base_url}/admin/pools/dry-run", "POST",
                             {"pool": "fabric-web", "protocol": "openai"})
            self.assertEqual(code, 200, out)
        self.assertEqual(len(s.reqs), n0)  # 零上游推理（池模拟语义）
