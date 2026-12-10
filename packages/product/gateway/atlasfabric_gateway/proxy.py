# 上游转发（实施计划 Task 3）：字节透传 + 流式迭代；异常语义收口为 UpstreamUnreachable。
# 块7 O1 S2（0.1.18）：传输层裸 http.client → httpx（#92 §2.1.1）——进程级
# 连接池 Client、四段超时（R-O1-1）、iter_raw 零缓冲透传（R-O1-2）、
# httpx/httpcore 异常→phase 分类（R-O1-3）。A-B3 全套安全语义不变：
# phase 分类/重试集 429+502+503+connect/截止线/丢弃收口/UpstreamResponse
# 生命周期。无 MSG_PEEK 等价物——客户端断连取消信号仍由 server 侧既有
# self.connection 检测（面不在本块改动范围）。
from __future__ import annotations

import httpcore
import httpx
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


# ---------- 进程级上游 client（块7 O1 #92 §2.1.1） ----------

# 连接池 Limits：全上游共享一池（server 持有；server_close 释放）。
UPSTREAM_MAX_CONNECTIONS = 100
UPSTREAM_MAX_KEEPALIVE_CONNECTIONS = 20
UPSTREAM_KEEPALIVE_EXPIRY_S = 30.0
# 四段超时（R-O1-1 请求级）：per-op 钳制预算后下发 httpx.Timeout。
_CONNECT_LOOPBACK_S = 2.0
_CONNECT_REMOTE_S = 5.0
_WRITE_TIMEOUT_S = 30.0
# pre-commit read（headers 等待）：直路常量 120；池路径取 min(remaining, 120)
# ——committed 后由 relax 突变为 max(remaining, 300)（两段语义，见下）。
_READ_PRE_COMMIT_S = 120.0
_POOL_ACQUIRE_S = 5.0


class _WatchedStream:
    """NetworkStream 装饰：新建连接（含 TLS 升级）注册 sock 进 per-thread
    注册表，供 deadline 看门狗从另一线程关连取消（A-B3 七波 1 同机制：
    SHUT_RDWR 唤醒阻塞 recv）；读/写/TLS/extra_info 全部委托内层流。"""

    __slots__ = ("_inner", "_tid", "_ts")

    def __init__(self, inner, tid: int, ts: float):
        self._inner = inner
        self._tid = tid
        self._ts = ts
        sock = inner.get_extra_info("socket")
        if sock is not None:
            _deadline_sock_register(tid, sock, ts)

    def read(self, max_bytes: int, timeout=None) -> bytes:
        return self._inner.read(max_bytes, timeout)

    def write(self, buffer: bytes, timeout=None) -> None:
        self._inner.write(buffer, timeout)

    def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        inner = self._inner.start_tls(ssl_context=ssl_context,
                                      server_hostname=server_hostname,
                                      timeout=timeout)
        return _WatchedStream(inner, self._tid, self._ts)  # TLS 换 sock → 重注册

    def close(self) -> None:
        try:
            sock = self._inner.get_extra_info("socket")
            _deadline_sock_unregister(self._tid, sock)
        except Exception:  # noqa: BLE001 — 注册表维护失败不影响收口
            pass
        self._inner.close()

    def get_extra_info(self, info: str):
        return self._inner.get_extra_info(info)


class _WatchBackend:
    """httpcore NetworkBackend 装饰（ConnectionPool 公开参数注入）：
    connect_tcp/connect_unix_socket 返回注册型流；其余委托 SyncBackend。"""

    def __init__(self):
        self._inner = httpcore.SyncBackend()

    def connect_tcp(self, host, port, timeout=None, local_address=None,
                    socket_options=None):
        inner = self._inner.connect_tcp(host, port, timeout=timeout,
                                        local_address=local_address,
                                        socket_options=socket_options)
        return _WatchedStream(inner, threading.get_ident(), time.monotonic())

    def connect_unix_socket(self, path, timeout=None, socket_options=None):
        inner = self._inner.connect_unix_socket(path, timeout=timeout,
                                                socket_options=socket_options)
        return _WatchedStream(inner, threading.get_ident(), time.monotonic())

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


# per-thread sock 注册表（deadline 看门狗取消通道）：tid → (sock, 注册时刻)。
# 上游请求恒带 Connection: close（每尝试新建连接——旧实现每响应关连同构）
# → 注册表必含本次 sock，可精确取消；ts < since 的旧条目不杀（陈旧条目
# 防误杀——fd 复用错误关连面）。
_DEADLINE_SOCKS: dict[int, tuple] = {}
_DEADLINE_SOCKS_LOCK = threading.Lock()


def _deadline_sock_register(tid: int, sock, ts: float) -> None:
    with _DEADLINE_SOCKS_LOCK:
        _DEADLINE_SOCKS[tid] = (sock, ts)


def _deadline_sock_unregister(tid: int, sock) -> None:
    with _DEADLINE_SOCKS_LOCK:
        entry = _DEADLINE_SOCKS.get(tid)
        if entry is not None and entry[0] is sock:
            del _DEADLINE_SOCKS[tid]


def _deadline_kill(tid: int, since: float) -> None:
    """看门狗到点：shutdown+close 本次尝试的 sock——阻塞中的 connect/send/
    read 一律以传输错误收场（旧 _close_conn_quietly 同机制；仅 close 不能
    唤醒另一线程阻塞在 recv 的读取，SHUT_RDWR 使其立即以错误返回）。"""
    with _DEADLINE_SOCKS_LOCK:
        entry = _DEADLINE_SOCKS.get(tid)
    if entry is None:
        return
    sock, ts = entry
    if ts < since:
        return  # 非本次尝试新建的连接（池复用）→ 不误杀
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except Exception:  # noqa: BLE001 — 已关/未连皆可接受
        pass
    try:
        sock.close()
    except Exception:  # noqa: BLE001 — 看门狗收口失败无动作可做
        pass


class _UpstreamByteStream(httpx.SyncByteStream):
    """httpcore 响应字节流适配：body 阶段传输失败映射 OSError（旧
    socket.error 同形——调用方 upstream_broken 收口语义不变）；close 幂等。"""

    def __init__(self, stream):
        self._stream = stream
        self._closed = False

    def __iter__(self):
        try:
            for chunk in self._stream:
                yield chunk
        except _UPSTREAM_ERRORS as exc:
            raise OSError(f"upstream read failed: {exc}") from exc

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            closer = getattr(self._stream, "close", None)
            if closer is not None:
                closer()
        except Exception:  # noqa: BLE001 — 收口失败不影响调用方
            pass


class _UpstreamTransport(httpx.BaseTransport):
    """httpx 传输 = httpcore 连接池（Limits 传导 + deadline sock 注册后端）。
    响应以未读流交回（iter_raw 透传，R-O1-2）；httpcore 传输异常原样上抛，
    由 forward 统一分类（R-O1-3）。"""

    def __init__(self, limits: httpx.Limits):
        self._pool = httpcore.ConnectionPool(
            max_connections=limits.max_connections,
            max_keepalive_connections=limits.max_keepalive_connections,
            keepalive_expiry=limits.keepalive_expiry,
            retries=0,  # 连接级重试不做——A-B3 重试集只在 server 层
            network_backend=_WatchBackend(),
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        httpcore_request = httpcore.Request(
            method=request.method,
            url=httpcore.URL(
                scheme=request.url.raw_scheme,
                host=request.url.raw_host,
                port=request.url.port,
                target=request.url.raw_path,
            ),
            headers=request.headers.raw,
            content=request.stream,
            extensions=request.extensions,
        )
        response = self._pool.handle_request(httpcore_request)
        return httpx.Response(
            status_code=response.status,
            headers=response.headers,
            stream=_UpstreamByteStream(response.stream),
            extensions=response.extensions,
        )

    def close(self) -> None:
        self._pool.close()


def build_upstream_client() -> httpx.Client:
    """进程级上游 client（server 持有、server_close 释放）。

    follow_redirects=False（R-O1-2：3xx 语义不变）；trust_env=False（旧
    http.client 直连同构——不读代理环境/ netrc，无隐式出口改道）；
    Accept-Encoding: identity（http.client putrequest 同构——压缩协商面
    不变，桥/记账按未压缩体解析的既定语义不变）。
    """
    return httpx.Client(
        transport=_UpstreamTransport(httpx.Limits(
            max_connections=UPSTREAM_MAX_CONNECTIONS,
            max_keepalive_connections=UPSTREAM_MAX_KEEPALIVE_CONNECTIONS,
            keepalive_expiry=UPSTREAM_KEEPALIVE_EXPIRY_S)),
        follow_redirects=False,
        trust_env=False,
        headers={"Accept-Encoding": "identity"},
        timeout=httpx.Timeout(connect=_CONNECT_REMOTE_S,
                              write=_WRITE_TIMEOUT_S,
                              read=_READ_PRE_COMMIT_S,
                              pool=_POOL_ACQUIRE_S),
    )


_default_client_lock = threading.Lock()
_default_client_instance: httpx.Client | None = None


def _default_client() -> httpx.Client:
    """直呼 forward（单元测试/工具路径）的缺省进程级 client——生产路径由
    server 持有并经 forward(client=...) 注入（server_close 释放）。"""
    global _default_client_instance
    with _default_client_lock:
        if _default_client_instance is None:
            _default_client_instance = build_upstream_client()
        return _default_client_instance


def _classify_transport_error(exc: BaseException) -> tuple[str, bool]:
    """R-O1-3：httpx/httpcore 传输异常 → (phase, timed_out)。

    ConnectError/ConnectTimeout → connect（唯一可重试：零发送确认）；
    写失败/请求构造 → send（重放歧义）；读超时（含池等待，保守不重试）/
    流中断/协议错 → read（其余兜底，R-O1-3）。A-B3 重试集
    （429/502/503 + connect）不受影响。"""
    if isinstance(exc, (httpcore.ConnectTimeout, httpx.ConnectTimeout)):
        return "connect", True
    if isinstance(exc, (httpcore.ConnectError, httpx.ConnectError)):
        return "connect", False
    if isinstance(exc, (httpcore.WriteTimeout, httpx.WriteTimeout)):
        return "send", True
    if isinstance(exc, (httpcore.WriteError, httpx.WriteError)):
        return "send", False
    if isinstance(exc, (httpcore.ReadTimeout, httpx.ReadTimeout)):
        return "read", True
    if isinstance(exc, (httpcore.PoolTimeout, httpx.PoolTimeout)):
        return "read", True  # 其余→read（R-O1-3 兜底；保守不重试）
    if isinstance(exc, (httpcore.LocalProtocolError, httpx.LocalProtocolError)):
        return "send", False  # 请求构造失败（旧 conn.request HTTPException 同位）
    if isinstance(exc, (httpcore.UnsupportedProtocol, httpx.UnsupportedProtocol)):
        return "connect", False  # 目标协议面问题（零发送；scheme 已前置校验）
    return "read", False


_UPSTREAM_ERRORS: tuple[type[BaseException], ...] = tuple(dict.fromkeys((
    # httpcore 1.0.9 无公共基类——五族逐一收口（body 阶段映射 OSError、
    # send 阶段按类分相）；httpx.HTTPError 兜 client 层自有异常。
    httpcore.NetworkError,      # ConnectError/ReadError/WriteError/CloseError
    httpcore.TimeoutException,  # Connect/Read/Write/PoolTimeout
    httpcore.ProtocolError,     # Local/RemoteProtocolError
    httpcore.ProxyError,
    httpcore.UnsupportedProtocol,
    httpx.HTTPError,
)))


def _prune_default_headers(request: httpx.Request,
                           caller_headers: dict[str, str]) -> None:
    """http.client 线上形态保真：缺省 accept/user-agent 仅当调用方未显式
    给出时移除——A-B1：本地/引擎/upstream 直路不带 UA（httpx 缺省 UA 不
    外泄）；云分支由调用方显式携带产品 UA（merge 后存活）。"""
    provided = {str(k).lower() for k in caller_headers}
    for name in ("accept", "user-agent"):
        if name not in provided:
            try:
                del request.headers[name]
            except KeyError:  # pragma: no cover — 缺省头恒在
                pass


def _is_loopback_host(name: str | None) -> bool:
    """回环名判定（server._is_loopback_name 同构：ipaddress 语义，无
    startswith 前缀陷阱）——connect 段回环 2.0/远程 5.0。"""
    if not name:
        return False
    n = str(name).strip("[]")
    if n == "localhost":
        return True
    try:
        import ipaddress
        return ipaddress.ip_address(n).is_loopback
    except ValueError:
        return False


class UpstreamResponse:
    def __init__(self, response: httpx.Response,
                 request: httpx.Request | None = None):
        self._resp = response
        self._request = request
        self._conn = response.stream  # 连接侧句柄（httpx 绑定流）

    @property
    def status(self) -> int:
        return self._resp.status_code

    @property
    def content_type(self) -> str | None:
        return self._resp.headers.get("Content-Type")

    def _close_stream_quietly(self) -> None:
        """关 httpx 响应（连接归还/关闭）但不清引用——iter_chunks finally
        收口与旧实现同形（drain 后调用方仍读 status/content_type 记账）；
        体未读尽 → httpcore 关闭连接，读尽 → 归还池。幂等。"""
        try:
            if self._resp is not None:
                self._resp.close()
        except Exception:  # noqa: BLE001 — 收口失败不影响重试决策
            pass

    def close(self) -> None:
        """显式关闭响应与底层连接并清引用（A-B3 安全评审 M2；二轮：同时关
        self._resp 与 self._conn，丢弃响应后在等待/下轮尝试前不留活引用）。
        httpx 侧：response.close() 触发 httpcore 连接归还/关闭（重试弃置
        响应双关语义保真），finally 双清引用。"""
        try:
            self._close_stream_quietly()
        finally:
            self._resp = None
            self._conn = None
            self._request = None

    def header(self, name: str) -> str | None:
        """块4 T5：单头读取（池动作表捕获 429 Retry-After 用；大小写不敏感）。"""
        return self._resp.headers.get(name)

    def iter_chunks(self, size: int = 8192):
        """逐块读取上游响应；上游中途断流按 EOF 处理（首块已透传，收尾静默）。

        块3 T1（§1.1 首帧早于结束）+ R-O1-2：iter_raw 首帧零缓冲——chunk
        不聚合不拆分，到什么交什么（read1 单次底层读同构，close-delimited
        上游的小首帧即刻交付，TTFT 不失真）。字节透传语义不变（Ruling
        B3-4）：不解压（Content-Encoding 头随编码字节原样）、不重组。
        size 形参保留兼容旧签名（read1 上限）——httpx 路径恒 chunk_size=None
        透传，不用其聚合/拆分。
        body 阶段传输失败按 OSError 上抛（upstream_broken 收口同形）；
        弃流收口竞态（watchdog 已关）静默按 EOF 收场。
        """
        stream = None
        try:
            while True:
                resp = self._resp
                if resp is None:
                    return  # 已被弃流收口（watchdog 弃置）——静默 EOF
                if stream is None:
                    stream = resp.iter_raw()
                try:
                    chunk = next(stream)
                except StopIteration:
                    return
                except httpx.StreamError:
                    return  # 响应被并发关闭（弃流收口）——静默 EOF
                yield chunk
        finally:
            self._close_stream_quietly()


def forward(base_url: str, path: str, body: bytes, headers: dict[str, str],
            timeout: float = 610.0,
            post_commit_idle: float | None = None,
            deadline: float | None = None,
            client: httpx.Client | None = None) -> UpstreamResponse:
    """POST body → 上游，返回未读流式响应（headers 已到 = committed 界面）。

    两段 read 语义（A-B2/R-O1-1）：请求级 read = 池路径 min(remaining,120)
    （直路 120）约束 connect 后 headers 等待；committed 后由
    post_commit_idle（池=max(remaining,300)，直路云=max(610,300)）relax。
    deadline 绝对截止（A-B3 二轮 M3/七波 1）：入口预检 + per-op 钳制 +
    看门狗到点关连 + 迟到处期响应头拒绝，语义逐项保真。
    """
    parsed = urllib.parse.urlsplit(base_url)
    if parsed.scheme not in ("http", "https"):
        raise UpstreamUnreachable(f"unsupported scheme: {parsed.scheme!r}")
    # A-B3 安全评审二轮 M3：pre-response I/O 全程 enforce 同一绝对截止线。
    # httpx 无跨阻塞点累计约束——per-op 超时逐段钳制预算 + 看门狗关连 +
    # headers 到手后复查（迟到处期响应头在切 post-commit idle 前拒绝）。
    # 解析（getaddrinfo）在 connect 超时内——与池路径 A-B2 传导同残差。
    if deadline is not None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise UpstreamUnreachable(
                "pre-response deadline exhausted before connect",
                phase="connect", timed_out=True)
        timeout = min(timeout, remaining)
    cli = client if client is not None else _default_client()
    connect_cap = (_CONNECT_LOOPBACK_S if _is_loopback_host(parsed.hostname)
                   else _CONNECT_REMOTE_S)
    request_timeout = httpx.Timeout(
        connect=min(connect_cap, timeout),
        write=min(_WRITE_TIMEOUT_S, timeout),
        read=min(_READ_PRE_COMMIT_S, timeout),
        pool=_POOL_ACQUIRE_S)
    forward_headers = dict(headers)
    # 连接逐请求关断（0.1.17 http.client 每响应关连同构）：上游存在「未读
    # 请求体即回错误响应」形态（限流边缘/桩上游 429）——keepalive 复用会把
    # 本端已视为读尽的连接在服务端脱帧（残留体被当请求行 → 400）。逐请求
    # 新建使每尝试的传输状态无前置依赖（A-B3 重试面确定性），看门狗注册表
    # 亦必含本次 sock（精确取消不误杀）。连接池仍约束并发（max_connections），
    # keepalive 参数保留为配置面。
    forward_headers.setdefault("Connection", "close")
    # 七波 1：可取消绝对时限 watchdog——渐进式 header 交付（逐秒挤一行、
    # 永不发完）逐 recv 有数据可读、永不触发 per-op 读超时，钳制不可累计
    # 约束；到点从另一线程关连（SHUT_RDWR），阻塞中的 connect/send/read
    # 一律以传输错误收场。响应头到手即刻 cancel（不扰动正常交付）。
    watchdog = None
    if deadline is not None:
        tid = threading.get_ident()
        since = time.monotonic()
        watchdog = threading.Timer(deadline - since, _deadline_kill,
                                   args=(tid, since))
        watchdog.daemon = True
        watchdog.start()
    # T9 收口（安全评审 12 波 #6）：watchdog.cancel 由外层 finally 统一
    # 保证——build/send 失败路径同样取消，timer 不存活至到点空触发。
    try:
        try:
            request = cli.build_request(
                "POST", _upstream_url(parsed, path), content=body,
                headers=forward_headers, timeout=request_timeout)
            _prune_default_headers(request, forward_headers)
        except Exception as exc:  # noqa: BLE001 — 目标/头构造失败 = 零发送
            # 旧实现：畸形 host 在 connect 阶段以 OSError 收场 → phase=connect
            raise UpstreamUnreachable(f"invalid upstream target: {exc}",
                                      phase="connect") from exc
        try:
            # 发送 = connect+write+headers 等待（httpx 单调用）——异常按
            # 类型分相（R-O1-3）；返回即 headers 已到（committed 界面）。
            response = cli.send(request, stream=True)
        except _UPSTREAM_ERRORS as exc:
            phase, timed_out = _classify_transport_error(exc)
            raise UpstreamUnreachable(str(exc), phase=phase,
                                      timed_out=timed_out) from exc
    finally:
        if watchdog is not None:
            watchdog.cancel()
    if deadline is not None and time.monotonic() > deadline:
        # 六波 1：迟到的响应头在切 post-commit idle 前拒绝——pre-response
        # 截止线贯穿到 headers 解析完成（请求可能已执行，不重放）
        _close_response_quietly(response)
        raise UpstreamUnreachable(
            "pre-response deadline expired at response headers",
            phase="send", timed_out=True)
    if post_commit_idle is not None:
        _relax_post_commit_timeout(response, request, post_commit_idle)
    return UpstreamResponse(response, request)


def _upstream_url(parsed, path: str) -> str:
    """请求目标：scheme://host:port + prefix + path（旧 putrequest 目标
    同构——base_url 携带路径前缀时 rstrip 尾斜杠，不产双斜杠）。"""
    prefix = "" if parsed.path in ("", "/") else parsed.path.rstrip("/")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    host = parsed.hostname or ""
    if ":" in host:
        host = f"[{host}]"  # IPv6 字面量
    return f"{parsed.scheme}://{host}:{port}{prefix}{path}"


def _close_response_quietly(response: httpx.Response) -> None:
    try:
        response.close()
    except Exception:  # noqa: BLE001 — 收口失败不影响重试决策
        pass


def apply_post_commit_idle(resp: UpstreamResponse, idle_timeout: float) -> bool:
    """A-B3 安全评审二轮 M3：流式独立 idle 超时仅在最终响应接受后启用
    （重试中段被弃置的响应绝不放松读超时——直路云重试循环在选定拟交付
    响应后调用一次）。"""
    if resp._resp is None:
        return False
    return _relax_post_commit_timeout(resp._resp, resp._request, idle_timeout)


# ---------- A-B2（块6 T9）：传输超时两段语义（IF forwarder.py:184-239 同构） ----------

# committed 后读的本地默认（IF LOCAL_STREAM_IDLE_TIMEOUT=300 同值）。
# 读超时是「任意两次 recv 的最大静默间隔」：池路径把请求级 read 设成
# 「min(剩余预算,120)」后，上游 headers 秒回（committed=True，§6.4 不可
# 重放）+ 大请求 prefill/长推理期静默 > 预算 → 已提交流被截断（2026-11-24
# IF 流截断根因 #42/#41 同构）。committed 后取 max(remaining, idle) 解耦。
LOCAL_STREAM_IDLE_TIMEOUT = 300.0


def effective_post_commit_idle(remaining: float | None,
                               idle_timeout: float | None = None) -> float:
    """committed 后读超时统一取值 = max(remaining, idle)。

    deadline 更长时不得被 idle 常量静默收紧（IF _effective_post_commit_idle
    同构）；idle_timeout 未配置（AF 无 per-provider idle 配置面）→ 本地默认。
    """
    if idle_timeout is None:
        idle_timeout = LOCAL_STREAM_IDLE_TIMEOUT
    if remaining is None:
        return idle_timeout
    return max(float(remaining), idle_timeout)


def _relax_post_commit_timeout(response: httpx.Response,
                               request: httpx.Request | None,
                               idle_timeout: float) -> bool:
    """headers 已到（committed 界面）后把读超时重置为独立 idle——committed
    前的 connect/headers 阶段仍由请求级 read（池=min(remaining,120)/直路
    120）保护。pinned httpcore 1.0.9（R-O1-1）实测形态：

    - 实效载体 = request.extensions["timeout"]["read"] 突变：httpcore body
      读（_receive_response_body）在 body 迭代起点从 request.extensions 取
      read 超时，且 SyncStream.read 逐 recv 以该值 settimeout——单改 sock
      会被下一次读覆盖。extensions 字典经 transport 原样传入 httpcore
      Request（同对象），body 迭代未开始时突变必然生效；
    - R-O1-1 命名的 network_stream 私有 sock（get_extra_info("socket")/
      _sock）同步 settimeout 同值（首个 body 读会以 extensions 值重设，
      与突变值一致）；
    - 任一面拿不到（形状漂移）→ try/except 保请求级超时（不阻断转发；
      relax 失效时 committed 后读取受 min(remaining,120) 钳制——降级形态
      = 旧行为对照缺口，升级 wheel 时按回归钉重验）。
    返回值 = 实效载体（extensions 突变）是否生效。"""
    relaxed = False
    try:
        timeouts = request.extensions.get("timeout")
        if isinstance(timeouts, dict):
            timeouts["read"] = float(idle_timeout)
            relaxed = True
    except Exception:  # noqa: BLE001 — 形状漂移保请求级超时（不阻断转发）
        pass
    try:
        network_stream = response.extensions.get("network_stream")
        sock = None
        if network_stream is not None:
            sock = network_stream.get_extra_info("socket")
            if sock is None:
                sock = getattr(network_stream, "_sock", None)
        if sock is not None:
            sock.settimeout(float(idle_timeout))
    except Exception:  # noqa: BLE001 — 拿不到 sock 保留 extensions 载体
        pass
    return relaxed
