# 能力包块（0.1.5 P3）：目录 + manifest 严格解析 + 状态机 + 策略。
# 桥重定义：manifest → engines.json engine spec（CAS）→ 既有引擎路由（E6）。
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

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
_RESOURCES_ALLOWED = {"gpu_role", "disk_mb", "peak_memory_mb"}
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
    _reject_unknown(runtime, _RUNTIME_ALLOWED, "runtime")
    if not isinstance(runtime.get("engine"), str) or not runtime["engine"]:
        raise ManifestError("runtime.engine", "必须是非空字符串")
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
    peak = resources.get("peak_memory_mb")
    if peak is not None and (not isinstance(peak, int) or isinstance(peak, bool)
                             or peak <= 0):
        raise ManifestError("resources.peak_memory_mb", "必须是正整数")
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


def converge_orphan_uninstalls(root: Path, mgr) -> list[str]:
    """块5a T3：网关重启后 stage=removing 的记录无 worker（worker 随进程亡）——
    孤儿账本若不收敛，数据面永久 503 pack_uninstalling。reconcile 显式收敛：
    停-if-owned → snap 相同摘声明 → 记录 removed；声明被外部改 → 收敛 failed
    保留现场（与卸载器同一所有权守卫）。"""
    from . import config
    actions: list[str] = []
    state = read_state(root)["packs"]
    orphans = {pid: rec for pid, rec in state.items()
               if rec.get("status") == "removing"}
    if not orphans:
        return actions
    for _ in range(3):
        view = config.read_engines(root)
        engines = dict(view["engines"])
        plan = []  # (pid, rec, outcome)：CAS 写成功后才落账（评审 F-2——
        #            写前改内存态会让冲突后静默跳过，账本与内存态分叉）
        for pid, rec in orphans.items():
            if rec.get("status") != "removing":
                continue
            snap = rec.get("engine_spec")
            es = engines.get(pid)
            if es is not None and es != snap:
                plan.append((pid, rec, "failed"))   # 声明保留（不 pop）
                continue
            if es is not None:
                try:
                    mgr.stop(pid, es)  # 尽力停（仅 owned 生效）
                except Exception:  # noqa: BLE001 — 已停/不存在均可收敛
                    pass
                engines.pop(pid, None)
            plan.append((pid, rec, "removed"))
        if not plan:
            break
        try:
            # 顺序：engines CAS（可抛）→ rec 落账（纯内存）→ state 落盘——
            # rec 变更必须在引擎 CAS 成功之后（否则冲突后内存态与磁盘分叉，
            # 重试轮把已改 removed 的记录跳过 = 静默不收敛，评审 F-2 同族）。
            if engines != view["engines"]:
                config.write_engines(root, engines, view["revision"])
            for pid, rec, outcome in plan:
                rec["status"] = outcome
                rec["stage"] = outcome
                if outcome == "failed":
                    rec["error"] = "engine_modified_since_install"
                actions.append(f"pack {pid}: orphan uninstall converged "
                               f"to {outcome}")
            write_state(root, state)
            break
        except config.RevisionConflict:
            continue  # CAS 争用：对下个 revision 重分析（rec 未脏，可重试）
    else:
        # 评审 F-2：CAS 耗尽 ≠ 已收敛——静默返回会让「没收敛成功」不可见
        #（reconcile 仍 200、数据面继续 503）。显式留痕，不新增错误码。
        for pid, rec in orphans.items():
            if rec.get("status") == "removing":
                actions.append(f"pack {pid}: converge_incomplete "
                               "(config CAS contention)")
    return actions


def active_record(root: Path, pack_id: str) -> dict[str, Any] | None:
    """已装或在装（409 判据）：removed/failed 终态不算（failed 行重装即恢复）。"""
    rec = read_state(root)["packs"].get(pack_id)
    if rec and rec.get("status") not in ("removed", "failed"):
        return rec
    return None


# ---------- 策略（data/packs-policy.json，E8） ----------
# A-B10（D4-5）对齐 IF packs/policy.py：默认 4B/8192MiB；下限 1（4B 可达，
# 旧默认 65536B 在 [1024,65536] 内不可达致参数门形同虚设）；上限保留 AF 自有区间。

POLICY_MIN, POLICY_MAX = 1, 65536
POLICY_DEFAULT = {"max_model_parameters_b": 4, "system_reserved_memory_mb": 8192}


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


# ---------- 准入（E5：平台 + 参数/内存/磁盘维；隔离/沙箱维在案裁剪 D4-6/D4-7） ----------

# 参数门仅对话类能力（IF packs/policy.check_param_gate 同构：llm/vl；
# ASR/TTS/Embedding/Rerank/OCR 按内存门，不设参数门槛）
_PARAM_GATED = ("llm", "vl")


def admit(manifest: dict[str, Any], policy: dict[str, int],
          disk_free_mb: int, *, platform: str = "unknown") -> dict[str, Any]:
    """三维准入（平台 > 参数/内存 > 磁盘；A-B9/A-B10）。

    返回 {"allowed": bool, "decision": dict | None, "warnings": list}：
    decision 是拒绝载荷（{"dimension","reason","message"}，platform 维 → 409、
    resources 维 → 422）；warnings 是降级放行的 fail-visible 告警（同形）——
    调用方负责发诊断事件，缺事实不静默（B5-14 处置）。
    """
    resources = manifest.get("resources") or {}
    model = manifest.get("model") or {}
    decision: dict[str, Any] | None = None
    warnings: list[dict[str, Any]] = []
    # 参数门：仅对话类 llm/vl（基线 IF 同构；其余能力型不设参数门槛）
    if manifest.get("capability") in _PARAM_GATED:
        pcb = model.get("parameter_count_b", 0)
        if pcb > policy["max_model_parameters_b"]:
            decision = {"dimension": "resources", "reason": "model_too_large",
                        "message": f"模型参数量 {pcb}B 超过策略上限 "
                                   f"{policy['max_model_parameters_b']}B"}
    # 内存门：声明峰值内存对照策略保留内存（IF _resource_dim 同构）；
    # 未声明 = 缺事实 → 降级放行 + 告警（AF 处置：无遥测管道，与 IF
    # resource_unknown 拒绝的基线差异在案 B5-14）
    if decision is None:
        peak = resources.get("peak_memory_mb")
        if peak is not None:
            if peak > policy["system_reserved_memory_mb"]:
                decision = {"dimension": "resources", "reason": "insufficient_memory",
                            "message": f"声明峰值内存 {peak}MB 超过策略保留内存 "
                                       f"{policy['system_reserved_memory_mb']}MB"}
        else:
            warnings.append({"dimension": "resources", "reason": "resource_unknown",
                             "message": "manifest 未声明 peak_memory_mb，"
                                        "内存门缺事实，降级放行"})
    # 磁盘门：全能力型
    if decision is None and resources.get("disk_mb", 0) > disk_free_mb:
        decision = {"dimension": "resources", "reason": "insufficient_disk",
                    "message": f"磁盘剩余 {disk_free_mb}MB 不足（需 {resources.get('disk_mb')}MB）"}
    return {"allowed": decision is None, "decision": decision,
            "warnings": warnings}


# ---------- 引擎 spec 生成（E6 桥；端口/argv 由调用方解析注入） ----------

def build_engine_spec(manifest: dict[str, Any], *, engine_id: str, port: int,
                      argv: list[str], ready_timeout: int = 10) -> dict[str, Any]:
    return {
        "type": "generic",
        "models": [(manifest.get("model") or {}).get("id")],
        "port": port,
        "gpu_role": (manifest.get("resources") or {}).get("gpu_role", "none"),
        "launch": {"argv": argv},
        "ready_timeout": ready_timeout,
    }
