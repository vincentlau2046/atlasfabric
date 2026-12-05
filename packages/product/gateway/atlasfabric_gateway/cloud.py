# 云端能力块（0.1.5 P1）：cloud.json CAS 配置域 + secrets.env 0600 + 预设 + 逐 provider 指纹。
# 语义对照 IF cloud_discovery.py（v7.12.47 基线）；裁剪：预设不含 models 目录、无后台发现轮询。
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from .config import _atomic_write, _read_json, load_root  # noqa: F401  (load_root 复用导出)

_secrets_lock = threading.Lock()


# ---------- cloud.json CAS 域（config.py 三件套模式） ----------

def cloud_path(root: Path) -> Path:
    return root / "config" / "cloud.json"


def read_cloud(root: Path) -> dict[str, Any]:
    path = cloud_path(root)
    if not path.exists():
        return {"revision": 0, "providers": {}, "retired_aliases": {}}
    data = _read_json(path)
    body = data.get("cloud", {})
    return {
        "revision": int(data.get("revision", 0)),
        "providers": body.get("providers", {}),
        "retired_aliases": body.get("retired_aliases", {}),
    }


def write_cloud(root: Path, next_body: dict[str, Any], expected_revision: int) -> int:
    from .config import _cas_write

    return _cas_write(cloud_path(root), "cloud", "cloud", next_body, expected_revision)


# ---------- secrets（<root>/secrets/cloud_secrets.env，0600） ----------

def secrets_path(root: Path) -> Path:
    return root / "secrets" / "cloud_secrets.env"


def secrets_all(root: Path) -> dict[str, str]:
    path = secrets_path(root)
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        out[key.strip()] = value
    return out


def secrets_get(root: Path, name: str) -> str | None:
    return secrets_all(root).get(name)


def _secrets_rewrite(root: Path, secrets: dict[str, str]) -> None:
    path = secrets_path(root)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            for key in sorted(secrets):
                f.write(f"{key}={secrets[key]}\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def secrets_set(root: Path, name: str, value: str) -> None:
    with _secrets_lock:
        secrets = secrets_all(root)
        secrets[name] = value
        _secrets_rewrite(root, secrets)


def secrets_delete(root: Path, name: str) -> None:
    with _secrets_lock:
        secrets = secrets_all(root)
        if name not in secrets:
            return
        del secrets[name]
        _secrets_rewrite(root, secrets)


# ---------- 预设（包内默认 + 用户整体覆盖） ----------

def load_presets(root: Path) -> dict[str, dict[str, Any]]:
    override = root / "config" / "cloud_presets.json"
    source = override if override.exists() else Path(__file__).parent / "cloud_presets.json"
    data = _read_json(source)
    presets = data.get("presets")
    if not isinstance(presets, dict):
        raise ValueError(f"预设文件形态非法（缺 presets 对象）：{source.name}")
    return presets


# ---------- 逐 provider 指纹（记录内容哈希，非文件字节/域修订） ----------

def provider_fingerprint(record: dict[str, Any]) -> str:
    canonical = json.dumps(record, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


# ---------- 可达地板（IF 7.9.1 语义：specs ∪ enabled_models，发现失败不收缩） ----------

def floor_models(provider_record: dict[str, Any]) -> list[str]:
    """可达集 = enabled_models ∪ model_specs 键，保持顺序去重。"""
    out: list[str] = []
    for name in provider_record.get("enabled_models") or []:
        if name and name not in out:
            out.append(name)
    for name in (provider_record.get("model_specs") or {}):
        if name and name not in out:
            out.append(name)
    return out


# ---------- 别名校验（IF validate_alias 语义；保留前缀 fabric- 为 IF 兼容 + 导入路径） ----------

_ALIAS_CHARS = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._:@-")


def validate_alias(
    alias: str,
    *,
    local_names: set[str],
    pool_names: set[str],
    provider_floor: set[str],
    other_aliases: set[str],
    retired_aliases: set[str],
) -> str:
    """合法返回 ""，否则返回用户可读原因。"""
    if not alias:
        return "别名不能为空"
    if "/" in alias or any(c.isspace() for c in alias):
        return "别名不能含 / 或空白"
    if not set(alias) <= _ALIAS_CHARS:
        return "别名含非法字符（允许字母数字与 . _ : @ -）"
    if alias.startswith("fabric-"):
        return "别名保留前缀 fabric-"
    if alias in provider_floor:
        return "别名与该 provider 可达模型同名"
    if alias in local_names:
        return "别名与本地模型同名"
    if alias in pool_names:
        return "别名与路由池同名"
    if alias in other_aliases:
        return "别名已被其他模型使用"
    if alias in retired_aliases:
        return "别名已退役（不自动复活）"
    return ""


# ---------- 云模型解析（别名 → spec 短名翻译 → 精确全名，first-wins，仅 enabled） ----------

def resolve_cloud_model(providers: dict[str, dict[str, Any]], name: str) -> tuple[str, str] | None:
    for pname, rec in providers.items():
        if not rec.get("enabled", True):
            continue
        target = (rec.get("aliases") or {}).get(name)
        if target and target in floor_models(rec):
            return (pname, target)
    for pname, rec in providers.items():
        if not rec.get("enabled", True):
            continue
        spec = (rec.get("model_specs") or {}).get(name)
        if spec and spec.get("model_id"):
            return (pname, spec["model_id"])
    for pname, rec in providers.items():
        if not rec.get("enabled", True):
            continue
        if name in floor_models(rec):
            return (pname, name)
    return None
