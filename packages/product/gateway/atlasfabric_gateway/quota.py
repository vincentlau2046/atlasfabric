# 块10 O4：Provider 余量域——OAuth 账号池选号器 + 账号级冷却账本（S3）、
# 第一层声明式余量探针 + Codex 原生窗口查询（S4）、第二层上游响应头捕获
#（S5）。语义锚：ledger docs/sdd/2026-12-11-block10-o4-oauth-quota/
# progress.md S3-S5 + R-O4-1（账号粒度边界）/ R-O4-3（探针纯数据零 eval）/
# R-O4-5（头捕获白名单、原始头值不落日志）+ F-O4-2（冷却 TTL 分立）/
# F-O4-3（头名清单）。
#
# 两套冷却语义分立（F-O4-2，勿混用）：
# - O1 pools.parse_retry_after（pools.py:360）：端点级 429 重试**等待**取值，
#   0..3600 钳制（超长 Retry-After 交 run_attempts MAX_RETRY_WAIT_S 切候选）；
# - 本模块账号级冷却账本：429 后**账号冷却 TTL** = Retry-After 原值（不做
#   3600 钳——Codex 5h 配额窗语义下超 1h 的 Retry-After 合法）或缺省
#   ACCOUNT_COOLDOWN_DEFAULT_S（5h 窗）。两套各服务各的决策面，不复用、
#   不共享常量（R-O4-1：O1 池冷却键 cloud:<provider> 端点级不变，账号级
#   冷却为本注入层内部账本，对池透明）。
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable

from . import cloud as cloud_mod
from . import oauth as oauth_mod

# 账号级冷却缺省 TTL：Codex 5h 配额窗（18000s）。独立常量——刻意不复用
# pools.DEFAULT_RETRY_WAIT_S / MAX_RETRY_WAIT_S（O1 等待语义，F-O4-2）。
ACCOUNT_COOLDOWN_DEFAULT_S = 18000.0


def parse_retry_after_raw(raw: Any, *, now: float | None = None) -> float | None:
    """Retry-After 原值解析（账号冷却 TTL 专用；F-O4-2 与 O1 钳制分立）。

    delay-seconds（ASCII 数字串）→ 原值 float（无 3600 钳——超 1h 合法，
    如 Codex 5h 窗）；HTTP-date → (date - now) 秒；缺失/畸形/非有限值
    （inf/nan）/负值（过去时刻）→ None（调用方回缺省 5h 窗）。
    """
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if text.isascii() and text.isdigit():
        return float(int(text))
    try:
        val = float(text)
    except (TypeError, ValueError):
        try:
            dt = parsedate_to_datetime(text)
        except (TypeError, ValueError, OverflowError):
            return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        now_dt = (datetime.now(timezone.utc) if now is None
                  else datetime.fromtimestamp(now, tz=timezone.utc))
        val = (dt - now_dt).total_seconds()
    if not math.isfinite(val) or val < 0:
        return None
    return val


class AccountCooldownLedger:
    """账号级 429 冷却账本（纯内存、进程内、线程安全；R-O4-1 注入层内部
    账本——对 O1 池冷却透明，不动 pools 域语义）。

    TTL 取值（F-O4-2 分立）：note_429 经 parse_retry_after_raw 取 Retry-After
    原值（无 3600 钳）或缺省 ACCOUNT_COOLDOWN_DEFAULT_S（Codex 5h 窗）。
    账本不读 HTTP 头——原始头值解析后只传秒数入账（R-O4-5 同族纪律）。"""

    def __init__(self, *, default_ttl_s: float = ACCOUNT_COOLDOWN_DEFAULT_S):
        self._default_ttl = float(default_ttl_s)
        self._until: dict[str, float] = {}
        self._lock = threading.Lock()

    def cool(self, account_id: str, ttl_s: float,
             *, now: float | None = None) -> float:
        if not isinstance(account_id, str) or not account_id:
            raise ValueError("account_id 须为非空字符串")
        now = time.time() if now is None else now
        try:
            ttl = float(ttl_s)
        except (TypeError, ValueError):
            ttl = -1.0
        if not math.isfinite(ttl) or ttl < 0:
            ttl = self._default_ttl
        with self._lock:
            self._until[account_id] = now + ttl
        return ttl

    def note_429(self, account_id: str, retry_after_raw: Any = None,
                 *, now: float | None = None) -> float:
        """429 入账：TTL = Retry-After 原值（可解析时）或 5h 窗缺省。"""
        ttl = parse_retry_after_raw(retry_after_raw, now=now)
        if ttl is None:
            ttl = self._default_ttl
        return self.cool(account_id, ttl, now=now)

    def cooled(self, account_id: str, *, now: float | None = None) -> bool:
        return self.remaining_s(account_id, now=now) > 0.0

    def remaining_s(self, account_id: str,
                    *, now: float | None = None) -> float:
        now = time.time() if now is None else now
        with self._lock:
            until = self._until.get(account_id)
        if until is None:
            return 0.0
        return max(0.0, until - now)

    def clear(self, account_id: str) -> None:
        with self._lock:
            self._until.pop(account_id, None)

    def cooled_ids(self, *, now: float | None = None) -> set[str]:
        now = time.time() if now is None else now
        with self._lock:
            return {a for a, t in self._until.items() if t > now}


# 进程内缺省账本（select_account 不传 ledger 时的直呼形态；server 经
# make_server 闭包持有独立实例——测试间不串扰由调用方保证）。
_DEFAULT_LEDGER = AccountCooldownLedger()


def select_account(
    root: Path,
    provider: str,
    *,
    ledger: AccountCooldownLedger | None = None,
    quota_hints: dict[str, Any] | None = None,
    now: float | None = None,
    statuses: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """账号池选号（S3 注入层）：候选 = 该 provider 未冷却未过期账号 → 余量
    降序（quota_hints[account_id]，无数据排后——同为无数据按 account_id
    字典序稳定）→ 返回完整凭据内部面 {account_id, provider, access_token}。

    无候选（无账号/全冷却/全过期/provider 不符）→ None：调用方回退既有
    静态 api_key 语义（不制造新错误码）。access_token 只进注入点，禁出
    管理 GET（R-O4-2）。quota_hints 由 S4 余量视图供给（quota_hint 数据面）。
    """
    led = ledger if ledger is not None else _DEFAULT_LEDGER
    now = time.time() if now is None else now
    if statuses is None:
        statuses = oauth_mod.list_account_statuses(root)
    hints = quota_hints or {}

    def sort_key(s: dict[str, Any]) -> tuple:
        aid = s.get("account_id") or ""
        hint = hints.get(aid)
        if isinstance(hint, (int, float)) and not isinstance(hint, bool):
            return (0, -float(hint), aid)  # 余量已知排前，降序
        return (1, 0.0, aid)  # 无数据排后，字典序稳定

    candidates = [s for s in statuses
                  if s.get("provider") == provider and not s.get("expired")
                  and not led.cooled(s.get("account_id") or "", now=now)]
    for s in sorted(candidates, key=sort_key):
        rec = oauth_mod.load_account(root, s["account_id"])
        if rec is None:
            continue
        return {"account_id": s["account_id"], "provider": provider,
                "access_token": rec["access_token"]}
    return None


# ---------------------------------------------------------------------------
# 块10 O4 S4：第一层余量探针——cloud_presets.json 可选 `quota_probe` 声明
# （请求路径 + 点号字段路径映射 total/used/remaining/currency + 可选 headers）
# + Codex OAuth 账号原生 5h/周窗口查询 + 60s TTL 缓存。
# R-O4-3（D6 原文钉死）：探针纯数据零 eval——字段路径文法 [A-Za-z0-9_.]
# 白名单校验（dunder 形 `__` 显式拒绝、括号/引号拒之门外），取值器纯字典
# 逐段下钻（list 索引数字段支持），无 getattr/无动态执行。
# 探针失败 → 该源无数据（None / 字段级 None），不误报 0。

_FIELD_PATH_RE = re.compile(r"^[A-Za-z0-9_.]+$")
_QUOTA_FIELDS = ("total", "used", "remaining", "currency")
_HEADER_NAME_RE = re.compile(r"^[A-Za-z0-9-]+$")
_PROBE_PATH_RE = re.compile(r"^/[A-Za-z0-9/._~%-]*$")


def parse_field_path(path: Any) -> str:
    """点号字段路径文法校验（R-O4-3）：[A-Za-z0-9_.] 全串白名单 + `__`
    （dunder 形）显式拒绝 + 空段（首尾点/连续点）拒绝。合法原样返回。"""
    if (not isinstance(path, str) or not path
            or not _FIELD_PATH_RE.fullmatch(path)
            or "__" in path
            or path.startswith(".") or path.endswith(".")
            or ".." in path):
        raise ValueError(f"quota_probe 字段路径非法（[A-Za-z0-9_.] 且禁 dunder/空段）：{path!r}")
    return path


def resolve_dotted(obj: Any, path: str) -> Any:
    """点号路径取值：纯 dict 逐段下钻 + list 数字索引；段缺失 → KeyError。
    零 getattr——中间段非 dict/list（对象属性面）一律 KeyError（零 eval）。"""
    cur = obj
    for seg in str(path).split("."):
        if isinstance(cur, dict):
            if seg not in cur:
                raise KeyError(path)
            cur = cur[seg]
        elif isinstance(cur, list) and seg.isascii() and seg.isdigit():
            idx = int(seg)
            if idx >= len(cur):
                raise KeyError(path)
            cur = cur[idx]
        else:
            raise KeyError(path)
    return cur


def parse_quota_probe(spec: Any) -> dict[str, Any]:
    """quota_probe 声明校验与归一：{path, fields{total/used/remaining/currency},
    headers?}。声明非法 → ValueError（视图面按无数据处理，不炸）。"""
    if not isinstance(spec, dict):
        raise ValueError("quota_probe 须为对象")
    path = spec.get("path")
    if (not isinstance(path, str) or not _PROBE_PATH_RE.fullmatch(path)):
        raise ValueError(f"quota_probe.path 非法（须以 / 开头）：{path!r}")
    fields_raw = spec.get("fields")
    if not isinstance(fields_raw, dict) or not fields_raw:
        raise ValueError("quota_probe.fields 须为非空对象")
    fields: dict[str, str] = {}
    for key, val in fields_raw.items():
        if key not in _QUOTA_FIELDS:
            raise ValueError(f"quota_probe 字段键非法：{key!r}")
        fields[key] = parse_field_path(val)
    headers_raw = spec.get("headers")
    headers: dict[str, str] = {}
    if headers_raw is not None:
        if not isinstance(headers_raw, dict):
            raise ValueError("quota_probe.headers 须为对象")
        for name, val in headers_raw.items():
            if not isinstance(name, str) or not _HEADER_NAME_RE.fullmatch(name) \
                    or not isinstance(val, str):
                raise ValueError(f"quota_probe 头名/头值非法：{name!r}")
            headers[name] = val
    return {"path": path, "fields": fields, "headers": headers}


def _http_get_json(url: str, headers: dict[str, str], *,
                   timeout: float = 10.0) -> tuple[int, Any]:
    """GET → (status, json_body)；传输失败 → OAuthTransportError（脱敏）；
    非 JSON 体 → body=None（调用方按源失败处理——200 + 非 JSON = 该源不
    说预期协议，无数据而非全 None 映射）。trust_env=False（proxy.py 同则：
    不读代理环境，无隐式出口改道）。"""
    import httpx
    try:
        with httpx.Client(trust_env=False, follow_redirects=False) as client:
            resp = client.get(url, headers=headers, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 — 分类收口
        raise oauth_mod.OAuthTransportError(
            f"探针端点传输失败（{type(exc).__name__}）") from exc
    try:
        body = resp.json()
        if not isinstance(body, dict):
            body = None
    except Exception:  # noqa: BLE001 — 非 JSON 体
        body = None
    return int(resp.status_code), body


def probe_provider_quota(spec: dict[str, Any], base_url: str,
                         credential: str, *, get_json=None,
                         timeout: float = 10.0) -> dict[str, Any] | None:
    """第一层探针执行：GET base+path（Bearer 凭据 + 声明 headers），按点号
    字段路径映射 total/used/remaining/currency。

    数值字段非数值（含 bool）→ 字段级 None；currency 非字符串 → None。
    源级失败（传输/非 200/非 JSON）→ None（该源无数据，不误报 0）。
    出站守卫（S6b-1）：与 cloud.probe 管理面探针同口径——目标指云元数据
    地址直接拒绝（零出站尝试）。"""
    reject = cloud_mod.probe_target_reject_reason(str(base_url or ""))
    if reject is not None:
        return None
    get = get_json or _http_get_json
    url = str(base_url or "").rstrip("/") + spec["path"]
    headers = {"Accept": "application/json"}
    if credential:
        headers["Authorization"] = f"Bearer {credential}"
    headers.update(spec.get("headers") or {})
    try:
        status, body = get(url, headers, timeout=timeout)
    except Exception:  # noqa: BLE001 — 探针失败 = 无数据
        return None
    if status != 200 or not isinstance(body, dict):
        return None
    out: dict[str, Any] = {}
    for field, fpath in spec["fields"].items():
        try:
            val = resolve_dotted(body, fpath)
        except KeyError:
            val = None
        if field == "currency":
            out[field] = val if isinstance(val, str) else None
        else:
            ok = (isinstance(val, (int, float)) and not isinstance(val, bool)
                  and math.isfinite(val))
            out[field] = val if ok else None
    return out


def fetch_codex_window(root: Path, account_id: str, *,
                       endpoints: dict[str, str] | None = None,
                       get_json=None, post_form=None,
                       skew_s: int = 120) -> dict[str, Any] | None:
    """Codex OAuth 账号原生 5h/周配额窗口查询（S4）。

    先经 S1 单飞刷新取有效 access_token（距过期 < skew 刷新，F-O4-1 语义
    随 refresh_if_needed），GET oauth.py 端点常量 quota_window。任何失败
    （刷新/传输/非 200）→ None（该账号无数据，不误报 0）；凭据/错误文本
    绝不出返回面（R-O4-2）。"""
    get = get_json or _http_get_json
    try:
        rec = oauth_mod.refresh_if_needed(
            root, account_id, skew_s=skew_s,
            refresher=oauth_mod.codex_refresh_refresher(
                endpoints=endpoints, post_form=post_form))
        ep = oauth_mod.endpoints_with(endpoints)
        status, body = get(ep["quota_window"],
                           {"Authorization":
                            f"Bearer {rec['access_token']}"},
                           timeout=10.0)
    except Exception:  # noqa: BLE001 — 窗口失败 = 无数据（含账号不存在）
        return None
    if status != 200:
        return None
    return body


_MISSING = object()


class QuotaCache:
    """60s TTL 缓存（server._gpu_capability 同族——观测热路径不逐请求付
    网络往返）。clock 可注入（测试）；get(key, default) 以 sentinel 区分
    「未命中」与「缓存值本身为 None（探针失败的无数据形态）」。"""

    def __init__(self, ttl_s: float = 60.0,
                 clock: "Callable[[], float] | None" = None):
        self.ttl_s = float(ttl_s)
        self._clock = clock or time.time
        self._data: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def get(self, key: str, default: Any = None) -> Any:
        now = self._clock()
        with self._lock:
            ent = self._data.get(key)
        if ent is None or now >= ent[0]:
            return default
        return ent[1]

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._data[key] = (self._clock() + self.ttl_s, value)

    def invalidate(self) -> None:
        with self._lock:
            self._data.clear()


def _window_hint(window: Any) -> float | None:
    """窗口 → 选号余量 hint（0..100）：five_hour.remaining_percent 优先，
    否则 100 - used_percent；形态非法 → None。"""
    if not isinstance(window, dict):
        return None
    w5 = window.get("five_hour")
    if not isinstance(w5, dict):
        return None

    def _num(v: Any) -> float | None:
        if isinstance(v, (int, float)) and not isinstance(v, bool) \
                and math.isfinite(v):
            return float(v)
        return None

    rem = _num(w5.get("remaining_percent"))
    if rem is not None:
        return max(0.0, min(100.0, rem))
    used = _num(w5.get("used_percent"))
    if used is not None:
        return max(0.0, min(100.0, 100.0 - used))
    return None


class QuotaStore:
    """余量视图聚合（S4/S5）：第一层 preset 探针 + Codex 原生窗口 + 第二层
    响应头捕获数据并位（headers 内置 QuotaHeaderStore，S5）。
    providers 段 60s TTL 缓存（force=True 绕过——POST /admin/quota/refresh）；
    captures 段实时并位不缓存（捕获晚于视图构建）。构建含探针网络往返——
    只由 /admin/quota 读取/refresh 触发，转发热路径绝不同步构建（hints 只读
    缓存）。探针/窗口/头捕获任何一源失败 → 该源无数据，不误报 0、不炸视图。"""

    def __init__(self, root: Path, *, ttl_s: float = 60.0,
                 clock: "Callable[[], float] | None" = None,
                 ledger: AccountCooldownLedger | None = None,
                 endpoints: dict[str, str] | None = None,
                 egress_env=None,
                 egress_registry=None,
                 cli_proxy_mode: str | None = None):
        self.root = Path(root)
        self.ttl_s = float(ttl_s)
        self._clock = clock or time.time
        self.ledger = ledger if ledger is not None else AccountCooldownLedger()
        self._endpoints = endpoints  # None = oauth 端点常量（测试注入 fake）
        self._egress_env = egress_env
        self._egress_registry = egress_registry
        self._cli_proxy_mode = cli_proxy_mode
        self.headers = QuotaHeaderStore()  # S5 头捕获账（server 同锁视图）
        self._cache = QuotaCache(ttl_s=self.ttl_s, clock=self._clock)
        self._view_lock = threading.Lock()

    def view(self, *, force: bool = False) -> dict[str, Any]:
        with self._view_lock:
            cached = self._cache.get("view", _MISSING) if not force else _MISSING
            if cached is _MISSING:
                cached = self._build()
                self._cache.set("view", cached)
            out = dict(cached)
            # S5：头捕获实时并位（不随视图 TTL 缓存——捕获发生在视图构建
            # 之后，缓存快照必须让位于最新入账）
            out["captures"] = self.headers.view()
            return out

    def capture_headers(self, header_getter: "Callable[[str], Any]",
                        provider: str, key: str) -> dict[str, float]:
        """S5 挂点（转发主路径调用）：第二层头捕获一次轻量提取。任何故障
        不上抛（捕获失败不影响转发）。"""
        try:
            return self.headers.capture(provider, key, header_getter)
        except Exception:  # noqa: BLE001 — 捕获失败不影响转发
            return {}

    def hints(self, provider: str) -> dict[str, float]:
        """选号器 quota_hint 供给（S3 quota_hints 数据面）：该 provider 的
        OAuth 账号窗口余量（0..100）。

        热路径纪律：只读最近一次已缓存的视图，**不在选号路径同步构建**
        （构建含探针网络往返——转发热路径不付）。视图由 /admin/quota 读取
        或 /admin/quota/refresh 触发构建；无缓存 → 空 dict（选号器按无数据
        语义回退 account_id 序）。任何故障同样空 dict。"""
        try:
            cached = self._cache.get("view", _MISSING)
        except Exception:  # noqa: BLE001 — hints 故障不影响选号
            return {}
        if cached is _MISSING:
            return {}
        out: dict[str, float] = {}
        try:
            entry = cached.get("providers", {}).get(provider)
        except Exception:  # noqa: BLE001 — 形态异常按无数据
            return {}
        if not isinstance(entry, dict):
            return out
        for acct in entry.get("accounts") or []:
            hint = _window_hint(acct.get("window"))
            if hint is not None and acct.get("account_id"):
                out[acct["account_id"]] = hint
        return out

    def _make_get_json(self, provider_id: str | None):
        """Phase 6 N3：配额探针与 Codex 窗口经统一出口策略 + EgressClientRegistry 发起。"""
        if self._egress_env is None or self._egress_registry is None:
            return None
        from . import egress_policy, proxy as proxy_mod

        def _get(url: str, headers: dict[str, str], *, timeout: float = 10.0) -> tuple[int, Any]:
            ok_eg, err_eg, dec = egress_policy.n3_guard_decision(
                self.root, self._egress_env,
                target_url=url, provider_id=provider_id,
                purpose="quota", cli_proxy_mode=self._cli_proxy_mode)
            if not ok_eg:
                raise oauth_mod.OAuthTransportError(
                    f"quota 出口策略阻断（{err_eg or 'blocked'}）")
            try:
                status, raw, _ = proxy_mod.request_with_egress(
                    "GET", url, headers=headers, decision=dec,
                    registry=self._egress_registry, timeout=timeout,
                    max_bytes=512 * 1024)
            except Exception as exc:  # noqa: BLE001 — 脱敏收口
                kind = getattr(exc, "error_kind", None) or type(exc).__name__
                raise oauth_mod.OAuthTransportError(
                    f"探针端点传输失败（{kind}）") from exc
            try:
                body = json.loads(raw.decode("utf-8", "replace"))
                if not isinstance(body, dict):
                    body = None
            except Exception:
                body = None
            return int(status), body

        return _get

    def _build(self) -> dict[str, Any]:
        providers_out: dict[str, Any] = {}
        # 1) preset 探针（cloud_presets.json 可选 quota_probe；override 链既有）
        try:
            presets = cloud_mod.load_presets(self.root)
        except Exception:  # noqa: BLE001 — 预设损坏按无探针声明
            presets = {}
        try:
            providers = cloud_mod.read_cloud(self.root).get("providers") or {}
        except Exception:  # noqa: BLE001 — cloud 域损坏按空
            providers = {}
        for name, rec in providers.items():
            if not isinstance(rec, dict):
                continue
            preset_id = rec.get("preset_id")
            preset = presets.get(preset_id) if isinstance(preset_id, str) \
                else None
            spec_raw = preset.get("quota_probe") \
                if isinstance(preset, dict) else None
            probe: dict[str, Any] | None = None
            if isinstance(spec_raw, dict):
                try:
                    spec = parse_quota_probe(spec_raw)
                except ValueError:
                    spec = None  # 声明非法 = 无数据（不炸视图）
                if spec is not None:
                    base = rec.get("openai_base") or ""
                    if base:
                        credential = ""
                        env = rec.get("key_env_var") or ""
                        if env:
                            credential = (cloud_mod.secrets_get(self.root, env)
                                          or os.environ.get(env) or "")
                        probe = probe_provider_quota(
                            spec, base, credential,
                            get_json=self._make_get_json(name))
            providers_out[name] = {"preset_id": preset_id, "probe": probe,
                                   "accounts": []}
        # 2) OAuth 账号原生窗口（Codex）并入（账号 provider 维度）
        try:
            statuses = oauth_mod.list_account_statuses(self.root)
        except Exception:  # noqa: BLE001 — oauth 域损坏按空
            statuses = []
        for s in statuses:
            provider = s.get("provider") or ""
            entry = providers_out.setdefault(
                provider, {"preset_id": None, "probe": None, "accounts": []})
            window: dict[str, Any] | None = None
            if provider == oauth_mod.CODEX_PROVIDER \
                    and (not s.get("expired") or s.get("has_refresh")):
                post_fn = (
                    oauth_mod.make_egress_post_form(
                        self.root, self._egress_env, self._egress_registry,
                        provider_id=provider,
                        cli_proxy_mode=self._cli_proxy_mode)
                    if (self._egress_env is not None and self._egress_registry is not None)
                    else None
                )
                window = fetch_codex_window(
                    self.root, s.get("account_id"),
                    endpoints=self._endpoints,
                    get_json=self._make_get_json(provider),
                    post_form=post_fn)
                if s.get("expired"):
                    fresh = oauth_mod.account_status(
                        self.root, s.get("account_id") or "")
                    if fresh is not None:
                        s = fresh  # 复活/失败后的最新掩码态，不回显旧快照
            entry["accounts"].append({
                "account_id": s.get("account_id"),
                "expired": bool(s.get("expired")),
                "window": window,
            })
        return {
            "generated_at": _now_iso(),
            "window_ttl_s": self.ttl_s,
            "providers": providers_out,
        }


def _now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()) + "Z"


# ---------------------------------------------------------------------------
# 块10 O4 S5：第二层余量头捕获（proxy UpstreamResponse header 同面挂点）。
# F-O4-3 头名清单（钉死入账，两族映射同一规范字段；同字段 anthropic 族优先）：
#   anthropic-ratelimit-requests-{limit,remaining,reset}
#   anthropic-ratelimit-tokens-{limit,remaining,reset}
#   x-ratelimit-limit-requests / x-ratelimit-remaining-requests /
#   x-ratelimit-reset-requests / x-ratelimit-limit-tokens /
#   x-ratelimit-remaining-tokens / x-ratelimit-reset-tokens
# 纪律：非数值头值丢弃不崩；原始头值不落日志/不存状态（R-O4-5）；
# retry-after 仅作冷却输入，不入余量展示；热路径纪律——capture 只做白名单
# 头名的纯字典查询（header_getter），无网络无重 IO。

_RATE_LIMIT_HEADER_FIELDS: tuple[tuple[str, str], ...] = (
    ("anthropic-ratelimit-requests-limit", "requests_limit"),
    ("anthropic-ratelimit-requests-remaining", "requests_remaining"),
    ("anthropic-ratelimit-requests-reset", "requests_reset"),
    ("anthropic-ratelimit-tokens-limit", "tokens_limit"),
    ("anthropic-ratelimit-tokens-remaining", "tokens_remaining"),
    ("anthropic-ratelimit-tokens-reset", "tokens_reset"),
    ("x-ratelimit-limit-requests", "requests_limit"),
    ("x-ratelimit-remaining-requests", "requests_remaining"),
    ("x-ratelimit-reset-requests", "requests_reset"),
    ("x-ratelimit-limit-tokens", "tokens_limit"),
    ("x-ratelimit-remaining-tokens", "tokens_remaining"),
    ("x-ratelimit-reset-tokens", "tokens_reset"),
)


def _header_numeric(value: Any) -> float | None:
    """头值数值化：int/float 形字符串（含小数）→ float；其余（RFC3339 时刻、
    文本、inf/nan）→ None（丢弃不崩）。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        val = float(text)
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


class QuotaHeaderStore:
    """上游响应头捕获账（内存 TTL、线程安全；键 (provider, key)——key =
    account_id（OAuth 账号注入）或 endpoint（静态凭据））。同键再捕获覆盖
    为最新；TTL 过期出视图。捕获零日志——状态只存数值（R-O4-5）。"""

    def __init__(self, *, ttl_s: float = 300.0,
                 clock: "Callable[[], float] | None" = None):
        self._ttl = float(ttl_s)
        self._clock = clock or time.time
        self._data: dict[tuple[str, str], tuple[float, float, dict[str, float]]] = {}
        self._lock = threading.Lock()

    def capture(self, provider: str, key: str,
                header_getter: "Callable[[str], Any]", *,
                now: float | None = None) -> dict[str, float]:
        """轻量提取（转发主路径每次调用一次）：只按白名单头名查询
        header_getter；同字段先到先得（表序 = anthropic 族优先）。"""
        now = self._clock() if now is None else now
        fields: dict[str, float] = {}
        for name, field in _RATE_LIMIT_HEADER_FIELDS:
            if field in fields:
                continue
            try:
                raw = header_getter(name)
            except Exception:  # noqa: BLE001 — 头读取失败按缺头
                raw = None
            val = _header_numeric(raw)
            if val is not None:
                fields[field] = val
        if fields:
            with self._lock:
                self._data[(provider, key)] = (now + self._ttl, now, fields)
        return fields

    def view(self, *, now: float | None = None) -> list[dict[str, Any]]:
        now = self._clock() if now is None else now
        with self._lock:
            entries = [(k, v) for k, v in self._data.items() if v[0] > now]
        out: list[dict[str, Any]] = []
        for (provider, key), (_until, at, fields) in sorted(entries):
            out.append({
                "provider": provider,
                "key": key,
                "fields": dict(fields),
                "captured_at": time.strftime(
                    "%Y-%m-%dT%H:%M:%S", time.gmtime(at)) + "Z",
            })
        return out

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
