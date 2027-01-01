"""Phase 6 N4 (0.1.78 / T-30) 企业代理管理面、预览、连接测试、CAS 凭据轮换与零泄漏 TDD 测试套（AC-30a–d）。"""
from __future__ import annotations

import json
import os
import socket
import ssl
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from atlasfabric_gateway import config as config_mod
from atlasfabric_gateway import config_diff, egress_policy, network_config
from tests._harness import GatewayFixture, put_upstreams_http
from tests.test_proxy_egress_n2 import _CountingForwardAndConnectProxy, _OriginServer, _make_test_ca_and_server_cert


def _req(url, method="GET", body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        r.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        r.add_header(k, v)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(r, timeout=15) as resp:
            return resp.status, json.loads(resp.read()), dict(resp.headers.items())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw), dict(e.headers.items())
        except Exception:
            return e.code, {"raw": raw.decode("utf-8", "replace")}, dict(e.headers.items())


class NetworkAdminN4Test(unittest.TestCase):
    """AC-30a–d：双窗口 CAS 409、防自由 URL/越界/占位符凭据回写、凭据轮换原子性、
    零网络预览、连接阶段测试零模型生成、重启读回与 S1 导出零秘密泄漏。"""

    def test_ac30a_d_cas_conflict_cred_rotation_placeholder_reject_and_zero_leak_export(self):
        secret_marker = "SYNTHETIC-PROXY-SECRET-998877"
        secret_marker_2 = "SYNTHETIC-PROXY-ROTATED-554433"
        fx = GatewayFixture()
        try:
            put_upstreams_http(fx.base_url, {
                "ext_p": {"base_url": "https://api.example.test:8443", "api_key": "k-ext", "models": ["m1"]},
            })

            # 1) 初始 GET /admin/network：no-store、revision=0、direct、无凭据
            c0, b0, h0 = _req(f"{fx.base_url}/admin/network")
            self.assertEqual(c0, 200)
            self.assertEqual(h0.get("Cache-Control"), "no-store")
            self.assertEqual(b0["revision"], 0)
            self.assertEqual(b0["saved"]["mode"], "direct")
            self.assertFalse(b0["saved"]["credential_set"])

            # 2) 非回环 Origin CSRF 写请求必须被 _guard_local 拒绝（403）
            c_csrf, _, _ = _req(
                f"{fx.base_url}/admin/network", "PUT",
                {"expected_revision": 0, "proxy": {"mode": "direct"}, "providers": {}, "credential_action": "keep"},
                headers={"Origin": "https://evil.example.test"},
            )
            self.assertEqual(c_csrf, 403)

            # 3) 占位符凭据回写必须 400 拒绝，且不改配置
            c_ph, b_ph, _ = _req(f"{fx.base_url}/admin/network", "PUT", {
                "expected_revision": 0,
                "proxy": {"mode": "manual", "http": "http://proxy.example.test:8080", "https": "http://proxy.example.test:8080"},
                "providers": {},
                "credential_action": "replace",
                "credential_username": "alice",
                "credential_password": "********",
            })
            self.assertEqual(c_ph, 400, b_ph)
            self.assertEqual(b_ph["error"], "placeholder_secret_rejected")

            # 4) 独立 * 绕行缺 confirm_wildcard_bypass 必须 400 拒绝
            c_wc, b_wc, _ = _req(f"{fx.base_url}/admin/network", "PUT", {
                "expected_revision": 0,
                "proxy": {"mode": "manual", "http": "http://proxy.example.test:8080", "no_proxy": ["*"]},
                "providers": {},
                "credential_action": "keep",
            })
            self.assertEqual(c_wc, 400, b_wc)
            self.assertEqual(b_wc["error"], "wildcard_bypass_confirmation_required")

            # 5) 路径穿越/无效 CA 上传必须 400 拒绝，旧代仍为 rev 0
            c_ca_bad, b_ca_bad, _ = _req(f"{fx.base_url}/admin/network", "PUT", {
                "expected_revision": 0,
                "proxy": {"mode": "manual", "https": "http://proxy.example.test:8080"},
                "providers": {},
                "credential_action": "keep",
                "ca_upload": {"filename": "../escape.pem", "pem": "-----BEGIN CERTIFICATE-----\nAAA\n-----END CERTIFICATE-----"},
            })
            self.assertEqual(c_ca_bad, 400, b_ca_bad)

            # 6) 窗口一保存成功（rev 0 -> 1）带初始凭据；窗口二拿旧 rev 0 提交必须 409 零写
            c1, b1, _ = _req(f"{fx.base_url}/admin/network", "PUT", {
                "expected_revision": 0,
                "proxy": {
                    "mode": "manual",
                    "http": "http://proxy.example.test:8080",
                    "https": "http://proxy.example.test:8080",
                },
                "providers": {"ext_p": {"proxy_mode": "inherit"}},
                "credential_action": "replace",
                "credential_username": "alice",
                "credential_password": secret_marker,
            })
            self.assertEqual(c1, 200, b1)
            self.assertEqual(b1["revision"], 1)
            self.assertTrue(b1["saved"]["credential_set"])
            cred_id_1 = b1["saved"]["credential_id"]
            self.assertIsNotNone(cred_id_1)
            # 响应绝不含明文凭据
            self.assertNotIn(secret_marker, json.dumps(b1))

            # 窗口二旧 revision=0 并发提交 → 409，凭据未被篡改
            c_conf, b_conf, _ = _req(f"{fx.base_url}/admin/network", "PUT", {
                "expected_revision": 0,
                "proxy": {"mode": "direct"},
                "providers": {},
                "credential_action": "clear",
            })
            self.assertEqual(c_conf, 409, b_conf)
            self.assertEqual(b_conf["current_revision"], 1)

            # 7) 凭据轮换 + 非法多端点冲突失败时必须回收暂存新凭据、保留旧代凭据（AC-30d）
            c_bad_rot, b_bad_rot, _ = _req(f"{fx.base_url}/admin/network", "PUT", {
                "expected_revision": 1,
                "proxy": {
                    "mode": "manual",
                    "http": "http://p1.example.test:8080",
                    "https": "http://p2.example.test:8080",
                },
                "providers": {},
                "credential_action": "replace",
                "credential_username": "bob",
                "credential_password": secret_marker_2,
            })
            self.assertEqual(c_bad_rot, 400, b_bad_rot)
            # 校验旧代凭据仍完整且无孤儿暂存文件残留
            proxy_secret_files = list((fx.root / "secrets" / "proxies").glob("*"))
            self.assertEqual(len(proxy_secret_files), 1)
            self.assertIn(secret_marker, proxy_secret_files[0].read_text(encoding="utf-8"))

            # 8) 合法凭据轮换（rev 1 -> 2）成功，旧槽清理，仅留新槽
            c2, b2, _ = _req(f"{fx.base_url}/admin/network", "PUT", {
                "expected_revision": 1,
                "proxy": {
                    "mode": "manual",
                    "http": "http://proxy.example.test:8080",
                    "https": "http://proxy.example.test:8080",
                },
                "providers": {"ext_p": {"proxy_mode": "inherit"}},
                "credential_action": "replace",
                "credential_username": "bob",
                "credential_password": secret_marker_2,
            })
            self.assertEqual(c2, 200, b2)
            self.assertEqual(b2["revision"], 2)
            self.assertNotEqual(b2["saved"]["credential_id"], cred_id_1)
            self.assertNotIn(secret_marker_2, json.dumps(b2))
            proxy_secret_files_2 = list((fx.root / "secrets" / "proxies").glob("*"))
            self.assertEqual(len(proxy_secret_files_2), 1)

            # 9) AC-30c S1 脱敏导出 + /admin/diagnostics + /admin/network 全面零秘密命中
            exp = config_diff.redacted_export(fx.root)
            c_diag, b_diag, _ = _req(f"{fx.base_url}/admin/diagnostics")
            self.assertEqual(c_diag, 200)
            c_exp, b_exp, _ = _req(f"{fx.base_url}/admin/config/export")
            self.assertEqual(c_exp, 200)
            for blob in (json.dumps(exp), json.dumps(b_diag), json.dumps(b_exp), json.dumps(b2)):
                self.assertNotIn(secret_marker, blob)
                self.assertNotIn(secret_marker_2, blob)
            self.assertEqual(b_exp["network"]["mode"], "manual")
            self.assertTrue(b_exp["network"]["credential_set"])
        finally:
            fx.stop()
            fx.cleanup()

    def test_ac30b_preview_zero_network_and_test_connect_only_zero_model_generation(self):
        """AC-30b：preview 零网络零状态写拒绝自由 URL；test 仅连代理/CONNECT+TLS、
        拒绝过期 revision 与未确认、模型推理计数严格为 0；终端环境修改不影响运行实例快照。"""
        with tempfile.TemporaryDirectory() as td_s:
            td = Path(td_s)
            ca_crt, srv_crt, srv_key = _make_test_ca_and_server_cert(td, "api.example.test")
            srv_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            srv_ssl.load_cert_chain(certfile=str(srv_crt), keyfile=str(srv_key))

            with _OriginServer(ssl_context=srv_ssl) as https_origin, \
                    _OriginServer() as http_origin, \
                    _CountingForwardAndConnectProxy(
                        expected_basic_auth=("u1", "p1-sec"),
                        connect_map={
                            ("api.example.test", 8443): ("127.0.0.1", https_origin.port),
                            ("plain.example.test", 8080): ("127.0.0.1", http_origin.port),
                        },
                    ) as pxy:
                env_snap = egress_policy.capture_env_snapshot({"ATLASFABRIC_PROXY_MODE": "manual"})
                fx = GatewayFixture(env_snapshot=env_snap)
                try:
                    put_upstreams_http(fx.base_url, {
                        "tls_prov": {"base_url": "https://api.example.test:8443", "api_key": "k1", "models": ["m1"]},
                        "http_prov": {"base_url": "http://plain.example.test:8080", "api_key": "k2", "models": ["m2"]},
                    })

                    # 保存 manual 代理 + 上传 RFC 5280 测试 CA + Basic 凭据
                    c_save, b_save, _ = _req(f"{fx.base_url}/admin/network", "PUT", {
                        "expected_revision": 0,
                        "proxy": {
                            "mode": "manual",
                            "http": f"http://127.0.0.1:{pxy.port}",
                            "https": f"http://127.0.0.1:{pxy.port}",
                        },
                        "providers": {},
                        "credential_action": "replace",
                        "credential_username": "u1",
                        "credential_password": "p1-sec",
                        "ca_upload": {"filename": "corp-test.pem", "pem": ca_crt.read_text(encoding="utf-8")},
                    })
                    self.assertEqual(c_save, 200, b_save)
                    self.assertEqual(b_save["revision"], 1)
                    self.assertEqual(b_save["saved"]["ca_bundle"], "corp-test.pem")

                    # 1) preview 拒绝自由 URL；合法 provider_id 零网络返回准确决策
                    c_free, b_free, _ = _req(f"{fx.base_url}/admin/network/preview", "POST", {
                        "url": "https://arbitrary.example.test",
                    })
                    self.assertEqual(c_free, 400)
                    self.assertEqual(b_free["error"], "free_url_not_allowed")

                    # 确认 handle_preview_network 纯本地零套接字调用
                    from atlasfabric_gateway import network_handlers
                    with mock.patch("socket.create_connection", side_effect=AssertionError("preview MUST NOT open sockets")):
                        st_pv_direct, _ = network_handlers.handle_preview_network(
                            fx.root, fx.server.egress_env, {"provider_id": "tls_prov"},
                        )
                    self.assertEqual(st_pv_direct, 200)
                    c_pv, b_pv, _ = _req(f"{fx.base_url}/admin/network/preview", "POST", {
                        "provider_id": "tls_prov",
                    })
                    self.assertEqual(c_pv, 200, b_pv)
                    self.assertEqual(b_pv["route"], "proxy")
                    self.assertEqual(b_pv["revision"], 1)
                    self.assertFalse(b_pv["side_effects"])
                    self.assertEqual(pxy.connect_hits, 0)
                    self.assertEqual(https_origin.hits, 0)

                    # 2) test 拒绝未确认、拒绝自由 URL、拒绝过期 revision (409)
                    c_nc, _, _ = _req(f"{fx.base_url}/admin/network/test", "POST", {
                        "provider_id": "tls_prov", "expected_revision": 1, "confirmed": False,
                    })
                    self.assertEqual(c_nc, 400)
                    c_stale, _, _ = _req(f"{fx.base_url}/admin/network/test", "POST", {
                        "provider_id": "tls_prov", "expected_revision": 0, "confirmed": True,
                    })
                    self.assertEqual(c_stale, 409)

                    # 3) HTTPS 目标连接测试：通过代理 CONNECT + 自定义 CA 目标 TLS 握手成功，模型收包严格为 0
                    c_t1, b_t1, _ = _req(f"{fx.base_url}/admin/network/test", "POST", {
                        "provider_id": "tls_prov", "expected_revision": 1, "confirmed": True,
                    })
                    self.assertEqual(c_t1, 200, b_t1)
                    self.assertTrue(b_t1["ok"], b_t1)
                    self.assertEqual(b_t1["stage"], "target_tls")
                    self.assertEqual(b_t1["stages"]["target_dns"], "delegated")
                    self.assertFalse(b_t1["model_generation_called"])
                    self.assertEqual(pxy.connect_hits, 1)
                    self.assertEqual(https_origin.hits, 0)  # 零模型生成请求

                    # 4) HTTP 正向代理目标连接测试：仅测代理 TCP 可达，明确标 proxy_reachable_only + model_reachability=skipped
                    c_t2, b_t2, _ = _req(f"{fx.base_url}/admin/network/test", "POST", {
                        "provider_id": "http_prov", "expected_revision": 1, "confirmed": True,
                    })
                    self.assertEqual(c_t2, 200, b_t2)
                    self.assertTrue(b_t2["ok"], b_t2)
                    self.assertEqual(b_t2["reason"], "proxy_reachable_only")
                    self.assertEqual(b_t2["stages"]["model_reachability"], "skipped")
                    self.assertEqual(http_origin.hits, 0)

                    # 5) 进程启动后外部篡改 os.environ 不影响已捕获的运行实例快照（重启后才读取新值）
                    old_env = os.environ.get("ATLASFABRIC_PROXY_MODE")
                    os.environ["ATLASFABRIC_PROXY_MODE"] = "direct"
                    try:
                        c_snap, b_snap, _ = _req(f"{fx.base_url}/admin/network")
                        self.assertEqual(c_snap, 200)
                        self.assertEqual(b_snap["runtime"]["env_snapshot"]["proxy_mode"], "manual")
                    finally:
                        if old_env is None:
                            os.environ.pop("ATLASFABRIC_PROXY_MODE", None)
                        else:
                            os.environ["ATLASFABRIC_PROXY_MODE"] = old_env
                finally:
                    fx.stop()
                    fx.cleanup()


if __name__ == "__main__":
    unittest.main()
