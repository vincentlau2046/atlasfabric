# 块7 O1 S2（0.1.18）：proxy 传输层换 httpx——server 持有进程级 client、
# 四段超时、两段 read 语义（R-O1-1）、异常分类映射（R-O1-3）、iter_raw 字节
# 透传保真（R-O1-2）、deadline 看门狗关连取消（七波 1 同语义）。
# 全部示例内容合成（demo-model / sk-test），脱敏红线。
import gzip
import socket
import threading
import time
import unittest

import httpcore
import httpx

from atlasfabric_gateway import proxy

from tests._harness import GatewayFixture, seed_upstreams
from tests._stub import StubUpstream

CHAT = "/v1/chat/completions"
KEY = "sk-e2e-local-0000000000000000"
DEAD_PORT = "http://127.0.0.1:9"


class _RecordingClient:
    """build_request 录制壳：introspection 断言 per-op 超时与 relax 实效。"""

    def __init__(self):
        self.inner = proxy.build_upstream_client()
        self.built = []

    def build_request(self, *args, **kwargs):
        request = self.inner.build_request(*args, **kwargs)
        self.built.append(request)
        return request

    def send(self, *args, **kwargs):
        return self.inner.send(*args, **kwargs)

    def close(self):
        self.inner.close()


class _TimedBodyStub:
    """headers 快回 + body 延迟的桩：两段 read 语义（pre-commit 界面 /
    committed 界面）的靶子。post 秒后交付 Content-Length: 2 的 body。"""

    def __init__(self, pre: float = 0.0, post: float = 0.0,
                 body: bytes = b"ok", extra_headers: bytes = b""):
        self._srv = socket.socket()
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(1)
        self.port = self._srv.getsockname()[1]
        self._pre = pre
        self._post = post
        self._body = body
        self._extra = extra_headers
        self._stop = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        self._srv.settimeout(5)
        try:
            conn, _ = self._srv.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(2)
            try:
                conn.recv(65536)
            except OSError:
                pass
            if self._pre and self._stop.wait(self._pre):
                return
            try:
                conn.sendall(b"HTTP/1.1 200 OK\r\n"
                             b"Content-Type: application/json\r\n"
                             + self._extra +
                             b"Content-Length: " +
                             str(len(self._body)).encode() + b"\r\n"
                             b"Connection: close\r\n\r\n")
                if self._post and self._stop.wait(self._post):
                    return
                conn.sendall(self._body)
            except OSError:
                pass

    def close(self):
        self._stop.set()
        self._srv.close()


class _DripHeadersStub:
    """渐进式 header 交付（每 0.5s 一行、永不发完）——deadline 看门狗的靶子
    （A-B3 七波 1：per-op 读超时不可累计约束，到点必须关连取消）。"""

    def __init__(self):
        self._srv = socket.socket()
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(1)
        self.port = self._srv.getsockname()[1]
        self._stop = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        self._srv.settimeout(5)
        try:
            conn, _ = self._srv.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(2)
            try:
                conn.recv(65536)
            except OSError:
                pass
            try:
                conn.sendall(b"HTTP/1.1 200 OK\r\n")
                while not self._stop.wait(0.5):
                    conn.sendall(b"X-Drip: 0123456789\r\n")
            except OSError:
                pass  # 看门狗关连 → sendall 报错退出

    def close(self):
        self._stop.set()
        self._srv.close()


class ServerClientLifecycleTest(unittest.TestCase):
    """server 持有进程级 httpx.Client（#92 §2.1.1）：池 Limits 100/20/30、
    关闭重定向；server_close 释放（连接归还/关闭）。"""

    def setUp(self):
        self.gw = GatewayFixture()

    def tearDown(self):
        self.gw.stop()
        self.gw.cleanup()

    def test_server_holds_client_with_pool_limits(self):
        client = self.gw.server.http_client
        self.assertIsInstance(client, httpx.Client)
        self.assertFalse(client.follow_redirects)  # R-O1-2：3xx 语义不变
        pool = client._transport._pool
        self.assertEqual(pool._max_connections, 100)
        self.assertEqual(pool._max_keepalive_connections, 20)
        self.assertEqual(pool._keepalive_expiry, 30.0)

    def test_server_close_releases_client(self):
        client = self.gw.server.http_client
        self.assertFalse(client.is_closed)
        self.gw.stop()
        self.assertTrue(client.is_closed)  # server_close 释放


class ForwardTimeoutAssemblyTest(unittest.TestCase):
    """四段超时（R-O1-1 请求级）：read=池路径 min(remaining,120)（直路 120）、
    connect 回环 2.0/远程 5.0、write 30、pool 5——introspection 断言。"""

    def test_pool_budget_clamps_read(self):
        rec = _RecordingClient()
        self.addCleanup(rec.close)
        with self.assertRaises(proxy.UpstreamUnreachable):
            proxy.forward(DEAD_PORT, CHAT, b"{}", {}, timeout=59.5, client=rec)
        self.assertEqual(rec.built[0].extensions["timeout"], {
            "connect": 2.0, "write": 30.0, "read": 59.5, "pool": 5.0})

    def test_direct_default_read_cap_120(self):
        rec = _RecordingClient()
        self.addCleanup(rec.close)
        with self.assertRaises(proxy.UpstreamUnreachable):
            proxy.forward(DEAD_PORT, CHAT, b"{}", {}, client=rec)
        self.assertEqual(rec.built[0].extensions["timeout"], {
            "connect": 2.0, "write": 30.0, "read": 120.0, "pool": 5.0})

    def test_remote_host_connect_cap_5(self):
        rec = _RecordingClient()
        self.addCleanup(rec.close)
        with self.assertRaises(proxy.UpstreamUnreachable) as ctx:
            proxy.forward("http://example.invalid:8080", CHAT, b"{}", {},
                          client=rec)
        self.assertEqual(rec.built[0].extensions["timeout"]["connect"], 5.0)
        # DNS 失败 = 连接阶段失败（零发送 → 重试集）
        self.assertEqual(ctx.exception.phase, "connect")
        self.assertTrue(ctx.exception.retryable)


class TransportExceptionMappingTest(unittest.TestCase):
    """R-O1-3：httpx/httpcore 传输异常 → phase 分类。connect 唯一可重试。"""

    def test_classifier_mapping(self):
        classify = proxy._classify_transport_error
        self.assertEqual(classify(httpcore.ConnectTimeout("t")), ("connect", True))
        self.assertEqual(classify(httpcore.ConnectError("e")), ("connect", False))
        self.assertEqual(classify(httpcore.WriteTimeout("t")), ("send", True))
        self.assertEqual(classify(httpcore.WriteError("e")), ("send", False))
        self.assertEqual(classify(httpcore.ReadTimeout("t")), ("read", True))
        self.assertEqual(classify(httpcore.PoolTimeout("t")), ("read", True))
        self.assertEqual(classify(httpcore.ReadError("e")), ("read", False))
        self.assertEqual(classify(httpcore.RemoteProtocolError("e")),
                         ("read", False))
        self.assertEqual(classify(httpcore.LocalProtocolError("e")),
                         ("send", False))

    def test_connect_refused_maps_connect_phase(self):
        with self.assertRaises(proxy.UpstreamUnreachable) as ctx:
            proxy.forward(DEAD_PORT, CHAT, b"{}", {})
        self.assertEqual(ctx.exception.phase, "connect")
        self.assertFalse(ctx.exception.timed_out)
        self.assertTrue(ctx.exception.retryable)

    def test_precommit_read_timeout_maps_read_phase(self):
        stub = _TimedBodyStub(pre=1.5)
        try:
            with self.assertRaises(proxy.UpstreamUnreachable) as ctx:
                proxy.forward(f"http://127.0.0.1:{stub.port}", CHAT, b"{}",
                              {}, timeout=0.5)
            self.assertEqual(ctx.exception.phase, "read")
            self.assertTrue(ctx.exception.timed_out)
            self.assertFalse(ctx.exception.retryable)  # 发送后不重放（A-B3）
        finally:
            stub.close()


class TwoSegmentReadSemanticsTest(unittest.TestCase):
    """R-O1-1 回归钉：committed 后 relax 实效断言（introspection +
    行为双面）——请求级 read=min(remaining,120) 管 headers 等待；committed
    后 read 突变为 max(remaining,300)（httpcore 1.0.9 body 读逐 recv 从
    request.extensions 重取超时，extensions 突变是实效载体）。"""

    def test_relax_mutates_request_read_and_sock(self):
        stub = _TimedBodyStub(post=1.5)
        rec = _RecordingClient()
        self.addCleanup(rec.close)
        try:
            resp = proxy.forward(f"http://127.0.0.1:{stub.port}", CHAT, b"{}",
                                 {}, timeout=0.5, post_commit_idle=5.0,
                                 client=rec)
            # introspection：请求级 read 0.5 → committed 后 5.0（relax 实效）
            self.assertEqual(rec.built[0].extensions["timeout"]["read"], 5.0)
            # introspection：network_stream 私有 sock 对齐同一 idle 值
            ns = resp._resp.extensions["network_stream"]
            sock = ns.get_extra_info("socket")
            self.assertIsNotNone(sock)
            self.assertEqual(sock.gettimeout(), 5.0)
            self.assertEqual(b"".join(resp.iter_chunks()), b"ok")
        finally:
            stub.close()

    def test_without_relax_request_level_read_applies_post_headers(self):
        # 旧行为对照（A-B2 缺口本体）：未给 post_commit_idle → 请求级 read
        # 继续约束 committed 后读取，静默超限 → 读超时（OSError 同形上抛）
        stub = _TimedBodyStub(post=1.5)
        rec = _RecordingClient()
        self.addCleanup(rec.close)
        try:
            resp = proxy.forward(f"http://127.0.0.1:{stub.port}", CHAT, b"{}",
                                 {}, timeout=0.5, client=rec)
            self.assertEqual(rec.built[0].extensions["timeout"]["read"], 0.5)
            with self.assertRaises(OSError):
                list(resp.iter_chunks())
        finally:
            stub.close()


class PassthroughFidelityTest(unittest.TestCase):
    """R-O1-2：iter_raw 不解压不改字节；Content-Encoding 头随字节原样；
    线上协商面 http.client 同构（Accept-Encoding: identity；本地/引擎直路
    不带 UA——A-B1）。"""

    def test_content_encoding_passes_through_verbatim(self):
        payload = gzip.compress(b'{"ok": true}')
        stub = _TimedBodyStub(body=payload,
                              extra_headers=b"Content-Encoding: gzip\r\n")
        try:
            resp = proxy.forward(f"http://127.0.0.1:{stub.port}", CHAT, b"{}",
                                 {})
            self.assertEqual(resp.header("Content-Encoding"), "gzip")
            self.assertEqual(resp.header("Content-Length"),
                             str(len(payload)))
            self.assertEqual(b"".join(resp.iter_chunks()), payload)
        finally:
            stub.close()

    def test_wire_headers_match_http_client_shape(self):
        from atlasfabric_gateway import config
        gw = GatewayFixture()
        self.addCleanup(gw.cleanup)
        config.write_keys(gw.root, [{"id": "k1", "key": KEY}], 0)
        stub = StubUpstream()
        stub.start()
        self.addCleanup(stub.stop)
        seed_upstreams(gw.root, {
            "u1": {"base_url": stub.base_url, "api_key": "sk-upstream",
                   "models": ["demo-model"]},
        })
        import json
        import urllib.request
        req = urllib.request.Request(
            f"{gw.base_url}{CHAT}",
            data=json.dumps({"model": "demo-model", "messages": []}).encode(),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {KEY}"})
        try:
            urllib.request.urlopen(req, timeout=10)
        except urllib.error.HTTPError:
            pass
        # http.client putrequest 同构：Accept-Encoding identity（防上游压缩
        # 协商漂移——桥/记账按未压缩体解析）
        self.assertEqual(stub.header_of(CHAT, "accept-encoding"), "identity")
        # A-B1：本地/引擎/upstream 直路不带 UA（httpx 缺省 UA 不外泄）
        self.assertIsNone(stub.header_of(CHAT, "user-agent"))
        gw.stop()


class DeadlineWatchdogTest(unittest.TestCase):
    """A-B3 七波 1 语义保真：deadline 绝对截止看门狗——渐进式 header 交付
    逐 recv 有数据、per-op 读超时永不触发，到点必须可取消地关连收场。"""

    def test_progressive_headers_cancelled_at_deadline(self):
        stub = _DripHeadersStub()
        try:
            t0 = time.monotonic()
            with self.assertRaises(proxy.UpstreamUnreachable):
                proxy.forward(f"http://127.0.0.1:{stub.port}", CHAT, b"{}",
                              {}, deadline=t0 + 1.0)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 5.0,
                            f"截止线应关连取消（实际 {elapsed:.2f}s）")
        finally:
            stub.close()

    def test_upstream_requests_carry_connection_close(self):
        # 连接逐请求关断（0.1.17 http.client 每响应关连同构）——上游「未读
        # 请求体即回错误」形态（限流边缘/桩 429）下 keepalive 复用会在服务
        # 端脱帧（e2e 30d 实证）；每尝试新建连接 → 看门狗注册表必含本次
        # sock，可精确取消
        rec = _RecordingClient()
        self.addCleanup(rec.close)
        with self.assertRaises(proxy.UpstreamUnreachable):
            proxy.forward(DEAD_PORT, CHAT, b"{}", {},
                          deadline=time.monotonic() + 30, client=rec)
        self.assertEqual(rec.built[0].headers.get("Connection"), "close")
        rec.built.clear()
        with self.assertRaises(proxy.UpstreamUnreachable):
            proxy.forward(DEAD_PORT, CHAT, b"{}", {}, client=rec)
        self.assertEqual(rec.built[0].headers.get("Connection"), "close")


if __name__ == "__main__":
    unittest.main()
