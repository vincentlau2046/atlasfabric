# 上游转发（实施计划 Task 3）：字节透传 + 流式迭代；异常语义收口为 UpstreamUnreachable。
from __future__ import annotations

import http.client
import socket
import threading
import time
import urllib.parse


class UpstreamUnreachable(Exception):
    """上游连接失败（DNS/拒绝/超时/协议错）——网关映射为 502。

    A-B3 安全评审 M3（非幂等云请求重放；二轮收紧）：phase 标记失败发生
    阶段，供直路云重试判定重放面——
      connect：TCP（含 TLS）未建立，确认未发任何请求字节（唯一可重试面）；
      send：请求发送中途失败/发送后截止窗耗尽——可能已送达（重放歧义）；
      read：响应 headers 等待中连接死亡或读超时——请求已完整送达，上游
      可能已执行（重放歧义）。
    发送后重试仅在 provider 保证未执行或有稳定幂等键复用时才安全，
    0.1.17 都没有 → 发送后一律不自动重试。
    """

    def __init__(self, detail: str, *, phase: str = "connect",
                 timed_out: bool = False):
        super().__init__(detail)
        self.phase = phase
        self.timed_out = timed_out

    @property
    def retryable(self) -> bool:
        """重试集：connect（确认零发送）唯一；send/read 不可重放（二轮收紧）。"""
        return self.phase == "connect"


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

    def close(self) -> None:
        """显式关闭响应与底层连接并清引用（A-B3 安全评审 M2；二轮：同时关
        self._resp 与 self._conn，丢弃响应后在等待/下轮尝试前不留活引用）。"""
        try:
            if self._resp is not None:
                self._resp.close()
        except Exception:  # noqa: BLE001 — 收口失败不影响重试决策
            pass
        try:
            if self._conn is not None:
                self._conn.close()
        except Exception:  # noqa: BLE001
            pass
        self._resp = None
        self._conn = None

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


def _close_conn_quietly(conn) -> None:
    """watchdog/弃流收口：先 shutdown 再 close——仅 close 不能唤醒另一线程
    中阻塞在 recv 的读取（Linux 上 fd 关闭不打断在途 syscall），
    SHUT_RDWR 使阻塞读立即以错误返回。"""
    try:
        sock = conn.sock
        if sock is not None:
            sock.shutdown(socket.SHUT_RDWR)
    except Exception:  # noqa: BLE001 — 已关/未连皆可接受
        pass
    try:
        conn.close()
    except Exception:  # noqa: BLE001 — watchdog 收口失败无动作可做
        pass


def forward(base_url: str, path: str, body: bytes, headers: dict[str, str],
            timeout: float = 610.0,
            post_commit_idle: float | None = None,
            deadline: float | None = None) -> UpstreamResponse:
    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme not in ("http", "https"):
        raise UpstreamUnreachable(f"unsupported scheme: {parsed.scheme!r}")
    cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    prefix = "" if parsed.path in ("", "/") else parsed.path.rstrip("/")
    # A-B3 安全评审二轮 M3：pre-response I/O 全程 enforce 同一绝对截止线——
    # 每个阻塞操作前重算 remaining 并 enforce（connect 与 headers 等待是
    # 两个独立阻塞操作，socket 超时是 per-op 的，不重算则可累计越线）。
    # 解析（getaddrinfo）不受 socket 超时约束——与池路径 A-B2 传导同残差。
    if deadline is not None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise UpstreamUnreachable(
                "pre-response deadline exhausted before connect",
                phase="connect", timed_out=True)
        timeout = min(timeout, remaining)
    conn = cls(parsed.hostname, port, timeout=timeout)
    # 七波 1：可取消绝对时限 watchdog——渐进式 header 交付（每秒挤一行、
    # 永不发完）逐 recv 有数据可读、永不触发 socket 超时，per-op 钳制不
    # 可累计约束；到点从另一线程关连，阻塞中的 connect/send/getresponse
    # 一律以传输错误收场。响应头到手即刻 cancel（不扰动正常交付）。
    watchdog = None
    if deadline is not None:
        remaining = deadline - time.monotonic()
        if remaining > 0:
            watchdog = threading.Timer(remaining, _close_conn_quietly,
                                       args=(conn,))
            watchdog.daemon = True
            watchdog.start()
    try:
        # T9 收口（安全评审 12 波 #6）：watchdog.cancel 由外层 finally 统一
        # 保证——connect/send 失败路径此前不取消，timer 存活至到点空触发。
        try:
            # A-B3 安全评审 M3：connect 显式分相——连接失败 = 请求零发送（重放安全）
            conn.connect()
        except (OSError, http.client.HTTPException) as exc:
            _close_conn_quietly(conn)
            raise UpstreamUnreachable(str(exc), phase="connect") from exc
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                _close_conn_quietly(conn)
                # 请求可能已发出（connect 已成）→ 重放歧义面，不重试
                raise UpstreamUnreachable(
                    "pre-response deadline exhausted after connect",
                    phase="send", timed_out=True)
            try:
                conn.sock.settimeout(min(timeout, remaining))
            except (OSError, AttributeError, ValueError):
                pass  # 拿不到 socket 保留创建时超时（不阻断转发）
        try:
            conn.request("POST", prefix + path, body=body, headers=headers)
        except (OSError, http.client.HTTPException) as exc:
            _close_conn_quietly(conn)
            # 发送中途失败：请求可能已部分送达（重放歧义，M3 不重试）
            raise UpstreamUnreachable(str(exc), phase="send") from exc
        try:
            resp = conn.getresponse()
        except (OSError, http.client.HTTPException) as exc:
            _close_conn_quietly(conn)
            # headers 等待中连接死亡或读超时（含 watchdog 到点关连的渐进式
            # 头交付）：请求已完整送达，上游可能已执行（重放歧义，二轮收紧
            # 不重试）
            raise UpstreamUnreachable(
                str(exc), phase="read",
                timed_out=isinstance(exc, TimeoutError)) from exc
    finally:
        if watchdog is not None:
            watchdog.cancel()
    if deadline is not None and time.monotonic() > deadline:
        # 六波 1：迟到的响应头在切 post-commit idle 前拒绝——pre-response
        # 截止线贯穿到 headers 解析完成（请求可能已执行，不重放）
        _close_conn_quietly(conn)
        raise UpstreamUnreachable(
            "pre-response deadline expired at response headers",
            phase="send", timed_out=True)
    if post_commit_idle is not None:
        _relax_post_commit_timeout(resp, post_commit_idle)
    return UpstreamResponse(conn, resp)


def apply_post_commit_idle(resp: UpstreamResponse, idle_timeout: float) -> bool:
    """A-B3 安全评审二轮 M3：流式独立 idle 超时仅在最终响应接受后启用
    （重试中段被弃置的响应绝不放松 socket 超时——直路云重试循环在选定
    拟交付响应后调用一次）。"""
    if resp._resp is None:
        return False
    return _relax_post_commit_timeout(resp._resp, idle_timeout)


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
