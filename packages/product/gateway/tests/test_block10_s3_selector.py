# 块10 O4 S3：账号池选号器 + 账号级冷却账本（ledger progress.md S3 +
# F-O4-2 冷却 TTL 分立 + R-O4-1 注入层内部账本对池透明）。
# 全部 fixture 用合成 token/合成 provider 名，无真实凭据/provider 组合。
import json
import threading
import time
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import oauth, quota
from tests._harness import GatewayFixture
from tests.test_bridge_http import call

PROVIDER = "synthetic-provider"
ACCESS_A = "synthetic-oauth-a"
ACCESS_B = "synthetic-oauth-b"
STATIC_KEY = "synthetic-static-key"


class CooldownLedgerTest(unittest.TestCase):
    def setUp(self):
        self.ledger = quota.AccountCooldownLedger(default_ttl_s=18000.0)
        self.t0 = 1_000_000.0

    def test_cooldown_ttl_uses_retry_after_original_value_not_o1_clamp(self):
        # F-O4-2 RED 核心：Retry-After 原值（7200s > O1 的 3600 钳）必须原样
        # 生效——两套语义分立（O1 pools.parse_retry_after 会钳到 3600）
        ttl = self.ledger.note_429("acct-a", "7200", now=self.t0)
        self.assertEqual(ttl, 7200.0)
        self.assertGreater(self.ledger.remaining_s("acct-a", now=self.t0),
                           3600.0)
        self.assertTrue(self.ledger.cooled("acct-a", now=self.t0 + 3601))
        self.assertFalse(self.ledger.cooled("acct-a", now=self.t0 + 7201))

    def test_cooldown_default_is_codex_5h_window(self):
        # 无 Retry-After → Codex 5h 窗（18000s），不是 O1 的 10s/3600s 语义
        ttl = self.ledger.note_429("acct-a", None, now=self.t0)
        self.assertEqual(ttl, 18000.0)
        self.assertTrue(self.ledger.cooled("acct-a", now=self.t0 + 17999))
        self.assertFalse(self.ledger.cooled("acct-a", now=self.t0 + 18001))

    def test_cooldown_http_date_form_resolved_to_seconds(self):
        import email.utils
        date = email.utils.formatdate(self.t0 + 120, usegmt=True)
        ttl = self.ledger.note_429("acct-a", date, now=self.t0)
        self.assertAlmostEqual(ttl, 120.0, delta=1.0)

    def test_cooldown_malformed_values_fall_back_to_default(self):
        for raw in ("", "  ", "soon", "-5", "nan", "inf"):
            # 非 delay-seconds 文法的畸形值（含负值/非有限）→ 缺省 5h 窗
            ttl = self.ledger.note_429("acct-x", raw, now=self.t0)
            self.assertEqual(ttl, 18000.0, raw)

    def test_cooldown_clear_and_cooled_ids(self):
        self.ledger.note_429("acct-a", None, now=self.t0)
        self.ledger.note_429("acct-b", "60", now=self.t0)
        self.assertEqual(self.ledger.cooled_ids(now=self.t0),
                         {"acct-a", "acct-b"})
        self.ledger.clear("acct-a")
        self.assertEqual(self.ledger.cooled_ids(now=self.t0), {"acct-b"})

    def test_ledger_thread_safety_under_concurrency(self):
        # 并发安全：16 线程 × note_429/cooled 交错，账本状态收敛一致
        errors: list[Exception] = []

        def worker(i: int) -> None:
            try:
                for j in range(25):
                    aid = f"acct-{(i * 25 + j) % 40}"
                    self.ledger.note_429(aid, str(60 + j), now=self.t0)
                    self.ledger.cooled("acct-0", now=self.t0)
                    self.ledger.cooled_ids(now=self.t0)
            except Exception as exc:  # noqa: BLE001 — 收集后统一断言
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(16)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
        self.assertEqual(errors, [])
        self.assertLessEqual(len(self.ledger.cooled_ids(now=self.t0)), 40)


class SelectorTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.ledger = quota.AccountCooldownLedger(default_ttl_s=18000.0)
        self.t0 = time.time()

    def tearDown(self):
        self._tmp.cleanup()

    def _save(self, account_id, provider=PROVIDER, access=ACCESS_A,
              expired_at=None):
        oauth.save_account(
            self.root, account_id, provider=provider, access_token=access,
            refresh_token=f"synthetic-refresh-{account_id}",
            expires_at=int(self.t0 + 3600) if expired_at is None
            else int(expired_at))

    def test_selector_prefers_higher_quota_hint(self):
        self._save("acct-a")
        self._save("acct-b", access=ACCESS_B)
        picked = quota.select_account(
            self.root, PROVIDER, ledger=self.ledger,
            quota_hints={"acct-a": 10, "acct-b": 90})
        self.assertEqual(picked["account_id"], "acct-b")
        self.assertEqual(picked["access_token"], ACCESS_B)

    def test_selector_unknown_hint_sorts_after_known(self):
        self._save("acct-a")
        self._save("acct-b", access=ACCESS_B)
        picked = quota.select_account(self.root, PROVIDER, ledger=self.ledger,
                                      quota_hints={"acct-b": 5})
        self.assertEqual(picked["account_id"], "acct-b")  # 有数据排前
        picked = quota.select_account(self.root, PROVIDER, ledger=self.ledger)
        self.assertEqual(picked["account_id"], "acct-a")  # 全无数据：字典序

    def test_selector_skips_cooled_and_expired_accounts(self):
        self._save("acct-a")
        self._save("acct-b", access=ACCESS_B)
        self._save("acct-c", access="synthetic-oauth-c",
                   expired_at=self.t0 - 10)  # 已过期
        self.ledger.note_429("acct-a", None, now=self.t0)  # 冷却中
        picked = quota.select_account(self.root, PROVIDER, ledger=self.ledger,
                                      now=self.t0)
        self.assertEqual(picked["account_id"], "acct-b")

    def test_selector_filters_by_provider(self):
        self._save("acct-a", provider="other-provider")
        self._save("acct-b", access=ACCESS_B)
        picked = quota.select_account(self.root, PROVIDER, ledger=self.ledger)
        self.assertEqual(picked["account_id"], "acct-b")

    def test_selector_returns_none_when_no_candidates(self):
        self.assertIsNone(quota.select_account(self.root, PROVIDER,
                                               ledger=self.ledger))
        self._save("acct-a", expired_at=self.t0 - 10)
        self.assertIsNone(quota.select_account(self.root, PROVIDER,
                                               ledger=self.ledger))
        # 全冷却 → None（调用方回退静态 key 既有语义）
        self._save("acct-b", access=ACCESS_B)
        self.ledger.note_429("acct-b", None, now=self.t0)
        self.assertIsNone(quota.select_account(self.root, PROVIDER,
                                               ledger=self.ledger,
                                               now=self.t0))

    def test_selector_does_not_leak_tokens_in_statuses_view(self):
        # 选号器内部面返回 token；掩码清单读面（其数据源）永不带 token（R-O4-2）
        self._save("acct-a")
        dump = json.dumps(oauth.list_account_statuses(self.root))
        self.assertNotIn(ACCESS_A, dump)


class _AuthScriptStubHandler(BaseHTTPRequestHandler):
    """/v1/chat/completions 按脚本应答（script 耗尽后恒 200）并记录每次
    Authorization 头；/v1/models 恒 200。合成响应，无真实 provider 形态。"""
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _json(self, code, obj, extra=None):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        self._json(200, {"data": [{"id": "synthetic-model"}]})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        owner = self.server.owner
        owner.auths.append(self.headers.get("Authorization") or "")
        action = owner.script.pop(0) if owner.script else 200
        if action == 429:
            self._json(429, {"error": {"message": "rate limited"}},
                       extra={"Retry-After": owner.retry_after})
            return
        self._json(200, {"id": "chatcmpl-s3", "choices": [{"message": {
            "role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 3, "completion_tokens": 1}})


class _AuthScriptStub:
    def __init__(self, script=None, retry_after="7200"):
        self.script = list(script or [])
        self.retry_after = retry_after
        self.auths: list[str] = []
        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), _AuthScriptStubHandler)
        self._srv.owner = self
        self._srv.daemon_threads = True
        import threading
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self._srv.server_address[1]}"

    def stop(self):
        self._srv.shutdown()
        self._srv.server_close()


class OAuthInjectionHttpTest(unittest.TestCase):
    """S3 注入点线契约：cloud 转发凭据入口（直路 + 池路径）OAuth 账号替换
    静态 api_key；429 → 账号冷却 + 切号重试一次；无号回退静态 key。"""

    def setUp(self):
        self.gw = GatewayFixture()
        # /v1 面同 key 门禁（test_cloud_http 同款播种）
        code, _ = call(f"{self.gw.base_url}/admin/keys", "PUT",
                       {"expected_revision": 0,
                        "keys": [{"id": "t", "key": "gw-test-key"}]})
        self.assertEqual(code, 200)
        self.stub = _AuthScriptStub()
        # 直播 provider（不经 admin 探针面——S3 只钉注入语义）
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {
                PROVIDER: {"enabled": True,
                           "openai_base": self.stub.base_url + "/v1",
                           "anthropic_base": None,
                           "enabled_models": ["synthetic-model"],
                           "model_specs": {}, "aliases": {},
                           "key_env_var": "ATLASFABRIC_SYNTHETIC_PROVIDER_KEY",
                           "timeout": 600},
            }, "retired_aliases": {}}, 0)
        cloud_mod.secrets_set(self.gw.root,
                              "ATLASFABRIC_SYNTHETIC_PROVIDER_KEY", STATIC_KEY)

    def tearDown(self):
        self.stub.stop()
        self.gw.stop()
        self.gw.cleanup()

    def _save_accounts(self):
        now = int(time.time())
        oauth.save_account(self.gw.root, "acct-a", provider=PROVIDER,
                           access_token=ACCESS_A,
                           refresh_token="synthetic-refresh-a",
                           expires_at=now + 3600)
        oauth.save_account(self.gw.root, "acct-b", provider=PROVIDER,
                           access_token=ACCESS_B,
                           refresh_token="synthetic-refresh-b",
                           expires_at=now + 3600)

    def _infer(self):
        req = urllib.request.Request(
            f"{self.gw.base_url}/v1/chat/completions",
            data=json.dumps({"model": "synthetic-model",
                             "messages": [{"role": "user", "content": "hi"}]}
                            ).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer gw-test-key"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read())

    def test_direct_cloud_oauth_token_replaces_static_key(self):
        self._save_accounts()
        status, out = self._infer()
        self.assertEqual(status, 200)
        self.assertEqual(self.stub.auths, [f"Bearer {ACCESS_A}"])  # 字典序首个
        self.assertNotIn(STATIC_KEY, json.dumps(self.stub.auths))

    def test_direct_cloud_429_cools_account_and_switches_once(self):
        # F-O4-2 HTTP 面：429（Retry-After: 7200 原值）→ 冷却 acct-a + 切号
        # 重试一次（第二次请求不带被冷账号）；后续请求亦不再选 acct-a
        self._save_accounts()
        self.stub.script = [429, 200]
        status, out = self._infer()
        self.assertEqual(status, 200, out)
        self.assertEqual(self.stub.auths,
                         [f"Bearer {ACCESS_A}", f"Bearer {ACCESS_B}"])
        # 切号后第三次请求：acct-a 仍被冷却（7200s 原值生效）→ 仍选 acct-b
        status, out = self._infer()
        self.assertEqual(status, 200)
        self.assertEqual(self.stub.auths[-1], f"Bearer {ACCESS_B}")
        self.assertEqual(self.stub.auths.count(f"Bearer {ACCESS_A}"), 1)

    def test_direct_cloud_429_without_retry_after_uses_5h_window(self):
        # 无 Retry-After → 缺省 5h 窗冷却；切号语义不变
        self._save_accounts()
        self.stub.script = [429, 200]
        self.stub.retry_after = None
        status, out = self._infer()
        self.assertEqual(status, 200, out)
        self.assertEqual(self.stub.auths,
                         [f"Bearer {ACCESS_A}", f"Bearer {ACCESS_B}"])

    def test_direct_cloud_no_account_falls_back_to_static_key(self):
        # 无号可用 → 既有静态 api_key 语义不变（不制造新错误码）
        status, out = self._infer()
        self.assertEqual(status, 200)
        self.assertEqual(self.stub.auths, [f"Bearer {STATIC_KEY}"])

    def test_selector_failopen_emits_anomaly_and_forward_survives(self):
        # S6b-3：oauth 域故障（账号文件损坏）→ 行为不变（回退静态 key、
        # 转发成功）+ 异常账发射（账面可观测）
        self._save_accounts()
        (self.gw.root / "secrets" / "oauth" / "acct-a.json").write_text(
            "{not json", encoding="utf-8")
        status, out = self._infer()
        self.assertEqual(status, 200, out)  # 行为不变：转发成功
        self.assertEqual(self.stub.auths[-1], f"Bearer {STATIC_KEY}")
        import urllib.error as _ue
        # S7 钥匙面同批：异常 message 在 detail 门内——带已 seed 凭据读
        # （读者=操作者语义不变，S3e 批同先例）
        try:
            req = urllib.request.Request(
                f"{self.gw.base_url}/api/anomalies?category=cloud",
                headers={"Authorization": "Bearer gw-test-key"})
            with urllib.request.urlopen(req, timeout=10) as r:
                anomalies = json.loads(r.read())
        except _ue.HTTPError as e:
            anomalies = json.loads(e.read())
        msgs = [ev["message"] for ev in anomalies.get("events") or []]
        self.assertTrue(any("oauth_selector_fallback" in m for m in msgs),
                        msgs)

    def test_pool_path_oauth_token_replaces_static_key(self):
        # 池路径同面注入（同一凭据入口；R-O4-1 对池透明）
        self._save_accounts()
        code, _ = _put_pools(self.gw.base_url, {"fabric-s3": {
            "enabled": True, "strategy": "priority_failover",
            "allowed_locations": ["cloud"], "allow_cross_location": False,
            "max_attempts": 3, "deadline_ms": 60000,
            "candidates": [{"id": "c1", "priority": 1, "kind": "cloud",
                            "provider": PROVIDER,
                            "model_id": "synthetic-model"}]}})
        self.assertEqual(code, 200)
        req = urllib.request.Request(
            f"{self.gw.base_url}/pool/s3/v1/chat/completions",
            data=json.dumps({"model": "hardcoded", "messages": []}).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer gw-test-key"})
        with urllib.request.urlopen(req, timeout=15) as r:
            out = json.loads(r.read())
        self.assertEqual(out["choices"][0]["message"]["content"], "ok")
        self.assertEqual(self.stub.auths, [f"Bearer {ACCESS_A}"])


def _put_pools(base_url, pools):
    data = json.dumps({"expected_revision": 0, "pools": pools}).encode()
    req = urllib.request.Request(base_url + "/admin/pools", data=data,
                                 method="PUT")
    req.add_header("Content-Type", "application/json")
    req.add_header("Authorization", "Bearer gw-test-key")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


if __name__ == "__main__":
    unittest.main()
