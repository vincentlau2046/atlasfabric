# 块10 O4 S2：Codex OAuth 流 + 管理面（ledger docs/sdd/2026-12-11-block10-o4-
# oauth-quota/progress.md S2 + F-O4-1 写先于用 + R-O4-2 脱敏红线）。
# 全部 fixture 用合成 token/合成域名（.invalid），无真实凭据/真实 provider 组合。
import json
import time
import unittest
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import oauth


class _Crash(Exception):
    """FakeOAuthServer crash 注入：响应不达直接断连。"""


class _FakeOAuthHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n).decode("utf-8") if n else ""
        data = dict(urllib.parse.parse_qsl(raw, keep_blank_values=True))
        fake = self.server.fake
        path = urllib.parse.urlsplit(self.path).path
        if path.endswith("/oauth/device/code"):
            self._json(200, fake.device_code_grant(data))
            return
        if path.endswith("/oauth/token"):
            try:
                out = fake.token_grant(data)
            except _Crash:
                self.close_connection = True  # crash 注入：响应不达
                return
            self._json(out[0], out[1])
            return
        if path.endswith("/oauth/revoke"):
            fake.revokes.append(dict(data))
            self._json(fake.revoke_status, {"revoked": True})
            return
        self._json(404, {"error": "not_found"})

    def do_GET(self):
        fake = self.server.fake
        path = urllib.parse.urlsplit(self.path).path
        if path.endswith("/api/codex/quota_window"):
            # S4：合成 5h/周配额窗口响应（无真实 provider 形态）
            auth = self.headers.get("Authorization") or ""
            fake.window_auths.append(auth)
            token = auth[len("Bearer "):] if auth.startswith("Bearer ") else ""
            if fake.window_status != 200:
                self._json(fake.window_status, {"error": "synthetic-error"})
                return
            self._json(200, fake.window_by_access.get(token,
                                                      fake.window_payload))
            return
        self._json(404, {"error": "not_found"})


class _FakeOAuthHTTPServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, fake):
        super().__init__(("127.0.0.1", 0), _FakeOAuthHandler)
        self.fake = fake


class FakeOAuthServer:
    """合成 OAuth 提供方（单测 fixture；无真实凭据/域名/provider 组合）。

    - device/code：签发合成 device_code/user_code/verification_uri（interval=0
      便于测试即时轮询），记录 code_challenge（S256）供 token 阶段 PKCE 配对
      校验；
    - token：grant_type=device_code → 审批态（approve）+ PKCE 配对双通过才发
      token；grant_type=refresh_token → 轮转新 access/refresh（crash 注入时
      保留上一代 refresh 宽限供重试恢复——合成旋转宽限）；
    - crash 注入：crash_on_refresh = True → 下一次 refresh 在轮转生效后不发
      响应直接断连（F-O4-1「服务端已轮转、响应未达」窗口模拟）。
    """
    DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"

    def __init__(self):
        self.seq = 0
        self.device_grants: dict[str, dict] = {}
        self.device_seq = 0
        self.valid_refresh: set[str] = set()
        self.refresh_calls: list[str] = []
        self.revokes: list[dict] = []
        self.revoke_status = 200
        self.reject_refresh = False
        self.expire_device = False
        self.crash_on_refresh = False
        self.crash_done = False
        self.pkce_pairings: list[tuple[str, str]] = []  # (challenge, verifier)
        self.device_token_calls = 0   # device grant token 端点命中数
        self.device_grant_delay = 0.0  # 放大竞态窗（并发轮询单飞用）
        # S4：合成配额窗口响应
        self.window_payload: dict = {
            "five_hour": {"used_percent": 20.0,
                          "resets_at": "2026-12-11T20:00:00Z"},
            "weekly": {"used_percent": 5.0}}
        self.window_status = 200
        self.window_auths: list[str] = []
        self.window_by_access: dict[str, dict] = {}  # 按 access token 定制窗口
        self._httpd = _FakeOAuthHTTPServer(self)
        self._thread = None
        self.base = f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def start(self):
        import threading
        self._thread = threading.Thread(target=self._httpd.serve_forever,
                                        daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()

    def endpoints(self) -> dict:
        return {"device_code": f"{self.base}/oauth/device/code",
                "token": f"{self.base}/oauth/token",
                "refresh": f"{self.base}/oauth/token",
                "revoke": f"{self.base}/oauth/revoke",
                "quota_window": f"{self.base}/api/codex/quota_window"}

    def approve(self, code: str | None = None) -> None:
        """审批 device grant（按 device_code 或 user_code 匹配；None 全批）。"""
        for dc, rec in self.device_grants.items():
            if code is None or code == dc or code == rec.get("user_code"):
                rec["approved"] = True

    # ---------- 端点实现 ----------

    def device_code_grant(self, data: dict) -> dict:
        self.device_seq += 1
        device_code = f"synthetic-device-code-{self.device_seq}"
        user_code = f"SYN-{self.device_seq:04d}"
        self.device_grants[device_code] = {
            "user_code": user_code,
            "challenge": data.get("code_challenge"),
            "method": data.get("code_challenge_method"),
            "approved": False,
        }
        return {"device_code": device_code,
                "user_code": user_code,
                "verification_uri": f"{self.base}/synthetic-device",
                "interval": 0, "expires_in": 600}

    def _issue(self) -> tuple[int, dict]:
        self.seq += 1
        body = {"access_token": f"synthetic-access-{self.seq}",
                "refresh_token": f"synthetic-refresh-{self.seq}",
                "token_type": "bearer", "expires_in": 3600, "scope": "codex"}
        self.valid_refresh.add(body["refresh_token"])
        return (200, body)

    def token_grant(self, data: dict) -> tuple[int, dict]:
        if data.get("grant_type") == self.DEVICE_GRANT:
            self.device_token_calls += 1
            if self.device_grant_delay:
                time.sleep(self.device_grant_delay)
            rec = self.device_grants.get(data.get("device_code") or "")
            if rec is None:
                return (400, {"error": "invalid_grant"})
            if self.expire_device or rec.get("expired"):
                return (400, {"error": "expired_token"})
            if not rec["approved"]:
                return (400, {"error": "authorization_pending"})
            verifier = data.get("code_verifier") or ""
            self.pkce_pairings.append((rec.get("challenge") or "", verifier))
            if (rec.get("method") != "S256" or not verifier
                    or oauth.code_challenge_s256(verifier) != rec["challenge"]):
                return (400, {"error": "invalid_grant"})
            return self._issue()
        if data.get("grant_type") == "refresh_token":
            self.refresh_calls.append(data.get("refresh_token") or "")
            if self.reject_refresh:
                return (400, {"error": "invalid_grant"})
            tok = data.get("refresh_token") or ""
            if tok not in self.valid_refresh:
                return (400, {"error": "invalid_grant"})
            status, body = self._issue()  # 轮转先生效（新 refresh 入有效集）
            if self.crash_on_refresh and not self.crash_done:
                self.crash_done = True
                raise _Crash()  # 响应不达：服务端已轮转、客户端未落盘
            self.valid_refresh.discard(tok)  # 正常路径严格轮转
            return (status, body)
        return (400, {"error": "unsupported_grant_type"})


ACCESS = "synthetic-access-old"
REFRESH = "synthetic-refresh-old"
FLOW_MASK_KEYS = {"flow_id", "provider", "account_id", "user_code",
                  "verification_uri", "interval_s", "expires_at", "status"}


class OAuthFlowUnitTest(unittest.TestCase):
    """oauth.py 流函数级测试（不经 HTTP 管理面）。"""

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.fake = FakeOAuthServer().start()

    def tearDown(self):
        self.fake.stop()
        self._tmp.cleanup()

    # ---------- 端点常量（集中模块顶部） ----------

    def test_endpoint_constants_module_top_synthetic_replaceable(self):
        eps = oauth.CODEX_OAUTH_ENDPOINTS
        for key in ("authorize", "device_code", "token", "refresh",
                    "quota_window"):
            self.assertIn(key, eps)
        # 合成占位域名（.invalid 不解析）——真实值实现期以官方公开文档核对
        for url in eps.values():
            host = urllib.parse.urlsplit(url).hostname or ""
            self.assertTrue(host.endswith(".invalid"), url)

    # ---------- PKCE ----------

    def test_pkce_verifier_grammar_and_challenge_s256(self):
        v = oauth.generate_code_verifier()
        self.assertTrue(43 <= len(v) <= 128)
        allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
                      "0123456789-._~")
        self.assertTrue(set(v) <= allowed)
        ch = oauth.code_challenge_s256(v)
        import base64
        import hashlib
        expect = base64.urlsafe_b64encode(
            hashlib.sha256(v.encode("ascii")).digest()).decode().rstrip("=")
        self.assertEqual(ch, expect)
        self.assertNotIn("=", ch)  # base64url 无 padding
        self.assertNotEqual(oauth.code_challenge_s256(
            oauth.generate_code_verifier()), ch)

    # ---------- Device 授权流 ----------

    def _start(self, **kw):
        return oauth.start_device_flow(self.root, endpoints=self.fake.endpoints(),
                                       **kw)

    def test_device_flow_start_returns_masked_face(self):
        flow = self._start()
        self.assertEqual(set(flow), FLOW_MASK_KEYS)
        self.assertEqual(flow["status"], "pending")
        self.assertTrue(flow["user_code"].startswith("SYN-"))
        self.assertTrue(flow["verification_uri"].startswith(self.fake.base))
        dump = json.dumps(flow)
        self.assertNotIn("synthetic-device-code", dump)   # device_code 不出掩码面
        self.assertNotIn("verifier", dump)

    def test_device_flow_poll_pending_then_done_saves_account(self):
        flow = self._start()
        st = oauth.poll_device_flow(self.root, flow["flow_id"],
                                    endpoints=self.fake.endpoints())
        self.assertEqual(st["status"], "pending")  # 未审批
        self.fake.approve(flow["user_code"])
        st = oauth.poll_device_flow(self.root, flow["flow_id"],
                                    endpoints=self.fake.endpoints())
        self.assertEqual(st["status"], "done")
        self.assertEqual(st["account_id"], flow["account_id"])
        rec = oauth.load_account(self.root, flow["account_id"])
        self.assertTrue(rec["access_token"].startswith("synthetic-access-"))
        self.assertTrue(rec["refresh_token"].startswith("synthetic-refresh-"))
        self.assertEqual(rec["provider"], "codex")
        self.assertGreater(rec["expires_at"], time.time())
        # PKCE 配对在 token 阶段已验证（服务端校验通过 = 流携带了配对）
        ch, verifier = self.fake.pkce_pairings[-1]
        self.assertEqual(oauth.code_challenge_s256(verifier), ch)

    def test_device_flow_done_idempotent_and_masked(self):
        flow = self._start()
        self.fake.approve(flow["user_code"])
        oauth.poll_device_flow(self.root, flow["flow_id"],
                               endpoints=self.fake.endpoints())
        st = oauth.poll_device_flow(self.root, flow["flow_id"],
                                    endpoints=self.fake.endpoints())
        self.assertEqual(st["status"], "done")
        self.assertEqual(set(st), FLOW_MASK_KEYS)

    def test_device_flow_expired_when_provider_reports_expired(self):
        flow = self._start()
        self.fake.approve(flow["user_code"])
        self.fake.expire_device = True
        st = oauth.poll_device_flow(self.root, flow["flow_id"],
                                    endpoints=self.fake.endpoints())
        self.assertEqual(st["status"], "expired")
        self.assertIsNone(oauth.load_account(self.root, flow["account_id"]))

    def test_device_flow_unknown_flow_id_rejected(self):
        with self.assertRaises(oauth.OAuthError):
            oauth.poll_device_flow(self.root, "oafl-nonexistent")

    def test_device_flow_concurrent_polls_single_token_request(self):
        # S6b-2：流态读-改-写收进 _FLOWS_LOCK——并发双轮询同 flow 只发生
        # 一次 token 端点请求（单飞语义对齐 R-O4-6）
        import threading
        flow = self._start()
        self.fake.approve(flow["user_code"])
        self.fake.device_grant_delay = 0.2  # 放大竞态窗
        barrier = threading.Barrier(2)
        results: list[dict] = []

        def worker():
            barrier.wait()
            results.append(oauth.poll_device_flow(
                self.root, flow["flow_id"],
                endpoints=self.fake.endpoints()))

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(self.fake.device_token_calls, 1)  # 单飞：恰一次
        self.assertEqual([r["status"] for r in results], ["done", "done"])

    def test_device_flow_unsupported_provider_rejected(self):
        with self.assertRaises(oauth.OAuthError):
            self._start(provider="other-provider")

    # ---------- F-O4-1：刷新写先于用 ----------

    def _save_old(self):
        oauth.save_account(self.root, "acct-1", provider="codex",
                           access_token=ACCESS, refresh_token=REFRESH,
                           expires_at=int(time.time()) + 30)
        # fixture 预置：fake 只接受自己签发的 refresh_token——测试账号的
        # refresh_token 预入有效集（合成旋转宽限见 crash 用例）
        self.fake.valid_refresh.add(REFRESH)

    def test_refresh_crash_before_persist_keeps_old_token_not_expired(self):
        # F-O4-1 RED 核心：FakeOAuthServer 注入 crash 点（轮转后响应不达）——
        # 旧 token 必须仍在盘上、账号不落 expired（响应未达 → 轮转状态未知，
        # 不毒化账号；旧 access 可能仍有效）。
        self._save_old()
        refresher = oauth.codex_refresh_refresher(
            endpoints=self.fake.endpoints())
        self.fake.crash_on_refresh = True
        with self.assertRaises(oauth.OAuthTransportError):
            oauth.refresh_if_needed(self.root, "acct-1", refresher=refresher)
        stored = oauth.load_account(self.root, "acct-1")
        self.assertEqual(stored["access_token"], ACCESS)
        self.assertEqual(stored["refresh_token"], REFRESH)
        self.assertFalse(oauth.account_status(self.root, "acct-1")["expired"])
        # 解除 crash 后重试恢复（合成旋转宽限：上一代 refresh 仍被接受）
        rec = oauth.refresh_if_needed(self.root, "acct-1", refresher=refresher)
        self.assertTrue(rec["access_token"].startswith("synthetic-access-"))
        self.assertFalse(oauth.account_status(self.root, "acct-1")["expired"])

    def test_refresh_normal_path_persists_before_enabling(self):
        # F-O4-1 正常路径：刷新响应到达后先原子落盘新 refresh/access 再启用
        #（返回给调用方）——落盘调用先于返回，且落盘内容 = 响应新凭据。
        self._save_old()
        refresher = oauth.codex_refresh_refresher(
            endpoints=self.fake.endpoints())
        persisted: list[dict] = []
        orig = oauth._write_record

        def spy(path, record):
            persisted.append(dict(record))
            return orig(path, record)

        with mock.patch.object(oauth, "_write_record", spy):
            rec = oauth.refresh_if_needed(self.root, "acct-1",
                                          refresher=refresher)
        self.assertEqual(len(persisted), 1)
        self.assertTrue(persisted[0]["access_token"].startswith(
            "synthetic-access-"))
        self.assertTrue(persisted[0]["refresh_token"].startswith(
            "synthetic-refresh-"))
        # 返回（启用）时刻盘上已是同代新凭据——写先于用
        self.assertEqual(rec["access_token"], persisted[0]["access_token"])
        stored = oauth.load_account(self.root, "acct-1")
        self.assertEqual(stored["access_token"], rec["access_token"])
        self.assertEqual(stored["refresh_token"], rec["refresh_token"])
        self.assertFalse(oauth.account_status(self.root, "acct-1")["expired"])

    def test_refresh_rejected_marks_expired_s1_semantics(self):
        # 终态拒绝（invalid_grant）仍走 S1 语义：落 expired
        self._save_old()
        refresher = oauth.codex_refresh_refresher(
            endpoints=self.fake.endpoints())
        self.fake.reject_refresh = True
        with self.assertRaises(oauth.OAuthRefreshError):
            oauth.refresh_if_needed(self.root, "acct-1", refresher=refresher)
        self.assertTrue(oauth.account_status(self.root, "acct-1")["expired"])
        stored = oauth.load_account(self.root, "acct-1")
        self.assertEqual(stored["access_token"], ACCESS)  # 原凭据保留
        msg = ""
        try:
            oauth.refresh_if_needed(self.root, "acct-1", refresher=refresher)
        except oauth.OAuthError as exc:
            msg = str(exc)
        self.assertNotIn(ACCESS, msg)
        self.assertNotIn(REFRESH, msg)  # R-O4-2：异常面无 token 明文

    # ---------- 注销删档 + 撤销尽力而为 ----------

    def test_revoke_account_deletes_and_calls_revocation_best_effort(self):
        self._save_old()
        out = oauth.revoke_account(self.root, "acct-1",
                                   endpoints=self.fake.endpoints())
        self.assertEqual(out["status"], "deleted")
        self.assertIsNone(oauth.load_account(self.root, "acct-1"))
        self.assertEqual(len(self.fake.revokes), 1)
        self.assertTrue(self.fake.revokes[0].get("token"))
        # 撤销端点 500 也照样删档（尽力而为）
        oauth.save_account(self.root, "acct-2", provider="codex",
                           access_token=ACCESS, refresh_token=REFRESH,
                           expires_at=int(time.time()) + 30)
        self.fake.revoke_status = 500
        out = oauth.revoke_account(self.root, "acct-2",
                                   endpoints=self.fake.endpoints())
        self.assertEqual(out["status"], "deleted")
        self.assertIsNone(oauth.load_account(self.root, "acct-2"))

    def test_revoke_missing_account_raises(self):
        with self.assertRaises(oauth.OAuthError):
            oauth.revoke_account(self.root, "nope",
                                 endpoints=self.fake.endpoints())


class OAuthAdminSurfaceTest(unittest.TestCase):
    """管理面线契约（GatewayFixture）：/admin/oauth*。"""

    @classmethod
    def setUpClass(cls):
        import tempfile
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from tests._harness import GatewayFixture
        cls._tmp = tempfile.TemporaryDirectory()
        cls.fake = FakeOAuthServer().start()
        # 管理面端点整组替换为 fake（fixture 化隔离；恢复在 tearDownClass）
        cls._orig_eps = dict(oauth.CODEX_OAUTH_ENDPOINTS)
        oauth.CODEX_OAUTH_ENDPOINTS.update(cls.fake.endpoints())
        cls.gw = GatewayFixture()
        cls.call = _call

    @classmethod
    def tearDownClass(cls):
        cls.gw.stop()
        cls.gw.cleanup()
        cls.fake.stop()
        oauth.CODEX_OAUTH_ENDPOINTS.clear()
        oauth.CODEX_OAUTH_ENDPOINTS.update(cls._orig_eps)
        cls._tmp.cleanup()

    def test_login_poll_done_accounts_delete_lifecycle(self):
        status, flow = _call(self.gw.base_url, "POST", "/admin/oauth/login",
                             {"provider": "codex"})
        self.assertEqual(status, 200)
        self.assertEqual(set(flow), FLOW_MASK_KEYS)
        self.assertEqual(flow["status"], "pending")
        self.assertNotIn("synthetic-device-code", json.dumps(flow))
        # 未审批 → pending
        status, st = _call(self.gw.base_url, "GET",
                           f"/admin/oauth/login/{flow['flow_id']}")
        self.assertEqual(status, 200)
        self.assertEqual(st["status"], "pending")
        # 审批 → done（账号落档）
        self.fake.approve(flow["user_code"])
        status, st = _call(self.gw.base_url, "GET",
                           f"/admin/oauth/login/{flow['flow_id']}")
        self.assertEqual(status, 200)
        self.assertEqual(st["status"], "done")
        self.assertEqual(st["account_id"], flow["account_id"])
        # 掩码清单读面（无 token 明文）
        status, view = _call(self.gw.base_url, "GET", "/admin/oauth/accounts")
        self.assertEqual(status, 200)
        ids = [a["account_id"] for a in view["accounts"]]
        self.assertIn(flow["account_id"], ids)
        self.assertNotIn("synthetic-access-", json.dumps(view))
        self.assertNotIn("synthetic-refresh-", json.dumps(view))
        # 注销删档
        status, out = _call(self.gw.base_url, "DELETE",
                            f"/admin/oauth/{flow['account_id']}")
        self.assertEqual(status, 200)
        self.assertEqual(out["status"], "deleted")
        self.assertEqual(len(self.fake.revokes), 1)  # 撤销尽力而为已调用
        status, view = _call(self.gw.base_url, "GET", "/admin/oauth/accounts")
        self.assertNotIn(flow["account_id"],
                         [a["account_id"] for a in view["accounts"]])

    def test_login_unknown_flow_404_and_unsupported_provider_400(self):
        status, out = _call(self.gw.base_url, "GET",
                            "/admin/oauth/login/oafl-nonexistent")
        self.assertEqual(status, 404)
        status, out = _call(self.gw.base_url, "POST", "/admin/oauth/login",
                            {"provider": "not-codex"})
        self.assertEqual(status, 400)
        self.assertEqual(out["error"], "unsupported_provider")
        status, out = _call(self.gw.base_url, "DELETE", "/admin/oauth/nope")
        self.assertEqual(status, 404)
        status, out = _call(self.gw.base_url, "DELETE",
                            "/admin/oauth/../escape")
        self.assertIn(status, (400, 404))

    def test_login_error_response_no_injected_config_echo(self):
        # S6c-2：HTTP 层断言——端点来源校验失败的错误响应体不含被拒配置文本
        oauth.CODEX_OAUTH_ENDPOINTS["device_code"] = "http://evil.invalid/d"
        try:
            status, out = _call(self.gw.base_url, "POST",
                                "/admin/oauth/login", {"provider": "codex"})
        finally:
            oauth.CODEX_OAUTH_ENDPOINTS.update(self.fake.endpoints())
        self.assertEqual(status, 502)
        body = json.dumps(out)
        self.assertNotIn("evil.invalid", body)   # 不回显注入值
        self.assertNotIn("device_code", body)    # 不回显 key
        # 中文固定文案经 json 转义——对解析后 detail 断言
        self.assertEqual(out.get("detail"), "oauth 端点配置非法（检查端点注入来源）")


def _call(base_url, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base_url + path, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


if __name__ == "__main__":
    unittest.main()
