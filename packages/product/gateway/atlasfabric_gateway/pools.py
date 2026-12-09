"""atlasfabric_gateway/pools.py — 块4 独立模型池：选择器内核（方案 R3）。

移植 IF inferfabric/model_pool/selector.py @35aeb10（D1 吸收基线）+ N4 简化。
确定性内核：无随机、无时间依赖、不打网络；每次调用返回完整决策表，
dry-run / status 与真实选择共用同一函数（零副差别名，R2）。

坐标平移（与 IF 的差异，全部记账）：
  - IF 五态证据（UNKNOWN/DECLARED/PROBED/FAILED/STALE + accept_declared）
    → N4 简化：结构在场 + 协议可服务性（配置面派生，含桥）。`no_evidence`
    排除码保留，AF 语义 = 「协议不可服务」（provider 无任何可用 base）。
    `accept_declared: false` 在 validate_pools 显式 400 拒绝（N4）。
  - IF active_services（探测端口）/cloud_models（发现列表）
    → AF engines classify 运行态（owned 且非 switching/sleeping/removing）
    + cloud 配置在场（provider enabled 且模型在 enabled_models）。
  - endpoint_fingerprint 冷却注入 → T4 CooldownStore（本模块只消费集合）。
  - vision 软偏好（7.10.0）→ N13 延期：AF 无 VL 元数据源，不实现排序偏好；
    带图请求不排除候选（RequestRequirements.vision 保留形状，恒 False）。

排除原因（CandidateDecision.reason，与 IF 同名同义）：
  location_not_allowed / no_evidence / local_not_ready / cloud_model_missing /
  cooldown / cross_location_disabled
错误（Selection.error）：pool_disabled / no_ready_target / fallback_disabled /
  no_compatible_target（unknown_pool 在 dispatch/端点层产生）。
"""

import json
from dataclasses import dataclass


@dataclass(frozen=True)
class RequestRequirements:
    protocol: str          # "openai" | "anthropic"
    vision: bool = False   # N13 延期：恒 False（无 VL 元数据源，不排序不排除）


@dataclass(frozen=True)
class RuntimeView:
    active_services: frozenset = frozenset()   # 就绪本地模型名（server 由 mgr 构建）
    cloud_models: frozenset = frozenset()      # "provider/model_id" 在场集
    cooling_fingerprints: frozenset = frozenset()  # T4 CooldownStore 注入


@dataclass(frozen=True)
class CandidateDecision:
    candidate_id: str
    included: bool
    reason: str

    def as_dict(self) -> dict:
        return {"candidate_id": self.candidate_id, "included": self.included,
                "reason": self.reason}


@dataclass(frozen=True)
class Selection:
    pool: str
    decisions: tuple = ()
    chosen: dict | None = None
    error: str | None = None
    ordered: tuple = ()          # 入选候选（dict），按尝试序
    compatible_count: int = 0    # first_only 截断后至多 1

    def as_dict(self) -> dict:
        return {"pool": self.pool,
                "decisions": [d.as_dict() for d in self.decisions],
                "chosen": self.chosen, "error": self.error,
                "ordered": list(self.ordered),
                "compatible_count": self.compatible_count}


def _candidate_location(cand: dict) -> str:
    return "local" if cand.get("kind") == "local" else "cloud"


def build_candidates_view(root, pools_map: dict, *, engines=None,
                          providers=None) -> dict:
    """候选拍卖视图：per-pool {candidate_id: {fingerprint, serviceable}}。

    协议可服务性（N1，配置面派生）：
      cloud  openai    = openai_base 在场
             anthropic = anthropic_base 或 openai_base 在场（经转换桥——
             不做 IF 曾犯的「声明=原生端点」限定，生产缺陷不复刻）
      local  双协议恒 True（anthropic 经块3 转换桥；anthropic_native 引擎直通）
    指纹：local = engine:<engine_id|missing>；cloud = cloud:<provider>（T4
    冷却按端点聚合）。engines/providers 缺省时从 root 读取（server 路径）。
    """
    if engines is None:
        engines = _read_engines(root)
    if providers is None:
        from . import cloud as cloud_mod
        providers = cloud_mod.read_cloud(root)["providers"]
    model_owner: dict[str, str] = {}
    for eid, spec in (engines or {}).items():
        if not isinstance(spec, dict):
            continue
        for m in spec.get("models") or []:
            model_owner.setdefault(m, eid)
    out: dict[str, dict] = {}
    for pname, pool in (pools_map or {}).items():
        entries: dict[str, dict] = {}
        for cand in (pool or {}).get("candidates") or []:
            if not isinstance(cand, dict):
                continue
            cid = cand.get("id")
            if cand.get("kind") == "local":
                eid = model_owner.get(cand.get("model_name") or "", "missing")
                entries[cid] = {
                    "fingerprint": f"engine:{eid}",
                    "serviceable": {"openai": True, "anthropic": True}}
            else:
                rec = (providers or {}).get(cand.get("provider")) or {}
                openai_ok = bool(rec.get("openai_base"))
                anthropic_ok = bool(rec.get("anthropic_base")) or openai_ok
                entries[cid] = {
                    "fingerprint": f"cloud:{cand.get('provider')}",
                    "serviceable": {"openai": openai_ok,
                                    "anthropic": anthropic_ok}}
        out[pname] = entries
    return out


def _read_engines(root) -> dict:
    from . import config
    try:
        return config.read_engines(root)["engines"]
    except Exception:  # noqa: BLE001 — 视图构建失败不炸选择器（就绪层报因）
        return {}


def select_pool(pool_body: dict, cand_view: dict, req: RequestRequirements,
                runtime: RuntimeView) -> Selection:
    """IF select() 移植（N4 简化）。pool_body 为规范化池体（validate_pools 产）。"""
    name = pool_body.get("name") or ""
    if not pool_body.get("enabled"):
        return Selection(pool=name, error="pool_disabled")

    candidates = sorted(
        (c for c in pool_body.get("candidates") or [] if isinstance(c, dict)),
        key=lambda c: (c.get("priority", 0), c.get("id", "")))

    def static_reason(cand: dict) -> str | None:
        """静态兼容检查（位置/协议可服务性）——先于任何运行时状态过滤。"""
        if _candidate_location(cand) not in (pool_body.get("allowed_locations")
                                             or []):
            return "location_not_allowed"
        svc = (cand_view.get(cand.get("id")) or {}).get(
            "serviceable", {}).get(req.protocol)
        if not svc:
            return "no_evidence"  # AF 语义：协议不可服务（N4 简化）
        return None

    static_reasons = {c["id"]: static_reason(c) for c in candidates}

    # WS2：first_only 截断在确定性排序之后，只影响尝试链
    if pool_body.get("strategy") == "first_only":
        candidates = candidates[:1]

    # 跨位置回退默认关闭：home = 首个静态兼容候选的位置（就绪/冷却过滤之前）
    home_loc = None
    if not pool_body.get("allow_cross_location"):
        for cand in candidates:
            if static_reasons[cand["id"]] is None:
                home_loc = _candidate_location(cand)
                break

    decisions: list[CandidateDecision] = []
    chosen: dict | None = None
    ordered: list[dict] = []
    had_protocol_compatible = False
    compatible_count = 0

    for cand in candidates:
        cid = cand["id"]
        loc = _candidate_location(cand)
        sreason = static_reasons[cid]
        if sreason is not None:
            reason = sreason
        elif home_loc is not None and loc != home_loc:
            reason = "cross_location_disabled"
        else:
            compatible_count += 1
            fingerprint = (cand_view.get(cid) or {}).get("fingerprint")
            if fingerprint is not None and fingerprint in runtime.cooling_fingerprints:
                reason = "cooldown"
            elif (cand.get("kind") == "local"
                  and cand.get("model_name") not in runtime.active_services):
                reason = "local_not_ready"
            elif (cand.get("kind") == "cloud"
                  and f"{cand.get('provider')}/{cand.get('model_id')}"
                  not in runtime.cloud_models):
                reason = "cloud_model_missing"
            else:
                reason = "ok"

        # 「协议兼容但未就绪」才计入 no_ready_target 面；cross_location_disabled
        # 的候选协议兼容，只是位置被策略关掉——计入未就绪类（IF 同判）
        if reason in ("local_not_ready", "cloud_model_missing", "cooldown",
                      "cross_location_disabled"):
            had_protocol_compatible = True

        included = reason == "ok"
        decisions.append(CandidateDecision(candidate_id=cid, included=included,
                                           reason=reason))
        if included:
            if chosen is None:
                chosen = cand
            ordered.append(cand)

    error = None
    if chosen is None:
        if not decisions:
            error = "no_compatible_target"
        elif had_protocol_compatible:
            error = ("fallback_disabled" if pool_body.get("strategy") == "first_only"
                     else "no_ready_target")
        else:
            error = "no_compatible_target"

    return Selection(pool=name, decisions=tuple(decisions), chosen=chosen,
                     error=error, ordered=tuple(ordered),
                     compatible_count=compatible_count)


def build_runtime_view(root, *, engine_states: dict | None = None,
                       cooling_fingerprints: frozenset = frozenset()) -> RuntimeView:
    """server 侧 RuntimeView 构建（T5 数据面接线复用）。

    engine_states: {engine_id: {"ownership": owned|foreign|stopped,
                                "sleeping": bool, "switching": bool,
                                "removing": bool}}（mgr 快照）；缺省读 engines
    配置并以全停机处理（dry-run 于未启动引擎 → local_not_ready）。
    local 就绪 = classify owned 且非 switching/sleeping/removing（方案 R3）。
    """
    from . import config
    engines = config.read_engines(root)["engines"]
    active: set[str] = set()
    for eid, spec in engines.items():
        if not isinstance(spec, dict):
            continue
        st = (engine_states or {}).get(eid) or {}
        if st.get("ownership") != "owned":
            continue
        if st.get("sleeping") or st.get("switching") or st.get("removing"):
            continue
        for m in spec.get("models") or []:
            if isinstance(m, str):
                active.add(m)
    cloud_models: set[str] = set()
    try:
        from . import cloud as cloud_mod
        for pname, rec in cloud_mod.read_cloud(root)["providers"].items():
            if not isinstance(rec, dict) or not rec.get("enabled"):
                continue
            for m in rec.get("enabled_models") or []:
                cloud_models.add(f"{pname}/{m}")
    except Exception:  # noqa: BLE001 — 云域损坏 = 全部云候选 cloud_model_missing
        cloud_models = set()
    return RuntimeView(active_services=frozenset(active),
                       cloud_models=frozenset(cloud_models),
                       cooling_fingerprints=cooling_fingerprints)


# ---------- 转发与回退（T4：IF pool_forward.py @35aeb10 移植，方案 R4） ----------

import math
import threading
import time as _time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

DEFAULT_COOLDOWN_TTL_S = 60.0       # 401/403 端点冷却
QUARANTINE_TTL_S = 1800.0           # 404 隔离（模型/路由不存在，长冷却）
DEFAULT_RETRY_WAIT_S = 10.0         # 429 无 Retry-After 头默认等待
MAX_RETRY_WAIT_S = 30.0             # Retry-After 上限：超过 → 直接切下候选（不缩短）


def parse_retry_after(raw, *, now=None):
    """A-B4（块6 T9，IF forwarder.py:82-105 终审 #12 同构）：解析 Retry-After
    秒数；缺失/畸形 → None（调用方用默认值）。

    支持 RFC 7231 两种格式：延迟秒数（"120"，含小数）与 HTTP-date（部分
    provider 返回日期形式，float(int(...)) 解析会静默丢弃 → 池层拿不到等待
    时长，长等待窗内过早打同一候选）。HTTP-date 取 (date - now) 秒数。

    钳制语义（评审 2026-12-09 fail-open 处置，较 IF 字面收紧）：缺失/畸形/
    非有限值（inf/nan）/负值（过去时刻）→ None 回默认等待；0..3600 原值
    保留；超 3600 **钳到 3600 不折 None**——超长 Retry-After（含恶意上游）
    必须经 run_attempts 的 MAX_RETRY_WAIT_S 阈值切候选，不得折成默认 10s
    同目标重试打回限流上游。
    """
    if not raw:
        return None
    text = str(raw).strip()
    # delay-seconds 文法 = 1*DIGIT：任意精度 int 解析（不经过 float——天文数字
    # 串 float 溢出 inf 曾折 None 回默认 10s 同目标重试，fail-open；T9 收口：
    # 有效但超上限 → 钳 3600 恒触发 run_attempts 的 MAX_RETRY_WAIT_S 切候选）。
    if text.isascii() and text.isdigit():
        return float(min(int(text), 3600))
    try:
        val = float(text)
    except (TypeError, ValueError):
        # HTTP-date 形式（now 为 wall epoch 秒，测试可注入）
        try:
            dt = parsedate_to_datetime(text)
        except (TypeError, ValueError, OverflowError):
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        now_dt = (datetime.now(timezone.utc) if now is None
                  else datetime.fromtimestamp(now, tz=timezone.utc))
        val = (dt - now_dt).total_seconds()
    # 非文法 float 字面量（inf/nan）与负值（过去时刻）= 畸形 → None 回默认
    if not math.isfinite(val) or val < 0:
        return None
    return val if val <= 3600 else 3600.0


# A-B5（块6 T9，IF dispatch.py@35aeb10:60 同名同集）：上游错误码 → 「候选能力
# 不匹配本请求」——本地引擎不支持请求中的某个 API 选项，换候选（云）可解。
# 真实畸形请求（其他 code / 无 code）不在此列——维持「终止不回退」既有语义
#（spec §6.2 不回退类不动）。
INCOMPATIBLE_UPSTREAM_CODES = frozenset({"parallel_tool_use_not_supported"})


def upstream_error_code(raw: bytes):
    """上游错误体 → error.code（IF forwarder._upstream_error_code 同构）。"""
    try:
        parsed = json.loads(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 — 非 JSON 体无码
        return None
    err = parsed.get("error") if isinstance(parsed, dict) else None
    if isinstance(err, dict):
        code = err.get("code")
        if isinstance(code, str) and code:
            return code
    return None


@dataclass(frozen=True)
class AttemptCandidate:
    """run_attempts 的候选单元：候选体 + 端点指纹（冷却键，T3 视图派生）。"""
    candidate: dict
    fingerprint: str

    @property
    def id(self) -> str:
        return self.candidate.get("id") or ""

    @property
    def physical_model(self) -> str | None:
        return (self.candidate.get("model_name")
                or self.candidate.get("model_id"))

    @property
    def cloud_provider(self) -> str | None:
        return (self.candidate.get("provider")
                if self.candidate.get("kind") == "cloud" else None)


@dataclass(frozen=True)
class AttemptResult:
    """传输回调结果（server/T5 注入；客户端写只发生在传输回调内部）。"""
    ok: bool = False
    committed: bool = False
    status: int | None = None
    error: str | None = None
    admitted: bool = True
    incompatible: bool = False
    retry_after: float | None = None
    usage: dict | None = None
    ttft_ms: int | None = None
    route: str | None = None


@dataclass(frozen=True)
class AttemptRecord:
    ordinal: int
    candidate_id: str
    route: str | None = None
    status: int | None = None
    error: str | None = None
    committed: bool = False
    ok: bool = False
    retry_after: float | None = None
    incompatible: bool = False
    admitted: bool = True
    duration_ms: float = 0.0
    stream_state: str | None = None
    ttft_ms: int | None = None
    tokens_in: int | None = None
    tokens_out: int | None = None
    usage_known: bool = False


@dataclass(frozen=True)
class AttemptOutcome:
    ok: bool = False
    committed: bool = False
    status: int | None = None
    error: str | None = None
    error_code: str | None = None
    candidate_id: str | None = None
    route: str | None = None
    physical_model: str | None = None
    cloud_provider: str | None = None
    usage: dict | None = None
    ttft_ms: int | None = None
    attempts: tuple = ()


class CooldownStore:
    """端点冷却（内存，进程内）：键 = endpoint_fingerprint，带过期 + 半开单飞。

    N8 最小版：401/403 冷却 60s、404 隔离 1800s、半开单飞探测（到期条目
    不被扫描清除，claim_probe 单飞验证，失败重新冷却、成功完全恢复；到期
    不上报 cooling_fingerprints——selector 被动恢复语义不变）。事件环/
    最近失败展示等观测增强延期（方案 D7）。
    """

    def __init__(self, ttl_s: float = DEFAULT_COOLDOWN_TTL_S,
                 quarantine_ttl_s: float = QUARANTINE_TTL_S):
        self._ttl = float(ttl_s)
        self._quarantine_ttl = float(quarantine_ttl_s)
        self._until: dict[str, float] = {}
        self._probing: set[str] = set()
        self._lock = threading.Lock()

    @staticmethod
    def _now(now: float | None) -> float:
        return _time.monotonic() if now is None else now

    def add(self, fingerprint: str, now: float | None = None,
            ttl: float | None = None) -> None:
        with self._lock:
            t = self._now(now)
            self._until[fingerprint] = t + (ttl if ttl is not None else self._ttl)
            self._probing.discard(fingerprint)

    def quarantine(self, fingerprint: str, now: float | None = None) -> None:
        """404 隔离：长 TTL 冷却（模型/路由已不存在，换请求也无解）。"""
        self.add(fingerprint, now=now, ttl=self._quarantine_ttl)

    def is_cooling(self, fingerprint: str, now: float | None = None) -> bool:
        with self._lock:
            until = self._until.get(fingerprint)
            return until is not None and self._now(now) < until

    def cooling_fingerprints(self, now: float | None = None) -> frozenset:
        with self._lock:
            t = self._now(now)
            return frozenset(fp for fp, until in self._until.items() if t < until)

    def claim_probe(self, fingerprint: str, now: float | None = None) -> bool:
        """半开单飞探测权：冷却中 False；到期且无探测在途 True（注册）；
        无条目（健康端点）True（放行不注册）。"""
        with self._lock:
            until = self._until.get(fingerprint)
            if until is None:
                return True
            if self._now(now) < until:
                return False
            if fingerprint in self._probing:
                return False
            self._probing.add(fingerprint)
            return True

    def release_probe(self, fingerprint: str, now: float | None = None) -> None:
        with self._lock:
            self._probing.discard(fingerprint)

    def finish_probe(self, fingerprint: str, ok: bool,
                     now: float | None = None) -> None:
        """探测回写：失败重新冷却（全 TTL），成功完全恢复。健康端点未注册
        探测 → no-op（其成败不影响他方写入的冷却状态）。"""
        with self._lock:
            if fingerprint not in self._probing:
                return
            self._probing.discard(fingerprint)
            if not ok:
                self._until[fingerprint] = self._now(now) + self._ttl


def _is_non_fallback(status: int | None) -> bool:
    """确定性错误：换候选无解 → 终止（§6.2 不回退类，不可配置放开）。"""
    if status is None:
        return False
    if status in (401, 403, 429):
        return False
    if 400 <= status < 500:
        return True          # 400/404/422/内容安全…
    if status == 501:
        return True          # 协议/能力不匹配——先于 5xx 分支判定
    return False


def run_attempts(pool: dict, candidates: list, transport, cooldowns=None, *,
                 monotonic=None, sleep=None, deadline_start=None) -> AttemptOutcome:
    """按候选序（调用方经 select_pool 排序/过滤）在预算内执行传输并按动作表回退。

    预算语义（§6.3）：max_attempts 计「不同候选的首试」；同目标重试（429
    等待 / 5xx 一次）不占槽位（retried 集每候选全程 ≤1 次）；循环尝试总数
    ≤ 2×max_attempts；deadline 全局硬上限（Retry-After 等待与已耗时计入；
    remaining 下发传输层约束超时）。transport(candidate, remaining) ->
    AttemptResult；客户端写只发生在传输回调内部。

    动作表（§6.2 固定，不可配置放开）：连接失败→切；429→Retry-After 等待
    同目标重试（>30s 或超剩余预算或已重试过→切）；5xx 未提交→同目标重试
    1 次后切；401/403→冷却+切；400/404/422/501→终止不回退（404 另加隔离）；
    已提交任何字节→永不重试/切换（§6.4）。
    """
    mono = monotonic or _time.monotonic
    do_sleep = sleep or _time.sleep
    max_attempts = max(1, int(pool.get("max_attempts") or 1))
    # A-PS6 生效路径（磁盘存量容忍）：池体全量候选数 > max_attempts → 有效
    # 槽位扩展到全覆盖（写侧归一后的运行时兜底防线；fabric-max 事故语义，
    # IF config.py@35aeb10:298-309 同构）。告警由数据面发射（本层无事件面）。
    n_all = len([c for c in (pool.get("candidates") or [])
                 if isinstance(c, dict)])
    if n_all > max_attempts:
        max_attempts = n_all
    deadline = ((deadline_start if deadline_start is not None else mono())
                + (pool.get("deadline_ms") or 60000) / 1000.0)

    queue = list(candidates)
    retried: set[str] = set()
    tried: set[str] = set()
    records: list[AttemptRecord] = []
    last = AttemptResult()
    last_cand = None

    while queue:
        remaining = deadline - mono()
        if remaining <= 0:
            break
        cand = queue[0]
        last_cand = cand

        # 预算/次数已尽先于探测领取（不把探测权困在已耗尽的循环里）；
        # 同目标重试不占槽位，跳过本检查
        if cand.id not in tried and len(tried) >= max_attempts:
            break

        # 准入 1/2 — 冷却/半开单飞：仍在冷却或已有并发探测在途 → 跳过
        #（准入失败不是真实上游调用，不消耗预算）
        if cooldowns is not None and not cooldowns.claim_probe(
                cand.fingerprint, now=mono()):
            records.append(AttemptRecord(
                ordinal=len(records) + 1, candidate_id=cand.id,
                error="cooldown_admission", admitted=False))
            queue.pop(0)
            continue

        t0 = mono()
        try:
            res = transport(cand, remaining)
        except Exception as e:  # noqa: BLE001 — 终审 I7：异常=可能已发出的真实尝试
            if cooldowns is not None:
                cooldowns.release_probe(cand.fingerprint, now=mono())
            tried.add(cand.id)   # 保守计入首试（连接失败与发送后超时不可区分）
            records.append(AttemptRecord(
                ordinal=len(records) + 1, candidate_id=cand.id,
                error=f"transport error: {e}", admitted=True,
                duration_ms=(mono() - t0) * 1000.0))
            queue.pop(0)
            continue

        # 传输耗时已消耗预算：重算剩余（429 等待/后续决策不用 stale remaining）
        remaining = deadline - mono()

        # 准入 2/2 — 传输回调判定准入失败：不消耗预算，切下一候选
        if not res.admitted:
            if cooldowns is not None:
                cooldowns.release_probe(cand.fingerprint, now=mono())
            records.append(AttemptRecord(
                ordinal=len(records) + 1, candidate_id=cand.id,
                route=res.route, error=res.error or "not_admitted",
                admitted=False, duration_ms=(mono() - t0) * 1000.0))
            queue.pop(0)
            continue

        tried.add(cand.id)   # 首试消耗槽位（重试到达此处时 set 幂等）
        last = res
        records.append(AttemptRecord(
            ordinal=len(records) + 1, candidate_id=cand.id, route=res.route,
            status=res.status, error=res.error, committed=res.committed,
            ok=res.ok, retry_after=res.retry_after,
            incompatible=res.incompatible,
            duration_ms=(mono() - t0) * 1000.0,
            stream_state=None, ttft_ms=res.ttft_ms,
            usage_known=bool(res.usage)))

        # 半开探测回写（健康端点未注册 → no-op）；incompatible 视作探测通过
        #（端点有应答、只是拒绝该请求形状——不得把健康端点续冷一整个 TTL）
        if cooldowns is not None:
            cooldowns.finish_probe(cand.fingerprint,
                                   bool(res.ok or res.incompatible), now=mono())

        if res.ok:
            return AttemptOutcome(ok=True, committed=True,
                                  status=res.status or 200,
                                  candidate_id=cand.id, route=res.route,
                                  physical_model=cand.physical_model,
                                  cloud_provider=cand.cloud_provider,
                                  usage=res.usage, ttft_ms=res.ttft_ms,
                                  attempts=tuple(records))
        if res.committed:
            # 响应已提交（含流中断）→ 终止，不重试不切换（§6.4）
            return AttemptOutcome(ok=False, committed=True, status=res.status,
                                  error=res.error, candidate_id=cand.id,
                                  route=res.route,
                                  physical_model=cand.physical_model,
                                  cloud_provider=cand.cloud_provider,
                                  usage=res.usage, ttft_ms=res.ttft_ms,
                                  attempts=tuple(records))
        if res.incompatible and res.status == 400:
            # 能力不匹配本请求（引擎 400 parallel_tool_use 类）→ 切下一候选，
            # 不冷却端点。状态守卫：incompatible 只对 400 生效——带它的
            # 429/5xx/401 继续走下方动作表，绝不允许绕过 Retry-After/重试。
            queue.pop(0)
        elif res.status in (401, 403):
            if cooldowns is not None:
                cooldowns.add(cand.fingerprint, now=mono())
            queue.pop(0)
        elif res.status == 429:
            want = (res.retry_after if res.retry_after is not None
                    else DEFAULT_RETRY_WAIT_S)
            # Retry-After 不得缩短：超上限或超剩余预算或已重试过 → 切下一候选
            if (want > MAX_RETRY_WAIT_S or want > remaining
                    or cand.id in retried):
                queue.pop(0)
            else:
                retried.add(cand.id)
                do_sleep(want)   # 同目标重试（不计槽位）
        elif _is_non_fallback(res.status):
            # 确定性错误（4xx/501）→ 终止不回退（先于 5xx 分支；404 另加隔离）
            if res.status == 404 and cooldowns is not None:
                cooldowns.quarantine(cand.fingerprint, now=mono())
            return AttemptOutcome(ok=False, committed=False, status=res.status,
                                  error=res.error, candidate_id=cand.id,
                                  route=res.route,
                                  physical_model=cand.physical_model,
                                  cloud_provider=cand.cloud_provider,
                                  attempts=tuple(records))
        elif res.status is None:
            queue.pop(0)         # 连接失败/不可达 → 立即切下一候选
        elif 500 <= res.status < 600:
            if cand.id in retried:
                queue.pop(0)     # 5xx 已重试原目标 1 次 → 切换
            else:
                retried.add(cand.id)
        else:
            queue.pop(0)         # 未归类的未提交失败 → 保守切下一候选

    return AttemptOutcome(ok=False, committed=False, status=None,
                          error=last.error or "all candidates failed",
                          error_code="pool_unavailable",
                          candidate_id=last_cand.id if last_cand else None,
                          route=last.route,
                          physical_model=last_cand.physical_model if last_cand else None,
                          cloud_provider=last_cand.cloud_provider if last_cand else None,
                          attempts=tuple(records))


def _safe_attempt_error(r: AttemptRecord) -> str | None:
    """C1 纪律：摘要只落固定码，上游错误体原文不入 RequestLog metadata。"""
    if r.error == "cooldown_admission":
        return "cooldown_admission"
    if not r.admitted:
        return "not_admitted"
    if r.error and r.error.startswith("transport error"):
        return "transport_error"
    if r.ok:
        return None
    if r.status is not None:
        return f"upstream_{r.status}"
    return "connection_failure"


def build_pool_summary(outcome: AttemptOutcome, *, pool_name: str,
                       protocol: str, config_revision: int,
                       requested_model: str, candidates=()) -> dict:
    """AttemptOutcome → metadata.pool_summary v1（N7，IF build_pool_summary 同构）。

    attempt_count 只数真实上游调用（admitted=True）；retry_count=同目标连续
    再调用；fallback_count=切换目标后再调用；first/final 取首/末 admitted 的
    候选身份（无 admitted → 明确 null 不冒认）；逐 attempt 精简记录，错误
    固定码（C1），stream/tokens 未贯通前明确 null 不伪造 0。
    """
    admitted = [r for r in outcome.attempts if r.admitted]
    retry_count = fallback_count = 0
    prev = None
    for r in admitted:
        if prev is not None:
            if r.candidate_id == prev:
                retry_count += 1
            else:
                fallback_count += 1
        prev = r.candidate_id

    cands = {c.id: c for c in candidates or []}

    def _target(cid: str | None) -> dict | None:
        if cid is None:
            return None
        c = cands.get(cid)
        if c is None:
            return {"candidate_id": cid}
        # v1 身份：candidate_id/provider/requested_model_id/actual_model_id
        #（本层未区分请求别名，二者同值；T5 结构化传输接续细化）
        return {"candidate_id": cid, "provider": c.cloud_provider,
                "requested_model_id": c.physical_model,
                "actual_model_id": c.physical_model}

    if not outcome.ok:
        if outcome.committed:
            outcome_name = "committed_error"
        elif outcome.status is not None:
            outcome_name = "upstream_error"
        else:
            outcome_name = "pool_unavailable"
    else:
        outcome_name = "ok"

    return {
        "v": 1,
        "pool": pool_name,
        "protocol": protocol,
        "config_revision": config_revision,
        "requested_model": requested_model,
        "first_attempted": _target(admitted[0].candidate_id if admitted else None),
        "final_target": _target(admitted[-1].candidate_id if admitted else None),
        "attempt_count": len(admitted),
        "retry_count": retry_count,
        "fallback_count": fallback_count,
        "outcome": outcome_name,
        "attempts": [{
            "ordinal": r.ordinal, "candidate_id": r.candidate_id,
            "route": r.route, "status": r.status,
            "error": _safe_attempt_error(r),
            "committed": r.committed, "ok": r.ok, "admitted": r.admitted,
            "duration_ms": r.duration_ms,
            "stream": r.stream_state, "ttft_ms": r.ttft_ms,
            "tokens_in": r.tokens_in, "tokens_out": r.tokens_out,
            "usage_known": r.usage_known,
        } for r in outcome.attempts],
    }
