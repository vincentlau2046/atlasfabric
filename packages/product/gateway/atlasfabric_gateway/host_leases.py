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
import math
import os
import time
import uuid

OWNERSHIP_LOCK_TIMEOUT_S = 10.0
OWNERSHIP_LOCK_POLL_S = 0.05
RESERVATION_TTL_S = 300.0
# 期限时钟域（Mac 票建议②）：expires_at 用宿主本机 wall clock——同机同用户
# 跨根共享同一时钟域（无跨机比较）；单调域仅用于锁退避。跨机仲裁归后段另审。
DEFAULT_STATE_DIR = os.path.expanduser(
    "~/.local/state/atlasfabric/resource-locks")


class OwnershipBusy(Exception):
    """归属决定锁忙（超过退避上限）——调用方重试须重新读取现场。"""


class LeaseConflict(Exception):
    """资源键被其他根的活跃预留/租约占用——拒绝方零写账零信号。"""


class LedgerUnusable(LeaseConflict):
    """账本损坏/不可读/顶层非法结构——拒绝分配且原件字节不变
    （仅确实不存在才可初始化；修复不得静默覆盖他人账本）。"""

_PID_MAX = 4194304  # Linux 默认 pid_max 上限——形外 PID 按 unknown 不探测
# （Mac 票建议①：darwin pid 上限更低，但超界 PID 经 os.kill 探测自然落
#   exited/unknown——fail-safe 不误放行；平台化收敛归后段）


def _ensure_dir(state_dir: str) -> None:
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    os.chmod(state_dir, 0o700)  # 已存在目录不重设权限——显式保证 0700


def acquire_decision_lock(state_dir: str,
                          timeout_s: float = OWNERSHIP_LOCK_TIMEOUT_S,
                          poll_s: float = OWNERSHIP_LOCK_POLL_S,
                          clock=None,
                          sleep_fn=None) -> int:
    """取得同用户共享的归属决定锁（返回 fd；调用方负责 release）。

    定形点①：忙等上限 timeout_s（缺省 10s），超限抛 OwnershipBusy；
    定形点②：全域单锁——所有资源键的归属决定共用一把（账本按键区分）。
    退避纪律（复核票③）：重试前查截止（到点后不再尝试获锁）；休眠受剩余
    窗口约束（min(poll_s, remaining)，无过冲）；clock/sleep_fn 可注入
    （模拟时钟证明）。"""
    # 锁退避恒单调域（复核票③①：账本墙钟不得喂给退避——墙钟回拨会使
    # remaining 恒正导致永等）；clock/sleep_fn 缺省 None → lazy 解析单调用
    # 域（注入面留给退避自测）。
    clock = clock if clock is not None else time.monotonic
    sleep_fn = sleep_fn if sleep_fn is not None else time.sleep
    _ensure_dir(state_dir)
    path = os.path.join(state_dir, "ownership.lock")
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    deadline = clock() + timeout_s
    while True:
        # 到点后不再尝试获锁——含入口首尝试（nit② 定形：timeout_s<=0 =
        # 入口即拒、零 flock 尝试；缺省单调钟下 timeout>0 无行为差异）
        if clock() >= deadline:
            os.close(fd)
            raise OwnershipBusy(
                f"ownership.lock 忙（退避上限 {timeout_s:g}s）"
                "——重试须重新读取现场")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError as e:
            if e.errno not in (errno.EACCES, errno.EAGAIN):
                os.close(fd)
                raise
            remaining = deadline - clock()
            if remaining <= 0:
                os.close(fd)
                raise OwnershipBusy(
                    f"ownership.lock 忙（退避上限 {timeout_s:g}s）"
                    "——重试须重新读取现场")
            sleep_fn(min(poll_s, remaining))


def release_decision_lock(fd: int) -> None:
    """只释 flock、绝不开锁文件（unlink 型接管有 compare-then-delete 竞态）。"""
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _leases_path(state_dir: str) -> str:
    return os.path.join(state_dir, "leases.json")


def _load_leases(state_dir: str) -> dict:
    """三态（复核票①）：确实不存在→{}（可初始化）；损坏/不可读/顶层非法
    结构→LedgerUnusable（调用方拒绝分配，原件字节不变）。"""
    try:
        with open(_leases_path(state_dir), encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise LedgerUnusable(
            f"租约账本不可读或损坏——拒绝分配，原件未改（{e}）") from e
    if not isinstance(data, dict):
        raise LedgerUnusable("租约账本顶层结构非法——拒绝分配，原件未改")
    return data


_MAX_TIMEVALUE = 10 ** 12  # 量级上界（≈公元 3.3 万年）——JSON 可解析的任意
# 精度大整数（如 10**400）按区间受控拒绝，不经 float(isfinite) 触发 OverflowError


def _finite_num(v) -> bool:
    """有限数值（bool 不算数；null/inf/nan/字符串全拒）。int 精确无溢出
    ——量级合法性由 _MAX_TIMEVALUE 区间检查承担（复核票③②）。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    if isinstance(v, float):
        return math.isfinite(v)
    return True


def _legal_timevalue(v) -> bool:
    return _finite_num(v) and 0 <= v <= _MAX_TIMEVALUE


def _valid_row(rec) -> bool:
    """行级合法性：dict + 受控 state + 非空身份串；reserved 行共用期限校验
    ——expires_at 缺失/null/布尔/非有限/负数一律行非法（该键受控拒绝分配，
    原账不变；键缺失与 JSON null 行在此区分：null 行是**非法行**非缺失键）。"""
    if not (isinstance(rec, dict)
            and rec.get("state") in ("reserved", "lease", "pending_verify")
            and isinstance(rec.get("root"), str) and rec.get("root")
            and isinstance(rec.get("instance_id"), str)
            and rec.get("instance_id")):
        return False
    if rec.get("state") == "reserved":
        if not _legal_timevalue(rec.get("expires_at")):
            return False
    return True


def _save_leases(state_dir: str, leases: dict) -> None:
    _ensure_dir(state_dir)
    path = _leases_path(state_dir)
    # 唯一临时名 + 同目录原子替换（upgrade_verify 同形）；账本写入只在决定锁内
    tmp = f"{path}.tmp-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(leases, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())  # replace 前落盘（Mac 票建议③）：防掉电丢账本序
        os.replace(tmp, path)
    except BaseException:
        # nit① 定形（分列票 8175161257）：replace/写盘失败不泄漏 tmp 文件
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _active_record(rec, now: float):
    """活跃记录判定：reserved 未过期 / lease 恒活跃（回收走三态核验，非 TTL）。"""
    if not isinstance(rec, dict) or not _valid_row(rec):
        return None
    if rec.get("state") == "reserved":
        return rec if now < rec.get("expires_at", 0) else None
    if rec.get("state") in ("lease", "pending_verify"):
        return rec  # 租约/待核验恒活跃——回收走三态现场核验，非 TTL
    return None


def reserve(state_dir: str, *, root: str, resource_key: str,
            instance_id: str, port: int, generation: int,
            clock=time.time, ttl_s: float = RESERVATION_TTL_S,
            validator=None) -> dict:
    """发射前预留（同锁段内写账）：键被他根活跃预留/租约占用 → LeaseConflict
    且本函数不产生任何写入（B 零写账）。返回预留行副本。时点纪律（复核票②）：
    now 在**持锁内**从可注入 clock 采样（与锁期限同基准）——入锁前读数不作数。
    validator（R4b 锁内证据核验回调，可选）：持锁后在写账前调用——只做有界
    只读证据核验（不 spawn/不等待）；抛 LeaseConflict → 预留拒绝且零写
    （TOCTOU 闭合：锁外采样仅优化，持锁内必须重采样）。缺省 None=legacy
    语义不变。"""
    fd = acquire_decision_lock(state_dir)   # 退避=单调域（与账本墙钟解耦）
    try:
        now = clock()
        leases = _load_leases(state_dir)
        existing = leases.get(resource_key)
        if resource_key in leases:
            # 键缺失与 JSON null 行在此区分：null 行=非法行（受控拒绝）
            if not _valid_row(existing):
                raise LeaseConflict(
                    f"资源 {resource_key} 账本行非法——拒绝分配该键，"
                    "原件未改")
            if _active_record(existing, now) is not None:
                raise LeaseConflict(
                    f"资源 {resource_key} 被 root={existing.get('root')!r}"
                    f" 的 {existing.get('state')} 占用（instance="
                    f"{existing.get('instance_id')!r}）——拒绝方零写账零信号")
            # 过期预留≠空闲证据（TTL 非空闲）：发射可能已发生而现场未核验
            # ——只读拒绝，**不转态不写账**（转态权=同身份迟到提交/核验路径）
            raise LeaseConflict(
                f"资源 {resource_key} 存在过期预留（root="
                f"{existing.get('root')!r}）——现场未核验待核验，拒绝分配，"
                "原件未改")
        if validator is not None:
            # 持锁证据核验（TOCTOU 闭合）：抛 LeaseConflict → 零写拒绝
            validator()
        row = {"state": "reserved", "resource_key": resource_key,
               "root": root, "instance_id": instance_id, "port": port,
               "generation": generation, "reserved_at": now,
               "expires_at": now + ttl_s}
        leases[resource_key] = row
        _save_leases(state_dir, leases)
        return dict(row)
    finally:
        release_decision_lock(fd)


def mark_reclaiming(state_dir: str, *, resource_key: str, root: str,
                    instance_id: str, generation: int, actor: str,
                    clock=time.time) -> dict:
    """R4c-b §3.1 CAS 标记：state==lease/pending_* 且行身份匹配才置
    reclaiming={generation, actor, marked_at}；同代已标=重入幂等
    （already=True）；他代标记/异身份/无行/活跃预留=LeaseConflict 零写。"""
    fd = acquire_decision_lock(state_dir)
    try:
        now = clock()
        leases = _load_leases(state_dir)
        rec = leases.get(resource_key)
        if (not _valid_row(rec)
                or rec.get("root") != root
                or rec.get("instance_id") != instance_id
                or rec.get("generation") != generation
                or rec.get("state") not in ("lease", "pending_verify")):
            raise LeaseConflict(
                f"资源 {resource_key} 无同身份可标记行——CAS 拒绝，原账未改")
        m = rec.get("reclaiming")
        if isinstance(m, dict) and m.get("generation") == generation:
            return {"marked": True, "already": True, "mark": dict(m)}
        if isinstance(m, dict):
            raise LeaseConflict(
                f"资源 {resource_key} 存在他代 reclaiming 标记——并发冲突，"
                "原账未改")
        rec["reclaiming"] = {"generation": generation, "actor": actor,
                             "marked_at": now}
        leases[resource_key] = rec
        _save_leases(state_dir, leases)
        return {"marked": True, "mark": dict(rec["reclaiming"])}
    finally:
        release_decision_lock(fd)


def _claim_validate(rec, *, root: str, instance_id: str,
                    generation: int) -> str | None:
    """claim 面完整身份核（整体层 8207054716③：不再只认 key+任意
    reclaiming）——行在、状态可回收、root/instance/generation 全符、
    标记同代。通过返回 None，否则返回拒绝原因。"""
    if (not _valid_row(rec)
            or rec.get("state") not in ("lease", "pending_verify")
            or rec.get("root") != root
            or rec.get("instance_id") != instance_id
            or rec.get("generation") != generation):
        return "identity_mismatch"
    m = rec.get("reclaiming")
    if not isinstance(m, dict):
        return "no_reclaiming_mark"
    if m.get("generation") != generation:
        return "mark_generation_mismatch"
    return None


def claim_signal(state_dir: str, *, resource_key: str, owner: str,
                 root: str, instance_id: str, generation: int,
                 clock=time.time) -> dict:
    """R4c-b §3.1 信号唯一领取（整体层 8205700450①A）：decision lock 内
    首领取者得 signal_owner；后续领取返回已领 owner（非 owner 只恢复核
    不发信号）。无 reclaiming 标记/行身份不符/他代标记=LeaseConflict
    零写（8207054716③：claim 核完整行身份与标记同代）。"""
    fd = acquire_decision_lock(state_dir)
    try:
        now = clock()
        leases = _load_leases(state_dir)
        rec = leases.get(resource_key)
        reason = _claim_validate(rec, root=root, instance_id=instance_id,
                                 generation=generation)
        if reason is not None:
            raise LeaseConflict(
                f"资源 {resource_key} 信号领取拒绝（{reason}）——原账未改")
        m = rec["reclaiming"]
        if m.get("signal_owner"):
            return {"claimed": False, "owner": m["signal_owner"]}
        m["signal_owner"] = owner
        m["signal_claimed_at"] = now
        leases[resource_key] = rec
        _save_leases(state_dir, leases)
        return {"claimed": True, "owner": owner}
    finally:
        release_decision_lock(fd)


def claim_and_persist(state_dir: str, *, resource_key: str, owner: str,
                      root: str, instance_id: str, generation: int,
                      receipt: dict, clock=time.time) -> dict:
    """F4 同票①：claim+sent 同一锁内**原子事务**（单次落盘——claim 后
    persist 失败不留「领取在而收据缺」卡死行）。历史卡死行（claim 在而
    收据缺/not_sent=可证未发接管）允许换 owner 接管；sent 已在=已领取
    零写返回在册 owner。收据内嵌 signal_owner 绑定领取者。"""
    fd = acquire_decision_lock(state_dir)
    try:
        now = clock()
        leases = _load_leases(state_dir)
        rec = leases.get(resource_key)
        reason = _claim_validate(rec, root=root, instance_id=instance_id,
                                 generation=generation)
        if reason is not None:
            raise LeaseConflict(
                f"资源 {resource_key} 信号领取拒绝（{reason}）——原账未改")
        m = rec["reclaiming"]
        prev = m.get("signal_owner")
        pr = rec.get("reclaim_receipt")
        if prev and isinstance(pr, dict) and pr.get("attempt") == "sent":
            return {"claimed": False, "owner": prev}
        if isinstance(pr, dict) and pr.get("attempt") == "confirmed_exit":
            # 8209308884①：confirmed 不可回退——verifier 结论不可被领取面
            # 降级/换 owner 重写；已核退场恢复=纯收口（不重领信号）
            return {"claimed": False, "reason": "already_confirmed",
                    "owner": prev}
        # 未领取，或领取在而收据缺/not_sent（可证未发）→ 接管/首领
        if (receipt.get("instance_id") != rec.get("instance_id")
                or receipt.get("generation") != rec.get("generation")):
            return {"claimed": False, "reason": "receipt_identity_mismatch"}
        m["signal_owner"] = owner
        m["signal_claimed_at"] = now
        receipt = {**dict(receipt), "attempt": "sent",
                   "signal_owner": owner, "persisted_at": now}
        rec["reclaim_receipt"] = receipt
        leases[resource_key] = rec
        _save_leases(state_dir, leases)          # claim+sent 同次落盘
        return {"claimed": True, "owner": owner, "persisted": True,
                "receipt": dict(receipt), "mark": dict(m)}
    finally:
        release_decision_lock(fd)


def retract_signal(state_dir: str, *, resource_key: str, owner: str,
                   root: str, instance_id: str, generation: int,
                   clock=time.time) -> dict:
    """整体层 8207054716③1B：确定未发信号的 guard 失败撤销——sent 改写
    not_sent+释放 claim（可证未发：信号只在 sent 持久后、由 owner 发出；
    owner 亲证未发才可撤）。非 owner/异身份/收据已 confirmed=拒绝零写。"""
    fd = acquire_decision_lock(state_dir)
    try:
        now = clock()
        leases = _load_leases(state_dir)
        rec = leases.get(resource_key)
        reason = _claim_validate(rec, root=root, instance_id=instance_id,
                                 generation=generation)
        if reason is not None:
            return {"retracted": False, "reason": reason}
        m = rec["reclaiming"]
        if m.get("signal_owner") != owner:
            return {"retracted": False, "reason": "not_signal_owner"}
        pr = rec.get("reclaim_receipt")
        if isinstance(pr, dict) and pr.get("attempt") == "confirmed_exit":
            return {"retracted": False, "reason": "already_confirmed"}
        if isinstance(pr, dict) and pr.get("attempt") == "sent":
            pr = {**pr, "attempt": "not_sent", "retracted_at": now}
            rec["reclaim_receipt"] = pr
        m.pop("signal_owner", None)
        m.pop("signal_claimed_at", None)
        leases[resource_key] = rec
        _save_leases(state_dir, leases)
        return {"retracted": True}
    finally:
        release_decision_lock(fd)


def persist_receipt(state_dir: str, *, resource_key: str, receipt: dict,
                    clock=time.time) -> dict:
    """事务收据行内持久化（整体层 8205700450④ + 8207054716③状态迁移绑定
    ——收据与标记同域原子写；**允许迁移**：sent（须 signal 领取者身份/
    首写或 not_sent 重试）→ confirmed_exit（须 sent 在案且同 signal_owner
    链，不可重写）；跨代/异身份/无标记/跳段=拒绝零写。confirmed 只能由
    统一 verifier 完成段在 sent 基础上产生，不可信调用方 dict 不构成
    独立回收依据）。"""
    fd = acquire_decision_lock(state_dir)
    try:
        now = clock()
        leases = _load_leases(state_dir)
        rec = leases.get(resource_key)
        if not _valid_row(rec) or not isinstance(rec.get("reclaiming"),
                                                 dict):
            return {"persisted": False, "reason": "no_reclaiming_mark"}
        if (receipt.get("instance_id") != rec.get("instance_id")
                or receipt.get("generation") != rec.get("generation")):
            return {"persisted": False, "reason": "receipt_identity_mismatch"}
        attempt = receipt.get("attempt")
        m = rec["reclaiming"]
        prev = rec.get("reclaim_receipt")
        if attempt == "sent":
            if m.get("signal_owner") is None:
                return {"persisted": False,
                        "reason": "signal_not_claimed"}
            if receipt.get("signal_owner") != m.get("signal_owner"):
                return {"persisted": False, "reason": "signal_owner_mismatch"}
            if isinstance(prev, dict) and prev.get("attempt") not in (
                    "not_sent",):
                return {"persisted": False, "reason": "receipt_exists"}
        elif attempt == "confirmed_exit":
            # 8210729022①/F4⑤：通用收据写入口不再接受 confirmed——授权
            # 完成只经由受约束事务入口（reclaim_completion：入口内实际
            # verifier 核验+本次 mark/attempt 绑定）；收据仅恢复定位
            return {"persisted": False,
                    "reason": "confirm_via_transaction_entry"}
        else:
            return {"persisted": False, "reason": "attempt_not_allowed"}
        rec["reclaim_receipt"] = {**dict(receipt), "persisted_at": now}
        leases[resource_key] = rec
        _save_leases(state_dir, leases)
        return {"persisted": True}
    finally:
        release_decision_lock(fd)


def reclaim_completion(state_dir: str, *, resource_key: str, root: str,
                       instance_id: str, generation: int, mark: dict,
                       receipt: dict, verifiers: dict, stages: dict,
                       clock=time.time) -> dict:
    """唯一受约束完成入口（8210729022①②/F4⑤：确认与释放不再可由通用
    收据写+删行原语拼装）。单一 decision lock 段内按序：

    1. **事务归属先核**（先于一切副作用）：行在/状态可回收/root/instance/
       generation 全符 + 原 CAS 持有 mark 与行 reclaiming **全 dict 相等**
       ——标记变动=归属失守，拒绝零写（账本字节不变，零回调）。
    2. **入口内实际执行 verifier**：exit/resource/identity 三个回调逐一
       调用（须全数在册且 callable；返回非真/抛异常=核验失败）——失败
       零写零回调（收据不推进、容器与账面阶段不触碰）。
    3. **顺序协调可恢复阶段**（回调由调用方注入，锁内有界）：confirmed
       收据行内持久（sent→confirmed 迁移/confirmed 幂等沿用；绑定本次
       mark/signal_owner/verifier 结论）→ container 阶段 → ledger 阶段
       （回调收到最终收据）→ **物理删行最后**。任一阶段失败=保留阻断
       （行内 confirmed 在=恢复定位，同代重入按行重核恢复），不删行。

    收据仅用于恢复定位；删除授权只经由本入口。锁内回调须有界（不得长
    等待/重入宿主锁）。"""
    fd = acquire_decision_lock(state_dir)
    try:
        now = clock()
        leases = _load_leases(state_dir)
        rec_row = leases.get(resource_key)
        if (not _valid_row(rec_row)
                or rec_row.get("resource_key") != resource_key
                or rec_row.get("state") not in ("lease", "pending_verify")
                or rec_row.get("root") != root
                or rec_row.get("instance_id") != instance_id
                or rec_row.get("generation") != generation):
            return {"released": False, "reason": "identity_mismatch"}
        m = rec_row.get("reclaiming")
        if not isinstance(m, dict) or dict(mark or {}) != m:
            return {"released": False, "reason": "mark_mismatch"}
        if not isinstance(verifiers, dict):
            return {"released": False, "reason": "verifier_required"}
        conclusions = {}
        for name in ("exit", "resource", "identity"):
            fn = verifiers.get(name)
            if not callable(fn):
                return {"released": False,
                        "reason": f"verifier_{name}_required"}
            try:
                ok = fn()
            except Exception:
                ok = False
            if ok is not True:
                return {"released": False,
                        "reason": f"verifier_{name}_failed"}
            conclusions[name] = "pass"
        prev = rec_row.get("reclaim_receipt")
        if isinstance(prev, dict) and prev.get("attempt") == "confirmed_exit" \
                and prev.get("instance_id") == instance_id \
                and prev.get("generation") == generation:
            final = dict(prev)                    # 幂等沿用（confirmed 不可重写）
        else:
            base = dict(receipt or {})
            if (base.get("instance_id") != instance_id
                    or base.get("generation") != generation):
                return {"released": False,
                        "reason": "receipt_identity_mismatch"}
            final = {**base, "attempt": "confirmed_exit",
                     "signal_owner": m.get("signal_owner"),
                     "verifier": conclusions, "mark": dict(m),
                     "confirmed_at": now}
        rec_row["reclaim_receipt"] = final
        leases[resource_key] = rec_row
        try:
            _save_leases(state_dir, leases)       # 阶段①：收据行内持久
        except OSError:
            return {"released": False, "reason": "receipt_write_failed"}
        stages = stages if isinstance(stages, dict) else {}
        for name in ("container", "ledger"):
            fn = stages.get(name)
            if not callable(fn):
                return {"released": False,
                        "reason": f"stage_{name}_failed",
                        "receipt": dict(final)}
            try:
                ok = fn(final)
            except Exception:
                ok = False
            if ok is not True:
                return {"released": False,
                        "reason": f"stage_{name}_failed",
                        "receipt": dict(final)}
        leases = _load_leases(state_dir)          # 阶段回调可能耗时——重读
        rec_row = leases.get(resource_key)
        if (not _valid_row(rec_row)
                or rec_row.get("resource_key") != resource_key
                or rec_row.get("root") != root
                or rec_row.get("instance_id") != instance_id
                or rec_row.get("generation") != generation):
            return {"released": False, "reason": "identity_mismatch"}
        m_now = rec_row.get("reclaiming")
        if not isinstance(m_now, dict) or dict(mark or {}) != m_now:
            return {"released": False, "reason": "mark_mismatch",
                    "receipt": dict(final)}
        del leases[resource_key]                  # 阶段④：物理删行最后
        try:
            _save_leases(state_dir, leases)
        except OSError:
            return {"released": False, "reason": "delete_write_failed",
                    "receipt": dict(final)}
        return {"released": True, "confirmed": True,
                "receipt": dict(final)}
    finally:
        release_decision_lock(fd)


def lookup(state_dir: str, resource_key: str):
    """账本现状读（原子替换保证读一致性；无记录返回 None）。"""
    return _load_leases(state_dir).get(resource_key)


_HOLDER_FIELDS = ("pid", "start_time")  # 白名单：额外键不入账本（Mac 票建议④）


def _valid_holder(holder) -> bool:
    """holder 证据形状：dict + pid 整数且在 [1, _PID_MAX] + start_time 有限
    非负数值（负数/非有限/畸形/布尔全拒——异常 PID 的活性判定归三态面按
    unknown 不探测）。"""
    st = holder.get("start_time") if isinstance(holder, dict) else None
    return (isinstance(holder, dict)
            and isinstance(holder.get("pid"), int)
            and not isinstance(holder.get("pid"), bool)
            and 1 <= holder["pid"] <= _PID_MAX
            and _legal_timevalue(st))


def commit(state_dir: str, *, resource_key: str, root: str,
           instance_id: str, generation: int, holder: dict,
           clock=time.time, commit_validator=None) -> dict:
    """发射后核验提交（决定锁内）：只允许**同一未过期预留**+**有效 holder**
    晋升。预留缺失/行非法/身份不符/holder 畸形 → 只读拒绝（原账不变）；
    同一预留身份的**迟到提交**（now ≥ expires_at，含边界）→ 行持久转
    pending_verify（已发射迟到待核验留痕）后拒绝——跨根拒绝方零写账零信号
    （K03/M03）。提交面零探测（活性核验归发射后核验路径）。时点纪律：晋升/
    过期判定以**持锁内采样**的 clock 为准——299s 请求、301s 获锁按过期处置。"""
    fd = acquire_decision_lock(state_dir)   # 退避=单调域（与账本墙钟解耦）
    try:
        now = clock()
        leases = _load_leases(state_dir)
        rec = leases.get(resource_key)
        if resource_key not in leases:
            raise LeaseConflict(
                f"资源 {resource_key} 无预留——核验提交须与发射预留同身份")
        if not _valid_row(rec):
            raise LeaseConflict(
                f"资源 {resource_key} 账本行非法——拒绝分配该键，原件未改")
        if not _valid_holder(holder):
            raise LeaseConflict(
                f"holder 证据无效（{holder!r}）——拒绝晋升，原账未改")
        if (rec.get("state") != "reserved"
                or rec.get("root") != root
                or rec.get("instance_id") != instance_id
                or rec.get("generation") != generation):
            raise LeaseConflict(
                f"资源 {resource_key} 无匹配预留——核验提交须与发射预留同身份"
                "（跨根/跨身份零写账零信号）")
        if now >= rec.get("expires_at", 0):
            # 同一预留身份迟到提交：行持久转 pending_verify（待核验留痕），
            # 不晋升租约——现场身份不足的预留进入待核验（plan §3 P1）。
            # 已过形状校验的 holder 白名单持久化进行内（RED-3 分段票②）：
            # 否则行内无证据，reconcile/resolve 恒 unknown 无法凭账回收/晋升。
            rec["state"] = "pending_verify"
            rec["pending_reason"] = "late_commit_after_ttl"
            rec["observed_at"] = now
            rec["holder"] = {k: holder[k] for k in _HOLDER_FIELDS}
            leases[resource_key] = rec
            _save_leases(state_dir, leases)
            raise LeaseConflict(
                f"资源 {resource_key} 预留已过期——已发射迟到待核验：行转"
                " pending_verify 留痕，晋升拒绝")
        # §3.2 实现票①（8194029034/F4）：锁内晋升前重核 commit_validator
        #（单调 deadline 贯穿到锁内——锁等待跨 deadline 而 TTL 未过时亦不
        # 晋升）；无 validator legacy 形不变。拒绝=同身份转 pending_verify
        # 留 holder（与 TTL 迟到同族路径），B 零接管。
        if commit_validator is not None:
            try:
                ok = bool(commit_validator())
            except Exception as exc:  # noqa: BLE001 — validator 异常=拒绝晋升
                ok = False
                validator_note = f"（validator 异常：{exc!r}）"
            else:
                validator_note = ""
            if not ok:
                rec["state"] = "pending_verify"
                rec["pending_reason"] = "commit_validator_rejected"
                rec["observed_at"] = now
                rec["holder"] = {k: holder[k] for k in _HOLDER_FIELDS}
                leases[resource_key] = rec
                _save_leases(state_dir, leases)
                raise LeaseConflict(
                    "锁内晋升前重核未过——同身份转 pending_verify 留 holder"
                    "（deadline 超窗/validator 拒绝"
                    f"{validator_note}），晋升拒绝")
            # 补充票③①（8197775877）：validator 自身耗时（docker inspect
            # 等）可越过 expires_at——TTL 判定为晋升前最后一跳：validator
            # 通过后重采 clock，走同一过期/pending 路径复核
            now = clock()
            if now >= rec.get("expires_at", 0):
                rec["state"] = "pending_verify"
                rec["pending_reason"] = "late_commit_after_ttl"
                rec["observed_at"] = now
                rec["holder"] = {k: holder[k] for k in _HOLDER_FIELDS}
                leases[resource_key] = rec
                _save_leases(state_dir, leases)
                raise LeaseConflict(
                    f"资源 {resource_key} 预留已过期（validator 耗时越窗"
                    "复核）——行转 pending_verify 留痕，晋升拒绝")
        row = {**rec, "state": "lease",
               "holder": {k: holder[k] for k in _HOLDER_FIELDS},
               "committed_at": now}
        row.pop("expires_at", None)
        leases[resource_key] = row
        _save_leases(state_dir, leases)
        return dict(row)
    finally:
        release_decision_lock(fd)


def _default_liveness(holder: dict) -> str:
    """缺省现场活性：PID 形状先核（整数且 [1, _PID_MAX]）——形外按 unknown
    **不探测**（os.kill 零调用）；形内 pid 存活=alive、不存在=exited、
    探测异常=unknown。（start_time 双核与容器形态归 Task 3 接线。）"""
    pid = holder.get("pid") if isinstance(holder, dict) else None
    if (not isinstance(pid, int) or isinstance(pid, bool)
            or not 1 <= pid <= _PID_MAX):
        return "unknown"
    try:
        os.kill(pid, 0)
        return "alive"
    except ProcessLookupError:
        return "exited"
    except (PermissionError, OSError):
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
