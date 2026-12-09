# 上游转发（实施计划 Task 3）：字节透传 + 流式迭代；异常语义收口为 UpstreamUnreachable。
from __future__ import annotations

import http.client
import urllib.parse


class UpstreamUnreachable(Exception):
    """上游连接失败（DNS/拒绝/超时/协议错）——网关映射为 502。"""


class UpstreamResponse:
    def __init__(self, conn: http.client.HTTPConnection, resp: http.client.HTTPResponse):
        self._conn = conn
        self._resp = resp

    @property
    def status(self) -> int:
        return self._resp.status

    @property
    def content_type(self) -> str | None:
        return self._resp.getheader("Content-Type")

    def header(self, name: str) -> str | None:
        """块4 T5：单头读取（池动作表捕获 429 Retry-After 用；大小写不敏感）。"""
        return self._resp.getheader(name)

    def iter_chunks(self, size: int = 8192):
        """逐块读取上游响应；上游中途断流按 EOF 处理（首块已透传，收尾静默）。

        块3 T1（§1.1 首帧早于结束）：read1 = 单次底层 recv，到什么交什么——
        close-delimited 上游的小首帧即刻交付（read(amt) 会等满 amt 或 EOF，
        首帧被压到流结束、TTFT 失真）。字节透传语义不变（Ruling B3-4）。
        """
        try:
            while True:
                try:
                    chunk = self._resp.read1(size)
                except http.client.IncompleteRead as exc:  # Content-Length 承诺但短缺
                    if exc.partial:
                        yield exc.partial
                    return
                if not chunk:
                    return
                yield chunk
        finally:
            self._conn.close()


def forward(base_url: str, path: str, body: bytes, headers: dict[str, str],
            timeout: float = 610.0,
            post_commit_idle: float | None = None) -> UpstreamResponse:
    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme not in ("http", "https"):
        raise UpstreamUnreachable(f"unsupported scheme: {parsed.scheme!r}")
    cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    prefix = "" if parsed.path in ("", "/") else parsed.path.rstrip("/")
    conn = cls(parsed.hostname, port, timeout=timeout)
    try:
        conn.request("POST", prefix + path, body=body, headers=headers)
        resp = conn.getresponse()
    except (OSError, http.client.HTTPException) as exc:
        conn.close()
        raise UpstreamUnreachable(str(exc)) from exc
    if post_commit_idle is not None:
        _relax_post_commit_timeout(resp, post_commit_idle)
    return UpstreamResponse(conn, resp)


# ---------- A-B2（块6 T9）：传输超时两段语义（IF forwarder.py:184-239 同构） ----------

# committed 后 socket idle 的本地默认（IF LOCAL_STREAM_IDLE_TIMEOUT=300 同值）。
# HTTPConnection 的 timeout 是 socket 级任意两次 recv 的最大静默间隔：池路径把
# 它设成「deadline 剩余预算」后，上游 headers 秒回（committed=True，§6.4 不可
# 重放）+ 大请求 prefill/长推理期静默 > 预算 → 已提交流被截断（2026-11-24 IF
# 流截断根因 #42/#41 同构）。committed 后取 max(remaining, idle) 解耦。
LOCAL_STREAM_IDLE_TIMEOUT = 300.0


def effective_post_commit_idle(remaining: float | None,
                               idle_timeout: float | None = None) -> float:
    """committed 后 socket idle 超时统一取值 = max(remaining, idle)。

    deadline 更长时不得被 idle 常量静默收紧（IF _effective_post_commit_idle
    同构）；idle_timeout 未配置（AF 无 per-provider idle 配置面）→ 本地默认。
    """
    if idle_timeout is None:
        idle_timeout = LOCAL_STREAM_IDLE_TIMEOUT
    if remaining is None:
        return idle_timeout
    return max(float(remaining), idle_timeout)


def _relax_post_commit_timeout(resp, idle_timeout: float) -> bool:
    """headers 已到（committed 界面）后把 socket 超时重置为独立 idle——
    committed 前的 connect/headers 阶段仍由调用方 timeout（池=剩余预算）保护。
    CPython 内部结构拿不到时保留原超时（退回旧行为，不阻断转发；IF 同构）。"""
    try:
        sock = resp.fp.raw._sock  # http.client.HTTPResponse: fp → SocketIO._sock
        sock.settimeout(float(idle_timeout))
        return True
    except Exception:  # noqa: BLE001 — 拿不到 socket 保留原超时（不阻断转发）
        return False
