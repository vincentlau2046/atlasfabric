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

# C3 · T-20：成本面窗口独立枚举（整体层裁决 ④——不共享 /api/metrics 的
# WINDOW_SECONDS：展示面对未知值回退 24h，成本面是显式预算语义，静默回退
# 会算错钱 → 400 不同则）。机制复用：[from, to) 半开 + UTC ISO 比较。
COST_WINDOWS = ("24h", "7d", "30d")
_WINDOW_SECONDS = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}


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


# ---------- C3 · T-20 聚合（FR-20/AC-20，0.1.59）----------
# 窗口内计量行逐行 value_event 直和（整体层 C3-D 确认）：币种取价目在册键
# 枚举（=C2 钉③，事件币种取价目权威），逐行按自身 ts 区间匹配。分项计数
# 与 C1/C2 原因码一一对应直通不重推导；未定价（无价目键或时点无区间命中）
# 与缺价（区间命中但列缺）分列——T19-X1 逐原因计数。三态之外第④态 ok
# （C3-A：低于阈值且证据完整，不得并入 unset）。预算=可变现行配置（C3-C，
# 不复用价目区间不可变机器）；threshold=0 允许（恒 reached，C3-E）。

def _currencies_for(prices: dict[str, Any] | None, provider: str,
                    model: str) -> list[str]:
    return sorted({e.get("currency")
                   for e in (prices or {}).get("prices") or []
                   if isinstance(e, dict)
                   and e.get("provider") == provider and e.get("model") == model
                   and isinstance(e.get("currency"), str)})


def _group_sort_key(group: dict[str, Any]) -> tuple[str, int, str]:
    # provider 升序、currency 升序、null 殿后（整体层裁决 ③）
    cur = group["currency"]
    return (group["provider"], 1 if cur is None else 0, cur or "")


def aggregate_costs(*, as_of: str, window: str, window_from: str,
                    window_to: str, attempts: list[dict[str, Any]],
                    requests_total: int, metering_failures: int,
                    prices: dict[str, Any] | None,
                    budgets: dict[str, Any] | None) -> dict[str, Any]:
    """窗口成本聚合（纯函数）。金额 Decimal 字符串形精确直和（展示层才
    舍入）；聚合不携带账号/密钥/原始请求/错误文本。"""
    totals: dict[tuple[str, str | None], dict[str, Any]] = {}
    _top = {"unknown_count": 0, "missing_price_count": 0, "unpriced_count": 0}

    def _group(provider: str, currency: str | None) -> dict[str, Any]:
        return totals.setdefault((provider, currency), {
            "provider": provider, "currency": currency,
            "estimated_amount": None, "estimated_count": 0,
            "unknown_count": 0, "missing_price_count": 0,
            "unpriced_count": 0, "unsupported_unit_count": 0,
        })

    for a in attempts or []:
        if not isinstance(a, dict):
            continue
        # 窗口半开 [from, to) 由本函数持有（AC-20 固定时钟钉点）——SQL 预
        # 过滤之外的第二道边界，起点命中/终点排除
        ts = a.get("ts") or ""
        if not (window_from <= ts < window_to):
            continue
        provider = a.get("provider") or ""
        model = a.get("actual_model") or ""
        currencies = _currencies_for(prices, provider, model)
        # 顶层分原因计数=**尝试级唯一分类**（双席票 C3-F/T20-X2 同发现同
        # 修法，路线 a：#195「禁叠加各组笔数作为全局笔数」——usage_unknown
        # 本就是行级属性；多币种键下组级计数是「按币种平行视图」语义自洽，
        # 顶层回归唯一键计：unknown→1；无任何币种区间命中→unpriced 1；
        # 否则命中区间但列缺（任何币种视图都估不出）→missing_price 1。
        # 组级计数不动（币种视图口径，metrics-dictionary 写明两级差）。
        known = a.get("usage_known") == 1
        matched_any = False
        estimated_any = False
        for cur in (currencies or [None]):
            entry = _match_interval((prices or {}).get("prices") or [],
                                    provider=provider, model=model,
                                    currency=cur, ts=ts)
            v = value_event(
                provider=provider, model=model, currency=cur,
                tokens_in=a.get("tokens_in"), cache_read=a.get("cache_read"),
                cache_creation=a.get("cache_creation"),
                tokens_out=a.get("tokens_out"),
                usage_known=(a.get("usage_known") == 1),
                unknown_reason=a.get("unknown_reason"),
                ts=ts, prices=prices)
            g = _group(provider, cur)
            missing = v.get("missing")
            if missing is None:
                estimated_any = True
                g["estimated_count"] += 1
                amount = Decimal(v["amount"])
                g["estimated_amount"] = (
                    amount if g["estimated_amount"] is None
                    else g["estimated_amount"] + amount)
            elif missing.startswith("usage_unknown:"):
                g["unknown_count"] += 1
            elif entry is None:
                g["unpriced_count"] += 1       # 无区间命中=时点未定价
            else:
                g["missing_price_count"] += 1  # 区间命中但列缺（T19-X1）
            # unsupported_unit：C2 原因码尚无生产者，恒 0（契约位保留）
            if entry is not None:
                matched_any = True
        if not known:
            _top["unknown_count"] += 1
        elif estimated_any:
            pass                                # 可估：顶层无原因计数
        elif matched_any:
            _top["missing_price_count"] += 1
        else:
            _top["unpriced_count"] += 1

    threshold_by = {}
    for t in (budgets or {}).get("thresholds") or []:
        if isinstance(t, dict) and t.get("window") == window:
            try:
                threshold_by[(t.get("provider"), t.get("currency"))] = \
                    Decimal(str(t.get("threshold")))
            except Exception:
                continue

    # 供应方级证据缺口传播（AC-20a 语义）：null 币种组（无价目键）的笔数
    # 对该供应方所有币种组都是缺口——未定价笔归属哪个币种不可知，证据
    # 不足附着于供应方而非单一币种组。只影响 status 判定，不改各组计数。
    provider_null_gap: dict[str, int] = {}
    for (provider, cur), g in totals.items():
        if cur is None:
            provider_null_gap[provider] = provider_null_gap.get(provider, 0) \
                + g["estimated_count"] + g["unknown_count"] \
                + g["missing_price_count"] + g["unpriced_count"]

    by_currency = []
    for (provider, cur), g in sorted(totals.items(), key=lambda kv: _group_sort_key(kv[1])):
        row = dict(g)
        if row["estimated_amount"] is not None:
            row["estimated_amount"] = format(row["estimated_amount"].normalize(), "f")
        threshold = threshold_by.get((provider, cur))
        row["threshold"] = (format(threshold.normalize(), "f")
                            if threshold is not None else None)
        gap = (row["unknown_count"] + row["missing_price_count"]
               + row["unpriced_count"] + row["unsupported_unit_count"]
               + (provider_null_gap.get(provider, 0) if cur is not None else 0))
        if threshold is None:
            row["status"] = "unset"
        elif row["estimated_amount"] is not None \
                and Decimal(row["estimated_amount"]) >= threshold:
            row["status"] = "reached"
        elif gap > 0:
            row["status"] = "incomplete"
        else:
            row["status"] = "ok"            # C3-A：低于阈值且证据完整
        by_currency.append(row)

    with_attempts = len({a.get("request_id") for a in attempts or []
                         if isinstance(a, dict)})
    legacy = max(int(requests_total or 0) - with_attempts, 0)
    return {
        "as_of": as_of, "window": window,
        "from": window_from, "to": window_to,
        "display_enabled": bool((budgets or {}).get("display_enabled")),
        "by_currency": by_currency,
        "unpriced_count": _top["unpriced_count"],
        "unknown_count": _top["unknown_count"],
        "missing_price_count": _top["missing_price_count"],
        "unsupported_unit_count": 0,
        "legacy_unattributed_requests": legacy,
        # C3-G（双席附议）：coverage_incomplete=**日志覆盖语义**收窄——
        # 旧行无明细或计量写失败=窗口日志不完整；证据缺口留在组内计数
        # +status（不混装，任一缺价恒 True 使字段失去区分度）
        "coverage_incomplete": bool(legacy or metering_failures),
        "metering_failures_total": int(metering_failures or 0),
    }
