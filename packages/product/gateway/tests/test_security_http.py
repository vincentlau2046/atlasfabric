# 安全深化块（0.1.5 P2）Step 2+3：/admin/security/* 线契约（console schema.ts 钉死）
# + 数据面升级（policy off 放行 / enabled=false 401 / 过期 401）。
import json
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

from tests._harness import GatewayFixture


def call(url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read()), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read()), dict(e.headers)


class SecurityHttpTest(unittest.TestCase):
    def setUp(self):
        self.f = GatewayFixture()
        self.base = self.f.base_url
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 0, "keys": [{"id": "t", "key": "gw-sec-key"}]})

    def tearDown(self):
        self.f.stop()
        self.f.cleanup()

    # ---------- status ----------

    def test_status_shape_before_enable(self):
        # 终审 I-D：null≡all（数据面 fail-closed），enforced 必须如实为 True；
        # active 仍表示「已显式写过策略」。effective_keys = 现在真能过闸的键数。
        code, body, _ = call(f"{self.base}/admin/security/status")
        self.assertEqual(code, 200)
        self.assertEqual(body, {"active": False, "policy": None, "enforced": True,
                                "key_count": 1, "effective_keys": 1,
                                "password_set": False,
                                "keys": [{"id": "t", "name": None, "created_at": None}]})

    def test_status_enforced_false_only_for_off(self):
        code, _, _ = call(f"{self.base}/admin/security/enable", "POST", {"enforce": False})
        self.assertEqual(code, 200)
        _, body, _ = call(f"{self.base}/admin/security/status")
        self.assertIs(body["active"], True)
        self.assertIs(body["enforced"], False)  # off = 本机免密推理（诚实呈现）

    def test_status_effective_keys_excludes_disabled_and_expired(self):
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 1,
              "keys": [{"id": "t", "key": "gw-sec-key"},
                       {"id": "off", "key": "k-off", "enabled": False},
                       {"id": "old", "key": "k-old",
                        "expires_at": "2020-01-01T00:00:00+00:00"}]})
        _, body, _ = call(f"{self.base}/admin/security/status")
        self.assertEqual(body["key_count"], 3)
        self.assertEqual(body["effective_keys"], 1)

    def test_admin_keys_get_no_store(self):
        code, _, hdrs = call(f"{self.base}/admin/keys")
        self.assertEqual(code, 200)
        self.assertIn("no-store", (hdrs.get("Cache-Control") or "").lower())

    def test_status_metadata_never_has_plaintext(self):
        call(f"{self.base}/admin/security/keys", "POST", {"name": "ops"})
        _, body, _ = call(f"{self.base}/admin/security/status")
        self.assertNotIn("gw-sec-key", json.dumps(body))
        self.assertNotIn("sk-af-", json.dumps(body))

    # ---------- enable ----------

    def test_enable_off_writes_policy(self):
        code, body, _ = call(f"{self.base}/admin/security/enable", "POST", {"enforce": False})
        self.assertEqual(code, 200)
        self.assertEqual(body["policy"], "off")
        self.assertIs(body["enforced"], False)
        self.assertIs(body["key"], None)
        _, status, _ = call(f"{self.base}/admin/security/status")
        self.assertEqual(status["policy"], "off")
        self.assertIs(status["active"], True)

    def test_enable_all_with_existing_keys_no_issue(self):
        code, body, _ = call(f"{self.base}/admin/security/enable", "POST", {"enforce": True})
        self.assertEqual(code, 200)
        self.assertEqual(body["policy"], "all")
        self.assertIs(body["key"], None)  # 已有 key，不发新把
        _, status, _ = call(f"{self.base}/admin/security/status")
        self.assertIs(status["enforced"], True)

    def test_enable_all_empty_keys_issues_first_key_once(self):
        call(f"{self.base}/admin/keys", "PUT", {"expected_revision": 1, "keys": []})
        code, body, hdrs = call(f"{self.base}/admin/security/enable", "POST",
                                {"enforce": True, "key_name": "first"})
        self.assertEqual(code, 200)
        self.assertTrue(body["key"].startswith("sk-af-"))
        self.assertEqual(hdrs.get("Cache-Control"), "no-store")
        _, status, _ = call(f"{self.base}/admin/security/status")
        self.assertEqual(status["key_count"], 1)
        self.assertEqual(status["keys"][0]["name"], "first")
        self.assertIsNotNone(status["keys"][0]["created_at"])
        # 一次性：明文只此一次，status 无明文
        self.assertNotIn(body["key"], json.dumps(status))

    # ---------- create / revoke ----------

    def test_create_key_named_once_plaintext(self):
        code, body, hdrs = call(f"{self.base}/admin/security/keys", "POST", {"name": "ops"})
        self.assertEqual(code, 200)
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["key"].startswith("sk-af-"))
        self.assertEqual(body["name"], "ops")
        self.assertEqual(hdrs.get("Cache-Control"), "no-store")
        # 同名冲突 400
        code, dup, _ = call(f"{self.base}/admin/security/keys", "POST", {"name": "ops"})
        self.assertEqual(code, 400)

    def test_revoke_by_id_then_404(self):
        _, created, _ = call(f"{self.base}/admin/security/keys", "POST", {"name": "tmp"})
        code, body, _ = call(f"{self.base}/admin/security/keys/revoke", "POST", {"id": "t"})
        self.assertEqual(code, 200)
        self.assertEqual(body["status"], "ok")
        _, status, _ = call(f"{self.base}/admin/security/status")
        self.assertEqual(status["key_count"], 1)  # 只剩 tmp
        code, err, _ = call(f"{self.base}/admin/security/keys/revoke", "POST", {"id": "t"})
        self.assertEqual(code, 404)
        self.assertIn("t", err["error"])

    def test_invalid_inputs(self):
        code, body, _ = call(f"{self.base}/admin/security/enable", "POST", {})
        self.assertEqual(code, 400)  # 缺 enforce
        code, body, _ = call(f"{self.base}/admin/security/keys", "POST", {"name": "x" * 101})
        self.assertEqual(code, 400)
        code, body, _ = call(f"{self.base}/admin/security/keys", "POST", {"name": "bad\x01name"})
        self.assertEqual(code, 400)

    # ---------- PUT /admin/keys 校验收紧（D1） ----------

    def test_put_keys_validators(self):
        future = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
        code, body, _ = call(f"{self.base}/admin/keys", "PUT", {
            "expected_revision": 1,
            "keys": [{"id": "t", "key": "gw-sec-key", "name": "n" * 101}]})
        self.assertEqual(code, 400)
        code, body, _ = call(f"{self.base}/admin/keys", "PUT", {
            "expected_revision": 1,
            "keys": [{"id": "t", "key": "gw-sec-key", "expires_at": "not-a-date"}]})
        self.assertEqual(code, 400)
        code, body, _ = call(f"{self.base}/admin/keys", "PUT", {
            "expected_revision": 1,
            "keys": [{"id": "t", "key": "gw-sec-key", "enabled": "yes"}]})
        self.assertEqual(code, 400)
        code, body, _ = call(f"{self.base}/admin/keys", "PUT", {
            "expected_revision": 1,
            "keys": [{"id": "t", "key": "gw-sec-key", "name": "ops",
                      "expires_at": future, "enabled": True}]})
        self.assertEqual(code, 200)

    # ---------- 数据面（Step 3） ----------

    def _chat(self, key=None):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        try:
            req = urllib.request.Request(
                f"{self.base}/v1/chat/completions",
                data=json.dumps({"model": "no-such-model", "messages": []}).encode(),
                method="POST", headers={"Content-Type": "application/json", **headers})
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_data_plane_expired_key_401(self):
        past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        call(f"{self.base}/admin/keys", "PUT", {
            "expected_revision": 1,
            "keys": [{"id": "t", "key": "gw-sec-key", "expires_at": past}]})
        self.assertEqual(self._chat("gw-sec-key"), 401)

    def test_data_plane_disabled_key_401(self):
        call(f"{self.base}/admin/keys", "PUT", {
            "expected_revision": 1,
            "keys": [{"id": "t", "key": "gw-sec-key", "enabled": False}]})
        self.assertEqual(self._chat("gw-sec-key"), 401)

    def test_data_plane_policy_off_allows_any(self):
        call(f"{self.base}/admin/security/enable", "POST", {"enforce": False})
        self.assertEqual(self._chat(None), 404)  # 鉴权跳过 → 到路由层 404 no_route
        self.assertEqual(self._chat("whatever"), 404)

    def test_data_plane_generated_key_works(self):
        call(f"{self.base}/admin/keys", "PUT", {"expected_revision": 1, "keys": []})
        _, body, _ = call(f"{self.base}/admin/security/enable", "POST",
                          {"enforce": True, "key_name": "gen"})
        self.assertEqual(self._chat(body["key"]), 404)  # 鉴权过 → 路由 404
        self.assertEqual(self._chat("wrong"), 401)

    # ---------- requestlog key_name 审计列（Step 4 / D5） ----------

    def test_requestlog_carries_key_name(self):
        self.assertEqual(self._chat("gw-sec-key"), 404)   # 有效 key：行带其名
        self.assertEqual(self._chat("bogus"), 401)        # 无效：无身份 → None
        rows = call(f"{self.base}/api/requests?limit=5",
             headers={"Authorization": "Bearer gw-sec-key"})[1]["requests"]
        by_status = {r["status"]: r for r in rows}
        self.assertEqual(by_status[404]["key_name"], "t")
        self.assertIsNone(by_status[401]["key_name"])

    def test_requestlog_key_name_created_key_and_off(self):
        _, body, _ = call(f"{self.base}/admin/security/keys", "POST", {"name": "ops"})
        self.assertEqual(self._chat(body["key"]), 404)
        rows = call(f"{self.base}/api/requests?limit=3",
             headers={"Authorization": "Bearer gw-sec-key"})[1]["requests"]
        self.assertEqual(rows[0]["key_name"], "ops")
        call(f"{self.base}/admin/security/enable", "POST", {"enforce": False})
        self.assertEqual(self._chat(None), 404)
        rows = call(f"{self.base}/api/requests?limit=2",
             headers={"Authorization": "Bearer gw-sec-key"})[1]["requests"]
        self.assertIsNone(rows[0]["key_name"])


    # ---------- A2 凭据外移 ----------

    def test_put_keys_externalized_and_get_strips_plaintext(self):
        import hashlib
        code, body, _ = call(f"{self.base}/admin/keys", "PUT",
                             {"expected_revision": 1,
                              "keys": [{"id": "k1", "key": "sk-plain-aaa"},
                                       {"id": "k2", "key": "sk-plain-bbb", "name": "n2"}]})
        self.assertEqual(code, 200)
        # GET：条目只留 ref + 识别摘要，零明文
        code, view, _ = call(f"{self.base}/admin/keys")
        self.assertEqual(code, 200)
        self.assertNotIn("sk-plain", json.dumps(view))
        byid = {e["id"]: e for e in view["keys"]}
        self.assertEqual(byid["k1"]["ref"], "keys/k1")
        self.assertNotIn("key", byid["k1"])
        # 安全评审 #3：key_digest 是值的 sha256 前缀——admin 无鉴权（回环裁定）
        # 下不给本地进程留离线猜测 oracle，识别摘要不出 HTTP 面（盘上保留）
        self.assertNotIn("key_digest", json.dumps(view))
        # 磁盘：活动配置零明文；secrets 0600
        live = (self.f.root / "config" / "keys.json").read_text(encoding="utf-8")
        self.assertNotIn("sk-plain", live)
        sec = self.f.root / "secrets" / "keys" / "k1"
        self.assertEqual(sec.read_text(encoding="utf-8"), "sk-plain-aaa")
        import stat as _stat
        self.assertEqual(_stat.S_IMODE(sec.stat().st_mode), 0o600)
        # 数据面：明文 key 照常过闸（鉴权走 secrets 解析）
        code, _, _ = call(f"{self.base}/v1/chat/completions", "POST",
                          {"model": "nope", "messages": []},
                          headers={"Authorization": "Bearer sk-plain-aaa"})
        self.assertEqual(code, 404)  # 过闸后 no_route（非 401）

    def test_put_keys_case_ambiguous_ids_rejected(self):
        # 安全评审 #8 同则（keys 写路径）：A/a 在不区分大小写文件系统上
        # 互撞 secrets 槽位 → fail-closed 拒收。
        code, body, _ = call(f"{self.base}/admin/keys", "PUT",
                             {"expected_revision": 1,
                              "keys": [{"id": "A", "key": "x1"},
                                       {"id": "a", "key": "x2"}]})
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "invalid_config")
        self.assertTrue(any("大小写歧义" in i for i in body["issues"]), body)

    def test_security_issued_key_externalized(self):
        code, body, hdrs = call(f"{self.base}/admin/security/keys", "POST",
                                {"name": "ops"})
        self.assertEqual(code, 200)
        issued = body["key"]
        self.assertTrue(issued.startswith("sk-af-"))
        self.assertEqual(hdrs.get("Cache-Control"), "no-store")
        # 磁盘零明文（交付只在响应体一次）
        live = (self.f.root / "config" / "keys.json").read_text(encoding="utf-8")
        self.assertNotIn(issued, live)
        # secrets 在位，鉴权可解析
        code, _, _ = call(f"{self.base}/v1/chat/completions", "POST",
                          {"model": "nope", "messages": []},
                          headers={"Authorization": f"Bearer {issued}"})
        self.assertEqual(code, 404)  # 过闸后 no_route（非 401）

    def test_stale_key_secret_removed_on_replace(self):
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 1, "keys": [{"id": "k1", "key": "sk-gone-1"}]})
        self.assertTrue((self.f.root / "secrets" / "keys" / "k1").is_file())
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 2, "keys": [{"id": "k2", "key": "sk-here-2"}]})
        self.assertFalse((self.f.root / "secrets" / "keys" / "k1").exists())
        self.assertTrue((self.f.root / "secrets" / "keys" / "k2").is_file())

    def test_put_keys_conflict_leaves_active_credential_untouched(self):
        # 安全评审 #1：secrets 写必须后于 keys.json CAS 提交——409 路径零副作用，
        # 被拒请求不得轮换活跃凭据（旧值照常过闸、新值不得生效）。
        code, _, _ = call(f"{self.base}/admin/keys", "PUT",
                          {"expected_revision": 1,
                           "keys": [{"id": "t", "key": "sk-orig-1"}]})
        self.assertEqual(code, 200)
        code, _, _ = call(f"{self.base}/admin/keys", "PUT",
                          {"expected_revision": 99,
                           "keys": [{"id": "t", "key": "sk-evil-9"}]})
        self.assertEqual(code, 409)
        self.assertEqual((self.f.root / "secrets" / "keys" / "t").read_text(),
                         "sk-orig-1")
        code, _, _ = call(f"{self.base}/v1/chat/completions", "POST",
                          {"model": "nope", "messages": []},
                          headers={"Authorization": "Bearer sk-orig-1"})
        self.assertEqual(code, 404)  # 旧值仍过闸（no_route 非 401）
        code, _, _ = call(f"{self.base}/v1/chat/completions", "POST",
                          {"model": "nope", "messages": []},
                          headers={"Authorization": "Bearer sk-evil-9"})
        self.assertEqual(code, 401)  # 被拒请求携带的新值不生效

    def test_revoke_removes_secret_slot(self):
        # 安全评审 #4：吊销即清明文槽位——明文不残留活跃 secrets 域。
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 1,
              "keys": [{"id": "t", "key": "gw-sec-key"},
                       {"id": "gone", "key": "sk-gone-1"}]})
        code, _, _ = call(f"{self.base}/admin/security/keys/revoke", "POST",
                          {"id": "gone"})
        self.assertEqual(code, 200)
        self.assertFalse((self.f.root / "secrets" / "keys" / "gone").exists())
        self.assertTrue((self.f.root / "secrets" / "keys" / "t").is_file())

    def test_put_keys_rejects_unsafe_ids(self):
        # 安全评审 #8：id 必须是单安全段——越界 id 不得借 write_secret 变 500，
        # 也不得派生嵌套/穿越 secrets 槽位。
        for bad in ("bad/id", "../escape", "a b"):
            code, body, _ = call(f"{self.base}/admin/keys", "PUT",
                                 {"expected_revision": 1,
                                  "keys": [{"id": bad, "key": "sk-x-1"}]})
            self.assertEqual(code, 400, bad)
            self.assertEqual(body["error"], "invalid_config", bad)

    def test_put_profiles_rejects_keys_namespace_ref(self):
        # 安全评审 #7：凭据命名空间隔离——上游 credential_ref 不得指向 keys/
        # （网关鉴权域），防上游写路径覆写鉴权槽位。
        code, body, _ = call(f"{self.base}/admin/profiles", "PUT", {
            "expected_revision": 0,
            "profiles": {"u1": {
                "kind": "cloud", "models": ["demo-model"],
                "credential_ref": "keys/t",
                "ingress": {"openai": True, "anthropic": True},
                "enabled": True, "source": "user", "note": ""}}})
        self.assertEqual(code, 400)
        self.assertEqual(body["error"], "invalid_config")
        self.assertTrue(any("keys/" in i for i in body["issues"]), body)


# ---------- 0.1.7 鉴权兼容：x-api-key 入站 ----------

XKEY = "gw-x-key"


class XApiKeyAuthTest(unittest.TestCase):
    """头优先级契约（0.1.7 交接裁定）：

    - Authorization 缺席 → 首个 x-api-key 值为唯一候选（同一钥匙库）；
    - Authorization 在场（任何形态）→ 仅 Bearer 形有效，失败不回落 x-api-key；
    - 双头并存 → 只选 Bearer，审计记 Bearer 身份；
    - 重复头取首值，不遍历候选；off 放行但审计照记所选头。
    """

    def setUp(self):
        self.f = GatewayFixture()
        self.base = self.f.base_url
        call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 0,
              "keys": [{"id": "t", "key": "gw-sec-key"},
                       {"id": "x", "key": XKEY}]})

    def tearDown(self):
        self.f.stop()
        self.f.cleanup()

    def _post(self, path, headers):
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=json.dumps({"model": "no-such-model", "messages": []}).encode(),
            method="POST", headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def _latest_key_name(self):
        rows = call(f"{self.base}/api/requests?limit=1",
             headers={"Authorization": "Bearer gw-sec-key"})[1]["requests"]
        return rows[0]["key_name"]

    def test_x_api_key_alone_passes_both_inference_paths(self):
        # 旧版此处 401（x-api-key 被无视）；0.1.7 起同一钥匙库放行 → 路由 404
        self.assertEqual(self._post("/v1/chat/completions",
                                    {"x-api-key": XKEY}), 404)
        self.assertEqual(self._latest_key_name(), "x")
        self.assertEqual(self._post("/v1/messages", {"x-api-key": XKEY}), 404)
        self.assertEqual(self._latest_key_name(), "x")

    def test_x_api_key_invalid_401_without_identity(self):
        self.assertEqual(self._post("/v1/chat/completions",
                                    {"x-api-key": "wrong"}), 401)
        self.assertIsNone(self._latest_key_name())
        self.assertEqual(self._post("/v1/messages",
                                    {"x-api-key": ""}), 401)  # 空值 ≡ 缺失
        self.assertEqual(self._post("/v1/messages",
                                    {"x-api-key": "   "}), 401)  # 纯空白 ≡ 缺失

    def test_bearer_wins_when_both_present(self):
        headers = {"Authorization": "Bearer gw-sec-key", "x-api-key": XKEY}
        self.assertEqual(self._post("/v1/chat/completions", headers), 404)
        self.assertEqual(self._post("/v1/messages", headers), 404)
        rows = call(f"{self.base}/api/requests?limit=2",
             headers={"Authorization": "Bearer gw-sec-key"})[1]["requests"]
        self.assertEqual([r["key_name"] for r in rows], ["t", "t"])  # 两行均记 Bearer 身份

    def test_authorization_present_never_falls_back(self):
        for auth in ("Bearer wrong", "Basic abc", "", "Bearer", "bearer gw-sec-key"):
            headers = {"Authorization": auth, "x-api-key": XKEY}
            self.assertEqual(self._post("/v1/chat/completions", headers), 401,
                             f"Authorization={auth!r} 不应回落 x-api-key")
            self.assertEqual(self._post("/v1/messages", headers), 401,
                             f"Authorization={auth!r} 不应回落 x-api-key")

    def test_disabled_and_expired_key_rejected_via_x_api_key(self):
        code, _, _ = call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 1,
              "keys": [{"id": "t", "key": "gw-sec-key"},
                       {"id": "off", "key": XKEY, "enabled": False}]})
        self.assertEqual(code, 200)  # 停用写入须成功，401 才归因 enabled=false
        self.assertEqual(self._post("/v1/chat/completions",
                                    {"x-api-key": XKEY}), 401)
        past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
        code, _, _ = call(f"{self.base}/admin/keys", "PUT",
             {"expected_revision": 2,
              "keys": [{"id": "t", "key": "gw-sec-key"},
                       {"id": "old", "key": XKEY, "expires_at": past}]})
        self.assertEqual(code, 200)  # 过期写入须成功，401 才归因 expires_at
        self.assertEqual(self._post("/v1/messages", {"x-api-key": XKEY}), 401)

    def test_duplicate_x_api_key_first_value_no_iteration(self):
        # 重复头取首值；首值无效即 401，不得遍历候选找可用 key
        import http.client
        from urllib.parse import urlsplit
        host, port = urlsplit(self.base).netloc.split(":")
        conn = http.client.HTTPConnection(host, int(port), timeout=10)
        body = json.dumps({"model": "no-such-model", "messages": []}).encode()
        conn.putrequest("POST", "/v1/chat/completions")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("x-api-key", "wrong-first")
        conn.putheader("x-api-key", XKEY)
        conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        resp = conn.getresponse()
        code = resp.status
        resp.read()
        conn.close()
        self.assertEqual(code, 401)  # 首值无效即 401，不遍历候选
        # 反序（首值有效、末值无效）：仍取首值 → 通过鉴权到路由 404，不取末值
        conn = http.client.HTTPConnection(host, int(port), timeout=10)
        conn.putrequest("POST", "/v1/chat/completions")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("x-api-key", XKEY)
        conn.putheader("x-api-key", "wrong-second")
        conn.putheader("Content-Length", str(len(body)))
        conn.endheaders(body)
        resp = conn.getresponse()
        code = resp.status
        resp.read()
        conn.close()
        self.assertEqual(code, 404)

    def test_off_mode_passthrough_audits_selected_header(self):
        call(f"{self.base}/admin/security/enable", "POST", {"enforce": False})
        self.assertEqual(self._post("/v1/chat/completions",
                                    {"x-api-key": XKEY}), 404)
        self.assertEqual(self._latest_key_name(), "x")   # off 仍记所选头身份
        self.assertEqual(self._post("/v1/messages",
                                    {"x-api-key": "nope"}), 404)
        self.assertIsNone(self._latest_key_name())       # 无命中为 null
        self.assertEqual(self._post("/v1/messages",
                                    {"Authorization": "Bearer gw-sec-key",
                                     "x-api-key": XKEY}), 404)
        self.assertEqual(self._latest_key_name(), "t")   # 双头仍选 Bearer
        self.assertEqual(self._post("/v1/messages",
                                    {"Authorization": "Bearer nope",
                                     "x-api-key": XKEY}), 404)  # off 不因无效 Bearer 拒绝
        self.assertIsNone(self._latest_key_name())               # 所选头（Bearer）无命中 → null


if __name__ == "__main__":
    unittest.main()
