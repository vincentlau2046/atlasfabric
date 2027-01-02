# 0.1.8 ③：升级/回滚演练机件。
#
# 职责边界：整代备份（受管存储的镜像字节副本 + manifest 对账单）+ 迁移前置
# 备份钩子（fail-closed）。不做迁移本身——schema 迁移仍由 requestlog.RequestLog
# 在打开库时幂等执行；本模块只在打开之前保住"上一代形态"的完整副本，供回滚
# 演练与事故恢复。
from __future__ import annotations

import json
import os
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from atlasfabric_gateway import config
from atlasfabric_gateway.requestlog import RequestLog

# 受管存储清单：存在才备份，缺席记录进 manifest（restore 据此对账，终审 C1）。
# 台账域一并入册：回退到旧代即移除后写的导入台账（保留即混代）。
# keys.json 属敏感文件，仅本地整代副本，不脱敏；备份目录 0700。
# 0.1.9 A1：profiles/bindings 入册；upstreams.json.bak（0.1.7 回滚材料）一并保留
# （.bak-N 历史副本不在册，主副本 .bak 已覆盖回滚路径）。
# 0.1.9 A2：keys.json.bak 同则入册；secrets/ 域逐文件动态入代（见 backup/restore）。
# 0.1.17 A-PS5（块6 T9，pools-storage audit #5）：config/pools.json 入册——
# 池域已是第一类配置域（版本令牌分量/integrity 覆盖/CAS 写入均含池），
# 备份漏池域 = 升级/回退演练对池域不成立「整代可恢复」。
MANAGED_STORES = (
    "config/upstreams.json",
    "config/upstreams.json.bak",
    "config/profiles.json",
    "config/bindings.json",
    "config/keys.json",
    "config/keys.json.bak",
    "config/engines.json",
    "config/cloud.json",
    "config/pools.json",
    "config/security.json",
    "data/requests.db",
    "data/packs-state.json",
    "data/import_state.json",
    "data/import_observability.json",
    "data/import_packs.json",
)


def _fsync_path(path: Path) -> None:
    """单文件/目录 fsync（终审 I9：迁移前备份须落盘持久）。"""
    import sys
    if sys.platform == "win32" and path.is_dir():
        return  # Windows 不支持 POSIX open(dir) + fsync
    flags = os.O_RDONLY
    if path.is_dir():
        flags |= getattr(os, "O_DIRECTORY", 0)
    fd = os.open(path, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _db_user_version(db_path: Path) -> int | None:
    """只读探测 PRAGMA user_version（终审 I9：rw 打开在独占 close 时会
    checkpoint/回收 wal、恢复热日志——先于备份改变源库）。库损坏时抛
    sqlite3.Error。"""
    uri = Path(db_path).absolute().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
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
    """整代备份：受管存储的镜像副本 + manifest 对账单，先写私有 tmpdir 再
    原子改名；文件与目录 fsync 后才算备份成立（迁移前持久，终审 I9）。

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
        members: dict[str, bool] = {}
        for rel in MANAGED_STORES:
            src = root / rel
            if src.is_file():
                dst = tmp / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                members[rel] = True
                # SQLite -wal 成对副本：未 checkpoint 的已提交帧随快照保留
                # （安全复审⑤；-shm 不拷，打开时由 SQLite 自行重建）。
                # 0.1.31 D1（F01）：成员入 manifest——restore 侧据此回填
                # 同代 wal（此前只捕不回，未 checkpoint 帧被静默丢弃）。
                wal = src.with_name(src.name + "-wal")
                if wal.is_file():
                    shutil.copy2(wal, tmp / (rel + "-wal"))
                    members[rel + "-wal"] = True
            else:
                members[rel] = False
        # A2（安全评审 #10 收编）：secrets 域逐文件动态入代——
        # 槽位名（upstreams/<id>、keys/<id>）随实例而变，静态表不可枚举
        sec = root / "secrets"
        if sec.is_dir():
            for p in sorted(sec.rglob("*")):
                if p.is_file():
                    rel = p.relative_to(root).as_posix()
                    if rel.startswith("secrets/oauth/"):
                        # R-O4-7（块10 O4，F-O4-4 两案权衡择「不入」）：
                        # oauth 凭据域不入整代备份——回退丢号可重授权、代价
                        # 低，且不扩大静态密面（备份文件不携带活 refresh_
                        # token）；代价 = restore 后需重新 device 授权。
                        # restore 侧按混代对账收敛（oauth 子目录随之整体
                        # 不出现）。
                        continue
                    dst = tmp / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(p, dst)
                    members[rel] = True
        manifest = tmp / "manifest.json"
        with open(manifest, "w", encoding="utf-8") as f:
            json.dump({"members": members,
                       "created_at": datetime.now(timezone.utc).isoformat()},
                      f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        for p in sorted(tmp.rglob("*")):
            if p.is_file():
                _fsync_path(p)
        _fsync_path(tmp)
        os.replace(tmp, final)
        _fsync_path(backups)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return final


def _drop_sidecars(dst: Path) -> None:
    """摘除目标 sqlite sidecar：旧库配陈旧 wal/shm = 腐蚀（终审 C1）。"""
    for suffix in ("-wal", "-shm"):
        Path(str(dst) + suffix).unlink(missing_ok=True)


def _mkdirs_0700(path: Path) -> None:
    """restore 重建目录树逐级显式 0700（S6b-4，S1 存储域同款修法）——
    Path.mkdir(parents=True) 的 mode 只落末级、中间级被 umask 侵蚀；
    布局骨架全 0700（config._ensure_layout），restore 重建同则。
    既有目录不收紧（exist_ok 不 chmod，0.1.8 语义一致）。"""
    missing: list[Path] = []
    cur = Path(path)
    while not cur.exists():
        missing.append(cur)
        parent = cur.parent
        if parent == cur:
            break
        cur = parent
    for d in reversed(missing):
        d.mkdir(mode=0o700, exist_ok=True)


def _verify_staged_sqlite(path: Path, rel: str) -> None:
    """D2 Phase B：暂存库候选验证——TRUNCATE checkpoint 先折叠 wal 未
    checkpoint 帧（验证的是恢复后实际生效的字节），quick_check 须 ok。
    损坏备份在此拒切（目标零变更，原始备份保留，Q02 fail-closed）。"""
    try:
        con = sqlite3.connect(path)
        try:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            row = con.execute("PRAGMA quick_check").fetchone()
        finally:
            con.close()
    except sqlite3.Error as exc:
        raise ValueError(f"备份候选库损坏：{rel}（{exc}）") from exc
    if row is None or row[0] != "ok":
        raise ValueError(f"备份候选库损坏：{rel}"
                         f"（quick_check={row[0] if row else '无结果'}）")


def restore_data_root(root: Path, backup: Path) -> None:
    """整代回退（终审 C1；0.1.31 D2/D3 三相化）：按备份 manifest 对账——

    - 暂存（Phase A）：候选整体落 root/.restore-stage-<pid>/；陈旧暂存代
      先清（中断重跑收敛）；
    - 验证（Phase B）：manifest 对账（越界/在册位/secrets 少记/wal 无主库
      fail-closed）+ 库候选 TRUNCATE checkpoint 折叠 wal 帧后 quick_check
      ——全过才动目标，验证失败零目标变更（损坏备份拒切）；
    - 切换（Phase C）：先快照现行受管集（含将缺席删除者）与 sidecar、
      secrets 现场至 data/backups/pre-restore-<ts>/（失败前数据保留，
      D3：成功后清上一代 prev，中断轮由下一次成功 restore 清），再逐文件
      原子 os.replace 落位；
    - 缺席成员（该代不存在此存储）：移除目标同位文件与 sidecar——保留即
      混代；回填前先摘目标 sidecar（旧库配新 wal 会腐蚀恢复库）；
    - 幂等：中断后重跑 restore 收敛到备份代。
    """
    root = Path(root)
    backup = Path(backup)
    mpath = backup / "manifest.json"
    if mpath.is_file():
        raw = json.loads(mpath.read_text(encoding="utf-8")).get("members", {})
        manifest = {rel: bool(raw.get(rel)) for rel in MANAGED_STORES}
        # A2：secrets 成员（动态文件名）从 manifest 逐条对账
        manifest.update({rel: bool(raw.get(rel)) for rel in raw
                         if rel.startswith("secrets/")})
        # 0.1.31 D1（F01）：wal 成员入对账——仅接受受管存储的精确 wal 形；
        # 其余 *-wal 形条目=清单不可信，fail-closed（同 secrets 少记判则）。
        _managed = set(MANAGED_STORES)
        for rel in raw:
            if rel.endswith("-wal") and not rel.startswith("secrets/"):
                if rel[:-4] not in _managed:
                    raise ValueError(f"备份 manifest wal 条目越界：{rel}")
                manifest[rel] = bool(raw.get(rel))
                # wal 成员以主库成员在册为前提（无库之 wal=世代不自洽）
                if manifest[rel] and not manifest.get(rel[:-4]):
                    raise ValueError(f"备份 manifest wal 无主库成员：{rel}")
    else:
        # 旧格式备份（无 manifest）：按备份内实际文件对账
        manifest = {rel: (backup / rel).is_file() for rel in MANAGED_STORES}
        # 0.1.31 D1：旧代 wal 按文件在位对账（配对语义与新一代一致）
        for rel in MANAGED_STORES:
            if manifest.get(rel) and (backup / (rel + "-wal")).is_file():
                manifest[rel + "-wal"] = True
        sec_b = backup / "secrets"
        if sec_b.is_dir():
            for p in sec_b.rglob("*"):
                if p.is_file():
                    manifest[p.relative_to(backup).as_posix()] = True
    backup_secrets = {rel for rel, ok in manifest.items()
                      if ok and rel.startswith("secrets/")}
    # 安全评审 #6：新格式 manifest 的 secrets 清单缺失 ≠ 空清单——备份
    # secrets/ 有文件而清单零 secrets 成员 → 清单疑似损坏/被截改，fail-closed
    #（旧格式无 manifest，按文件对账不受此限）。
    if mpath.is_file() and not backup_secrets:
        sec_b = backup / "secrets"
        if sec_b.is_dir() and any(p.is_file() for p in sec_b.rglob("*")):
            raise ValueError("备份 manifest 无 secrets 成员但备份含 secrets 文件"
                             "（清单不可信，拒绝回退）")
    # 安全评审 #5：先整体验证再落笔——成员名越界（secrets/../../… 穿越）
    # 拒绝；在册成员文件必须在位。中途失败不得留下部分恢复。
    for rel, ok in manifest.items():
        if not ok:
            continue
        if rel.startswith("secrets/"):
            tail = rel[len("secrets/"):]
            if not tail or not config.secret_ref_valid(tail):
                raise ValueError(f"备份 manifest 成员名越界：{rel}")
        if not (backup / rel).is_file():
            raise FileNotFoundError(f"备份缺在册成员: {rel}")
    # ---- Phase A：暂存（陈旧暂存代先清——中断重跑收敛） ----
    for stale in root.glob(".restore-stage-*"):
        shutil.rmtree(stale, ignore_errors=True)
    stage = root / f".restore-stage-{os.getpid()}"
    stage.mkdir(mode=0o700)
    try:
        for rel, ok in manifest.items():
            if not ok:
                continue
            sdst = stage / rel
            sdst.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            shutil.copy2(backup / rel, sdst)
        # ---- Phase B：暂存库候选验证（wal 帧折叠后 quick_check） ----
        for rel, ok in manifest.items():
            if not ok or not rel.startswith("data/") or not rel.endswith(".db"):
                continue
            _verify_staged_sqlite(stage / rel, rel)
        # ---- Phase C-1：prev 快照（失败前数据保留，D3） ----
        backups = root / "data" / "backups"
        prev = backups / (f"pre-restore-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
                          f"-{os.getpid()}")
        live_rels = [rel for rel in MANAGED_STORES if (root / rel).is_file()]
        sec = root / "secrets"
        has_live_secrets = sec.is_dir() and any(
            p.is_file() for p in sec.rglob("*"))
        if live_rels or has_live_secrets:
            prev.mkdir(parents=True, mode=0o700, exist_ok=True)
            for rel in live_rels:
                pdst = prev / rel
                pdst.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                shutil.copy2(root / rel, pdst)
                for suf in ("-wal", "-shm"):
                    sc = Path(str(root / rel) + suf)
                    if sc.is_file():
                        shutil.copy2(sc, Path(str(pdst) + suf))
            if has_live_secrets:
                for p in sorted(sec.rglob("*")):
                    if p.is_file():
                        prel = p.relative_to(root).as_posix()
                        pdst = prev / prel
                        pdst.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                        shutil.copy2(p, pdst)
            _fsync_path(prev)
            _fsync_path(backups)
        # ---- Phase C-2：逐文件原子落位（-shm 不回填，打开时重建） ----
        for rel in MANAGED_STORES:
            dst = root / rel
            _drop_sidecars(dst)
            if manifest.get(rel):
                _mkdirs_0700(dst.parent)
                os.replace(stage / rel, dst)
                # D1（F01）：同代 -wal 跟回；验证期 checkpoint 可能已把帧
                # 折叠进暂存主库并删去暂存 wal——此时主库即完整态，不回填。
                if manifest.get(rel + "-wal") and (stage / (rel + "-wal")).is_file():
                    os.replace(stage / (rel + "-wal"), Path(str(dst) + "-wal"))
            else:
                dst.unlink(missing_ok=True)
        # A2：secrets 世代对账——备份在册的回填；目标有而备份无的（快照后新增槽位）
        # ＝混代残留，移除（旧代明文在 keys.json/upstreams.json 内，与 secrets 无关）。
        # 终审 I3：对账只在备份代「枚举过 secrets 域」时进行——manifest 零 secrets
        # 成员 = 该代未枚举（0.1.8 代备份、或备份时本无 secrets），缺席 ≠ 备份时
        # 为空，现场 secrets（如升级后配置的 cloud_secrets.env）不得当残留删除。
        backup_secrets = {rel for rel, ok in manifest.items()
                          if ok and rel.startswith("secrets/")}
        secrets_domain_captured = any(rel.startswith("secrets/") for rel in manifest)
        sec = root / "secrets"
        if sec.is_dir() and secrets_domain_captured:
            for p in sorted(sec.rglob("*")):
                if p.is_file() and p.relative_to(root).as_posix() not in backup_secrets:
                    p.unlink()
            # R-O4-7：oauth 子域不入备份——restore 后整目录不出现（回退丢号，
            # 重新 device 授权恢复）；空目录残留会让「该代无 oauth」事实失真。
            oauth_sub = sec / "oauth"
            if oauth_sub.is_dir() and not any(oauth_sub.iterdir()):
                oauth_sub.rmdir()
        for rel in sorted(backup_secrets):
            src = backup / rel
            dst = root / rel
            # S6b-4：secrets 子树重建逐级 0700（含 oauth/ 旧代成员回填形态）
            _mkdirs_0700(dst.parent)
            rtmp = dst.with_name(f"{dst.name}.restore-{os.getpid()}")
            shutil.copy2(src, rtmp)
            os.replace(rtmp, dst)
        for sub in ("data", "config", "secrets"):
            d = root / sub
            if d.is_dir():
                _fsync_path(d)
        # D3：成功后清上一代 prev（保留本轮——中断/失败轮的 prev 由下一次
        # 成功 restore 清；恢复永不成功时失败前现场仍存）
        if prev.is_dir():
            for old in backups.glob("pre-restore-*"):
                if old != prev:
                    shutil.rmtree(old, ignore_errors=True)
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def ensure_backup(root: Path) -> Path | None:
    """迁移前置钩子：待迁移则先整代备份，否则不动。

    备份失败向上抛（fail-closed）：网关宁可不起，也不在无副本的情况下
    触发 schema 迁移。
    """
    if not migration_pending(root):
        return None
    return backup_data_root(root)
