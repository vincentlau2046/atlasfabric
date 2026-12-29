"""本地推理 P1 · L0 宿主资源锁与租约账本（plan §3 P1「宿主资源事务」，K04）。

归属决定锁：同用户各根共用 ``<state>/ownership.lock``（持久文件 flock——内核
代持、持锁进程死亡自动释放、绝不 unlink 锁文件本身；复用 upgrade_verify.py
语义与权限形：目录 0700、文件 0600）。共享锁串行化启动预留与旧 adopt 的归属
决定；锁文件保留稳定 inode，FD 不传给引擎。

租约账本：``<state>/leases.json``，按资源键区分设备（Linux 按 GPU UUID 独占、
Mac 统一内存单一资源域）；他根活跃预留/租约在册 → LeaseConflict 且拒绝方零
写账零信号（K03 交错判据的账本面）。

三定形点（台账 Ruling，测试断言钉死）：
①锁忙退避上限 10.0s（超限 OwnershipBusy，调用方重试须重新读取现场）；
②单一归属决定锁 + 按资源键账本行（不设每设备锁文件——设备级并行仲裁俟
  真实多卡并发需求另审）；
③预留 TTL 300s（过期行失活跃阻断；租约不受预留 TTL 约束——回收走
  decide_adoption 三态现场证据：存活 busy / 已退出 reclaimable / 未知拒绝）。

本模块纯标准库；state_dir 可注入（默认同用户共享 ~/.local/state/…，测试用
tmp 隔离）。零凭据入账本（行内只有身份/端口/代次/持有者进程证据）。
"""
from __future__ import annotations

import errno
import fcntl
import json
import os
import time
import uuid

OWNERSHIP_LOCK_TIMEOUT_S = 10.0
OWNERSHIP_LOCK_POLL_S = 0.05
RESERVATION_TTL_S = 300.0
DEFAULT_STATE_DIR = os.path.expanduser(
    "~/.local/state/atlasfabric/resource-locks")


class OwnershipBusy(Exception):
    """归属决定锁忙（超过退避上限）——调用方重试须重新读取现场。"""


class LeaseConflict(Exception):
    """资源键被其他根的活跃预留/租约占用——拒绝方零写账零信号。"""


def _ensure_dir(state_dir: str) -> None:
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    os.chmod(state_dir, 0o700)  # 已存在目录不重设权限——显式保证 0700


def acquire_decision_lock(state_dir: str,
                          timeout_s: float = OWNERSHIP_LOCK_TIMEOUT_S,
                          poll_s: float = OWNERSHIP_LOCK_POLL_S) -> int:
    """取得同用户共享的归属决定锁（返回 fd；调用方负责 release）。

    定形点①：忙等上限 timeout_s（缺省 10s），超限抛 OwnershipBusy；
    定形点②：全域单锁——所有资源键的归属决定共用一把（账本按键区分）。"""
    _ensure_dir(state_dir)
    path = os.path.join(state_dir, "ownership.lock")
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError as e:
            if e.errno not in (errno.EACCES, errno.EAGAIN):
                os.close(fd)
                raise
            if time.monotonic() >= deadline:
                os.close(fd)
                raise OwnershipBusy(
                    f"ownership.lock 忙（退避上限 {timeout_s:g}s）"
                    "——重试须重新读取现场")
            time.sleep(poll_s)


def release_decision_lock(fd: int) -> None:
    """只释 flock、绝不开锁文件（unlink 型接管有 compare-then-delete 竞态）。"""
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _leases_path(state_dir: str) -> str:
    return os.path.join(state_dir, "leases.json")


def _load_leases(state_dir: str) -> dict:
    try:
        with open(_leases_path(state_dir), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_leases(state_dir: str, leases: dict) -> None:
    _ensure_dir(state_dir)
    path = _leases_path(state_dir)
    # 唯一临时名 + 同目录原子替换（upgrade_verify 同形）；账本写入只在决定锁内
    tmp = f"{path}.tmp-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(leases, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _active_record(rec, now: float):
    """活跃记录判定：reserved 未过期 / lease 恒活跃（回收走三态核验，非 TTL）。"""
    if not isinstance(rec, dict):
        return None
    if rec.get("state") == "reserved":
        return rec if now < rec.get("expires_at", 0) else None
    if rec.get("state") == "lease":
        return rec
    return None


def reserve(state_dir: str, *, root: str, resource_key: str,
            instance_id: str, port: int, generation: int,
            now: float, ttl_s: float = RESERVATION_TTL_S) -> dict:
    """发射前预留（同锁段内写账）：键被他根活跃预留/租约占用 → LeaseConflict
    且本函数不产生任何写入（B 零写账）。返回预留行副本。"""
    fd = acquire_decision_lock(state_dir)
    try:
        leases = _load_leases(state_dir)
        active = _active_record(leases.get(resource_key), now)
        if active is not None:
            raise LeaseConflict(
                f"资源 {resource_key} 被 root={active.get('root')!r} 的"
                f" {active.get('state')} 占用（instance="
                f"{active.get('instance_id')!r}）——B 根零写账零信号")
        row = {"state": "reserved", "resource_key": resource_key,
               "root": root, "instance_id": instance_id, "port": port,
               "generation": generation, "reserved_at": now,
               "expires_at": now + ttl_s}
        leases[resource_key] = row
        _save_leases(state_dir, leases)
        return dict(row)
    finally:
        release_decision_lock(fd)


def lookup(state_dir: str, resource_key: str):
    """账本现状读（原子替换保证读一致性；无记录返回 None）。"""
    return _load_leases(state_dir).get(resource_key)


def commit(state_dir: str, *, resource_key: str, root: str,
           instance_id: str, generation: int, holder: dict,
           now: float) -> dict:
    """发射后核验提交：同预留身份（root/instance/generation 逐项核对）才晋升
    租约；预留缺失或不匹配 → LeaseConflict（K06 中断面：现场身份不足的预留
    不进租约）。租约行无 expires_at——回收由 decide_adoption 现场证据驱动。"""
    fd = acquire_decision_lock(state_dir)
    try:
        leases = _load_leases(state_dir)
        rec = leases.get(resource_key)
        if (not isinstance(rec, dict) or rec.get("state") != "reserved"
                or rec.get("root") != root
                or rec.get("instance_id") != instance_id
                or rec.get("generation") != generation):
            raise LeaseConflict(
                f"资源 {resource_key} 无匹配预留——核验提交须与发射预留同身份")
        row = {**rec, "state": "lease", "holder": dict(holder),
               "committed_at": now}
        row.pop("expires_at", None)
        leases[resource_key] = row
        _save_leases(state_dir, leases)
        return dict(row)
    finally:
        release_decision_lock(fd)


def _default_liveness(holder: dict) -> str:
    """缺省现场活性：pid 存活=alive、不存在=exited、探测异常=unknown。
    （start_time 双核与容器形态归 Task 3 接线；本层提供证据驱动口。）"""
    try:
        pid = int(holder.get("pid"))
        os.kill(pid, 0)
        return "alive"
    except ProcessLookupError:
        return "exited"
    except (PermissionError, TypeError, ValueError, OSError):
        return "unknown"


def decide_adoption(state_dir: str, resource_key: str, *, holder: dict,
                    now: float, liveness=None) -> dict:
    """接管/回收三态判定（K04：存活阻止重用、查明退出才可回收、未知拒绝分配）。
    liveness 可注入（真机核验/测试桩）；缺省按 pid 现场证据。"""
    verdict = (liveness or _default_liveness)(holder)
    if verdict not in ("alive", "exited", "unknown"):
        verdict = "unknown"
    decision = {"alive": "busy", "exited": "reclaimable",
                "unknown": "unknown"}[verdict]
    return {"decision": decision, "resource_key": resource_key,
            "observed_at": now}
