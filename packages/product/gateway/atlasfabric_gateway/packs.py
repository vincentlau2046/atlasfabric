# 能力包块（0.1.5 P3）：目录 + manifest 严格解析 + 状态机 + 策略。
# 桥重定义：manifest → engines.json engine spec（CAS）→ 既有引擎路由（E6）。
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

from . import docker_spec
from .config import _read_json, load_root, now_iso  # noqa: F401  (load_root 复用导出)

_packs_lock = threading.Lock()

CAPABILITIES = ("llm", "vl", "embedding", "rerank", "asr", "tts", "ocr")
GPU_ROLES = ("exclusive", "shared", "none")


class ManifestError(Exception):
    """manifest 校验失败（对齐 IF schema.ManifestError）。"""

    def __init__(self, field: str, reason: str):
        super().__init__(f"{field}: {reason}")
        self.field = field
        self.reason = reason


# ---------- 目录（包内 packs_catalog.json；损坏 fail-closed） ----------

def catalog_path() -> Path:
    return Path(__file__).parent / "packs_catalog.json"


def load_catalog() -> list[dict[str, Any]]:
    data = _read_json(catalog_path())
    packs = data.get("packs")
    if not isinstance(packs, list):
        raise ValueError("packs_catalog.json 形态非法（缺 packs 数组）")
    for p in packs:
        validate_manifest(p.get("manifest") or {})
    return packs


# ---------- manifest 严格解析（AF 子集，E2；未知键任何层级拒绝） ----------

_ALLOWED = {
    "pack_id": str, "pack_version": str, "capability": str,
    "model": dict, "runtime": dict, "resources": dict, "lifecycle": dict,
}
_MODEL_ALLOWED = {"id", "parameter_count_b"}
_RUNTIME_ALLOWED = {"engine", "launch_argv"}
_RESOURCES_ALLOWED = {"gpu_role", "disk_mb"}
_LIFECYCLE_ALLOWED = {"mode"}


def _reject_unknown(obj: dict, allowed: set[str], where: str) -> None:
    for key in obj:
        if key not in allowed:
            raise ManifestError(f"{where}.{key}", "未知字段")


def validate_manifest(m: dict[str, Any]) -> None:
    if not isinstance(m, dict):
        raise ManifestError("manifest", "必须是对象")
    _reject_unknown(m, set(_ALLOWED), "manifest")
    pid = m.get("pack_id")
    if not isinstance(pid, str) or "." not in pid:
        raise ManifestError("pack_id", "必须形如 <capability>.<name>")
    cap, _, name = pid.partition(".")
    if cap not in CAPABILITIES or not name:
        raise ManifestError("pack_id", f"capability 必须是 {CAPABILITIES} 之一且 name 非空")
    if not isinstance(m.get("pack_version"), str) or not m["pack_version"]:
        raise ManifestError("pack_version", "必须是非空字符串")
    if m.get("capability") != cap:
        raise ManifestError("capability", "与 pack_id 前缀不一致")
    model = m.get("model")
    if not isinstance(model, dict):
        raise ManifestError("model", "必须是对象")
    _reject_unknown(model, _MODEL_ALLOWED, "model")
    if not isinstance(model.get("id"), str) or not model["id"]:
        raise ManifestError("model.id", "必须是非空字符串")
    pcb = model.get("parameter_count_b")
    if not isinstance(pcb, (int, float)) or isinstance(pcb, bool) or pcb <= 0:
        raise ManifestError("model.parameter_count_b", "必须是正数")
    runtime = m.get("runtime")
    if not isinstance(runtime, dict):
        raise ManifestError("runtime", "必须是对象")
    engine = runtime.get("engine")
    if not isinstance(engine, str) or not engine:
        raise ManifestError("runtime.engine", "必须是非空字符串")
    if engine == "docker":
        issues = docker_spec.validate(runtime, "engine")
        if issues:
            field, reason = issues[0]
            raise ManifestError(f"runtime.{field}", reason)
    else:
        _reject_unknown(runtime, _RUNTIME_ALLOWED, "runtime")
        argv = runtime.get("launch_argv")
        if (not isinstance(argv, list) or not argv
                or not all(isinstance(a, str) and a for a in argv)):
            raise ManifestError("runtime.launch_argv", "必须是非空字符串数组")
    resources = m.get("resources")
    if not isinstance(resources, dict):
        raise ManifestError("resources", "必须是对象")
    _reject_unknown(resources, _RESOURCES_ALLOWED, "resources")
    if resources.get("gpu_role") not in GPU_ROLES:
        raise ManifestError("resources.gpu_role", f"必须是 {GPU_ROLES} 之一")
    disk = resources.get("disk_mb")
    if not isinstance(disk, int) or isinstance(disk, bool) or disk <= 0:
        raise ManifestError("resources.disk_mb", "必须是正整数")
    lifecycle = m.get("lifecycle")
    if not isinstance(lifecycle, dict):
        raise ManifestError("lifecycle", "必须是对象")
    _reject_unknown(lifecycle, _LIFECYCLE_ALLOWED, "lifecycle")
    if lifecycle.get("mode") != "on_demand":
        raise ManifestError("lifecycle.mode", "本版本仅支持 on_demand")


# ---------- 状态机（data/packs-state.json，E3） ----------

def state_path(root: Path) -> Path:
    return root / "data" / "packs-state.json"


def read_state(root: Path) -> dict[str, Any]:
    path = state_path(root)
    if not path.exists():
        return {"packs": {}}
    data = _read_json(path)
    return {"packs": data.get("packs", {})}


def write_state(root: Path, packs: dict[str, Any]) -> None:
    """状态机非 CAS（单写者回环 + 进程锁）；原子落盘防半写。"""
    from .config import _atomic_write

    with _packs_lock:
        _atomic_write(state_path(root), {"packs": packs})


def update_record(root: Path, pack_id: str, fields: dict[str, Any], *,
                  from_status: tuple[str | None, ...], replace: bool = False) -> bool:
    """Compare status and update one record under the same lock as the read."""
    from .config import _atomic_write

    with _packs_lock:
        rows = read_state(root)["packs"]
        current = rows.get(pack_id) or {}
        if current.get("status") not in from_status:
            return False
        rows[pack_id] = dict(fields) if replace else {**current, **fields}
        _atomic_write(state_path(root), {"packs": rows})
        return True


def active_record(root: Path, pack_id: str) -> dict[str, Any] | None:
    """已装或在装（409 判据）：removed/failed 终态不算（failed 行重装即恢复）。"""
    rec = read_state(root)["packs"].get(pack_id)
    if rec and rec.get("status") not in ("removed", "failed"):
        return rec
    return None


# ---------- 策略（data/packs-policy.json，E8） ----------

POLICY_MIN, POLICY_MAX = 1024, 65536
POLICY_DEFAULT = {"max_model_parameters_b": 65536, "system_reserved_memory_mb": 8192}


def policy_path(root: Path) -> Path:
    return root / "data" / "packs-policy.json"


def read_policy(root: Path) -> dict[str, int]:
    path = policy_path(root)
    if not path.exists():
        return dict(POLICY_DEFAULT)
    data = _read_json(path)
    return {"max_model_parameters_b": int(data.get("max_model_parameters_b", POLICY_DEFAULT["max_model_parameters_b"])),
            "system_reserved_memory_mb": int(data.get("system_reserved_memory_mb", POLICY_DEFAULT["system_reserved_memory_mb"]))}


def write_policy(root: Path, policy: dict[str, int]) -> None:
    from .config import _atomic_write

    for key, value in policy.items():
        if not isinstance(value, int) or isinstance(value, bool) or not (POLICY_MIN <= value <= POLICY_MAX):
            raise ValueError(f"{key} 须在 [{POLICY_MIN}, {POLICY_MAX}] 内")
    with _packs_lock:
        _atomic_write(policy_path(root), policy)


# ---------- 准入（E5：平台 + 资源两维；沙箱维裁） ----------

def admit(manifest: dict[str, Any], policy: dict[str, int],
          disk_free_mb: int, *, platform: str = "generic") -> dict[str, Any] | None:
    """通过返回 None；拒绝返回 decision dict（422 载荷）。"""
    resources = manifest.get("resources") or {}
    model = manifest.get("model") or {}
    if model.get("parameter_count_b", 0) > policy["max_model_parameters_b"]:
        return {"dimension": "resources", "reason": "model_too_large",
                "message": f"模型参数量 {model.get('parameter_count_b')}B 超过策略上限 "
                           f"{policy['max_model_parameters_b']}B"}
    if resources.get("disk_mb", 0) > disk_free_mb:
        return {"dimension": "resources", "reason": "insufficient_disk",
                "message": f"磁盘剩余 {disk_free_mb}MB 不足（需 {resources.get('disk_mb')}MB）"}
    return None


# ---------- 引擎 spec 生成（E6 桥；端口/argv 由调用方解析注入） ----------

class AssetUnavailable(Exception):
    """An explicitly referenced local pack asset is missing or unusable."""


def resolve_pack_argv(root: Path, argv: list[str], *, python: str, port: int) -> list[str]:
    """Resolve pack-only references to local assets; never copy or create them."""
    lib_ref = "{model_lib}/"
    # Keep existing generic manifests/tool arguments unchanged.
    if "{llama_server}" not in argv and not any(a.startswith(lib_ref) for a in argv):
        return [a.replace("{python}", python).replace("{port}", str(port)) for a in argv]
    library = Path(os.environ.get("ATLASFABRIC_MODEL_LIB") or (root / "model-lib")).expanduser()
    runner = Path(os.environ.get("ATLASFABRIC_LLAMA_SERVER") or (library / "bin/llama-server")).expanduser()
    resolved = []
    for arg in argv:
        if arg == "{llama_server}":
            if not runner.is_absolute() or not runner.is_file() or not os.access(runner, os.X_OK):
                raise AssetUnavailable("找不到可执行的 llama-server，请检查 ATLASFABRIC_LLAMA_SERVER")
            resolved.append(str(runner))
        elif arg.startswith(lib_ref):
            relative = Path(arg[len(lib_ref):])
            asset = library / relative
            if (not library.is_absolute() or relative.is_absolute() or ".." in relative.parts
                    or not asset.is_file() or not os.access(asset, os.R_OK)):
                raise AssetUnavailable(f"模型库缺少可读资产 {relative.name}，请检查 ATLASFABRIC_MODEL_LIB 或挂载")
            resolved.append(str(asset))
        else:
            resolved.append(arg.replace("{python}", python).replace("{port}", str(port)))
    return resolved


def build_engine_spec(manifest: dict[str, Any], *, engine_id: str, port: int,
                      argv: list[str] | None = None,
                      ready_timeout: int = 10) -> dict[str, Any]:
    runtime = manifest.get("runtime") or {}
    if runtime.get("engine") == "docker":  # 0.1.10 Task 3：容器 launch spec（Task 1 形态）
        def _sub(v: Any) -> Any:  # {port} = 宿主端口注入（-p 映射由发射器装配）
            return v.replace("{port}", str(port)) if isinstance(v, str) else v

        launch: dict[str, Any] = {"runtime": "docker", "image": runtime["image"],
                                  "container_port": runtime["container_port"]}
        if "args" in runtime:
            launch["args"] = [_sub(a) for a in runtime["args"]]
        if "volumes" in runtime:
            launch["volumes"] = [dict(v) for v in runtime["volumes"]]
        if "env" in runtime:
            launch["env"] = {k: _sub(v) for k, v in runtime["env"].items()}
        if "docker_args" in runtime:
            launch["docker_args"] = [_sub(a) for a in runtime["docker_args"]]
    else:
        launch = {"argv": list(argv or [])}
    return {
        "type": runtime.get("engine", "generic"),
        "models": [(manifest.get("model") or {}).get("id")],
        "port": port,
        "gpu_role": (manifest.get("resources") or {}).get("gpu_role", "none"),
        "launch": launch,
        "ready_timeout": ready_timeout,
    }
