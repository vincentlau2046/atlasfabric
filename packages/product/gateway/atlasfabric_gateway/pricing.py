# C2/T-19（FR-19/AC-19，0.1.58）成本估值：**读时派生**——不落金额列，价目
# 写入晚于请求是常态（D5 裁决：版本化价目 + 预算仅提示；价格录入历史照样可
# 复算）。三价公式（评审确认，C1-1 衔接：写价≠读价）：
#   (tokens_in − cache_read − cache_creation)×input价
#   + cache_read×cache_read价 + cache_creation×cache_creation价
#   + tokens_out×output价，再 /1_000_000（单价为「每百万 token」美元数）。
# 缺价只阻断非零分量（0×任何价=0，评审 pin ②）；非零分量缺价 → 整笔
# amount=None + missing=<列名>（不做部分估算）；无区间匹配 → missing="input"；
# 用量未知 → missing="usage_unknown:<C1 unknown_reason>" 直通不重推导。
# 区间匹配：键=provider/model/currency × 行 ts 落点 [from, to)，to=None 开放
# 末端，命中取 from 最晚（更正区间覆盖语义）；时间戳为 UTC 规范形 …Z（写入
# 侧 fail-closed 保证同形），同形字符串字典序=时间序，零解析开销。
# Decimal 全程字符串形进出（评审 pin ④）；金额仅在展示层舍入，此处输出精确
# 值字符串（format(x.normalize(), "f") 避免 0E-6 科学计数形）。
from __future__ import annotations

from decimal import Decimal
from typing import Any

from atlasfabric_gateway import config

_MILLION = Decimal(1000000)
_COMPONENTS = (  # (用量字段, 对应价列) —— 缺价指名顺序
    ("tokens_in_minus_cache", "input"),
    ("cache_read", "cache_read"),
    ("cache_creation", "cache_creation"),
    ("tokens_out", "output"),
)


def load_prices(root) -> dict[str, Any]:
    return config.read_prices(root)


def write_prices(root, prices: list[dict[str, Any]], expected_revision: int) -> int:
    return config.write_prices(root, prices, expected_revision)


def _match_interval(entries: list[dict[str, Any]], *, provider: str,
                    model: str, currency: str, ts: str) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("provider") != provider or entry.get("model") != model \
                or entry.get("currency") != currency:
            continue
        start = entry.get("effective_from") or ""
        end = entry.get("effective_to")
        if start <= ts and (end is None or ts < end):
            if best is None or start > (best.get("effective_from") or ""):
                best = entry
    return best


def value_event(*, provider: str, model: str, currency: str,
                tokens_in: int | None, cache_read: int | None,
                cache_creation: int | None, tokens_out: int | None,
                usage_known: bool | None, unknown_reason: str | None,
                ts: str, prices: dict[str, Any] | None) -> dict[str, Any]:
    """对单条请求用量做读时估值。返回 {amount, currency, price_version,
    missing, clamped}；amount 为精确十进制字符串或 None（missing 指名原因）；
    price_version=估值所用**价目文件 revision**（区间命中时点价的载体文件
    版本，非条目级序号——区间不可变，条目无独立版本号）；clamped=普通输入
    分量被钳 0（tokens_in < read+creation 的上游报数异常，显式可见不静默）。"""
    out: dict[str, Any] = {"amount": None, "currency": currency,
                           "price_version": None, "missing": None,
                           "clamped": False}
    if usage_known is not True:
        # 已知零≠未知（C1 纪律同构）：未知直通 C1 原因，不装懂不重推导
        out["missing"] = f"usage_unknown:{unknown_reason or 'no_usage_evidence'}"
        return out
    revision = (prices or {}).get("revision")
    entry = _match_interval((prices or {}).get("prices") or [],
                            provider=provider, model=model,
                            currency=currency, ts=ts)
    if entry is None:
        out["price_version"] = revision
        out["missing"] = "input"
        return out
    out["price_version"] = revision
    # 普通输入分量钳非负：C1 语义 tokens_in ≥ read+creation 应恒成立；违反
    # 即上游报数异常——钳 0 防负额且 clamped=True 显式可见（评审 nit，不静默）
    raw_normal = int(tokens_in or 0) - int(cache_read or 0) \
        - int(cache_creation or 0)
    out["clamped"] = raw_normal < 0
    counts = {
        "tokens_in_minus_cache": max(raw_normal, 0),
        "cache_read": int(cache_read or 0),
        "cache_creation": int(cache_creation or 0),
        "tokens_out": int(tokens_out or 0),
    }
    for count_key, price_col in _COMPONENTS:
        if counts[count_key] != 0 and entry.get(price_col) is None:
            out["missing"] = price_col
            return out
    total = Decimal(0)
    for count_key, price_col in _COMPONENTS:
        count = counts[count_key]
        if count:
            total += Decimal(count) * Decimal(str(entry[price_col]))
    out["amount"] = format((total / _MILLION).normalize(), "f")
    return out
