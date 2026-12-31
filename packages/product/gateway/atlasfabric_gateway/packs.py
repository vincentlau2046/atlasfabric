# 能力包块（0.1.5 P3）：目录 + manifest 严格解析 + 状态机 + 策略。
# 桥重定义：manifest → engines.json engine spec（CAS）→ 既有引擎路由（E6）。
from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Any

from .config import _read_json, load_root, now_iso  # noqa: F401  (load_root 复用导出)
from .engines import EngineOpError

_packs_lock = threading.Lock()

CAPABILITIES = ("llm", "vl", "embedding", "rerank", "asr", "tts", "ocr")
GPU_ROLES = ("exclusive", "shared", "none")

# 平台键白名单（A-B9/D4-4；IF packs/schema.PLATFORM_KEYS 同词汇）。
# B5-14 域裁决：Mac 不支持 NInfer，NInfer=linux-* 路径；darwin-x86/探测失败
# 不在词汇内（事实不足 → unknown，不是不兼容）。
PLATFORM_KEYS = frozenset({"linux-nvidia", "linux-cpu", "darwin-arm"})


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
        _validate_entry(p)  # S5：条目层白名单/平台键/占位旗标
        validate_manifest(p.get("manifest") or {})
    return packs


# ---------- 目录条目层校验（块9 O3 S5；F-4 条目层补强） ----------

# 条目层平台键（粗粒度 OS 族——容器镜像按 OS 表达）；manifest 层 PLATFORM_KEYS
# 仍为硬件细分词汇，两层各管各的门（条目层拒装在 install handler）。
_ENTRY_ALLOWED = {"pack_id", "display_name", "summary", "tags", "capability",
                  "builtin", "risk_level", "platforms", "synthetic_placeholder",
                  "manifest"}
_ENTRY_PLATFORM_KEYS = frozenset({"linux", "darwin"})


def _validate_entry(entry: dict[str, Any]) -> None:
    if not isinstance(entry, dict):
        raise ManifestError("pack entry", "必须是对象")
    _reject_unknown(entry, _ENTRY_ALLOWED, "pack entry")
    pid = entry.get("pack_id")
    if not isinstance(pid, str) or not pid:
        raise ManifestError("pack entry.pack_id", "必须是非空字符串")
    manifest = entry.get("manifest")
    if not isinstance(manifest, dict):
        raise ManifestError("pack entry.manifest", "必须是对象")
    if manifest.get("pack_id") != pid:
        raise ManifestError("pack entry.pack_id", "与 manifest.pack_id 不一致")
    platforms = entry.get("platforms")
    if platforms is not None:
        # platforms（可选）：缺省 = 条目层不做 OS 族门禁（manifest 层仍在）
        if (not isinstance(platforms, list) or not platforms
                or not all(isinstance(p, str) and p for p in platforms)):
            raise ManifestError("pack entry.platforms", "必须是非空字符串数组")
        if len(set(platforms)) != len(platforms):
            raise ManifestError("pack entry.platforms", "平台键重复")
        unknown = set(platforms) - _ENTRY_PLATFORM_KEYS
        if unknown:
            raise ManifestError("pack entry.platforms",
                                f"{sorted(unknown)} 不在条目平台键白名单 "
                                f"{sorted(_ENTRY_PLATFORM_KEYS)} 内")
    flag = entry.get("synthetic_placeholder")
    if flag is not None and not isinstance(flag, bool):
        raise ManifestError("pack entry.synthetic_placeholder", "必须是布尔值")


# S3c-4：docker env 键文法（严格标识符，\Z 全串匹配天然拒空/含 =/NUL/
# 非 ASCII/前后空白）——直接 spec 与 manifest 派生 spec 同一边界。
_ENV_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def env_key_valid(key) -> bool:
    return isinstance(key, str) and bool(_ENV_KEY_RE.match(key))


# ---------- manifest 严格解析（AF 子集，E2；未知键任何层级拒绝） ----------

_ALLOWED = {
    "pack_id": str, "pack_version": str, "capability": str, "platforms": list,
    "model": dict, "runtime": dict, "resources": dict, "lifecycle": dict,
}
# 块9 O3 S6：model.path = 宿主权重目录原地引用（挂载不复制）；绝对路径在
# manifest 校验收敛，在场性在安装门禁 fail-closed（缺失带 cause）。
_MODEL_ALLOWED = {"id", "parameter_count_b", "path"}
# 块9 O3 S3（F-1 收编）：docker 形态放行所需字段（image/volumes/env）；
# 0.1.72 P2：新增可选 adapter（llama_cpp_metal / atlasinfer 受管适配声明）。
_RUNTIME_ALLOWED = {"engine", "launch_argv", "image", "volumes", "env", "adapter"}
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
    platforms = m.get("platforms")
    if platforms is not None:
        # platforms（可选）：缺省 None = 全平台兼容降级（AF 处置）；出现时必须
        # 非空 list[str]，键严格白名单、无重复、无 "any" 通配（IF schema §3 同规）
        if (not isinstance(platforms, list) or not platforms
                or not all(isinstance(p, str) and p for p in platforms)):
            raise ManifestError("platforms", "必须是非空字符串数组")
        if len(set(platforms)) != len(platforms):
            raise ManifestError("platforms", "平台键重复")
        unknown_plats = set(platforms) - PLATFORM_KEYS
        if unknown_plats:
            raise ManifestError("platforms",
                                f"{sorted(unknown_plats)} 不在平台键白名单 "
                                f"{sorted(PLATFORM_KEYS)} 内")
    model = m.get("model")
    if not isinstance(model, dict):
        raise ManifestError("model", "必须是对象")
    _reject_unknown(model, _MODEL_ALLOWED, "model")
    if not isinstance(model.get("id"), str) or not model["id"]:
        raise ManifestError("model.id", "必须是非空字符串")
    pcb = model.get("parameter_count_b")
    if not isinstance(pcb, (int, float)) or isinstance(pcb, bool) or pcb <= 0:
        raise ManifestError("model.parameter_count_b", "必须是正数")
    mpath = model.get("path")  # S6：可选——宿主权重目录原地引用
    if mpath is not None:
        if not isinstance(mpath, str) or not mpath:
            raise ManifestError("model.path", "必须是非空字符串")
        if not os.path.isabs(mpath):
            raise ManifestError("model.path", "必须是绝对路径")
    runtime = m.get("runtime")
    if not isinstance(runtime, dict):
        raise ManifestError("runtime", "必须是对象")
    _reject_unknown(runtime, _RUNTIME_ALLOWED, "runtime")
    if not isinstance(runtime.get("engine"), str) or not runtime["engine"]:
        raise ManifestError("runtime.engine", "必须是非空字符串")
    if runtime["engine"] == "docker":
        # 块9 O3 S3（5b T1/F-1）：容器形态——launch_argv 互斥（同 spec 层），
        # image 必填，volumes 条目 host/container 非空且 host 绝对路径
        if "launch_argv" in runtime:
            raise ManifestError("runtime.launch_argv",
                                "docker 形态与 launch_argv 互斥")
        image = runtime.get("image")
        if not isinstance(image, str) or not image:
            raise ManifestError("runtime.image", "docker 形态必须是非空字符串镜像")
        volumes = runtime.get("volumes")
        if volumes is not None:
            if not isinstance(volumes, list):
                raise ManifestError("runtime.volumes", "必须是数组")
            for i, vol in enumerate(volumes):
                if not isinstance(vol, dict):
                    raise ManifestError(f"runtime.volumes[{i}]", "必须是对象")
                host, container = vol.get("host"), vol.get("container")
                if not isinstance(host, str) or not host:
                    raise ManifestError(f"runtime.volumes[{i}].host",
                                        "必须是非空字符串")
                if not os.path.isabs(host):
                    raise ManifestError(f"runtime.volumes[{i}].host",
                                        "必须是绝对路径")
                if not isinstance(container, str) or not container:
                    raise ManifestError(f"runtime.volumes[{i}].container",
                                        "必须是非空字符串")
                if "ro" in vol and not isinstance(vol["ro"], bool):
                    raise ManifestError(f"runtime.volumes[{i}].ro",
                                        "必须是布尔值")
        env = runtime.get("env")
        if env is not None:
            if not isinstance(env, dict) or not all(
                    isinstance(k, str) and isinstance(v, str)
                    for k, v in env.items()):
                raise ManifestError("runtime.env", "必须是字符串到字符串的对象")
            bad_keys = [k for k in env if not env_key_valid(k)]
            if bad_keys:  # S3c-4 + S3d-5：键文法——不回显原始键串（日志
                # 注入/泄漏面），只报字段名 + 坏键计数 + 期望文法
                raise ManifestError(
                    "runtime.env",
                    f"{len(bad_keys)} 个键不符合 [A-Za-z_][A-Za-z0-9_]* "
                    f"文法（键内容不予回显）")
    elif runtime["engine"] == "llama_cpp_metal":
        # 0.1.72 P2：Mac 正式 Metal 原生条目——二进制与 GGUF 资产于安装时登记校验，
        # 服务端按固定安全模板组装 argv，不要求 catalog 写死本机路径。
        if "launch_argv" in runtime:
            argv = runtime.get("launch_argv")
            if (not isinstance(argv, list) or not argv
                    or not all(isinstance(a, str) and a for a in argv)):
                raise ManifestError("runtime.launch_argv", "必须是非空字符串数组")
    else:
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
    # 必填（评审 R-T9-4 收口）：内存门事实来源，缺失/不可信在校验即拒绝
    if not isinstance(peak, int) or isinstance(peak, bool) or peak <= 0:
        raise ManifestError("resources.peak_memory_mb",
                            "必须是正整数（内存门事实来源，缺失不受理）")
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
        plan = []  # (pid, rec, outcome, error)：CAS 写成功后才落账（评审 F-2——
        #            写前改内存态会让冲突后静默跳过，账本与内存态分叉）
        for pid, rec in orphans.items():
            if rec.get("status") != "removing":
                continue
            snap = rec.get("engine_spec")
            es = engines.get(pid)
            # 补充小注③（8198579476）+整体层 8205700450⑥：受管判定前置
            # ——受管对象走统一回收事务（同面同恢复），verifier 通过才
            # removed；不齐=failed+pending_reclaim 保留（R4c-b 归一）
            if mgr.is_managed_object(pid):
                from .engines import PENDING_RECLAIM_CODE
                # 推送扫描①：安装快照核先于回收路径——声明被改=failed
                # 保留（不按漂移声明回收；无声明须证据绑定运行对象）
                if es is not None and es != snap:
                    plan.append((pid, rec, "failed", None))
                    continue
                try:
                    r = mgr.managed_reclaim(pid, es or rec.get("engine_spec") or {},
                                            actor="orphan-uninstall",
                                            action="uninstall")
                except EngineOpError as exc:
                    if getattr(exc, "code", None) == PENDING_RECLAIM_CODE:
                        plan.append((pid, rec, "failed", PENDING_RECLAIM_CODE))
                        continue
                    plan.append((pid, rec, "failed", f"reclaim_error:{exc}"))
                    continue
                except Exception as exc:  # noqa: BLE001 — 面外异常=failed 留证
                    plan.append((pid, rec, "failed", f"reclaim_error:{exc!r}"))
                    continue
                if r.get("status") in ("stopped", "already_stopped"):
                    # 8207054716⑤B：卸载成功必须同时摘安装快照对应声明
                    #（与正常 stop 保声明区分——action=uninstall 已传）；
                    # removed 落账仍以 CAS 写成功为前提（下方应用序）
                    engines.pop(pid, None)
                    plan.append((pid, rec, "removed", None))
                    continue
                plan.append((pid, rec, "failed", PENDING_RECLAIM_CODE))
                continue
            if es is not None and es != snap:
                plan.append((pid, rec, "failed", None))  # 声明保留（不 pop）
                continue
            if es is not None:
                try:
                    mgr.stop(pid, es)  # 尽力停（仅 owned 生效）
                except Exception:  # noqa: BLE001 — 已停/不存在均可收敛
                    pass
                engines.pop(pid, None)
            plan.append((pid, rec, "removed", None))
        if not plan:
            break
        try:
            # 顺序：engines CAS（可抛）→ rec 落账（纯内存）→ state 落盘——
            # rec 变更必须在引擎 CAS 成功之后（否则冲突后内存态与磁盘分叉，
            # 重试轮把已改 removed 的记录跳过 = 静默不收敛，评审 F-2 同族）。
            if engines != view["engines"]:
                config.write_engines(root, engines, view["revision"])
            for pid, rec, outcome, error in plan:
                rec["status"] = outcome
                rec["stage"] = outcome
                if outcome == "failed":
                    rec["error"] = error or "engine_modified_since_install"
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


def _nvidia_state() -> str:
    """统一探测入口（K02 单源，本地推理 P1）：host_facts 画像派生——
    ok+有卡→"nvidia"、ok+无卡→"none"、画像不可用→"unknown"（IF
    platform.pack_probe 纪律同构：失败=unknown 不抛不猜；原独立
    nvidia-smi -L 探测退场，行为语义见 test_packs/test_deploy_wizard）。"""
    from . import device as device_mod
    facts = device_mod.host_facts()
    # signal 驱动映射（增量票 8176462286②）：present → "nvidia"（ holders
    # 失败不翻转平台事实——占用未知归租约/发射面）；确定性无卡（none）与
    # 工具缺失（no_tool）→ "none"（CPU-only 包基线放行——包选择信号，不证
    # 明物理无卡、不用于资源分配/回收）；探测失败才 "unknown"（409 面）。
    return {"present": "nvidia", "none": "none",
            "no_tool": "none"}.get(facts.get("gpu_signal"), "unknown")


def detect_platform(*, os_name: str | None = None, arch: str | None = None,
                    nvidia_state: str | None = None) -> str:
    """本机平台键（PLATFORM_KEYS 词汇；IF platform.pack_probe.platform_key
    同构）。事实不足一律 "unknown"——保守，不猜。注入参数仅供测试。"""
    import platform as _pyplatform
    os_resolved = (os_name if os_name is not None
                   else _pyplatform.system().lower())
    arch_resolved = (arch if arch is not None
                     else _pyplatform.machine().lower())
    if os_resolved == "darwin":
        return "darwin-arm" if arch_resolved in ("arm64", "aarch64") else "unknown"
    if os_resolved == "linux":
        state = nvidia_state if nvidia_state is not None else _nvidia_state()
        if state == "unknown":
            return "unknown"
        return "linux-nvidia" if state == "nvidia" else "linux-cpu"
    return "unknown"  # Windows / 其他 OS：事实不足（不猜）


def detect_total_memory_mb(*, os_name: str | None = None,
                           sysctl_run=None) -> int | None:
    """物理总内存有界探测（MB）；失败返回 None = 事实不足，绝不猜（评审
    R-T9-4：上游 admit 接 fail-closed resource_unknown）。darwin 走
    `sysctl hw.memsize`（有界 3s），linux 走 sysconf 物理页换算；其余 OS
    与任何异常一律 None。注入参数仅供测试。"""
    import platform as _pyplatform
    import subprocess
    os_resolved = os_name if os_name is not None else _pyplatform.system().lower()
    try:
        if os_resolved == "darwin":
            run = sysctl_run or subprocess.run
            r = run(["sysctl", "-n", "hw.memsize"], capture_output=True,
                    text=True, timeout=3)
            if getattr(r, "returncode", 1) != 0:
                return None
            value = int((r.stdout or "").strip() or 0)
            return value // (1024 * 1024) or None
        page = os.sysconf("SC_PAGE_SIZE")
        pages = os.sysconf("SC_PHYS_PAGES")
        return (page * pages) // (1024 * 1024) or None
    except Exception:  # noqa: BLE001 — 探测失败 = 事实不足（不抛不猜）
        return None


def admit(manifest: dict[str, Any], policy: dict[str, int],
          disk_free_mb: int, *, platform: str = "unknown",
          total_memory_mb: int | None = None) -> dict[str, Any]:
    """三维准入（平台 > 参数/内存 > 磁盘；A-B9/A-B10）。

    返回 {"allowed": bool, "decision": dict | None, "warnings": list}：
    decision 是拒绝载荷（{"dimension","reason","message"}，platform 维 → 409、
    resources 维 → 422）；warnings 是降级放行的 fail-visible 告警（同形）——
    调用方负责发诊断事件。内存门 fail-closed（评审 R-T9-4）：峰值/物理内存
    缺事实 → resource_unknown 拒绝，不放行不启 worker。
    """
    resources = manifest.get("resources") or {}
    model = manifest.get("model") or {}
    decision: dict[str, Any] | None = None
    warnings: list[dict[str, Any]] = []
    # 平台维（优先级最高，IF 平台>隔离>资源）：有声明 = 三态判定（声明键
    # 白名单已在 manifest 校验收敛）；无声明 = AF 处置降级放行 + 告警
    # （与 IF「缺事实=unknown 不放行」的基线差异在案 B5-14，否则 builtin
    # stub 条目装不上；告警不因本机键不可核验而消失）。
    platforms = manifest.get("platforms")
    if not platforms:
        warnings.append({"dimension": "platform", "reason": "platform_undeclared",
                         "message": f"manifest 未声明 platforms，按全平台兼容"
                                    f"降级放行（本机 {platform}）"})
    elif platform not in PLATFORM_KEYS:
        decision = {"dimension": "platform", "reason": "platform_unverified",
                    "message": f"本机平台事实不足（{platform}），无法核验包声明"
                               f"平台 {sorted(platforms)}，拒绝安装"}
    elif platform not in platforms:
        decision = {"dimension": "platform", "reason": "platform_mismatch",
                    "message": f"本机平台 {platform} 不在包声明平台 "
                               f"{sorted(platforms)} 内"}
    # 参数门：仅对话类 llm/vl（基线 IF 同构；其余能力型不设参数门槛）
    if decision is None and manifest.get("capability") in _PARAM_GATED:
        pcb = model.get("parameter_count_b", 0)
        if pcb > policy["max_model_parameters_b"]:
            decision = {"dimension": "resources", "reason": "model_too_large",
                        "message": f"模型参数量 {pcb}B 超过策略上限 "
                                   f"{policy['max_model_parameters_b']}B"}
    # 内存门（评审 R-T9-4 收口，fail-closed）：声明峰值对照物理可用预算
    # available = max(0, 物理总内存 − system_reserved_memory_mb)；峰值缺失/
    # 不可信或物理内存探测失败 → resource_unknown 拒绝（IF 缺遥测不放行
    # 同语义），不放行、不启 worker。
    if decision is None:
        peak = resources.get("peak_memory_mb")
        total = (total_memory_mb if total_memory_mb is not None
                 else detect_total_memory_mb())
        if not isinstance(peak, (int, float)) or isinstance(peak, bool) \
                or total is None:
            decision = {"dimension": "resources", "reason": "resource_unknown",
                        "message": "内存事实缺失（manifest.peak_memory_mb 未声明"
                                   "或本机物理内存探测失败），拒绝安装"}
        else:
            available_mb = max(0, total - policy["system_reserved_memory_mb"])
            if peak > available_mb:
                decision = {"dimension": "resources", "reason": "insufficient_memory",
                            "message": f"声明峰值内存 {peak}MB 超过可用预算 "
                                       f"{available_mb}MB（物理 {total}MB − 保留 "
                                       f"{policy['system_reserved_memory_mb']}MB）"}
    # 磁盘门：全能力型
    if decision is None and resources.get("disk_mb", 0) > disk_free_mb:
        decision = {"dimension": "resources", "reason": "insufficient_disk",
                    "message": f"磁盘剩余 {disk_free_mb}MB 不足（需 {resources.get('disk_mb')}MB）"}
    return {"allowed": decision is None, "decision": decision,
            "warnings": warnings}


# ---------- 引擎 spec 生成（E6 桥；端口/argv 由调用方解析注入） ----------

def build_engine_spec(manifest: dict[str, Any], *, engine_id: str, port: int,
                      argv: list[str] | None = None, ready_timeout: int = 10,
                      image_override: str | None = None,
                      synthetic_placeholder: bool = False) -> dict[str, Any]:
    runtime = manifest.get("runtime") or {}
    if runtime.get("engine") == "docker":
        # 块9 O3 S5：容器形态 spec——image 取 override 优先（R-O3-2：真镜像
        # 走安装请求，catalog 公开文件永不写真名/永不回写）。S3b-2：manifest
        # env 通道随桥携带，边界由 install worker 的 _validate_engines 同一
        # 校验收口（保护键拒绝）。S3b-3：占位条目旗标随桥落 spec——发射期
        # 据此加 --pull=never（合成镜像永不外拉公共 registry）。
        spec: dict[str, Any] = {
            "type": "docker",
            "image": image_override or runtime.get("image"),
            "models": [(manifest.get("model") or {}).get("id")],
            "port": port,
            "gpu_role": (manifest.get("resources") or {}).get("gpu_role", "none"),
            "ready_timeout": ready_timeout,
        }
        if runtime.get("env"):
            spec["env"] = dict(runtime["env"])
        # 块9 O3 S6（B5-17）：原地模型引用——manifest 声明的宿主权重目录只读
        # 挂载进容器（不复制权重）；runtime.volumes 一并随桥携带（spec 层同一
        # 校验器复查 host 绝对路径与 denylist）。容器挂点 = /models/<model-id>。
        model = manifest.get("model") or {}
        volumes = [dict(v) for v in (runtime.get("volumes") or [])]
        mpath = model.get("path")
        if isinstance(mpath, str) and mpath:
            volumes.append({"host": mpath,
                            "container": f"/models/{model.get('id') or 'model'}",
                            "ro": True})
        if volumes:
            spec["volumes"] = volumes
        if synthetic_placeholder:
            spec["synthetic_placeholder"] = True
            # S3e-2(a)：no-pull 政策持久化——旧 spec 缺旗标/镜像换名仍受保护
            spec["pull_policy"] = "never"
        return spec
    return {
        "type": "generic",
        "models": [(manifest.get("model") or {}).get("id")],
        "port": port,
        "gpu_role": (manifest.get("resources") or {}).get("gpu_role", "none"),
        "launch": {"argv": argv},
        "ready_timeout": ready_timeout,
    }
