# 块3 T1 RED：首帧早于结束（§1.1 流式转发）。
# close-delimited 上游（HTTP/1.1 + Connection: close，无 Content-Length）发一个
# 小 SSE 帧后保持连接不关——iter_chunks 必须即刻交付该帧，而不是等满读缓冲
#（8192）或等对端 EOF。旧实现 read(8192) 会把首帧压到对端关闭才交付（TTFT
# 同步失真）；read1 单次系统调用到什么交什么（Ruling B3-4：字节透传不重组）。
import socket
import threading
import time
import unittest

from atlasfabric_gateway import proxy


class _CloseDelimitedStub:
    def __init__(self, hold_seconds: float):
        self._srv = socket.socket()
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(1)
        self.port = self._srv.getsockname()[1]
        self._hold = hold_seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        self._srv.settimeout(5)
        try:
            conn, _ = self._srv.accept()
        except OSError:
            return
        with conn:
            # drain 请求（不读完就关会 RST，客户端读成 reset 而非 EOF）
            conn.settimeout(2)
            try:
                while conn.recv(65536):
                    pass
            except OSError:
                pass
            conn.sendall(b"HTTP/1.1 200 OK\r\n"
                         b"Content-Type: text/event-stream\r\n"
                         b"Connection: close\r\n\r\n"
                         b'data: {"first": true}\n\n')
            # 首帧已发出；保持连接（模拟上游继续思考），期满再关
            if self._stop.wait(self._hold):
                pass
        # 关闭 = EOF

    def close(self):
        self._stop.set()
        self._thread.join(timeout=3)
        self._srv.close()


class _TimedStub:
    """两段可调延时的上游桩：pre = headers 前静默（pre-commit 界面）；
    post = headers 已发后 body 静默（committed 界面）。"""

    def __init__(self, pre: float = 0.0, post: float = 0.0):
        self._srv = socket.socket()
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(1)
        self.port = self._srv.getsockname()[1]
        self._pre = pre
        self._post = post
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        self._srv.settimeout(5)
        try:
            conn, _ = self._srv.accept()
        except OSError:
            return
        with conn:
            conn.settimeout(2)
            try:
                conn.recv(65536)  # 单次收请求（小体单段到达）
            except OSError:
                pass
            if self._pre and self._stop.wait(self._pre):
                return
            try:
                conn.sendall(b"HTTP/1.1 200 OK\r\n"
                             b"Content-Type: application/json\r\n"
                             b"Content-Length: 2\r\n"
                             b"Connection: close\r\n\r\n")
                if self._post and self._stop.wait(self._post):
                    return
                conn.sendall(b"ok")
            except OSError:
                pass  # 客户端已超时收场（对端断写）
        # 关闭 = EOF

    def close(self):
        self._stop.set()
        self._thread.join(timeout=4)
        self._srv.close()


class PostCommitTimeoutTest(unittest.TestCase):
    """A-B2（块6 T9，IF forwarder.py:184-239 同构 #41/#42）：传输超时两段语义——
    pre-commit（connect/headers）由调用方 timeout 保护；headers 已到（committed
    界面）后 socket 读超时与剩余预算解耦（post_commit_idle = max(remaining,
    idle)）。timeout 是 socket 级任意两次 recv 的最大静默间隔：池路径把它设成
    剩余预算后，headers 秒回 + 长推理期静默 > 预算 → 已提交流被截断
    （2026-11-24 IF 流截断根因同构，LOCAL_STREAM_IDLE_TIMEOUT=300 兜底）。"""

    def test_effective_post_commit_idle_max_semantics(self):
        self.assertEqual(proxy.LOCAL_STREAM_IDLE_TIMEOUT, 300.0)
        # idle 常量兜底：remaining 小于 idle → 取 idle
        self.assertEqual(proxy.effective_post_commit_idle(30.0), 300.0)
        # deadline 更长 → 不得被 idle 收紧（IF #41 同构）
        self.assertEqual(proxy.effective_post_commit_idle(400.0), 400.0)
        self.assertEqual(proxy.effective_post_commit_idle(None), 300.0)
        self.assertEqual(proxy.effective_post_commit_idle(
            50.0, idle_timeout=120.0), 120.0)

    def test_precommit_timeout_raises_unreachable(self):
        """headers 前静默 > timeout → UpstreamUnreachable（pre-commit 界面由
        调用方给定 timeout——池=剩余预算——保护，排队堆积防线）。"""
        stub = _TimedStub(pre=1.5)
        try:
            with self.assertRaises(proxy.UpstreamUnreachable):
                proxy.forward(f"http://127.0.0.1:{stub.port}",
                              "/v1/chat/completions", b"{}",
                              {"Content-Type": "application/json"}, timeout=0.5)
        finally:
            stub.close()

    def test_post_commit_idle_decouples_from_timeout(self):
        """headers 秒回后 body 静默 1.5s > timeout(0.5s)：post_commit_idle=5 →
        已提交流不截断，读回完整 body。"""
        stub = _TimedStub(post=1.5)
        try:
            resp = proxy.forward(f"http://127.0.0.1:{stub.port}",
                                 "/v1/chat/completions", b"{}",
                                 {"Content-Type": "application/json"},
                                 timeout=0.5, post_commit_idle=5.0)
            self.assertEqual(b"".join(resp.iter_chunks()), b"ok")
        finally:
            stub.close()

    def test_without_relax_timeout_applies_post_headers(self):
        """旧行为对照：未给 post_commit_idle → socket 超时仍约束 committed 后
        读取，body 静默超限 → 读超时（上游 610s 固定语义的缺口本体）。"""
        stub = _TimedStub(post=1.5)
        try:
            resp = proxy.forward(f"http://127.0.0.1:{stub.port}",
                                 "/v1/chat/completions", b"{}",
                                 {"Content-Type": "application/json"},
                                 timeout=0.5)
            with self.assertRaises(OSError):
                list(resp.iter_chunks())
        finally:
            stub.close()


class FirstFrameTest(unittest.TestCase):
    def test_first_frame_delivered_before_upstream_close(self):
        stub = _CloseDelimitedStub(hold_seconds=3.0)
        try:
            resp = proxy.forward(f"http://127.0.0.1:{stub.port}", "/v1/chat/completions",
                                 b"{}", {"Content-Type": "application/json"})
            t0 = time.monotonic()
            it = resp.iter_chunks()
            first = next(it)
            elapsed = time.monotonic() - t0
            self.assertIn(b'"first": true', first)
            # 首帧必须远早于对端 3s 后的关闭（RED：read(8192) 等到 ~3s）
            self.assertLess(elapsed, 1.5,
                            f"首帧迟滞 {elapsed:.2f}s——读策略仍在等满缓冲/EOF")
        finally:
            stub.close()

    def test_first_frame_multiple_events_same_hold(self):
        """两个小事件先后到达：read1 逐帧交付，不合并等待。"""
        class _TwoFrameStub(_CloseDelimitedStub):
            def _serve(self):
                self._srv.settimeout(5)
                conn, _ = self._srv.accept()
                with conn:
                    conn.settimeout(2)
                    try:
                        while conn.recv(65536):
                            pass
                    except OSError:
                        pass
                    conn.sendall(b"HTTP/1.1 200 OK\r\n"
                                 b"Content-Type: text/event-stream\r\n"
                                 b"Connection: close\r\n\r\n"
                                 b'data: {"n": 1}\n\n')
                    if self._stop.wait(0.8):
                        return
                    conn.sendall(b'data: {"n": 2}\n\n')
                    self._stop.wait(3.0)
        stub = _TwoFrameStub(hold_seconds=3.0)
        try:
            resp = proxy.forward(f"http://127.0.0.1:{stub.port}", "/v1/chat/completions",
                                 b"{}", {"Content-Type": "application/json"})
            it = resp.iter_chunks()
            t0 = time.monotonic()
            first = next(it)
            e1 = time.monotonic() - t0
            second = next(it)
            e2 = time.monotonic() - t0
            self.assertIn(b'"n": 1', first)
            self.assertIn(b'"n": 2', second)
            self.assertLess(e1, 0.5)
            self.assertGreater(e2 - e1, 0.5)  # 第二帧在其真实到达时刻交付（非合并）
        finally:
            stub.close()


if __name__ == "__main__":
    unittest.main()
