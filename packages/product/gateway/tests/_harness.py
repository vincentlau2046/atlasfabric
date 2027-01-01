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


def port_base_for(pid: int) -> int:
    """每套件端口段基址派生（Errno 98 flake 根因修复）。

    旧式 `28900 + (pid % 2000) * 3` 可达 ~36400，与内核临时端口段
    32768-60999 重叠（实机 ip_local_port_range 实测）——测试自身的活跃
    回环连接可占住 stub 引擎待绑端口 → `OSError: [Errno 98] Address
    already in use`（块12 O6 实施期 4/5 轮偶发，失败用例逐轮漂移）。
    新式 `20000 + (pid % 8000)` ∈ [20000, 27999]：恒在临时段下方，
    每套件端口计数器增量（实测量级数百）不足以触入临时段；8000 段槽
    保跨套件分散（旧式 2000 槽）。"""
    return 20000 + (pid % 8000)


# 每测独立端口基址（含 pid 派生偏移）：防跨测/跨轮残留进程占用固定端口。
_PORT_BASE = port_base_for(os.getpid())
_counter = iter(range(1, 10 ** 6))


def fresh_port() -> int:
    # Q11R 同修（0.1.46 CI + 0.1.47 本地实证）：固定基址+计数器在残留进程
    # 占口时撞号（engine_port_foreign 误报）。改 OS 实时探测空闲口——任何
    # 被占端口一律跳过；segment 判据（_PORT_BASE<32768）不受影响（探测口
    # 同为临时口段）。
    import socket as _socket
    for _ in range(64):
        s = _socket.socket()
        try:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]
        finally:
            s.close()
    raise RuntimeError("fresh_port: 64 次探测未得空闲端口（异常环境）")


def engine_spec(port: int, mode: str = "healthy", **over) -> dict:
    s = {"type": "vllm", "models": ["stub-model"], "port": port,
         "gpu_role": "exclusive",
         "launch": {"argv": [sys.executable, STUB_ENGINE, str(port), mode]},
         "ready_timeout": 10}
    s.update(over)
    return s


class GatewayFixture:
    def __init__(self, **server_kwargs):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "afroot"
        config.load_root(self.root)
        self.server = server_mod.make_server(self.root, "127.0.0.1", 0, "test-token", None, **server_kwargs)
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


def seed_upstreams(root, entries: dict) -> None:
    """测试播种垫片：0.1.7 旧形 upstream entries → profiles+bindings+secrets。

    entries: {id: {base_url, api_key, models[, anthropic_native]
             [, anthropic_base_url][, ingress][, default_route]}}；合并进既有
    profiles/bindings（可多次调用），revision 取当前值（CAS 串行）。
    """
    cur = config.read_profiles(root)
    curb = config.read_bindings(root)
    profs = dict(cur["profiles"])
    bnds = dict(curb["bindings"])
    for pid, e in entries.items():
        ref = None
        if e.get("api_key"):
            ref = f"upstreams/{pid}"
            config.write_secret(root, ref, e["api_key"])
        prof = {"kind": "cloud", "models": list(e["models"]), "credential_ref": ref,
                "ingress": dict(e.get("ingress")
                                or {"openai": True, "anthropic": True}),
                "enabled": True, "source": "user", "note": ""}
        if e.get("default_route") is not None:
            prof["default_route"] = bool(e["default_route"])   # 块7 O1 S5（D4）
        profs[pid] = prof
        bnd = {"openai_base_url": e["base_url"], "host_scope": "this-host"}
        anth = e.get("anthropic_base_url") or (
            e["base_url"] if e.get("anthropic_native") else None)
        if anth:
            bnd["anthropic_base_url"] = anth
        if e.get("anthropic_auth"):
            bnd["anthropic_auth"] = e["anthropic_auth"]   # Q03 #21（T2b）
        bnds[pid] = bnd
    config.write_profiles(root, profs, cur["revision"])
    config.write_bindings(root, bnds, curb["revision"])


def http_call(base_url: str, method: str, path: str, body=None):
    """极简 HTTP 调用（垫片用）：返回 (status, out)。"""
    import json as _json
    import urllib.error
    import urllib.request

    data = _json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"{base_url}{path}", data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, _json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, _json.loads(e.read())


def put_upstreams_http(base_url: str, entries: dict):
    """HTTP 播种垫片：0.1.7 旧形单 PUT → /admin/profiles + /admin/bindings 双 PUT。

    全量替换语义（旧 PUT 即全量）；返回 (profiles_code, bindings_code)。
    """
    profs, bnds = {}, {}
    for pid, e in entries.items():
        profs[pid] = {"kind": "cloud", "models": list(e["models"]),
                      "credential_ref": None,
                      "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                      "source": "user", "note": ""}
        bnd = {"openai_base_url": e["base_url"], "host_scope": "this-host"}
        if e.get("anthropic_native"):
            bnd["anthropic_base_url"] = e["base_url"]
        bnds[pid] = bnd
    _c, pview = http_call(base_url, "GET", "/admin/profiles")
    _c, bview = http_call(base_url, "GET", "/admin/bindings")
    c1, _o1 = http_call(base_url, "PUT", "/admin/profiles",
                        {"expected_revision": pview["revision"], "profiles": profs})
    c2, _o2 = http_call(base_url, "PUT", "/admin/bindings",
                        {"expected_revision": bview["revision"], "bindings": bnds})
    return c1, c2
