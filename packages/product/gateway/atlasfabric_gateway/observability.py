# 观测面（③-3）：usage/TTFT 采集 + 异常环形缓冲 + 指标聚合 + Prometheus 文本。
# 采集失败不扰数据面：解析失败一律记 0/忽略，绝不向推理路径抛异常。
from __future__ import annotations

import json
import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from itertools import count as _counter

WINDOW_SECONDS = {"1h": 3600, "24h": 86400, "7d": 604800, "all": None}


def resolve_window(window: str | None, now: float | None = None) -> tuple[str, str | None]:
    """窗口名 → (规范名, from_iso)；非法值回退 24h；all → None（全历史）。"""
    now = time.time() if now is None else now
    seconds = WINDOW_SECONDS.get(window or "", WINDOW_SECONDS["24h"])
    name = window if window in WINDOW_SECONDS else "24h"
    if seconds is None:
        return (name, None)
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
    """请求日志窗口聚合（纯函数；无伪造：无数据 → 零值结构，TTFT 缺失 → null）。"""
    totals = {"requests": 0, "errors": 0, "error_rate": 0.0,
              "tokens_in": 0, "tokens_in_cached": 0, "tokens_out": 0}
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
    if totals["requests"]:
        totals["error_rate"] = round(totals["errors"] / totals["requests"], 6)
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


def _escape_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def render_prometheus(stats: dict, anomalies_count: int, anomalies_by: dict[str, int],
                      engines_owned: int, version: str) -> str:
    """Prometheus 文本 0.0.4 导出（指标族见测试）。"""
    lines: list[str] = []
    totals = stats["totals"]

    lines.append("# TYPE atlasfabric_requests_total counter")
    lines.append(f"atlasfabric_requests_total {totals['requests']}")
    lines.append("# TYPE atlasfabric_requests_by_model_total counter")
    for m in stats["by_model"]:
        esc = _escape_label(str(m["model"]))
        lines.append(f'atlasfabric_requests_by_model_total{{model="{esc}"}} {m["requests"]}')
    lines.append("# TYPE atlasfabric_request_errors_by_model_total counter")
    for m in stats["by_model"]:
        if m["errors"]:
            esc = _escape_label(str(m["model"]))
            lines.append(f'atlasfabric_request_errors_by_model_total{{model="{esc}"}} {m["errors"]}')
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
    input/cache，message_delta 累加 output_tokens。
    TTFT = 请求起点 → 上游首字节，在首块到达时固定（终审 Important）。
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
        """server 在收到上游首字节（首 chunk 前沿）时调用一次；TTFT 就此固定。"""
        if self._ttft_ms is None:
            self._ttft_ms = max(0, int((time.monotonic() - self._start) * 1000))

    @property
    def ttft_ms(self) -> int | None:
        return self._ttft_ms

    @property
    def result(self) -> tuple[int, int, int]:
        return (self._tokens_in, self._tokens_in_cached, self._tokens_out)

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
                # A-B6：与 parse_usage/_usage_fields 同口径——总量含 cache_read
                # 与 cache_creation（IF usage.py normalize 语义）。
                self._tokens_in = (_as_int(usage.get("input_tokens"))
                                   + _as_int(usage.get("cache_read_input_tokens"))
                                   + _as_int(usage.get("cache_creation_input_tokens")))
                self._tokens_in_cached = _as_int(usage.get("cache_read_input_tokens"))
            return
        if msg_type == "message_delta" and self._anthropic_started:
            usage = payload.get("usage")
            if isinstance(usage, dict) and "output_tokens" in usage:
                self._tokens_out = _as_int(usage.get("output_tokens"))
            return
        if "usage" in payload and isinstance(payload.get("usage"), dict):
            usage = payload["usage"]
            self._tokens_in = _as_int(usage.get("prompt_tokens"))
            tokens_out = _as_int(usage.get("completion_tokens"))
            if tokens_out:
                self._tokens_out = tokens_out
            cached = 0
            details = usage.get("prompt_tokens_details")
            if isinstance(details, dict):
                cached = _as_int(details.get("cached_tokens"))
            if not cached:
                cached = _as_int(usage.get("prompt_tokens_cached"))
            self._tokens_in_cached = cached
            self._openai_seen = True
