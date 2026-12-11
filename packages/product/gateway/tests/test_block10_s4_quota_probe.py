# 块10 O4 S4：第一层余量探针（ledger progress.md S4 + R-O4-3 探针纯数据
# 零 eval + 探针失败 = 该源无数据不误报 0）。
# 全部 fixture 用合成域名/合成字段路径，无真实 provider 组合/真实端点。
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from atlasfabric_gateway import cloud as cloud_mod
from atlasfabric_gateway import oauth, quota
from tests._harness import GatewayFixture
from tests.test_block10_s2_oauth_flow import FakeOAuthServer


class FieldPathGrammarTest(unittest.TestCase):
    """R-O4-3：点号路径文法白名单（零 eval）。"""

    def test_field_path_rejects_dunder_brackets_quotes(self):
        for bad in ("data.__class__", "__import__", "a.b.__dict__",
                    "data.items[0]", "data.'x'", 'data."x"', "data.x)",
                    "data.x(", "data..x", ".data", "data.", "", "a b",
                    "data;drop", "data/x"):
            with self.assertRaises(ValueError, msg=bad):
                quota.parse_field_path(bad)

    def test_field_path_accepts_dotted_and_numeric_index(self):
        for good in ("data.total", "usage", "usage.requests.0.remaining",
                     "quota.weekly.used_percent", "items.0"):
            self.assertTrue(quota.parse_field_path(good), good)

    def test_resolve_dotted_dict_drill_and_list_index(self):
        obj = {"data": {"total": 1000, "items": [{"used": 7}, {"used": 9}]}}
        self.assertEqual(quota.resolve_dotted(obj, "data.total"), 1000)
        self.assertEqual(
            quota.resolve_dotted(obj, "data.items.1.used"), 9)
        with self.assertRaises(KeyError):
            quota.resolve_dotted(obj, "data.missing.deep")

    def test_resolve_dotted_is_pure_dict_traversal_no_getattr(self):
        # 零 eval/零 getattr：标量段下钻必 KeyError（不触对象属性面）
        class Sinister(dict):
            pass
        obj = {"a": Sinister()}
        with self.assertRaises(KeyError):
            quota.resolve_dotted(obj, "a.__class__")


class ProbeSpecTest(unittest.TestCase):
    def test_parse_quota_probe_valid_schema_normalized(self):
        spec = quota.parse_quota_probe({
            "path": "/v1/quota",
            "fields": {"total": "data.total", "used": "data.used",
                       "remaining": "data.remaining",
                       "currency": "data.currency"},
            "headers": {"X-Synthetic-Scope": "account"}})
        self.assertEqual(spec["path"], "/v1/quota")
        self.assertEqual(spec["fields"]["total"], "data.total")
        self.assertEqual(spec["headers"], {"X-Synthetic-Scope": "account"})

    def test_parse_quota_probe_rejects_bad_shapes(self):
        for bad in (
                {"fields": {"total": "data.total"}},                # 缺 path
                {"path": "v1/quota", "fields": {"total": "a.b"}},   # path 不以 / 开头
                {"path": "/v1/quota", "fields": {}},                # 空 fields
                {"path": "/v1/quota", "fields": {"total": "a.__class__"}},
                {"path": "/v1/quota", "fields": {"volume": "a.b"}},  # 未知字段键
                {"path": "/v1/quota", "fields": {"total": "a.b"},
                 "headers": {"bad name": "x"}},                     # 头名空格
        ):
            with self.assertRaises(ValueError, msg=bad):
                quota.parse_quota_probe(bad)


class _ProbeStubHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code, body: bytes, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        owner = self.server.owner
        owner.hits += 1
        owner.last_auth = self.headers.get("Authorization") or ""
        mode = owner.mode
        if mode == "ok":
            self._send(200, json.dumps(owner.payload).encode())
        elif mode == "http500":
            self._send(500, b'{"error": "boom"}')
        elif mode == "notjson":
            self._send(200, b"<html>not json</html>", ctype="text/html")
        else:  # conn_fail
            self.close_connection = True


class _ProbeStub:
    def __init__(self, mode="ok", payload=None):
        self.mode = mode
        self.payload = payload or {}
        self.hits = 0
        self.last_auth = ""
        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), _ProbeStubHandler)
        self._srv.owner = self
        self._srv.daemon_threads = True
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()
        self.base_url = f"http://127.0.0.1:{self._srv.server_address[1]}"

    def stop(self):
        self._srv.shutdown()
        self._srv.server_close()


SPEC = {"path": "/v1/quota",
        "fields": {"total": "data.total", "used": "data.used",
                   "remaining": "data.remaining", "currency": "data.currency"}}
PAYLOAD = {"data": {"total": 1000, "used": 400, "remaining": 600,
                    "currency": "SYN"}}


class ProbeExecutionTest(unittest.TestCase):
    def setUp(self):
        self.stub = _ProbeStub(payload=PAYLOAD)

    def tearDown(self):
        self.stub.stop()

    def test_probe_maps_fields_and_carries_credential(self):
        out = quota.probe_provider_quota(
            SPEC, self.stub.base_url + "/v1", "synthetic-key-1")
        self.assertEqual(out, {"total": 1000, "used": 400, "remaining": 600,
                               "currency": "SYN"})
        self.assertEqual(self.stub.last_auth, "Bearer synthetic-key-1")
        self.assertTrue(self.stub.hits >= 1)

    def test_probe_missing_field_maps_to_none(self):
        self.stub.payload = {"data": {"total": 1000}}  # used/remaining/currency 缺
        out = quota.probe_provider_quota(
            SPEC, self.stub.base_url + "/v1", "synthetic-key-1")
        self.assertEqual(out, {"total": 1000, "used": None, "remaining": None,
                               "currency": None})

    def test_probe_failure_returns_none_not_zero(self):
        # 探针失败 → 该源无数据（None），不误报 0
        self.stub.mode = "http500"
        self.assertIsNone(quota.probe_provider_quota(
            SPEC, self.stub.base_url + "/v1", "k"))
        self.stub.mode = "notjson"
        self.assertIsNone(quota.probe_provider_quota(
            SPEC, self.stub.base_url + "/v1", "k"))
        self.stub.mode = "conn_fail"
        self.assertIsNone(quota.probe_provider_quota(
            SPEC, self.stub.base_url + "/v1", "k"))
        # 字段路径越界（响应缺路径段）→ 字段级无数据（映射值 None，非 0）
        self.stub.mode = "ok"
        self.stub.payload = {"other": 1}
        self.assertEqual(
            quota.probe_provider_quota(
                {"path": "/v1/quota", "fields": {"total": "data.nope"}},
                self.stub.base_url + "/v1", "k"),
            {"total": None})

    def test_probe_non_numeric_mapping_value_dropped(self):
        self.stub.payload = {"data": {"remaining": "many"}}
        out = quota.probe_provider_quota(
            {"path": "/v1/quota", "fields": {"remaining": "data.remaining"}},
            self.stub.base_url + "/v1", "k")
        self.assertIsNone(out["remaining"])  # 非数值不入量面

    def test_probe_rejects_metadata_target_ssrf_guard(self):
        # S6b-1：与 cloud.probe 管理面探针同守卫（复用其守卫实现）——
        # quota_probe 目标虽源自 cloud.json，出站守卫面对齐（拒绝 = 零出站
        # 尝试，以传输层 spy 判别；元数据地址在多数环境本就不可达，
        # 连接失败会掩盖守卫缺失）
        from unittest import mock
        calls: list[str] = []

        def spy_get(url, headers, *, timeout=10.0):
            calls.append(url)
            return 200, {"data": {"total": 1}}

        for bad in ("http://169.254.169.254/latest/meta-data",
                    "https://169.254.169.254:8443/v1/quota"):
            with mock.patch.object(quota, "_http_get_json", spy_get):
                self.assertIsNone(quota.probe_provider_quota(
                    SPEC, bad, "synthetic-key"))
        self.assertEqual(calls, [])  # 守卫拒绝：零出站尝试


class QuotaCacheTest(unittest.TestCase):
    def test_ttl_cache_expiry_and_force_refresh(self):
        t = {"now": 1000.0}
        cache = quota.QuotaCache(ttl_s=60.0, clock=lambda: t["now"])
        cache.set("k", {"v": 1})
        self.assertEqual(cache.get("k"), {"v": 1})
        t["now"] += 59.9
        self.assertEqual(cache.get("k"), {"v": 1})   # TTL 内命中
        t["now"] += 0.2
        self.assertIsNone(cache.get("k"))            # 过期失效（60s TTL）
        cache.set("k", {"v": 2})
        self.assertEqual(cache.get("k"), {"v": 2})
        cache.invalidate()
        self.assertIsNone(cache.get("k"))


class CodexWindowTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.fake = FakeOAuthServer().start()

    def tearDown(self):
        self.fake.stop()
        self._tmp.cleanup()

    def _save(self, account_id="acct-1", expires_in=3600):
        oauth.save_account(self.root, account_id, provider="codex",
                           access_token="synthetic-access-seeded",
                           refresh_token="synthetic-refresh-seeded",
                           expires_at=int(time.time()) + expires_in)
        self.fake.valid_refresh.add("synthetic-refresh-seeded")

    def test_codex_window_query_uses_bearer_access_token(self):
        self._save()
        out = quota.fetch_codex_window(self.root, "acct-1",
                                       endpoints=self.fake.endpoints())
        self.assertEqual(out["five_hour"]["used_percent"], 20.0)
        self.assertEqual(self.fake.window_auths,
                         ["Bearer synthetic-access-seeded"])

    def test_codex_window_failure_returns_none(self):
        self._save()
        self.fake.window_status = 500
        self.assertIsNone(quota.fetch_codex_window(
            self.root, "acct-1", endpoints=self.fake.endpoints()))
        # 账号不存在 → None（无数据，不炸）
        self.assertIsNone(quota.fetch_codex_window(
            self.root, "nope", endpoints=self.fake.endpoints()))


class QuotaViewHttpTest(unittest.TestCase):
    """管理面：GET /admin/quota（全 provider/账号余量视图）+ POST
    /admin/quota/refresh（强制刷）。"""

    def setUp(self):
        self.fake = FakeOAuthServer().start()
        self._orig_eps = dict(oauth.CODEX_OAUTH_ENDPOINTS)
        oauth.CODEX_OAUTH_ENDPOINTS.update(self.fake.endpoints())
        self.gw = GatewayFixture()
        # preset override 链：写 <root>/config/cloud_presets.json 增量声明
        # quota_probe（合成 preset，探针打本地 stub）
        self.probe_stub = _ProbeStub(payload=PAYLOAD)
        presets = {"synthetic-quota-prov": {
            "display_name": "Synthetic Quota Provider",
            "openai_base": self.probe_stub.base_url + "/v1",
            "env_var": "ATLASFABRIC_SYNTHETIC_QUOTA_PROV_KEY",
            "timeout": 600,
            "quota_probe": {"path": "/v1/quota",
                            "fields": {"total": "data.total",
                                       "used": "data.used",
                                       "remaining": "data.remaining",
                                       "currency": "data.currency"}}}}
        cfg_dir = self.gw.root / "config"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "cloud_presets.json").write_text(
            json.dumps({"presets": presets}), encoding="utf-8")
        cloud_mod.write_cloud(self.gw.root, {
            "providers": {"synthetic-quota-prov": {
                "enabled": True,
                "openai_base": self.probe_stub.base_url + "/v1",
                "enabled_models": ["synthetic-model"],
                "preset_id": "synthetic-quota-prov",
                "key_env_var": "ATLASFABRIC_SYNTHETIC_QUOTA_PROV_KEY"}},
            "retired_aliases": {}}, 0)

    def tearDown(self):
        self.probe_stub.stop()
        self.gw.stop()
        self.gw.cleanup()
        self.fake.stop()
        oauth.CODEX_OAUTH_ENDPOINTS.clear()
        oauth.CODEX_OAUTH_ENDPOINTS.update(self._orig_eps)

    def test_admin_quota_view_probe_and_codex_window(self):
        import time as _t
        oauth.save_account(self.gw.root, "acct-codex", provider="codex",
                           access_token="synthetic-access-seeded",
                           refresh_token="synthetic-refresh-seeded",
                           expires_at=int(_t.time()) + 3600)
        self.fake.valid_refresh.add("synthetic-refresh-seeded")
        code, out = _call(self.gw.base_url, "GET", "/admin/quota")
        self.assertEqual(code, 200)
        provs = out["providers"]
        # 第一层探针并位（preset quota_probe → 映射面）
        self.assertEqual(provs["synthetic-quota-prov"]["probe"],
                         {"total": 1000, "used": 400, "remaining": 600,
                          "currency": "SYN"})
        # Codex OAuth 账号原生 5h/周窗口并位
        accts = provs["codex"]["accounts"]
        self.assertEqual(len(accts), 1)
        self.assertEqual(accts[0]["account_id"], "acct-codex")
        self.assertEqual(accts[0]["window"]["five_hour"]["used_percent"], 20.0)
        # 无 token 明文出视图（R-O4-2）
        self.assertNotIn("synthetic-access-", json.dumps(out))
        self.assertNotIn("synthetic-refresh-", json.dumps(out))

    def test_admin_quota_probe_failure_is_null_not_zero(self):
        self.probe_stub.mode = "http500"
        code, out = _call(self.gw.base_url, "GET", "/admin/quota")
        self.assertEqual(code, 200)
        self.assertIsNone(out["providers"]["synthetic-quota-prov"]["probe"])

    def test_admin_quota_view_revives_expired_refreshable_account(self):
        """S7 实锚（e2e 步 35f）：过期但可刷新（has_refresh）账号的视图构建
        即复活路径——先单飞刷新（成功清 expired 落档）再取窗口；视图掩码态
        如实反映复活后状态，不回显构建前快照。热路径选号器零网络纪律不变
        （选号仍跳过 expired——复活由视图/刷新面完成）。"""
        oauth.save_account(self.gw.root, "acct-stale", provider="codex",
                           access_token="synthetic-access-stale",
                           refresh_token="synthetic-refresh-seeded",
                           expires_at=int(time.time()) - 10)  # 已过期
        self.fake.valid_refresh.add("synthetic-refresh-seeded")
        code, out = _call(self.gw.base_url, "GET", "/admin/quota")
        self.assertEqual(code, 200)
        accts = out["providers"]["codex"]["accounts"]
        self.assertEqual(len(accts), 1)
        self.assertEqual(accts[0]["account_id"], "acct-stale")
        self.assertFalse(accts[0]["expired"])
        self.assertEqual(accts[0]["window"]["five_hour"]["used_percent"], 20.0)
        # 复活落档：expired 标记清除 + 凭据已按桩严格轮转（下一代）
        rec = oauth.load_account(self.gw.root, "acct-stale")
        self.assertIsNotNone(rec)
        self.assertFalse(rec.get("expired"))
        self.assertEqual(rec["refresh_token"], "synthetic-refresh-1")

    def test_admin_quota_view_expired_unrefreshable_stays_expired(self):
        """终态拒绝（refresh 无效）账号：视图尝试刷新失败 → expired 维持、
        窗口 None（不误报）——与复活路径同一门，失败语义如实。"""
        oauth.save_account(self.gw.root, "acct-dead", provider="codex",
                           access_token="synthetic-access-dead",
                           refresh_token="synthetic-refresh-dead",
                           expires_at=int(time.time()) - 10)
        code, out = _call(self.gw.base_url, "GET", "/admin/quota")
        self.assertEqual(code, 200)
        accts = out["providers"]["codex"]["accounts"]
        self.assertEqual(len(accts), 1)
        self.assertTrue(accts[0]["expired"])
        self.assertIsNone(accts[0]["window"])

    def test_admin_quota_refresh_forces_reprobe(self):
        code, out = _call(self.gw.base_url, "GET", "/admin/quota")
        self.assertEqual(code, 200)
        hits_before = self.probe_stub.hits
        self.probe_stub.payload = {"data": {"total": 2000, "used": 100,
                                            "remaining": 1900,
                                            "currency": "SYN"}}
        # TTL 内的缓存视图不变（60s）
        code, out = _call(self.gw.base_url, "GET", "/admin/quota")
        self.assertEqual(out["providers"]["synthetic-quota-prov"]["probe"]
                         ["total"], 1000)
        # 强制刷 → 重新探针拿新值
        code, out = _call(self.gw.base_url, "POST", "/admin/quota/refresh")
        self.assertEqual(code, 200)
        self.assertEqual(out["providers"]["synthetic-quota-prov"]["probe"]
                         ["total"], 2000)
        self.assertGreater(self.probe_stub.hits, hits_before)


class QuotaHintsWiringTest(unittest.TestCase):
    """S3×S4 集成：QuotaStore.hints 把 Codex 窗口余量供进选号器 quota_hints
    （余量降序的生产行为）。"""

    def test_store_hints_feed_selector_prefers_lower_usage(self):
        import tempfile
        with tempfile.TemporaryDirectory() as bare:
            root = Path(bare)
            fake = FakeOAuthServer().start()
            try:
                now = int(time.time())
                for aid, access, used in (("acct-low", "synthetic-access-low", 10.0),
                                          ("acct-high", "synthetic-access-high", 90.0)):
                    oauth.save_account(root, aid, provider="codex",
                                       access_token=access,
                                       refresh_token=f"synthetic-refresh-{aid}",
                                       expires_at=now + 3600)
                    fake.window_by_access[access] = {
                        "five_hour": {"used_percent": used}}
                store = quota.QuotaStore(root, endpoints=fake.endpoints())
                store.view()  # 视图构建由管理面读取触发（hints 只读缓存——
                # 转发热路径不同步构建，见 QuotaStore.hints 注释）
                hints = store.hints("codex")
                self.assertEqual(hints,
                                 {"acct-low": 90.0, "acct-high": 10.0})
                picked = quota.select_account(root, "codex", quota_hints=hints)
                self.assertEqual(picked["account_id"], "acct-low")  # 余量高者
            finally:
                fake.stop()


def _call(base_url, method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base_url + path, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


if __name__ == "__main__":
    unittest.main()
