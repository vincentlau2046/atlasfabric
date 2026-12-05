# 观测面（③-3）：usage/TTFT 采集 + 异常环形缓冲 + 指标聚合 + Prometheus 文本。
# 采集失败不扰数据面：解析失败一律记 0/忽略，绝不向推理路径抛异常。
from __future__ import annotations

import json
import threading
import time
from collections import deque
from dataclasses import dataclass
from itertools import count as _counter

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
    """异常事件环形缓冲（IF R9 语义对齐）：maxsize 默认 500、纯内存不持久化。"""

    def __init__(self, maxsize: int = 500):
        self._events: deque[AnomalyEvent] = deque(maxlen=maxsize)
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
        """按 (category, severity) 计数，供 Prometheus 导出。"""
        with self._lock:
            out: dict[str, int] = {}
            for ev in self._events:
                key = f'{ev.category}|{ev.severity}'
                out[key] = out.get(key, 0) + 1
            return out


def _as_int(value) -> int:
    """宽松取整：int/float 可用，其余 0。"""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == value:  # 排除 NaN
        return int(value)
    return 0


def parse_usage(body: bytes, content_type: str) -> tuple[int, int, int]:
    """从非流式 JSON 响应体提取 (tokens_in, tokens_in_cached, tokens_out)。

    兼容 OpenAI（prompt_tokens/completion_tokens + prompt_tokens_details.cached_tokens）
    与 IF 风格（prompt_tokens_cached）与 Anthropic（input_tokens/output_tokens +
    cache_read_input_tokens）。任何失败 → (0, 0, 0)。
    """
    try:
        if not content_type or "json" not in content_type.lower() or not body:
            return (0, 0, 0)
        payload = json.loads(body.decode("utf-8", errors="replace"))
        if not isinstance(payload, dict):
            return (0, 0, 0)
        usage = payload.get("usage")
        if not isinstance(usage, dict):
            return (0, 0, 0)
        tokens_in = _as_int(usage.get("prompt_tokens", usage.get("input_tokens")))
        tokens_out = _as_int(usage.get("completion_tokens", usage.get("output_tokens")))
        cached = 0
        details = usage.get("prompt_tokens_details")
        if isinstance(details, dict):
            cached = _as_int(details.get("cached_tokens"))
        if not cached:
            cached = _as_int(usage.get("prompt_tokens_cached", usage.get("cache_read_input_tokens")))
        return (tokens_in, cached, tokens_out)
    except Exception:
        return (0, 0, 0)


class SseUsageScanner:
    """SSE 流旁路扫描器：只读旁路，透传字节零改动。

    OpenAI：取首个携带 usage 对象的 data 事件；Anthropic：message_start 取
    input/cache，message_delta 累加 output_tokens。
    """

    def __init__(self) -> None:
        self._buffer = b""
        self._tokens_in = 0
        self._tokens_in_cached = 0
        self._tokens_out = 0
        self._openai_seen = False
        self._anthropic_started = False
        self._mark_time: float | None = None

    def mark_first_byte(self) -> None:
        """server 在收到上游首字节（首 chunk 前沿）时调用一次。"""
        if self._mark_time is None:
            self._mark_time = time.monotonic()

    @property
    def ttft_ms(self) -> int | None:
        if self._mark_time is None:
            return None
        return max(0, int((time.monotonic() - self._mark_time) * 1000))

    @property
    def result(self) -> tuple[int, int, int]:
        return (self._tokens_in, self._tokens_in_cached, self._tokens_out)

    def feed(self, chunk: bytes) -> None:
        try:
            self._buffer += chunk
            while b"\n" in self._buffer:
                line, self._buffer = self._buffer.split(b"\n", 1)
                self._consume_line(line)
        except Exception:
            pass  # 旁路扫描永不向数据面抛异常

    def _consume_line(self, raw: bytes) -> None:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line.startswith("data:"):
            return
        payload_text = line[len("data:"):].strip()
        if not payload_text or payload_text == "[DONE]":
            return
        try:
            payload = json.loads(payload_text)
        except Exception:
            return
        if not isinstance(payload, dict):
            return
        msg_type = payload.get("type")
        if msg_type == "message_start":
            self._anthropic_started = True
            message = payload.get("message")
            usage = message.get("usage") if isinstance(message, dict) else None
            if isinstance(usage, dict):
                self._tokens_in = _as_int(usage.get("input_tokens"))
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
