# 网关 HTTP 面（实施计划 Task 3）：管理 API（CAS）+ 双协议推理代理 + 请求日志查询。
# 语义契约：401 invalid_api_key / 404 no_route / 400 invalid_json|invalid_config /
# 409 revision_conflict / 502 upstream_unreachable；代理响应统一 close-delimited 字节透传。
from __future__ import annotations

import email.utils
import fnmatch
import json
import os
import platform
import re
import secrets
import shutil
import socket
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import __version__, config, pricing, proxy
from .config import _fabric_namespace_conflicts
from .pools_http import (  # P0-3 T4：池域搬移（mixin+符号回流）
    CHAT_COMPLETIONS,
    PoolsHandlersMixin,
    _ROUTE_READY_BUDGET_S,
    _profile_ingress_allows,
    _POOL_ANTHROPIC_ERROR_TYPES,
    _POOL_COOLDOWNS,
    _POOL_ERROR_STATUS,
    _POOL_RETRY_AFTER_S,
    _POOL_UPSTREAM_STATUS_TYPES,
    _affected_pools_for_models,
    _pool_no_eligible_message,
)

# 0.1.41 T2（工作单 39cc）：Responses 转换族自 responses.py 直导
#（parity-only 迁出；server 面 re-export 供 test_responses_adapter 兼容）。
from .responses import (
    ChatSseToResponses,
    ResponsesSseChain,
    responses_state_reject,
    _responses_error_envelope,
    _responses_count,
    _responses_message_to_chat,
    responses_to_chat,
    chat_usage_to_responses,
    _responses_status_of,
    _new_responses_id,
    chat_to_responses,
)
from .engine_handlers import (  # Q12 T1 第 3 步：引擎/能力包域搬移
    EngineHandlersMixin,
    _packs_status_record,
    _validate_engines,
)
from .security_handlers import (  # Q12 T1 第 2 步：鉴权/密钥/导入域搬移
    SecurityHandlersMixin,
)
from .config_handlers import (  # Q12 T1：配置域搬移（mixin+校验器回流）
    ConfigHandlersMixin,
    ImportPreviewStore,
    _extract_profile_key_channel,
    _key_effective,
    _parse_expires_at,
    _valid_key_name,
    _validate_bindings,
    _validate_keys,
    _validate_profiles,
    apply_request,
    preview_compute,
    preview_parse,
    restore_request,
    status_request,
)
from .cloud_handlers import (  # P0-3 T3：云端域搬移（mixin+符号回流）
    ANTHROPIC_MESSAGES,
    CloudHandlersMixin,
    CLOUD_BACKOFF_BASE_S,
    CLOUD_BACKOFF_MAX_S,
    CLOUD_DIRECT_RETRIES,
    CLOUD_RETRY_WINDOW_S,
    CLOUD_USER_AGENT,
    _CloudHttpError,
    _anthropic_messages_path,
    _cloud_probe_model,
    _cloud_provider_model,
    _openai_chat_path,
    _split_source_address,
)
from . import cloud as cloud_mod
from . import device as device_mod
from . import egress_policy
from . import network_handlers
from . import oauth as oauth_mod
from . import quota as quota_mod
from . import pools as pools_mod
from . import engines as engine_mod
from . import scene_ops as scene_ops_mod
from . import observability as obs
from . import packs as packs_mod
from . import deploy_wizard as deploy_wizard_mod
from . import health as health_mod
from . import importer as importer_mod
from . import translate as translate_mod
from . import anthropic_reverse
from .anthropic_sanitize import native_messages_bytes

# 终审 C2：CAS 只序列化 JSON revision，secrets 槽位写/孤儿清理在其后——并发
# 管理写可交错出「两请求均 200、槽位值与已提交 digest 不一致」。admin 写全部
# 发生在本进程：进程内互斥把「CAS + 槽位写 + 清理」整体串行化（槽位写相对
# 其他管理写原子），恢复不变量 = 槽位值恒与最后一次成功提交的 digest 一致。
_ADMIN_WRITE_LOCK = threading.Lock()
from .observability import AnomalyCollector
from .requestlog import RequestLog
from . import upgrade, upgrade_discovery

RESPONSES = "/v1/responses"
INFERENCE_PATHS = (CHAT_COMPLETIONS, ANTHROPIC_MESSAGES, RESPONSES)
# S4 入口 2（#92 §2.1.3）：模型池同端口路径前缀入口——/pool/<pool_name>/v1/
# {chat/completions,messages,models}。<pool_name> 段非空且不含 '/'，派发处
# 字面归一 fabric-<pool_name>（路由归一不是写——fabric- 前缀写禁仍指 admin
# 写面，评审 I3 语义不变）。
_POOL_ENTRY_RE = re.compile(
    r"^/pool/([^/]+)/v1/(chat/completions|messages|models)$")

# U3 · T-08：升级任务 ID 形（bin 执行器侧 16 位 hex 摘要切片）——读面拼
# 路径前先验形，杜绝目录穿越。
_JOB_ID_RE = re.compile(r"^[0-9a-f]{16}$")



# S3e-2（安全评审六批 #2）：/api/requests 受限行显式白名单——身份字段
# （model/upstream/provider/key_name）与原始 pool_summary 留在 detail 门内；
# 保留面 = 行骨架计数（ts/route/status/耗时/字节/TTFT/tokens；error 为
# C1 固定码面，不含身份标签）。
_REQUESTS_ROW_SAFE_FIELDS = frozenset({
    "ts", "route", "status", "duration_ms", "request_bytes",
    "response_bytes", "error", "ttft_ms", "tokens_in",
    "tokens_in_cached", "tokens_out",
    # 0.1.41 T3/Q38-7：direction 记账枚举（chat/anthropic/responses_native/
    # responses_bridge）——固定枚举非身份字段，受限面同样可见。
    "direction",
    # R3 · T-15（0.1.56）：行 id（关联号）——跳转主键，非身份字段；受限面
    # 保留使骨架行仍可被定位/引用。
    "id"})

# A-B1（块6 T9，bridge-packs D3-6）：云出站显式 User-Agent（IF
# forwarder.py:33-36 同构——缺 UA 被云入口边缘 CDN 判客户端签名封禁
# 403/1010，urllib/http.client 缺省不发 UA 或发解释器签名）。仅云分支携带
#（直路云分支 + 池云候选）；本地/引擎/upstream 直路不带（IF local 分支
# 无 UA 同构）。值 = 产品标识 + 版本号，不含版本号以外可识别主机信息
#（fixture 脱敏口径）。

# A-B3（块6 T9，R-T9-1）：直路云分支同目标重试 + 指数退避（IF
# forwarder.py:427-467 CCR 同构；裁决：3 次重试 0.5/1/2s——故障窗直路
# 延迟上限 +3.5s）。重试态 = 429/5xx/连接错（UpstreamUnreachable）；
# 429 带 Retry-After 按其等待（复用 pools.parse_retry_after，0..3600
# 钳制同源，不复制实现）。本地/引擎/upstream 直路不重试（IF 同构：本地
# 重试链是另一套，AF 已按池语义处理——池路径走 run_attempts 动作表）。
# 直路传输预算（proxy.forward 既有缺省 610s 显式化）：块7 O1 S2 后为
# per-op 钳制预算（connect 5/回环 2、write 30、read 120 逐段 min 预算），
# committed 后 post-commit idle 取 max(610, 300)=610
# ——直路流式语义与单次尝试时代逐字节一致（A-B3 安全评审 M1 同词汇传导）。
_DIRECT_PRE_COMMIT_TIMEOUT_S = 610.0
# A-B3 安全评审 M1：直路云重试单集 pre-response 截止窗（=直路传输预算）——
# 旧实现最坏 4×610s 尝试 + 3×无界 Retry-After 等待完全不受控。
# 六波 5/七波 4：终态桥接错误体墙钟上限（字节限 64KB 见 _bridge_json_response）；
# 可取消 watchdog 到点关连，读取阻塞中亦收口。
_ERR_BODY_WALL_CLOCK_S = 5.0


# ── 0.1.19 S2 无状态 /v1/responses 入站适配（#92 §2.2.1）──────────────────
# R-O2-2：0.1.19 无原生 responses 目标（native_responses 声明字段预留，
# Q38/0.1.40 起激活——评审 Q38-2 定名对齐契约）——
# 一律映射至内部 Chat Completions 调用，复用既有转发/池选/桥路面；出站按
# Responses 形还原（非流式 response 对象 / 流式 response.* 标准 SSE 事件流）。
# 状态门禁 fail-closed：网关绝不建会话状态库，非空 previous_response_id →
# 400 unsupported_stateful_response。以下为纯映射函数/转换机，接线见
# _handle_inference（路径入口）与 _bridge_json_response/_bridge_sse_pump
# （出站两形态）。




























def _cloud_backoff(attempt: int) -> float:
    """CCR 风格指数退避：base * 2^attempt，钳到 max（IF config.py:1059 同构）。"""
    return min(CLOUD_BACKOFF_MAX_S, CLOUD_BACKOFF_BASE_S * (2 ** attempt))


def _cloud_retryable_status(status: int) -> bool:
    """R-T9-1 重试态（六波 2 精化 + 七波 2 保守收窄）：**429/502/503**。

    业务副作用显式化（与 ledger R-T9-1 精化行互指）：本面被重放的是
    LLM 推理请求（计费型），并非登记型副作用——之所以对下列状态自动
    重试，依据是状态语义本身构成「未执行」证据：
      429 = 上游准入限流拒绝（业务逻辑未启动）；
      502/503 = 上游网关/基础设施连接级拒绝（未达业务层）。
    504 移除（七波 2）：网关等后端超时——后端可能已执行（重放歧义，
    保守方向优先）；500 = 应用中途失败信号，不重试（六波 2）。
    0.1.17 无 provider 幂等键/未执行保证；如未来引入幂等键可重开 504。"""
    return status in (429, 502, 503)


def _retry_after_canonical(raw):
    """六波 3/4 + 七波 3：Retry-After 差分校验——只取一个头值；**HTTP-date
    文法单独校验**（date 内空格合法——拒严格控制字符（<0x20）与 DEL，
    续行折叠残留（换行/制表属控制字符）随之拒绝）；delay-seconds 整数
    解析（不走 float，无溢出面；负值/带符号/小数/内嵌空格按畸形处理）。

    返回 (canonical, wait) 或 None（缺失/畸形）：
      canonical = 规范形（ASCII 十进制或**原样规范 date**——不换算成秒数
      丢精度），供终态透传客户端（保留 provider 实际冷却——不代换内部
      上限、不透传原始脏值）；
      wait      = 重试判定用实际剩余冷却（date 为完整剩余区间，秒数形为
      整数值；可能超内部上限：内部不重试，仍保留给客户端——「有效但超
      上限」与「缺失/畸形」两态分立）。"""
    if not raw:
        return None
    text = str(raw).strip()
    # 七波 3：只拒严格控制字符与 DEL（<0x20 / 0x7F）——HTTP-date 内空格
    # （0x20）合法；换行/制表（折叠残留）属控制字符随之拒绝
    if not text or any(ord(c) < 0x20 or ord(c) == 0x7F for c in text):
        return None
    if text.isdigit():
        # delay-seconds：整数解析（RFC 7231 delta-seconds 为非负整数）
        try:
            seconds = int(text)
        except ValueError:
            return None
        return str(seconds), seconds
    # HTTP-date 形（RFC 7231 IMF-fixdate；解析失败 → 畸形）
    try:
        dt = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    # 重试判定用完整剩余区间（不向零取整——宁可多等不过早重打）
    wait = max((dt - datetime.now(timezone.utc)).total_seconds(), 0.0)
    return email.utils.formatdate(dt.timestamp(), usegmt=True), wait






# ---------- 块7 O1 S5（D4 对等模型源，#92 §2.2.2）：<source>/<model> 显式寻址 ----------

# S5b #6：请求时 readiness 总预算（classify+状态检查+TCP+HTTP 探测合计的
# 单一 monotonic 截止窗——拖死引擎不拖请求，超时=未就绪）。








# ---------- A-PS1/A-PS2（块6 T9）：池错误契约（IF dispatch.py@35aeb10:47-58,
# 249-256,373-392 _ERROR_CONTRACT/_ANTHROPIC_CONTRACT 同构）。unknown_pool
# AF=400 为 D5 在案有意差异（IF=404）；no_compatible_target 归位 400（请求
# 形状/协议对该池结构性无解），不随 select 错误一律 503。----------

# 动作表终态（非回退类上游错误终止）→ Anthropic error type（IF
# _ANTHROPIC_STATUS_TYPE 同构）




class GatewayServer(ThreadingHTTPServer):
    # SO_REUSEADDR：POSIX 允许停启后立即重绑 TIME_WAIT 同口，活监听仍报错（exit 3）；
    # Windows 上 SO_REUSEADDR 允许双进程抢绑同一活监听口，必须禁用并设 SO_EXCLUSIVEADDRUSE（AC-32a）。
    allow_reuse_address = (sys.platform != "win32")
    daemon_threads = True
    health = None  # UpstreamHealthMonitor（make_server 注入并启动）
    idle_reaper = None  # EngineIdleReaper（S9：make_server 注入并启动）
    engine_health_monitor = None  # EngineHealthMonitor（S7：make_server 注入并启动）
    http_client = None  # 进程级上游 httpx.Client（make_server 注入，块7 O1 S2）
    egress_registry = None  # Phase 6 N2：进程级出口传输注册表（代理+直连租约池）

    def __init__(self, *args, **kwargs):
        self._drain_lock = threading.Lock()
        self._draining = False
        self._in_flight = 0
        self._drained_ev = threading.Event()
        self._drained_ev.set()
        super().__init__(*args, **kwargs)

    def server_bind(self):
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def begin_drain(self) -> None:
        with self._drain_lock:
            self._draining = True

    def is_draining(self) -> bool:
        with self._drain_lock:
            return self._draining

    def in_flight_count(self) -> int:
        with self._drain_lock:
            return self._in_flight

    def enter_request(self) -> bool:
        with self._drain_lock:
            if self._draining:
                return False
            self._in_flight += 1
            self._drained_ev.clear()
            return True

    def leave_request(self) -> None:
        with self._drain_lock:
            self._in_flight = max(0, self._in_flight - 1)
            if self._in_flight == 0:
                self._drained_ev.set()

    def wait_drained(self, timeout: float = 5.0) -> bool:
        return self._drained_ev.wait(timeout=max(0.0, float(timeout)))

    def server_close(self):
        if self.health is not None:
            self.health.stop()  # 探测线程随监听关闭（测试/进程退出不留悬线程）
        if self.idle_reaper is not None:
            self.idle_reaper.stop()  # S9：到期归还线程随监听关闭
        if self.engine_health_monitor is not None:
            self.engine_health_monitor.stop()  # S7：健康采集线程随监听关闭
        if self.egress_registry is not None:
            self.egress_registry.close_all()
            self.egress_registry = None
        if self.http_client is not None:
            # 块7 O1 S2（#92 §2.1.1）：上游连接池随监听释放（空闲连接关闭、
            # 归还面收口——进程退出/测试停启不留悬 socket）
            self.http_client.close()
            self.http_client = None
        super().server_close()


def _json_pairs_no_dupes(pairs):
    """数据面路由解析用：拒绝重复成员名（RFC 8259 SHOULD unique）。

    自动评审 #3：路由按 json.loads（重复成员后者胜）取 model，直通转发原始
    字节时上游解析器可能取前者——重复成员名让「路由判定」与「上游实际执行
    的模型」可差分化绕过 per-profile 模型约束。路由决策只允许无歧义模型
    选择子；重复成员名一律 ValueError → 400 duplicate_json，不路由不转发。
    """
    seen = set()
    out = {}
    for k, v in pairs:
        if k in seen:
            raise ValueError(f"duplicate JSON member: {k}")
        seen.add(k)
        out[k] = v
    return out




def _engine_host_capable() -> bool:
    """引擎域可能宿主判定（块9 O3 S2，D7② 双平台化）：Linux 系全量，或
    darwin-arm64（Apple Silicon——宿主画像见 device.py S1；Mac 包实装归 M1
    窗口，判定与实装解耦）。其余平台非宿主。"""
    if sys.platform.startswith("linux"):
        return True
    return sys.platform == "darwin" and platform.machine() == "arm64"


def _default_console_path() -> Path:
    # 单文件控制台位于包根 console/index.html（gateway/ 的兄弟目录）。
    return Path(__file__).resolve().parent.parent.parent / "console" / "index.html"


class ServerDeps:
    """P0-3 拆分注入面（plan §2.2）：make_server 局部态的显式命名空间。

    搬移 mixin 方法（cloud_handlers/pools_http）经 `self.deps.<名>` 访问；
    字段名与原闭包名逐字同——改写=纯前缀（`X` → `self.deps.X`），不改任何取值/
    时序/锁粒度。可调用字段（_generation_meta_locked 等）为 make_server 内嵌函数
    的函数对象——留守方法沿用裸名闭包解析（零改写），搬移方法经 deps 调用。"""

    def __init__(self, **fields):
        for k, v in fields.items():
            setattr(self, k, v)


class CloudRuntimeState:
    """D4 目标形运行投影容器（契约 v1.3 §2.5）：发现候选与最近发现时刻。

    进程内投影语义不变（T3 起供 cloud_handlers mixin 经 `self.cloud_rt.<名>`
    访问）；持久化=candidates 区（write_cloud CAS），本容器不持久化。"""

    def __init__(self, **fields):
        for k, v in fields.items():
            setattr(self, k, v)


def make_server(root: Path, host: str, port: int, token: str, log: RequestLog | None,
                console_path: Path | None = None, *,
                release_cache: upgrade_discovery.ReleaseCache | None = None,
                proxy_mode: str | None = None,
                env_snapshot: egress_policy.EnvSnapshot | None = None) -> GatewayServer:
    """组装网关服务；log=None 时在 <root>/data/requests.db 自建请求日志；
    console_path 缺省取包内 console/index.html（测试可注入）。"""
    root = Path(root)
    egress_env = (env_snapshot if env_snapshot is not None
                  else egress_policy.capture_env_snapshot())
    cli_proxy_mode = proxy_mode
    egress_registry = proxy.EgressClientRegistry(root)
    # 0.1.8 ③：迁移前置备份（fail-closed）——旧 schema 库在打开迁移前先整代备份；
    # 备份失败即启动失败，绝不在无副本的情况下触发 schema 迁移。
    upgrade.ensure_backup(root)
    log = log if log is not None else RequestLog(root / "data" / "requests.db")
    console_file = Path(console_path) if console_path is not None else _default_console_path()
    started_at = config.now_iso()
    release_cache = release_cache if release_cache is not None else upgrade_discovery.ReleaseCache()

    def update_report(refresh=False):
        release = release_cache.refresh(manual=True) if refresh else release_cache.snapshot()
        return upgrade_discovery.local_report(root, __version__, release, instance_token=token)
    # 引擎管理器（③-2）：网关进程内单实例；跨进程由 gateway.lock 单写者保证。
    mgr = engine_mod.EngineManager(root)
    scene_mgr = scene_ops_mod.SceneManager(root, mgr)
    anomalies = AnomalyCollector()  # ③-3：纯内存环形缓冲；引擎健康断连事件经 sink 注入
    mgr.anomaly_sink = anomalies.record

    # 上游健康周期探测（0.1.9 C）：独立线程 TCP 探活，绝不阻塞转发与启动；
    # 间隔取 config/health.json（缺省 60s，损坏 fail-closed——load_root 已校验）
    health_mon = health_mod.UpstreamHealthMonitor(
        root, interval_s=config.read_health_config(root)["interval_s"])

    # 终审 I-A 启动对账：上次进程的 in-flight 装配行随进程消亡，标 failed
    # （自解释 + 可重装）；worker 只在本进程内存活，重启后 installing 必为孤儿。
    try:
        _pst = packs_mod.read_state(root)["packs"]
        _dirty = False
        for _pid, _rec in _pst.items():
            if isinstance(_rec, dict) and _rec.get("status") == "installing":
                _rec.update({"status": "failed", "stage": "failed",
                             "reason": "interrupted", "kind": "unknown",
                             "message": "网关重启时装配中断",
                             "action": "重试安装"})
                _dirty = True
        if _dirty:
            packs_mod.write_state(root, _pst)
    except Exception:  # noqa: BLE001 — 对账失败不阻断启动（状态机读取自身容错）
        pass

    # 云端块（0.1.5 P1）进程内态：发现候选与最近发现时刻（重启即失，按需重发现）
    _cloud_candidates: dict[str, list] = {}
    _cloud_last_discovery: list = [None]

    # 块10 O4 S3：账号级 429 冷却账本（进程内纯内存；R-O4-1 注入层内部账本
    # ——对 O1 池冷却透明；TTL 语义分立见 quota 模块头注释）
    _oauth_ledger = quota_mod.AccountCooldownLedger()
    # 块10 O4 S4：余量视图聚合（第一层探针 + Codex 窗口 + S5 头捕获并位；
    # 60s TTL 视图缓存——_gpu_capability 同族观测热路径纪律；N3 接统一出口注册表）
    _quota_store = quota_mod.QuotaStore(
        root, ledger=_oauth_ledger,
        egress_env=egress_env, egress_registry=egress_registry,
        cli_proxy_mode=cli_proxy_mode)
    # S2（FR-25）：导入预览标识表——仅内存（重启失效），进程内单表随实例。
    _import_previews = ImportPreviewStore()

    # 块1 T2/T4：实例标识与有效代令牌。实例标识每次 make_server 重生成——
    # 重启/回滚后客户端按「实例 + 版本」重取基线，不比较单调数字；令牌只含
    # 实例标识与三域 revision，不含任何秘密/凭据摘要（识别摘要本就不出 HTTP 面）。
    _instance_id = secrets.token_hex(4)

    def _generation_meta_locked() -> dict:
        # 调用方须已持有 _ADMIN_WRITE_LOCK：三域 revision 与域体同锁同快照。
        revs = {"profiles": config.read_profiles(root)["revision"],
                "bindings": config.read_bindings(root)["revision"],
                "keys": config.read_keys(root)["revision"],
                "pools": config.read_pools(root)["revision"]}
        return {"instance": _instance_id, "revisions": revs,
                "config_version": "cfg-{i}-p{p}-b{b}-k{k}-o{o}".format(
                    i=_instance_id, p=revs["profiles"],
                    b=revs["bindings"], k=revs["keys"], o=revs["pools"])}

    def _domain_revision(domain: str) -> int:
        if domain == "profiles":
            return config.read_profiles(root)["revision"]
        if domain == "bindings":
            return config.read_bindings(root)["revision"]
        return config.read_keys(root)["revision"]

    # 观测面脱敏（终审 Important）：model 值若与任何已知凭据相同（客户端误配置把
    # 密钥填进模型字段），日志/异常/指标一律以 [redacted] 呈现；路由仍用原值。
    # 凭据集带 1s TTL 缓存：避免每请求三次配置读，密钥轮换 1s 内生效。
    _secrets_cache: list = [0.0, set()]  # [epoch, set]

    def _known_secrets() -> set:
        now = time.time()
        if now - _secrets_cache[0] > 1.0:
            s: set = set()
            failed = False

            def _source(fn) -> None:
                # 安全评审 #2：单一配置源失败不吞掉其余源——各源独立 try，
                # 整体不再「部分集整替换上一全量集」（见下）。
                nonlocal failed
                try:
                    fn()
                except Exception:
                    failed = True

            def _keys() -> None:
                # A2：keys 值外移 secrets/keys/<id>——脱敏集按解析值取全集
                for _k in config.read_keys(root).get("keys", []):
                    _kv = config.key_value(root, _k)
                    if _kv:
                        s.add(_kv)

            def _profiles() -> None:
                # 凭据集与可路由性解耦（安全评审）：disabled/unbound 上游的 secrets
                # 同样可能被误填进 model 字段——按 profiles 全集取值。
                for _prof in config.read_profiles(root).get("profiles", {}).values():
                    _ref = _prof.get("credential_ref")
                    if isinstance(_ref, str):
                        _v = config.read_secret(root, _ref)
                        if _v:
                            s.add(_v)

            def _engines() -> None:
                s.update(e.get("api_key") for e in config.read_engines(root).get("engines", {}).values()
                         if e.get("api_key"))

            def _cloud() -> None:
                s.update(v for v in cloud_mod.secrets_all(root).values() if v)  # 云端块 secrets

            for _fn in (_keys, _profiles, _engines, _cloud):
                _source(_fn)
            # 失败时并入上一集（只增不减）：部分成功源照常贡献，已知凭据值
            # 不因一次读取失败脱敏失效（密钥样 model 漏进审计行即泄露）。
            _secrets_cache[1] = s if not failed else (_secrets_cache[1] | s)
            _secrets_cache[0] = now
        return _secrets_cache[1]

    def _scrub_model(model):
        if isinstance(model, str) and model and model in _known_secrets():
            return "[redacted]"
        return model

    # S4 自动安全评审（块7 O1，随 S5 同 commit 处置）：客户端可控 model/名字
    # 串进 telemetry（requests.db 行、异常账、pool_summary 展示字段）前的有界
    # 净化——凭证形态值（sk- 形）/异常长值/畸形 Unicode（孤代理等 UTF-8 不可
    # 编码值）一律不落账；无效值替换占位，不阻断可信目标记账（可信维 =
    # 解析后物理目标，见 _handle_pool_inference 记账段）。
    _ACCT_TEXT_MAX_CHARS = 512

    def _sanitize_acct_text(value):
        if value is None:
            return None
        if not isinstance(value, str):
            return "[invalid_model]"
        try:
            value.encode("utf-8", errors="strict")   # 孤代理/不可编码 → 占位
        except UnicodeEncodeError:
            return "[invalid_model]"
        if value.startswith(("sk-", "Bearer ", "ghp_", "github_pat_")):
            return "[redacted]"
        if len(value) > _ACCT_TEXT_MAX_CHARS:
            return "[oversize_model]"
        return value

    def _acct_safe_model(model):
        """telemetry 入账统一口：先既有已知凭据精确脱敏，再有界净化。"""
        return _sanitize_acct_text(_scrub_model(model))

    def _scrub_pool_summary_models(summary):
        """S3c-2（安全评审五批 #2）：pool_summary 落库模型名字段与顶层
        model 列同一脱敏规则（_acct_safe_model = 已知凭据精确匹配 +
        形态净化）——客户端可控 requested_model（/pool 入口 2 原请求名）
        不得绕过已知密文集；选择失败（sel_summary）与正常尝试
        （build_pool_summary）经 _record 单一收口同规。字段面：
        requested_model + first/final_target 的 requested_model_id/
        actual_model_id（v1 形态全部模型名字段）。"""
        if not isinstance(summary, dict):
            return summary
        scrubbed = dict(summary)
        if "requested_model" in scrubbed:
            scrubbed["requested_model"] = _acct_safe_model(
                scrubbed["requested_model"])
        for key in ("first_attempted", "final_target"):
            target = scrubbed.get(key)
            if isinstance(target, dict):
                target = dict(target)
                for field in ("requested_model_id", "actual_model_id"):
                    if field in target:
                        target[field] = _acct_safe_model(target[field])
                scrubbed[key] = target
        return scrubbed

    # 观测面 GPU 能力缓存（终审 I13）：/api/status 是 launcher 启动探测与 UI
    # 5s 轮询的热路径，nvidia-smi 子进程（正常数十 ms，驱动挂死可拖满超时）
    # 不得逐请求同步支付——TTL 5s；能力探测用短预算（launcher fetchOk 1s 窗口
    # 内必须应答），引擎域面板 /api/gpu 仍走全预算实时读。
    _gpu_cache: list = [0.0, {"source": "unavailable"}]

    def _gpu_capability() -> bool:
        now = time.time()
        if now - _gpu_cache[0] > 5.0:
            _gpu_cache[1] = engine_mod.read_nvidia_smi(timeout=0.5)
            _gpu_cache[0] = now
        return _gpu_cache[1].get("source") != "unavailable"

    def _scrub_secret_text(text):
        """终审 I11：桥接错误出站脱敏——上游会把鉴权信息回显进错误 message
        （回显 Bearer、网关误配把密钥送进模型字段），JSON 错误信封与 SSE
        event:error 帧出站前对已知凭据值一律 [redacted]，其余内容照常透传。"""
        if not isinstance(text, str) or not text:
            return text
        for sec in _known_secrets():
            if sec and sec in text:
                text = text.replace(sec, "[redacted]")
        return text

    class Handler(EngineHandlersMixin, SecurityHandlersMixin, ConfigHandlersMixin, CloudHandlersMixin, PoolsHandlersMixin, BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = f"atlasfabric/{__version__}"

        def log_message(self, fmt, *args):  # 产品默认静默，stderr 不留噪音
            pass

        # ---------- 响应助手 ----------
        def _json(self, code: int, payload: dict, headers: dict | None = None) -> None:
            body = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _err_json(self, code: int, payload: dict,
                      headers: dict | None = None) -> None:
            """推理分派错误出站（S2）：responses 入站时把网关平面错误信封
            {"error": <str>, …} 升格为 OpenAI error 对象形（responses 形
            信封——同错误信封面语义）；其余协议/形态原样透出。"""
            if getattr(self, "_resp_mode", False) \
                    and isinstance(payload, dict) \
                    and isinstance(payload.get("error"), str):
                err = payload["error"]
                status_code = payload.get("status")
                payload = _responses_error_envelope(
                    err,
                    etype="invalid_request_error" if 400 <= code < 500
                    else "api_error",
                    code=status_code if isinstance(status_code, str) else err)
            self._json(code, payload, headers=headers)

        def _pool_error_json(self, path: str, status: int, code: str,
                             model: str, message: str | None = None) -> None:
            """A-PS1/A-PS2：池错误信封按入站协议成形 + 503 类附 Retry-After
            （IF _send_pool_error_openai/_anthropic 同构）——/v1/messages 回
            Anthropic error 信封，responses 入口回 OpenAI error 对象形
            （S2 responses 形信封），其余 openai 入口回 {"error","status"} 形。"""
            headers = ({"Retry-After": str(_POOL_RETRY_AFTER_S)}
                       if status == 503 else None)
            if message is None:
                message = code
            if path == ANTHROPIC_MESSAGES:
                etype = _POOL_ANTHROPIC_ERROR_TYPES.get(code, "overloaded_error")
                self._json(status, {"type": "error",
                                    "error": {"type": etype,
                                              "message": message}},
                           headers=headers)
            elif getattr(self, "_resp_mode", False):
                self._json(status, _responses_error_envelope(
                    message,
                    etype="invalid_request_error" if status < 500
                    else "api_error", code=code),
                    headers=headers)
            else:
                self._json(status, {"error": message, "status": code},
                           headers=headers)

        def _read_body(self) -> bytes:
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            return self.rfile.read(length) if length > 0 else b""

        def _serve_console(self) -> None:
            # GET / 伺服单文件控制台（start 输出的 console_url 指向此处）。
            # 不入请求日志（静态资源，非推理/管理事件）。
            try:
                body = console_file.read_bytes()
            except OSError:
                self._json(404, {"error": "console_missing",
                                 "detail": f"控制台文件缺失: {console_file}"
                                           "（重新安装或重跑 node scripts/build-product.mjs）"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _record(self, route: str, model, upstream, status: int,
                    duration_ms: int, request_bytes: int, response_bytes: int,
                    error: str | None = None, *, ttft_ms: int | None = None,
                    tokens_in: int = 0, tokens_in_cached: int = 0,
                    tokens_out: int = 0,
                    pool_summary: dict | None = None,
                    provider: str | None = None,
                    direction: str | None = None) -> None:
            log.record(route=route, model=_acct_safe_model(model),
                       upstream=_sanitize_acct_text(upstream), status=status,
                       duration_ms=duration_ms, request_bytes=request_bytes,
                       response_bytes=response_bytes, error=error, ttft_ms=ttft_ms,
                       tokens_in=tokens_in, tokens_in_cached=tokens_in_cached,
                       tokens_out=tokens_out,
                       key_name=getattr(self, "_req_key_name", None),
                       pool_summary=(None if pool_summary is None
                                     else _scrub_pool_summary_models(pool_summary)),
                       provider=provider, direction=direction)

        def _snapshot_hook(self) -> None:
            """Q09 T2（0.1.44）：管理面配置提交成功钩子——滚动快照
            backups/last-good（非 secrets，R-O4-7 同则）。失败只发射
            warning 不阻断提交（快照是保险，不是事实源）。"""
            try:
                from . import config_snapshots
                if config_snapshots.snapshot_last_good(root) is None:
                    self._emit("config", "warning", None, None,
                               "config_snapshot_failed",
                               "最近有效配置快照失败（不阻断提交）", "")
            except Exception as exc:  # noqa: BLE001 — 钩子绝不阻断提交
                self._emit("config", "warning", None, None,
                           "config_snapshot_failed",
                           "最近有效配置快照异常（不阻断提交）",
                           f"error={type(exc).__name__}")

        def _emit(self, category: str, severity: str, model, status_code,
                  message: str, possible_cause: str, detail: str | None = None) -> None:
            # ③-3 异常发射点：只带元数据（model/status/code），不带请求体与密钥；
            # model 值若与任何已知凭据相同（误配置）一并遮蔽（终审 Important）；
            # S4 安全评审：再有界净化（sk- 形/超长/畸形 Unicode 不进异常账）
            anomalies.record(category=category, severity=severity,
                             model=_acct_safe_model(model),
                             message=message, status_code=status_code,
                             possible_cause=possible_cause, detail=detail)

        # ---------- 路由 ----------
        def do_GET(self):
            path = urlsplit(self.path).path
            m_pool_entry = _POOL_ENTRY_RE.match(path)
            if path == "/healthz":
                if self.server.is_draining():
                    self._json(503, {"ok": False, "draining": True})
                else:
                    self._json(200, {"ok": True})
            elif path == "/":
                self._serve_console()
            elif path == "/admin/upgrade/status":
                if self._guard_local():
                    self._json(200, update_report(), headers={"Cache-Control": "no-store"})
            elif path == "/admin/upgrade/jobs":
                # U3 · T-08 断线续查读面：任务目录白名单快照清单（最新在前）。
                if self._guard_local():
                    from . import upgrade_jobs_view
                    self._json(200, {"jobs": upgrade_jobs_view.list_job_snapshots(
                        os.path.join(root, "upgrade-jobs"))},
                        headers={"Cache-Control": "no-store"})
            elif path.startswith("/admin/upgrade/jobs/"):
                # U3 · T-08：单任务查询（重连找回同一任务）。ID 是执行器侧
                # 16 位 hex 摘要切片——先验形再拼路径，杜绝目录穿越。
                if self._guard_local():
                    from . import upgrade_jobs_view
                    job_id = path.removeprefix("/admin/upgrade/jobs/")
                    snap = (upgrade_jobs_view.job_snapshot(os.path.join(
                        root, "upgrade-jobs", f"job-{job_id}.json"))
                        if _JOB_ID_RE.fullmatch(job_id) else None)
                    if snap is None:
                        self._json(404, {"error": "job_not_found"})
                    else:
                        self._json(200, snap, headers={"Cache-Control": "no-store"})
            elif path.startswith("/admin/upgrade/verify/"):
                # U3 · T-09（D3）：真实验证授权账本状态读面
                if self._guard_local():
                    from . import upgrade_verify
                    job_id = path.removeprefix("/admin/upgrade/verify/")
                    rec = upgrade_verify.verify_status(root, job_id)
                    if rec is None:
                        self._json(404, {"error": "verify_not_found"})
                    else:
                        self._json(200, rec, headers={"Cache-Control": "no-store"})
            elif path == "/admin/instance/proof":
                # U3 · T-09 安全复审：对端身份证明——CLI 发送凭据前以本机
                # 锁 token 的 HMAC 挑战核验对端确为受管实例（防陈旧锁/端口
                # 复用冒充截凭据）。nonce 客户端一次性提供，服务器只签不存。
                if self._guard_local():
                    q = parse_qs(urlsplit(self.path).query)
                    nonce = (q.get("nonce") or [""])[0]
                    if not re.fullmatch(r"[0-9a-f]{16,128}", nonce):
                        self._json(400, {"error": "bad_nonce"})
                        return
                    import hashlib
                    import hmac as _hmac
                    proof = _hmac.new(token.encode("utf-8"), nonce.encode("utf-8"),
                                      hashlib.sha256).hexdigest()
                    self._json(200, {"proof": proof,
                                     "token_fp": hashlib.sha256(
                                         token.encode("utf-8")).hexdigest()[:12]},
                               headers={"Cache-Control": "no-store"})
            elif path == "/api/status":
                view = config.read_effective_upstreams(root)
                engines = config.read_engines(root)["engines"]
                self._json(200, {
                    "name": "atlasfabric",
                    "version": __version__,
                    "started_at": started_at,
                    "root": str(root),
                    "draining": self.server.is_draining(),
                    "upstreams": len(view["upstreams"]),
                    "requests_total": log.total(),
                    # C 能力门控：UI 按声明渲染，不做平台硬编码判断。
                    # engine_domain = 引擎域可用性（终审 I12 语义修正；块9 O3
                    # S2 按 D7② 双平台化——见 _engine_host_capable）：有实例
                    # 在册，或本机是引擎域可能宿主（Linux 类，或 darwin-arm64
                    # Apple Silicon）。全新 GPU 机零实例即见装机向导，不再
                    # 「无实例→无面板→无法经 UI 注册首实例」；其余非宿主且
                    # 零实例才折叠。gpu = /api/gpu source 唯一事实源。
                    "capabilities": {
                        "engine_domain": bool(engines)
                                         or _engine_host_capable(),
                        "gpu": _gpu_capability(),
                    },
                    # 逐上游健康：ok=已验证 / down=已探测失败 / pending=待探测
                    # （块1 T5 三态）；unbound/disabled=配置派生
                    "upstreams_health": health_mon.snapshot(),
                    # 健康节拍回执（块1 T5）：interval_s 构造时读一次，暂不
                    # 支持热改——回执明示需重启，不得显示为即时生效。
                    "health_probe": {
                        "interval_s": health_mon.interval_s,
                        "hot_reload": False,
                        "note": "interval_s 修改需重启网关进程生效（监视器构造时读一次）",
                    },
                })
            elif path == "/admin/profiles":
                # 块1 T4：域体与有效代令牌同锁同快照——管理读不得高于/低于
                # 同代数据面所见。
                with _ADMIN_WRITE_LOCK:
                    view = config.read_profiles(root)
                    meta = _generation_meta_locked()
                self._json(200, {**view, "instance": meta["instance"],
                                 "config_version": meta["config_version"]})
            elif path == "/admin/bindings":
                with _ADMIN_WRITE_LOCK:
                    view = config.read_bindings(root)
                    meta = _generation_meta_locked()
                self._json(200, {**view, "instance": meta["instance"],
                                 "config_version": meta["config_version"]})
            elif path == "/admin/cloud/providers":
                self._json(200, self._cloud_view())
            elif path == "/admin/oauth/accounts":
                # 块10 O4 S2：OAuth 账号掩码清单（R-O4-2：绝不含 token 明文）
                self._json(200, {"accounts": oauth_mod.list_account_statuses(root)},
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/config/export":
                # Q09 T2（0.1.44）：只读脱敏导出（redacted_export 复用）——
                # profiles 明文可携（无凭据值）/bindings 只出形状/keys+secrets
                # 只出指纹；零明文门禁钉 test_config_snapshots。
                if not self._guard_local():
                    return
                from . import config_diff
                self._json(200, config_diff.redacted_export(root),
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/config/snapshots":
                # Q09 T2：最近有效配置快照清单（rolling 5）。
                if not self._guard_local():
                    return
                from . import config_snapshots
                self._json(200, {"snapshots": config_snapshots.list_snapshots(root)},
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/quota":
                # 块10 O4 S4：全 provider/账号余量视图（60s TTL 缓存；探针
                # 失败 = 该源无数据不误报 0；S5 头捕获数据并位）
                self._json(200, _quota_store.view(),
                           headers={"Cache-Control": "no-store"})
            elif path.startswith("/admin/oauth/login/"):
                self._handle_oauth_login_status(
                    path[len("/admin/oauth/login/"):])
            elif path == "/admin/cloud/presets":
                presets = cloud_mod.load_presets(root)
                self._json(200, {"presets": [dict(p, id=pid, model_count=len(p.get("models") or {}))
                                             for pid, p in presets.items()]})
            elif path == "/admin/config/import/status":
                # S3：导入任务状态——本机授权；断线三分支只比 profiles 域
                # （M5②）；不暴露原文件内容；no-store。
                if not self._guard_local():
                    return
                qs = urlsplit(self.path).query
                rid = dict(pair.split("=", 1) for pair in qs.split("&") if "=" in pair).get(
                    "request_id", "")
                with _ADMIN_WRITE_LOCK:
                    code, body = status_request(root, rid)
                self._json(code, body, headers={"Cache-Control": "no-store"})
            elif path == "/admin/config/version":
                # 块1 T4：轻量版本端点——前台轮询「版本没变不取正文」的基础；
                # 只含实例标识与三域 revision，无任何秘密。
                # 块1 T8：integrity 逐域诊断外部直改（ok/unknown/external_versioned/
                # external_unversioned/corrupted）。本端点是诊断面：损坏域不炸端点
                # ——revisions 该域 null + degraded 令牌（有效代不可信的可识别形态）。
                with _ADMIN_WRITE_LOCK:
                    try:
                        meta = _generation_meta_locked()
                    except Exception:  # noqa: BLE001 — 诊断面永不 500（T8）
                        meta = {"instance": _instance_id,
                                "revisions": {"profiles": None, "bindings": None,
                                              "keys": None, "pools": None},
                                "config_version": f"cfg-{_instance_id}-degraded"}
                    integrity = config.read_integrity(root)
                self._json(200, {**meta, "integrity": integrity},
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/keys":
                # 终审 I-D：密钥清单（含明文域）不进任何缓存。
                # A2：读侧零明文——条目只出 ref；key_digest 是值的 sha256 前缀，
                # admin 无鉴权（回环裁定）下不给本地进程离线猜测 oracle，
                # 识别摘要不出 HTTP 面（盘上保留供对账；安全评审 #3）
                with _ADMIN_WRITE_LOCK:
                    view = config.read_keys(root)
                    meta = _generation_meta_locked()
                safe = [{k: v for k, v in e.items()
                         if k not in ("key", "key_digest")}
                        for e in view.get("keys", [])]
                self._json(200, {"revision": view["revision"], "keys": safe,
                                 "instance": meta["instance"],
                                 "config_version": meta["config_version"]},
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/diagnostics":
                # Q07（0.1.42 T3a，工作单 39cc）：只读自助诊断 7 域——
                # 零副作用纯读（文件读+内存投影，不 spawn 不写盘）；
                # _guard_local 回环门 + no-store；异常项带 next_step。
                if not self._guard_local():
                    return
                try:
                    from . import diagnostics as diag_mod
                    from . import tray_helper
                    lock_now = None
                    try:
                        lock_now = json.loads(
                            (root / "gateway.lock").read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        lock_now = None
                    # v0.1.42-1（Mac 抽查发现）：/proc Linux-only——darwin
                    # 恒 False 假报「陈旧锁」诱导清活锁。复用 pid_alive
                    # （os.kill(pid,0) 跨端，engines.py 既有单写口）。
                    holder_alive = bool(
                        lock_now and lock_now.get("pid")
                        and engine_mod.pid_alive(lock_now["pid"]))
                    # 0.1.47 后收口：被诊断对象损坏 ≠ 诊断自身故障——域文件
                    # fail-closed 抛出走域级降级（None → 既有 isinstance 检查
                    # 如实标 false + 修复建议），不落外层 500；「诊断面」永不
                    # 500 语义对齐 config-domain-effect-matrix.md（此前仅
                    # /admin/config/version 明示）。外层 except 仍保留给真
                    # 自身故障（lock/oauth/ledger 读面等）。
                    try:
                        pools_cfg = config.read_pools(root)["pools"]
                    except Exception:  # noqa: BLE001 — 损坏域降级，诊断面不 500
                        pools_cfg = None
                    try:
                        cloud_providers = cloud_mod.read_cloud(root)["providers"]
                    except Exception:  # noqa: BLE001 — 同上
                        cloud_providers = None
                    try:
                        profiles = config.read_profiles(root)
                    except Exception:  # noqa: BLE001 — 同上
                        profiles = None
                    try:
                        engines_cfg = config.read_engines(root)["engines"]
                    except Exception:  # noqa: BLE001 — 同上
                        engines_cfg = None
                    engine_states = mgr.view(engines_cfg) if engines_cfg is not None else {}
                    oauth_statuses = oauth_mod.list_account_statuses(root)
                    self._json(200, diag_mod.build_diagnostics(
                        gateway_version=__version__,
                        marker_version=diag_mod.read_runtime_marker(root),
                        python_source=sys.executable,
                        lock=lock_now,
                        holder_alive=holder_alive,
                        pools_cfg=pools_cfg,
                        cloud_providers=cloud_providers,
                        profiles=profiles,
                        engines_cfg=engines_cfg,
                        engine_states=engine_states,
                        oauth_account_count=len(oauth_statuses),
                        oauth_expired_count=sum(
                            1 for a in oauth_statuses if a.get("expired")),
                        cooldown_count=len(self.deps._oauth_ledger.cooled_ids()),
                        root=root,
                        integrity=config.read_integrity(root),
                        helper_path=(str(tray_helper.resolve_helper_path())
                                     if tray_helper.resolve_helper_path() else None),
                    ), headers={"Cache-Control": "no-store"})
                except Exception as exc:  # noqa: BLE001 — 诊断自身故障如实浮出
                    self._json(500, {"error": "diagnostics_failed",
                                     "detail": type(exc).__name__},
                               headers={"Cache-Control": "no-store"})
            elif path.startswith("/admin/diagnostics/rsi/"):
                # 0.1.74 P4（L04 / K12）：Linux AtlasInfer 实例级只读 9 字段 RSI
                # 诊断——回环守卫 + no-store + 零副作用（绝不写配置/路由健康账本）。
                if not self._guard_local():
                    return
                eid = path[len("/admin/diagnostics/rsi/"):]
                if not eid or "/" in eid:
                    self._json(400, {"error": "invalid_request"},
                               headers={"Cache-Control": "no-store"})
                    return
                engines_cfg = config.read_engines(root)["engines"]
                spec = engines_cfg.get(eid)
                if not isinstance(spec, dict):
                    self._json(404, {"error": "no_such_engine", "engine": eid},
                               headers={"Cache-Control": "no-store"})
                    return
                q = parse_qs(urlsplit(self.path).query)
                gen_raw = (q.get("generation") or [None])[0]
                expected_gen = None
                if gen_raw is not None:
                    if not re.fullmatch(r"\d+", gen_raw):
                        self._json(400, {"error": "invalid_request",
                                         "detail": "generation must be non-negative integer"},
                                   headers={"Cache-Control": "no-store"})
                        return
                    expected_gen = int(gen_raw)
                inst_raw = (q.get("instance_id") or [None])[0]
                from . import rsi_diagnostics
                payload_rsi = rsi_diagnostics.collect_rsi_diagnostics(
                    eid, spec, mgr=mgr,
                    expected_generation=expected_gen,
                    expected_instance_id=inst_raw,
                )
                self._json(200, payload_rsi, headers={"Cache-Control": "no-store"})
            elif path == "/admin/security/status":
                self._handle_security_status()
            elif path == "/admin/packs/catalog":
                self._json(200, {"packs": packs_mod.load_catalog()})
            elif path == "/admin/packs/status":
                self._handle_packs_status()
            elif path == "/admin/packs/policy":
                self._json(200, packs_mod.read_policy(root))
            elif path == "/admin/packs/uninstall-preview":
                q = parse_qs(urlsplit(self.path).query)
                pack_id = (q.get("pack_id") or [""])[0]
                if not pack_id:
                    self._json(400, {"error": "invalid request"})
                elif not any(p["pack_id"] == pack_id for p in packs_mod.load_catalog()):
                    self._json(404, {"error": "unknown_pack_id"})
                else:
                    # 块4 E4 兑现：真实披露将被池引用的引擎模型
                    models = ((config.read_engines(root)["engines"].get(pack_id)
                               or {}).get("models")) or []
                    self._json(200, {"affected_pools":
                                     _affected_pools_for_models(root, models)})
            elif path == "/admin/engines":
                self._json(200, config.read_engines(root))
            elif path == "/admin/engines/presets":
                self._handle_engines_presets_list()
            elif path == "/admin/engines/presets/custom":
                self._handle_engines_presets_custom_list()
            elif path.startswith("/admin/engines/presets/"):
                self._handle_engines_preset_detail(path[len("/admin/engines/presets/"):])
            elif path == "/admin/engines/scenes/status":
                self._handle_engines_scenes_status()
            elif path.startswith("/admin/engines/scenes/jobs/"):
                self._handle_engines_scenes_job(path[len("/admin/engines/scenes/jobs/"):])
            elif path == "/admin/prices":
                # C2 · T-19（FR-19）：价目管理读（revision + 区间全量；
                # 写面 PUT /admin/prices CAS 全量替换，校验 fail-closed）。
                # 本 PR 仅 CLI/API 维护价目，控制台编辑面在 W 块（评审 C2-1）。
                self._json(200, pricing.load_prices(root),
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/costs/budgets":
                # C3 · T-20（FR-20）：金额阈值管理读（threshold 经管理门
                # 可读——聚合面受限态不带组身份/金额/status，评审裁决 ③）
                self._json(200, config.read_budgets(root),
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/network":
                # Phase 6 N4（T-30）：只读脱敏企业代理状态读面
                if not self._guard_local():
                    return
                self._json(200, network_handlers.build_network_view(
                    root, egress_env, cli_proxy_mode=cli_proxy_mode),
                    headers={"Cache-Control": "no-store"})
            elif path == "/admin/pools/status":
                # 块4 T3：全池双协议决策表（同一选择函数，R2；零副作用）
                self._handle_pools_status()
            elif path == "/admin/routing/explain":
                # Q37 T2：解析解释面（管理读；配置域同锁单次加载+锁外
                # classify；D1-D3 契约=tests/test_q37_routing_explain.py）
                self._handle_routing_explain()
            elif path == "/admin/pools":
                # 块4 T2：池域管理读（全保真 + revision + 版本代，与三域 GET 同形）
                with _ADMIN_WRITE_LOCK:
                    meta = _generation_meta_locked()
                view = config.read_pools(root)
                self._json(200, {**meta, "revision": view["revision"],
                                 "pools": view["pools"]},
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/pools/catalog":                # 块4 R8 候选选择源：engines 声明 + cloud 启用模型（结构面，
                # 无 base/凭据字段；就绪标注随 T3 runtime_view 收口）；
                # S5 D4（#92 §2.2.2）：profiles 声明进候选源（结构面同则）
                engines = config.read_engines(root)["engines"]
                eng = sorted(
                    ({"id": eid,
                      "models": sorted(m for m in (spec.get("models") or [])
                                       if isinstance(m, str))}
                     for eid, spec in engines.items() if isinstance(spec, dict)),
                    key=lambda e: e["id"])
                providers = cloud_mod.read_cloud(root)["providers"]
                cld = sorted(
                    ({"name": name, "enabled": bool(rec.get("enabled", True)),
                      "models": sorted(str(m) for m in (rec.get("enabled_models") or [])
                                       if m),
                      "model_spec_ids": sorted(
                          str(spec.get("model_id") or short)
                          for short, spec in (rec.get("model_specs") or {}).items()
                          if isinstance(spec, dict))}
                     for name, rec in providers.items() if isinstance(rec, dict)),
                    key=lambda c: c["name"])
                profiles = config.read_profiles(root)["profiles"]
                prf = sorted(
                    ({"id": pid, "enabled": bool(spec.get("enabled") is True),
                      "models": sorted(m for m in (spec.get("models") or [])
                                       if isinstance(m, str) and m)}
                     for pid, spec in profiles.items() if isinstance(spec, dict)),
                    key=lambda p: p["id"])
                self._json(200, {"engines": eng, "cloud": cld, "profiles": prf})
            elif path == "/admin/deploy/options":
                # P4 向导（W2）：available 由 engines.json 声明派生；探测有界
                self._json(200, deploy_wizard_mod.deploy_options(
                    config.read_engines(root)["engines"]))
            elif path == "/admin/deploy/search":
                self._handle_deploy_search()
            elif path == "/api/engines":
                self._json(200, mgr.view(config.read_engines(root)["engines"]))
            elif path == "/api/gpu":
                view = mgr.gpu_view(config.read_engines(root)["engines"])
                # S1（D7①）双硬件画像并入：host_profile 平台分派
                # （Linux→Nvidia / darwin-arm64→Apple / 其余 unknown），只读
                # 采集零写状态，失败降级 unknown 不抛；/api/gpu 面板沿既有
                # 全预算实时读（观测热路径 TTL 约束见 _gpu_capability 注释，
                # 语义不变）。
                view["host"] = device_mod.host_profile()
                self._json(200, view)
            elif path == "/api/requests":
                self._handle_requests_list()
            elif path.startswith("/api/requests/"):
                # R3 · T-15：单行详情（关联号=行 id）——同一 detail 门
                #（受限态行骨架降级，与列表两态同构 no-store）。
                self._handle_request_detail(path[len("/api/requests/"):])
            elif path == "/api/anomalies":
                q = parse_qs(urlsplit(self.path).query)
                since = float((q.get("since") or ["0"])[0])
                limit = int((q.get("limit") or ["100"])[0])
                category = (q.get("category") or [None])[0]
                severity = (q.get("severity") or [None])[0]
                events = anomalies.query(since=since, limit=max(0, min(limit, 500)),
                                         category=category, severity=severity)
                # S7 钥匙面同批（S3c-3 候选收编，共享观测授权策略）：message/
                # possible_cause/detail 为自由文本面、model 为身份列——受限态
                # 只留事件骨架（id/ts/category/severity/status_code）。本路由
                # 自本批起为凭据差异化响应，两态同加 no-store（S3c-1 同据由）。
                if self._telemetry_detail_allowed():
                    self._json(200, {"events": [e.as_dict() for e in events],
                                     "count": len(events)},
                               headers={"Cache-Control": "no-store"})
                else:
                    skeleton = [{"id": e.id, "ts": e.ts, "category": e.category,
                                 "severity": e.severity,
                                 "status_code": e.status_code}
                                for e in events]
                    self._json(200, {"events": skeleton,
                                     "count": len(skeleton),
                                     "restricted_sections":
                                         ["anomalies.detail"]},
                               headers={"Cache-Control": "no-store"})
            elif path == "/api/metrics":
                q = parse_qs(urlsplit(self.path).query)
                window, from_ts = obs.resolve_window((q.get("window") or [None])[0])
                to_ts = config.now_iso()
                stats = obs.aggregate_metrics(log.window_rows(from_ts), window, from_ts, to_ts)
                # 块11 O5 缺口3（S3）：by_pool 增量键——数据源 pool_summary 列，
                # 与 by_model（model 列 = 物理落点）独立聚合（R-O5-6：双表
                # 严禁合并视图，同一请求数据两表数字可不同）。
                # S3b-3（安全评审四批 #1）：window_pool_rows 行上限，超限
                # truncated 诚实降级标志。
                # S3b-4/S3c-3（安全评审四批 #2 → 五批 #1 共享化）：双表段凭据
                # 门——policy 非 off 且无有效凭据 → 段降级不返回
                #（restricted_sections 标注，非 401，既有 totals/by_status
                # 消费面零破坏）。
                # S3c-1（安全评审五批 #3）：响应 no-store——凭据判定的差异化
                # 响应不可被缓存旁路（privileged 与 restricted 两态同加）。
                if self._telemetry_detail_allowed():
                    pool_rows, pool_truncated = log.window_pool_rows(from_ts)
                    stats["by_pool"] = obs.aggregate_by_pool(pool_rows)
                    stats["by_pool_truncated"] = pool_truncated
                    # R-O5-8（P-O5-3 收编）：口径固定说明（存量 NULL 摘要行
                    # 不计入；不做 (direct) 组）
                    stats["by_pool_note"] = obs.BY_POOL_NOTE
                else:
                    stats.pop("by_model", None)
                    stats["restricted_sections"] = ["by_pool", "by_model"]
                self._json(200, stats,
                           headers={"Cache-Control": "no-store"})
            elif path == "/api/metrics/daily":
                # Q08 T1b（0.1.43，#1 收口）：逐日趋势序列——本地自然日桶
                # 连续 days 天（空日补 0）；只读+no-store；无身份标签（凭据
                # 门不影响，与 totals 同权可见）。days 1..30，非法回退 7。
                qd = parse_qs(urlsplit(self.path).query)
                try:
                    days = int((qd.get("days") or ["7"])[0])
                except ValueError:
                    days = 7
                if not 1 <= days <= 30:
                    days = 7
                self._json(200, {"days": log.daily_series(days)},
                           headers={"Cache-Control": "no-store"})
            elif path == "/api/metrics/costs":
                # C3 · T-20（FR-20/AC-20）：窗口成本聚合（读时派生直和）。
                # 窗口独立枚举，未知值 400——显式预算语义静默回退会算错钱
                # （与上方展示面回退 24h 不同则，整体层裁决 ④）；as_of 显式
                # 参数（缺省 now，分页/汇总共用同一截止时点）。估值逐计量行
                # value_event（币种取价目在册键枚举=C2 钉③）；提示不参与
                # 选路。受限态=providers 面先例（裁决 ③）：窗口级总量骨架 +
                # restricted_sections:["by_currency"]，组身份/金额/status/
                # threshold 整组进 detail 门（status+threshold 组合可泄漏
                # 金额区间；threshold 只经 /admin/costs/budgets 管理门可读）。
                q = parse_qs(urlsplit(self.path).query)
                window = (q.get("window") or ["24h"])[0]
                if window not in pricing.COST_WINDOWS:
                    self._json(400, {"error": "invalid_window"})
                    return
                as_of_param = (q.get("as_of") or [None])[0]
                if as_of_param is not None:
                    try:
                        as_of_epoch = datetime.strptime(
                            as_of_param, "%Y-%m-%dT%H:%M:%SZ").replace(
                            tzinfo=timezone.utc).timestamp()
                        as_of = as_of_param
                    except ValueError:
                        self._json(400, {"error": "invalid_as_of"})
                        return
                else:
                    as_of_epoch = time.time()
                    as_of = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                          time.gmtime(as_of_epoch))
                from_ts = time.strftime(
                    "%Y-%m-%dT%H:%M:%SZ",
                    time.gmtime(as_of_epoch - pricing._WINDOW_SECONDS[window]))
                scan = log.window_cost_scan(from_ts, as_of)
                agg = pricing.aggregate_costs(
                    as_of=as_of, window=window, window_from=from_ts,
                    window_to=as_of, attempts=scan["attempts"],
                    requests_total=scan["requests_total"],
                    metering_failures=log.metering_failures(),
                    prices=pricing.load_prices(root),
                    budgets=config.read_budgets(root)["budgets"])
                if self._telemetry_detail_allowed():
                    self._json(200, agg, headers={"Cache-Control": "no-store"})
                else:
                    skeleton = {k: v for k, v in agg.items()
                                if k != "by_currency"}
                    skeleton["restricted_sections"] = ["by_currency"]
                    self._json(200, skeleton, headers={"Cache-Control": "no-store"})
            elif path == "/api/metrics/providers":
                # 块10 O4 S6：provider 归属聚合（v6 provider 记账列；窗口
                # 24h|7d|30d，非法回退 24h——obs.resolve_window 同则）+
                # cloud.json provider 级可选 budget_warning 越线标注（仅
                # metrics 响应标注，不熔断）。口径：观测值 = 窗口 tokens_in
                # + tokens_out（无价格数据——fixture 脱敏红线不虚构单价）。
                q = parse_qs(urlsplit(self.path).query)
                window = (q.get("window") or ["24h"])[0]
                seconds = {"24h": 86400, "7d": 604800, "30d": 2592000}.get(window)
                if seconds is None:
                    window, seconds = "24h", 86400
                from_ts = time.strftime("%Y-%m-%dT%H:%M:%S",
                                        time.gmtime(time.time() - seconds)) + "Z"
                # S7 钥匙面同批（S3c-3 候选收编）：行=provider 身份聚合，无
                # 骨架可保留——受限态空表 + restricted_sections 标注；两态
                # no-store（差异化响应同据由）。
                if not self._telemetry_detail_allowed():
                    self._json(200, {"window": window, "from_ts": from_ts,
                                     "providers": [],
                                     "restricted_sections": ["providers"]},
                               headers={"Cache-Control": "no-store"})
                    return
                rows = log.window_provider_stats(from_ts)
                try:
                    providers_cfg = cloud_mod.read_cloud(root)["providers"]
                except Exception:  # noqa: BLE001 — cloud 域损坏按无配置
                    providers_cfg = {}
                for row in rows:
                    bw = (providers_cfg.get(row["provider"]) or {}).get(
                        "budget_warning")
                    if (isinstance(bw, (int, float))
                            and not isinstance(bw, bool) and bw > 0):
                        observed = row["tokens_in"] + row["tokens_out"]
                        if observed > bw:
                            row["budget_warning"] = {"threshold": int(bw),
                                                     "observed": observed}
                self._json(200, {"window": window, "from_ts": from_ts,
                                 "providers": rows},
                           headers={"Cache-Control": "no-store"})
            elif path == "/metrics":
                # 抓取快路径（终审 Important）：SQL 直聚不物化全史行、不算不导出的分位数，
                # 避免在写锁内长读阻塞记账；anomalies_total 用生命周期累计（counter 语义）
                stats = log.window_stats(None)
                engines_cfg = config.read_engines(root)["engines"]
                owned = sum(1 for e in mgr.view(engines_cfg)["engines"].values()
                            if e.get("ownership") == "owned")
                # S3c-3（安全评审五批 #1，共享观测授权策略）：scrape 受限面
                # 剔除模型标签序列（by_model 计数/错误族），核心无标签序列
                # 保留（totals/时长/token/anomalies/build_info）——scrape 面
                # 无 console 消费者，纯收敛。
                text = obs.render_prometheus(stats, anomalies.count(), anomalies.totals_by(),
                                             owned, __version__,
                                             include_model_series=self._telemetry_detail_allowed())
                body = text.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4; charset=utf-8")
                # S3e-1（安全评审六批 #1）：抓取面两态 no-store——认证形态
                # （Bearer/x-api-key 经 _telemetry_detail_allowed 判定）与
                # restricted 同加，差异化响应不可被缓存旁路。
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif path == "/v1/models":
                self._handle_v1_models()
            elif m_pool_entry is not None and m_pool_entry.group(2) == "models":
                # S4 入口 2（#92 §2.1.3）：GET /pool/<name>/v1/models——池过滤
                # 模型视图（四源合并投影；<name> 归一 fabric-<name>）
                self._handle_pool_models(m_pool_entry.group(1))
            else:
                self._json(404, {"error": "not_found", "path": path})

        def do_PUT(self):
            if not self._guard_local():
                return
            if not self.server.enter_request():
                self._json(503, {"error": "server_draining", "detail": "网关正在排空停机"})
                return
            try:
                self._do_PUT_inner()
            finally:
                self.server.leave_request()

        def _do_PUT_inner(self):
            path = urlsplit(self.path).path
            body = self._read_body()
            if path == "/admin/profiles":
                self._handle_put_profiles(body)
            elif path == "/admin/bindings":
                self._handle_put_bindings(body)
            elif path == "/admin/keys":
                self._handle_put_keys(body)
            elif path == "/admin/config":
                self._handle_put_config(body)
            elif path == "/admin/pools":
                # 块4 T2：池域 CAS 全量替换（唯一池写者 = 管理API，R2）
                self._handle_put_pools(body)
            elif path == "/admin/engines":
                self._handle_put_engines(body)
            elif path == "/admin/prices":
                # C2 · T-19（FR-19）：价目 CAS 全量替换（单文件 CAS，与
                # bindings 同则不占 _ADMIN_WRITE_LOCK；校验 fail-closed）
                self._handle_put_prices(body)
            elif path == "/admin/costs/budgets":
                # C3 · T-20（FR-20）：金额阈值 CAS 全量替换（可变现行配置，
                # 评审 C3-C；threshold 变更即时生效下次聚合；提示不参与选路）
                self._handle_put_budgets(body)
            elif path == "/admin/network":
                # Phase 6 N4（T-30）：企业代理配置 CAS 原子写入 + 凭据安全轮换
                try:
                    payload = json.loads(body) if body else None
                except ValueError:
                    payload = None
                st, res = network_handlers.handle_put_network(
                    root, egress_env, payload,
                    admin_write_lock=_ADMIN_WRITE_LOCK,
                    cli_proxy_mode=cli_proxy_mode)
                self._json(st, res, headers={"Cache-Control": "no-store"})
            else:
                self._json(404, {"error": "not_found", "path": path})

        def do_POST(self):
            if not self._guard_local():
                return
            if not self.server.enter_request():
                self._json(503, {"error": "server_draining", "detail": "网关正在排空停机"})
                return
            try:
                self._do_POST_inner()
            finally:
                self.server.leave_request()

        def _do_POST_inner(self):
            path = urlsplit(self.path).path
            m_pool_entry = _POOL_ENTRY_RE.match(path)
            if path == "/admin/upgrade/check":
                self._json(200, update_report(refresh=True), headers={"Cache-Control": "no-store"})
            elif path == "/admin/upgrade/plan":
                # U3 · T-08 计划提交面：材料服务端派生（缓存命名），body 仅
                # target_version——任意路径/URL/命令一律拒绝（design U3 写口纪律）。
                from . import upgrade_submit
                try:
                    payload = json.loads(self._read_body())
                except json.JSONDecodeError:
                    self._json(400, {"error": "invalid_json"})
                    return
                code, body = upgrade_submit.submit_plan(root, payload)
                self._json(code, body, headers={"Cache-Control": "no-store"})
            elif path == "/admin/upgrade/jobs":
                # U3 · T-08 申请提交面：同步在册（D1 确认重放+幂等键复用，
                # 计划冲突/失效 409）后 handoff 交接 worker → 202 任务快照。
                from . import upgrade_submit
                try:
                    payload = json.loads(self._read_body())
                except json.JSONDecodeError:
                    self._json(400, {"error": "invalid_json"})
                    return
                code, body = upgrade_submit.submit_job(root, payload)
                self._json(code, body, headers={"Cache-Control": "no-store"})
            elif path == "/admin/upgrade/verify":
                # U3 · T-09（D3）：真实验证授权授予面——real 即消费位
                # （O_EXCL 先落盘后请求；二次 409；结果未知明示待复核）。
                from . import upgrade_verify
                try:
                    payload = json.loads(self._read_body())
                except json.JSONDecodeError:
                    self._json(400, {"error": "invalid_json"})
                    return
                code, body = upgrade_verify.grant_verify(root, payload)
                self._json(code, body, headers={"Cache-Control": "no-store"})
            elif path == "/admin/upgrade/verify/outcome":
                # U3 · T-09（D3）：验证结果回写（一经写入不可覆盖——迟到
                # 结果不改写待复核判定）。
                from . import upgrade_verify
                try:
                    payload = json.loads(self._read_body())
                except json.JSONDecodeError:
                    self._json(400, {"error": "invalid_json"})
                    return
                code, body = upgrade_verify.record_outcome(root, payload)
                self._json(code, body, headers={"Cache-Control": "no-store"})
            elif path in INFERENCE_PATHS:
                self._handle_inference(path)
            elif m_pool_entry is not None and m_pool_entry.group(2) != "models":
                # S4 入口 2（#92 §2.1.3）：POST /pool/<name>/v1/{chat/
                # completions,messages}——池由路径锁定（字面归一 fabric-<name>），
                # 请求体写死 model 名不参与路由；Origin/Host 守卫同面（上方
                # _guard_local 已过），key 门禁在 _handle_inference 内与 /v1
                # 面同锁同代。S4 安全评审：记账 route 列 = 固定路由模板（不带
                # 实际池名——未鉴权/畸形请求不落客户端可控路径）；已验证池标识
                # 仅在池查找成功后随 pool_summary.pool 附账。
                self._handle_inference(
                    CHAT_COMPLETIONS
                    if m_pool_entry.group(2) == "chat/completions"
                    else ANTHROPIC_MESSAGES,
                    route=f"/pool/{{name}}/v1/{m_pool_entry.group(2)}",
                    forced_pool=f"fabric-{m_pool_entry.group(1)}")
            elif path == "/admin/engines/switch":
                self._handle_engines_switch(self._read_body())
            elif path == "/admin/engines/presets/custom":
                if not self._guard_local():
                    return
                self._handle_engines_presets_custom_save(self._read_body())
            elif path == "/admin/engines/presets/plan":
                if not self._guard_local():
                    return
                self._handle_engines_presets_plan(self._read_body())
            elif path == "/admin/engines/presets/import":
                if not self._guard_local():
                    return
                self._handle_engines_presets_import(self._read_body())
            elif path == "/admin/engines/presets/switch":
                if not self._guard_local():
                    return
                self._handle_engines_presets_switch(self._read_body())
            elif path == "/admin/engines/scenes/start":
                if not self._guard_local():
                    return
                self._handle_engines_scenes_start(self._read_body())
            elif path == "/admin/engines/scenes/stop":
                if not self._guard_local():
                    return
                self._handle_engines_scenes_stop(self._read_body())
            elif path == "/admin/engines/scenes/switch":
                if not self._guard_local():
                    return
                self._handle_engines_scenes_switch(self._read_body())
            elif path == "/admin/ops/reconcile":
                self._eng_call(lambda: self._reconcile_with_packs())
            elif path == "/admin/ops/reset":
                self._eng_call(lambda: mgr.reset(config.read_engines(root)["engines"]))
            elif path == "/admin/config/import/preview":
                # S2（FR-25/AC-25）：跨机配置导入差异预览——受保护零写端点。
                # 服务端原始解析+校验在 _ADMIN_WRITE_LOCK 之外（S2-P3：413 按
                # 解析后 file_raw UTF-8 字节判）；锁内只做读基线+分组+标识落表。
                # 零写入零上游请求；基线漂移返回 200 新代（S2-P5，409 留给
                # S3 apply 锁内重验）。
                if not self._guard_local():
                    return
                try:
                    payload = json.loads(self._read_body())
                except json.JSONDecodeError:
                    self._json(400, {"error": "invalid_json"})
                    return
                code, value, file_sha = preview_parse(payload)
                if code != 200:
                    self._json(code, value, headers={"Cache-Control": "no-store"})
                    return
                with _ADMIN_WRITE_LOCK:
                    integrity = config.read_integrity(root)   # 诊断面：永不抛
                    try:
                        meta = _generation_meta_locked()
                        local = config.read_profiles(root)["profiles"]
                        pools_v = config.read_pools(root)["pools"]
                        bind_v = config.read_bindings(root)["bindings"]
                        keys_v = config.read_keys(root)["keys"]
                    except config.ConfigError:
                        # 域文件损坏（corrupted 读必抛）→ 完整性降级 409，
                        # 不得让预览链 500（integrity 已附诊断态）。
                        self._json(409, {"error": "integrity_degraded",
                                         "integrity": integrity},
                                   headers={"Cache-Control": "no-store"})
                        return
                    code, body = preview_compute(
                        value, file_sha,
                        meta=meta,
                        integrity=integrity,
                        local_profiles=local,
                        pools_view=pools_v,
                        bindings_view=bind_v,
                        keys_view=keys_v,
                        selections=payload.get("selections"),
                        store=_import_previews,
                        instance=_instance_id,
                    )
                self._json(code, body, headers={"Cache-Control": "no-store"})
            elif path == "/admin/config/import/apply":
                # S3（FR-26）：导入应用——锁内第一步幂等回执（M1）；锁内只调
                # 不持锁纯函数 config.write_profiles（M2 防死锁）；CAS 只写
                # profiles；写后 bindings/keys 核对 drift→written_unverified。
                if not self._guard_local():
                    return
                try:
                    payload = json.loads(self._read_body())
                except json.JSONDecodeError:
                    self._json(400, {"error": "invalid_json"})
                    return
                with _ADMIN_WRITE_LOCK:
                    code, body = apply_request(root, payload,
                                               store=_import_previews)
                self._json(code, body, headers={"Cache-Control": "no-store"})
            elif path == "/admin/config/import/restore":
                # S3：导入恢复——独立语义（不复用整代 /admin/config/restore）；
                # restored 幂等第一分支；bindings/keys 先比 409 零写（M4②）；
                # 只对 profiles 以新 revision 提交旧内容（7→8→9，AC-26a）。
                if not self._guard_local():
                    return
                try:
                    payload = json.loads(self._read_body())
                except json.JSONDecodeError:
                    self._json(400, {"error": "invalid_json"})
                    return
                with _ADMIN_WRITE_LOCK:
                    code, body = restore_request(root, payload)
                self._json(code, body, headers={"Cache-Control": "no-store"})
            elif path == "/admin/config/diff":
                # Q09 T2：只读差异预览——body {local, other}（两份脱敏导出形）
                # → config_diff.diff_export 行数组（纯函数面，服务端不落盘）。
                if not self._guard_local():
                    return
                from . import config_diff
                try:
                    payload = json.loads(self._read_body())
                except json.JSONDecodeError:
                    self._json(400, {"error": "invalid_json"})
                    return
                local, other = payload.get("local"), payload.get("other")
                if not isinstance(local, dict) or not isinstance(other, dict):
                    self._json(400, {"error": "invalid_config",
                                     "issues": ["local/other must be export objects"]})
                    return
                self._json(200, {"diff": config_diff.diff_export(local, other)},
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/config/restore":
                # Q09 T2：最近有效配置恢复——CAS 预检（current revisions 与
                # expected 同键同值）→ 快照三域覆盖 + 重建 .integrity.json
                # 基线；零明文涉及（快照无 secrets）。冲突 409 如实回执。
                if not self._guard_local():
                    return
                from . import config_snapshots
                try:
                    payload = json.loads(self._read_body())
                except json.JSONDecodeError:
                    self._json(400, {"error": "invalid_json"})
                    return
                name, expected = payload.get("snapshot"), payload.get("expected")
                if not isinstance(name, str) or not isinstance(expected, dict):
                    self._json(400, {"error": "invalid_config",
                                     "issues": ["snapshot/expected required"]})
                    return
                result = config_snapshots.restore_snapshot(root, name, expected)
                if result.get("restored"):
                    self._snapshot_hook()
                    self._json(200, result)
                else:
                    self._json(409 if "conflict" in result else 404, result)
            elif path == "/admin/security/enable":
                self._handle_security_enable(self._read_body())
            elif path == "/admin/security/keys":
                self._handle_security_create_key(self._read_body())
            elif path == "/admin/security/keys/revoke":
                self._handle_security_revoke(self._read_body())
            elif path == "/admin/packs/policy":
                self._handle_packs_policy(self._read_body())
            elif path == "/admin/pools/validate":
                # 块4 T2：只验不写（与 PUT 同一校验器、同一错误形状）
                self._handle_validate_pools(self._read_body())
            elif path == "/admin/pools/dry-run":
                # 块4 T3：真实选择函数的零副差别名（R2）
                self._handle_pools_dry_run(self._read_body())
            elif path == "/admin/pools/servable-models":
                # 0.1.29 F05：管理面池可服务清单投影（与数据面发现同视图）
                self._handle_pools_servable_models(self._read_body())
            elif path == "/admin/pools/real-test":
                # 0.1.30 MP08（D10，#133 契约已批）：管理面实发测试——显式触发、
                # 1-token 强制、走池路径全链（选择/回退/桥/记账真实发生）
                self._handle_pools_real_test(self._read_body())
            elif path == "/admin/packs/install":
                self._handle_packs_install(self._read_body())
            elif path == "/admin/packs/uninstall":
                self._handle_packs_uninstall(self._read_body())
            elif path.startswith("/admin/engines/"):
                self._handle_engine_action(path)
            elif path == "/admin/cloud/providers":
                self._handle_cloud_add(self._read_body())
            elif path == "/admin/oauth/login":
                # 块10 O4 S2：发起 OAuth Device 授权流（掩码设备码面返回）
                self._handle_oauth_login(self._read_body())
            elif path == "/admin/quota/refresh":
                # 块10 O4 S4 + Phase 6 N3：强制刷余量视图（经统一出口决策）
                self._json(200, _quota_store.view(force=True),
                           headers={"Cache-Control": "no-store"})
            elif path == "/admin/cloud/reload":
                # 终审 I-E9：CloudReloadResponse = {status, providers: n, cloud_models: n}
                _view = self._cloud_view()
                self._json(200, {"status": "reloaded",
                                 "providers": len(_view["providers"]),
                                 "cloud_models": len(_view["models"])})
            elif path == "/admin/cloud/discover":
                self._handle_cloud_discover(self._read_body())
            elif path == "/admin/cloud/test":
                self._handle_cloud_test(self._read_body())
            elif path == "/admin/cloud/provider-test":
                self._handle_cloud_provider_test(self._read_body())
            elif path == "/admin/cloud/provider-models":
                self._handle_cloud_provider_models(self._read_body())
            elif path == "/admin/cloud/provider-update":
                self._handle_cloud_provider_update(self._read_body())
            elif path == "/admin/cloud/provider-alias":
                self._handle_cloud_provider_alias(self._read_body())
            elif path == "/admin/import/preview":
                self._handle_import_preview(self._read_body())
            elif path == "/admin/import/apply":
                self._handle_import_apply(self._read_body())
            elif path == "/admin/network/preview":
                # Phase 6 N4（T-30）：零网络零副作用出口决策预览
                try:
                    payload = json.loads(self._read_body())
                except ValueError:
                    payload = None
                st, res = network_handlers.handle_preview_network(
                    root, egress_env, payload, cli_proxy_mode=cli_proxy_mode)
                self._json(st, res, headers={"Cache-Control": "no-store"})
            elif path == "/admin/network/test":
                # Phase 6 N4（T-30）：受控连接阶段诊断（已保存配置 + 确认 + 零模型生成）
                try:
                    payload = json.loads(self._read_body())
                except ValueError:
                    payload = None
                st, res = network_handlers.handle_test_network(
                    root, egress_env, payload, cli_proxy_mode=cli_proxy_mode)
                self._json(st, res, headers={"Cache-Control": "no-store"})
            else:
                self._json(404, {"error": "not_found", "path": path})

        def do_DELETE(self):
            if not self._guard_local():
                return
            if not self.server.enter_request():
                self._json(503, {"error": "server_draining", "detail": "网关正在排空停机"})
                return
            try:
                self._do_DELETE_inner()
            finally:
                self.server.leave_request()

        def _do_DELETE_inner(self):
            path = urlsplit(self.path).path
            if path == "/admin/cloud/providers":
                self._handle_cloud_delete(self._read_body())
            elif path.startswith("/admin/oauth/"):
                # 块10 O4 S2：注销删档 + 撤销尽力而为
                self._handle_oauth_delete(path[len("/admin/oauth/"):])
            elif path.startswith("/admin/engines/presets/custom/"):
                self._handle_engines_presets_custom_delete(path[len("/admin/engines/presets/custom/"):])
            else:
                self._json(404, {"error": "not_found", "path": path})

        def _guard_local(self) -> bool:
            """终审 C4：非安全方法逐请求校验 Origin（若带）与 Host 须回环。
            0.1.x admin 无鉴权（回环 + 本机控制台裁定），浏览器跨源 CSRF 是
            主要残面：恶意页面可用用户浏览器对 127.0.0.1 发 POST。curl/SDK
            （无 Origin、Host=回环）不受影响；控制台同源（回环 Origin）放行。"""
            host_name = _host_header_name(self.headers.get("Host") or "")
            if host_name and not _is_loopback_name(host_name):
                self._json(403, {"error": "untrusted_origin",
                                 "detail": "Host 非回环（拒绝跨源管理写）"})
                return False
            origin = self.headers.get("Origin")
            if origin:
                o = urlsplit(origin).hostname or ""
                if not _is_loopback_name(o):
                    self._json(403, {"error": "untrusted_origin",
                                     "detail": "Origin 非回环（拒绝跨源写）"})
                    return False
            return True

        # ---------- 管理：CAS 写入 ----------
        def _guard_api_key(self, anomaly_model: str) -> bool:
            """数据面发现面 key 门禁（/v1/models 契约抽离，S4 池模型视图
            复用同一门禁）：Authorization Bearer 优先、缺席回落首个 x-api-key；
            policy off 放行；缺失/停用/过期/非法 expires_at → 401
            invalid_api_key（异常账发射后调用方直接返回）。"""
            auth = self.headers.get("Authorization")
            key = ""
            if auth is not None:
                if auth.startswith("Bearer "):
                    key = auth[len("Bearer "):].strip()
            else:
                xkey = self.headers.get_all("x-api-key") or []
                key = (xkey[0] if xkey else "").strip()
            with _ADMIN_WRITE_LOCK:
                sec_policy = (config.read_security(root)["security"] or {}).get("policy")
                kentries = config.read_keys(root).get("keys", [])
                kmatch = next((e for e in kentries
                               if key and config.key_value(root, e) == key), None)
            if sec_policy == "off":
                return True
            reject = None
            if kmatch is None:
                reject = "密钥缺失或不在授权清单（检查 agent 配置的 key）"
            elif kmatch.get("enabled") is False:
                reject = "密钥已停用（enabled=false）"
            else:
                exp = _parse_expires_at(kmatch.get("expires_at"))
                if exp is None and kmatch.get("expires_at") is not None:
                    reject = "密钥过期时间非法（fail-closed）"
                elif exp is not None and exp <= datetime.now(timezone.utc):
                    reject = "密钥已过期（expires_at）"
            if reject is not None:
                self._emit("auth", "warning", anomaly_model, 401,
                           "invalid_api_key 拒绝", reject)
                self._json(401, {"error": "invalid_api_key"})
                return False
            return True

        def _telemetry_detail_allowed(self) -> bool:
            """S3c-3（安全评审五批 #1）：暴露池/模型遥测明细读面的**共享授权
            策略**。事实链（已核实）：/api 读面 0.1.x 本就不门控——回环绑定即
            边界（__main__ 拒非回环绑定："admin API 未鉴权"），_guard_local 的
            Origin/Host 回环守卫仅覆盖写面；console 同源 fetch 不带凭据，且
            常规路径渲染 /api/requests 的 model/upstream 身份列。路由清单：
            /api/metrics（by_pool/by_model 双表段）、/api/requests（原始
            pool_summary 逐跳轨迹）、/metrics scrape（模型标签序列）。

            判定：policy off 恒放行；非 off 按数据面同一钥匙库校验
            （Bearer/x-api-key、enabled、expires_at 同规——与 _guard_api_key
            同判据，但不发 401/异常账：调用方降级为受限面——兼容面保留
            （totals/行骨架/核心序列 + 身份列），受保护明细（双表/原始
            summary/模型标签序列）剔除；console 常规路径不锁死。"""
            auth = self.headers.get("Authorization")
            key = ""
            if auth is not None:
                if auth.startswith("Bearer "):
                    key = auth[len("Bearer "):].strip()
            else:
                xkey = self.headers.get_all("x-api-key") or []
                key = (xkey[0] if xkey else "").strip()
            with _ADMIN_WRITE_LOCK:
                sec_policy = (config.read_security(root)["security"] or {}).get("policy")
                kentries = config.read_keys(root).get("keys", [])
                kmatch = next((e for e in kentries
                               if key and config.key_value(root, e) == key), None)
            if sec_policy == "off":
                return True
            if kmatch is None or kmatch.get("enabled") is False:
                return False
            exp = _parse_expires_at(kmatch.get("expires_at"))
            if exp is None and kmatch.get("expires_at") is not None:
                return False  # expires_at 非法 fail-closed（数据面同规）
            if exp is not None and exp <= datetime.now(timezone.utc):
                return False
            return True













        def _handle_requests_list(self) -> None:
            qs = parse_qs(urlsplit(self.path).query)
            try:
                limit = int(qs.get("limit", ["50"])[0])
            except ValueError:
                limit = 50
            limit = max(1, min(limit, 500))
            rows = log.recent(limit)
            # S3e-2（安全评审六批 #2，收窄 S3c-3 初版）：受限行改**显式白
            # 名单**——身份字段（model/upstream/provider/key_name）与原始
            # pool_summary 一律留在 detail 门内（含 console：无凭据明细为
            # 降级态，接钥匙面=S7 事项）；行骨架（ts/route/status/耗时/
            # 字节/tokens 计数面）保留。
            if not self._telemetry_detail_allowed():
                rows = [{k: v for k, v in row.items()
                         if k in _REQUESTS_ROW_SAFE_FIELDS} for row in rows]
                self._json(200, {"requests": rows,
                                 "restricted_sections": ["requests.detail"]},
                           headers={"Cache-Control": "no-store"})
                return
            # S3c-1 同理据：本路由自 S3c-3 起为凭据差异化响应——两态同加
            # no-store（privileged 响应可缓存即旁路面）。
            self._json(200, {"requests": rows},
                       headers={"Cache-Control": "no-store"})

        def _handle_request_detail(self, raw_id: str) -> None:
            """R3 · T-15：/api/requests/<id> 单行详情（FR-15 按关联号跳转的
            数据源）。门禁/投影与列表同构：受限态行骨架（_REQUESTS_ROW_SAFE_
            FIELDS——id/ts/route/status/计数面）+ restricted_sections；明细态
            全行（含 pool_summary 轨迹，读取沿白名单投影已内建）；不存在或
            非数字 id → 404（不区分两种缺失，不探账面存在性）。"""
            if not raw_id.isdigit():
                self._json(404, {"error": "not_found"})
                return
            row = log.get(int(raw_id))
            if row is None:
                self._json(404, {"error": "not_found"})
                return
            if not self._telemetry_detail_allowed():
                safe = {k: v for k, v in row.items()
                        if k in _REQUESTS_ROW_SAFE_FIELDS}
                self._json(200, {**safe,
                                 "restricted_sections": ["requests.detail"]},
                           headers={"Cache-Control": "no-store"})
                return
            # C2 · T-19（FR-19）：明细态附带**读时估值**——计量行逐笔按其
            # 自身时点匹配价目区间（键=provider/actual_model/币种）；同键
            # 多币种各自成行（按币种独立核对）；无计量行（C1 前旧行）→
            # 空表，不虚构金额。金额为精确十进制字符串（展示层舍入），
            # missing 指名缺价列或 usage_unknown:<C1 原因> 直通。
            prices = pricing.load_prices(root)
            cost = []
            for a in log.attempts_of(int(raw_id)):
                currencies = sorted({e.get("currency")
                                     for e in prices.get("prices") or []
                                     if isinstance(e, dict)
                                     and e.get("provider") == a.get("provider")
                                     and e.get("model") == a.get("actual_model")
                                     and isinstance(e.get("currency"), str)})
                for cur in (currencies or [None]):
                    cost.append(pricing.value_event(
                        provider=a.get("provider") or "",
                        model=a.get("actual_model") or "",
                        currency=cur,
                        tokens_in=a.get("tokens_in"),
                        cache_read=a.get("cache_read"),
                        cache_creation=a.get("cache_creation"),
                        tokens_out=a.get("tokens_out"),
                        usage_known=(a.get("usage_known") == 1),
                        unknown_reason=a.get("unknown_reason"),
                        ts=a.get("ts") or "", prices=prices))
            self._json(200, {**row, "cost": {"attempts": cost}},
                       headers={"Cache-Control": "no-store"})

        # ---------- 云端块（0.1.5 P1）：/admin/cloud IF 契约原样 ----------




        # ---------- 块10 O4 S3：账号池选号注入 ----------




        # ---------- 块10 O4 S2：OAuth 管理面 ----------














        # ---------- 双协议推理代理 ----------
        def _snapshot_routing_state(self) -> tuple[dict, dict, dict]:
            """T2（v0.1.40 用户工作单）：直连路径单锁快照——engines/cloud/
            upstreams 在单次 _ADMIN_WRITE_LOCK 段内一次读全（S5b #2 同代
            纪律对齐 _handle_pool_inference）；调用方持快照完成寻址/凭据/
            转发，管理写在途提交不再产出混代直连出站。鉴权面读取（派发段）
            先于本快照：两代各司其职（鉴权用派发代、路由/转发用快照代）。"""
            with self.deps._ADMIN_WRITE_LOCK:
                return (config.read_engines(root)["engines"],
                        cloud_mod.read_cloud(root)["providers"],
                        config.read_effective_upstreams(root)["upstreams"])

        def _handle_inference(self, path: str, *, route: str | None = None,
                              forced_pool: str | None = None) -> None:
            """S4 入口 2（#92 §2.1.3）可选形态：route = 记账 route 列（/pool
            原始入站路径，缺省 = path）；forced_pool = 路径入口锁定的池名
            （归一 fabric-<name>）——请求体 model 名不参与路由。"""
            t0 = time.monotonic()
            # 终审 I-C：审计名逐请求重置——keep-alive 连接上前一请求的 key_name
            # 不得残留到无凭据的后继请求
            self._req_key_name = None
            # S2：responses 出站适配旗标（逐请求重置——keep-alive 同 I-C 则）
            self._resp_mode = False
            req_route = route or path
            body = self._read_body()
            try:
                payload = json.loads(body, object_pairs_hook=_json_pairs_no_dupes)
                model = payload.get("model") if isinstance(payload, dict) else None
            except json.JSONDecodeError:
                # 记账先于响应：HTTP/1.1 + Content-Length 下客户端收到体即继续，
                # 先 _json 后记账会让紧跟的 /api/requests、/api/anomalies 查询读到旧账
                self._record(req_route, None, None, 400, _ms(t0), len(body), 0,
                             "invalid_json")
                self._emit("config", "info", None, 400, "invalid_json",
                           "请求体不是合法 JSON（客户端序列化问题）")
                self._json(400, {"error": "invalid_json"})
                return

            except ValueError:
                # 自动评审 #3：重复成员名（object_pairs_hook raise；JSONDecodeError
                # 先于本分支捕获，此处只剩 hook 的普通 ValueError）——与 invalid_json
                # 同一记账形态，独立原因留审计痕。
                self._record(req_route, None, None, 400, _ms(t0), len(body), 0,
                             "duplicate_json")
                self._emit("config", "info", None, 400, "duplicate_json",
                           "请求体含重复 JSON 成员名（拒绝歧义模型选择子）")
                self._json(400, {"error": "duplicate_json"})
                return

            key = ""
            # 0.1.7 头优先级契约：Authorization 在场（任何形态）→ 仅 Bearer 形有效，
            # 失败不回落 x-api-key（「兜底」只指 Authorization 缺席）；缺席时取首个
            # x-api-key 值为唯一候选（同一钥匙库，Anthropic SDK / ANTHROPIC_API_KEY）。
            # 重复头取首值（get_all[0]：出现顺序有公开文档保证；.get 对重复头的
            # 选取无公开契约），不遍历候选。
            auth = self.headers.get("Authorization")
            if auth is not None:
                if auth.startswith("Bearer "):
                    key = auth[len("Bearer "):].strip()
            else:
                xkey = self.headers.get_all("x-api-key") or []
                key = (xkey[0] if xkey else "").strip()
            # P2（D2/D4）：policy off 跳过鉴权（仍记账）；enabled=false 与过期 key 拒绝。
            # 对外 401 契约不变（invalid_api_key），原因入异常账。
            # 块1 评审收紧：鉴权与路由同一有效代——security/keys/命中解析与
            # 有效上游快照一次锁内读全，401 判定与路由共用这份代（提交不再能
            # 从两读之间楔入半代）。在途请求保持捕获时的目标与凭据。
            with _ADMIN_WRITE_LOCK:
                sec_policy = (config.read_security(root)["security"] or {}).get("policy")
                kentries = config.read_keys(root).get("keys", [])
                # A2：命中比对走 secrets 解析（条目无内联明文；旧形回落 key 字段）
                kmatch = next((e for e in kentries
                               if key and config.key_value(root, e) == key), None)
                view = config.read_effective_upstreams(root)
                # S5b #2：池域快照移入 _handle_pool_inference 单一事务锁
                #（pools+有效上游+engines+cloud 同代读全；派发处不再预读）
            # D5：本请求命中的 key 标识（审计列；name 优先、缺省回落 id——旧条目无 name；
            # 401 无身份行为 NULL，路由后续行沿用）
            self._req_key_name = (kmatch.get("name") or kmatch.get("id")) if kmatch else None
            if sec_policy != "off":
                reject = None
                if kmatch is None:
                    reject = "密钥缺失或不在授权清单（检查 agent 配置的 key）"
                elif kmatch.get("enabled") is False:
                    reject = "密钥已停用（enabled=false）"
                else:
                    exp = _parse_expires_at(kmatch.get("expires_at"))
                    if exp is None and kmatch.get("expires_at") is not None:
                        reject = "密钥过期时间非法（fail-closed）"
                    elif exp is not None and exp <= datetime.now(timezone.utc):
                        reject = "密钥已过期（expires_at）"
                if reject is not None:
                    self._record(req_route, model, None, 401, _ms(t0), len(body),
                                 0, "invalid_api_key")
                    self._emit("auth", "warning", model, 401, "invalid_api_key 拒绝", reject)
                    self._json(401, {"error": "invalid_api_key"})
                    return

            # S2（0.1.19，#92 §2.2.1）：无状态 /v1/responses 入站适配——
            # 状态门禁 fail-closed（网关绝不建会话状态库）+ 请求体映射至
            # Chat Completions（R-O2-2：0.1.19 无原生 responses 目标，
            # native_responses 声明字段预留未用——一律映射）。此后 path
            # 协议面 = chat，复用既有寻址/池选/桥转发与记账；req_route
            # 保持 /v1/responses（记账 route 列 = 真实入站路由）。
            if path == RESPONSES:
                self._resp_mode = True
                resp_original = payload  # Q38 T2：原形暂存（native 直发体源）
                reject_state = responses_state_reject(payload)
                if reject_state is not None:
                    self._record(req_route, model, None, 400, _ms(t0),
                                 len(body), 0, "unsupported_stateful_response")
                    self._emit("routing", "warning", model, 400,
                               "unsupported_stateful_response",
                               "responses 状态门禁拒绝（网关无会话状态库，fail-closed）",
                               "去掉 previous_response_id，随请求携带完整 input 重放")
                    self._json(400, _responses_error_envelope(
                        reject_state, code="unsupported_stateful_response"))
                    return
                try:
                    payload = responses_to_chat(payload)
                except (TypeError, ValueError, AttributeError, KeyError):
                    self._record(req_route, model, None, 400, _ms(t0),
                                 len(body), 0, "invalid_request")
                    self._emit("routing", "warning", model, 400,
                               "invalid_request",
                               "/v1/responses 请求体形状非法（入站适配拒收）")
                    self._json(400, _responses_error_envelope(
                        "/v1/responses 请求体形状非法"
                        "（instructions/input/tools 映射拒收）"))
                    return
                body = json.dumps(payload).encode()
                path = CHAT_COMPLETIONS   # 协议分派 = chat（记账 req_route 不变）
            else:
                resp_original = None  # Q38 T2：非 responses 入站恒无原形

            # S4 入口 2（#92 §2.1.3）：路径前缀入口——池由 URL 锁定，先于
            # fabric- 前缀判定（请求体即便写 fabric-* 也不改道：路由唯一
            # 事实源是路径；请求体 model 名原样保留记账）。
            if forced_pool is not None:
                return self._handle_pool_inference(
                    path, forced_pool, payload, body, t0,
                    route=req_route,
                    original_model=model if isinstance(model, str) else None,
                    acct_original_model=True, resp_original=resp_original)

            # 块4 T5（R5）：池名分支先于 engine/upstream/cloud 三级——fabric- 前缀
            # 判定最前（命名空间互斥由写校验保证，评审 I3）；S5b #2 池域单一
            # 事务快照在处理器内一次读全。
            if isinstance(model, str) and model.startswith("fabric-"):
                return self._handle_pool_inference(
                    path, model, payload, body, t0, route=req_route,
                    resp_mode=self._resp_mode,
                    resp_original=resp_original)

            # D4 对等模型源解析（块7 O1 S5，#92 §2.2.2）：<source>/<model> 显式
            # 寻址 + 裸名确定性解析（本地就绪引擎 > default_route 远程源 > 字典
            # 序首启用源 > cloud 既有解析）；跨源同名不再互斥（D4 裁决行）。
            # 解析只定转发目标，不写任何配置域；无命中 → 既有 404 no_route。
            # bridge 三态（0.1.19 S1 反向桥起）：False=协议匹配直通（原生
            # 短路，仅别名/池改写最小替换）| True=正向桥（Anthropic 入站 ×
            # OpenAI 上游，响应转回 Anthropic 形）| "reverse"=反向桥
            # （OpenAI Chat 入站 × Anthropic 原生上游，响应转回 OpenAI 形）
            bridge = False
            cloud_route = False  # A-B1/A-B3：云分支旗标（显式 UA / 同目标重试）
            req_provider = None  # 块10 O4 S6：provider 归属记账（云端转发）
            # Q03 #21 契约①：目标 record 的 anthropic 面鉴权 scheme（engine
            # 分支用缺省=D1 引擎不入 MaaS 鉴权面；cloud/upstream 分支随 record）
            auth_scheme = "x-api-key"
            engines_cfg, cproviders, routing_upstreams = \
                self._snapshot_routing_state()
            resolved = self._resolve_direct_target(
                model if isinstance(model, str) else None,
                engines_cfg, routing_upstreams, cproviders)
            if resolved is None:
                self._record(req_route, model, None, 404, _ms(t0), len(body), 0, "no_route")
                self._emit("routing", "warning", model, 404, "no_route",
                           "模型未声明于任何引擎、上游或云端（检查路由配置）")
                self._err_json(404, {"error": "no_route", "model": model})
                return
            eng_id = resolved[1] if resolved[0] == "engine" else None
            if eng_id is not None:
                es = resolved[2]
                # 0.1.73 P3（K09 任务防串）：/v1/chat/completions、/v1/messages、
                # /v1/responses 均属 llm 会话面；非 llm 任务（embedding/rerank 等）
                # 在转发前硬拒且零出站。
                eng_task = (es.get("task") or "llm") if isinstance(es, dict) else "llm"
                if eng_task != "llm":
                    self._record(req_route, model, eng_id, 400, _ms(t0), len(body), 0,
                                 "task_mismatch")
                    self._emit("routing", "warning", model, 400, "task_mismatch",
                               f"本地引擎任务类型 {eng_task} 不支持会话推理（要求 llm）",
                               f"engine={eng_id} task={eng_task}")
                    self._err_json(400, {"error": "task_mismatch",
                                         "engine": eng_id,
                                         "task": eng_task,
                                         "required_task": "llm"})
                    return
                # D4 寻址改写：转发模型名 = 引擎声明形（local/<m> → <m>；
                # 记账 model 列保留客户端请求名——与云别名「记账用原名」同则）
                addr_aliased = resolved[3] != model
                if addr_aliased:
                    payload["model"] = resolved[3]
                # E7：能力包卸载在途 → 数据面 503（窗口可见；卸载完成自然 404 化）
                prec = packs_mod.read_state(root)["packs"].get(eng_id)
                if prec and prec.get("stage") == "removing":
                    self._record(req_route, model, eng_id, 503, _ms(t0), len(body), 0,
                                 "pack_uninstalling")
                    self._err_json(503, {"error": "pack_uninstalling",
                                         "engine": eng_id})
                    return
                if mgr.switch_target is not None and mgr.switch_target != eng_id:
                    self._record(req_route, model, eng_id, 503, _ms(t0), len(body), 0,
                                 "engine_switching")
                    self._emit("routing", "warning", model, 503, "switching（引擎切换进行中）",
                               "模型切换未完成（Retry-After 后重试）", f"engine={eng_id}")
                    self._err_json(503, {"error": "switching", "model": model},
                                   headers={"Retry-After": "30"})
                    return
                try:
                    kind, _ = mgr.classify(eng_id, es)
                except engine_mod.EngineOpError as exc:
                    if exc.http == 409:
                        self._emit("config", "info", model, 409, exc.code,
                                   "生命周期操作并发冲突（操作方为管理面）", f"engine={eng_id}")
                    self._err_json(exc.http, {"error": exc.code,
                                              "detail": exc.detail})
                    return
                if mgr.store.get_sleeping() == eng_id:
                    self._record(req_route, model, eng_id, 503, _ms(t0), len(body), 0,
                                 "engine_sleeping")
                    self._emit("routing", "info", model, 503, "engine_sleeping",
                               "引擎处于睡眠态（经控制台 wake 或直接请求唤醒）", f"engine={eng_id}")
                    self._err_json(503, {"error": "engine_sleeping",
                                         "engine": eng_id})
                    return
                if kind == "foreign":
                    self._record(req_route, model, eng_id, 503, _ms(t0), len(body), 0,
                                 "engine_foreign")
                    self._emit("routing", "info", model, 503, "engine_foreign",
                               "引擎端口被外部进程持有（AF 不越权处置）", f"engine={eng_id}")
                    self._err_json(503, {"error": "engine_foreign",
                                         "engine": eng_id,
                                         "detail": "端口由非 AF 账本进程持有（只读观测）"})
                    return
                if kind != "owned":
                    self._record(req_route, model, eng_id, 503, _ms(t0), len(body), 0,
                                 "engine_unavailable")
                    self._emit("routing", "warning", model, 503, "engine_unavailable",
                               "引擎未启动（控制台启动或检查引擎配置）", f"engine={eng_id}")
                    self._err_json(503, {"error": "engine_unavailable",
                                         "engine": eng_id,
                                         "detail": "引擎未运行（控制台可启动）"})
                    return
                # 0.1.73 P3（K07/K08 统一受管资格门）：受管引擎须同时通过租约/
                # 代际准入与同代模型级证据校验，否则 503 local_not_ready 零出站。
                if engine_mod.is_managed_spec(es):
                    elig = mgr.managed_eligibility(eng_id, es, required_task="llm")
                    if not elig["eligible"]:
                        err_code = ("task_mismatch" if elig["reason"] == "task_mismatch"
                                    else "local_not_ready")
                        http_code = 400 if err_code == "task_mismatch" else 503
                        self._record(req_route, model, eng_id, http_code, _ms(t0),
                                     len(body), 0, err_code)
                        self._emit("routing", "warning", model, http_code, err_code,
                                   f"受管本地引擎不满足统一就绪资格（{elig['reason']}）",
                                   f"engine={eng_id} reason={elig['reason']}")
                        self._err_json(http_code, {
                            "error": err_code,
                            "reason": elig["reason"],
                            "engine": eng_id,
                            "instance_id": elig.get("instance_id"),
                            "generation": elig.get("generation"),
                        })
                        return
                target_id = eng_id
                # S9b-加2：所有权门捕获运行代——准入（request_begin）须同代
                _af_gate_gen = mgr.current_generation(eng_id)
                base_url = f"http://127.0.0.1:{es['port']}"
                eng_key = es.get("api_key") or ""
                # A1b（引擎分支）：引擎无 ingress 声明 → 判定序 1 跳过（gate 不适用）；
                # anthropic_native: true 声明引擎原生说 Anthropic → verbatim 直通
                # （判定序 2），否则 OpenAI-only → 转发前转 OpenAI 形（判定序 3 同款桥）
                if path == ANTHROPIC_MESSAGES and not es.get("anthropic_native"):
                    upstream_body = self._translate_messages_or_none(payload)
                    if upstream_body is None:
                        # 畸形 /v1/messages → 400 Anthropic 信封，不 500（I18）
                        self._record(req_route, model, eng_id, 400, _ms(t0),
                                     len(body), 0, "invalid_request")
                        self._emit("routing", "warning", model, 400,
                                   "invalid_request",
                                   "/v1/messages 请求体形状非法（转换桥拒收）")
                        self._json(400, translate_mod.map_upstream_error(
                            400, b"invalid request body")[1])
                        return
                    upstream_path = CHAT_COMPLETIONS
                    bridge = True
                elif path == CHAT_COMPLETIONS and es.get("anthropic_native") \
                        and not es.get("openai_native"):
                    # 反向桥（0.1.19 S1，#92 §2.2.1）：OpenAI Chat 入站 ×
                    # 仅 anthropic_native 引擎 → /v1/messages 转发（0.1.71 G4：
                    # 若同时声明 openai_native=True 则双协议各自 verbatim 直通）
                    upstream_body = self._translate_chat_or_none(payload)
                    if upstream_body is None:
                        # 畸形 /v1/chat/completions → 400 OpenAI 信封，不 500
                        self._record(req_route, model, eng_id, 400, _ms(t0),
                                     len(body), 0, "invalid_request")
                        self._emit("routing", "warning", model, 400,
                                   "invalid_request",
                                   "/v1/chat/completions 请求体形状非法（反向桥拒收）")
                        self._json(400, anthropic_reverse.
                                   map_upstream_error_to_chat(
                                       400, b"invalid request body")[1])
                        return
                    upstream_path = ANTHROPIC_MESSAGES
                    bridge = "reverse"
                else:
                    # D4 寻址改写：寻址形态转发需重组 body（verbatim 仅限未
                    # 改名——终审 I5 同则）；桥路径已在上方随 payload 改写
                    upstream_body = (json.dumps(payload).encode()
                                     if addr_aliased else body)
                    upstream_path = path
                    bridge = False
            else:
                # view 已在鉴权时与 keys 同锁同代捕获（块1 评审收紧）——
                # profiles/bindings/凭据一次读全，管理读与新请求同一有效代；
                # 在途请求保持捕获时的目标与凭据（旧在途不换 stub 不换凭据）。
                # D4 S5：upstream 分支目标由 _resolve_direct_target 定出
                #（<profile>/<model> 显式寻址或裸名确定性解析 tier2/tier3）
                found = ((resolved[1], resolved[2])
                         if resolved[0] == "upstream" else None)
                if found is None:
                    # 第三路由类（0.1.5 P1 → D4 S5）：cloud 分支目标已由上方
                    # _resolve_direct_target 定出（<provider>/<model> 显式寻址
                    # 或裸名解析既有 cloud 契约——别名→规范形→可达地板同序）；
                    # 无命中已在解析返回 None 处 404 no_route。
                    provider_name, target_model = resolved[1], resolved[2]
                    crec = resolved[3]
                    target_id = f"cloud:{provider_name}"
                    cloud_route = True
                    req_provider = provider_name  # S6：provider 归属记账
                    # Q03 #21：provider record 的 anthropic 面鉴权 scheme
                    auth_scheme = crec.get("anthropic_auth") or "x-api-key"
                    # 块10 O4 S3 注入点：OAuth 账号池选号替换静态 api_key
                    eng_key, oauth_account_id = self._cloud_credential(
                        provider_name, crec)
                    aliased = target_model != model
                    if aliased:
                        payload["model"] = target_model  # 别名/短名 → 转发全名（记账用原名）
                    # 云 base 是 API 根（含 /v1，IF 约定）——转发拼端点后缀，不得再加全路径
                    if path == ANTHROPIC_MESSAGES:
                        # A1b 统一判定序（云分支）：per-protocol base 绑定不转换的旧语义
                        # 废止——双 base → anthropic_base 原生直通（判定序 2）；
                        # 仅 openai_base → 网关桥接（判定序 3）；两者皆缺 → no_route。
                        anth_base = crec.get("anthropic_base")
                        if anth_base:
                            base_url = anth_base
                            upstream_body = native_messages_bytes(
                                payload, None if aliased else body)
                            # A-B11：双约定兼容（尾 /v1 → +/messages；裸 base →
                            # +/v1/messages，IF forwarder.py:375-379 同构）
                            upstream_path = _anthropic_messages_path(anth_base)
                            bridge = False
                        else:
                            base_url = crec.get("openai_base")
                            if not base_url:
                                self._record(req_route, model, provider_name, 404, _ms(t0),
                                             len(body), 0, "no_route",
                                             provider=req_provider)
                                self._emit("routing", "warning", model, 404, "no_route",
                                           "云端 provider 未配置可服务 anthropic 的 base"
                                           "（检查 provider 编辑）",
                                           f"cloud={provider_name}")
                                self._json(404, {"error": "no_route", "model": model})
                                return
                            upstream_body = self._translate_messages_or_none(payload)
                            if upstream_body is None:
                                # 畸形 /v1/messages → 400 Anthropic 信封，不 500（I18）
                                self._record(req_route, model, target_id, 400, _ms(t0),
                                             len(body), 0, "invalid_request",
                                             provider=req_provider)
                                self._emit("routing", "warning", model, 400,
                                           "invalid_request",
                                           "/v1/messages 请求体形状非法（转换桥拒收）")
                                self._json(400, translate_mod.map_upstream_error(
                                    400, b"invalid request body")[1])
                                return
                            # 审计 D2a（2026-12-15）：桥转发路径经 _openai_chat_path
                            # 按 base 双约定归一（尾 /v1 不双写、裸 base 补 /v1）。
                            upstream_path = _openai_chat_path(base_url)
                            bridge = True
                    else:
                        base_url = crec.get("openai_base")
                        if not base_url:
                            # 反向桥（0.1.19 S1）：仅声明 anthropic_base 的
                            # provider——OpenAI Chat 入站映射为 /v1/messages
                            anth_base = crec.get("anthropic_base")
                            if not anth_base:
                                self._record(req_route, model, provider_name, 404,
                                             _ms(t0), len(body), 0,
                                             "no_route", provider=req_provider)
                                self._emit("routing", "warning", model, 404,
                                           "no_route",
                                           "云端 provider 未配置该协议的 base（检查 provider 编辑）",
                                           f"cloud={provider_name}")
                                self._err_json(404, {"error": "no_route",
                                                     "model": model})
                                return
                            base_url = anth_base
                            upstream_body = self._translate_chat_or_none(payload)
                            if upstream_body is None:
                                # 畸形 /v1/chat/completions → 400 OpenAI 信封
                                self._record(req_route, model, target_id, 400,
                                             _ms(t0), len(body), 0,
                                             "invalid_request",
                                             provider=req_provider)
                                self._emit("routing", "warning", model, 400,
                                           "invalid_request",
                                           "/v1/chat/completions 请求体形状非法（反向桥拒收）")
                                self._json(400, anthropic_reverse.
                                           map_upstream_error_to_chat(
                                               400, b"invalid request body")[1])
                                return
                            # A-B11 双约定（尾 /v1 → +/messages；裸 base →
                            # +/v1/messages，IF forwarder.py:375-379 同构）
                            upstream_path = _anthropic_messages_path(anth_base)
                            bridge = "reverse"
                        else:
                            upstream_body = (json.dumps(payload).encode()
                                             if aliased else body)
                            # 审计 D2b（2026-12-15）：云端直连路径经 _openai_chat_path
                            # 按 base 双约定归一——裸拼此前致上游 404（M1 实证）。
                            upstream_path = _openai_chat_path(base_url)
                else:
                    target_id, upstream = found
                    eng_key = upstream["api_key"]
                    # Q03 #21：upstream record 的 anthropic 面鉴权 scheme
                    auth_scheme = upstream.get("anthropic_auth") or "x-api-key"
                    # D4 寻址改写：转发模型名 = profile 声明形（<profile>/<m> →
                    # <m>；记账 model 列保留客户端请求名——云别名同则）
                    addr_aliased = resolved[3] != model
                    if addr_aliased:
                        payload["model"] = resolved[3]
                    if path == ANTHROPIC_MESSAGES:
                        # A1b 统一判定序（upstream 分支）：
                        # 1) ingress.anthropic == false → 显式 404 带原因，不静默回退
                        #    到同模型其他上游/云端（声明即边界；S5b #1 共享
                        #    ingress 判定函数——池候选转发同门同判）；
                        # 2) 双端点 binding（anthropic_base_url）→ 原生直通（0.1.7 契约）；
                        # 3) 仅 openai_base_url → 网关桥接（anthropic→openai）。
                        if not _profile_ingress_allows(upstream, "anthropic"):
                            self._record(req_route, model, target_id, 404, _ms(t0),
                                         len(body), 0, "anthropic_ingress_disabled")
                            self._emit("routing", "warning", model, 404,
                                       "anthropic_ingress_disabled",
                                       "上游声明不接纳 anthropic 入口"
                                       "（检查 profile ingress.anthropic）",
                                       f"upstream={target_id}")
                            self._json(404, {"error": "anthropic_ingress_disabled",
                                             "model": model})
                            return
                        base_url = (upstream.get("anthropic_base_url")
                                    or upstream["openai_base_url"])
                        if upstream.get("anthropic_base_url"):
                            upstream_body = native_messages_bytes(
                                payload, None if addr_aliased else body)
                            upstream_path = path
                            bridge = False
                        else:
                            upstream_body = self._translate_messages_or_none(payload)
                            if upstream_body is None:
                                # 畸形 /v1/messages → 400 Anthropic 信封，不 500（I18）
                                self._record(req_route, model, target_id, 400, _ms(t0),
                                             len(body), 0, "invalid_request")
                                self._emit("routing", "warning", model, 400,
                                           "invalid_request",
                                           "/v1/messages 请求体形状非法（转换桥拒收）")
                                self._json(400, translate_mod.map_upstream_error(
                                    400, b"invalid request body")[1])
                                return
                            upstream_path = CHAT_COMPLETIONS
                            bridge = True
                    else:
                        # S5b #1：ingress.openai == false → 显式 404（与
                        # anthropic 门同族对称；池候选转发同门同判）
                        if not _profile_ingress_allows(upstream, "openai"):
                            self._record(req_route, model, target_id, 404, _ms(t0),
                                         len(body), 0, "openai_ingress_disabled")
                            self._emit("routing", "warning", model, 404,
                                       "openai_ingress_disabled",
                                       "上游声明不接纳 openai 入口"
                                       "（检查 profile ingress.openai）",
                                       f"upstream={target_id}")
                            self._err_json(404, {"error": "openai_ingress_disabled",
                                                 "model": model})
                            return
                        base_url = upstream["openai_base_url"]
                        # D4 寻址改写：改名需重组（verbatim 仅限未改名）
                        upstream_body = (json.dumps(payload).encode()
                                         if addr_aliased else body)
                        upstream_path = path
                        bridge = False

            # Q03 #21：四站单写口（cloud.apply_upstream_auth）——anthropic
            # 原生面 version 恒发+凭据头按 auth_scheme（x-api-key 缺省|bearer）；
            # openai 面/正向桥恒 Bearer。bridge 取值 False|True|"reverse"。
            headers = {"Content-Type": "application/json"}
            cloud_mod.apply_upstream_auth(headers, bridge,
                                          path == ANTHROPIC_MESSAGES,
                                          eng_key, auth_scheme)
            if cloud_route:
                # A-B1（块6 T9，D3-6）：云出站显式 UA（缺 UA 被云入口边缘
                # CDN 判客户端签名封禁，IF 实证）；本地/引擎/upstream 直路
                # 不带（IF local 分支无 UA 同构）
                headers["User-Agent"] = CLOUD_USER_AGENT

            # A-B3（块6 T9，R-T9-1）：直路云分支同目标重试+指数退避——
            # 429/5xx/连接错，初次 + 至多 CLOUD_DIRECT_RETRIES 次重试
            # （0.5/1/2s，IF forwarder.py:427-467 CCR 同构；故障窗延迟上限
            # +3.5s）。429 带 Retry-After 按其等待（A-B4 解析复用
            # pools.parse_retry_after，0..3600 钳制同源）。重试只发生在
            # 客户端未收任何字节之前（pre-pump），无 §6.4 重放面。
            # 安全评审处置（3 MEDIUM，随 A-B3 落）：
            # M1 重试预算不受上游操控——单一 monotonic pre-response 截止窗
            #   （CLOUD_RETRY_WINDOW_S）+ 单次等待上限 MAX_RETRY_WAIT_S（池侧
            #   同值同源）；有效 Retry-After 两条线都装不下 → 不睡不早打，
            #   限流响应原样透传客户端；每次尝试传剩余预算（A-B2 池侧传导
            #   同词汇：pre-commit socket 超时 = min(直路预算, 剩余窗)，
            #   committed 后 post-commit idle 解耦不变）；客户端断连取消
            #   未决重试。
            # M2 重试弃用旧响应不读 body 直接关（逐字节排空无墙钟）。
            # M3 非幂等云请求重放——重试集 = 429/5xx 响应（已收响应，无歧义）
            #   + connect/headers 阶段连接失败（UpstreamUnreachable.retryable）；
            #   send 中途/读超时 = 可能已送达，不重试直接失败（0.1.17 无
            #   provider 幂等键机制）；每次被重试的上游尝试独立落异常环
            #  （cloud_retry 携失败态，与最终客户端结果分离）。
            resp = None
            unreachable: proxy.UpstreamUnreachable | None = None
            attempts = (CLOUD_DIRECT_RETRIES + 1) if cloud_route else 1
            deadline = ((time.monotonic() + CLOUD_RETRY_WINDOW_S)
                        if cloud_route else None)
            resp = None
            resp_discarded = False  # 二轮 M4：区分拟交付响应与为重试丢弃的响应
            unreachable: proxy.UpstreamUnreachable | None = None
            attempts = (CLOUD_DIRECT_RETRIES + 1) if cloud_route else 1
            deadline = ((time.monotonic() + CLOUD_RETRY_WINDOW_S)
                        if cloud_route else None)
            _af_token = None
            # 块10 O4 S3：直路 OAuth 账号切号态（429 → 冷却 + 切号重试一次）
            _oauth_switch = {"account_id":
                             oauth_account_id if cloud_route else None,
                             "switched": False}
            _eg_dec = None
            if eng_id is not None:
                # S9/S9b：直路引擎在途/活动记账——占额返回代际令牌；
                # draining（S9b-3）→ 未就绪 503 改道；try/finally 恰一次释放
                _af_token = mgr.request_begin(
                    eng_id, expected_generation=_af_gate_gen)
                if _af_token is None:
                    self._record(req_route, model, eng_id, 503, _ms(t0),
                                 len(body), 0, "local_not_ready")
                    self._err_json(503, {"error": "local_not_ready",
                                         "engine": eng_id,
                                         "detail": "引擎空闲归还在途（稍后重试）"})
                    return
            else:
                # Phase 6 N3：直路统一出口决策（支持全局代理与供应商独立覆盖，
                # 策略/配置阻塞返回 503，绝不静默直连）。
                ok_eg, err_eg, _eg_dec = egress_policy.n3_guard_decision(
                    root, egress_env, target_url=base_url,
                    provider_id=(req_provider or target_id),
                    purpose="inference", cli_proxy_mode=cli_proxy_mode)
                if not ok_eg:
                    code_eg = err_eg or "policy_not_supported"
                    self._record(req_route, model, target_id, 503, _ms(t0),
                                 len(body), 0, code_eg)
                    self._emit("routing", "warning", model, 503, code_eg,
                               "出口代理策略受限或配置无效",
                               f"target={target_id} reason={code_eg}")
                    self._err_json(503, {"error": code_eg,
                                         "detail": "egress policy blocked"})
                    return
            try:
                for attempt in range(attempts):
                    if attempt > 0:
                        # 六波 6：recv(MSG_PEEK) 接收侧 EOF 不作取消信号——
                        # 取消只由截止线/传输层证据驱动；未决重试照常，
                        # 终态限流响应（含 Retry-After）照常交付
                        if deadline - time.monotonic() <= 0:
                            break  # 截止窗耗尽：不早打（二轮 M4 收场）
                    try:
                        if _eg_dec is not None and _eg_dec.route == "proxy":
                            resp = proxy.forward_with_egress(
                                base_url, upstream_path, upstream_body, headers,
                                decision=_eg_dec,
                                registry=egress_registry,
                                timeout=_DIRECT_PRE_COMMIT_TIMEOUT_S,
                                deadline=deadline if cloud_route else None,
                            )
                        elif cloud_route:
                            # 二轮 M3：pre-response I/O 全程 enforce 同一绝对截止线
                            #（forward 内 per-op 钳制 + 看门狗关连，迟到处期响应头
                            # 在切 idle 前拒绝）；流式独立 idle 仅在最终响应接受后
                            # 启用（循环不传 post_commit_idle）。块7 O1 S2：请求级
                            # read=120（直路常量），四段超时钳制见 proxy.forward
                            resp = proxy.forward(
                                base_url, upstream_path, upstream_body, headers,
                                timeout=_DIRECT_PRE_COMMIT_TIMEOUT_S,
                                deadline=deadline,
                                client=self.server.http_client)
                        else:
                            resp = proxy.forward(base_url, upstream_path,
                                                 upstream_body, headers,
                                                 client=self.server.http_client)
                        unreachable = None
                        resp_discarded = False
                    except proxy.UpstreamUnreachable as exc:
                        unreachable, resp = exc, None
                    if unreachable is not None:
                        if attempt < attempts - 1 and unreachable.retryable:
                            self._emit("model", "warning", model, None,
                                       "cloud_retry",
                                       "直路云同目标重试（连接阶段失败）",
                                       f"attempt={attempt + 1}/{attempts}"
                                       f" phase={unreachable.phase}"
                                       f" target={target_id}")
                            delay = _cloud_backoff(attempt)
                            # 二轮 M3：退避 sleep 前再查时间——装不下即止不越线
                            if (deadline is not None
                                    and time.monotonic() + delay > deadline):
                                break
                            time.sleep(delay)
                            continue
                        break
                    if (cloud_route and resp.status == 429
                            and _oauth_switch["account_id"] is not None
                            and not _oauth_switch["switched"]):
                        # 块10 O4 S3（F-O4-2）：429 → 账号级冷却（TTL =
                        # Retry-After 原值或 Codex 5h 窗，独立于 O1 3600 钳）
                        # + 切号重试一次（新选号不含被冷账号）；无号可用 →
                        # 落入下方既有 429 语义（退避/透传，不制造新错误码）。
                        _oauth_ledger.note_429(_oauth_switch["account_id"],
                                               resp.header("Retry-After"))
                        _oauth_switch["switched"] = True
                        nxt = self._cloud_oauth_pick(provider_name)
                        if nxt is not None:
                            self._set_auth_header(headers, bridge, path,
                                                  nxt["access_token"],
                                                  auth_scheme)
                            _oauth_switch["account_id"] = nxt["account_id"]
                            resp.close()  # M2：弃置响应不读 body 直接关
                            resp = None
                            resp_discarded = True
                            continue  # 立即切号重试（不退避；截止线仍受上方预算约束）
                    if attempt < attempts - 1 and _cloud_retryable_status(resp.status):
                        wait = _cloud_backoff(attempt)
                        retry_canonical = None
                        if resp.status == 429:
                            # 六波 3/4：差分解析——规范形 + 实际冷却秒数；畸形 →
                            # None（走退避），有效但超上限 → 内部不重试、客户端
                            # 仍保留规范值
                            retry_canonical = _retry_after_canonical(
                                resp.header("Retry-After"))
                            if retry_canonical is not None:
                                wait = retry_canonical[1]
                        # M1：等待两条线（单次上限 + 截止窗）——装不下 = 不睡
                        # 不早打，限流/错误响应原样透传（规范 Retry-After 随行，
                        # 见下方泵段）
                        if (wait > pools_mod.MAX_RETRY_WAIT_S
                                or time.monotonic() + wait > deadline):
                            break
                        self._emit("model", "warning", model, resp.status,
                                   "cloud_retry",
                                   "直路云同目标重试（上游可重试状态）",
                                   f"attempt={attempt + 1}/{attempts}"
                                   f" target={target_id}")
                        resp.close()  # M2：不读 body 直接关（排空无墙钟）
                        resp = None       # 二轮 M4：弃置响应立即清引用
                        resp_discarded = True
                        time.sleep(wait)
                        continue
                    break

                if unreachable is not None:
                    self._record(req_route, model, target_id, 502, _ms(t0), len(upstream_body), 0,
                                 "upstream_unreachable", provider=req_provider)
                    self._emit("model", "error", model, 502, "upstream_unreachable",
                               "上游引擎/服务不可达（检查进程与端口）", f"target={target_id}")
                    if bridge == "reverse":
                        # OpenAI 客户端 → OpenAI error 信封
                        self._json(502, anthropic_reverse.map_upstream_error_to_chat(
                            502, f"upstream unreachable: {unreachable}".encode())[1])
                        return
                    if bridge:
                        # Anthropic 客户端 → error 信封（不裸 {"error": …}）
                        self._json(502, translate_mod.map_upstream_error(
                            502, f"upstream unreachable: {unreachable}".encode())[1])
                        return
                    self._err_json(502, {"error": "upstream_unreachable",
                                         "detail": str(unreachable)})
                    return
                if resp is None or resp_discarded:
                    # 二轮 M4：客户端断连/截止线到期且无保留响应——记账 + 有界
                    # 网关错误（固定文案，不含上游内容），绝不泵已丢弃流
                    self._record(req_route, model, target_id, 502, _ms(t0),
                                 len(upstream_body), 0, "upstream_retry_exhausted",
                                 provider=req_provider)
                    self._emit("model", "error", model, 502,
                               "upstream_retry_exhausted",
                               "直路云重试预算耗尽或客户端断连（无完整上游响应可交付）",
                               f"target={target_id}")
                    if bridge == "reverse":
                        self._json(502, anthropic_reverse.map_upstream_error_to_chat(
                            502, b"upstream retry budget exhausted")[1])
                        return
                    if bridge:
                        self._json(502, translate_mod.map_upstream_error(
                            502, b"upstream retry budget exhausted")[1])
                        return
                    self._err_json(502, {"error": "upstream_retry_exhausted",
                                         "detail": "cloud retry budget exhausted"
                                                   "（无完整上游响应可交付）"})
                    return

                if cloud_route:
                    # 块10 O4 S5：第二层头捕获——主路径一次轻量提取（白名单
                    # 头名纯字典查询，无网络无重 IO；非数值丢弃；原始头值
                    # 不落日志不存状态，R-O4-5）。捕获失败不影响转发。
                    _quota_store.capture_headers(
                        resp.header, provider_name,
                        _oauth_switch["account_id"] or base_url)

                # 二轮 M3 + 六波 5：流式独立 idle 超时仅在最终「成功」响应接受后
                # 启用（终态错误体的采集不换流式 idle——pre-commit socket 超时
                # 与桥接层墙钟限照常约束）
                if cloud_route and resp.status == 200:
                    proxy.apply_post_commit_idle(
                        resp, proxy.effective_post_commit_idle(
                            _DIRECT_PRE_COMMIT_TIMEOUT_S))
                # 二轮 M5 + 六波 3/4：终态 429 透传保留「规范形」Retry-After——
                # 解析重排（ASCII 十进制/HTTP-date），保留 provider 实际冷却；
                # 脏值（控制字符/折叠残留/畸形）不透传、客户端响应不带该头
                retry_after_out = None
                if resp.status == 429:
                    canonical = _retry_after_canonical(resp.header("Retry-After"))
                    if canonical is not None:
                        retry_after_out = canonical[0]

                # 统一 close-delimited 透传：Content-Type 原样、逐块写回、字节序保真；
                # 桥接请求（bridge=True）在写回前做 OpenAI→Anthropic 转换
                # 七波 5：元数据快照——有界错误路径关上游/清引用后仍可用于记账
                resp_status = resp.status
                resp_content_type = resp.content_type
                is_sse = "event-stream" in (resp_content_type or "").lower()
                scanner = obs.SseUsageScanner(t0)  # TTFT 起点 = 请求受理时刻
                acc = bytearray()  # 非 SSE 响应体累积（上限内）供 usage 解析；超限即停采不扰透传
                _USAGE_CAP = 1 << 20
                self.close_connection = True
                sent = 0
                client_broken = False
                upstream_broken = False
                rec_status = resp_status
                bridge_err = None  # 块3 T2：桥接路径错误分类（inband_error/stream_truncated）
                if bridge == "reverse" and is_sse and resp_status == 200:
                    # 状态先行（I13）：非 200 的 SSE 体走错误映射，不按 200 泵给客户端
                    # 原始 chunk 喂 scanner（记账不丢），转换事件写客户端
                    # 反向桥：Anthropic SSE → chat.completion.chunk（0.1.19 S1）；
                    # responses 入站（S2）再链 ChatSseToResponses 出站两级链
                    machine = anthropic_reverse.AnthropicSseToChat(model=model)
                    if self._resp_mode:
                        machine = ResponsesSseChain(machine, model=model)
                    sent, client_broken, upstream_broken, bridge_err = \
                        self._bridge_sse_pump(resp, scanner, machine)
                elif bridge == "reverse":
                    sent, client_broken, upstream_broken, rec_status = \
                        self._bridge_json_response(resp, scanner, model, acc,
                                                   extra_headers=(
                                                       {"Retry-After": retry_after_out}
                                                       if retry_after_out else None),
                                                   direction=("responses_rev"
                                                              if self._resp_mode
                                                              else "chat"))
                elif self._resp_mode and is_sse and resp_status == 200:
                    # S2 responses 入站 × openai 上游：chat.completion.chunk 流
                    # → Responses 标准 SSE 事件流（记账仍吃上游原始行）
                    sent, client_broken, upstream_broken, bridge_err = \
                        self._bridge_sse_pump(resp, scanner,
                                              ChatSseToResponses(model=model))
                elif self._resp_mode:
                    # S2 responses 入站 × openai 上游非流式（含非 200 终态错误
                    # 体）——有界读全 → response 对象 / responses 错误信封
                    sent, client_broken, upstream_broken, rec_status = \
                        self._bridge_json_response(resp, scanner, model, acc,
                                                   extra_headers=(
                                                       {"Retry-After": retry_after_out}
                                                       if retry_after_out else None),
                                                   direction="responses")
                elif bridge and is_sse and resp_status == 200:
                    sent, client_broken, upstream_broken, bridge_err = self._bridge_sse_pump(
                        resp, scanner, translate_mod.SseToAnthropic(model=model))
                elif bridge:
                    sent, client_broken, upstream_broken, rec_status = \
                        self._bridge_json_response(resp, scanner, model, acc,
                                                   extra_headers=(
                                                       {"Retry-After": retry_after_out}
                                                       if retry_after_out else None))
                else:
                    self.send_response(resp_status)
                    self.send_header("Content-Type", resp_content_type or "application/json")
                    if retry_after_out:
                        # 二轮 M5：终态 429 的对外冷却指引原样透传
                        self.send_header("Retry-After", retry_after_out)
                    self.end_headers()
                    try:
                        for chunk in resp.iter_chunks():
                            if is_sse:
                                scanner.feed(chunk)
                            elif len(acc) < _USAGE_CAP:
                                acc += chunk
                            try:
                                self.wfile.write(chunk)
                                self.wfile.flush()
                            except OSError:
                                # 客户端断写不得记成功（终审 Important）：上游 status/usage 保留，
                                # error 明确；上游连接由 iter_chunks 的 finally 收口
                                client_broken = True
                                break
                            sent += len(chunk)
                    except OSError:
                        upstream_broken = True  # 上游中断：已透传部分有效，中断计入错误
                if is_sse:
                    tokens_in, tokens_cached, tokens_out = scanner.result
                else:
                    tokens_in, tokens_cached, tokens_out = obs.parse_usage(bytes(acc), resp_content_type or "")
                ttft = scanner.ttft_ms
                # 块3 T2（§1.1 流内失败记账一条）：优先级 客户端断写 > 上游断流 >
                # 带内错误帧（透传扫描/桥接馈入）> 桥接截断；保留已发状态与已观测
                # 用量（_record 一次调用即一条失败记录）。
                # 安全评审：超限未完成行无法按文法解析 → 显式降级记账态（非子串猜测）
                scan_err = None
                if scanner.error_seen:
                    scan_err = "inband_error"
                elif scanner.overflow_seen:
                    scan_err = "sse_line_overflow"
                premature = None
                if is_sse and not scanner.completed and not bridge:
                    # 透传 SSE 无协议终态收尾（[DONE]/message_stop）——客户端同样
                    # 没见到终态，账本如实记提前 EOF（桥接路径由 machine 判截断）。
                    premature = "premature_eof"
                error = ("client_write_failed" if client_broken
                         else ("upstream_disconnected" if upstream_broken
                               else (bridge_err or scan_err or premature)))
                self._record(req_route, model, target_id, rec_status, _ms(t0), len(upstream_body), sent,
                             error, ttft_ms=ttft, tokens_in=tokens_in,
                             tokens_in_cached=tokens_cached, tokens_out=tokens_out,
                             provider=req_provider)
            finally:
                if eng_id is not None:
                    # S9b-1：恰一次释放（覆盖转发/写头/泵送全程与异常路径）；
                    # 异常退出同时关掉未泵送（或泵送中途）的上游响应
                    mgr.request_end(eng_id, _af_token)
                if sys.exc_info()[0] is not None:
                    try:
                        if resp is not None:
                            resp.close()
                    except Exception:  # noqa: BLE001 — 关闭失败不遮蔽原异常
                        pass

        @staticmethod
        def _translate_messages_or_none(payload):
            """Anthropic 请求体 → OpenAI JSON 字节；形状非法 → None（I18：400 信封）。"""
            try:
                return json.dumps(
                    translate_mod.anthropic_to_openai(payload)).encode()
            except (TypeError, ValueError, AttributeError, KeyError):
                return None

        @staticmethod
        def _translate_chat_or_none(payload):
            """OpenAI Chat 请求体 → Anthropic messages JSON 字节（0.1.19 S1
            反向桥）；形状非法 → None（400 OpenAI 信封，正向桥 I18 同则）。"""
            try:
                return json.dumps(
                    anthropic_reverse.chat_to_anthropic(payload)).encode()
            except (TypeError, ValueError, AttributeError, KeyError):
                return None

        def _bridge_sse_pump(self, resp, scanner, machine):
            """桥接 SSE 泵：上游 data 行喂转换机，事件字节写客户端。
            [DONE] 终态后停读停计账（I15）；超长 data 行封顶（I17）；
            流内错误帧/截断由转换机产出 event:error（I12），不伪装成功。
            0.1.19 S1 反向桥：name=None 的帧 = 纯 data 行（OpenAI chunk
            无事件名，anthropic_reverse.chat_sse_bytes 序列化）；其
            {"error": …} 载荷与 event:error 帧同入错误分类与脱敏。"""
            _SSE_LINE_CAP = 1 << 20  # 单条 data 行缓冲上限（I17）
            sent = 0
            client_broken = False
            upstream_broken = False
            buf = b""
            done = False
            err_kind = None  # 块3 T2：feed 来源=带内错误；finish 截断=流截断

            def _is_error_frame(event):
                name, payload = event
                return name == "error" or (
                    name is None and isinstance(payload, dict)
                    and payload.get("error") is not None)

            def emit(events, source="feed"):
                nonlocal sent, client_broken, err_kind
                if client_broken or not events:
                    return
                if err_kind is None and any(_is_error_frame(e)
                                            for e in events):
                    err_kind = "inband_error" if source == "feed" else "stream_truncated"
                out_events = []
                for name, payload in events:
                    if _is_error_frame((name, payload)) \
                            and isinstance(payload, dict):
                        # 终审 I11：错误 message 可能平铺或嵌套在 error 对象里
                        if isinstance(payload.get("message"), str):
                            payload = {**payload, "message":
                                       _scrub_secret_text(payload["message"])}
                        err = payload.get("error")
                        if isinstance(err, dict) \
                                and isinstance(err.get("message"), str):
                            payload = {**payload, "error":
                                       {**err, "message":
                                        _scrub_secret_text(err["message"])}}
                    out_events.append((name, payload))
                parts = []
                for name, payload in out_events:
                    parts.append(translate_mod.sse_event_bytes((name, payload))
                                 if name is not None else
                                 anthropic_reverse.chat_sse_bytes(payload))
                blob = b"".join(parts)
                try:
                    self.wfile.write(blob)
                    self.wfile.flush()
                    sent += len(blob)
                except OSError:
                    client_broken = True

            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            try:
                for chunk in resp.iter_chunks():
                    if done or client_broken:
                        break  # [DONE] 终态：其后字节不读不计账（I15）
                    buf += chunk
                    if len(buf) > _SSE_LINE_CAP:
                        # 超长 data 行封顶（I17）：不无界缓冲，按上游故障收场
                        upstream_broken = True
                        if not client_broken:
                            emit(machine.abort(
                                "upstream SSE data line exceeds buffer limit"))
                        break
                    while b"\n" in buf and not done and not client_broken:
                        line, buf = buf.split(b"\n", 1)
                        # 记账逐行喂（I15）：与原始字节流等价，但 [DONE] 行之后
                        # 的同 chunk 尾部不再进账
                        scanner.feed(line + b"\n")
                        s = line.strip()
                        if not s.startswith(b"data:"):
                            continue
                        payload = s[5:].strip()
                        if payload == b"[DONE]":
                            emit(machine.feed("[DONE]"))
                            done = True
                            break
                        try:
                            obj = json.loads(payload)
                        except ValueError:
                            continue  # 心跳/非 JSON data 行容忍
                        emit(machine.feed(obj))
                else:
                    if not client_broken:
                        if buf and not done:
                            scanner.feed(buf)  # EOF 尾部不完整行照记，machine 判截断
                        emit(machine.finish(), "finish")  # EOF：machine 判截断/收尾（I12）
            except OSError:
                upstream_broken = True
                if not client_broken:
                    emit(machine.abort("upstream disconnected mid-stream"))
            return sent, client_broken, upstream_broken, err_kind

        def _bridge_json_response(self, resp, scanner, model, acc,
                                  extra_headers: dict | None = None,
                                  direction: str = "anthropic"):
            """桥接非流式：读全（≤1MB 采账，原始体进 acc 供 usage 解析）
            → 转换 → Anthropic 信封。200 内嵌错误体同样映射（I13）。
            direction（0.1.19 S1 反向桥）："anthropic"（缺省，正向桥——
            OpenAI 响应 → Anthropic 信封）| "chat"（反向桥——Anthropic
            message → OpenAI chat.completion 信封，错误换 OpenAI 外壳）|
            "responses"（S2——chat.completion → response 对象）|
            "responses_rev"（S2 反向桥链——Anthropic message → chat 形 →
            response 对象）；错误外壳 chat/responses 三向共用 OpenAI 形。
            extra_headers：随终态透传的响应头（二轮 M5 终态 429 的
            Retry-After 规范形保留——直路云专用，池路径不传）。
            六波 5 + 七波 4/5：终态错误体（status != 200，pre-delivery）封
            字节（64KB）+ 墙钟（5s，可取消绝对时限——watchdog 到点关连，
            读取中阻塞亦收口）双限——先查 prospective 长度再 append（最多
            读到剩余额度+1 字节判溢出）；任一触发先关上游、原地清调用方
            accumulator、发固定错误信封（不带上游体内容）；被丢弃内容跳过
            usage parse（acc 已空）。成功响应（200）仍按 1MB 采账读全。"""
            cap = 1 << 20
            err_cap = 65536
            code = resp.status   # 六波 5：先快照元数据——有界弃流后引用已清
            err_watchdog = None
            err_expires = None
            if code != 200:
                err_expires = time.monotonic() + _ERR_BODY_WALL_CLOCK_S
                # 七波 4：可取消绝对时限——读取阻塞中到点亦收口
                err_watchdog = threading.Timer(
                    _ERR_BODY_WALL_CLOCK_S, resp.close)
                err_watchdog.daemon = True
                err_watchdog.start()
            body_bounded = False
            client_broken = False
            upstream_broken = False
            try:
                for chunk in resp.iter_chunks():
                    if code != 200:
                        quota = err_cap - len(acc)
                        if quota <= 0:
                            body_bounded = True   # 额度已尽
                            break
                        keep = chunk[:quota]
                        acc += keep
                        if len(keep) < len(chunk):
                            body_bounded = True   # 剩余额度+1 内判溢出
                            break
                    elif len(acc) < cap:
                        acc += chunk
            except OSError:
                upstream_broken = True
            finally:
                if err_watchdog is not None:
                    err_watchdog.cancel()
            if body_bounded or (err_expires is not None
                                and time.monotonic() > err_expires):
                resp.close()          # 先关上游（watchdog/字节限触发）
                acc.clear()           # 七波 5：原地清调用方 accumulator
                upstream_broken = True
            raw = bytes(acc)
            try:
                obj = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                obj = None
            inband_err = isinstance(obj, dict) and obj.get("error") is not None
            if code == 200 and obj is not None and not inband_err:
                if direction in ("responses", "responses_rev"):
                    # S2 responses 出站：非流式 response 对象。
                    # responses_rev 先经反向桥 anthropic_to_chat 归一为
                    # chat 形再映射（与 SSE 两级链同构）。
                    chat_obj = (anthropic_reverse.anthropic_to_chat(
                        obj, model=model)
                        if direction == "responses_rev" else obj)
                    env = chat_to_responses(chat_obj, model=model)
                elif direction == "chat":
                    env = anthropic_reverse.anthropic_to_chat(obj, model=model)
                else:
                    env = translate_mod.openai_to_anthropic(obj, model=model)
            else:
                if code == 200:
                    code = 502  # 200 但体不可解析 / 内嵌错误对象 → 502 api_error
                if direction != "anthropic":
                    # chat / responses 面共用 OpenAI error 对象外壳
                    #（responses 形信封——同错误信封形态，S2）
                    _, env = anthropic_reverse.map_upstream_error_to_chat(
                        code, raw)
                else:
                    _, env = translate_mod.map_upstream_error(code, raw)
                if isinstance(env.get("error"), dict):
                    # 终审 I11：错误 message 出站前对已知凭据值脱敏
                    env["error"]["message"] = _scrub_secret_text(
                        env["error"]["message"])
            body = json.dumps(env).encode()
            try:
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                for k, v in (extra_headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                client_broken = True
            return (0 if client_broken else len(body)), client_broken, upstream_broken, code

    # P0-3 T2：显式注入面（plan §2.2）——闭包局部态收拢为命名空间，Handler 类
    # 属性挂载。零行为变化：现有方法仍按闭包原语义解析（本提交不迁移任何方法）；
    # T3/T4 搬移方法改经 self.deps/self.cloud_rt（injection-ledger.json 销账）。
    deps = ServerDeps(
        root=root, log=log, console_file=console_file, started_at=started_at,
        mgr=mgr, scene_mgr=scene_mgr, anomalies=anomalies, health_mon=health_mon,
        _instance_id=_instance_id, _oauth_ledger=_oauth_ledger,
        _quota_store=_quota_store, _generation_meta_locked=_generation_meta_locked,
        _sanitize_acct_text=_sanitize_acct_text, _scrub_secret_text=_scrub_secret_text,
        _acct_safe_model=_acct_safe_model,
        _scrub_pool_summary_models=_scrub_pool_summary_models,
        _domain_revision=_domain_revision, _gpu_capability=_gpu_capability,
        _ADMIN_WRITE_LOCK=_ADMIN_WRITE_LOCK,
        _POOL_COOLDOWNS=_POOL_COOLDOWNS, _ms=_ms,
        egress_env=egress_env, cli_proxy_mode=cli_proxy_mode,
        egress_registry=egress_registry)
    cloud_rt = CloudRuntimeState(_cloud_candidates=_cloud_candidates,
                                 _cloud_last_discovery=_cloud_last_discovery)
    Handler.deps = deps
    Handler.cloud_rt = cloud_rt

    srv = GatewayServer((host, port), Handler)
    srv.health = health_mon
    health_mon.start()
    # 块9 O3 S9：idle_timeout_s 到期归还 reaper——随 GatewayServer 生命周期
    # 启停（server_close 停止）；拍间不假设既有周期循环
    idle_reaper = engine_mod.IdleReaper(mgr)
    srv.idle_reaper = idle_reaper
    idle_reaper.start()
    # 块9 O3 S7：引擎健康周期采集（独立节拍；间隔取 config/health.json 与
    # 上游探活同一运维面）——随 GatewayServer 生命周期启停。
    # S7b-1：新鲜度窗口 = 2×采集节拍（观测至多一拍旧 + 一拍容差）；
    # monitor.start() 即首轮扫描（boot 时 owned 引擎立即入账）
    _eh_interval = config.read_health_config(root)["interval_s"]
    mgr.health_ttl_s = float(_eh_interval) * 2
    engine_health = engine_mod.EngineHealthMonitor(
        mgr, interval_s=_eh_interval)
    srv.engine_health_monitor = engine_health
    engine_health.start()
    srv.mgr = mgr  # 测试/视图经 server.mgr 访问互斥态（switch_target 等）
    srv.scene_mgr = scene_mgr  # 0.1.79：场景一键启停/原子切换状态机与异步任务账本
    srv.anomalies = anomalies  # ③-3：异常缓冲（测试与诊断入口）
    srv.egress_env = egress_env
    srv.cli_proxy_mode = cli_proxy_mode
    srv.egress_registry = egress_registry
    srv._quota_store = _quota_store
    # 块7 O1 S2（#92 §2.1.1）：进程级上游 httpx.Client——连接池
    # Limits(100/20/30s expiry)、follow_redirects=False、trust_env=False；
    # 直路与池路径全部 proxy.forward 调用点共用同一传输，server_close 释放。
    srv.http_client = proxy.build_upstream_client()
    return srv


def _ms(t0: float) -> int:
    return int((time.monotonic() - t0) * 1000)


# A1 profile 校验（fail-closed）：schema 全字段 + 未知字段拒收。
# id 与 secrets 段同规（^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$）——credential_ref 可含 id。




# ---------- P3 能力包模块级辅助（类作用域对方法不可见，故置于模块层） ----------

def _is_loopback_name(name: str) -> bool:
    """终审 C4：回环名判定（ipaddress 语义，无 startswith 前缀陷阱）。"""
    if not name:
        return False
    n = name.strip("[]")
    if n == "localhost":
        return True
    try:
        import ipaddress
        return ipaddress.ip_address(n).is_loopback
    except ValueError:
        return False


def _host_header_name(value: str) -> str:
    """Host 头取主机名（剥端口；IPv6 兼容 [::1]:port 与裸 ::1）。"""
    v = (value or "").strip()
    if v.startswith("["):
        end = v.find("]")
        return v[1:end] if end != -1 else v[1:]
    if v.count(":") == 1:  # host:port（IPv4/主机名）
        return v.rsplit(":", 1)[0]
    return v


