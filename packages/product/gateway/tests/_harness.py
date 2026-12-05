# 测试基建：起真实网关（临时根 + 随机端口），返回可请求的 base_url 与停止函数。
from __future__ import annotations

import os
import sys
import tempfile
import threading
import itertools
from pathlib import Path

from atlasfabric_gateway import config, server as server_mod

STUB_ENGINE = str(Path(__file__).parent / "_stub_engine.py")

# 每测独立端口基址（含 pid 派生偏移）：防跨测/跨轮残留进程占用固定端口。
_PORT_BASE = 28900 + (os.getpid() % 2000) * 3
_counter = iter(range(1, 10 ** 6))


def fresh_port() -> int:
    return _PORT_BASE + next(_counter)


def engine_spec(port: int, mode: str = "healthy", **over) -> dict:
    s = {"type": "vllm", "models": ["stub-model"], "port": port,
         "gpu_role": "exclusive",
         "launch": {"argv": [sys.executable, STUB_ENGINE, str(port), mode]},
         "ready_timeout": 10}
    s.update(over)
    return s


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
