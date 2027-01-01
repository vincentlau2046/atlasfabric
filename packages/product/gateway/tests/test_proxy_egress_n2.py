"""Phase 6 N2 (0.1.76) HTTP/HTTPS CONNECT 代理传输工厂、租约池注册表、认证/CA 隔离与跨线程看门狗 TDD 测试套（T-28 / AC-28a–f）。"""
from __future__ import annotations

import base64
import http.server
import json
import os
import select
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import httpcore
import httpx

from atlasfabric_gateway import config as config_mod
from atlasfabric_gateway import egress_policy, network_config, proxy


class _CountingForwardAndConnectProxy:
    """真实回环 HTTP 正向 + HTTPS CONNECT 隧道代理桩（记录认证布尔匹配、头隔离与命中数，零落明文凭据）。"""

    def __init__(self, *, expected_basic_auth: tuple[str, str] | None = None,
                 connect_map: dict[tuple[str, int], tuple[str, int]] | None = None,
                 connect_delay_s: float = 0.0,
                 reject_connect_status: int | None = None):
        self.expected_basic = (
            "Basic " + base64.b64encode(f"{expected_basic_auth[0]}:{expected_basic_auth[1]}".encode()).decode()
            if expected_basic_auth else None
        )
        self.connect_map = dict(connect_map or {})
        self.connect_delay_s = connect_delay_s
        self.reject_connect_status = reject_connect_status
        self.forward_hits = 0
        self.connect_hits = 0
        self.auth_matched_all = True
        self.connect_saw_model_auth = False
        self.last_target_url: str | None = None

        outer = self
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(32)
        self._stop = threading.Event()
        self._th = threading.Thread(target=self._accept_loop, daemon=True)

    def __enter__(self):
        self._th.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass

    def _accept_loop(self):
        self._sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _read_http_head(self, conn: socket.socket) -> tuple[bytes, bytes]:
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = conn.recv(4096)
            if not chunk:
                break
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        return head, rest

    def _handle(self, conn: socket.socket):
        try:
            head, rest = self._read_http_head(conn)
            if not head:
                return
            lines = head.decode("iso-8859-1").split("\r\n")
            req_line = lines[0]
            parts = req_line.split(" ")
            if len(parts) < 3:
                return
            method, target, proto = parts[0], parts[1], parts[2]
            hdrs: dict[str, str] = {}
            for ln in lines[1:]:
                if ":" in ln:
                    k, _, v = ln.partition(":")
                    hdrs[k.strip().lower()] = v.strip()

            if self.expected_basic is not None:
                got_auth = hdrs.get("proxy-authorization")
                if got_auth != self.expected_basic:
                    self.auth_matched_all = False
                    conn.sendall(
                        b"HTTP/1.1 407 Proxy Authentication Required\r\n"
                        b"Proxy-Authenticate: Basic realm=\"corp\"\r\n"
                        b"Content-Length: 0\r\nConnection: close\r\n\r\n"
                    )
                    return

            if method.upper() == "CONNECT":
                self.connect_hits += 1
                if "authorization" in hdrs:
                    self.connect_saw_model_auth = True
                if self.connect_delay_s > 0:
                    time.sleep(self.connect_delay_s)
                if self.reject_connect_status is not None:
                    code = self.reject_connect_status
                    conn.sendall(f"HTTP/1.1 {code} Denied\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())
                    return
                host, _, port_s = target.rpartition(":")
                dest = self.connect_map.get((host, int(port_s)), (host, int(port_s)))
                up = socket.create_connection(dest, timeout=5)
                conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                if rest:
                    up.sendall(rest)
                self._relay(conn, up)
                return

            # Plain HTTP forward proxy
            self.forward_hits += 1
            self.last_target_url = target
            from urllib.parse import urlsplit
            u = urlsplit(target)
            dest = self.connect_map.get((u.hostname or "", u.port or 80), (u.hostname or "", u.port or 80))
            cl = int(hdrs.get("content-length", "0"))
            body = rest
            while len(body) < cl:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                body += chunk
            # Strip proxy headers before forwarding to origin
            out_lines = [f"{method} {u.path or '/'}{('?' + u.query) if u.query else ''} {proto}"]
            for ln in lines[1:]:
                low = ln.split(":", 1)[0].strip().lower()
                if low in ("proxy-authorization", "proxy-connection"):
                    continue
                out_lines.append(ln)
            up = socket.create_connection(dest, timeout=5)
            try:
                up.sendall(("\r\n".join(out_lines) + "\r\n\r\n").encode("iso-8859-1") + body)
                while True:
                    data = up.recv(4096)
                    if not data:
                        break
                    conn.sendall(data)
            finally:
                up.close()
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    @staticmethod
    def _relay(a: socket.socket, b: socket.socket):
        try:
            sockets = [a, b]
            while True:
                r, _, _ = select.select(sockets, [], [], 5.0)
                if not r:
                    break
                for s in r:
                    other = b if s is a else a
                    data = s.recv(4096)
                    if not data:
                        return
                    other.sendall(data)
        except OSError:
            pass
        finally:
            for s in (a, b):
                try:
                    s.close()
                except OSError:
                    pass


class _OriginServer:
    """支持普通 JSON 与 SSE 的合成上游模型桩（可选 TLS）。"""

    def __init__(self, *, ssl_context: ssl.SSLContext | None = None,
                 sse_chunks: list[bytes] | None = None,
                 delay_s: float = 0.0,
                 redirect_to: str | None = None):
        self.hits = 0
        self.saw_proxy_auth = False
        self.saw_model_auth = False
        self.sse_chunks = sse_chunks
        self.delay_s = delay_s
        self.redirect_to = redirect_to
        outer = self

        class _H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                outer.hits += 1
                if self.headers.get("Proxy-Authorization") is not None:
                    outer.saw_proxy_auth = True
                if self.headers.get("Authorization") == "Bearer model-secret-key":
                    outer.saw_model_auth = True
                ln = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(ln)
                if outer.delay_s > 0:
                    time.sleep(outer.delay_s)
                if outer.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", outer.redirect_to)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if outer.sse_chunks is not None:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    for ch in outer.sse_chunks:
                        self.wfile.write(ch)
                        self.wfile.flush()
                    return
                body = json.dumps({"ok": True, "choices": [{"message": {"content": "via-origin"}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self._srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _H)
        if ssl_context is not None:
            self._srv.socket = ssl_context.wrap_socket(self._srv.socket, server_side=True)
        self.port = self._srv.server_address[1]
        self._th = threading.Thread(target=self._srv.serve_forever, daemon=True)

    def __enter__(self):
        self._th.start()
        return self

    def __exit__(self, *exc):
        self._srv.shutdown()
        self._srv.server_close()


def _make_test_ca_and_server_cert(td: Path, hostname: str = "api.example.test") -> tuple[Path, Path, Path]:
    """用本机 openssl 生成一次性 RFC 5280 测试 CA（含 critical CA/keyUsage，兼容 Python 3.13 VERIFY_X509_STRICT）与服务端证书。"""
    ca_key = td / "ca.key"
    ca_crt = td / "ca.pem"
    ca_cnf = td / "ca.cnf"
    srv_key = td / "srv.key"
    srv_csr = td / "srv.csr"
    srv_crt = td / "srv.pem"
    ext = td / "ext.cnf"
    ca_cnf.write_text(
        "[req]\n"
        "distinguished_name=dn\n"
        "x509_extensions=v3_ca\n"
        "prompt=no\n"
        "[dn]\n"
        "CN=AtlasTestCA\n"
        "[v3_ca]\n"
        "basicConstraints=critical,CA:TRUE\n"
        "keyUsage=critical,keyCertSign,cRLSign\n"
        "subjectKeyIdentifier=hash\n",
        encoding="utf-8",
    )
    ext.write_text(
        "basicConstraints=CA:FALSE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n"
        f"subjectAltName=DNS:{hostname}\n",
        encoding="utf-8",
    )
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
         "-keyout", str(ca_key), "-out", str(ca_crt), "-days", "1",
         "-config", str(ca_cnf)],
        check=True, capture_output=True,
    )
    subprocess.run(
        ["openssl", "req", "-newkey", "rsa:2048", "-nodes",
         "-keyout", str(srv_key), "-out", str(srv_csr),
         "-subj", f"/CN={hostname}"],
        check=True, capture_output=True,
    )
    subprocess.run(
        ["openssl", "x509", "-req", "-in", str(srv_csr), "-CA", str(ca_crt),
         "-CAkey", str(ca_key), "-CAcreateserial", "-out", str(srv_crt),
         "-days", "1", "-extfile", str(ext)],
        check=True, capture_output=True,
    )
    return ca_crt, srv_crt, srv_key


class ProxyEgressN2Test(unittest.TestCase):
    """AC-28a–f：HTTP 正向 + HTTPS CONNECT + SSE + 认证/CA 隔离 + 预算/切代/并发/防误杀。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config_mod.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_ac28a_b_http_forward_https_connect_sse_auth_isolation_and_custom_ca(self):
        """AC-28a/b：HTTP 正向、HTTPS CONNECT、SSE、Basic 认证隔离、3xx 不跟随、自定义 CA。"""
        td = Path(self._tmp.name)
        ca_crt, srv_crt, srv_key = _make_test_ca_and_server_cert(td, "api.example.test")
        certs_dir = self.root / "certs"
        certs_dir.mkdir(exist_ok=True)
        (certs_dir / "corp.pem").write_text(ca_crt.read_text(encoding="utf-8"), encoding="utf-8")
        config_mod.write_secret(self.root, "proxies/corp", "alice:s3cret-pass")

        srv_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        srv_ssl.load_cert_chain(certfile=str(srv_crt), keyfile=str(srv_key))

        sse_data = [b"data: {\"id\":1}\n\n", b"data: [DONE]\n\n"]
        with _OriginServer() as http_origin, \
                _OriginServer(ssl_context=srv_ssl, sse_chunks=sse_data) as https_origin, \
                _OriginServer(redirect_to="http://127.0.0.1:9/evil") as redir_origin, \
                _CountingForwardAndConnectProxy(
                    expected_basic_auth=("alice", "s3cret-pass"),
                    connect_map={
                        ("api.example.test", 8080): ("127.0.0.1", http_origin.port),
                        ("api.example.test", 8443): ("127.0.0.1", https_origin.port),
                        ("redir.example.test", 8080): ("127.0.0.1", redir_origin.port),
                    },
                ) as pxy:
            # 写 manual 代理配置（带 credential_ref + ca_bundle）
            proxy_uri = f"http://127.0.0.1:{pxy.port}"
            (self.root / "network.json").write_text(json.dumps({
                "schema_version": 1,
                "revision": 1,
                "proxy": {
                    "mode": "manual",
                    "http": proxy_uri,
                    "https": proxy_uri,
                    "no_proxy": [],
                    "credential_ref": "proxies/corp",
                    "ca_bundle": "corp.pem",
                },
                "providers": {},
            }), encoding="utf-8")

            reg = proxy.EgressClientRegistry(self.root, max_connections=8)
            try:
                cfg = network_config.load_network_config(self.root)
                env = egress_policy.capture_env_snapshot({})

                # 1) HTTP 正向代理 + 注入伪造 Proxy-Authorization（必须剥离并仅送配置凭据）
                dec_http = egress_policy.decide_egress(
                    cfg, env, target_url="http://api.example.test:8080/v1/chat/completions", root=self.root)
                self.assertEqual(dec_http.route, "proxy")
                resp = proxy.forward_with_egress(
                    "http://api.example.test:8080", "/v1/chat/completions",
                    b'{"model":"m"}',
                    {"Authorization": "Bearer model-secret-key",
                     "Proxy-Authorization": "Basic ZmFrZTpmYWtl"},
                    decision=dec_http, registry=reg,
                )
                self.assertEqual(resp.status, 200)
                body = b"".join(resp.iter_chunks())
                self.assertIn(b"via-origin", body)
                self.assertEqual(pxy.forward_hits, 1)
                self.assertEqual(http_origin.hits, 1)
                self.assertTrue(pxy.auth_matched_all)
                self.assertFalse(http_origin.saw_proxy_auth)
                self.assertTrue(http_origin.saw_model_auth)

                # 2) HTTPS CONNECT + SSE + 企业 CA 验证通过 + CONNECT 不含模型密钥
                dec_https = egress_policy.decide_egress(
                    cfg, env, target_url="https://api.example.test:8443/v1/chat/completions", root=self.root)
                resp2 = proxy.forward_with_egress(
                    "https://api.example.test:8443", "/v1/chat/completions",
                    b'{"model":"m","stream":true}',
                    {"Authorization": "Bearer model-secret-key",
                     "Proxy-Authorization": "Basic ZmFrZTpmYWtl"},
                    decision=dec_https, registry=reg,
                )
                self.assertEqual(resp2.status, 200)
                chunks = list(resp2.iter_chunks())
                self.assertEqual(b"".join(chunks), b"".join(sse_data))
                self.assertEqual(pxy.connect_hits, 1)
                self.assertEqual(https_origin.hits, 1)
                self.assertFalse(pxy.connect_saw_model_auth)
                self.assertFalse(https_origin.saw_proxy_auth)
                self.assertTrue(https_origin.saw_model_auth)

                # 3) 3xx 绝不自动跟随
                dec_redir = egress_policy.decide_egress(
                    cfg, env, target_url="http://redir.example.test:8080/v1/chat/completions", root=self.root)
                resp3 = proxy.forward_with_egress(
                    "http://redir.example.test:8080", "/v1/chat/completions",
                    b"{}", {}, decision=dec_redir, registry=reg,
                )
                self.assertEqual(resp3.status, 302)
                resp3.close()

                # 4) 缺 CA 时对自签 CA 的 HTTPS 目标必须失败（绝不关闭证书校验）
                (self.root / "network.json").write_text(json.dumps({
                    "schema_version": 1,
                    "revision": 2,
                    "proxy": {
                        "mode": "manual",
                        "https": proxy_uri,
                        "credential_ref": "proxies/corp",
                    },
                    "providers": {},
                }), encoding="utf-8")
                cfg_noca = network_config.load_network_config(self.root)
                dec_noca = egress_policy.decide_egress(
                    cfg_noca, env, target_url="https://api.example.test:8443/v1/chat/completions", root=self.root)
                with self.assertRaises(proxy.UpstreamUnreachable):
                    proxy.forward_with_egress(
                        "https://api.example.test:8443", "/v1/chat/completions",
                        b"{}", {}, decision=dec_noca, registry=reg,
                    )
            finally:
                reg.close_all()

    def test_ac28c_d_f_budget_cap_concurrent_dedup_generation_drain_and_no_fallback_direct(self):
        """AC-28c/d/f：总连接上限=2 排队超时、同键并发只建一池、切代排空、代理不可达零直连。"""
        with _OriginServer(delay_s=0.35) as origin_a, \
                _OriginServer() as origin_b, \
                _CountingForwardAndConnectProxy(
                    connect_map={
                        ("a.example.test", 8080): ("127.0.0.1", origin_a.port),
                        ("b.example.test", 8080): ("127.0.0.1", origin_b.port),
                    },
                ) as pxy_p, \
                _CountingForwardAndConnectProxy(
                    connect_map={
                        ("b.example.test", 8080): ("127.0.0.1", origin_b.port),
                    },
                ) as pxy_q:
            reg = proxy.EgressClientRegistry(self.root, max_connections=2)
            try:
                env = egress_policy.capture_env_snapshot({})
                (self.root / "network.json").write_text(json.dumps({
                    "schema_version": 1, "revision": 1,
                    "proxy": {"mode": "manual", "http": f"http://127.0.0.1:{pxy_p.port}"},
                    "providers": {},
                }), encoding="utf-8")
                cfg1 = network_config.load_network_config(self.root)
                dec_p = egress_policy.decide_egress(cfg1, env, target_url="http://a.example.test:8080/v1")

                # 占满 2 条连接预算，第 3 条短超时必须排队到期抛 UpstreamUnreachable（不超上限 2）
                r1 = proxy.forward_with_egress("http://a.example.test:8080", "/v1", b"{}", {}, decision=dec_p, registry=reg)
                r2 = proxy.forward_with_egress("http://a.example.test:8080", "/v1", b"{}", {}, decision=dec_p, registry=reg)
                self.assertEqual(reg.active_leases, 2)
                with self.assertRaises(proxy.UpstreamUnreachable) as ctx_cap:
                    proxy.forward_with_egress(
                        "http://a.example.test:8080", "/v1", b"{}", {},
                        timeout=0.1, deadline=time.monotonic() + 0.1,
                        decision=dec_p, registry=reg,
                    )
                self.assertTrue(ctx_cap.exception.timed_out)

                # 切代到代理 Q（revision=2），旧流 r1/r2 仍可完整读完并归还租约，新请求走 Q
                (self.root / "network.json").write_text(json.dumps({
                    "schema_version": 1, "revision": 2,
                    "proxy": {"mode": "manual", "http": f"http://127.0.0.1:{pxy_q.port}"},
                    "providers": {},
                }), encoding="utf-8")
                cfg2 = network_config.load_network_config(self.root)
                dec_q = egress_policy.decide_egress(cfg2, env, target_url="http://b.example.test:8080/v1")

                _ = b"".join(r1.iter_chunks())  # 释放 1 槽
                self.assertEqual(reg.active_leases, 1)
                r3 = proxy.forward_with_egress("http://b.example.test:8080", "/v1", b"{}", {}, decision=dec_q, registry=reg)
                self.assertEqual(r3.status, 200)
                _ = b"".join(r3.iter_chunks())
                _ = b"".join(r2.iter_chunks())
                self.assertEqual(reg.active_leases, 0)
                self.assertEqual(pxy_q.forward_hits, 1)

                # 代理不可达 -> 抛错且绝不降级直连
                s = socket.socket()
                s.bind(("127.0.0.1", 0))
                dead_port = s.getsockname()[1]
                s.close()
                (self.root / "network.json").write_text(json.dumps({
                    "schema_version": 1, "revision": 3,
                    "proxy": {"mode": "manual", "http": f"http://127.0.0.1:{dead_port}"},
                    "providers": {},
                }), encoding="utf-8")
                cfg3 = network_config.load_network_config(self.root)
                dec_dead = egress_policy.decide_egress(cfg3, env, target_url="http://b.example.test:8080/v1")
                before_b = origin_b.hits
                with self.assertRaises(proxy.UpstreamUnreachable):
                    proxy.forward_with_egress(
                        "http://b.example.test:8080", "/v1", b"{}", {},
                        timeout=1.5, decision=dec_dead, registry=reg,
                    )
                self.assertEqual(origin_b.hits, before_b)
                self.assertEqual(reg.active_leases, 0)
            finally:
                reg.close_all()

    def test_ac28e_gateway_direct_and_pool_through_proxy_while_unmigrated_aux_blocked(self):
        """AC-28a/e 全网关集成：直路与池路均经代理收包；未迁辅助 discover/probe 在代理启用时阻止零直连。"""
        import urllib.error
        import urllib.request
        from tests._harness import GatewayFixture, put_upstreams_http

        def _req(url, method="GET", body=None, headers=None):
            data = json.dumps(body).encode() if body is not None else None
            r = urllib.request.Request(url, data=data, method=method)
            if data is not None:
                r.add_header("Content-Type", "application/json")
            for k, v in (headers or {}).items():
                r.add_header(k, v)
            try:
                with urllib.request.urlopen(r, timeout=15) as resp:
                    return resp.status, json.loads(resp.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())

        fx = GatewayFixture()
        try:
            _req(f"{fx.base_url}/admin/keys", "PUT",
                 {"expected_revision": 0, "keys": [{"id": "k1", "key": "gw-n2-key"}]})
            auth = {"Authorization": "Bearer gw-n2-key"}

            with _OriginServer() as origin, \
                    _CountingForwardAndConnectProxy(
                        connect_map={("gw-ext.example.test", 8080): ("127.0.0.1", origin.port)},
                    ) as pxy:
                (fx.root / "network.json").write_text(json.dumps({
                    "schema_version": 1, "revision": 1,
                    "proxy": {"mode": "manual", "http": f"http://127.0.0.1:{pxy.port}",
                              "https": f"http://127.0.0.1:{pxy.port}"},
                    "providers": {},
                }), encoding="utf-8")

                put_upstreams_http(fx.base_url, {
                    "ext_gw": {
                        "base_url": "http://gw-ext.example.test:8080",
                        "api_key": "model-secret-key",
                        "models": ["gw-ext-m"],
                    }
                })
                c_pput, _ = _req(f"{fx.base_url}/admin/pools", "PUT", {
                    "expected_revision": 0,
                    "pools": {
                        "fabric-n2-proxy": {
                            "enabled": True,
                            "strategy": "priority_failover",
                            "max_attempts": 3,
                            "allowed_locations": ["cloud"],
                            "allow_cross_location": False,
                            "candidates": [{"id": "c-n2", "kind": "profile", "profile": "ext_gw", "model": "gw-ext-m", "priority": 1}],
                        }
                    },
                })
                self.assertEqual(c_pput, 200)

                # 1) 直路经代理成功
                c1, b1 = _req(
                    f"{fx.base_url}/v1/chat/completions", "POST",
                    {"model": "gw-ext-m", "messages": [{"role": "user", "content": "hi"}]},
                    auth,
                )
                self.assertEqual(c1, 200, b1)
                # 2) 池路经代理成功
                c2, b2 = _req(
                    f"{fx.base_url}/v1/chat/completions", "POST",
                    {"model": "fabric-n2-proxy", "messages": [{"role": "user", "content": "hi"}]},
                    auth,
                )
                self.assertEqual(c2, 200, b2)
                self.assertEqual(pxy.forward_hits, 2)
                self.assertEqual(origin.hits, 2)

                # 3) AC-28e 未迁 cloud discover / provider-test 在代理启用时阻止，零直连
                c_add, _ = _req(f"{fx.base_url}/admin/cloud/providers", "POST", {
                    "name": "c_n2",
                    "openai_base": "http://gw-ext.example.test:8080/v1",
                    "api_key": "k-c",
                    "enabled_models": ["gw-ext-m"],
                })
                self.assertEqual(c_add, 200)
                c_disc, b_disc = _req(f"{fx.base_url}/admin/cloud/discover", "POST", {"provider": "c_n2"})
                self.assertEqual(c_disc, 200, b_disc)
                self.assertIn("egress_auxiliary_not_migrated_in_n2", b_disc.get("error", ""))
                self.assertEqual(origin.hits, 2)  # 零直连

                with mock.patch("atlasfabric_gateway.cloud.probe", side_effect=AssertionError("MUST NOT direct probe")):
                    c_pt, b_pt = _req(f"{fx.base_url}/admin/cloud/provider-test", "POST", {"name": "c_n2"})
                self.assertEqual(c_pt, 200, b_pt)
                self.assertFalse(b_pt["ok"])
                self.assertEqual(b_pt["results"][0]["message"], "egress_auxiliary_not_migrated_in_n2")
                self.assertEqual(origin.hits, 2)

                # 4) AC-28e 未迁 cloud/test、OAuth、quota 在代理启用时阻止，零直连
                with mock.patch("atlasfabric_gateway.cloud.probe", side_effect=AssertionError("MUST NOT direct cloud/test")):
                    c_ct, b_ct = _req(f"{fx.base_url}/admin/cloud/test", "POST", {
                        "url": "http://gw-ext.example.test:8080/v1", "protocol": "openai", "api_key": "k"})
                self.assertEqual(c_ct, 200, b_ct)
                self.assertFalse(b_ct["pass"])
                self.assertEqual(b_ct["message"], "egress_auxiliary_not_migrated_in_n2")

                with mock.patch("atlasfabric_gateway.oauth._http_post_form", side_effect=AssertionError("MUST NOT direct oauth")):
                    c_oa, b_oa = _req(f"{fx.base_url}/admin/oauth/login", "POST", {"provider": "codex"})
                self.assertEqual(c_oa, 503, b_oa)
                self.assertEqual(b_oa["error"], "egress_auxiliary_not_migrated_in_n2")
                self.assertEqual(b_oa["purpose"], "oauth")

                # 写一个 codex OAuth 账号文件触发 quota 刷新，验证被阻止且零直连
                from atlasfabric_gateway import oauth as oauth_mod
                oauth_mod.save_account(
                    fx.root, "codex-n2test", provider="codex",
                    access_token="tok-a", refresh_token="tok-r",
                    expires_at=time.time() + 3600,
                )
                with mock.patch("atlasfabric_gateway.quota._http_get_json", side_effect=AssertionError("MUST NOT direct quota")):
                    c_qr, b_qr = _req(f"{fx.base_url}/admin/quota/refresh", "POST", {})
                self.assertEqual(c_qr, 503, b_qr)
                self.assertEqual(b_qr["error"], "egress_auxiliary_not_migrated_in_n2")
                self.assertEqual(b_qr["purpose"], "quota")
                self.assertEqual(origin.hits, 2)
        finally:
            fx.stop()
            fx.cleanup()

    def test_ac28f_cross_thread_keepalive_reuse_no_false_kill_and_new_deadline_works(self):
        """AC-28f 传输审查 #2：跨线程复用同一 keepalive socket，旧请求迟到定时器
        不得误杀新流，而新请求慢首部仍能被新期限看门狗及时中断。"""
        peer_ports: list[int] = []
        delay_mode = {"slow": False, "entered_req2": threading.Event(), "release_req2": threading.Event()}

        class _KeepAliveStub:
            def __init__(self):
                self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                self._sock.bind(("127.0.0.1", 0))
                self.port = self._sock.getsockname()[1]
                self._sock.listen(8)
                self._stop = threading.Event()
                self._th = threading.Thread(target=self._loop, daemon=True)

            def __enter__(self):
                self._th.start()
                return self

            def __exit__(self, *exc):
                self._stop.set()
                try:
                    self._sock.close()
                except OSError:
                    pass

            def _loop(self):
                self._sock.settimeout(0.2)
                while not self._stop.is_set():
                    try:
                        conn, addr = self._sock.accept()
                    except socket.timeout:
                        continue
                    except OSError:
                        break
                    threading.Thread(target=self._serve_conn, args=(conn, addr[1]), daemon=True).start()

            def _serve_conn(self, conn: socket.socket, cport: int):
                try:
                    while not self._stop.is_set():
                        buf = b""
                        while b"\r\n\r\n" not in buf:
                            ch = conn.recv(4096)
                            if not ch:
                                return
                            buf += ch
                        peer_ports.append(cport)
                        req_idx = len(peer_ports)
                        if req_idx == 2:
                            delay_mode["entered_req2"].set()
                            delay_mode["release_req2"].wait(timeout=3.0)
                        elif req_idx == 3 and delay_mode["slow"]:
                            # 挂起首部响应，验证新期限看门狗能中断复用的 keepalive socket
                            time.sleep(5.0)
                            return
                        body = json.dumps({"req": req_idx}).encode()
                        resp = (
                            f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                            f"Content-Length: {len(body)}\r\nConnection: keep-alive\r\n\r\n"
                        ).encode() + body
                        conn.sendall(resp)
                except OSError:
                    pass
                finally:
                    try:
                        conn.close()
                    except OSError:
                        pass

        with _KeepAliveStub() as stub:
            cli = proxy.build_upstream_client(max_connections=4, max_keepalive_connections=4)
            try:
                base = f"http://127.0.0.1:{stub.port}"
                hdrs = {"Connection": "keep-alive"}
                req1_meta: dict[str, int | float] = {}

                # 线程 1：建立连接并归还 keepalive 池
                def _t1():
                    req1_meta["tid"] = threading.get_ident()
                    req1_meta["since"] = time.monotonic() - 1.0
                    r1 = proxy.forward(base, "/v1", b"{}", hdrs, client=cli)
                    _ = b"".join(r1.iter_chunks())
                    r1.close()

                th1 = threading.Thread(target=_t1)
                th1.start()
                th1.join(timeout=5)
                self.assertEqual(len(peer_ports), 1)
                lease1_guess = proxy._LEASE_SEQ

                # 线程 2：跨线程复用同一 keepalive 连接；请求中注入线程 1 迟到定时器
                req2_res: dict[str, object] = {}

                def _t2():
                    r2 = proxy.forward(base, "/v1", b"{}", hdrs,
                                       deadline=time.monotonic() + 5.0, client=cli)
                    req2_res["status"] = r2.status
                    req2_res["body"] = b"".join(r2.iter_chunks())
                    r2.close()

                th2 = threading.Thread(target=_t2)
                th2.start()
                self.assertTrue(delay_mode["entered_req2"].wait(timeout=3.0))
                # 模拟旧请求迟到看门狗（旧 tid + 旧 lease_id，以及旧 tid + 0）——均不得误杀线程 2
                proxy._deadline_kill(int(req1_meta["tid"]), float(req1_meta["since"]), lease1_guess)
                proxy._deadline_kill(int(req1_meta["tid"]), float(req1_meta["since"]), 0)
                delay_mode["release_req2"].set()
                th2.join(timeout=5)
                self.assertEqual(req2_res.get("status"), 200)
                self.assertEqual(len(peer_ports), 2)
                self.assertEqual(peer_ports[0], peer_ports[1], "线程 2 必须复用线程 1 的同一 TCP keepalive socket")

                # 线程 3：再次跨线程复用同一 keepalive socket，慢首部必须在 0.25s 期限内被看门狗中断
                delay_mode["slow"] = True
                req3_err: list[Exception] = []
                t0 = time.monotonic()

                def _t3():
                    try:
                        proxy.forward(base, "/v1", b"{}", hdrs,
                                      timeout=5.0, deadline=time.monotonic() + 0.25, client=cli)
                    except Exception as exc:
                        req3_err.append(exc)

                th3 = threading.Thread(target=_t3)
                th3.start()
                th3.join(timeout=4.0)
                elapsed = time.monotonic() - t0
                self.assertEqual(len(req3_err), 1)
                self.assertIsInstance(req3_err[0], proxy.UpstreamUnreachable)
                self.assertLess(elapsed, 2.0, f"复用 keepalive 连接未被新期限看门狗及时中止: {elapsed:.2f}s")
                self.assertEqual(peer_ports[2], peer_ports[0], "线程 3 应复用了同一 TCP keepalive socket")
            finally:
                cli.close()


if __name__ == "__main__":
    unittest.main()
