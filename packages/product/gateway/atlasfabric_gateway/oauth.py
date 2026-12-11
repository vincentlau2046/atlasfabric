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
# 刷新调用点由 refresher hook 注入（S2 落真实现）；失败 → 账号文件原子落
# expired:true 标记（原凭据保留），后续读取见 expired，成功刷新清除标记。
#
# N-O4-3 备份面（实锚 upgrade.py）：MANAGED_STORES 静态清单不含 secrets 域，
# 但 backup_data_root 对 <root>/secrets/ 整树 rglob 动态入代（upgrade.py:135-143），
# restore 按 secrets/ 前缀 manifest 对账（upgrade.py:184-252；成员名经
# config.secret_ref_valid 校验——`oauth/<id>.json` 两安全段天然放行）。
# secrets/oauth 与 cloud_secrets.env 同策略：明文入整代备份（仅本地副本、
# 备份目录 0700，upgrade.py:21 keys.json 先例），本域零额外备份代码。
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .config import ConfigError, _read_json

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

    refresher(record) -> dict：注入 hook（S1 为 fake 验证；S2 落 Codex 真实现），
    入参为当前完整记录，返回须含 access_token 与 expires_at 的更新字段
    （其余字段增量合并、expired 标记清除）。失败（refresher 抛错或返回非法）：
    账号原子落 expired:true 后抛 OAuthRefreshError（message 已脱敏）。"""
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
