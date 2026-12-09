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
            timeout: float = 610.0) -> UpstreamResponse:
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
    return UpstreamResponse(conn, resp)
