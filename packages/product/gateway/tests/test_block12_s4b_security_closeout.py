# 块12 O6 S4b：安全评审第十批收口——
#   S4b-1 状态读面零凭据（/api/status 与 /admin/pools/status 均回环免认证，
#         撤 key 携带；read_bearer_key 保留为未来 admin 面接入位）；
#   S4b-2 专用 opener：禁环境代理（http_proxy 等——防本地流量/凭据出境）
#         + 拒重定向（只认回环直答）+ 生产 opener 回归测试（非注入面）；
#   S4b-3 响应字节预算（超限截断失败不解析）+ 读体 deadline（连接+头+体
#         总时长有界——父进程活性监测不被停滞轮询无限拖延）；
#   S4b-4 fresh_port 端口段派生避开内核临时端口段（Errno 98 根因修复）。
import http.server
import inspect
import json
import os
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.request
from pathlib import Path
from types import SimpleNamespace

from atlasfabric_gateway import config, tray_state
from tests import _harness


class _CapturingOpener:
    """FakeOpener：记录每次请求的 Authorization 头，按路径回放两读面体。"""

    def __init__(self, status=200):
        self.status = status
        self.auths = []

    def __call__(self, req, timeout=None):
        self.auths.append(req.get_header("Authorization"))
        if req.full_url.endswith("/api/status"):
            return _FakeResp(b'{"name": "atlasfabric"}', self.status)
        return _FakeResp(b'{"pools": {}}', self.status)


class _FakeResp:
    def __init__(self, body=b"{}", status=200):
        self._body, self.status = body, status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size=-1):
        if size is None or size < 0:
            out, self._body = self._body, b""
        else:
            out, self._body = self._body[:size], self._body[size:]
        return out


# ---------- S4b-1：状态读面零凭据 ----------

class ZeroCredentialTest(unittest.TestCase):
    KEY = "sk-af-s4b-zero-cred-check"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)
        config.write_security(self.root, {"policy": "all"}, 0)
        config.write_keys(root=self.root,
                          keys=[{"id": "kid1", "name": "default",
                                 "ref": "keys/kid1",
                                 "created_at": config.now_iso()}],
                          expected_revision=0)
        config.write_secret(self.root, "keys/kid1", self.KEY)

    def tearDown(self):
        self._tmp.cleanup()

    def test_status_polls_carry_no_authorization(self):
        # 数据根本地 key 在场（policy=all）也绝不进状态请求头
        opener = _CapturingOpener()
        poller = tray_state.make_state_poller(self.root, 9200, opener=opener)
        self.assertEqual(poller(), tray_state.STATE_RUNNING)
        self.assertEqual(opener.auths, [None, None])

    def test_poll_signatures_have_no_key_param(self):
        for fn in (tray_state.poll_gateway, tray_state.poll_pools,
                   tray_state._fetch_json):
            self.assertNotIn("key", inspect.signature(fn).parameters, fn)
        # 凭据接入位保留（未来 admin 面用），但状态器不再调用
        self.assertEqual(tray_state.read_bearer_key(self.root), self.KEY)


# ---------- S4b-2：专用 opener（禁代理/拒重定向/生产面回归） ----------

class _HttpStub(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def do_GET(self):
        if self.path.startswith("/redirect"):
            self.send_response(302)
            self.send_header("Location", "/elsewhere")
            self.end_headers()
            return
        self.server.hits.append(self.path)
        body = b'{"name": "atlasfabric"}' if "/api/status" in self.path \
            else b'{"pools": {}}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class _StubServer:
    def __init__(self):
        self.server = http.server.HTTPServer(("127.0.0.1", 0), _HttpStub)
        self.server.hits = []
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever,
                                        daemon=True)
        self._thread.start()

    @property
    def hits(self):
        return self.server.hits

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


class ProdOpenerTest(unittest.TestCase):
    def setUp(self):
        self.stub = _StubServer()

    def tearDown(self):
        self.stub.stop()

    def test_prod_opener_bypasses_env_proxy(self):
        # http_proxy 指向死端口且无 no_proxy：默认 urlopen 会把回环请求
        # 送进代理（连不上 → None）；生产 opener 必须直连 loopback。
        env = {"http_proxy": "http://127.0.0.1:1",
               "https_proxy": "http://127.0.0.1:1",
               "all_proxy": "http://127.0.0.1:1"}
        with unittest.mock.patch.dict(os.environ, env, clear=True):
            data = tray_state.poll_gateway(
                f"http://127.0.0.1:{self.stub.port}", timeout=2)
        self.assertIsNotNone(data)
        self.assertEqual(data["name"], "atlasfabric")
        self.assertEqual(self.stub.hits, ["/api/status"])

    def test_prod_opener_refuses_redirect(self):
        # 3xx 一律按错误处置，不跟跳（跟跳可能离域/被导流）
        data = tray_state.poll_gateway(
            f"http://127.0.0.1:{self.stub.port}/redirect", timeout=2)
        self.assertIsNone(data)
        self.assertEqual(self.stub.hits, [])  # 跳转目标未被请求

    def test_prod_opener_handlers_shape(self):
        opener = tray_state.prod_opener()
        # build_opener 惯用法：ProxyHandler({}) 使默认环境代理 handler 被跳过，
        # 空 dict 自身无 *_open 方法不入 handlers ⇒ opener 内零代理处理面
        #（getproxies() 环境值绝无可能被咨询）
        proxies = [h for h in opener.handlers
                   if isinstance(h, urllib.request.ProxyHandler)]
        self.assertEqual(len(proxies), 0)
        redirects = [h for h in opener.handlers
                     if isinstance(h,
                                   urllib.request.HTTPRedirectHandler)]
        self.assertEqual(len(redirects), 1)
        self.assertIsNone(redirects[0].redirect_request(None, None, 302,
                                                        "x", {}, "http://x/"))


# ---------- S4b-3：字节预算 + 读体 deadline ----------

class ByteBudgetTest(unittest.TestCase):
    def test_oversized_body_truncated_not_parsed(self):
        # 超预算的「合法 JSON」也拒绝：截断即失败，不解析不采信
        pad = b"x" * (tray_state.READ_BUDGET_BYTES + 16)
        body = b'{"name": "atlasfabric", "pad": "' + pad + b'"}'
        opener = lambda req, timeout=None: _FakeResp(body)  # noqa: E731
        self.assertIsNone(
            tray_state.poll_gateway("http://127.0.0.1:9200", opener=opener))

    def test_never_ending_read_terminated_by_budget(self):
        # read 永不 EOF 的病态响应：预算兜底终止
        class Endless(_FakeResp):
            def read(self, size=-1):
                if size is None or size < 0:
                    size = tray_state.READ_CHUNK_BYTES
                return b"x" * size

        opener = lambda req, timeout=None: Endless()  # noqa: E731
        self.assertIsNone(
            tray_state.poll_pools("http://127.0.0.1:9200", opener=opener))


class DeadlineTest(unittest.TestCase):
    def test_slow_body_exceeds_deadline(self):
        # 体分块缓慢滴流（每块 0.03s、体 > 两块，timeout=0.05）：连接+头+体
        # 总时长超 deadline → 失败，不允许逐块超时叠加绕过总预算
        body = json.dumps({"name": "atlasfabric",
                           "pad": "x" * (tray_state.READ_CHUNK_BYTES * 2)}
                          ).encode()

        class Slow(_FakeResp):
            def read(self, size=-1):
                time.sleep(0.03)
                return super().read(tray_state.READ_CHUNK_BYTES)

        resp = Slow(body)
        opener = lambda req, timeout=None: resp  # noqa: E731
        self.assertIsNone(
            tray_state.poll_gateway("http://127.0.0.1:9200", timeout=0.05,
                                    opener=opener))


class ParentCheckIndependenceTest(unittest.TestCase):
    """--parent-pid 活性监测独立于轮询：停滞 poll 有界（deadline），父
    检查位于每拍顶部先于 poll——父进程死亡最迟一拍内被检出。"""

    def test_parent_check_survives_slow_poll(self):
        seq = iter([True, False])
        polled = []
        rec = []

        def slow_poller():
            polled.append(1)
            time.sleep(0.03)
            return "running"

        from atlasfabric_gateway.tray_linux import run as tray_run
        code = tray_run(root="/tmp/x", port=9200,
                        runner=lambda argv: SimpleNamespace(
                            returncode=0, stdout="(true,)", stderr=""),
                        env={"DISPLAY": ":0"}, state_poller=slow_poller,
                        sleep=rec.append, max_ticks=5,
                        pid_alive=lambda pid: next(seq), parent_pid=4242)
        self.assertEqual(code, 0)
        self.assertEqual(polled, [1])  # 第二拍顶部父检查即退出，poll 不再进入
        self.assertEqual(len(rec), 1)


# ---------- S4b-4：fresh_port 端口段修复 ----------

class PortSegmentTest(unittest.TestCase):
    def test_port_base_below_ephemeral_zone_for_any_pid(self):
        # 内核临时端口段 32768-60999：派生段必须恒在其下方
        # （Errno 98 根因：旧式 28900+(pid%2000)*3 可达 ~36400 与临时段重叠）
        for pid in (0, 1, 2, 32767, 32768, 65535, 1 << 20, (1 << 31) + 7,
                    123456789, 2 ** 63 - 1, os.getpid()):
            with self.subTest(pid=pid):
                self.assertLess(_harness.port_base_for(pid), 32768)

    def test_imported_base_below_ephemeral_zone(self):
        self.assertLess(_harness._PORT_BASE, 32768)

    def test_segment_keeps_cross_suite_spread(self):
        # 抽样 pid 派生值分散（不同套件不同段起点，降低跨套件撞段概率）
        bases = {_harness.port_base_for(0), _harness.port_base_for(1),
                 _harness.port_base_for(16384), _harness.port_base_for(9)}
        self.assertGreaterEqual(len(bases), 3)


if __name__ == "__main__":
    unittest.main()
