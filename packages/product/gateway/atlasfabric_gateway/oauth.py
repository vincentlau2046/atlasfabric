# 块10 O4 S1：OAuth 账号存储域（ledger docs/sdd/2026-12-11-block10-o4-oauth-quota/
# progress.md S1）。`secrets/oauth/<account_id>.json`（文件 0600、目录 0700）——
# cloud.py secrets 域（cloud_secrets.env 0600 + `_secrets_lock`）同族纪律：
# 进程内锁内原子落盘（临时件 + os.replace，写前 fsync 文件、写后 fsync 目录——
# 后者参照 upgrade.py:47 `_fsync_path` 先例，本地轻实现避免拉入
# upgrade→requestlog 依赖链）。
#
# 读面纪律（R-O4-2 脱敏红线）：管理读出只给掩码面 {account_id, provider,
# expired, expires_at, has_refresh}，绝不含 token 明文；完整凭据只经
# load_account 内部函数（S2 刷新 / S3 选号器接入）。异常面：刷新失败包装
# OAuthRefreshError，message 仅含 account_id 与异常类型名——上游错误文本
# （refresher 抛错）可能回显凭据，不透传 str(原异常)。
#
# 单飞刷新（R-O4-6）：进程内锁 + 距过期 < skew_s（默认 120s）阈值 + 锁内
# 二次检查（双检锁）——并发刷新永不发生（refresh_token 轮转竞态防护）。
# 刷新调用点由 refresher hook 注入（S2 落真实现）；失败语义分两型（F-O4-1）：
# 传输型失败（OAuthTransportError，响应未达/非终态——refresh_token 是否已被
# 服务端轮转未知）→ 凭据原样保留、不落 expired（旧 access 可能仍有效，账号
# 待下次重试）；其余失败（端点终态拒绝/返回形态非法）→ 账号文件原子落
# expired:true 标记（原凭据保留），后续读取见 expired，成功刷新清除标记。
#
# N-O4-3 备份面（实锚 upgrade.py → R-O4-7 裁决，S6 落）：MANAGED_STORES
# 静态清单不含 secrets 域；backup_data_root 对 <root>/secrets/ 整树 rglob
# 动态入代时**排除 secrets/oauth/ 子树**（两案权衡择「不入」——回退丢号可
# 重授权、代价低、备份文件不携带活 refresh_token 不扩大静态密面；代价 =
# restore 后需重新 device 授权）。restore 按 secrets/ 前缀 manifest 对账时
# oauth 账号作混代残留移除、空 oauth 目录收敛不出现。
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable

from .config import ConfigError, _read_json

# ---------------------------------------------------------------------------
# 块10 O4 S2：Codex OAuth 外部端点常量（集中模块顶部——ledger S2）。
# 合成占位域名（.invalid 为保留 TLD，不会真实解析/出网）；真实值实现期以
# 官方公开文档核对后替换。单测经 start_device_flow/codex_refresh_refresher/
# revoke_account 的 endpoints 参数整组注入 FakeOAuthServer（fixture 化隔离，
# A09：真实授权流不进 CI、不进公开仓）。
CODEX_PROVIDER = "codex"  # 首期仅 Codex（ledger 非目标：非 Codex OAuth provider）
CODEX_CLIENT_ID = "atlasfabric-gateway"  # 公开客户端标识（实现期以官方公开文档核对）
CODEX_DEFAULT_SCOPE = "codex"
CODEX_OAUTH_ENDPOINTS: dict[str, str] = {
    "authorize": "https://auth.synthetic-codex.invalid/authorize",
    "device_code": "https://auth.synthetic-codex.invalid/oauth/device/code",
    "token": "https://auth.synthetic-codex.invalid/oauth/token",
    # 刷新复用 token 端点（grant_type=refresh_token 区分）；键分立便于
    # 测试按需分端点替换
    "refresh": "https://auth.synthetic-codex.invalid/oauth/token",
    "revoke": "https://auth.synthetic-codex.invalid/oauth/revoke",
    # S4 原生 5h/周配额窗口查询端点
    "quota_window": "https://api.synthetic-codex.invalid/api/codex/quota_window",
}

# RFC 7636 PKCE：code_verifier 文法（43..128 位 unreserved + -._~）
_PKCE_CHARS = ("ABCDEFGHIJKLMNOPQRSTUVWXYZ"
               "abcdefghijklmnopqrstuvwxyz0123456789-._~")
_DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"

# Device 授权流进程内态（S2）：管理面发起 → 用户在 verification_uri 确认 →
# 管理面轮询完成。流态只存内存（重启即失——用户重新发起即可，无可恢复价值）；
# 上限 32 个流防无界增长（admin 触发面）。
_FLOWS: dict[str, dict[str, Any]] = {}
_FLOWS_LOCK = threading.Lock()
_FLOWS_MAX = 32
_FLOW_ID_RE = re.compile(r"^[A-Za-z0-9-]{1,64}$")

# 流掩码读面（R-O4-2 同则）：user_code/verification_uri 本就是给用户看的，
# 非凭据；device_code 与 code_verifier 绝不出面。
_FLOW_MASK_KEYS = ("flow_id", "provider", "account_id", "user_code",
                   "verification_uri", "interval_s", "expires_at", "status")

# account_id 文法：1–64 位 [A-Za-z0-9_-]。单安全段、无点无斜杠——防路径穿越
#（../ 与 .. 均被字符集拒绝）；点号排除同时保证 <account_id>.json 文件名与
# stem 往返无歧义（杂散 `x.json.json` 不会冒充账号）。
_ACCOUNT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# 进程内串行化（cloud.py _secrets_lock 同族）：存储写 + 刷新单飞临界区共用
# 一把锁。load_account 刻意不取锁（os.replace 原子性保证读者只见完整旧/新
# 文件），故锁内可安全复用。刷新持锁跨 refresher 调用（S2 起 HTTP 往返）——
# 登录写会短暂排队，骨架期可接受；每账号细分锁留待 S2 实测需要时再收。
_oauth_lock = threading.Lock()


class OAuthError(Exception):
    """oauth 存储域调用方契约错误（账号不存在 / refresher 缺位）。"""


class OAuthTransportError(OAuthError):
    """传输型失败（连接失败/中断/超时，或 5xx/429 非终态响应）。

    F-O4-1：刷新路径此形态**不落 expired**——响应未达（或非终态）时
    refresh_token 是否已被服务端轮转未知，旧凭据可能仍有效；账号原样保留
    待下次重试。message 已脱敏（不含端点原文/凭据）。"""


class OAuthRejectedError(OAuthError):
    """端点终态拒绝（invalid_grant/invalid_client 等 4xx OAuth error）——
    刷新路径此形态落 expired（S1 语义：账号确定不可用）。message 已脱敏。"""


class OAuthRefreshError(OAuthError):
    """刷新失败（refresher 抛错或返回形态非法）。

    message 已脱敏（R-O4-2）：仅含 account_id 与异常类型名，不透传原异常
    文本。__cause__ 仍链原异常供进程内诊断——对外日志面取 str(exc) 即安全；
    S2 真 refresher 自身还须按出站错误脱敏集净化（对齐 server.py 桥接错误
    脱敏先例）。"""


def oauth_dir(root: Path) -> Path:
    return Path(root) / "secrets" / "oauth"


def validate_account_id(account_id: str) -> str:
    """account_id 文法校验（防路径穿越）；非法即 ValueError（含 ../ 形态）。"""
    if not isinstance(account_id, str) or not _ACCOUNT_ID_RE.fullmatch(account_id):
        raise ValueError(
            f"oauth account_id 非法（须 [A-Za-z0-9_-]{{1,64}}）：{account_id!r}")
    return account_id


def account_path(root: Path, account_id: str) -> Path:
    # 先校验后拼路径：穿越形态在落 fs 前拒绝
    return oauth_dir(root) / f"{validate_account_id(account_id)}.json"


def _fsync_dir(path: Path) -> None:
    # 参照 upgrade.py:47 _fsync_path（O_DIRECTORY）；oauth 域本地轻实现
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    fd = os.open(path, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _ensure_secrets_dirs(root: Path) -> None:
    """secrets 凭据域两级目录 0700（已存在不收紧——config._ensure_layout 同则）。

    显式逐级 mkdir：Path.mkdir(parents=True) 的中间级不带 mode（CPython 递归
    实现只对末级传 mode），umask 宽松（如 002）时中间级会落 0775，违反凭据域
    纪律。0700 自身不含 group/other 位，mkdir mode 不受 umask 侵蚀。"""
    (Path(root) / "secrets").mkdir(mode=0o700, exist_ok=True)
    oauth_dir(root).mkdir(mode=0o700, exist_ok=True)


def _write_account(root: Path, account_id: str, record: dict[str, Any]) -> None:
    _ensure_secrets_dirs(root)
    _write_record(account_path(root, account_id), record)


def _write_record(path: Path, record: dict[str, Any]) -> None:
    """原子落盘（调用方持 _oauth_lock）：临时件 + os.replace；写前 fsync 文件
    （cloud.py secrets 同纪律）、写后 fsync 目录（rename 持久化）。"""
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name,
                                    suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(record, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
        _fsync_dir(path.parent)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def save_account(root: Path, account_id: str, *, provider: str,
                 access_token: str, refresh_token: str = "",
                 expires_at: int = 0, scope: str = "",
                 labels: dict[str, Any] | None = None) -> None:
    """写入/覆盖账号凭据文件（S2 登录流落档入口；内部全量明文面）。

    expires_at 为 epoch 秒；created_at 由本域生成（覆盖写 = 全新落档语义，
    不保留旧值——刷新路径走 refresh_if_needed 的合并写，created_at 随旧记录
    保留）。"""
    validate_account_id(account_id)
    if not isinstance(provider, str) or not provider:
        raise ValueError("oauth provider 须为非空字符串")
    if not isinstance(access_token, str) or not access_token:
        raise ValueError("oauth access_token 须为非空字符串")
    if not isinstance(refresh_token, str):
        raise ValueError("oauth refresh_token 须为字符串（可为空串）")
    if not isinstance(expires_at, (int, float)) or isinstance(expires_at, bool):
        raise ValueError("oauth expires_at 须为 epoch 秒数")
    if not isinstance(scope, str):
        raise ValueError("oauth scope 须为字符串")
    if labels is not None and not isinstance(labels, dict):
        raise ValueError("oauth labels 须为对象或缺省")
    record: dict[str, Any] = {
        "account_id": account_id,
        "provider": provider,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "expires_at": int(expires_at),
        "scope": scope,
        "created_at": int(time.time()),
    }
    if labels is not None:
        record["labels"] = labels
    with _oauth_lock:
        _write_account(root, account_id, record)


def load_account(root: Path, account_id: str) -> dict[str, Any] | None:
    """完整凭据读取——内部面（S2 刷新 / S3 选号器），禁出管理 GET（R-O4-2）。"""
    path = account_path(root, account_id)
    if not path.exists():
        return None
    data = _read_json(path)  # 损坏 → ConfigError fail-closed（config 域同则）
    if not isinstance(data, dict):
        raise ConfigError(f"oauth 账号文件形态非法（应为对象）：{path.name}")
    return {"account_id": account_id, **data}


def mark_expired(root: Path, account_id: str) -> None:
    """落 expired:true 失败标记（原凭据保留；锁内读改写原子落盘同路径）。"""
    with _oauth_lock:
        record = load_account(root, account_id)
        if record is None:
            raise OAuthError(f"oauth 账号不存在：{account_id}")
        record["expired"] = True
        _write_account(root, account_id, record)


def _status_of(account_id: str, record: dict[str, Any], now: float) -> dict[str, Any]:
    expires_at = record.get("expires_at")
    exp = (expires_at if isinstance(expires_at, (int, float))
           and not isinstance(expires_at, bool) else None)
    # expired = 失败标记 ∨ 已过过期时刻 ∨ 过期时刻缺失/非法（保守视作不可用，
    # 与 _needs_refresh 对缺失 expires_at 的保守取向一致）
    expired = bool(record.get("expired")) or exp is None or now >= exp
    return {
        "account_id": account_id,
        "provider": record.get("provider"),
        "expired": expired,
        "expires_at": int(exp) if exp is not None else None,
        "has_refresh": bool(record.get("refresh_token")),
    }


def account_status(root: Path, account_id: str) -> dict[str, Any] | None:
    """掩码单号读面（管理 GET 用）——绝不含 token 明文（R-O4-2）。"""
    record = load_account(root, account_id)
    if record is None:
        return None
    return _status_of(account_id, record, time.time())


def list_account_statuses(root: Path) -> list[dict[str, Any]]:
    """掩码清单读面（管理 GET 用）；stem 不合 account_id 文法的杂散文件跳过。"""
    d = oauth_dir(root)
    if not d.is_dir():
        return []
    now = time.time()
    out: list[dict[str, Any]] = []
    for p in sorted(d.glob("*.json")):
        if not _ACCOUNT_ID_RE.fullmatch(p.stem):
            continue
        record = load_account(root, p.stem)
        if record is None:
            continue
        out.append(_status_of(p.stem, record, now))
    return out


def _needs_refresh(record: dict[str, Any], skew_s: float, now: float) -> bool:
    expires_at = record.get("expires_at")
    if (not isinstance(expires_at, (int, float))
            or isinstance(expires_at, bool)):
        return True  # 无有效过期时刻 → 保守视为需刷新
    return now >= float(expires_at) - skew_s


def refresh_if_needed(
    root: Path,
    account_id: str,
    *,
    skew_s: int = 120,
    refresher: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """距过期 < skew_s 秒则单飞刷新（R-O4-6 双检锁），返回刷新后完整凭据。

    refresher(record) -> dict：注入 hook（S2 落 Codex 真实现
    codex_refresh_refresher），入参为当前完整记录，返回须含 access_token 与
    expires_at 的更新字段（其余字段增量合并、expired 标记清除）。
    失败语义（F-O4-1 写先于用两型分立）：
    - refresher 抛 OAuthTransportError（传输型：响应未达/非终态，refresh_token
      轮转状态未知）→ 凭据原样保留、不落 expired，包装 OAuthTransportError
      上抛（message 已脱敏）；
    - 其余失败（端点终态拒绝或返回非法）：账号原子落 expired:true 后抛
      OAuthRefreshError（message 已脱敏）。"""
    record = load_account(root, account_id)
    if record is None:
        raise OAuthError(f"oauth 账号不存在：{account_id}")
    if not _needs_refresh(record, skew_s, time.time()):
        return record  # 快路径：未到期不调（无锁）
    if refresher is None:
        raise OAuthError(
            f"oauth 账号 {account_id} 需刷新但 refresher 未注入（S2 接管真实现）")
    with _oauth_lock:
        record = load_account(root, account_id)  # 锁内二次检查：他人可能已刷新
        if record is None:
            raise OAuthError(f"oauth 账号不存在：{account_id}")
        if not _needs_refresh(record, skew_s, time.time()):
            return record
        try:
            updated = refresher(record)
            if (not isinstance(updated, dict)
                    or not isinstance(updated.get("access_token"), str)
                    or not updated.get("access_token")
                    or not isinstance(updated.get("expires_at"), (int, float))
                    or isinstance(updated.get("expires_at"), bool)):
                raise ValueError(
                    "refresher 返回形态非法（须含 access_token 与 expires_at）")
        except OAuthTransportError as exc:
            # F-O4-1：响应未达/非终态——refresh_token 轮转状态未知，旧凭据
            # 可能仍有效；不落 expired，凭据原样保留待下次重试。
            raise OAuthTransportError(
                f"oauth 账号 {account_id} 刷新传输失败（{type(exc).__name__}），"
                "凭据保留待重试") from exc
        except Exception as exc:
            record["expired"] = True
            _write_account(root, account_id, record)
            raise OAuthRefreshError(
                f"oauth 账号 {account_id} 刷新失败（{type(exc).__name__}），"
                "已标记 expired") from exc
        merged = {**record, **updated}
        merged.pop("expired", None)  # 成功刷新清除失败标记
        merged["account_id"] = account_id
        _write_account(root, account_id, merged)
        return merged


# ---------------------------------------------------------------------------
# 块10 O4 S2：Codex OAuth 流（PKCE + Device 授权 + 刷新 + 注销撤销）。
# HTTP 形态统一走 _post_form（vendored httpx，零新依赖——A01）；端点经
# endpoints 参数注入（缺省 CODEX_OAUTH_ENDPOINTS 常量），单测 FakeOAuthServer
# fixture 化隔离（A09）。脱敏纪律（R-O4-2）：异常面只含类型名与固定文案，
# 不透传响应体/URL/凭据——OAuth 端点错误体可能回显提交值。

# S7 e2e/自托管注入点（ledger S7；A09 fixture 化在安装包形态的对应物）：
# 端点组环境变量——JSON 对象（端点键 → URL 字符串）。设置时逐键覆盖常量缺省
#（键须为 CODEX_OAUTH_ENDPOINTS 既有关、值须为非空字符串）；不设 = 常量原样
#（生产零影响）。非法配置 fail-closed（OAuthError——login 面出 502
# oauth_upstream_error、窗口查询按无数据，绝不静默回退真端点外连）。
# 合并单点 = endpoints_with：start_device_flow（流内 endpoints 随发起捕获）、
# codex_refresh_refresher、revoke_account、fetch_codex_window 全经此函数，
# 注入一处生效；显式参数注入仍优先于环境变量（单测 fixture 面不变）。
OAUTH_ENDPOINTS_ENV = "ATLASFABRIC_OAUTH_ENDPOINTS"

# S6c-1：凭据端点受信 provider 源白名单（官方公开域常量）。当前条目 = 合成
# 占位域（.invalid 保留 TLD，与 CODEX_OAUTH_ENDPOINTS 缺省表一致）——真实
# Codex 官方域实现期以官方公开文档核对后替换。环回 HTTP（127.0.0.1/
# localhost/::1）仅放行为 fixture 隔离形态（OAUTH_ENDPOINTS_ENV 注入面 /
# 单测参数注入面）。
_TRUSTED_OAUTH_HOSTS = frozenset({
    "auth.synthetic-codex.invalid",
    "api.synthetic-codex.invalid",
})
_LOOPBACK_OAUTH_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

# S6c-2：端点配置错误固定文案（不回显 key/value/注入配置文本——错误面
# 不得成为注入配置的回显信道）。
_ENDPOINT_CONFIG_ERROR = "oauth 端点配置非法（检查端点注入来源）"


def _endpoint_source_reject_reason(url: str) -> bool:
    """凭据端点来源校验（S6c-1）：HTTPS 且属受信 provider 域白名单，或
    字面环回 HTTP（fixture 隔离形态）。True = 拒绝（fail-closed）。"""
    try:
        parsed = urllib.parse.urlsplit(str(url))
        host = (parsed.hostname or "").lower()
    except ValueError:
        return True
    scheme = (parsed.scheme or "").lower()
    if scheme == "https" and host in _TRUSTED_OAUTH_HOSTS:
        return False
    if scheme == "http" and host in _LOOPBACK_OAUTH_HOSTS:
        return False
    return True


def _env_endpoint_override() -> dict[str, str] | None:
    raw = os.environ.get(OAUTH_ENDPOINTS_ENV)
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise OAuthError(
            f"{OAUTH_ENDPOINTS_ENV} 非法"
            "（须 JSON 对象：端点键 → URL 字符串）") from exc
    if not isinstance(parsed, dict):
        raise OAuthError(
            f"{OAUTH_ENDPOINTS_ENV} 非法（须 JSON 对象：端点键 → URL 字符串）")
    for key, val in parsed.items():
        if not isinstance(key, str) or key not in CODEX_OAUTH_ENDPOINTS:
            raise OAuthError(_ENDPOINT_CONFIG_ERROR)  # S6c-2：不回显 key
        if not isinstance(val, str) or not val:
            raise OAuthError(_ENDPOINT_CONFIG_ERROR)  # S6c-2：不回显 key
    return parsed


def endpoints_with(override: dict[str, str] | None) -> dict[str, str]:
    """生效端点表合并单点（缺省常量 > 环境变量注入 > 参数注入）。

    S6c-1：每次合并出口对**全表**做来源校验（凭据端点须 HTTPS+受信域，
    或字面环回 HTTP fixture 面）——不合法 fail-closed（OAuthError），请求
    前拒绝、不发凭据。错误固定文案不回显注入配置（S6c-2）。"""
    ep = dict(CODEX_OAUTH_ENDPOINTS)
    env = _env_endpoint_override()
    if env:
        ep.update(env)
    if override:
        unknown = set(override) - set(ep)
        if unknown:
            raise OAuthError(_ENDPOINT_CONFIG_ERROR)
        ep.update(override)
    for url in ep.values():
        if _endpoint_source_reject_reason(url):
            raise OAuthError(_ENDPOINT_CONFIG_ERROR)
    return ep


def _http_post_form(url: str, data: dict[str, str],
                    *, timeout: float = 10.0) -> tuple[int, dict]:
    """POST x-www-form-urlencoded → (status, json_body)。

    传输失败（连接/中断/超时）→ OAuthTransportError（message 只含异常类型
    名——httpx 异常文本可能带 URL/网络细节，不透传）；非 JSON 体 → (status, {})。
    """
    import httpx  # vendored 依赖（proxy.py 同源），零新增
    try:
        # trust_env=False（proxy.py build_upstream_client 同则）：不读代理
        # 环境/netrc，无隐式出口改道——OAuth 端点直连
        with httpx.Client(trust_env=False, follow_redirects=False) as client:
            resp = client.post(url, data=data, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 — 分类收口为 OAuthTransportError
        raise OAuthTransportError(
            f"oauth 端点传输失败（{type(exc).__name__}）") from exc
    try:
        body = resp.json()
        if not isinstance(body, dict):
            body = {}
    except Exception:  # noqa: BLE001 — 非 JSON 体按空体处理（调用方判 status）
        body = {}
    return int(resp.status_code), body


def make_egress_post_form(root: Path, egress_env, egress_registry, *,
                          provider_id: str | None = None,
                          cli_proxy_mode: str | None = None) -> Callable[[str, dict], tuple[int, dict]]:
    """Phase 6 N3：构造经统一出口策略 + EgressClientRegistry 转发的 OAuth post_form。
    回环端点强制直连（零代理），远端按全局/供应商策略走代理或直连，异常脱敏收口。"""
    from . import egress_policy, proxy as proxy_mod

    def _post(url: str, data: dict[str, str], *, timeout: float = 10.0) -> tuple[int, dict]:
        ok_eg, err_eg, dec = egress_policy.n3_guard_decision(
            root, egress_env, target_url=url,
            provider_id=provider_id, purpose="oauth",
            cli_proxy_mode=cli_proxy_mode)
        if not ok_eg:
            raise OAuthTransportError(f"oauth 出口策略阻断（{err_eg or 'blocked'}）")
        try:
            status, raw, _ = proxy_mod.request_with_egress(
                "POST", url, data=data, decision=dec,
                registry=egress_registry, timeout=timeout, max_bytes=256 * 1024)
        except Exception as exc:  # noqa: BLE001 — 脱敏收口
            kind = getattr(exc, "error_kind", None) or type(exc).__name__
            raise OAuthTransportError(f"oauth 端点传输失败（{kind}）") from exc
        try:
            body = json.loads(raw.decode("utf-8", "replace"))
            if not isinstance(body, dict):
                body = {}
        except Exception:
            body = {}
        return int(status), body

    return _post


def generate_code_verifier(length: int = 64) -> str:
    """RFC 7636 code_verifier：43..128 位 [A-Za-z0-9-._~]（secrets 加随机）。"""
    if not isinstance(length, int) or isinstance(length, bool) \
            or not 43 <= length <= 128:
        raise ValueError("code_verifier 长度须 43..128（RFC 7636）")
    return "".join(secrets.choice(_PKCE_CHARS) for _ in range(length))


def code_challenge_s256(verifier: str) -> str:
    """RFC 7636 S256 challenge：BASE64URL(SHA256(ASCII(verifier))) 去 padding。"""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")


def _flow_masked(flow: dict[str, Any]) -> dict[str, Any]:
    return {k: flow[k] for k in _FLOW_MASK_KEYS}


def start_device_flow(
    root: Path,
    *,
    provider: str = CODEX_PROVIDER,
    scope: str = CODEX_DEFAULT_SCOPE,
    client_id: str = CODEX_CLIENT_ID,
    endpoints: dict[str, str] | None = None,
    post_form: Callable[[str, dict], tuple[int, dict]] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """发起 Device 授权流（RFC 8628 + PKCE S256）：向 device_code 端点登记
    challenge，返回掩码流视图（含 user_code/verification_uri 供用户确认）。

    流态入进程内 _FLOWS（device_code/code_verifier 绝不出掩码面，R-O4-2）；
    provider 首期仅 CODEX_PROVIDER（ledger 非目标）。端点拒绝/响应非法 →
    OAuthRejectedError（脱敏 message）。"""
    if provider != CODEX_PROVIDER:
        raise OAuthError(
            f"oauth provider 暂不支持：{provider!r}（首期仅 {CODEX_PROVIDER}）")
    ep = endpoints_with(endpoints)
    post = post_form or _http_post_form
    verifier = generate_code_verifier()
    challenge = code_challenge_s256(verifier)
    status, body = post(ep["device_code"], {
        "client_id": client_id,
        "scope": scope,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    device_code = body.get("device_code")
    if status != 200 or not isinstance(device_code, str) or not device_code:
        raise OAuthRejectedError(f"device 授权端点拒绝（HTTP {status}）")
    user_code = body.get("user_code")
    verification_uri = body.get("verification_uri")
    if not isinstance(user_code, str) or not user_code \
            or not isinstance(verification_uri, str) \
            or not verification_uri.startswith(("http://", "https://")):
        raise OAuthRejectedError("device 授权响应缺 user_code/verification_uri")

    def _num(key: str, default: float) -> float:
        v = body.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
            return float(v)
        return default

    now = time.time() if now is None else now
    flow: dict[str, Any] = {
        "flow_id": "oafl-" + secrets.token_hex(8),
        "provider": provider,
        "account_id": f"{provider}-{secrets.token_hex(4)}",
        "user_code": user_code,
        "verification_uri": verification_uri,
        "device_code": device_code,
        "verifier": verifier,
        "endpoints": ep,
        "client_id": client_id,
        "interval_s": _num("interval", 5.0),
        "expires_at": now + _num("expires_in", 600.0),
        "status": "pending",
        "last_poll": 0.0,
    }
    with _FLOWS_LOCK:
        if len(_FLOWS) >= _FLOWS_MAX:  # 容量上限：先逐最早过期流（admin 触发面）
            for k in sorted(_FLOWS, key=lambda k: _FLOWS[k]["expires_at"])[
                    :len(_FLOWS) - _FLOWS_MAX + 1]:
                _FLOWS.pop(k, None)
        _FLOWS[flow["flow_id"]] = flow
    return _flow_masked(flow)


def poll_device_flow(
    root: Path,
    flow_id: str,
    *,
    endpoints: dict[str, str] | None = None,
    post_form: Callable[[str, dict], tuple[int, dict]] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """轮询登录流至下一态（管理面 GET 每次调用至多打一次 token 端点）：

    - interval 未到 / authorization_pending / slow_down → pending；
    - expired_token / access_denied / 流自身到期 → expired（终态）；
    - 成功 → save_account 落档 + done（终态；重复轮询幂等返回 done）。
    其余 HTTP 形态保守 pending（可重试；流 expires_at 兜底过期）。

    S6b-2：流态读-改-写整体收进 _FLOWS_LOCK（单飞语义对齐 R-O4-6）——
    并发轮询同 flow 只发生一次 token 端点请求；持锁跨 HTTP 往返与
    refresh_if_needed 的单飞锁纪律同型（S1 起既有取舍，admin 面 32 流上限）。"""
    if not isinstance(flow_id, str) or not _FLOW_ID_RE.fullmatch(flow_id):
        raise OAuthError(f"oauth flow_id 非法：{flow_id!r}")
    with _FLOWS_LOCK:
        flow = _FLOWS.get(flow_id)
        if flow is None:
            raise OAuthError(f"oauth 登录流不存在：{flow_id}")
        if flow["status"] == "done":
            return _flow_masked(flow)  # 幂等
        now = time.time() if now is None else now
        if now >= flow["expires_at"]:
            flow["status"] = "expired"
            return _flow_masked(flow)
        if now - flow["last_poll"] < flow["interval_s"]:
            return _flow_masked(flow)  # 轮询间隔未到：不打端点
        flow["last_poll"] = now
        post = post_form or _http_post_form
        ep = flow["endpoints"] if endpoints is None else endpoints_with(endpoints)
        status, body = post(ep["token"], {
            "grant_type": _DEVICE_GRANT,
            "device_code": flow["device_code"],
            "client_id": flow["client_id"],
            "code_verifier": flow["verifier"],
        })
        if status == 200 and isinstance(body.get("access_token"), str) \
                and body["access_token"]:
            expires_in = body.get("expires_in")
            if not isinstance(expires_in, (int, float)) \
                    or isinstance(expires_in, bool) or expires_in <= 0:
                return _flow_masked(flow)  # 形态非法保守 pending（可重试）
            save_account(root, flow["account_id"], provider=flow["provider"],
                         access_token=body["access_token"],
                         refresh_token=body.get("refresh_token")
                         if isinstance(body.get("refresh_token"), str) else "",
                         expires_at=now + float(expires_in),
                         scope=body.get("scope")
                         if isinstance(body.get("scope"), str) else "")
            flow["status"] = "done"
            return _flow_masked(flow)
        err = body.get("error")
        if err in ("authorization_pending", "slow_down"):
            return _flow_masked(flow)
        if err in ("expired_token", "access_denied"):
            flow["status"] = "expired"
        return _flow_masked(flow)


def codex_refresh_refresher(
    *,
    endpoints: dict[str, str] | None = None,
    post_form: Callable[[str, dict], tuple[int, dict]] | None = None,
    client_id: str = CODEX_CLIENT_ID,
) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """S1 refresher hook 的 Codex 真实现（refresh_token grant）。

    失败两型（F-O4-1，与 refresh_if_needed 分立语义配套）：
    - 传输失败/5xx/429 → OAuthTransportError（不落 expired——响应未达或非
      终态，轮转状态未知）；
    - 4xx 终态拒绝 / 无 refresh_token → OAuthRejectedError（落 expired）；
    - 200 形态非法 → ValueError（经 refresh_if_needed 落 expired）。
    本 hook 只解析响应交还存储域——新 refresh/access 由 refresh_if_needed
    原子落盘后才返回调用方启用（写先于用，先用后写不可能发生）。"""
    ep = endpoints_with(endpoints)
    post = post_form or _http_post_form

    def refresher(record: dict[str, Any]) -> dict[str, Any]:
        refresh_token = record.get("refresh_token")
        if not isinstance(refresh_token, str) or not refresh_token:
            raise OAuthRejectedError("oauth 账号无 refresh_token（不可刷新）")
        status, body = post(ep["refresh"], {
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": client_id,
        })
        if status == 200:
            access = body.get("access_token")
            expires_in = body.get("expires_in")
            if not isinstance(access, str) or not access \
                    or not isinstance(expires_in, (int, float)) \
                    or isinstance(expires_in, bool) or expires_in <= 0:
                raise ValueError("刷新响应形态非法（缺 access_token/expires_in）")
            out: dict[str, Any] = {"access_token": access,
                                   "expires_at": time.time() + float(expires_in)}
            if isinstance(body.get("refresh_token"), str) \
                    and body["refresh_token"]:
                out["refresh_token"] = body["refresh_token"]
            if isinstance(body.get("scope"), str) and body["scope"]:
                out["scope"] = body["scope"]
            return out
        if status == 429 or status >= 500:
            raise OAuthTransportError(f"刷新端点暂不可用（HTTP {status}）")
        raise OAuthRejectedError(f"刷新被拒绝（HTTP {status}）")

    return refresher


def revoke_account(
    root: Path,
    account_id: str,
    *,
    endpoints: dict[str, str] | None = None,
    post_form: Callable[[str, dict], tuple[int, dict]] | None = None,
    client_id: str = CODEX_CLIENT_ID,
) -> dict[str, Any]:
    """注销删档：撤销端点调用尽力而为（传输/HTTP 失败不阻断删档），随后
    原子移除账号文件。返回掩码回执（无 token）。"""
    validate_account_id(account_id)
    ep = endpoints_with(endpoints)
    post = post_form or _http_post_form
    record = load_account(root, account_id)
    if record is None:
        raise OAuthError(f"oauth 账号不存在：{account_id}")
    token = record.get("refresh_token") or record.get("access_token") or ""
    if isinstance(token, str) and token:
        try:
            post(ep["revoke"], {"token": token, "client_id": client_id})
        except OAuthError:
            pass  # 尽力而为：撤销失败不阻断删档（错误文本不透传，R-O4-2）
    with _oauth_lock:
        account_path(root, account_id).unlink(missing_ok=True)
    return {"account_id": account_id,
            "provider": record.get("provider"),
            "status": "deleted"}
