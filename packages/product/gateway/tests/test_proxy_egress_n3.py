"""Phase 6 N3 (0.1.77) 供应商覆盖、全辅助出口迁移与精准故障归属 TDD 测试套（T-29 / AC-29a–e）。"""
from __future__ import annotations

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
import urllib.error
import urllib.request
from pathlib import Path

from atlasfabric_gateway import config as config_mod
from atlasfabric_gateway import egress_policy, network_config, oauth as oauth_mod, pools, proxy
from tests._harness import GatewayFixture, put_upstreams_http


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
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw.decode("utf-8", "replace")}


class _ScriptableProxy:
    """支持正向 HTTP 与 HTTPS CONNECT 的可编程代理桩（精确计次、按目标拒 403、407、502）。"""

    def __init__(self, *,
                 connect_map: dict[tuple[str, int], tuple[str, int]] | None = None,
                 forward_status: int | None = None,
                 connect_status_by_host: dict[str, int] | None = None,
                 connect_status_all: int | None = None):
        self.connect_map = dict(connect_map or {})
        self.forward_status = forward_status
        self.connect_status_by_host = dict(connect_status_by_host or {})
        self.connect_status_all = connect_status_all
        self.forward_hits = 0
        self.connect_hits = 0
        self.hits_by_host: dict[str, int] = {}

        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self.port = self._sock.getsockname()[1]
        self._sock.listen(32)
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
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket):
        try:
            buf = b""
            while b"\r\n\r\n" not in buf:
                ch = conn.recv(4096)
                if not ch:
                    return
                buf += ch
            head, _, rest = buf.partition(b"\r\n\r\n")
            lines = head.decode("iso-8859-1").split("\r\n")
            parts = lines[0].split(" ")
            if len(parts) < 3:
                return
            method, target, proto = parts[0], parts[1], parts[2]
            hdrs = {}
            for ln in lines[1:]:
                if ":" in ln:
                    k, _, v = ln.partition(":")
                    hdrs[k.strip().lower()] = v.strip()

            if method.upper() == "CONNECT":
                self.connect_hits += 1
                host, _, port_s = target.rpartition(":")
                self.hits_by_host[host] = self.hits_by_host.get(host, 0) + 1
                rej = self.connect_status_by_host.get(host, self.connect_status_all)
                if rej is not None:
                    extra = 'Proxy-Authenticate: Basic realm="corp"\r\n' if rej == 407 else ""
                    conn.sendall(
                        f"HTTP/1.1 {rej} Rejected\r\n{extra}Content-Length: 0\r\nConnection: close\r\n\r\n".encode()
                    )
                    return
                dest = self.connect_map.get((host, int(port_s)), (host, int(port_s)))
                up = socket.create_connection(dest, timeout=5)
                conn.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                if rest:
                    up.sendall(rest)
                self._relay(conn, up)
                return

            self.forward_hits += 1
            from urllib.parse import urlsplit
            u = urlsplit(target)
            host = u.hostname or ""
            self.hits_by_host[host] = self.hits_by_host.get(host, 0) + 1
            if self.forward_status is not None:
                extra = 'Proxy-Authenticate: Basic realm="corp"\r\n' if self.forward_status == 407 else ""
                conn.sendall(
                    f"HTTP/1.1 {self.forward_status} ProxyStatus\r\n{extra}Content-Length: 0\r\nConnection: close\r\n\r\n".encode()
                )
                return
            dest = self.connect_map.get((host, u.port or 80), (host, u.port or 80))
            cl = int(hdrs.get("content-length", "0"))
            body = rest
            while len(body) < cl:
                ch = conn.recv(4096)
                if not ch:
                    break
                body += ch
            out_lines = [f"{method} {u.path or '/'}{('?' + u.query) if u.query else ''} {proto}"]
            for ln in lines[1:]:
                if ln.split(":", 1)[0].strip().lower() in ("proxy-authorization", "proxy-connection"):
                    continue
                out_lines.append(ln)
            up = socket.create_connection(dest, timeout=5)
            try:
                up.sendall(("\r\n".join(out_lines) + "\r\n\r\n").encode("iso-8859-1") + body)
                while True:
                    d = up.recv(4096)
                    if not d:
                        break
                    conn.sendall(d)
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
            while True:
                r, _, _ = select.select([a, b], [], [], 5.0)
                if not r:
                    break
                for s in r:
                    other = b if s is a else a
                    d = s.recv(4096)
                    if not d:
                        return
                    other.sendall(d)
        except OSError:
            pass
        finally:
            for s in (a, b):
                try:
                    s.close()
                except OSError:
                    pass


class _OriginStub:
    """支持模型推理 / 列模型 / 429 / 503 / 流中断 / 配额探针 / OAuth 的多用途源站桩。"""

    def __init__(self, *, tag: str = "ok", status: int = 200,
                 ssl_context: ssl.SSLContext | None = None,
                 break_mid_sse: bool = False):
        self.tag = tag
        self.status = status
        self.break_mid_sse = break_mid_sse
        self.hits = 0
        self.get_hits = 0
        outer = self

        class _H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.get_hits += 1
                if self.path.endswith("/models"):
                    body = json.dumps({"data": [{"id": f"m-{outer.tag}"}]}).encode()
                elif self.path.endswith("/quota"):
                    body = json.dumps({"balance": {"remaining": 42.5, "currency": "USD"}}).encode()
                else:
                    body = json.dumps({"ok": True, "tag": outer.tag}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                outer.hits += 1
                ln = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(ln)
                if self.path.endswith("/oauth/device/code"):
                    body = json.dumps({
                        "device_code": "dc-n3", "user_code": "SYN-N3",
                        "verification_uri": "https://auth.example.test/verify",
                        "interval": 0, "expires_in": 600,
                    }).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if outer.break_mid_sse:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    self.wfile.write(b"data: {\"id\":1}\n\n")
                    self.wfile.flush()
                    return  # 无 [DONE] 直接断流
                if outer.status != 200:
                    body = json.dumps({"error": {"message": f"upstream-{outer.status}"}}).encode()
                    self.send_response(outer.status)
                    self.send_header("Content-Type", "application/json")
                    if outer.status == 429:
                        self.send_header("Retry-After", "60")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                body = json.dumps({
                    "id": f"chat-{outer.tag}",
                    "choices": [{"message": {"content": f"from-{outer.tag}"}}],
                    "usage": {"prompt_tokens": 5, "completion_tokens": 3},
                }).encode()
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


def _make_ca_and_cert(td: Path, hostname: str) -> tuple[Path, Path, Path]:
    ca_key, ca_crt, ca_cnf = td / "ca.key", td / "ca.pem", td / "ca.cnf"
    srv_key, srv_csr, srv_crt = td / "srv.key", td / "srv.csr", td / "srv.pem"
    ext = td / "ext.cnf"
    ca_cnf.write_text(
        "[req]\ndistinguished_name=dn\nx509_extensions=v3_ca\nprompt=no\n"
        "[dn]\nCN=N3TestCA\n"
        "[v3_ca]\nbasicConstraints=critical,CA:TRUE\n"
        "keyUsage=critical,keyCertSign,cRLSign\nsubjectKeyIdentifier=hash\n",
        encoding="utf-8",
    )
    ext.write_text(
        "basicConstraints=CA:FALSE\n"
        "keyUsage=critical,digitalSignature,keyEncipherment\n"
        "extendedKeyUsage=serverAuth\n"
        f"subjectAltName=DNS:{hostname}\n",
        encoding="utf-8",
    )
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", str(ca_key), "-out", str(ca_crt), "-days", "1",
                    "-config", str(ca_cnf)], check=True, capture_output=True)
    subprocess.run(["openssl", "req", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", str(srv_key), "-out", str(srv_csr),
                    "-subj", f"/CN={hostname}"], check=True, capture_output=True)
    subprocess.run(["openssl", "x509", "-req", "-in", str(srv_csr), "-CA", str(ca_crt),
                    "-CAkey", str(ca_key), "-CAcreateserial", "-out", str(srv_crt),
                    "-days", "1", "-extfile", str(ext)], check=True, capture_output=True)
    return ca_crt, srv_crt, srv_key


class ProxyEgressN3Test(unittest.TestCase):
    """AC-29a–e：共享代理作用域、407/CONNECT/502/429/流中断归因、辅助出口迁移、R3/C1 对账。"""

    def test_ac29a_shared_proxy_p_fails_skips_b_and_falls_over_to_independent_proxy_q(self):
        """AC-29a：A/B 共用代理 P（407），C 走独立环境代理 Q；同请求跳过 B，
        零模型冷却、零 C1 计费尝试，转走 C 成功；仅拒绝 A 目标（CONNECT 403）时 B 仍可选。"""
        with _OriginStub(tag="A") as orig_a, \
                _OriginStub(tag="B") as orig_b, \
                _OriginStub(tag="C") as orig_c, \
                _ScriptableProxy(forward_status=407) as pxy_p, \
                _ScriptableProxy(connect_map={
                    ("c.example.test", 8080): ("127.0.0.1", orig_c.port),
                }) as pxy_q:
            env_snap = egress_policy.capture_env_snapshot({
                "HTTP_PROXY": f"http://127.0.0.1:{pxy_q.port}",
                "HTTPS_PROXY": f"http://127.0.0.1:{pxy_q.port}",
            })
            fx = GatewayFixture(env_snapshot=env_snap)
            try:
                _req(f"{fx.base_url}/admin/keys", "PUT",
                     {"expected_revision": 0, "keys": [{"id": "k1", "key": "gw-n3-k"}]})
                auth = {"Authorization": "Bearer gw-n3-k"}

                # 全局 manual=P，供应商 prov_c 显式覆盖 environment=Q
                (fx.root / "network.json").write_text(json.dumps({
                    "schema_version": 1, "revision": 5,
                    "proxy": {
                        "mode": "manual",
                        "http": f"http://127.0.0.1:{pxy_p.port}",
                        "https": f"http://127.0.0.1:{pxy_p.port}",
                    },
                    "providers": {
                        "prov_a": {"proxy_mode": "inherit"},
                        "prov_b": {"proxy_mode": "inherit"},
                        "prov_c": {"proxy_mode": "environment"},
                    },
                }), encoding="utf-8")

                put_upstreams_http(fx.base_url, {
                    "prov_a": {"base_url": "http://a.example.test:8080", "api_key": "ka", "models": ["ma"]},
                    "prov_b": {"base_url": "http://b.example.test:8080", "api_key": "kb", "models": ["mb"]},
                    "prov_c": {"base_url": "http://c.example.test:8080", "api_key": "kc", "models": ["mc"]},
                })
                c_put, _ = _req(f"{fx.base_url}/admin/pools", "PUT", {
                    "expected_revision": 0,
                    "pools": {
                        "fabric-n3-pq": {
                            "enabled": True, "strategy": "priority_failover",
                            "max_attempts": 3, "allowed_locations": ["cloud"],
                            "allow_cross_location": False,
                            "candidates": [
                                {"id": "c-a", "kind": "profile", "profile": "prov_a", "model": "ma", "priority": 1},
                                {"id": "c-b", "kind": "profile", "profile": "prov_b", "model": "mb", "priority": 2},
                                {"id": "c-c", "kind": "profile", "profile": "prov_c", "model": "mc", "priority": 3},
                            ],
                        }
                    },
                })
                self.assertEqual(c_put, 200)

                before_cooling = set(
                    fx.server.RequestHandlerClass.deps._POOL_COOLDOWNS.cooling_fingerprints()
                )
                code, body = _req(
                    f"{fx.base_url}/v1/chat/completions", "POST",
                    {"model": "fabric-n3-pq", "messages": [{"role": "user", "content": "hi"}]},
                    auth,
                )
                self.assertEqual(code, 200, body)
                self.assertEqual(body["choices"][0]["message"]["content"], "from-C")
                # 407 绝不重试同凭据且跳过同代理 P 的 B：P 只收 1 次（A），B 零命中，Q 收 1 次（C）
                self.assertEqual(pxy_p.forward_hits, 1)
                self.assertEqual(pxy_q.forward_hits, 1)
                self.assertEqual(orig_a.hits, 0)
                self.assertEqual(orig_b.hits, 0)
                self.assertEqual(orig_c.hits, 1)
                # 代理 407 不得污染模型冷却账本（进程全局 _POOL_COOLDOWNS 按前后增量断言）
                after_cooling = set(
                    fx.server.RequestHandlerClass.deps._POOL_COOLDOWNS.cooling_fingerprints()
                )
                self.assertEqual(after_cooling - before_cooling, set())

                # AC-29d：检查 R3 历史摘要与 C1 计量去重（A/B 未发送到模型 → 仅 C 占 1 条计量行）
                c_rec, rec_body = _req(f"{fx.base_url}/api/requests?limit=5", headers=auth)
                self.assertEqual(c_rec, 200)
                row = rec_body["requests"][0]
                summary = row["pool_summary"]
                self.assertEqual(summary["attempt_count"], 1)  # 仅 C 真实发送到模型
                atts = summary["attempts"]
                self.assertEqual(len(atts), 3)
                self.assertEqual(atts[0]["egress_stage"], "proxy_auth")
                self.assertEqual(atts[0]["egress_revision"], 5)
                self.assertFalse(atts[0]["admitted"])
                self.assertEqual(atts[1]["egress_stage"], "proxy_skipped")
                self.assertEqual(atts[1]["error"], "shared_proxy_failed")
                self.assertFalse(atts[1]["admitted"])
                self.assertEqual(atts[2]["egress_stage"], "upstream")
                self.assertTrue(atts[2]["admitted"])
                # C1 计量明细：严格仅 1 条（ordinal=3 的 C），A/B 零计费
                import sqlite3
                with sqlite3.connect(str(fx.root / "data" / "requests.db")) as conn:
                    meter_rows = conn.execute(
                        "SELECT ordinal, tokens_in, unknown_reason FROM request_attempts WHERE request_id = ? ORDER BY ordinal",
                        (row["id"],),
                    ).fetchall()
                self.assertEqual(len(meter_rows), 1)
                self.assertEqual(meter_rows[0][0], 3)
                self.assertEqual(meter_rows[0][1], 5)
            finally:
                fx.stop()
                fx.cleanup()

    def test_ac29a_target_scoped_connect_403_still_allows_sibling_b_on_same_proxy(self):
        """AC-29a 第二半：代理 P 仅拒绝 A 目标（CONNECT 403 -> target scope）时，
        同代理 P 上的目标 B 仍可选并成功。"""
        with tempfile.TemporaryDirectory() as td_s:
            td = Path(td_s)
            ca_crt, srv_crt, srv_key = _make_ca_and_cert(td, "b.example.test")
            srv_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            srv_ssl.load_cert_chain(certfile=str(srv_crt), keyfile=str(srv_key))
            with _OriginStub(tag="B-TLS", ssl_context=srv_ssl) as orig_b, \
                    _ScriptableProxy(
                        connect_status_by_host={"a.example.test": 403},
                        connect_map={("b.example.test", 8443): ("127.0.0.1", orig_b.port)},
                    ) as pxy_p:
                fx = GatewayFixture()
                try:
                    (fx.root / "certs").mkdir(exist_ok=True)
                    (fx.root / "certs" / "ca.pem").write_text(ca_crt.read_text(encoding="utf-8"), encoding="utf-8")
                    _req(f"{fx.base_url}/admin/keys", "PUT",
                         {"expected_revision": 0, "keys": [{"id": "k1", "key": "gw-n3-k2"}]})
                    auth = {"Authorization": "Bearer gw-n3-k2"}
                    (fx.root / "network.json").write_text(json.dumps({
                        "schema_version": 1, "revision": 2,
                        "proxy": {
                            "mode": "manual",
                            "https": f"http://127.0.0.1:{pxy_p.port}",
                            "ca_bundle": "ca.pem",
                        },
                        "providers": {},
                    }), encoding="utf-8")
                    put_upstreams_http(fx.base_url, {
                        "pa": {"base_url": "https://a.example.test:8443", "api_key": "k", "models": ["ma"]},
                        "pb": {"base_url": "https://b.example.test:8443", "api_key": "k", "models": ["mb"]},
                    })
                    _req(f"{fx.base_url}/admin/pools", "PUT", {
                        "expected_revision": 0,
                        "pools": {
                            "fabric-n3-403": {
                                "enabled": True, "strategy": "priority_failover",
                                "max_attempts": 2, "allowed_locations": ["cloud"],
                                "allow_cross_location": False,
                                "candidates": [
                                    {"id": "ca", "kind": "profile", "profile": "pa", "model": "ma", "priority": 1},
                                    {"id": "cb", "kind": "profile", "profile": "pb", "model": "mb", "priority": 2},
                                ],
                            }
                        },
                    })
                    code, body = _req(
                        f"{fx.base_url}/v1/chat/completions", "POST",
                        {"model": "fabric-n3-403", "messages": [{"role": "user", "content": "hi"}]},
                        auth,
                    )
                    self.assertEqual(code, 200, body)
                    self.assertEqual(body["choices"][0]["message"]["content"], "from-B-TLS")
                    self.assertEqual(pxy_p.hits_by_host.get("a.example.test"), 1)
                    self.assertEqual(pxy_p.hits_by_host.get("b.example.test"), 1)
                    c_rec, rec_body = _req(f"{fx.base_url}/api/requests?limit=2", headers=auth)
                    atts = rec_body["requests"][0]["pool_summary"]["attempts"]
                    self.assertEqual(atts[0]["egress_stage"], "proxy_denied")
                    self.assertEqual(atts[1]["egress_stage"], "upstream")
                finally:
                    fx.stop()
                    fx.cleanup()

    def test_ac29b_e_ambiguous_http_502_tunnel_503_429_stream_break_and_dropped_status_handshake(self):
        """AC-29b/e：明文 HTTP 502 → ambiguous 不重放且 C1 标 uncertain；
        HTTPS 隧道内模型 503/429 → 走既有 R2 模型策略；已提交流中断模型收包仅 1 次；
        无可靠状态的 ProxyError → 通用 proxy_handshake（绝不靠字符串猜 auth）。"""
        # 1) 单元级断言：ProxyError 丢失状态码时即使文本含 "auth" 仍返回通用 proxy_handshake
        exc = proxy._classify_proxy_exception(
            proxy.httpcore.ProxyError("auth failed maybe"),
            via_proxy=True, scheme="https",
            trace_state={"in_start_tls": False, "tls_done": False, "connect_status": None},
            proxy_id="pxy-123",
        )
        self.assertEqual(exc.error_kind, "proxy_handshake")
        self.assertEqual(exc.egress_stage, "proxy_handshake")

        with tempfile.TemporaryDirectory() as td_s:
            td = Path(td_s)
            ca_crt, srv_crt, srv_key = _make_ca_and_cert(td, "tls.example.test")
            srv_ssl = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            srv_ssl.load_cert_chain(certfile=str(srv_crt), keyfile=str(srv_key))

            with _OriginStub(tag="TLS-503", status=503, ssl_context=srv_ssl) as orig_503, \
                    _OriginStub(tag="TLS-429", status=429, ssl_context=srv_ssl) as orig_429, \
                    _OriginStub(tag="SSE-BRK", break_mid_sse=True, ssl_context=srv_ssl) as orig_brk, \
                    _OriginStub(tag="OK-FALLBACK", status=200) as orig_ok, \
                    _ScriptableProxy(forward_status=502) as pxy_502, \
                    _ScriptableProxy(connect_map={
                        ("tls.example.test", 8443): ("127.0.0.1", orig_503.port),
                        ("tls.example.test", 8444): ("127.0.0.1", orig_429.port),
                        ("tls.example.test", 8445): ("127.0.0.1", orig_brk.port),
                        ("ok.example.test", 8080): ("127.0.0.1", orig_ok.port),
                    }) as pxy_tls:
                fx = GatewayFixture()
                try:
                    (fx.root / "certs").mkdir(exist_ok=True)
                    (fx.root / "certs" / "ca.pem").write_text(ca_crt.read_text(encoding="utf-8"), encoding="utf-8")
                    _req(f"{fx.base_url}/admin/keys", "PUT",
                         {"expected_revision": 0, "keys": [{"id": "k1", "key": "gw-n3-k3"}]})
                    auth = {"Authorization": "Bearer gw-n3-k3"}

                    # (a) 明文正向代理 502 → ambiguous、不重放、不切换、C1 标 uncertain
                    (fx.root / "network.json").write_text(json.dumps({
                        "schema_version": 1, "revision": 1,
                        "proxy": {"mode": "manual", "http": f"http://127.0.0.1:{pxy_502.port}"},
                        "providers": {},
                    }), encoding="utf-8")
                    c1, c2 = put_upstreams_http(fx.base_url, {
                        "p502": {"base_url": "http://amb.example.test:8080", "api_key": "k", "models": ["m502"]},
                        "pok": {"base_url": "http://ok.example.test:8080", "api_key": "k", "models": ["mok"]},
                        "ptls503": {"base_url": "https://tls.example.test:8443", "api_key": "k", "models": ["m1"]},
                        "ptls429": {"base_url": "https://tls.example.test:8444", "api_key": "k", "models": ["m2"]},
                        "ptlsbrk": {"base_url": "https://tls.example.test:8445", "api_key": "k", "models": ["m3"]},
                        "pok2": {"base_url": "http://ok.example.test:8080", "api_key": "k", "models": ["mok"]},
                    })
                    self.assertEqual((c1, c2), (200, 200))
                    _req(f"{fx.base_url}/admin/pools", "PUT", {
                        "expected_revision": 0,
                        "pools": {
                            "fabric-amb": {
                                "enabled": True, "strategy": "priority_failover",
                                "max_attempts": 2, "allowed_locations": ["cloud"],
                                "allow_cross_location": False,
                                "candidates": [
                                    {"id": "c-amb", "kind": "profile", "profile": "p502", "model": "m502", "priority": 1},
                                    {"id": "c-ok", "kind": "profile", "profile": "pok", "model": "mok", "priority": 2},
                                ],
                            }
                        },
                    })
                    c_amb, _ = _req(
                        f"{fx.base_url}/v1/chat/completions", "POST",
                        {"model": "fabric-amb", "messages": [{"role": "user", "content": "hi"}]},
                        auth,
                    )
                    self.assertEqual(c_amb, 502)
                    self.assertEqual(pxy_502.forward_hits, 1)  # 绝不重放
                    self.assertEqual(orig_ok.hits, 0)
                    _, rec_amb = _req(f"{fx.base_url}/api/requests?limit=1", headers=auth)
                    row_amb = rec_amb["requests"][0]
                    self.assertEqual(row_amb["pool_summary"]["attempts"][0]["egress_stage"], "ambiguous")
                    import sqlite3
                    with sqlite3.connect(str(fx.root / "data" / "requests.db")) as conn:
                        m_amb = conn.execute(
                            "SELECT ordinal, unknown_reason FROM request_attempts WHERE request_id = ?",
                            (row_amb["id"],),
                        ).fetchall()
                    self.assertEqual(len(m_amb), 1)
                    self.assertEqual(m_amb[0][1], "uncertain")

                    # (b) HTTPS 隧道内模型 503（R2 重试 1 次后切 ok）与模型 429（Retry-After>30 直接切 ok）
                    (fx.root / "network.json").write_text(json.dumps({
                        "schema_version": 1, "revision": 2,
                        "proxy": {
                            "mode": "manual",
                            "http": f"http://127.0.0.1:{pxy_tls.port}",
                            "https": f"http://127.0.0.1:{pxy_tls.port}",
                            "ca_bundle": "ca.pem",
                        },
                        "providers": {},
                    }), encoding="utf-8")
                    c_p2, b_p2 = _req(f"{fx.base_url}/admin/pools", "PUT", {
                        "expected_revision": 1,
                        "pools": {
                            "fabric-tls-503": {
                                "enabled": True, "strategy": "priority_failover",
                                "max_attempts": 2, "allowed_locations": ["cloud"],
                                "allow_cross_location": False,
                                "candidates": [
                                    {"id": "c-503", "kind": "profile", "profile": "ptls503", "model": "m1", "priority": 1},
                                    {"id": "c-ok-503", "kind": "profile", "profile": "pok2", "model": "mok", "priority": 2},
                                ],
                            },
                            "fabric-tls-429": {
                                "enabled": True, "strategy": "priority_failover",
                                "max_attempts": 2, "allowed_locations": ["cloud"],
                                "allow_cross_location": False,
                                "candidates": [
                                    {"id": "c-429", "kind": "profile", "profile": "ptls429", "model": "m2", "priority": 1},
                                    {"id": "c-ok-429", "kind": "profile", "profile": "pok2", "model": "mok", "priority": 2},
                                ],
                            },
                            "fabric-tls-brk": {
                                "enabled": True, "strategy": "priority_failover",
                                "max_attempts": 2, "allowed_locations": ["cloud"],
                                "allow_cross_location": False,
                                "candidates": [
                                    {"id": "c-brk", "kind": "profile", "profile": "ptlsbrk", "model": "m3", "priority": 1},
                                    {"id": "c-ok-brk", "kind": "profile", "profile": "pok2", "model": "mok", "priority": 2},
                                ],
                            },
                        },
                    })
                    self.assertEqual(c_p2, 200, b_p2)
                    c503, b503 = _req(f"{fx.base_url}/v1/chat/completions", "POST",
                                      {"model": "fabric-tls-503", "messages": [{"role": "user", "content": "hi"}]}, auth)
                    self.assertEqual(c503, 200, b503)
                    self.assertEqual(orig_503.hits, 2)  # 隧道内证实模型 503 → R2 重试 1 次后切

                    c429, b429 = _req(f"{fx.base_url}/v1/chat/completions", "POST",
                                      {"model": "fabric-tls-429", "messages": [{"role": "user", "content": "hi"}]}, auth)
                    self.assertEqual(c429, 200, b429)
                    self.assertEqual(orig_429.hits, 1)  # 模型 429 Retry-After=60>30 直接切

                    # 已提交流中断：模型收包仅 1 次，不重放不切候选
                    r_sse = urllib.request.Request(
                        f"{fx.base_url}/v1/chat/completions",
                        data=json.dumps({"model": "fabric-tls-brk", "stream": True,
                                         "messages": [{"role": "user", "content": "hi"}]}).encode(),
                        headers={"Content-Type": "application/json", **auth}, method="POST",
                    )
                    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                    with opener.open(r_sse, timeout=10) as resp_sse:
                        _ = resp_sse.read()
                    self.assertEqual(orig_brk.hits, 1)
                finally:
                    fx.stop()
                    fx.cleanup()

    def test_ac29c_auxiliary_discover_probe_oauth_quota_via_proxy_and_loopback_zero_proxy(self):
        """AC-29c：discover/probe/OAuth/quota 全面按统一策略经代理出站，支持供应商覆盖；
        回环池实发首跳与管理接口在恶意环境代理下命中代理 0 次。"""
        with _OriginStub(tag="aux") as orig_aux, \
                _ScriptableProxy(connect_map={
                    ("aux.example.test", 8080): ("127.0.0.1", orig_aux.port),
                }) as pxy_ok, \
                _ScriptableProxy(forward_status=407) as pxy_evil:
            fx = GatewayFixture()
            try:
                _req(f"{fx.base_url}/admin/keys", "PUT",
                     {"expected_revision": 0, "keys": [{"id": "k1", "key": "gw-n3-aux"}]})
                (fx.root / "network.json").write_text(json.dumps({
                    "schema_version": 1, "revision": 3,
                    "proxy": {
                        "mode": "manual",
                        "http": f"http://127.0.0.1:{pxy_ok.port}",
                        "https": f"http://127.0.0.1:{pxy_ok.port}",
                    },
                    "providers": {},
                }), encoding="utf-8")

                # 1) cloud discover + provider-test 经代理成功
                c_add, _ = _req(f"{fx.base_url}/admin/cloud/providers", "POST", {
                    "name": "aux_p",
                    "openai_base": "http://aux.example.test:8080/v1",
                    "api_key": "k-aux",
                    "enabled_models": ["m-aux"],
                })
                self.assertEqual(c_add, 200)
                c_disc, b_disc = _req(f"{fx.base_url}/admin/cloud/discover", "POST", {"provider": "aux_p"})
                self.assertEqual(c_disc, 200, b_disc)
                self.assertEqual(b_disc["status"], "ok", b_disc)
                self.assertEqual(b_disc["cloud_models"], 1)

                c_pt, b_pt = _req(f"{fx.base_url}/admin/cloud/provider-test", "POST",
                                  {"name": "aux_p", "probe_model": "m-aux"})
                self.assertEqual(c_pt, 200, b_pt)
                self.assertTrue(b_pt["ok"], b_pt)
                self.assertGreaterEqual(pxy_ok.forward_hits, 3)

                # 2) OAuth make_egress_post_form 经代理发出（非回环走代理）
                post_fn = oauth_mod.make_egress_post_form(
                    fx.root, fx.server.egress_env, fx.server.egress_registry,
                    provider_id="codex")
                before_pxy = pxy_ok.forward_hits
                st_oa, body_oa = post_fn("http://aux.example.test:8080/oauth/device/code", {"client_id": "c"})
                self.assertEqual(st_oa, 200)
                self.assertEqual(body_oa["user_code"], "SYN-N3")
                self.assertEqual(pxy_ok.forward_hits, before_pxy + 1)

                # 3) QuotaStore 探针经代理发出
                q_get = fx.server._quota_store._make_get_json("aux_p")
                before_pxy2 = pxy_ok.forward_hits
                st_q, body_q = q_get("http://aux.example.test:8080/quota", {})
                self.assertEqual(st_q, 200)
                self.assertEqual(body_q["balance"]["remaining"], 42.5)
                self.assertEqual(pxy_ok.forward_hits, before_pxy2 + 1)

                # 4) 池实发本机回环首跳在恶意 HTTP_PROXY 环境变量下命中恶意代理 0 次
                c_en, b_en = _req(f"{fx.base_url}/admin/cloud/provider-models", "POST", {
                    "provider": "aux_p", "action": "enable", "model": "m-aux",
                })
                self.assertEqual(c_en, 200, b_en)
                c_p_rt, b_p_rt = _req(f"{fx.base_url}/admin/pools", "PUT", {
                    "expected_revision": 0,
                    "pools": {
                        "fabric-n3-rt": {
                            "enabled": True, "strategy": "priority_failover",
                            "max_attempts": 1, "allowed_locations": ["cloud"],
                            "allow_cross_location": False,
                            "candidates": [{"id": "c-aux", "kind": "cloud", "provider": "aux_p", "model_id": "m-aux", "priority": 1}],
                        }
                    },
                })
                self.assertEqual(c_p_rt, 200, b_p_rt)
                old_hp = os.environ.get("HTTP_PROXY")
                os.environ["HTTP_PROXY"] = f"http://127.0.0.1:{pxy_evil.port}"
                try:
                    c_rt, b_rt = _req(f"{fx.base_url}/admin/pools/real-test", "POST", {"pool": "fabric-n3-rt"})
                    self.assertEqual(c_rt, 200, b_rt)
                    self.assertEqual(b_rt["status"], "ok")
                    self.assertEqual(pxy_evil.forward_hits, 0)  # 回环首跳零命中恶意环境代理
                finally:
                    if old_hp is None:
                        os.environ.pop("HTTP_PROXY", None)
                    else:
                        os.environ["HTTP_PROXY"] = old_hp
            finally:
                fx.stop()
                fx.cleanup()


if __name__ == "__main__":
    unittest.main()
