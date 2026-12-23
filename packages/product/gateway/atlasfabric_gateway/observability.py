# 观测面（③-3）：usage/TTFT 采集 + 异常环形缓冲 + 指标聚合 + Prometheus 文本。
# 采集失败不扰数据面：解析失败一律记 0/忽略，绝不向推理路径抛异常。
from __future__ import annotations

import calendar
import json
import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from itertools import count as _counter

# 窗口表（块11 O5 S3）：1h|24h|7d 为 now-秒窗，all 为全历史（None）；
# day|month 为「自然边界窗」——from_ts 取本地日界/月界而非 now-秒（时区锚
# =网关本地时区，R-O5-7），值以 "boundary" 标记（计算分支见
# resolve_window/_boundary_epoch）。
WINDOW_SECONDS = {"1h": 3600, "24h": 86400, "7d": 604800, "all": None,
                  "day": "boundary", "month": "boundary"}


def _boundary_epoch(name: str, now: float) -> float:
    """边界窗 from_epoch（R-O5-7，P-O5-1 收编——本裁决推翻 S3 初版 UTC 锚）：
    day=本地当日零点、month=本地当月一日起。时区锚=网关本地时区（用户
    「今日/本月」直觉，单机本地网关产品语义）。本地边界 → epoch → 由
    resolve_window 既有 gmtime 路径格式化为 UTC ISO cutoff（与存储同字节轴，
    _sql_cutoff 再归一 +00:00 形比较）。DST：mktime tm_isdst=-1 交由本机
    时区规则解析（不存在/重复的本地零点取近拟值——单机产品可接受）。"""
    lt = time.localtime(now)
    if name == "day":
        return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday,
                            0, 0, 0, 0, 0, -1))
    return time.mktime((lt.tm_year, lt.tm_mon, 1, 0, 0, 0, 0, 0, -1))


def resolve_window(window: str | None, now: float | None = None) -> tuple[str, str | None]:
    """窗口名 → (规范名, from_iso)；非法值回退 24h；all → None（全历史）；
    day|month → 本地日界/月界（自然边界窗，R-O5-7），cutoff 以 UTC ISO 呈现。"""
    now = time.time() if now is None else now
    seconds = WINDOW_SECONDS.get(window or "", WINDOW_SECONDS["24h"])
    name = window if window in WINDOW_SECONDS else "24h"
    if seconds == "boundary":
        from_epoch = _boundary_epoch(name, now)
    elif seconds is None:
        return (name, None)
    else:
        from_epoch = now - seconds
    return (name, time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(from_epoch)) + "Z")


def quantile(values: list[int | float], q: float):
    """原始值线性内插分位（排序 pos=(n-1)*q）；空集 → None。"""
    if not values:
        return None
    vs = sorted(values)
    if len(vs) == 1:
        return vs[0]
    pos = (len(vs) - 1) * q
    lo, hi = int(pos // 1), min(int(pos // 1) + 1, len(vs) - 1)
    frac = pos - lo
    return vs[lo] + (vs[hi] - vs[lo]) * frac


def _num(value) -> int:
    return 0 if value is None else int(value)


def aggregate_metrics(rows: list[dict], window: str, from_ts: str, to_ts: str) -> dict:
    """请求日志窗口聚合（纯函数；无伪造：无数据 → 零值结构，TTFT 缺失 → null）。
    Q08 T1a（0.1.43，F05-a 收口）：totals 增全局真实分位 p50_ms/p95_ms/
    ttft_p50_ms/ttft_samples——窗口内全部有效原始样本直算（无身份标签，
    不受 by_model 凭据门隐藏；by_model 加权平均的统计错误就此废止）。"""
    totals = {"requests": 0, "errors": 0, "error_rate": 0.0,
              "tokens_in": 0, "tokens_in_cached": 0, "tokens_out": 0,
              "p50_ms": 0, "p95_ms": 0, "ttft_p50_ms": None, "ttft_samples": 0}
    all_durations: list[int] = []
    all_ttfts: list[int] = []
    by_model_acc: dict[str, dict] = {}
    by_status = {"2xx": 0, "4xx": 0, "5xx": 0}
    for r in rows:
        status = int(r.get("status") or 0)
        model = r.get("model") or "(unknown)"
        totals["requests"] += 1
        if status >= 400 or r.get("error"):
            totals["errors"] += 1
        totals["tokens_in"] += _num(r.get("tokens_in"))
        totals["tokens_in_cached"] += _num(r.get("tokens_in_cached"))
        totals["tokens_out"] += _num(r.get("tokens_out"))
        cls = f"{status // 100}xx" if status // 100 in (2, 4, 5) else "other"
        if cls in by_status:
            by_status[cls] += 1
        else:
            by_status[cls] = 1
        acc = by_model_acc.setdefault(model, {
            "requests": 0, "errors": 0, "tokens_in": 0, "tokens_in_cached": 0,
            "tokens_out": 0, "durations": [], "ttfts": []})
        acc["requests"] += 1
        if status >= 400 or r.get("error"):
            acc["errors"] += 1
        acc["tokens_in"] += _num(r.get("tokens_in"))
        acc["tokens_in_cached"] += _num(r.get("tokens_in_cached"))
        acc["tokens_out"] += _num(r.get("tokens_out"))
        acc["durations"].append(int(r.get("duration_ms") or 0))
        if r.get("ttft_ms") is not None:
            acc["ttfts"].append(int(r["ttft_ms"]))
        all_durations.append(int(r.get("duration_ms") or 0))
        if r.get("ttft_ms") is not None:
            all_ttfts.append(int(r["ttft_ms"]))
    if totals["requests"]:
        totals["error_rate"] = round(totals["errors"] / totals["requests"], 6)
    # Q08 T1a：全局真实分位（全样本直算；TTFT 只对有值行取分位，样本数如实）
    totals["p50_ms"] = quantile(all_durations, 0.50) if all_durations else 0
    totals["p95_ms"] = quantile(all_durations, 0.95) if all_durations else 0
    totals["ttft_p50_ms"] = quantile(all_ttfts, 0.50) if all_ttfts else None
    totals["ttft_samples"] = len(all_ttfts)
    by_model = []
    for model, acc in by_model_acc.items():
        by_model.append({
            "model": model, "requests": acc["requests"], "errors": acc["errors"],
            "tokens_in": acc["tokens_in"], "tokens_in_cached": acc["tokens_in_cached"],
            "tokens_out": acc["tokens_out"],
            "duration_sum_ms": sum(acc["durations"]),
            "duration_p50_ms": quantile(acc["durations"], 0.50),
            "duration_p95_ms": quantile(acc["durations"], 0.95),
            "ttft_p50_ms": quantile(acc["ttfts"], 0.50),
            "ttft_p95_ms": quantile(acc["ttfts"], 0.95),
        })
    by_model.sort(key=lambda m: (-m["requests"], m["model"]))
    return {"window": window, "from_ts": from_ts, "to_ts": to_ts,
            "totals": totals, "by_model": by_model, "by_status": by_status}


def aggregate_by_pool(rows: list[dict]) -> list[dict]:
    """by_pool 池聚合（块11 O5 缺口3，R-O5-6）：pool_summary 行 → 每池
    总请求/端到端成功率/主力直达 vs 自动兜底次数/耗时 p50/p95/TTFT p50/
    Tokens 入出。

    独立性红线：本表数据源 = pool_summary 列（池路由请求），与 by_model
    （model 列 = 物理落点）各自独立计算，严禁合并视图——同一请求两表归置
    维度不同（走池兜底的请求 by_pool 归池、by_model 归物理落点），数字可
    不同且必须可不同。口径：
    - successes/outcome == "ok"（端到端成功）；success_rate = successes/requests；
    - primary_direct = 未换目标且确有上游调用的请求（fallback_count == 0 且
      attempt_count > 0）；fallbacks = Σ fallback_count（自动兜底次数）；
    - 无 admitted 候选的 pool_unavailable 行不计直达也不计兜底；
    - TTFT 只对有值行取分位（缺失不伪造 0）。
    纯函数；空输入 → 空表。"""
    acc: dict[str, dict] = {}
    for r in rows:
        ps = r.get("pool_summary")
        if not isinstance(ps, dict):
            continue
        pool = ps.get("pool") or "(unknown)"
        a = acc.setdefault(pool, {
            "requests": 0, "successes": 0, "primary_direct": 0, "fallbacks": 0,
            "durations": [], "ttfts": [], "tokens_in": 0, "tokens_out": 0})
        a["requests"] += 1
        if ps.get("outcome") == "ok":
            a["successes"] += 1
        fallback_count = _num(ps.get("fallback_count"))
        a["fallbacks"] += fallback_count
        if fallback_count == 0 and _num(ps.get("attempt_count")) > 0:
            a["primary_direct"] += 1
        a["durations"].append(_num(r.get("duration_ms")))
        if r.get("ttft_ms") is not None:
            a["ttfts"].append(int(r["ttft_ms"]))
        a["tokens_in"] += _num(r.get("tokens_in"))
        a["tokens_out"] += _num(r.get("tokens_out"))
    out = []
    for pool, a in acc.items():
        out.append({
            "pool": pool, "requests": a["requests"], "successes": a["successes"],
            "success_rate": (round(a["successes"] / a["requests"], 6)
                             if a["requests"] else 0.0),
            "primary_direct": a["primary_direct"], "fallbacks": a["fallbacks"],
            "duration_p50_ms": quantile(a["durations"], 0.50),
            "duration_p95_ms": quantile(a["durations"], 0.95),
            "ttft_p50_ms": quantile(a["ttfts"], 0.50),
            "tokens_in": a["tokens_in"], "tokens_out": a["tokens_out"],
        })
    out.sort(key=lambda p: (-p["requests"], p["pool"]))
    return out


# R-O5-8（P-O5-3 收编）：by_pool 口径固定说明——存量 NULL pool_summary 行
# （选择失败入账前的直连/存量行）不计入；不做 (direct) 组（避免直连/池路由
# 混淆）。响应以 by_pool_note 固定字段呈现。
BY_POOL_NOTE = ("by_pool 仅统计 pool_summary 在场的池路由请求；存量 NULL "
                "pool_summary 行不计入口径（不做 (direct) 组，R-O5-8）。")


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render_prometheus(stats: dict, anomalies_count: int, anomalies_by: dict[str, int],
                      engines_owned: int, version: str, *,
                      include_model_series: bool = True) -> str:
    """Prometheus 文本 0.0.4 导出（指标族见测试）。

    S3c-3（安全评审五批 #1）：include_model_series=False → 模型标签序列
    （by_model 计数/错误族）剔除，核心无标签序列保留（scrape 兼容面）——
    受限面由调用方按共享观测授权策略判定；剔除时附固定注释行说明。"""
    lines: list[str] = []
    totals = stats["totals"]

    lines.append("# TYPE atlasfabric_requests_total counter")
    lines.append(f"atlasfabric_requests_total {totals['requests']}")
    if include_model_series:
        lines.append("# TYPE atlasfabric_requests_by_model_total counter")
        for m in stats["by_model"]:
            esc = _escape_label(str(m["model"]))
            lines.append(f'atlasfabric_requests_by_model_total{{model="{esc}"}} {m["requests"]}')
        lines.append("# TYPE atlasfabric_request_errors_by_model_total counter")
        for m in stats["by_model"]:
            if m["errors"]:
                esc = _escape_label(str(m["model"]))
                lines.append(f'atlasfabric_request_errors_by_model_total{{model="{esc}"}} {m["errors"]}')
    else:
        lines.append("# restricted: model-labeled series omitted "
                     "(no valid credential)")
    lines.append("# TYPE atlasfabric_request_duration_ms summary")
    dur_sum = sum(m.get("duration_sum_ms", 0) for m in stats["by_model"])
    lines.append(f"atlasfabric_request_duration_ms_sum {dur_sum}")
    lines.append(f"atlasfabric_request_duration_ms_count {totals['requests']}")
    lines.append("# TYPE atlasfabric_tokens_total counter")
    for direction, value in (("in", totals["tokens_in"]),
                             ("in_cached", totals["tokens_in_cached"]),
                             ("out", totals["tokens_out"])):
        lines.append(f'atlasfabric_tokens_total{{direction="{direction}"}} {value}')
    lines.append("# TYPE atlasfabric_anomalies_active gauge")
    lines.append(f"atlasfabric_anomalies_active {anomalies_count}")
    lines.append("# TYPE atlasfabric_anomalies_total counter")
    for key, n in sorted(anomalies_by.items()):
        cat, sev = key.split("|", 1)
        lines.append(f'atlasfabric_anomalies_total{{category="{_escape_label(cat)}",'
                     f'severity="{_escape_label(sev)}"}} {n}')
    lines.append("# TYPE atlasfabric_engines_owned gauge")
    lines.append(f"atlasfabric_engines_owned {engines_owned}")
    lines.append("# TYPE atlasfabric_build_info gauge")
    lines.append(f'atlasfabric_build_info{{version="{_escape_label(version)}"}} 1')
    return "\n".join(lines) + "\n"


CATEGORIES = ("routing", "model", "auth", "config", "cloud")
SEVERITIES = ("info", "warning", "error", "critical")


@dataclass
class AnomalyEvent:
    id: str
    ts: str
    category: str
    severity: str
    model: str | None
    message: str
    status_code: int | None
    possible_cause: str | None
    detail: str | None
    epoch: float = 0.0  # 查询用原始纪元秒；不进 as_dict（API 形状固定 9 键）

    def as_dict(self) -> dict:
        return {"id": self.id, "ts": self.ts, "category": self.category,
                "severity": self.severity, "model": self.model,
                "message": self.message, "status_code": self.status_code,
                "possible_cause": self.possible_cause, "detail": self.detail}


class AnomalyCollector:
    """异常事件环形缓冲（IF R9 语义对齐）：maxsize 默认 500、纯内存不持久化。

    counts_by() = 缓冲现存（gauge）；totals_by() = 进程生命周期累计（counter，
    不随环形驱逐回落——Prometheus counter 语义，终审 Important）。
    """

    def __init__(self, maxsize: int = 500):
        self._events: deque[AnomalyEvent] = deque(maxlen=maxsize)
        self._totals: dict[str, int] = {}
        self._seq = _counter()
        self._lock = threading.Lock()

    def record(self, category: str, severity: str, model: str | None = None,
               message: str = "", status_code: int | None = None,
               possible_cause: str | None = None, detail: str | None = None,
               ts: float | None = None) -> AnomalyEvent:
        epoch = time.time() if ts is None else ts
        with self._lock:
            seq = next(self._seq) & 0xFFFF
            ev = AnomalyEvent(
                id=f"{int(epoch * 1000):x}-{seq:04x}",
                ts=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(epoch)) + "Z",
                category=category, severity=severity, model=model,
                message=message, status_code=status_code,
                possible_cause=possible_cause, detail=detail, epoch=epoch,
            )
            self._events.append(ev)
            key = f"{category}|{severity}"
            self._totals[key] = self._totals.get(key, 0) + 1
            return ev

    def query(self, since: float = 0.0, limit: int = 100,
              category: str | None = None, severity: str | None = None) -> list[AnomalyEvent]:
        want = max(0, int(limit))
        if want == 0:
            return []
        with self._lock:
            out = []
            for ev in reversed(self._events):  # 插入序倒序 = 最新在前
                if ev.epoch < since:
                    continue
                if (category is None or ev.category == category) and \
                        (severity is None or ev.severity == severity):
                    out.append(ev)
                    if len(out) >= want:
                        break
            return out

    def count(self) -> int:
        with self._lock:
            return len(self._events)

    def counts_by(self) -> dict[str, int]:
        """按 (category, severity) 计缓冲现存（环形驱逐会回落 → gauge 语义）。"""
        with self._lock:
            out: dict[str, int] = {}
            for ev in self._events:
                key = f'{ev.category}|{ev.severity}'
                out[key] = out.get(key, 0) + 1
            return out

    def totals_by(self) -> dict[str, int]:
        """按 (category, severity) 计进程生命周期累计（不随驱逐回落 → counter 语义）。"""
        with self._lock:
            return dict(self._totals)


# token/TTFT 存储界：SQLite INTEGER 上限 2^63-1；2^63 会 OverflowError 丢整条请求行，
# 负值会让计数器倒退——非法一律 0（终审 Important）。
_TOKEN_LIMIT = 1 << 62


def _as_int(value) -> int:
    """宽松取整：int/有限非负 float 可用，越界/负值/其余类型 → 0。"""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        v = value
    elif isinstance(value, float) and math.isfinite(value):
        v = int(value)
    else:
        return 0
    if v < 0 or v > _TOKEN_LIMIT:
        return 0
    return v


def parse_usage(body: bytes, content_type: str) -> tuple[int, int, int]:
    """从非流式 JSON 响应体提取 (tokens_in, tokens_in_cached, tokens_out)。

    口径对齐 IF normalize_usage（proxy/usage.py@8c9f490:37-81，A-B6，块6 T1
    审计 D3-18）——tokens_in 跨协议恒为总输入：
    - OpenAI 形（prompt_tokens 在场）：prompt_tokens 本即总输入（已含缓存
      命中部分，不得重复相加），cached 单列 prompt_tokens_details.cached_tokens；
    - Anthropic 形：input_tokens 仅是未缓存新增输入——总量 = input +
      cache_read + cache_creation，cached 单列 cache_read（cache_creation
      计入总量；requestlog 无独立列，不单列存储、不扩 schema）。

    兼容 OpenAI（prompt_tokens/completion_tokens + prompt_tokens_details.
    cached_tokens）与 IF 风格（prompt_tokens_cached）与 Anthropic
    （input_tokens/output_tokens + cache_read/cache_creation_input_tokens）。
    任何失败 → (0, 0, 0)。

    C1（0.1.57）计量面注意：本函数把 cache_creation 压进总量——计价面需要
    读写分价时请用 parse_usage_detail（分列 cache_read/cache_creation）。
    """
    try:
        if not content_type or "json" not in content_type.lower() or not body:
            return (0, 0, 0)
        payload = json.loads(body.decode("utf-8", errors="replace"))
        if not isinstance(payload, dict):
            return (0, 0, 0)
        usage = payload.get("usage")
        if not isinstance(usage, dict):
            # 块3 T3：包装响应（{"data":{…}} 信封）——与 translate.openai_to_
            # anthropic 的客户端解包同规则，token 口径一致（顶层优先）。
            data = payload.get("data")
            usage = data.get("usage") if isinstance(data, dict) else None
        if not isinstance(usage, dict):
            return (0, 0, 0)
        tokens_in, cached, tokens_out = _usage_fields(usage)
        return (tokens_in, cached, tokens_out)
    except Exception:
        return (0, 0, 0)


def parse_usage_detail(body: bytes, content_type: str) -> dict | None:
    """C1（0.1.57）计量面：非流式 JSON 响应体 → 缓存分列用量四元组。

    返回 {"tokens_in", "cache_read", "cache_creation", "tokens_out"}
    （tokens_in 跨协议恒为总输入，含 cache_read+cache_creation——与
    parse_usage 同口径）；usage 对象缺席/解析失败 → None（=未知，区别于
    已知零：usage 在场但全零 → 全零 dict，known zero）。Anthropic 的
    cache_creation（写价）与 cache_read（读价）分列不压扁——评审 C1-1
    （C2 定价正确性上限）。"""
    try:
        if not content_type or "json" not in content_type.lower() or not body:
            return None
        payload = json.loads(body.decode("utf-8", errors="replace"))
        if not isinstance(payload, dict):
            return None
        usage = payload.get("usage")
        if not isinstance(usage, dict):
            data = payload.get("data")
            usage = data.get("usage") if isinstance(data, dict) else None
        if not isinstance(usage, dict):
            return None
        return usage_cache_split(usage)
    except Exception:
        return None


def usage_cache_split(usage: dict) -> dict:
    """单 usage dict → 缓存分列四键 dict（总输入含 cache_read+creation）。

    OpenAI 形：cache_creation 恒 0（协议无写缓存概念）；Anthropic 形分列
    cache_read_input_tokens / cache_creation_input_tokens。"""
    if "prompt_tokens" in usage:
        total, cached, out = _usage_fields(usage)
        return {"tokens_in": total, "cache_read": cached,
                "cache_creation": 0, "tokens_out": out}
    read = _as_int(usage.get("cache_read_input_tokens"))
    creation = _as_int(usage.get("cache_creation_input_tokens"))
    total = _as_int(usage.get("input_tokens")) + read + creation
    out = _as_int(usage.get("completion_tokens", usage.get("output_tokens")))
    return {"tokens_in": total, "cache_read": read,
            "cache_creation": creation, "tokens_out": out}


def _usage_fields(usage: dict) -> tuple[int, int, int]:
    """单 usage dict → (tokens_in 总输入, cached 单列, tokens_out)。

    形态判据同基线（prompt_tokens 在场即 OpenAI 系）；Anthropic 系补回
    cache_read + cache_creation 成总输入（基线 usage.py:65-70 注释语义）。
    """
    if "prompt_tokens" in usage:
        tokens_in = _as_int(usage.get("prompt_tokens"))
        cached = 0
        details = usage.get("prompt_tokens_details")
        if isinstance(details, dict):
            cached = _as_int(details.get("cached_tokens"))
        if not cached:
            cached = _as_int(usage.get("prompt_tokens_cached"))
    else:
        tokens_in = (_as_int(usage.get("input_tokens"))
                     + _as_int(usage.get("cache_read_input_tokens"))
                     + _as_int(usage.get("cache_creation_input_tokens")))
        cached = _as_int(usage.get("prompt_tokens_cached",
                                   usage.get("cache_read_input_tokens")))
    tokens_out = _as_int(usage.get("completion_tokens", usage.get("output_tokens")))
    return (tokens_in, cached, tokens_out)


class SseUsageScanner:
    """SSE 流旁路扫描器：只读旁路，透传字节零改动。

    OpenAI：取首个携带 usage 对象的 data 事件；Anthropic：message_start 取
    input/cache，message_delta 累计 output_tokens（按字段 max 合并，A-B7）。
    TTFT = 请求起点 → 首个生成内容 delta（A-B8，块6 T1 审计 D3-20）——
    对齐 IF sse_buffer.py@8c9f490:14-18 v6.1：header/首字节/role-only 前言
    不算 token，扫描器在 feed 中自检首个内容 delta 时固定。
    单行采集缓冲设 _MAX_LINE_BYTES 上限：超限丢弃采集缓冲直到下一换行，
    透传不受影响（终审 Important：无换行长事件每次 feed 复制全部字节会无界增长）。
    """

    # 0.1.14 I-2：与桥接侧行 cap（server.py I17 = 1<<20）对齐——read1 使分片
    # 到达成常态，64KiB 会误伤跨片合法大行；超限「未完成行」仍 fail-closed
    # （sse_line_overflow），完整行仍按完整文法消费，不以完成态压制。
    _MAX_LINE_BYTES = 1 << 20
    # 0.1.14 I-1 安全评审二轮：finish 捷径的 tracked choice 数上限（防恶意
    # index 面无界放大内存）；超限停增长并永久禁用捷径。
    _MAX_TRACKED_CHOICES = 256

    def __init__(self, start_monotonic: float | None = None) -> None:
        self._buffer = b""
        self._tokens_in = 0
        self._tokens_in_cached = 0
        self._tokens_out = 0
        self._cache_read = 0        # C1（0.1.57）：计量面缓存分列
        self._cache_creation = 0
        self._openai_seen = False
        self._anthropic_started = False
        self._error_seen = False
        self._overflow_seen = False  # 单行超限：无法按完整文法解析，记账 fail-closed
        self._sentinel_completed = False  # [DONE] / message_stop（可信哨兵，粘性）
        self._choices_seen: set[int] = set()  # observed choice index（上限 256）
        self._choices_finished: set[int] = set()  # 已出 finish_reason 的 choice index
        self._finish_shortcut_ok = True  # 流形状含糊/超限即永久禁用 finish 捷径
        self._saw_explicit_index = False  # 显隐 index 混用侦测
        self._saw_implicit_choice = False
        self._start = time.monotonic() if start_monotonic is None else start_monotonic
        self._ttft_ms: int | None = None

    def mark_first_byte(self) -> None:
        """已废弃（0.1.17 A-B8）：TTFT 语义 = 首个生成内容 delta，不再由上游
        首字节固定。IF v6.1（sse_buffer.py:14-18）明文判定首字节时刻为语义
        错误——首 chunk 可能是 role-only/message_start 前言，或引擎缓冲后在
        生成末才冲刷整段（首字节≈总耗时，聚合 TPOT 派生失真）。方法保留仅
        兼容既有调用方/测试，server 各路径已不再调用；TTFT 由 feed 内
        _mark_content_ttft 按首个内容 delta 自检固定。"""
        if self._ttft_ms is None:
            self._ttft_ms = max(0, int((time.monotonic() - self._start) * 1000))

    @staticmethod
    def _is_content_delta(payload: dict) -> bool:
        """SSE 事件是否携带生成内容（首个内容 token 判据，A-B8；IF v6.1
        _has_content_token 同构并按任务口径扩 tool_calls/input_json）。

        - OpenAI：choices[].delta.content / reasoning_content 非空，或
          delta.tool_calls 非空；
        - Anthropic：content_block_delta 且 delta.text / thinking / content /
          partial_json（input_json_delta wire 键）/ input_json 非空。
        非 dict / 无非空内容 → False。
        """
        choices = payload.get("choices")
        if isinstance(choices, list):
            for ch in choices:
                delta = ch.get("delta") if isinstance(ch, dict) else None
                if not isinstance(delta, dict):
                    continue
                for k in ("content", "reasoning_content"):
                    v = delta.get(k)
                    if isinstance(v, str) and v:
                        return True
                tc = delta.get("tool_calls")
                if isinstance(tc, list) and tc:
                    return True
        if payload.get("type") == "content_block_delta":
            delta = payload.get("delta")
            if isinstance(delta, dict):
                for k in ("text", "thinking", "content", "partial_json",
                          "input_json"):
                    v = delta.get(k)
                    if isinstance(v, str) and v:
                        return True
        return False

    def _mark_content_ttft(self, payload: dict) -> None:
        """首个内容 delta 到达即固定 TTFT（A-B8）；一次性，其后不再更新。"""
        if self._ttft_ms is None and self._is_content_delta(payload):
            self._ttft_ms = max(0, int((time.monotonic() - self._start) * 1000))

    @property
    def ttft_ms(self) -> int | None:
        return self._ttft_ms

    def _merge_usage(self, usage: dict) -> None:
        """按字段 max 合并单帧 usage（A-B7，块6 T1 审计 D3-19）——对齐 IF
        proxy/sse_buffer.py@8c9f490:146-158（PR#17 H1）：单请求内 token 计数
        单调不减，分片/重复 usage 块不得把已计 tokens 打回小值/0；零值/缺失
        帧自然不覆盖（max(x, 0)=x）。Anthropic message_delta 的 output_tokens
        为累计值，max 同样保真。字段口径同 parse_usage（A-B6：Anthropic 形
        补回 cache_read+cache_creation 成总输入，cached 单列 cache_read）。
        C1（0.1.57）：cache_read/cache_creation 分列积累（result_detail
        计量面用）——OpenAI 帧无 creation 自然保持 0。"""
        t_in, cached, t_out = _usage_fields(usage)
        self._tokens_in = max(self._tokens_in, t_in)
        self._tokens_in_cached = max(self._tokens_in_cached, cached)
        self._tokens_out = max(self._tokens_out, t_out)
        split = usage_cache_split(usage)
        self._cache_read = max(self._cache_read, split["cache_read"])
        self._cache_creation = max(self._cache_creation,
                                   split["cache_creation"])

    @property
    def result(self) -> tuple[int, int, int]:
        return (self._tokens_in, self._tokens_in_cached, self._tokens_out)

    @property
    def result_detail(self) -> dict:
        """C1 计量面：缓存分列四键（总输入口径与 result 同源）。"""
        return {"tokens_in": self._tokens_in,
                "cache_read": self._cache_read,
                "cache_creation": self._cache_creation,
                "tokens_out": self._tokens_out}

    @property
    def completed(self) -> bool:
        """流以协议终态收尾：可信哨兵（OpenAI [DONE] / Anthropic
        message_stop，粘性）或 finish_reason 捷径（0.1.14 I-1：单 choice 与
        bridge _finish_seen 同判据；多 choice 须全部 observed choice 已
        finish）。捷径按当前集合即时计算、不落粘性闩（安全评审二轮：后到的
        新 choice 未完成不得被既有完成态掩盖），且仅当流形状单义有界——含糊
        （同帧多 choice 缺 index / 显隐混用）、非法 index 类型、distinct
        index 超限均永久禁用捷径，回落仅认哨兵。终态全无即提前 EOF，账本
        如实记。"""
        return self._sentinel_completed or (
            self._finish_shortcut_ok
            and bool(self._choices_seen)
            and self._choices_finished >= self._choices_seen
        )

    @property
    def overflow_seen(self) -> bool:
        """块3 T2 安全评审：单行超出采集上限且无换行（无法按完整文法解析）
        ——整行放弃并 fail-closed 记账（sse_line_overflow），不做子串猜测。"""
        return self._overflow_seen

    @property
    def error_seen(self) -> bool:
        """块3 T2：流内带内错误帧（event:error / data.error / Anthropic type:error）
        已出现——透传旁路只侦测不改字节（_record 据此记 inband_error）。"""
        return self._error_seen

    def feed(self, chunk: bytes) -> None:
        try:
            self._buffer += chunk
            # 块3 T2 安全评审重构：完整行逐一按完整文法消费——哨兵/错误侦测与
            # 用量采集同一文法（无第二弱文法、无跨丢弃界的漏检、无误报子串）；
            # 上限只约束「未完成行」：超限单行无法解析，整体放弃并 fail-closed
            # 记账（overflow_seen → sse_line_overflow），不做子串猜测。
            while True:
                nl = self._buffer.find(b"\n")
                if nl < 0:
                    if len(self._buffer) > self._MAX_LINE_BYTES:
                        self._overflow_seen = True
                        self._buffer = b""
                    break
                line, self._buffer = self._buffer.split(b"\n", 1)
                self._consume_line(line)
        except Exception:
            pass  # 旁路扫描永不向数据面抛异常

    def _observe_choices(self, choices: list) -> None:
        """0.1.14 I-1 安全评审：finish 捷径只在单义有界的流形状上生效——
        同帧多 choice 缺 index（无法归并单义）、显式/隐式 index 混用（跨帧
        同理）、非法 index 类型、结构非法或 distinct index 超
        _MAX_TRACKED_CHOICES，任一出现即永久禁用捷径（回落仅认哨兵；缺哨兵
        即如实记提前 EOF——含糊流的账本方向为过报而非漏报）。"""
        entries: list[tuple[int | None, bool]] = []  # (index 或 None, finish?)
        malformed = False
        for choice in choices:
            if not isinstance(choice, dict):
                malformed = True
                continue
            idx = choice.get("index")
            fr = bool(choice.get("finish_reason"))
            if idx is None:
                entries.append((None, fr))
            elif isinstance(idx, int) and not isinstance(idx, bool):
                entries.append((idx, fr))
            else:
                malformed = True
        if malformed:
            self._finish_shortcut_ok = False
        implicit = [e for e in entries if e[0] is None]
        explicit = [e for e in entries if e[0] is not None]
        if ((len(entries) > 1 and implicit) or (implicit and explicit)
                or (implicit and self._saw_explicit_index)
                or (explicit and self._saw_implicit_choice)):
            self._finish_shortcut_ok = False  # 形状含糊：多隐式 / 显隐混用
        if implicit:
            self._saw_implicit_choice = True
        if explicit:
            self._saw_explicit_index = True
        for idx, fr in explicit:
            if idx not in self._choices_seen and \
                    len(self._choices_seen) >= self._MAX_TRACKED_CHOICES:
                self._finish_shortcut_ok = False  # 超限：停增长并禁用捷径
                break
            self._choices_seen.add(idx)
            if fr:
                self._choices_finished.add(idx)
        for _, fr in implicit:  # 隐式仅单 choice 帧可达此处，归并 index 0
            if 0 not in self._choices_seen and \
                    len(self._choices_seen) >= self._MAX_TRACKED_CHOICES:
                self._finish_shortcut_ok = False
                break
            self._choices_seen.add(0)
            if fr:
                self._choices_finished.add(0)

    def _consume_line(self, raw: bytes) -> None:
        line = raw.decode("utf-8", errors="replace").strip()
        if line.startswith("event:") and line[6:].strip().lower() == "error":
            self._error_seen = True
            return
        if not line.startswith("data:"):
            return
        payload_text = line[len("data:"):].strip()
        if not payload_text:
            return  # 空 data 事件非终态（安全评审：不得据此置完成态）
        if payload_text == "[DONE]":
            self._sentinel_completed = True
            return
        try:
            payload = json.loads(payload_text)
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        # A-B8：首个内容 delta 固定 TTFT（header/前言/空 delta 不触发）。
        self._mark_content_ttft(payload)
        if payload.get("error") is not None or payload.get("type") == "error":
            self._error_seen = True
        if payload.get("type") == "message_stop":
            self._sentinel_completed = True
        # 0.1.14 I-1：OpenAI 兼容流 finish_reason 终态捷径——按单义有界流形状
        # 生效（安全评审两轮：多 choice 全完成、即时计算不落闩、含糊/超限禁用）。
        choices = payload.get("choices")
        if isinstance(choices, list):
            self._observe_choices(choices)
        msg_type = payload.get("type")
        if msg_type == "message_start":
            self._anthropic_started = True
            message = payload.get("message")
            usage = message.get("usage") if isinstance(message, dict) else None
            if isinstance(usage, dict):
                # A-B6/A-B7：与 parse_usage 同口径（总量含 cache_read 与
                # cache_creation）+ 按字段 max 合并。
                self._merge_usage(usage)
            return
        if msg_type == "message_delta" and self._anthropic_started:
            usage = payload.get("usage")
            if isinstance(usage, dict):
                self._merge_usage(usage)
            return
        if "usage" in payload and isinstance(payload.get("usage"), dict):
            self._merge_usage(payload["usage"])
            self._openai_seen = True
