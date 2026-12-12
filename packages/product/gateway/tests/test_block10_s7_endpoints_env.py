# 块10 O4 S7：oauth 端点组环境变量注入点（ATLASFABRIC_OAUTH_ENDPOINTS）——
# 安装包形态（product-e2e 步 35）的 fixture 化对应物（A09 离线约束：真实
# 授权流不进 CI、不进公开仓；e2e 经本注入点指向本地合成 OAuth 桩）。
# 纪律：不设 = 常量原样（生产零影响）；非法配置 fail-closed（绝不静默回退
# 真端点外连）；显式参数注入仍优先于环境变量（单测既有 fixture 面）。
# 全部合成 token/合成域名（.invalid / 127.0.0.1 桩），无真实凭据。
import json
import os
import time
import unittest
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import oauth, quota
from tests.test_block10_s2_oauth_flow import FakeOAuthServer

ENV = "ATLASFABRIC_OAUTH_ENDPOINTS"


def _env_of(fake: FakeOAuthServer) -> str:
    eps = fake.endpoints()
    eps.pop("authorize", None)  # 环境面按需覆盖子集（缺省键保留常量值）
    return json.dumps(eps)


class OAuthEndpointsEnvTest(unittest.TestCase):
    """端点组环境变量注入：合并点 = oauth.endpoints_with 单点（device 流/
    刷新 refresher/revoke/窗口查询全经此），参数注入 > 环境变量 > 常量。"""

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.fake = FakeOAuthServer().start()

    def tearDown(self):
        self.fake.stop()
        self._tmp.cleanup()

    def test_env_unset_defaults_intact(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(oauth.endpoints_with(None),
                             oauth.CODEX_OAUTH_ENDPOINTS)

    def test_env_override_drives_device_flow_and_refresh(self):
        # device 流（无参数注入——全走环境变量）→ 审批 → 轮询完成落档
        with mock.patch.dict(os.environ, {ENV: _env_of(self.fake)}):
            flow = oauth.start_device_flow(self.root)
            self.assertEqual(flow["status"], "pending")
            self.assertTrue(flow["verification_uri"].startswith(self.fake.base),
                            flow["verification_uri"])
            self.fake.approve()
            state = oauth.poll_device_flow(self.root, flow["flow_id"])
            self.assertEqual(state["status"], "done")
            # 刷新路径同面：临近过期账号经缺省 refresher（无参数）轮转
            #（refresh_token 用 device 流刚签发的合成代——桩校验有效集）
            oauth.save_account(self.root, "acct-env", provider="codex",
                               access_token="synthetic-access-1",
                               refresh_token="synthetic-refresh-1",
                               expires_at=int(time.time()) + 1)
            rec = oauth.refresh_if_needed(
                self.root, "acct-env",
                refresher=oauth.codex_refresh_refresher())
            self.assertEqual(rec["access_token"], "synthetic-access-2")
            self.assertEqual(rec["refresh_token"], "synthetic-refresh-2")
        self.assertEqual(self.fake.refresh_calls, ["synthetic-refresh-1"])

    def test_env_override_drives_codex_window_query(self):
        # S4 窗口查询路径（QuotaStore._build 同形调用——endpoints=None 全走环境）
        oauth.save_account(self.root, "acct-win", provider="codex",
                           access_token="synthetic-access-1",
                           refresh_token="synthetic-refresh-1",
                           expires_at=int(time.time()) + 1)
        self.fake.valid_refresh.add("synthetic-refresh-1")  # 预置有效代
        with mock.patch.dict(os.environ, {ENV: _env_of(self.fake)}):
            window = quota.fetch_codex_window(self.root, "acct-win")
        self.assertIsNotNone(window)
        self.assertEqual(window["five_hour"]["used_percent"], 20.0)
        self.assertEqual(self.fake.refresh_calls, ["synthetic-refresh-1"])
        self.assertEqual(len(self.fake.window_auths), 1)

    def test_env_malformed_json_fail_closed(self):
        with mock.patch.dict(os.environ, {ENV: "{not-json"}):
            with self.assertRaises(oauth.OAuthError) as cm:
                oauth.start_device_flow(self.root)
            self.assertIn(ENV, str(cm.exception))

    def test_env_non_object_fail_closed(self):
        with mock.patch.dict(os.environ, {ENV: '["token"]'}):
            with self.assertRaises(oauth.OAuthError):
                oauth.start_device_flow(self.root)

    def test_env_unknown_key_fail_closed(self):
        with mock.patch.dict(os.environ,
                             {ENV: json.dumps({"nope": "http://x.invalid"})}):
            with self.assertRaises(oauth.OAuthError):
                oauth.start_device_flow(self.root)

    def test_env_non_string_value_fail_closed(self):
        with mock.patch.dict(os.environ, {ENV: json.dumps({"token": 7})}):
            with self.assertRaises(oauth.OAuthError):
                oauth.start_device_flow(self.root)

    def test_explicit_param_overrides_env(self):
        other = FakeOAuthServer().start()
        try:
            with mock.patch.dict(os.environ, {ENV: _env_of(self.fake)}):
                flow = oauth.start_device_flow(self.root,
                                               endpoints=other.endpoints())
                self.assertTrue(flow["verification_uri"].startswith(other.base))
        finally:
            other.stop()


class EndpointSourceGuardTest(unittest.TestCase):
    """S6c-1：凭据端点来源收紧（endpoints_with 单点出口每次生效前校验）——
    端点须 HTTPS 且属受信 provider 域白名单，或字面环回 HTTP（fixture 隔离
    形态：ATLASFABRIC_OAUTH_ENDPOINTS 注入面 / 单测参数注入）。
    fail-closed：注入非 HTTPS 非环回端点 → 请求前拒绝，不发凭据。"""

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.fake = FakeOAuthServer().start()

    def tearDown(self):
        self.fake.stop()
        self._tmp.cleanup()

    def test_default_table_passes_whitelist(self):
        # 注入未设：缺省端点表全过白名单（合成受信域——真实官方域实现期核对）
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(oauth.endpoints_with(None),
                             oauth.CODEX_OAUTH_ENDPOINTS)

    def test_injected_non_https_non_loopback_rejected_before_request(self):
        # fail-closed：端点请求前拒绝（零凭据出站——device 端点零命中）
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(oauth.OAuthError):
                oauth.start_device_flow(
                    self.root, endpoints={"device_code":
                                          "http://evil.invalid/oauth/device"})
        self.assertEqual(self.fake.device_seq, 0)  # 零出站

    def test_injected_https_untrusted_host_rejected(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(oauth.OAuthError):
                oauth.endpoints_with({"token": "https://evil.invalid/token"})

    def test_loopback_http_fixture_form_allowed(self):
        # 明文 HTTP 仅字面环回（fixture 隔离形态）
        with mock.patch.dict(os.environ, {}, clear=True):
            for host in ("127.0.0.1:9", "localhost:9", "[::1]:9"):
                ep = oauth.endpoints_with(
                    {"token": f"http://{host}/oauth/token"})
                self.assertTrue(ep["token"].startswith("http://"))

    def test_error_message_no_config_echo(self):
        # S6c-2：错误固定文案——不回显 key/value/注入配置文本
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(oauth.OAuthError) as cm:
                oauth.endpoints_with({"token": "https://evil.invalid/token"})
        msg = str(cm.exception)
        self.assertNotIn("evil.invalid", msg)   # 不回显注入值
        self.assertNotIn("token", msg)          # 不回显 key
        self.assertIn("oauth 端点配置非法", msg)

    def test_env_unknown_key_error_no_key_echo(self):
        with mock.patch.dict(os.environ, {ENV: json.dumps({"nope": "x"})}):
            with self.assertRaises(oauth.OAuthError) as cm:
                oauth.start_device_flow(self.root)
        msg = str(cm.exception)
        self.assertNotIn("nope", msg)  # 不回显 key
        self.assertIn("oauth 端点配置非法", msg)


if __name__ == "__main__":
    unittest.main()
