# 配置服务（实施计划 Task 2）：CAS 修订、原子写、fail-closed、环境隔离。
# 0.1.9 A1 schema 分层：profiles.json（可携带：kind/models/credential_ref/ingress/enabled/source/note）
# ⨝ bindings.json（机器绑定：openai_base_url/anthropic_base_url?/host_scope），
# 凭据值只存 secrets/<ref>（0600）；0.1.7 旧 upstreams.json 首启自动拆分（原文件改名 .bak）。
# 端点与接入是两个概念：bindings 是上游事实（原生说什么协议），ingress 是接入端声明（不推导）。
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import threading
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping


class ConfigError(Exception):
    """用户可读的配置层错误（含损坏、半写、非法形态）。"""


class SecretTemplateError(ConfigError, ValueError):
    """H1（0.1.31 D4/C3）：secrets 值含 ${ 模板形态（IF 代模板串非密值，
    AF 不解析，入 secrets 必假红）。ConfigError+ValueError 双谱——两写口
    管理面既有映射均可接；专用 400 invalid_secret_template 由调用面精判。"""


class RevisionConflict(ConfigError):
    def __init__(self, current_revision: int):
        self.current_revision = current_revision
        super().__init__(f"revision conflict: expected其它版本, 当前 {current_revision}")


def resolve_root(
    explicit: str | None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """数据根解析：--root > ATLASFABRIC_HOME > (Windows: %LOCALAPPDATA%\\AtlasFabric | Unix: ~/.atlasfabric)。
    旧 InferFabric 环境变量（IFF_*/MACFABRIC_*/IFF_DATA_DIR）一律不参与解析。"""
    if explicit:
        return Path(explicit)
    env = env if env is not None else os.environ
    af_home = env.get("ATLASFABRIC_HOME")
    if af_home:
        return Path(af_home)
    if home is None and sys.platform == "win32":
        local_app = (env.get("LOCALAPPDATA") or "").strip()
        if local_app:
            return Path(local_app) / "AtlasFabric"
        return Path.home() / "AppData" / "Local" / "AtlasFabric"
    home = home if home is not None else Path(env.get("HOME", str(Path.home())))
    return home / ".atlasfabric"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _restrict_new_windows_acl(path: Path) -> None:
    if sys.platform != "win32":
        return
    from . import win_platform
    win_platform.restrict_path_acl(path)


def _ensure_layout(root: Path) -> None:
    """目录骨架：config/data/logs 常规位；secrets 0700（凭据域，仅属主可入）。

    Task 8（A3）：从 load_root 提出——init 是纯文件脚手架，只建骨架不触发
    0.1.7 迁移（迁移归网关启动，持锁执行）。
    自动评审（MacF1 修复批次）#1：全骨架 0700 不随 umask 松动——请求日志/
    配置属隐私面，默认仅属主可入；存量目录不回溯收紧（exist_ok 不 chmod，
    与 0.1.8 语义一致）。Windows 新建敏感子目录自动收紧当前用户 + SYSTEM ACL。"""
    for d in (root, root / "config", root / "data", root / "logs", root / "secrets"):
        existed = d.exists()
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not existed:
            _restrict_new_windows_acl(d)


def load_root(root: Path) -> None:
    """创建目录结构并校验既有配置可解析——损坏即 fail-closed，不以空配置启动。

    0.1.9 首启：检测 0.1.7 旧 upstreams.json 即自动拆分为 profiles+bindings+secrets
    （原文件改名 .bak 保留，回滚 0.1.7 恢复 .bak 即旧读路径成立）。"""
    _ensure_layout(root)
    migrate_legacy_upstreams(root)
    migrate_legacy_keys(root)
    for name in ("upstreams.json", "profiles.json", "bindings.json",
                 "keys.json", "engines.json", "cloud.json", "security.json",
                 "health.json"):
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
        if mode == 0o600:
            _restrict_new_windows_acl(tmp)
        os.replace(tmp, path)
        if mode == 0o600:
            _restrict_new_windows_acl(path)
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
        _record_integrity(path, domain, current_rev + 1, next_body)
        return current_rev + 1


# ---------- T8 外部变更识别：写基线（config/.integrity.json）+ 诊断 ----------
# 每次 CAS 写成功后按域记录 {revision, digest}（digest = 内容体规范 JSON 的
# sha256）。诊断状态（GET /admin/config/version 的 integrity 字段）：
#   ok                  — 内容与基线一致（全部经管理 API 落盘）
#   unknown             — 无基线可核（新根 / 升级前存量 / 基线不可读 / 文件未部署）
#   external_versioned  — 文件 revision 相对基线移动（合法外部原子替换：可识别）
#   external_unversioned— revision 未动而内容摘要不符（坏候选：手改未带版本）
#   corrupted           — 文件存在但读取/解析失败（fail-closed 已挡读取，此处只诊断）


def _integrity_path_for(domain_dir: Path) -> Path:
    return domain_dir / ".integrity.json"


def _content_digest(body: Any) -> str:
    canon = json.dumps(body, sort_keys=True, ensure_ascii=False,
                       separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def _record_integrity(path: Path, domain: str, revision: int, body: Any) -> None:
    """CAS 写成功 → 更新该域写基线。基线更新失败不回滚域写（域已落盘为事实，
    诊断退化为 unknown 不阻断提交）；基线只是诊断材料，不是第二事实源。"""
    try:
        side = _integrity_path_for(path.parent)
        base: dict[str, Any] = {}
        if side.exists():
            data = _read_json(side)
            if isinstance(data, dict):
                base = data
        base[domain] = {"revision": revision, "digest": _content_digest(body)}
        _atomic_write(side, base)
    except (OSError, ValueError, KeyError):
        pass  # noqa: 基线只服务诊断，失败可接受（见 docstring）


def read_integrity(root: Path) -> dict[str, str]:
    """逐域诊断外部直改（T8）。任何失败都落为可诊断状态而非抛出——版本端点
    必须始终可用（它是诊断面）。engines 一并覆盖（同一外部直改边界）。"""
    out: dict[str, str] = {}
    side = _integrity_path_for(root / "config")
    base: dict[str, Any] = {}
    if side.exists():
        try:
            data = _read_json(side)
            if isinstance(data, dict):
                base = data
        except (OSError, ValueError, KeyError):
            base = {}  # 基线不可读 → 无基线可核
    domains: dict[str, tuple[Path, Any]] = {
        "profiles": (profiles_path(root), read_profiles),
        "bindings": (bindings_path(root), read_bindings),
        "keys": (keys_path(root), read_keys),
        "engines": (engines_path(root), read_engines),
        # 块3 T6b（0.1.13 批 S4）：云域诊断——云写经 _cas_write 侧车基线已
        # 自动记录；云提交自有指纹 CAS（写门禁不扩展，Ruling B3-2）。
        "cloud": (cloud_path(root), _read_cloud_view),
        # 块4 T2：pools 域诊断（CAS 写入侧车自动记录，同三域机制）。
        "pools": (pools_path(root), read_pools),
    }
    for domain, (path, read) in domains.items():
        if not path.exists():
            out[domain] = "unknown"  # 未部署 / 无基线可核
            continue
        try:
            view = read(root)
        except Exception:  # noqa: BLE001 — 损坏必须可诊断而非炸掉诊断面
            out[domain] = "corrupted"
            continue
        rec = base.get(domain)
        if not (isinstance(rec, dict) and isinstance(rec.get("revision"), int)
                and isinstance(rec.get("digest"), str)):
            out[domain] = "unknown"
            continue
        if int(view["revision"]) != rec["revision"]:
            out[domain] = "external_versioned"  # revision 动了 = 带版本的外部改动
        elif _content_digest(view[domain]) != rec["digest"]:
            out[domain] = "external_unversioned"  # 内容变、revision 未变 = 坏候选
        else:
            out[domain] = "ok"
    return out


def _read_cloud_view(root: Path) -> dict[str, Any]:
    """cloud 域视图（integrity 诊断用；与 cloud.read_cloud 同形，避免环导入）。"""
    path = cloud_path(root)
    if not path.exists():
        return {"revision": 0, "cloud": {}}
    data = _read_json(path)
    return {"revision": int(data.get("revision", 0)), "cloud": data.get("cloud", {})}


def upstreams_path(root: Path) -> Path:
    """0.1.7 旧 upstreams.json 的路径（迁移后为 .bak；新代码不读写此文件）。"""
    return root / "config" / "upstreams.json"


# ---------- A1 schema 分层：profiles（可携带）⨝ bindings（机器绑定）----------

def profiles_path(root: Path) -> Path:
    return root / "config" / "profiles.json"


def bindings_path(root: Path) -> Path:
    return root / "config" / "bindings.json"


def read_profiles(root: Path) -> dict[str, Any]:
    path = profiles_path(root)
    if not path.exists():
        return {"revision": 0, "profiles": {}}
    data = _read_json(path)
    return {"revision": int(data.get("revision", 0)), "profiles": data.get("profiles", {})}


def read_bindings(root: Path) -> dict[str, Any]:
    path = bindings_path(root)
    if not path.exists():
        return {"revision": 0, "bindings": {}}
    data = _read_json(path)
    return {"revision": int(data.get("revision", 0)), "bindings": data.get("bindings", {})}


def write_profiles(root: Path, next_map: dict[str, Any], expected_revision: int) -> int:
    # profiles 不含凭据明文（credential_ref 只是引用名）；0600 与既有配置同级
    return _cas_write(profiles_path(root), "profiles", "profiles", next_map, expected_revision, mode=0o600)


def write_bindings(root: Path, next_map: dict[str, Any], expected_revision: int) -> int:
    return _cas_write(bindings_path(root), "bindings", "bindings", next_map, expected_revision, mode=0o600)


# ---------- pools 域（块4 独立模型池，定稿方案 R1/D3/D5/D6 + 评审 I3） ----------

_POOL_LOCATIONS = {"local", "cloud"}  # IF 二值位置模型（config.py VALID_LOCATIONS）


def pools_path(root: Path) -> Path:
    return root / "config" / "pools.json"


def read_pools(root: Path) -> dict[str, Any]:
    path = pools_path(root)
    if not path.exists():
        return {"revision": 0, "pools": {}}
    data = _read_json(path)
    return {"revision": int(data.get("revision", 0)), "pools": data.get("pools", {})}


def write_pools(root: Path, next_map: dict[str, Any], expected_revision: int) -> int:
    # pools 不含凭据明文（候选只引用 engine/cloud 名，不内嵌凭据）；与 bindings 同级 0600
    return _cas_write(pools_path(root), "pools", "pools", next_map, expected_revision, mode=0o600)


class PoolsValidationError(ValueError):
    """块4 R1：pools 域校验失败（fail-closed 拒收）；issues 逐条带诊断说明。"""

    def __init__(self, issues: list[str]):
        self.issues = issues
        super().__init__("; ".join(issues))


def _is_ns_int(value) -> bool:
    # 严格类型纪律（IF 同构）：bool 是 int 子类必须排除；拒字符串强转
    return isinstance(value, int) and not isinstance(value, bool)


def validate_pools(next_map: dict[str, Any]) -> dict[str, Any]:
    """块4 T1：pools 域全量校验 + 规范化。返回规范化 map（legacy `priority`
    策略归一为 priority_failover、deadline_ms 缺省 60000、空候选强制 disabled、
    候选按 priority 升序、未知字段 round-trip 保留——A03 行原则）；失败抛
    PoolsValidationError（issues 逐条）。候选 id 全局唯一（跨池）、priority 池内
    唯一、候选目标禁 `fabric-` 前缀（池名空间保留，评审 I3 同源）。"""
    issues: list[str] = []
    if not isinstance(next_map, dict):
        raise PoolsValidationError(["pools must be an object"])
    out: dict[str, Any] = {}
    seen_ids: dict[str, str] = {}
    for name, pool in next_map.items():
        if not isinstance(name, str) or not name or "/" in name:
            issues.append(f"{name!r}: 池名非法（非空字符串且禁 /）")
            continue
        if not (isinstance(name, str) and name.startswith("fabric-")):
            # 评审 F-2：数据面只路由 fabric-*（D5），/v1/models 源 4 按池名
            # 列出——非前缀池名会广告不可路由模型（发现面与路由面不自洽）
            issues.append(f"{name!r}: 池名必须以 fabric- 起头（数据面路由约定）")
            continue
        if not isinstance(pool, dict):
            issues.append(f"{name}: pool must be an object")
            continue
        enabled = pool.get("enabled")
        if not isinstance(enabled, bool):
            issues.append(f"{name}: enabled 必须为 bool（拒字符串强转）")
            continue
        strategy = pool.get("strategy")
        if strategy == "priority":  # legacy 归一化（IF 旧称，记录在案）
            strategy = "priority_failover"
        if strategy not in ("priority_failover", "first_only"):
            issues.append(f"{name}: strategy 必须为 priority_failover|first_only"
                          "（legacy priority 自动归一）")
            continue
        locs = pool.get("allowed_locations")
        if not (isinstance(locs, list) and locs
                and all(isinstance(x, str) and x for x in locs)):
            issues.append(f"{name}: allowed_locations 必须为非空字符串列表")
            continue
        if any(x not in _POOL_LOCATIONS for x in locs):
            issues.append(f"{name}: allowed_locations 取值限 "
                          f"{sorted(_POOL_LOCATIONS)}（IF 二值位置模型）")
            continue
        cross = pool.get("allow_cross_location")
        if not isinstance(cross, bool):
            issues.append(f"{name}: allow_cross_location 必须为 bool")
            continue
        if cross and not {"local", "cloud"} <= set(locs):
            issues.append(f"{name}: allow_cross_location=true 须 allowed_locations "
                          "同时含 local 与 cloud（IF config.py:279 同则）")
            continue
        if pool.get("accept_declared") is False:
            # N4：AF 证据机制简化为配置面可服务性，五态/开关不移植——
            # 显式 400 拒绝（fail-closed），不静默 noop
            issues.append(f"{name}: accept_declared=false 不支持（N4 简化裁决）")
            continue
        max_attempts = pool.get("max_attempts")
        if not _is_ns_int(max_attempts) or not 1 <= max_attempts <= 10:
            issues.append(f"{name}: max_attempts 必须为 int 1..10（拒 bool/字符串强转）")
            continue
        deadline = pool.get("deadline_ms", 60000)
        if not _is_ns_int(deadline) or not 1000 <= deadline <= 300000:
            issues.append(f"{name}: deadline_ms 必须为 int 1000..300000")
            continue
        candidates = pool.get("candidates")
        if not isinstance(candidates, list):
            issues.append(f"{name}: candidates 必须为列表")
            continue
        norm_cands: list[dict[str, Any]] = []
        seen_priority: set[int] = set()
        for cand in candidates:
            if not isinstance(cand, dict):
                issues.append(f"{name}: candidate must be an object")
                continue
            cid = cand.get("id")
            if not isinstance(cid, str) or not cid:
                issues.append(f"{name}: 候选 id 必须为非空字符串")
                continue
            if cid in seen_ids:
                issues.append(f"{name}: 候选 id 全局唯一冲突：{cid} 已属池 {seen_ids[cid]}")
                continue
            priority = cand.get("priority")
            if not _is_ns_int(priority):
                issues.append(f"{name}: 候选 {cid} priority 必须为 int（拒 bool/字符串强转）")
                continue
            if priority in seen_priority:
                issues.append(f"{name}: 候选 {cid} priority 池内唯一冲突：{priority}")
                continue
            kind = cand.get("kind")
            if kind == "local":
                model_name = cand.get("model_name")
                if not isinstance(model_name, str) or not model_name:
                    issues.append(f"{name}: local 候选 {cid} 须 model_name")
                    continue
                if model_name.startswith("fabric-"):
                    issues.append(f"{name}: 候选 {cid} 目标禁 fabric- 前缀（池名空间保留）")
                    continue
                norm_cand = {"id": cid, "priority": priority,
                             "kind": "local", "model_name": model_name}
            elif kind == "cloud":
                provider = cand.get("provider")
                model_id = cand.get("model_id")
                if not isinstance(provider, str) or not provider:
                    issues.append(f"{name}: cloud 候选 {cid} 须 provider")
                    continue
                if not isinstance(model_id, str) or not model_id:
                    issues.append(f"{name}: cloud 候选 {cid} 须 model_id")
                    continue
                if model_id.startswith("fabric-"):
                    issues.append(f"{name}: 候选 {cid} 目标禁 fabric- 前缀（池名空间保留）")
                    continue
                norm_cand = {"id": cid, "priority": priority, "kind": "cloud",
                             "provider": provider, "model_id": model_id}
            elif kind == "profile":
                # 块7 O1 S5（D4 对等源，#92 §2.2.2）：profiles∘bindings 远程源
                # 进池候选——fingerprint=profile:<id>（S3 双指纹衔接，
                # pools.build_candidates_view）；候选目标禁 fabric- 前缀同前。
                pid_ref = cand.get("profile")
                model = cand.get("model")
                if not isinstance(pid_ref, str) or not pid_ref:
                    issues.append(f"{name}: profile 候选 {cid} 须 profile")
                    continue
                if not isinstance(model, str) or not model:
                    issues.append(f"{name}: profile 候选 {cid} 须 model")
                    continue
                if model.startswith("fabric-"):
                    issues.append(f"{name}: 候选 {cid} 目标禁 fabric- 前缀（池名空间保留）")
                    continue
                norm_cand = {"id": cid, "priority": priority, "kind": "profile",
                             "profile": pid_ref, "model": model}
            else:
                issues.append(f"{name}: 候选 {cid} kind 必须为 local|cloud|profile")
                continue
            # MP06①（#133 裁决）：候选级 enabled 透传（缺省=启用；旧配置无字段
            # 语义不变；非 bool 拒写——网关侧排除语义的字段落盘点）
            if "enabled" in cand:
                if not isinstance(cand["enabled"], bool):
                    issues.append(f"{name}: 候选 {cid} enabled 必须为 bool")
                    continue
                norm_cand["enabled"] = cand["enabled"]
            seen_ids[cid] = name
            seen_priority.add(priority)
            norm_cands.append(norm_cand)
        if issues:
            continue  # 已有 issue：不再产出该池（整体 raise）
        if len(norm_cands) > max_attempts:
            # A-PS6（fabric-max 事故 2026-11-21 修复同构，IF
            # config.py@35aeb10:298-309；池 SDD R1；2026-11-24 用户裁决：
            # 不得绑定配置迁移）——max_attempts < 候选数 = 后续候选结构性
            # 不可达（同目标重试还会进一步挤压首试槽位）：写侧归一自动扩展
            # 有效槽位到全覆盖；磁盘存量由 run_attempts 生效路径兜底，数据面
            # 发射诊断事件（本函数无事件面）。
            max_attempts = len(norm_cands)
        merged = dict(pool)  # 未知字段 round-trip 保留（A03 行原则）
        merged.update({"enabled": enabled and bool(norm_cands),
                       "strategy": strategy,
                       "allowed_locations": locs,
                       "allow_cross_location": cross,
                       "max_attempts": max_attempts,
                       "deadline_ms": deadline,
                       "candidates": sorted(norm_cands, key=lambda c: c["priority"])})
        out[name] = merged
    if issues:
        raise PoolsValidationError(issues)
    return out


# ---------- secrets 相对名存取（A2：凭据明文只存在 secrets/，0600）----------

_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def secret_ref_valid(ref: str) -> bool:
    """secrets 相对名：1–3 段安全段（无 ..、无绝对路径、无空段）。"""
    if not isinstance(ref, str) or not ref or len(ref) > 200:
        return False
    parts = ref.split("/")
    if len(parts) > 3:
        return False
    return all(_SAFE_SEGMENT.match(seg) for seg in parts)


def profile_id_valid(pid: str) -> bool:
    """profile/binding id：单安全段（比 secrets 相对名更严——id 不得含路径分隔）。"""
    return isinstance(pid, str) and bool(_SAFE_SEGMENT.match(pid))


def case_collisions(ids) -> list[str]:
    """重复/大小写歧义 id 列表：精确重复或 lower 后互撞的 id（不区分大小写
    文件系统上会共写同一 secrets 槽位，静默交叉覆写凭据）——写路径一律
    fail-closed 拒收。终审 C1：精确重复同样共写一槽（后写值胜、各条目保留
    自身 enabled 元数据 → disabled 凭据借 enabled 条目复活，fail-open）。"""
    seen: dict[str, str] = {}
    dups: list[str] = []
    for i in ids:
        if not isinstance(i, str):
            continue
        k = i.lower()
        if k in seen and i not in dups:
            dups.append(i)
        seen.setdefault(k, i)
    return dups


def scan_template_secrets(values: dict[str, str]) -> list[str]:
    """H1（0.1.31 D4/C3）预检：返回值含 ${ 模板形态的键名列表。PUT 多值
    面在 CAS 前整批拒收用（写入中途拒收会留「已提交无键」态）；单值面
    直接由 write_secret/secrets_set 的门兜底。"""
    return [k for k, v in values.items()
            if isinstance(v, str) and "${" in v]


def write_secret(root: Path, ref: str, value: str) -> None:
    if not secret_ref_valid(ref):
        raise ConfigError(f"secrets 相对名非法：{ref!r}")
    if not isinstance(value, str):
        raise ConfigError("secrets 值必须是字符串")
    if "${" in value:
        # H1（0.1.31 D4/C3，Mac M1 提案）：模板串非密值，fail-closed 拒收
        raise SecretTemplateError(
            "secrets 值含 ${ 模板形态（IF 代模板串，AF 不解析）——"
            "请写入明文密值或在 IF 侧展开后再录入")
    path = root / "secrets" / ref
    parent_existed = path.parent.exists()
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    if not parent_existed:
        _restrict_new_windows_acl(path.parent)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name, suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(value)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        _restrict_new_windows_acl(tmp)
        os.replace(tmp, path)
        _restrict_new_windows_acl(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def read_secret(root: Path, ref: str) -> str | None:
    if not secret_ref_valid(ref):
        return None
    path = root / "secrets" / ref
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None


# ---------- 装载：profiles ⨝ bindings → 路由视图 ----------

def read_effective_upstreams(root: Path) -> dict[str, Any]:
    """有效上游 = enabled 且 binding 在位（openai_base_url 非空）。

    binding 缺失 / disabled / 缺 openai 端点 → 不入视图（unbound / disabled 不参与路由）。
    api_key 从 secrets/<credential_ref> 解析（缺失 → ""，端点事实不变仍可路由）。
    anthropic_native 为兼容 0.1.7 路由分支的派生标志：= anthropic_base_url 存在
    （A1b：直通语义由端点存在性吸收，不再独立配置）。"""
    profs = read_profiles(root)["profiles"]
    bnds = read_bindings(root)["bindings"]
    out: dict[str, Any] = {}
    for pid, prof in profs.items():
        if prof.get("enabled") is not True:
            continue
        bnd = bnds.get(pid)
        if not isinstance(bnd, dict):
            continue  # unbound
        base = bnd.get("openai_base_url")
        if not (isinstance(base, str) and base):
            continue  # unbound（binding 缺 openai 端点）
        entry = dict(prof)
        entry["openai_base_url"] = base
        anth = bnd.get("anthropic_base_url")
        if isinstance(anth, str) and anth:
            entry["anthropic_base_url"] = anth
        # Q03 #21：anthropic 面鉴权 scheme 随 binding 端点声明（缺省 x-api-key
        # =现行为；验证面 _BINDING_KEYS 枚举 fail-closed）
        anth_auth = bnd.get("anthropic_auth")
        if isinstance(anth_auth, str) and anth_auth:
            entry["anthropic_auth"] = anth_auth
        if isinstance(bnd.get("host_scope"), str):
            entry["host_scope"] = bnd["host_scope"]
        ref = prof.get("credential_ref")
        if isinstance(ref, str):
            entry["api_key"] = read_secret(root, ref) or ""
        else:
            entry["api_key"] = ""
        entry["anthropic_native"] = "anthropic_base_url" in entry
        out[pid] = entry
    return {"upstreams": out}


# ---------- C 健康探测配置（可选 config/health.json）----------

def health_path(root: Path) -> Path:
    return root / "config" / "health.json"


def read_health_config(root: Path) -> dict[str, Any]:
    """健康探测间隔；缺省 60s（plan §C：复用既有健康检查配置，如无则新增）。

    文件存在即 fail-closed 校验（损坏/越界/未知字段拒读，与其余 config/* 一致）——
    探测节拍错了宁可不启动让操作者改对，不以错误节奏打扰上游。"""
    path = health_path(root)
    if not path.exists():
        return {"interval_s": 60}
    data = _read_json(path)
    unknown = set(data) - {"interval_s"}
    if unknown:
        raise ConfigError(f"health.json 含未知字段：{sorted(unknown)}")
    iv = data.get("interval_s", 60)
    if not isinstance(iv, int) or isinstance(iv, bool) or not 5 <= iv <= 3600:
        raise ConfigError(f"health.json interval_s 必须是 5–3600 的整数：{iv!r}")
    return {"interval_s": iv}


# ---------- 0.1.7 → 0.1.9 自动迁移 ----------

def derive_profile_id(raw: str) -> str:
    """旧 id 兼容：安全段原样保留；含越界字符（如 /）派生稳定 id。"""
    if isinstance(raw, str) and _SAFE_SEGMENT.match(raw):
        return raw
    return "u-" + hashlib.sha256(str(raw).encode("utf-8")).hexdigest()[:16]


def _bak_legacy_upstreams(old: Path) -> None:
    for i in range(100):
        cand = old.with_name(old.name + (".bak" if i == 0 else f".bak-{i}"))
        if not cand.exists():
            os.replace(old, cand)
            # 安全评审 #9：改名保留源 mode——旧文件若 0644，明文回滚件收紧 0600
            os.chmod(cand, 0o600)
            return
    raise ConfigError("upstreams.json.bak 命名冲突（历史副本过多）")


def migrate_legacy_upstreams(root: Path) -> bool:
    """0.1.7 旧 upstreams.json 首启自动拆分。

    - 旧文件不存在 → no-op；profiles+bindings 已齐 → 旧文件视为回滚材料，不吞不删；
      profiles 或 bindings 缺一（迁移中断）→ 以旧文件为源重拆（幂等收敛）。
    - 字段映射：base_url → bindings.openai_base_url；anthropic_native:true →
      bindings.anthropic_base_url = base_url（双端点直通）；api_key → secrets/upstreams/<id>
      （0600），profiles 只留 credential_ref；ingress 默认 {openai:true, anthropic:true}；
      kind=cloud / enabled=true / source=user（保持 0.1.7 普通 upstream 行为）。
    - 迁移成功后原文件改名 .bak（字节保留；恢复 .bak 即 0.1.7 旧读路径成立）。
    - 旧文件损坏/字段非法 → ConfigError fail-closed，不以空配置启动。
    """
    old = upstreams_path(root)
    if not old.exists():
        return False
    prof_p, bnd_p = profiles_path(root), bindings_path(root)
    if prof_p.exists() and bnd_p.exists():
        return False
    data = _read_json(old)  # 损坏 → ConfigError（fail-closed）
    legacy = data.get("upstreams")
    if not isinstance(legacy, dict):
        raise ConfigError(f"旧 upstreams.json 形态非法（应含 upstreams 对象）：{old.name}")
    profiles: dict[str, Any] = {}
    bindings: dict[str, Any] = {}
    amb = case_collisions(legacy)
    if amb:
        raise ConfigError(f"旧 upstreams.json id 大小写歧义（secrets 槽位互撞风险）：{amb}")
    for uid, spec in legacy.items():
        if not isinstance(spec, dict):
            raise ConfigError(f"旧 upstreams.json 条目形态非法：{uid}")
        base = spec.get("base_url")
        if not isinstance(base, str) or not (base.startswith("http://") or base.startswith("https://")):
            raise ConfigError(f"旧 upstreams.json 条目 base_url 非法：{uid}")
        models = spec.get("models")
        if not isinstance(models, list) or not models or not all(isinstance(m, str) and m for m in models):
            raise ConfigError(f"旧 upstreams.json 条目 models 非法：{uid}")
        api_key = spec.get("api_key")
        if not isinstance(api_key, str):
            raise ConfigError(f"旧 upstreams.json 条目 api_key 非法：{uid}")
        an = spec.get("anthropic_native")
        if an is not None and not isinstance(an, bool):
            raise ConfigError(f"旧 upstreams.json 条目 anthropic_native 非法：{uid}")
        pid = derive_profile_id(uid)
        note = "" if pid == uid else f"迁移自 upstreams.json（原 id: {uid}）"
        ref = None
        if api_key:
            ref = f"upstreams/{pid}"
            write_secret(root, ref, api_key)
        profiles[pid] = {"kind": "cloud", "models": models, "credential_ref": ref,
                         "ingress": {"openai": True, "anthropic": True}, "enabled": True,
                         "source": "user", "note": note}
        bnd: dict[str, Any] = {"openai_base_url": base, "host_scope": "this-host"}
        if an:
            bnd["anthropic_base_url"] = base  # 双端点直通（同 URL，0.1.7 语义等价）
        bindings[pid] = bnd
    # 写序：secrets → profiles → bindings → 原文件改名 .bak（提交点）。
    # 中断恢复：profiles/bindings 缺一 → 下次启动以旧文件重拆；两者已齐而改名未及 →
    # 旧文件残留（明文），由 0.1.9 视为回滚材料不吞不删（操作员可手动清理）。
    _atomic_write(prof_p, {"revision": 1, "profiles": profiles}, mode=0o600)
    _atomic_write(bnd_p, {"revision": 1, "bindings": bindings}, mode=0o600)
    _bak_legacy_upstreams(old)
    return True


def key_digest(value: str) -> str:
    """识别用摘要（sha256 前 16 位）——展示/对账用，非明文（A2）。"""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def key_value(root: Path, entry: Any) -> str | None:
    """key 条目的明文值：ref → secrets 解析；旧形（未迁移）回落内联 key 字段。

    鉴权与脱敏集共用此解析（A2 后条目无 key 字段，明文只在 secrets/keys/<id>）。"""
    if not isinstance(entry, dict):
        return None
    ref = entry.get("ref")
    if isinstance(ref, str) and ref:
        return read_secret(root, ref)
    v = entry.get("key")
    return v if isinstance(v, str) and v else None


def _safe_display_name(s: Any) -> bool:
    """展示名约束（与 server._valid_key_name 同则）：1–100 字符、无控制字符。"""
    return (isinstance(s, str) and 1 <= len(s) <= 100
            and not any(ord(c) < 32 or ord(c) == 127 for c in s))


def migrate_legacy_keys(root: Path) -> bool:
    """0.1.9 A2：keys.json 明文值外移 secrets/keys/<id>（0600）。

    - 无 keys.json / 条目已全为 ref 形 → no-op（返回 False）；
    - 字段映射：key → secrets/keys/<id>，条目改 {ref, key_digest}（识别摘要），
      其余字段原样，revision 保留；混合形态（部分已外移）逐条收敛；
    - 终审 I2：0.1.7 接受任意非空 id——越界字符派生稳定安全段
      （derive_profile_id 同则），不得 brick 升级；原始 id 入展示名留痕；
    - 终审 C1：id 重复/大小写歧义 fail-closed（外移后共写一槽 → disabled 值
      借 enabled 元数据复活），在任何写副作用前拒绝；
    - 原文件字节复制 keys.json.bak（0.1.7 回滚材料，与 upstreams 同则）；
      终审 I1：.bak 经 temp+os.replace 原子落盘——存在≠完整，中断残件在
      重启时被完整副本替换（直写中断会留下截断回滚件）；
    - 损坏/字段非法 → ConfigError fail-closed。

    写序：secrets → 复制 .bak → 原子改写 keys.json。中断恢复：secrets 已写而
    改写未及 → 重跑幂等收敛（write_secret 同值覆盖、.bak 原子重放）；改写已及 →
    条目全 ref 形，重跑 no-op。"""
    path = keys_path(root)
    if not path.exists():
        return False
    data = _read_json(path)  # 损坏 → ConfigError（fail-closed）
    keys = data.get("keys")
    if not isinstance(keys, list):
        raise ConfigError(f"keys.json 形态非法（应含 keys 数组）：{path.name}")
    if not any(isinstance(e, dict) and "key" in e for e in keys):
        return False  # 已外移（或空表）
    derived: list[tuple[dict, str, str]] = []  # (条目, 原始 id, 安全 id)
    for e in keys:
        if not isinstance(e, dict):
            raise ConfigError(f"keys.json 条目形态非法：{e!r}")
        raw = e.get("id")
        if not isinstance(raw, str) or not raw:
            raise ConfigError(f"keys.json 条目 id 非法：{raw!r}")
        derived.append((e, raw, derive_profile_id(raw)))
    amb = case_collisions([sid for _, _, sid in derived])
    if amb:
        raise ConfigError(
            f"keys.json 条目 id 重复或大小写歧义（secrets 槽位互撞风险）：{amb}")
    out: list[dict[str, Any]] = []
    for e, raw, sid in derived:
        if "key" in e:
            value = e["key"]
            if not (isinstance(value, str) and value):
                raise ConfigError(f"keys.json 条目 key 值非法：{raw!r}")
            ref = f"keys/{sid}"
            write_secret(root, ref, value)
            stored = {k: v for k, v in e.items()
                      if k not in ("key", "ref", "key_digest")}
            stored["ref"] = ref
            stored["key_digest"] = key_digest(value)
            if sid != raw and "name" not in stored and _safe_display_name(raw):
                stored["name"] = raw  # 原始 id 留痕（展示名）
        else:
            stored = dict(e)  # 已外移条目（ref 形）原样保留
        out.append(stored)
    bak = path.with_name(path.name + ".bak")
    # 终审 I1：temp + os.replace 原子落盘（安全评审 #9 的 0600 起步语义不变）。
    tmp = bak.with_name(bak.name + ".tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(path.read_bytes())
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, bak)
    _atomic_write(path, {"revision": int(data.get("revision", 0)), "keys": out},
                  mode=0o600)
    return True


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

def cloud_path(root: Path) -> Path:
    return root / "config" / "cloud.json"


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


# ---------- 价目域（C2/T-19 FR-19：本机版本化价目，估值读时派生的面） ----------
# 数值字段一律字符串形 Decimal（JSON float 陷阱，评审 pin ④）；区间左闭右开
# [from, to)，to=None 为开放末端（允许更晚起点区间接续，估值按 from 最晚命中
# 消解）；已写入区间（键+起点）值不可变——修正=新增更正区间（D5 裁决）；
# 时间戳 UTC 规范形 …Z（同形字符串字典序=时间序，匹配零解析）；币种 ISO
# 大写三字母 fail-closed（评审 C2-2）。价目无密钥，随默认文件权限。

_PRICE_COLUMNS = ("input", "cache_read", "cache_creation", "output")
_UTC_STAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


class PricesValidationError(ValueError):
    """价目条目校验失败（重叠/不可变违反/负数/非有限/币种非 ISO 大写三字母）。"""


def prices_path(root: Path) -> Path:
    return root / "config" / "prices.json"


def read_prices(root: Path) -> dict[str, Any]:
    path = prices_path(root)
    if not path.exists():
        return {"revision": 0, "prices": []}
    data = _read_json(path)
    return {"revision": int(data.get("revision", 0)), "prices": data.get("prices", [])}


def _validate_price_entry(entry: Any) -> None:
    if not isinstance(entry, dict):
        raise PricesValidationError("价目条目必须是对象")
    for key in ("provider", "model", "currency", "effective_from"):
        if not isinstance(entry.get(key), str) or not entry[key]:
            raise PricesValidationError(f"价目条目缺必填字符串字段 {key}")
    if not _CURRENCY_RE.fullmatch(entry["currency"]):
        raise PricesValidationError(f"币种须 ISO 大写三字母: {entry['currency']!r}")
    if not _UTC_STAMP.fullmatch(entry["effective_from"]):
        raise PricesValidationError(
            f"effective_from 须 UTC 规范形（…T…Z）: {entry['effective_from']!r}")
    try:
        datetime.strptime(entry["effective_from"], "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as exc:
        raise PricesValidationError(
            f"effective_from 非真实时刻: {entry['effective_from']!r}") from exc
    to = entry.get("effective_to")
    if to is not None:
        if not isinstance(to, str) or not _UTC_STAMP.fullmatch(to):
            raise PricesValidationError(
                f"effective_to 须 null 或 UTC 规范形: {to!r}")
        if to <= entry["effective_from"]:
            raise PricesValidationError("effective_to 须晚于 effective_from")
    for col in _PRICE_COLUMNS:
        raw = entry.get(col)
        if raw is None:
            continue
        if not isinstance(raw, str):
            raise PricesValidationError(
                f"价列 {col} 须字符串形 Decimal（禁 JSON 数值，评审 pin ④）")
        try:
            value = Decimal(raw)
        except InvalidOperation as exc:
            raise PricesValidationError(f"价列 {col} 非法 Decimal: {raw!r}") from exc
        if not value.is_finite() or value < 0:
            raise PricesValidationError(f"价列 {col} 须有限非负: {raw!r}")


def _price_key(entry: dict[str, Any]) -> tuple[str, str, str]:
    return (entry["provider"], entry["model"], entry["currency"])


def _check_price_intervals(entries: list[dict[str, Any]],
                           existing: list[dict[str, Any]]) -> None:
    for entry in entries:
        _validate_price_entry(entry)
    # 批内 (键, 起点) 唯一：重复即拒（同值重复也是噪声，主键语义不内嵌双份）
    seen: set[tuple[tuple[str, str, str], str]] = set()
    for entry in entries:
        k = (_price_key(entry), entry["effective_from"])
        if k in seen:
            raise PricesValidationError(f"价目条目重复（同键同起点）: {k}")
        seen.add(k)
    # 重叠：同键内按起点排序，相邻对判定——前区间显式闭合且 to > 后 from 即
    # 穿插重叠（to == from 为相邻接续，允许）；开放末端（to=None）允许被更晚
    # 起点接续（估值按 from 最晚命中消解）。
    by_key: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for entry in entries:
        by_key.setdefault(_price_key(entry), []).append(entry)
    for group in by_key.values():
        group.sort(key=lambda e: e["effective_from"])
        for prev, nxt in zip(group, group[1:]):
            if prev.get("effective_to") is not None \
                    and prev["effective_to"] > nxt["effective_from"]:
                raise PricesValidationError(
                    f"价目区间重叠: {_price_key(prev)} "
                    f"[{prev['effective_from']}, {prev['effective_to']}) 与 "
                    f"[{nxt['effective_from']}, …)")
    # 不可变：已写入区间（键+起点）的值列与闭合界不可改写（幂等携带一致值允许）
    prior_by = {(_price_key(e), e["effective_from"]): e for e in existing}
    for entry in entries:
        prior = prior_by.get((_price_key(entry), entry["effective_from"]))
        if prior is None:
            continue
        for col in (*_PRICE_COLUMNS, "effective_to"):
            if prior.get(col) != entry.get(col):
                raise PricesValidationError(
                    f"已写入区间不可变: {_price_key(entry)} 自 "
                    f"{entry['effective_from']} 的 {col} 不可改写"
                    f"（修正=新增更正区间，D5 裁决）")


def write_prices(root: Path, prices: list[dict[str, Any]], expected_revision: int) -> int:
    entries = list(prices or [])
    _check_price_intervals(entries, read_prices(root)["prices"])
    return _cas_write(prices_path(root), "prices", "prices", entries, expected_revision)


# ---------- 预算域（C3/T-20 FR-20：金额阈值仅提示，D5 裁决；禁按金额改写选路） ----------
# 条目按 (provider, currency, window) 独立阈值；threshold 字符串形 Decimal 有限
# 非负（pin ④ 同则）；window 白名单 24h|7d|30d 见 _BUDGET_WINDOWS；币种 ISO
# 大写三字母（C2-2 同则）；display_enabled 默认 false（「默认关闭金额提醒」）。
# 无 provider 通配（YAGNI——无阈值组=unset 状态，聚合面语义承担；"*" 字面量
# 显式拒防存储死键，评审 T20-n2）。

_BUDGET_WINDOWS = ("24h", "7d", "30d")


class BudgetsValidationError(ValueError):
    """预算条目校验失败（负/非有限阈值/窗口白名单外/币种非 ISO/键重复）。"""


def budgets_path(root: Path) -> Path:
    return root / "config" / "budgets.json"


def read_budgets(root: Path) -> dict[str, Any]:
    path = budgets_path(root)
    if not path.exists():
        return {"revision": 0, "budgets": {"display_enabled": False,
                                           "thresholds": []}}
    data = _read_json(path)
    body = data.get("budgets", {})
    return {"revision": int(data.get("revision", 0)), "budgets": body}


def _validate_budget_entry(entry: Any) -> None:
    if not isinstance(entry, dict):
        raise BudgetsValidationError("预算条目必须是对象")
    provider = entry.get("provider")
    if not isinstance(provider, str) or not provider:
        raise BudgetsValidationError("预算条目缺 provider")
    if provider == "*":
        raise BudgetsValidationError(
            "provider 不支持通配（评审 T20-n2：无通配语义，死键显式拒）")
    if not _CURRENCY_RE.fullmatch(entry.get("currency") or ""):
        raise BudgetsValidationError(
            f"币种须 ISO 大写三字母: {entry.get('currency')!r}")
    if entry.get("window") not in _BUDGET_WINDOWS:
        raise BudgetsValidationError(
            f"window 须 {'|'.join(_BUDGET_WINDOWS)}: {entry.get('window')!r}")
    raw = entry.get("threshold")
    if not isinstance(raw, str):
        raise BudgetsValidationError(
            f"threshold 须字符串形 Decimal（禁 JSON 数值，pin ④）: {raw!r}")
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise BudgetsValidationError(f"threshold 非法 Decimal: {raw!r}") from exc
    if not value.is_finite() or value < 0:
        raise BudgetsValidationError(f"threshold 须有限非负: {raw!r}")


def write_budgets(root: Path, budgets: dict[str, Any], expected_revision: int) -> int:
    if not isinstance(budgets, dict):
        raise BudgetsValidationError("预算体必须是对象")
    display = budgets.get("display_enabled", False)
    if not isinstance(display, bool):
        raise BudgetsValidationError("display_enabled 须布尔")
    entries = budgets.get("thresholds")
    if not isinstance(entries, list):
        raise BudgetsValidationError("thresholds 须列表")
    seen: set[tuple[str, str, str]] = set()
    for entry in entries:
        _validate_budget_entry(entry)
        key = (entry["provider"], entry["currency"], entry["window"])
        if key in seen:
            raise BudgetsValidationError(f"预算条目重复（同键）: {key}")
        seen.add(key)
    return _cas_write(budgets_path(root), "budgets",
                      "budgets", {"display_enabled": display,
                                  "thresholds": entries}, expected_revision)


def _cross_profile_model_conflicts(profiles) -> list[str]:
    """块4 D6 跨 profile 同名拒绝分支已删除——D4 裁决（#92，ledger
    docs/sdd/2026-12-10-block7-o1-pool-hardening/progress.md S5）：跨源同名
    物理模型硬写禁解除，同名消解走 <profile>/<model> 寻址与裸名确定性解析。
    函数保留（importer apply 守卫 B4-1 共用签名）恒返回空。"""
    del profiles
    return []


def _fabric_namespace_conflicts(specs, kind: str) -> list[str]:
    """块4 评审 I3：物理模型名占用 `fabric-` 池名空间 → fail-closed——
    命名空间互斥由写校验保证而非巧合，防物理模型被池分支静默遮蔽。"""
    issues: list[str] = []
    for sid, spec in (specs or {}).items():
        if not isinstance(spec, dict):
            continue
        for m in spec.get("models", []) or []:
            if isinstance(m, str) and m.startswith("fabric-"):
                issues.append(f"{kind} {sid}: 模型名 {m} 占用 fabric- 池名空间（保留前缀）")
    return issues
