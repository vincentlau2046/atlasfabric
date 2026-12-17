# Q11 T3（0.1.46 工单 39cc）：托盘读面真实本地回环慢对端钉——#6 收口实证。
# 现状钉（mock 形：结构 pin+deadline pin）之外补真 socket 形：慢头（永不回
# 响应头）与慢体（头即回、体滴流）两态下 _fetch_json 有界返回，墙钟
# ≤ 2×timeout（known-limitations #6 上界）×1.5 容差，无无界挂死。
# 另：read_bearer_key 真函数三态钉（S4b-1 语义；此前为 mock/装配形）。
import json
import socket
import threading
import time
import unittest

from atlasfabric_gateway import config as config_mod
from atlasfabric_gateway import tray_state


class _StallServer:
    """本地回环 stall 服务器：mode=slow-header（accept+读尽请求头后永不回
    响应头）｜slow-body（头即回、体逐字节滴流、永不 EOF）。"""

    def __init__(self, mode: str, byte_delay: float = 0.0):
        self.mode = mode
        self.byte_delay = byte_delay
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self._stop = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,),
                             daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(10)
            buf = b""
            while b"\r\n\r\n" not in buf:
                d = conn.recv(4096)
                if not d:
                    return
                buf += d
            if self.mode == "slow-header":
                time.sleep(30)          # 永不发响应头（客户端 deadline 先到）
                return
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                         b"Transfer-Encoding: chunked\r\nConnection: close\r\n\r\n")
            body = json.dumps({"name": "atlasfabric"}).encode()
            for one in body:            # 滴流体：逐字节独立 chunk（合法分帧）拖延迟
                conn.sendall(b"1\r\n" + bytes([one]) + b"\r\n")
                time.sleep(self.byte_delay)
            time.sleep(30)              # 永不 EOF（总预算先到）
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def close(self) -> None:
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass


class SlowPeerBoundedTest(unittest.TestCase):
    T = 0.5            # 读面 timeout（秒）
    TOLERANCE = 1.5    # #6 上界 2×timeout × 1.5 裕量（CI 慢机容差）

    def _elapsed_fetch(self, server: _StallServer):
        t0 = time.monotonic()
        out = tray_state._fetch_json(f"http://127.0.0.1:{server.port}/api/status",
                                     timeout=self.T)
        return time.monotonic() - t0, out

    def test_slow_header_bounded(self):
        s = _StallServer("slow-header")
        try:
            elapsed, out = self._elapsed_fetch(s)
        finally:
            s.close()
        self.assertIsNone(out)                       # 不可达态=None（非挂死）
        self.assertLessEqual(elapsed, self.T * 2 * self.TOLERANCE)

    def test_slow_body_dribble_bounded(self):
        # 体滴流 20B×0.05s≈1.0s > deadline 0.5s——总预算先到（非逐操作叠加逃逸）
        s = _StallServer("slow-body", byte_delay=0.05)
        try:
            elapsed, out = self._elapsed_fetch(s)
        finally:
            s.close()
        self.assertIsNone(out)
        self.assertLessEqual(elapsed, self.T * 2 * self.TOLERANCE)

    def test_healthy_peer_still_parses(self):
        # 对照组：健康对端（正常 JSON）仍解析成功——慢对端钉不误伤正常面
        class _Ok(_StallServer):
            def _handle(self, conn):
                try:
                    conn.settimeout(10)
                    buf = b""
                    while b"\r\n\r\n" not in buf:
                        d = conn.recv(4096)
                        if not d:
                            return
                        buf += d
                    body = json.dumps({"name": "atlasfabric"}).encode()
                    head = (b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                            b"Content-Length: " + str(len(body)).encode() +
                            b"\r\nConnection: close\r\n\r\n")
                    conn.sendall(head + body)
                except OSError:
                    pass
                finally:
                    try:
                        conn.close()
                    except OSError:
                        pass
        s = _Ok("slow-body")
        try:
            elapsed, out = self._elapsed_fetch(s)
        finally:
            s.close()
        self.assertEqual(out, {"name": "atlasfabric"})
        self.assertLess(elapsed, self.T)


class ReadBearerKeyRealFunctionTest(unittest.TestCase):
    """read_bearer_key 真函数三态钉（S4b-1 保留体语义不变；0.1.46 复核钉）。"""

    def setUp(self):
        import tempfile
        from pathlib import Path
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        self.root.mkdir(parents=True)
        config_mod.load_root(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    def test_policy_off_returns_none_even_with_key(self):
        config_mod.write_keys(self.root, [
            {"id": "k1", "ref": "keys/k1", "enabled": True}], 0)
        config_mod.write_secret(self.root, "keys/k1", "sk-real-value")
        config_mod.write_security(self.root, {"policy": "off"}, 0)
        self.assertIsNone(tray_state.read_bearer_key(self.root))

    def test_policy_all_returns_first_enabled_secret(self):
        config_mod.write_keys(self.root, [
            {"id": "k1", "ref": "keys/k1", "enabled": True}], 0)
        config_mod.write_secret(self.root, "keys/k1", "sk-real-value")
        config_mod.write_security(self.root, {"policy": "all"}, 0)
        self.assertEqual(tray_state.read_bearer_key(self.root), "sk-real-value")

    def test_policy_all_no_keys_returns_none(self):
        config_mod.write_security(self.root, {"policy": "all"}, 0)
        self.assertIsNone(tray_state.read_bearer_key(self.root))


if __name__ == "__main__":
    unittest.main()
