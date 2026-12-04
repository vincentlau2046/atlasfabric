# 测试基建：起真实网关（临时根 + 随机端口），返回可请求的 base_url 与停止函数。
from __future__ import annotations

import tempfile
import threading
from pathlib import Path

from atlasfabric_gateway import config, server as server_mod


class GatewayFixture:
    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)
        self.server = server_mod.make_server(self.root, "127.0.0.1", 0, "test-token", None)
        self.port = self.server.server_address[1]
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=3)

    def cleanup(self):
        self._tmp.cleanup()
