# 0.1.8 ③：升级/回滚演练机件。
#
# 职责边界：整代备份（受管存储的镜像字节副本）+ 迁移前置备份钩子（fail-closed）。
# 不做迁移本身——schema 迁移仍由 requestlog.RequestLog 在打开库时幂等执行；
# 本模块只在打开之前保住"上一代形态"的完整副本，供回滚演练与事故恢复。
from __future__ import annotations

import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from atlasfabric_gateway.requestlog import RequestLog

# 受管存储清单：存在才备份，缺席不补（镜像语义）。
# keys.json 属敏感文件，仅本地整代副本，不脱敏——备份目录权限沿用 umask 下的
# 0700 私有 tmpdir 语义（见 backup_data_root 的 0700 设置）。
MANAGED_STORES = (
    "config/upstreams.json",
    "config/keys.json",
    "config/engines.json",
    "config/cloud.json",
    "config/security.json",
    "data/requests.db",
    "data/packs-state.json",
)


def _db_user_version(db_path: Path) -> int | None:
    """读 PRAGMA user_version；库损坏时抛 sqlite3.Error。"""
    con = sqlite3.connect(str(db_path))
    try:
        row = con.execute("PRAGMA user_version").fetchone()
        return int(row[0]) if row else None
    finally:
        con.close()


def migration_pending(root: Path) -> bool:
    """requests.db 尚未迁到现行 schema 时为 True（保守：损坏库视为待处理）。

    未来版本（user_version > SCHEMA_VERSION）返回 False：本代代码绝不降级，
    也不做备份迁移动作——由用户显式用更新版本的代码处理。
    """
    db_path = Path(root) / "data" / "requests.db"
    if not db_path.is_file():
        return False
    try:
        version = _db_user_version(db_path)
    except sqlite3.Error:
        return True
    if version is None or version > RequestLog.SCHEMA_VERSION:
        return version is None  # None 视为 v0 之前的未知形态；未来版本 False
    return version < RequestLog.SCHEMA_VERSION


def backup_data_root(root: Path) -> Path:
    """整代备份：受管存储的镜像副本，先写私有 tmpdir 再原子改名。

    返回备份目录 data/backups/pre-upgrade-<UTC>-schema<N>。库损坏也照常
    备份（字节级 copy2），回滚依据的是副本而非可读性。
    """
    root = Path(root)
    db_path = root / "data" / "requests.db"
    if db_path.is_file():
        try:
            schema = _db_user_version(db_path)
        except sqlite3.Error:
            schema = None
    else:
        schema = None
    label = f"pre-upgrade-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-schema{schema if schema is not None else 0}"
    backups = root / "data" / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    final = backups / label
    n = 1
    while final.exists():
        n += 1
        final = backups / f"{label}-{n}"
    tmp = backups / f"{final.name}.tmp-{os.getpid()}"
    tmp.mkdir(exist_ok=False)
    os.chmod(tmp, 0o700)
    try:
        for rel in MANAGED_STORES:
            src = root / rel
            if src.is_file():
                dst = tmp / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                # SQLite -wal 成对副本：未 checkpoint 的已提交帧随快照保留
                # （安全复审⑤；-shm 不拷，打开时由 SQLite 自行重建）
                wal = src.with_name(src.name + "-wal")
                if wal.is_file():
                    shutil.copy2(wal, tmp / (rel + "-wal"))
        os.replace(tmp, final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return final


def restore_data_root(root: Path, backup: Path) -> None:
    """整代回退：把备份目录里的文件逐个覆盖回运行根（不删除备份外的文件）。"""
    root = Path(root)
    backup = Path(backup)
    for src in sorted(backup.rglob("*")):
        if src.is_file():
            rel = src.relative_to(backup)
            dst = root / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)


def ensure_backup(root: Path) -> Path | None:
    """迁移前置钩子：待迁移则先整代备份，否则不动。

    备份失败向上抛（fail-closed）：网关宁可不起，也不在无副本的情况下
    触发 schema 迁移。
    """
    if not migration_pending(root):
        return None
    return backup_data_root(root)
