"""最近有效配置快照（Q09 T2，0.1.44 工作单 39cc）：管理面配置提交成功钩子
滚动保存最近 5 份 config/*.json 快照 + CAS 恢复。

边界（A07/slot-12 同则）：
- 写路径只在产品可写根内（root/backups/last-good/），目录 0700 文件 0600；
- **非 secrets**：明文凭据（secrets/keys 明文）不复制（R-O4-7 同则——备份
  文件不携带活密钥明文）；恢复=声明面恢复 + keys 明文重签注记（GET 明文
  缺失=旧形兼容回落，effect-matrix 既有语义）；
- 钩子失败绝不阻断提交（返回 None，调用方 emit warning）；
- .integrity.json 基线重建复用 config._content_digest 同形（sha256 规范
  JSON——与 CAS 写基线一致，恢复后诊断面无 unknown 漂移）。

依赖纪律：stdlib + config（叶模块）；禁反向 import server/pools_http。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any

from . import config
from .config import _atomic_write, _content_digest

KEEP = 5
# 快照名严格语法（snapshot_last_good 生成形唯一匹配）——请求侧恢复名先按此
# 整匹配再拼路径：startswith 前缀校验允许 snap-../../ 形穿越（安全评审 HIGH，
# 0.1.44 内修）；语法形无分隔符，构造上不可穿越。
_SNAP_NAME_RE = re.compile(r"snap-\d{8}T\d{6}-[0-9a-f]{4}")
_DOMAINS = ("profiles", "bindings", "keys")
_READERS = {"profiles": config.read_profiles, "bindings": config.read_bindings,
            "keys": config.read_keys}
# 域名 → 盘上文件名（config.py paths 同源）
_FILES = {"profiles": "profiles.json", "bindings": "bindings.json",
          "keys": "keys.json"}
_PATHS = {"profiles": config.profiles_path, "bindings": config.bindings_path,
          "keys": config.keys_path}


def last_good_dir(root: Path) -> Path:
    return root / "backups" / "last-good"


def snapshot_last_good(root: Path) -> str | None:
    """滚动快照：config/*.json → backups/last-good/snap-<ts>-<rand>/；
    metadata.json 记 created_at/revisions/files。保留最近 KEEP 份。
    失败返回 None（钩子语义：不阻断提交）。"""
    try:
        cfg = root / "config"
        if not cfg.is_dir():
            return None
        base = last_good_dir(root)
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        name = time.strftime("snap-%Y%m%dT%H%M%S") + "-" + os.urandom(2).hex()
        dst = base / name
        dst.mkdir(mode=0o700)
        meta: dict[str, Any] = {"created_at": config.now_iso(), "files": {},
                                "revisions": {}}
        for f in sorted(cfg.glob("*.json")):
            data = f.read_bytes()
            (dst / f.name).write_bytes(data)
            os.chmod(dst / f.name, 0o600)
            meta["files"][f.name] = len(data)
        for dom, reader in _READERS.items():
            try:
                meta["revisions"][dom] = reader(root).get("revision", 0)
            except Exception:  # noqa: BLE001 — 摘要尽力而为
                meta["revisions"][dom] = None
        (dst / "metadata.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(dst / "metadata.json", 0o600)
        snaps = sorted((d for d in base.iterdir()
                        if d.is_dir() and _SNAP_NAME_RE.fullmatch(d.name)),
                       key=lambda d: (d.stat().st_mtime_ns, d.name))
        for old in snaps[:-KEEP]:
            shutil.rmtree(old, ignore_errors=True)
        return name
    except OSError:
        return None


def list_snapshots(root: Path) -> list[dict[str, Any]]:
    base = last_good_dir(root)
    if not base.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for d in sorted((x for x in base.iterdir()
                     if x.is_dir() and _SNAP_NAME_RE.fullmatch(x.name)),
                    key=lambda x: (x.stat().st_mtime_ns, x.name), reverse=True):
        meta: dict[str, Any] = {}
        try:
            meta = json.loads((d / "metadata.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        out.append({"name": d.name, "created_at": meta.get("created_at"),
                    "revisions": meta.get("revisions"),
                    "files": sorted(meta.get("files", {}).keys())})
    return out


def restore_snapshot(root: Path, name: str, expected: dict[str, int]) -> dict[str, Any]:
    """CAS 恢复：current revisions（三域）须与 expected 同键同值，否则 409
    语义（返回 {"restored": False, "conflict": {...}}，调用方映射状态码）。
    落盘=快照三域 json 覆盖 + 重建 .integrity.json 基线（digest 与 CAS 写
    同形）。零明文涉及（快照本就无 secrets）。"""
    # 安全评审（0.1.44 auto review）：name 先按严格语法整匹配（生成形唯一），
    # 再拼路径并核在场/非符号链接/父目录锚定——三重都在 no_such_snapshot
    # 同一拒绝面，无路径拼接先于校验的窗口。
    if not isinstance(name, str) or not _SNAP_NAME_RE.fullmatch(name):
        return {"restored": False, "error": "no_such_snapshot", "name": name}
    base = last_good_dir(root)
    d = base / name
    if d.is_symlink() or not d.is_dir() or d.resolve().parent != base.resolve():
        return {"restored": False, "error": "no_such_snapshot", "name": name}
    current: dict[str, int] = {}
    for dom, reader in _READERS.items():
        try:
            current[dom] = reader(root).get("revision", 0)
        except Exception:  # noqa: BLE001
            current[dom] = -1
    conflict = {dom: {"current": current[dom], "expected": expected[dom]}
                for dom in expected
                if dom in current and current[dom] != expected.get(dom)}
    if conflict:
        return {"restored": False, "conflict": conflict}
    restored: list[str] = []
    for dom in _DOMAINS:
        src = d / _FILES[dom]
        if not src.is_file():
            continue
        body = json.loads(src.read_text(encoding="utf-8"))
        p = _PATHS[dom](root)
        _atomic_write(p, body, mode=0o600)
        # integrity digest 口径=CAS 写同形：对**域体**（非 {revision, domain}
        # 包装体）取摘要——与 _cas_write 的 _record_integrity(path, dom, rev,
        # next_body) 一致，否则 read_integrity 诊断误报 unknown。
        domain_body = body.get(dom) if isinstance(body.get(dom), (dict, list)) else body
        config._record_integrity(p, dom, body.get("revision", 0), domain_body)
        restored.append(dom)
    return {"restored": True, "restored_domains": restored,
            "note": ("keys 明文不在快照内（R-O4-7）——明文缺失域按旧形兼容回落，"
                     "需要时重签密钥")}
