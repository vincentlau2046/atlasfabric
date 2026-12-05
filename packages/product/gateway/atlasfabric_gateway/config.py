# 配置服务（实施计划 Task 2）：CAS 修订、原子写、fail-closed、环境隔离。
# 契约见 docs/superpowers/plans/2026-12-04-atlasfabric-product-vertical-slice.md Task 2 Interfaces。
from __future__ import annotations

import json
import os
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


class ConfigError(Exception):
    """用户可读的配置层错误（含损坏、半写、非法形态）。"""


class RevisionConflict(ConfigError):
    def __init__(self, current_revision: int):
        self.current_revision = current_revision
        super().__init__(f"revision conflict: expected其它版本, 当前 {current_revision}")


def resolve_root(
    explicit: str | None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """数据根解析：--root > ATLASFABRIC_HOME > ~/.atlasfabric。
    旧 InferFabric 环境变量（IFF_*/MACFABRIC_*/IFF_DATA_DIR）一律不参与解析。"""
    if explicit:
        return Path(explicit)
    env = env if env is not None else os.environ
    af_home = env.get("ATLASFABRIC_HOME")
    if af_home:
        return Path(af_home)
    home = home if home is not None else Path(env.get("HOME", str(Path.home())))
    return home / ".atlasfabric"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_root(root: Path) -> None:
    """创建目录结构并校验既有配置可解析——损坏即 fail-closed，不以空配置启动。"""
    root.mkdir(parents=True, exist_ok=True)
    (root / "config").mkdir(exist_ok=True)
    (root / "data").mkdir(exist_ok=True)
    (root / "logs").mkdir(exist_ok=True)
    secrets = root / "secrets"
    secrets.mkdir(mode=0o700, exist_ok=True)
    for name in ("upstreams.json", "keys.json", "engines.json", "cloud.json", "security.json"):
        path = root / "config" / name
        if path.exists():
            _read_json(path)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"配置文件损坏，拒绝启动（不自动清空）：{path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"配置文件形态非法（应为对象）：{path.name}")
    return data


def _atomic_write(path: Path, payload: dict[str, Any], mode: int = 0o644) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


# 进程内 CAS 串行化（终审修复）：跨进程由 gateway.lock 单写者保证，
# 同实例多线程（ThreadingHTTPServer）必须在此锁下完成 读-查-写，否则双胜者丢写。
_cas_lock = threading.Lock()


def _cas_write(path: Path, domain: str, body_key: str, next_body: Any, expected_revision: int, mode: int = 0o644) -> int:
    with _cas_lock:
        current_rev = 0
        if path.exists():
            data = _read_json(path)
            current_rev = int(data.get("revision", 0))
        if current_rev != expected_revision:
            raise RevisionConflict(current_rev)
        _atomic_write(path, {"revision": current_rev + 1, domain: next_body}, mode=mode)
        return current_rev + 1


def upstreams_path(root: Path) -> Path:
    return root / "config" / "upstreams.json"


def read_upstreams(root: Path) -> dict[str, Any]:
    path = upstreams_path(root)
    if not path.exists():
        return {"revision": 0, "upstreams": {}}
    data = _read_json(path)
    return {"revision": int(data.get("revision", 0)), "upstreams": data.get("upstreams", {})}


def write_upstreams(root: Path, next_map: dict[str, Any], expected_revision: int) -> int:
    # upstreams 条目含 api_key（导入/手工均可带）——0600 与 keys.json 同级
    return _cas_write(upstreams_path(root), "upstreams", "upstreams", next_map, expected_revision, mode=0o600)


def keys_path(root: Path) -> Path:
    return root / "config" / "keys.json"


def read_keys(root: Path) -> dict[str, Any]:
    path = keys_path(root)
    if not path.exists():
        return {"revision": 0, "keys": []}
    data = _read_json(path)
    return {"revision": int(data.get("revision", 0)), "keys": data.get("keys", [])}


def write_keys(root: Path, keys: list[dict[str, Any]], expected_revision: int) -> int:
    return _cas_write(keys_path(root), "keys", "keys", keys, expected_revision, mode=0o600)


# ---------- security 域（P2 安全深化：policy 两态 all|off；null ≡ all 数据面 fail-closed） ----------

def security_path(root: Path) -> Path:
    return root / "config" / "security.json"


def read_security(root: Path) -> dict[str, Any]:
    path = security_path(root)
    if not path.exists():
        return {"revision": 0, "security": {"policy": None}}
    data = _read_json(path)
    body = data.get("security", {})
    return {"revision": int(data.get("revision", 0)), "security": body}


def write_security(root: Path, security: dict[str, Any], expected_revision: int) -> int:
    return _cas_write(security_path(root), "security", "security", security, expected_revision)


def engines_path(root: Path) -> Path:
    return root / "config" / "engines.json"


def read_engines(root: Path) -> dict[str, Any]:
    path = engines_path(root)
    if not path.exists():
        return {"revision": 0, "engines": {}}
    data = _read_json(path)
    return {"revision": int(data.get("revision", 0)), "engines": data.get("engines", {})}


def write_engines(root: Path, engines: dict[str, Any], expected_revision: int) -> int:
    # 引擎 spec 可含 api_key/密钥 env——0600 与 keys.json 同级
    return _cas_write(engines_path(root), "engines", "engines", engines, expected_revision, mode=0o600)
