# 上游转发（实施计划 Task 3）：字节透传 + 流式迭代；异常语义收口为 UpstreamUnreachable。
# 块7 O1 S2（0.1.18）：传输层裸 http.client → httpx（#92 §2.1.1）——进程级
# 连接池 Client、四段超时（R-O1-1）、iter_raw 零缓冲透传（R-O1-2）、
# httpx/httpcore 异常→phase 分类（R-O1-3）。A-B3 全套安全语义不变：
# phase 分类/重试集 429+502+503+connect/截止线/丢弃收口/UpstreamResponse
# 生命周期。无 MSG_PEEK 等价物——客户端断连取消信号仍由 server 侧既有
# self.connection 检测（面不在本块改动范围）。
from __future__ import annotations

import hashlib
import httpcore
import httpx
import socket
import ssl
import threading
import time
import urllib.parse
from pathlib import Path

from . import config as config_mod
from . import network_config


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
                 timed_out: bool = False,
                 proxy_error: bool = False,
                 error_kind: str | None = None,
                 egress_stage: str | None = None,
                 proxy_scope: str | None = None,
                 proxy_id: str | None = None):
        super().__init__(detail)
        self.phase = phase
        self.timed_out = timed_out
        self.proxy_error = proxy_error
        self.error_kind = error_kind
        self.egress_stage = egress_stage or error_kind
        self.proxy_scope = proxy_scope
        self.proxy_id = proxy_id

    @property
    def retryable(self) -> bool:
        """重试集：connect（确认零发送）唯一；代理阶段错误与 send/read 不可重放。"""
        return self.phase == "connect" and not self.proxy_error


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


_CURRENT_LEASE_TLS = threading.local()
_LEASE_SEQ_LOCK = threading.Lock()
_LEASE_SEQ = 0


def _next_lease_id() -> int:
    global _LEASE_SEQ
    with _LEASE_SEQ_LOCK:
        _LEASE_SEQ += 1
        return _LEASE_SEQ


def _current_lease_id() -> int:
    return getattr(_CURRENT_LEASE_TLS, "lease_id", 0)


class _WatchedStream:
    """NetworkStream 装饰：新建或池复用连接（含 TLS 升级）注册 sock 进
    per-(tid, lease_id) 注册表，供 deadline 看门狗从另一线程关连取消
    （A-B3 七波 1 同机制：SHUT_RDWR 唤醒阻塞 recv）；AC-28f 跨线程防误杀：
    keepalive 复用时在 read/write 重新绑定当前 (tid, lease_id, ts)，旧请求
    迟到定时器无法误杀新流，而新请求期限仍可准确中断复用连接。"""

    __slots__ = ("_inner", "_tid", "_lease_id", "_ts", "_lock")

    def __init__(self, inner, tid: int, ts: float, lease_id: int | None = None):
        self._inner = inner
        self._tid = tid
        self._lease_id = _current_lease_id() if lease_id is None else lease_id
        self._ts = ts
        self._lock = threading.Lock()
        sock = inner.get_extra_info("socket")
        if sock is not None:
            _deadline_sock_register(tid, sock, ts, self._lease_id)

    def _rebind_current(self) -> None:
        cur_tid = threading.get_ident()
        cur_lease = _current_lease_id()
        with self._lock:
            if cur_tid == self._tid and cur_lease == self._lease_id:
                return
            old_tid, old_lease = self._tid, self._lease_id
            self._tid = cur_tid
            self._lease_id = cur_lease
            self._ts = time.monotonic()
            ts = self._ts
        sock = self._inner.get_extra_info("socket")
        if sock is not None:
            _deadline_sock_unregister(old_tid, sock, old_lease)
            _deadline_sock_register(cur_tid, sock, ts, cur_lease)

    def read(self, max_bytes: int, timeout=None) -> bytes:
        self._rebind_current()
        return self._inner.read(max_bytes, timeout)

    def write(self, buffer: bytes, timeout=None) -> None:
        self._rebind_current()
        self._inner.write(buffer, timeout)

    def start_tls(self, ssl_context, server_hostname=None, timeout=None):
        self._rebind_current()
        inner = self._inner.start_tls(ssl_context=ssl_context,
                                      server_hostname=server_hostname,
                                      timeout=timeout)
        return _WatchedStream(inner, self._tid, self._ts, self._lease_id)  # TLS 换 sock → 重注册

    def close(self) -> None:
        try:
            sock = self._inner.get_extra_info("socket")
            with self._lock:
                tid, lease_id = self._tid, self._lease_id
            _deadline_sock_unregister(tid, sock, lease_id)
        except Exception:  # noqa: BLE001 — 注册表维护失败不影响收口
            pass
        self._inner.close()

    def get_extra_info(self, info: str):
        return self._inner.get_extra_info(info)


class _WatchBackend:
    """httpcore NetworkBackend 装饰（ConnectionPool/HTTPProxy 公开参数注入）：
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


# per-(tid, lease_id) sock 注册表（deadline 看门狗取消通道；AC-28f 跨线程防误杀）。
_DEADLINE_SOCKS: dict[tuple[int, int], tuple] = {}
_DEADLINE_SOCKS_LOCK = threading.Lock()


def _deadline_sock_register(tid: int, sock, ts: float, lease_id: int = 0) -> None:
    with _DEADLINE_SOCKS_LOCK:
        _DEADLINE_SOCKS[(tid, lease_id)] = (sock, ts)


def _deadline_sock_unregister(tid: int, sock, lease_id: int = 0) -> None:
    with _DEADLINE_SOCKS_LOCK:
        entry = _DEADLINE_SOCKS.get((tid, lease_id))
        if entry is not None and entry[0] is sock:
            del _DEADLINE_SOCKS[(tid, lease_id)]


def _deadline_sock_clear(tid: int, lease_id: int) -> None:
    with _DEADLINE_SOCKS_LOCK:
        _DEADLINE_SOCKS.pop((tid, lease_id), None)


def _deadline_kill(tid: int, since: float, lease_id: int = 0) -> None:
    """看门狗到点：shutdown+close 本次尝试的 sock——仅匹配同一 (tid, lease_id) 且 ts >= since。"""
    with _DEADLINE_SOCKS_LOCK:
        entry = _DEADLINE_SOCKS.get((tid, lease_id))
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
    """httpx 传输工厂（Phase 6 N2 扩展）：直连使用 httpcore.ConnectionPool，
    代理使用 httpcore.HTTPProxy；均保留 _WatchBackend、retries=0、零重定向。"""

    def __init__(self, limits: httpx.Limits, *,
                 proxy_url: str | None = None,
                 proxy_auth: tuple[str, str] | None = None,
                 ssl_context: ssl.SSLContext | None = None):
        if proxy_url is not None:
            self._pool = httpcore.HTTPProxy(
                proxy_url=proxy_url,
                proxy_auth=proxy_auth,
                ssl_context=ssl_context,
                max_connections=limits.max_connections,
                max_keepalive_connections=limits.max_keepalive_connections,
                keepalive_expiry=limits.keepalive_expiry,
                retries=0,
                network_backend=_WatchBackend(),
            )
        else:
            self._pool = httpcore.ConnectionPool(
                ssl_context=ssl_context,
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


def build_upstream_client(*,
                          proxy_url: str | None = None,
                          proxy_auth: tuple[str, str] | None = None,
                          ssl_context: ssl.SSLContext | None = None,
                          max_connections: int = UPSTREAM_MAX_CONNECTIONS,
                          max_keepalive_connections: int = UPSTREAM_MAX_KEEPALIVE_CONNECTIONS) -> httpx.Client:
    """进程级上游 client（server / EgressClientRegistry 持有，server_close 释放）。

    follow_redirects=False（R-O1-2：3xx 语义不变）；trust_env=False（显式隔离，
    不读进程隐式环境）；Accept-Encoding: identity（压缩协商面不变）。
    """
    return httpx.Client(
        transport=_UpstreamTransport(
            httpx.Limits(
                max_connections=max_connections,
                max_keepalive_connections=max_keepalive_connections,
                keepalive_expiry=UPSTREAM_KEEPALIVE_EXPIRY_S),
            proxy_url=proxy_url,
            proxy_auth=proxy_auth,
            ssl_context=ssl_context,
        ),
        follow_redirects=False,
        trust_env=False,
        headers={"Accept-Encoding": "identity"},
        timeout=httpx.Timeout(connect=_CONNECT_REMOTE_S,
                              write=_WRITE_TIMEOUT_S,
                              read=_READ_PRE_COMMIT_S,
                              pool=_POOL_ACQUIRE_S),
    )


def _parse_basic_secret(raw: str | None) -> tuple[str, str] | None:
    """解析 proxies/* 秘密槽位（user:password）；绝不打印/回显原文。"""
    if not isinstance(raw, str) or ":" not in raw:
        return None
    user, _, pw = raw.partition(":")
    if not user or "\r" in raw or "\n" in raw:
        return None
    return user, pw


def _strip_hop_by_hop_headers(headers: dict[str, str]) -> dict[str, str]:
    """N2 认证与逐跳头隔离：剥离客户端伪造的 Proxy-Authorization、Proxy-Connection
    与 Connection 列出的逐跳头（代理认证仅由 HTTPProxy 传输层注入）。"""
    conn_tokens: set[str] = set()
    for k, v in headers.items():
        if str(k).lower() == "connection" and isinstance(v, str):
            for tok in v.split(","):
                t = tok.strip().lower()
                if t and t not in ("close", "keep-alive"):
                    conn_tokens.add(t)
    forbidden = conn_tokens | {"proxy-authorization", "proxy-connection"}
    return {k: v for k, v in headers.items() if str(k).lower() not in forbidden}


class _RegistrySlot:
    __slots__ = ("key", "client", "refcount", "draining", "last_used")

    def __init__(self, key: tuple, client: httpx.Client):
        self.key = key
        self.client = client
        self.refcount = 0
        self.draining = False
        self.last_used = time.monotonic()


class ClientLease:
    """单次请求的传输租约：绑定全局连接预算与池引用计数，release 严格幂等。"""

    def __init__(self, registry: "EgressClientRegistry", slot: _RegistrySlot, lease_id: int):
        self._registry = registry
        self._slot = slot
        self.lease_id = lease_id
        self._released = False
        self._lock = threading.Lock()

    @property
    def client(self) -> httpx.Client:
        return self._slot.client

    def release(self) -> None:
        with self._lock:
            if self._released:
                return
            self._released = True
        self._registry._release_slot(self._slot)


class EgressClientRegistry:
    """Phase 6 N2 进程级出口传输注册表（全局并发上限 + 代际隔离 + 排空关闭）。

    不变量：
      - 所有代、所有代理/直连池共用同一总并发预算 max_connections（不按代理倍增）；
      - 池键仅含脱敏哈希摘要，绝不含凭据明文；
      - 等预算与网络 I/O 绝不持有注册表写锁；
      - 旧代只标 draining，待在途租约全部归还后自动物理关闭。
    """

    def __init__(self, root: Path, *,
                 max_connections: int = UPSTREAM_MAX_CONNECTIONS,
                 max_keepalive_connections: int = UPSTREAM_MAX_KEEPALIVE_CONNECTIONS,
                 max_idle_pools: int = 16):
        self._root = Path(root)
        self._max_connections = max(1, int(max_connections))
        self._max_keepalive = max(1, int(max_keepalive_connections))
        self._max_idle_pools = max(2, int(max_idle_pools))
        self._lock = threading.Lock()
        self._budget_cv = threading.Condition(self._lock)
        self._active_leases = 0
        self._lease_seq = 0
        self._slots: dict[tuple, _RegistrySlot] = {}
        self._draining_slots: list[_RegistrySlot] = []
        self._closed = False

    @property
    def active_leases(self) -> int:
        with self._lock:
            return self._active_leases

    @property
    def pool_count(self) -> int:
        with self._lock:
            return len(self._slots)

    def _build_ssl_context(self, ca_bundle: str | None) -> tuple[ssl.SSLContext | None, str]:
        if ca_bundle is None:
            return None, ""
        ok, ca_path, err = network_config.resolve_ca_bundle_path(self._root, ca_bundle)
        if not ok or ca_path is None:
            raise UpstreamUnreachable(
                err or "invalid_ca_bundle",
                phase="connect", proxy_error=True, error_kind=err or "invalid_ca_bundle",
            )
        raw_bytes = ca_path.read_bytes()
        digest = hashlib.sha256(raw_bytes).hexdigest()[:16]
        ctx = ssl.create_default_context()
        ctx.load_verify_locations(cafile=str(ca_path))
        return ctx, digest

    def _resolve_proxy_auth(self, credential_ref: str | None) -> tuple[tuple[str, str] | None, str]:
        if credential_ref is None:
            return None, ""
        raw = config_mod.read_secret(self._root, credential_ref)
        parsed = _parse_basic_secret(raw)
        if parsed is None:
            raise UpstreamUnreachable(
                "invalid_proxy_credential",
                phase="connect", proxy_error=True, error_kind="invalid_proxy_credential",
            )
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
        return parsed, digest

    def acquire_lease(self, decision, *,
                      timeout: float = _POOL_ACQUIRE_S,
                      deadline: float | None = None) -> ClientLease:
        if decision.route == "blocked":
            raise UpstreamUnreachable(
                decision.reason,
                phase="connect", proxy_error=True, error_kind=decision.reason,
            )
        # 在拿锁之前先做纯本地凭据/CA 解析，锁内零文件 I/O
        is_proxy = decision.route == "proxy"
        proxy_url = decision.proxy_uri if is_proxy else None
        proxy_auth, cred_digest = (
            self._resolve_proxy_auth(decision.credential_ref)
            if is_proxy else (None, "")
        )
        ssl_ctx, ca_digest = (
            self._build_ssl_context(decision.ca_bundle)
            if is_proxy else (None, "")
        )
        slot_key = (
            decision.route,
            proxy_url or "",
            cred_digest,
            ca_digest,
            decision.revision,
        )

        # 等全局连接预算（支持剩余截止时间）
        wait_limit = float(timeout)
        if deadline is not None:
            wait_limit = min(wait_limit, deadline - time.monotonic())
        if wait_limit <= 0:
            raise UpstreamUnreachable(
                "connection budget exhausted",
                phase="connect", timed_out=True, proxy_error=is_proxy,
                error_kind="pool_budget_timeout",
            )
        end_at = time.monotonic() + wait_limit

        to_close: list[httpx.Client] = []
        with self._budget_cv:
            while self._active_leases >= self._max_connections and not self._closed:
                rem = end_at - time.monotonic()
                if rem <= 0:
                    raise UpstreamUnreachable(
                        "connection budget timeout",
                        phase="connect", timed_out=True, proxy_error=is_proxy,
                        error_kind="pool_budget_timeout",
                    )
                self._budget_cv.wait(timeout=rem)
            if self._closed:
                raise UpstreamUnreachable(
                    "egress registry closed",
                    phase="connect", proxy_error=is_proxy, error_kind="registry_closed",
                )
            slot = self._slots.get(slot_key)
            if slot is None:
                # 新建槽位（同类旧代标记 draining，待在途结束后关闭）
                for old_k, old_s in list(self._slots.items()):
                    if old_k[0] == slot_key[0] and old_k[4] < slot_key[4]:
                        old_s.draining = True
                        del self._slots[old_k]
                        if old_s.refcount == 0:
                            to_close.append(old_s.client)
                        else:
                            self._draining_slots.append(old_s)
                cli = build_upstream_client(
                    proxy_url=proxy_url,
                    proxy_auth=proxy_auth,
                    ssl_context=ssl_ctx,
                    max_connections=self._max_connections,
                    max_keepalive_connections=min(self._max_keepalive, self._max_connections),
                )
                slot = _RegistrySlot(slot_key, cli)
                self._slots[slot_key] = slot
                # 控制空闲池总数
                if len(self._slots) > self._max_idle_pools:
                    idle_victims = sorted(
                        (s for k, s in self._slots.items() if k != slot_key and s.refcount == 0),
                        key=lambda s: s.last_used,
                    )
                    for vic in idle_victims[: len(self._slots) - self._max_idle_pools]:
                        self._slots.pop(vic.key, None)
                        to_close.append(vic.client)
            slot.refcount += 1
            slot.last_used = time.monotonic()
            self._active_leases += 1
            lease = ClientLease(self, slot, _next_lease_id())

        for cli in to_close:
            try:
                cli.close()
            except Exception:
                pass
        return lease

    def _release_slot(self, slot: _RegistrySlot) -> None:
        close_client = None
        with self._budget_cv:
            slot.refcount = max(0, slot.refcount - 1)
            slot.last_used = time.monotonic()
            self._active_leases = max(0, self._active_leases - 1)
            if slot.draining and slot.refcount == 0:
                try:
                    self._draining_slots.remove(slot)
                except ValueError:
                    pass
                close_client = slot.client
            self._budget_cv.notify()
        if close_client is not None:
            try:
                close_client.close()
            except Exception:
                pass

    def close_all(self) -> None:
        clients: list[httpx.Client] = []
        with self._budget_cv:
            self._closed = True
            for s in self._slots.values():
                s.draining = True
                clients.append(s.client)
            self._slots.clear()
            for s in self._draining_slots:
                clients.append(s.client)
            self._draining_slots.clear()
            self._budget_cv.notify_all()
        for c in clients:
            try:
                c.close()
            except Exception:
                pass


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
                 request: httpx.Request | None = None,
                 lease: ClientLease | None = None,
                 egress_stage: str = "upstream"):
        self._resp = response
        self._request = request
        self._conn = response.stream  # 连接侧句柄（httpx 绑定流）
        self._lease = lease
        self.egress_stage = egress_stage

    @property
    def status(self) -> int:
        return self._resp.status_code

    @property
    def content_type(self) -> str | None:
        return self._resp.headers.get("Content-Type")

    def _release_lease_quietly(self) -> None:
        lease = self._lease
        if lease is not None:
            self._lease = None
            try:
                lease.release()
            except Exception:  # noqa: BLE001 — 租约归还失败不影响收口
                pass

    def _close_stream_quietly(self) -> None:
        """关 httpx 响应（连接归还/关闭）但不清引用——iter_chunks finally
        收口与旧实现同形（drain 后调用方仍读 status/content_type 记账）；
        体未读尽 → httpcore 关闭连接，读尽 → 归还池。幂等。"""
        try:
            if self._resp is not None:
                self._resp.close()
        except Exception:  # noqa: BLE001 — 收口失败不影响重试决策
            pass
        finally:
            self._release_lease_quietly()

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


def _has_ssl_cause(exc: BaseException) -> bool:
    cur: BaseException | None = exc
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ssl.SSLError):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _make_proxy_trace(scheme: str):
    """基于 httpcore 公开 trace 扩展收集结构化阶段证据（严禁靠异常文本猜测 407）。"""
    state: dict[str, object] = {
        "in_start_tls": False,
        "tls_done": False,
        "connect_status": None,
    }

    def _trace(event_name: str, info: dict) -> None:
        if event_name.endswith(".start_tls.started"):
            state["in_start_tls"] = True
        elif event_name.endswith(".start_tls.complete"):
            state["in_start_tls"] = False
            state["tls_done"] = True
        elif (scheme == "https"
              and not state["tls_done"]
              and event_name.endswith(".receive_response_headers.complete")):
            rv = info.get("return_value")
            if isinstance(rv, tuple) and len(rv) >= 2 and isinstance(rv[1], int):
                state["connect_status"] = rv[1]

    return state, _trace


def _classify_proxy_exception(exc: BaseException, *,
                              via_proxy: bool,
                              scheme: str,
                              trace_state: dict[str, object],
                              proxy_id: str | None) -> UpstreamUnreachable:
    """N3 精确阶段归属（AC-29a/b/e）：
      - CONNECT 状态来自结构化 trace（仅 407→proxy_auth / 403→proxy_denied[target]），
        缺失或无可靠状态时一律回退通用 proxy_handshake（禁靠不稳定字符串推测）；
      - 已建立隧道后的 start_tls 阶段或 ssl.SSLError → target_tls（target 作用域）；
      - 代理 TCP 连接失败 → proxy_connect（proxy 作用域）。
    """
    if isinstance(exc, (httpcore.ProxyError, httpx.ProxyError)):
        cstatus = trace_state.get("connect_status")
        if cstatus == 407:
            return UpstreamUnreachable(
                "proxy_auth_required",
                phase="connect", timed_out=False, proxy_error=True,
                error_kind="proxy_auth", egress_stage="proxy_auth",
                proxy_scope="proxy", proxy_id=proxy_id,
            )
        if cstatus == 403:
            return UpstreamUnreachable(
                "proxy_denied",
                phase="connect", timed_out=False, proxy_error=True,
                error_kind="proxy_denied", egress_stage="proxy_denied",
                proxy_scope="target", proxy_id=proxy_id,
            )
        return UpstreamUnreachable(
            "proxy_handshake_failed",
            phase="connect", timed_out=False, proxy_error=True,
            error_kind="proxy_handshake", egress_stage="proxy_handshake",
            proxy_scope="proxy", proxy_id=proxy_id,
        )
    phase, timed_out = _classify_transport_error(exc)
    if via_proxy and scheme == "https" and (trace_state.get("in_start_tls") or _has_ssl_cause(exc)):
        return UpstreamUnreachable(
            "target_tls_failed",
            phase="connect", timed_out=timed_out, proxy_error=True,
            error_kind="target_tls", egress_stage="target_tls",
            proxy_scope="target", proxy_id=proxy_id,
        )
    is_pxy_err = via_proxy and phase == "connect"
    detail = ("proxy_connect_failed" if is_pxy_err else str(exc))
    return UpstreamUnreachable(
        detail, phase=phase, timed_out=timed_out,
        proxy_error=is_pxy_err,
        error_kind=("proxy_connect" if is_pxy_err else None),
        egress_stage=("proxy_connect" if is_pxy_err else None),
        proxy_scope=("proxy" if is_pxy_err else None),
        proxy_id=(proxy_id if is_pxy_err else None),
    )


def forward(base_url: str, path: str, body: bytes, headers: dict[str, str],
            timeout: float = 610.0,
            post_commit_idle: float | None = None,
            deadline: float | None = None,
            client: httpx.Client | None = None,
            *,
            _lease: ClientLease | None = None,
            _via_proxy: bool = False,
            _proxy_id: str | None = None) -> UpstreamResponse:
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
    if deadline is not None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise UpstreamUnreachable(
                "pre-response deadline exhausted before connect",
                phase="connect", timed_out=True, proxy_error=_via_proxy,
                error_kind=("proxy_connect" if _via_proxy else None),
                egress_stage=("proxy_connect" if _via_proxy else None),
                proxy_scope=("proxy" if _via_proxy else None),
                proxy_id=(_proxy_id if _via_proxy else None))
        timeout = min(timeout, remaining)
    cli = client if client is not None else _default_client()
    connect_cap = (_CONNECT_LOOPBACK_S if _is_loopback_host(parsed.hostname)
                   else _CONNECT_REMOTE_S)
    request_timeout = httpx.Timeout(
        connect=min(connect_cap, timeout),
        write=min(_WRITE_TIMEOUT_S, timeout),
        read=min(_READ_PRE_COMMIT_S, timeout),
        pool=_POOL_ACQUIRE_S)
    forward_headers = _strip_hop_by_hop_headers(dict(headers))
    forward_headers.setdefault("Connection", "close")
    lease_id = _lease.lease_id if _lease is not None else _next_lease_id()
    prev_lease_id = getattr(_CURRENT_LEASE_TLS, "lease_id", 0)
    _CURRENT_LEASE_TLS.lease_id = lease_id
    cur_tid = threading.get_ident()
    trace_state, trace_cb = _make_proxy_trace(parsed.scheme)
    watchdog = None
    if deadline is not None:
        since = time.monotonic()
        watchdog = threading.Timer(deadline - since, _deadline_kill,
                                   args=(cur_tid, since, lease_id))
        watchdog.daemon = True
        watchdog.start()
    try:
        try:
            extensions = {"trace": trace_cb} if _via_proxy else None
            request = cli.build_request(
                "POST", _upstream_url(parsed, path), content=body,
                headers=forward_headers, timeout=request_timeout,
                extensions=extensions)
            _prune_default_headers(request, forward_headers)
        except Exception as exc:  # noqa: BLE001 — 目标/头构造失败 = 零发送
            raise UpstreamUnreachable(f"invalid upstream target: {exc}",
                                      phase="connect",
                                      proxy_error=_via_proxy,
                                      proxy_id=_proxy_id) from exc
        try:
            response = cli.send(request, stream=True)
        except _UPSTREAM_ERRORS as exc:
            raise _classify_proxy_exception(
                exc, via_proxy=_via_proxy, scheme=parsed.scheme,
                trace_state=trace_state, proxy_id=_proxy_id,
            ) from exc
    finally:
        _CURRENT_LEASE_TLS.lease_id = prev_lease_id
        _deadline_sock_clear(cur_tid, lease_id)
        if watchdog is not None:
            watchdog.cancel()
    # N3 HTTP 正向代理 407：严禁透传 Proxy-Authenticate 或当作模型 407，按代理认证失败收口
    if _via_proxy and parsed.scheme == "http" and response.status_code == 407:
        _close_response_quietly(response)
        raise UpstreamUnreachable(
            "proxy_auth_required",
            phase="connect", timed_out=False, proxy_error=True,
            error_kind="proxy_auth", egress_stage="proxy_auth",
            proxy_scope="proxy", proxy_id=_proxy_id,
        )
    if deadline is not None and time.monotonic() > deadline:
        _close_response_quietly(response)
        raise UpstreamUnreachable(
            "pre-response deadline expired at response headers",
            phase="send", timed_out=True, proxy_error=_via_proxy,
            proxy_id=_proxy_id)
    if post_commit_idle is not None:
        _relax_post_commit_timeout(response, request, post_commit_idle)
    # N3 归属：HTTP 明文正向代理的 502/503/504 来源不可证（代理或源站均可能产生）→ ambiguous；
    # HTTPS 隧道 TLS 建立后或直连响应均为已证实上游响应 → upstream。
    eg_stage = (
        "ambiguous"
        if (_via_proxy and parsed.scheme == "http" and response.status_code in (502, 503, 504))
        else "upstream"
    )
    return UpstreamResponse(response, request, lease=_lease, egress_stage=eg_stage)


def forward_with_egress(base_url: str, path: str, body: bytes, headers: dict[str, str],
                        *,
                        decision,
                        registry: EgressClientRegistry,
                        timeout: float = 610.0,
                        post_commit_idle: float | None = None,
                        deadline: float | None = None) -> UpstreamResponse:
    """Phase 6 N2/N3 出口受控转发：按 EgressDecision 取租约、剥离客户端逐跳头并转交 forward。"""
    if decision.route == "blocked":
        raise UpstreamUnreachable(
            decision.reason, phase="connect",
            proxy_error=True, error_kind=decision.reason,
            egress_stage="policy", proxy_scope="target",
        )
    lease = registry.acquire_lease(
        decision,
        timeout=min(_POOL_ACQUIRE_S, timeout),
        deadline=deadline,
    )
    try:
        return forward(
            base_url, path, body, headers,
            timeout=timeout,
            post_commit_idle=post_commit_idle,
            deadline=deadline,
            client=lease.client,
            _lease=lease,
            _via_proxy=(decision.route == "proxy"),
            _proxy_id=getattr(decision, "proxy_id", None),
        )
    except Exception:
        lease.release()
        raise


def request_with_egress(method: str, url: str, *,
                        headers: dict[str, str] | None = None,
                        content: bytes | None = None,
                        data: dict[str, str] | None = None,
                        decision,
                        registry: EgressClientRegistry,
                        timeout: float = 30.0,
                        max_bytes: int = 2 * 1024 * 1024) -> tuple[int, bytes, dict[str, str]]:
    """Phase 6 N3 辅助远端受控请求（cloud probe/discover、OAuth、quota 共用）：
    统一经 EgressClientRegistry 租约发送，保留无重定向、大小上限、脱敏归因与租约归还。"""
    if decision.route == "blocked":
        raise UpstreamUnreachable(
            decision.reason, phase="connect",
            proxy_error=True, error_kind=decision.reason,
            egress_stage="policy", proxy_scope="target",
        )
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https"):
        raise UpstreamUnreachable(f"unsupported scheme: {parsed.scheme!r}")
    via_proxy = (decision.route == "proxy")
    proxy_id = getattr(decision, "proxy_id", None)
    lease = registry.acquire_lease(decision, timeout=min(_POOL_ACQUIRE_S, timeout))
    trace_state, trace_cb = _make_proxy_trace(parsed.scheme)
    req_headers = _strip_hop_by_hop_headers(dict(headers or {}))
    req_headers.setdefault("Connection", "close")
    request_timeout = httpx.Timeout(
        connect=min(_CONNECT_LOOPBACK_S if _is_loopback_host(parsed.hostname) else _CONNECT_REMOTE_S, timeout),
        write=min(_WRITE_TIMEOUT_S, timeout),
        read=timeout,
        pool=min(_POOL_ACQUIRE_S, timeout),
    )
    prev_lease_id = getattr(_CURRENT_LEASE_TLS, "lease_id", 0)
    _CURRENT_LEASE_TLS.lease_id = lease.lease_id
    cur_tid = threading.get_ident()
    try:
        extensions = {"trace": trace_cb} if via_proxy else None
        req = lease.client.build_request(
            method.upper(), url,
            headers=req_headers,
            content=content,
            data=data,
            timeout=request_timeout,
            extensions=extensions,
        )
        try:
            resp = lease.client.send(req, stream=True)
        except _UPSTREAM_ERRORS as exc:
            raise _classify_proxy_exception(
                exc, via_proxy=via_proxy, scheme=parsed.scheme,
                trace_state=trace_state, proxy_id=proxy_id,
            ) from exc
        try:
            if via_proxy and parsed.scheme == "http" and resp.status_code == 407:
                raise UpstreamUnreachable(
                    "proxy_auth_required",
                    phase="connect", timed_out=False, proxy_error=True,
                    error_kind="proxy_auth", egress_stage="proxy_auth",
                    proxy_scope="proxy", proxy_id=proxy_id,
                )
            buf = bytearray()
            for chunk in resp.iter_raw():
                if len(buf) + len(chunk) > max_bytes:
                    buf += chunk[: max(0, max_bytes - len(buf))]
                    break
                buf += chunk
            out_headers = {str(k).lower(): str(v) for k, v in resp.headers.items()}
            return int(resp.status_code), bytes(buf), out_headers
        finally:
            _close_response_quietly(resp)
    finally:
        _CURRENT_LEASE_TLS.lease_id = prev_lease_id
        _deadline_sock_clear(cur_tid, lease.lease_id)
        lease.release()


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
