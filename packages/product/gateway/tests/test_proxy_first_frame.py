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
