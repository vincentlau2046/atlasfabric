"""Phase 6 N1 (0.1.75) 企业代理配置校验、纯出口决策与未支持策略外发保护 TDD 测试套（T-27 / AC-27a–i）。"""
from __future__ import annotations

import http.server
import json
import os
import socket
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from tests._harness import GatewayFixture, put_upstreams_http

_VALID_PEM_STUB = (
    "-----BEGIN CERTIFICATE-----\n"
    "MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAtestcertpayload\n"
    "-----END CERTIFICATE-----\n"
)


def _http_call(url: str, method: str = "GET", body: dict | None = None,
               headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw.decode("utf-8", errors="replace")}


class _DenyNetwork:
    """保证纯决策过程绝不触发任何 socket / DNS 调用。"""

    def __enter__(self):
        self._p1 = mock.patch("socket.getaddrinfo", side_effect=AssertionError("DNS forbidden in egress_policy"))
        self._p2 = mock.patch("socket.create_connection", side_effect=AssertionError("Network forbidden in egress_policy"))
        self._p1.start()
        self._p2.start()
        return self

    def __exit__(self, *exc):
        self._p2.stop()
        self._p1.stop()


class EgressPolicyN1UnitTest(unittest.TestCase):
    """AC-27a–h 逐行真值表（全过程禁用 socket/DNS 确保纯决策）。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        self.root.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _write_net(self, obj: dict | str):
        p = self.root / "network.json"
        if isinstance(obj, str):
            p.write_text(obj, encoding="utf-8")
        else:
            p.write_text(json.dumps(obj), encoding="utf-8")

    def test_ac27a_missing_config_with_https_proxy_env_stays_direct_default(self):
        from atlasfabric_gateway import egress_policy, network_config
        with _DenyNetwork():
            snap = network_config.load_network_config(self.root)
            env = egress_policy.capture_env_snapshot({"HTTPS_PROXY": "http://proxy-p.example.test:8080"})
            dec = egress_policy.decide_egress(snap, env, target_url="https://api.example.test/v1/chat/completions")
        self.assertEqual(dec.route, "direct")
        self.assertEqual(dec.mode_source, "default")
        self.assertIsNone(dec.proxy_uri)
        self.assertEqual(dec.revision, 0)

    def test_ac27b_precedence_cli_over_product_env_over_file(self):
        from atlasfabric_gateway import egress_policy, network_config
        self._write_net({
            "schema_version": 1,
            "revision": 3,
            "proxy": {"mode": "manual", "https": "http://proxy-q.example.test:8080"},
            "providers": {},
        })
        with _DenyNetwork():
            snap = network_config.load_network_config(self.root)
            env_both = egress_policy.capture_env_snapshot({
                "ATLASFABRIC_PROXY_MODE": "environment",
                "HTTPS_PROXY": "http://proxy-p.example.test:8080",
            })
            # CLI direct wins
            d1 = egress_policy.decide_egress(
                snap, env_both, target_url="https://api.example.test/v1/models",
                cli_proxy_mode="direct")
            self.assertEqual(d1.route, "direct")
            self.assertEqual(d1.mode_source, "cli")

            # Remove CLI -> ATLASFABRIC_PROXY_MODE=environment -> proxy P
            d2 = egress_policy.decide_egress(
                snap, env_both, target_url="https://api.example.test/v1/models")
            self.assertEqual(d2.route, "proxy")
            self.assertEqual(d2.mode_source, "env")
            self.assertEqual(d2.proxy_uri, "http://proxy-p.example.test:8080")

            # Remove ATLASFABRIC_PROXY_MODE -> file manual -> proxy Q
            env_std_only = egress_policy.capture_env_snapshot({
                "HTTPS_PROXY": "http://proxy-p.example.test:8080",
            })
            d3 = egress_policy.decide_egress(
                snap, env_std_only, target_url="https://api.example.test/v1/models")
            self.assertEqual(d3.route, "proxy")
            self.assertEqual(d3.mode_source, "file")
            self.assertEqual(d3.proxy_uri, "http://proxy-q.example.test:8080")

    def test_ac27c_environment_protocol_var_then_all_proxy_else_blocked(self):
        from atlasfabric_gateway import egress_policy, network_config
        self._write_net({"schema_version": 1, "revision": 1, "proxy": {"mode": "environment"}, "providers": {}})
        with _DenyNetwork():
            snap = network_config.load_network_config(self.root)
            e1 = egress_policy.capture_env_snapshot({
                "HTTPS_PROXY": "http://proxy-p.example.test:8080",
                "ALL_PROXY": "http://proxy-q.example.test:8080",
            })
            d1 = egress_policy.decide_egress(snap, e1, target_url="https://api.example.test/v1/models")
            self.assertEqual(d1.route, "proxy")
            self.assertEqual(d1.proxy_uri, "http://proxy-p.example.test:8080")

            e2 = egress_policy.capture_env_snapshot({"ALL_PROXY": "http://proxy-q.example.test:8080"})
            d2 = egress_policy.decide_egress(snap, e2, target_url="https://api.example.test/v1/models")
            self.assertEqual(d2.route, "proxy")
            self.assertEqual(d2.proxy_uri, "http://proxy-q.example.test:8080")

            e3 = egress_policy.capture_env_snapshot({})
            d3 = egress_policy.decide_egress(snap, e3, target_url="https://api.example.test/v1/models")
            self.assertEqual(d3.route, "blocked")
            self.assertEqual(d3.reason, "proxy_missing")

            # Protocol-specific non-empty invalid var MUST block, NOT fall back to ALL_PROXY
            e4 = egress_policy.capture_env_snapshot({
                "HTTPS_PROXY": "http://user:pass@proxy-p.example.test:8080",
                "ALL_PROXY": "http://proxy-q.example.test:8080",
            })
            d4 = egress_policy.decide_egress(snap, e4, target_url="https://api.example.test/v1/models")
            self.assertEqual(d4.route, "blocked")
            self.assertEqual(d4.reason, "invalid_proxy_uri")

    def test_ac27d_provider_override_inherit_direct_environment(self):
        from atlasfabric_gateway import egress_policy, network_config
        self._write_net({
            "schema_version": 1,
            "revision": 2,
            "proxy": {"mode": "manual", "https": "http://proxy-q.example.test:8080"},
            "providers": {
                "prov-inh": {"proxy_mode": "inherit"},
                "prov-dir": {"proxy_mode": "direct"},
                "prov-env": {"proxy_mode": "environment"},
            },
        })
        with _DenyNetwork():
            snap = network_config.load_network_config(self.root)
            env = egress_policy.capture_env_snapshot({"HTTPS_PROXY": "http://proxy-p.example.test:8080"})
            d_inh = egress_policy.decide_egress(snap, env, target_url="https://api.example.test", provider_id="prov-inh")
            self.assertEqual(d_inh.route, "proxy")
            self.assertEqual(d_inh.proxy_uri, "http://proxy-q.example.test:8080")

            d_dir = egress_policy.decide_egress(snap, env, target_url="https://api.example.test", provider_id="prov-dir")
            self.assertEqual(d_dir.route, "direct")
            self.assertEqual(d_dir.mode_source, "provider_override")

            d_env = egress_policy.decide_egress(snap, env, target_url="https://api.example.test", provider_id="prov-env")
            self.assertEqual(d_env.route, "proxy")
            self.assertEqual(d_env.mode_source, "provider_override")
            self.assertEqual(d_env.proxy_uri, "http://proxy-p.example.test:8080")

    def test_ac27e_f_h_no_proxy_matching_loopback_and_wildcard_without_dns(self):
        from atlasfabric_gateway import egress_policy, network_config
        self._write_net({
            "schema_version": 1,
            "revision": 4,
            "proxy": {
                "mode": "manual",
                "http": "http://proxy-q.example.test:8080",
                "https": "http://proxy-q.example.test:8080",
                "no_proxy": [".internal.example.test", "10.20.0.0/16", "host.test:8443", "[2001:db8::1]:9443"],
            },
            "providers": {},
        })
        with _DenyNetwork():
            snap = network_config.load_network_config(self.root)
            env = egress_policy.capture_env_snapshot({})

            # AC-27e bypass hits
            for url in (
                "https://internal.example.test/v1",
                "https://INTERNAL.example.test./v1",
                "https://sub.internal.example.test/v1",
                "https://10.20.0.8/v1",
                "https://host.test:8443/v1",
                "https://[2001:db8::1]:9443/v1",
            ):
                d = egress_policy.decide_egress(snap, env, target_url=url)
                self.assertEqual(d.route, "direct", f"expected direct for {url}, got {d}")

            # AC-27e non-matching -> proxy
            for url in (
                "https://badinternal.example.test/v1",
                "https://10.21.0.8/v1",
                "https://host.test:443/v1",
                "https://host.test/v1",
                "https://[2001:db8::1]:443/v1",
            ):
                d = egress_policy.decide_egress(snap, env, target_url=url)
                self.assertEqual(d.route, "proxy", f"expected proxy for {url}, got {d}")

            # AC-27f loopback forced direct (even when not in no_proxy)
            for url in (
                "http://localhost:9200/healthz",
                "http://LOCALHOST.:8080/v1",
                "http://127.0.0.2:8080/v1",
                "http://[::1]:8080/v1",
                "http://[::ffff:127.0.0.1]:8080/v1",
            ):
                d = egress_policy.decide_egress(snap, env, target_url=url)
                self.assertEqual(d.route, "direct", f"expected loopback direct for {url}")
                self.assertEqual(d.mode_source, "loopback")

            # AC-27h standalone '*' bypass with visible warning
            self._write_net({
                "schema_version": 1,
                "revision": 5,
                "proxy": {"mode": "manual", "https": "http://proxy-q.example.test:8080", "no_proxy": ["*"]},
                "providers": {},
            })
            snap_star = network_config.load_network_config(self.root)
            d_star = egress_policy.decide_egress(snap_star, env, target_url="https://api.example.test./v1")
            self.assertEqual(d_star.route, "direct")
            self.assertEqual(d_star.bypass_reason, "no_proxy_wildcard")
            self.assertIn("no_proxy_wildcard_all", d_star.warnings)

    def test_ac27g_corrupt_config_env_conflict_invalid_uri_cidr_ca_and_cred_binding(self):
        from atlasfabric_gateway import egress_policy, network_config
        with _DenyNetwork():
            # Corrupt JSON -> external blocked, loopback still direct
            self._write_net("{not-valid-json")
            snap_bad = network_config.load_network_config(self.root)
            self.assertFalse(snap_bad.valid)
            env = egress_policy.capture_env_snapshot({})
            d_ext = egress_policy.decide_egress(snap_bad, env, target_url="https://api.example.test/v1")
            self.assertEqual(d_ext.route, "blocked")
            self.assertEqual(d_ext.reason, "config_invalid")
            d_lo = egress_policy.decide_egress(snap_bad, env, target_url="http://127.0.0.1:9200/healthz")
            self.assertEqual(d_lo.route, "direct")

            # Case-variant env conflict
            self._write_net({"schema_version": 1, "revision": 1, "proxy": {"mode": "environment"}, "providers": {}})
            snap_env = network_config.load_network_config(self.root)
            env_conflict = egress_policy.capture_env_snapshot({
                "HTTPS_PROXY": "http://p1.example.test:8080",
                "https_proxy": "http://p2.example.test:8080",
            })
            d_cf = egress_policy.decide_egress(snap_env, env_conflict, target_url="https://api.example.test/v1")
            self.assertEqual(d_cf.route, "blocked")
            self.assertEqual(d_cf.reason, "env_conflict")

            # Invalid CIDR / mixed wildcard in no_proxy
            for bad_np in ("10.20.0.0/99", "*.example.test"):
                self._write_net({
                    "schema_version": 1, "revision": 1,
                    "proxy": {"mode": "manual", "https": "http://p.example.test:8080", "no_proxy": [bad_np]},
                    "providers": {},
                })
                self.assertFalse(network_config.load_network_config(self.root).valid, bad_np)

            # Single credential_ref bound to two different endpoints rejected
            self._write_net({
                "schema_version": 1, "revision": 1,
                "proxy": {
                    "mode": "manual",
                    "http": "http://p1.example.test:8080",
                    "https": "http://p2.example.test:8080",
                    "credential_ref": "proxies/corp",
                },
                "providers": {},
            })
            self.assertFalse(network_config.load_network_config(self.root).valid)

            # CA bundle path traversal / missing PEM rejected; valid PEM accepted
            certs_dir = self.root / "certs"
            certs_dir.mkdir(exist_ok=True)
            (certs_dir / "corp.pem").write_text(_VALID_PEM_STUB, encoding="utf-8")
            self._write_net({
                "schema_version": 1, "revision": 1,
                "proxy": {"mode": "manual", "https": "http://p.example.test:8080", "ca_bundle": "../escape.pem"},
                "providers": {},
            })
            self.assertFalse(network_config.load_network_config(self.root).valid)
            self._write_net({
                "schema_version": 1, "revision": 1,
                "proxy": {"mode": "manual", "https": "http://p.example.test:8080", "ca_bundle": "corp.pem"},
                "providers": {},
            })
            snap_ca = network_config.load_network_config(self.root)
            self.assertTrue(snap_ca.valid)
            d_ca = egress_policy.decide_egress(snap_ca, env, target_url="https://api.example.test/v1", root=self.root)
            self.assertEqual(d_ca.route, "proxy")


class EgressPolicyN1GatewayGuardTest(unittest.TestCase):
    """AC-27i：N1 未支持版本提前写入代理或损坏策略时，受影响外发阻止（零直连零代理），管理与回环可用。"""

    def setUp(self):
        self.fx = GatewayFixture()
        self.base = self.fx.base_url
        _http_call(f"{self.base}/admin/keys", "PUT",
                   {"expected_revision": 0, "keys": [{"id": "k1", "key": "gw-n1-key"}]})
        self.auth = {"Authorization": "Bearer gw-n1-key"}

    def tearDown(self):
        self.fx.stop()
        self.fx.cleanup()

    def test_ac27i_unsupported_proxy_policy_blocks_external_zero_direct_zero_proxy_while_admin_ok(self):
        hits = {"direct": 0, "proxy": 0}

        class _Spy(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                hits["direct"] += 1
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        # Pre-write manual proxy policy targeting non-loopback upstream
        (self.fx.root / "network.json").write_text(json.dumps({
            "schema_version": 1,
            "revision": 1,
            "proxy": {"mode": "manual", "https": "http://proxy.example.test:8080"},
            "providers": {},
        }), encoding="utf-8")

        put_upstreams_http(self.base, {
            "ext1": {
                "base_url": "https://api.example.test",
                "api_key": "k-ext",
                "models": ["ext-model"],
            }
        })

        # 1) Missing proxy endpoint (blocked policy) MUST block external inference with zero outbound
        (self.fx.root / "network.json").write_text(json.dumps({
            "schema_version": 1,
            "revision": 1,
            "proxy": {"mode": "direct"},
            "providers": {"ext1": {"proxy_mode": "manual"}},
        }), encoding="utf-8")
        with mock.patch("atlasfabric_gateway.proxy.forward", side_effect=AssertionError("MUST NOT forward")):
            c_inf, b_inf = _http_call(
                f"{self.base}/v1/chat/completions", "POST",
                {"model": "ext-model", "messages": [{"role": "user", "content": "hi"}]},
                self.auth,
            )
        self.assertEqual(c_inf, 503, b_inf)
        self.assertEqual(b_inf.get("error"), "proxy_missing", b_inf)
        self.assertEqual(hits["direct"], 0)
        self.assertEqual(hits["proxy"], 0)

        # 2) Loopback admin & healthz remain 200 OK
        c_h, b_h = _http_call(f"{self.base}/healthz")
        self.assertEqual(c_h, 200, b_h)
        c_d, b_d = _http_call(f"{self.base}/admin/diagnostics")
        self.assertEqual(c_d, 200, b_d)

        # 3) Corrupt network.json also blocks external with 503 config_invalid while admin stays 200 OK
        (self.fx.root / "network.json").write_text("{corrupt", encoding="utf-8")
        with mock.patch("atlasfabric_gateway.proxy.forward", side_effect=AssertionError("MUST NOT forward")):
            c_bad, b_bad = _http_call(
                f"{self.base}/v1/chat/completions", "POST",
                {"model": "ext-model", "messages": [{"role": "user", "content": "hi"}]},
                self.auth,
            )
        self.assertEqual(c_bad, 503, b_bad)
        self.assertEqual(b_bad.get("error"), "config_invalid", b_bad)
        c_h2, _ = _http_call(f"{self.base}/healthz")
        self.assertEqual(c_h2, 200)

        # 4) Pool-path unsupported provider override blocked with zero network & zero model cooldown
        (self.fx.root / "network.json").write_text(json.dumps({
            "schema_version": 1,
            "revision": 2,
            "proxy": {"mode": "direct"},
            "providers": {"ext1": {"proxy_mode": "manual"}},
        }), encoding="utf-8")
        c_pput, b_pput = _http_call(f"{self.base}/admin/pools", "PUT", {
            "expected_revision": 0,
            "pools": {
                "fabric-n1-ext": {
                    "enabled": True,
                    "strategy": "priority_failover",
                    "max_attempts": 3,
                    "allowed_locations": ["cloud"],
                    "allow_cross_location": False,
                    "candidates": [{"id": "c-n1", "kind": "profile", "profile": "ext1", "model": "ext-model", "priority": 1}],
                }
            },
        })
        self.assertEqual(c_pput, 200, b_pput)
        with mock.patch("atlasfabric_gateway.proxy.forward", side_effect=AssertionError("MUST NOT forward")):
            c_pinf, b_pinf = _http_call(
                f"{self.base}/v1/chat/completions", "POST",
                {"model": "fabric-n1-ext", "messages": [{"role": "user", "content": "hi"}]},
                self.auth,
            )
        self.assertEqual(c_pinf, 503, b_pinf)

        # 5) N3 internal diagnostics summary reports n3_full_egress; CAS write works
        from atlasfabric_gateway import config as config_mod, egress_policy, network_config
        diag = egress_policy.network_diagnostics_summary(self.fx.root, self.fx.server.egress_env)
        self.assertEqual(diag["egress_stage"], "n3_full_egress")
        self.assertTrue(diag["provider_overrides_enabled"])
        self.assertTrue(diag["auxiliary_migrated"])
        new_rev = network_config.write_network_config(
            self.fx.root,
            {"proxy": {"mode": "direct"}, "providers": {}},
            expected_revision=2,
        )
        self.assertEqual(new_rev, 3)
        with self.assertRaises(config_mod.RevisionConflict):
            network_config.write_network_config(
                self.fx.root,
                {"proxy": {"mode": "direct"}, "providers": {}},
                expected_revision=2,
            )


if __name__ == "__main__":
    unittest.main()
