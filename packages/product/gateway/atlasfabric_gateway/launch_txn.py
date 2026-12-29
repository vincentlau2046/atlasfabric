"""本地推理 P1 · L1 发射事务（plan §3 P1「发射预留→核验→提交」，K03/K06）。

序列（plan.md:55）：锁外预拉取/等待（调用方自担）→ 锁内预留
（host_leases.reserve：记录实例/端口/运行代）→ 发射（launcher 回调，决定锁
外——预留行本身即此窗口的占用证据）→ 重取锁按预留身份核验提交
（host_leases.commit：实际 PID/启动时间/运行代 → 运行租约）；之间预留持续
有效（TTL 300s；过期=失活跃阻断非空闲证据）。

失败处置定形（F4 修正 plan.md:55 / acceptance.md:22）：launcher 异常≠未发射
——仅 launcher 抛 LaunchNotStarted（契约：仅在确定未创建任何运行对象时抛出）
且行仍为本次预留时撤销；已创建后抛错/超时/证据形状不足一律同身份转
pending_verify 保留阻断证据（无法写账时原预留仍阻断）；核实旧代结束且资源
可用后才可回收（resolve_pending / reconcile_pending 三态；回收不改新代）。

实例身份（plan.md:51）：canonical_fingerprint 与 engines._spec_fp 同源
（canonical json sha256 前 16 位——engines 侧接线时收敛为共享 helper，改一处
须同步两处）；实例记录持久化（原子写+fsync、损坏拒绝原件不变、0600）。

本模块纯标准库；state_dir 注入（默认同 host_leases 共享域）。零凭据入账。
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import uuid

from . import device_contract
from . import host_leases
from .host_leases import (LeaseConflict, _default_liveness, _ensure_dir,
                          _HOLDER_FIELDS, _valid_holder)

__all__ = ["LaunchNotStarted", "CommitConflict",
           "InstanceRecordUnusable", "launch",
           "cancel_reservation", "resolve_pending", "reconcile_pending",
           "canonical_fingerprint", "new_instance_record",
           "save_instance_record", "load_instance_record", "bump_generation"]


class CommitConflict(LeaseConflict):
    """post-spawn 提交面冲突（补充票 8187298149①）：运行对象已创建——调用
    方须按 pending_reclaim 处置（保留对象与账面），不得按未创建 StartFailed
    分流。reserve/validator 面冲突仍是本类父级 LeaseConflict（pre-spawn）。"""


class LaunchNotStarted(Exception):
    """launcher 契约异常：仅在确定未创建任何运行对象（进程/容器）时抛出
    ——发射事务据此撤销本次预留（资源立即可再预留）。创建之后的失败一律
    抛普通异常：事务转 pending_verify 保留阻断证据，绝不当作未发射。"""


class InstanceRecordUnusable(Exception):
    """实例记录损坏/不可读/顶层非法——拒绝使用，原件字节不变。"""


def _note(exc: BaseException, text: str) -> None:
    """附加留痕（PEP 678 __notes__）；附加失败不掩盖主异常。"""
    try:
        notes = getattr(exc, "__notes__", None)
        if notes is None:
            notes = []
            exc.__notes__ = notes
        notes.append(text)
    except Exception:  # noqa: BLE001 — 留痕尽力而为
        pass


def launch(state_dir: str, *, root: str, resource_key: str,
           instance_id: str, port: int, generation: int, launcher,
           clock=time.time, ttl_s: float = host_leases.RESERVATION_TTL_S,
           validator=None,
           commit_validator_factory=None) -> dict:
    """发射事务：锁内预留 → launcher 发射（锁外）→ 重取锁核验提交。

    预留/租约/待核验冲突 → LeaseConflict 且 launcher 零调用零写账（B 面零
    信号）；launcher 未创建即失败（LaunchNotStarted）→ 撤销本次预留后原样
    传播；已创建后失败/证据形状不足 → 同身份转 pending_verify 保留阻断证据
    后原样传播（写不进则原预留仍阻断）；提交面迟到（TTL 过期）→ 行转
    pending_verify（host_leases.commit 定形）后拒绝。

    清理路径纪律（RED-3 分段票①）：撤销/标记失败**只附加 __notes__**，绝不
    顶替 launcher 原始异常（类型与 traceback 保留），也绝不因清理失败转回收
    或清除占用——改不动的行原样保留（仍阻断）。"""
    host_leases.reserve(state_dir, root=root, resource_key=resource_key,
                        instance_id=instance_id, port=port,
                        generation=generation, clock=clock, ttl_s=ttl_s,
                        validator=validator)
    ctx = {"resource_key": resource_key, "root": root,
           "instance_id": instance_id, "port": port, "generation": generation}
    try:
        holder = launcher(ctx)
    except LaunchNotStarted as orig:
        try:
            cancel_reservation(state_dir, resource_key=resource_key,
                               root=root, instance_id=instance_id,
                               generation=generation)
        except BaseException as cancel_exc:  # noqa: BLE001 — 原异常优先
            _note(orig, f"预留撤销未完成（行保留仍阻断，不转回收）："
                        f"{cancel_exc!r}")
        raise
    except BaseException as orig:
        # 已创建或未可知——保留阻断证据（同身份转待核验；写不进则原预留
        # 仍阻断）。_mark_pending 不抛；原始异常类型与 traceback 原样传播。
        result = _mark_pending(state_dir, resource_key=resource_key,
                               root=root, instance_id=instance_id,
                               generation=generation,
                               reason="launch_failed_after_spawn", clock=clock,
                               holder=ctx.get("holder"))
        if not result.get("marked"):
            _note(orig, f"pending 标记未完成（原预留仍阻断）："
                        f"{result.get('reason')}")
        raise
    if not _valid_holder(holder):
        # 证据形状边界：身份不足=阻断证据转待核验（不晋升、不回收）。
        # 文案与实际行一致（点核票 8179127039）：标记失败如实注明
        # 「标记未完成，原预留仍阻断」，不得谎称已转。
        result = _mark_pending(state_dir, resource_key=resource_key,
                               root=root, instance_id=instance_id,
                               generation=generation,
                               reason="identity_insufficient", clock=clock)
        if result.get("marked"):
            detail = "已转 pending_verify（身份不足保留阻断证据）"
        else:
            detail = (f"pending 标记未完成（原预留仍阻断）："
                      f"{result.get('reason')}")
        raise CommitConflict(
            f"launcher 证据形状不足（{holder!r}）——{detail}")
    # §3.2 实现票①：锁内晋升前重核——commit_validator 由 factory 依 ctx
    # 构造（engines 闭包持 deadline；host_leases.commit 持锁内、晋升前执行）
    cv = commit_validator_factory(ctx) if commit_validator_factory else None
    try:
        return host_leases.commit(state_dir, resource_key=resource_key,
                                  root=root, instance_id=instance_id,
                                  generation=generation, holder=holder,
                                  clock=clock, commit_validator=cv)
    except LeaseConflict as exc:
        # 补充票 8187298149①：post-spawn 提交面冲突=运行对象已创建——
        # 调用方按 pending_reclaim 处置（保留对象与账面），不笼统 StartFailed
        raise CommitConflict(str(exc)) from exc
    except (host_leases.OwnershipBusy, OSError) as exc:
        # 补充票②B（8195600399）：决策锁忙/写账 OSError 与同族分流——
        # 尽力 pending 留 holder（失败留痕不改原行），CommitConflict 保
        # 原异常链 → engines 面 pending_reclaim 409
        result = _mark_pending(state_dir, resource_key=resource_key,
                               root=root, instance_id=instance_id,
                               generation=generation,
                               reason=(f"commit_write_failed:"
                                       f"{exc.__class__.__name__}"),
                               clock=clock, holder=holder)
        if not result.get("marked"):
            _note(exc, f"pending 标记未完成（原预留仍阻断）："
                       f"{result.get('reason')}")
        raise CommitConflict(str(exc)) from exc


def cancel_reservation(state_dir: str, *, resource_key: str, root: str,
                       instance_id: str, generation: int) -> dict:
    """撤销**本次预留**（同身份 reserved 行）——仅确定未创建运行对象时可用
    （launcher 抛 LaunchNotStarted / 调用方预检失败）。他身份/已转态/无记录
    → cancelled=False 零写（原行保留，仍阻断）。"""
    fd = host_leases.acquire_decision_lock(state_dir)
    try:
        leases = host_leases._load_leases(state_dir)
        rec = leases.get(resource_key)
        if (not host_leases._valid_row(rec)
                or rec.get("state") != "reserved"
                or rec.get("root") != root
                or rec.get("instance_id") != instance_id
                or rec.get("generation") != generation):
            return {"cancelled": False, "reason": "not_own_active_reservation"}
        del leases[resource_key]
        host_leases._save_leases(state_dir, leases)
        return {"cancelled": True}
    finally:
        host_leases.release_decision_lock(fd)


def _mark_pending(state_dir: str, *, resource_key: str, root: str,
                  instance_id: str, generation: int, reason: str,
                  clock=time.time, holder=None) -> dict:
    """同身份 reserved→pending_verify（阻断证据留痕）。**绝不抛出**（RED-3
    分段票①：锁获取/读账/写盘任一失败都不得顶替 launcher 原始异常）——失败
    如实随返回值留痕，原行未被本函数改动即仍阻断。追加票②（8195600399②）：
    holder 算出即存 ctx——转待核验时随行持久化有效 holder 白名单（凭账可
    核；无效/缺失不写，行内既有值保留）。"""
    fd = None
    try:
        fd = host_leases.acquire_decision_lock(state_dir)
        now = clock()
        leases = host_leases._load_leases(state_dir)
        rec = leases.get(resource_key)
        if (not host_leases._valid_row(rec)
                or rec.get("state") != "reserved"
                or rec.get("root") != root
                or rec.get("instance_id") != instance_id
                or rec.get("generation") != generation):
            return {"marked": False, "reason": "not_own_active_reservation"}
        rec["state"] = "pending_verify"
        rec["pending_reason"] = reason
        rec["observed_at"] = now
        if holder is not None and _valid_holder(holder):
            rec["holder"] = {k: holder[k] for k in _HOLDER_FIELDS
                             if k in holder}
        leases[resource_key] = rec
        host_leases._save_leases(state_dir, leases)
        return {"marked": True}
    except Exception as e:  # noqa: BLE001 — 标记失败不掩盖原始异常；
        # 原预留行（未被本函数改动）仍阻断，失败如实随返回值留痕
        return {"marked": False, "reason": f"ledger_error:{e}"}
    finally:
        if fd is not None:
            try:
                host_leases.release_decision_lock(fd)
            except OSError:
                pass


def _resolve_evidence(holder, rec):
    """证据归并（RED-3 分段票②收严）：显式入参优先；仅无入参才回退行内
    holder；形状门先于 liveness——无效/畸形证据=None（不把任意行内值交给
    os.kill，注入判定也无证据可用）。"""
    evidence = holder if holder is not None else None
    if evidence is None and isinstance(rec, dict):
        rh = rec.get("holder")
        evidence = rh if isinstance(rh, dict) else None
    if evidence is not None and not _valid_holder(evidence):
        evidence = None
    return evidence


def _safe_occupancy_rows(prober):
    """采集边界（R4c-a 修复③ 8200220493；Mac 第三头 8201542924① 补 uuid
    归属）：prober 异常/非 list/项非 dict/非法 pid/uuid 非非空 str →
    None（unknown，不猜不逃逸；异常不当 clear）。保留 {pid, uuid} 行供
    占用面做卡归属核（同 PID 错卡不得通过）。"""
    try:
        rows = prober()
    except Exception:  # noqa: BLE001 — reader 异常=观测失败
        return None
    if not isinstance(rows, list):
        return None
    out = []
    for r in rows:
        if not isinstance(r, dict):
            return None
        pid = r.get("pid")
        uuid = r.get("uuid")
        if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
            return None
        if not isinstance(uuid, str) or not uuid.strip():
            return None
        out.append({"pid": pid, "uuid": uuid})
    return out


def _safe_holder_verdict(pid, start_time, *, exists, stat_reader):
    """holder 双核采集边界：reader/exists 异常 → unknown（不逃逸）。"""
    try:
        return device_contract.holder_verdict(pid, start_time,
                                              exists=exists,
                                              stat_reader=stat_reader)
    except Exception:  # noqa: BLE001 — 证据边界异常=unknown
        return "unknown"


def _safe_resource_available(probes):
    """资源探针采集边界：形状非法/异常 → unknown。"""
    try:
        return device_contract.resource_available_verdict(probes)
    except Exception:  # noqa: BLE001 — 形状门在 verdict；异常兜 unknown
        return "unknown"


# Mac 票 8182291301②「冻结不留可调用死路径」：R4b 不提供任何租约删除
# 原语（含私有形）——就绪失败专属回滚事务的账本对齐在 R4c 完整 verifier
# 内实现；过渡期回滚未全证即保留阻断（lease 恒活跃，不误放资源）。


def resolve_pending(state_dir: str, *, resource_key: str, root: str,
                    instance_id: str, generation: int, holder,
                    clock=time.time, liveness=None, stat_reader=None,
                    exists=None, occupancy_prober=None,
                    resource_probes=None, expected_fingerprint=None,
                    observed_identity=None) -> dict:
    """同身份待核验处置（三态；R4c-a §2/§5.1 行为收紧，API/返回形兼容）：
    现场 alive 且 holder 证据形状完整 → 晋升运行租约；liveness 判 exited
    **不再单证据删行**——完整回收 verifier（holder 双核 exited ∧ 资源
    clear ∧ identity match）通过才删行；缺 reader/探针=unknown 保留（失败
    关闭：无 reader 不构成回收证据）。liveness 注入仅测试 seam——注入
    exited 但 verifier 不齐仍不回收。reasons 随 unknown 返回（运营可见）。
    跨身份/无待核验行 → LeaseConflict 零写。"""
    fd = host_leases.acquire_decision_lock(state_dir)
    try:
        now = clock()
        leases = host_leases._load_leases(state_dir)
        rec = leases.get(resource_key)
        if (not host_leases._valid_row(rec)
                or rec.get("state") != "pending_verify"
                or rec.get("root") != root
                or rec.get("instance_id") != instance_id
                or rec.get("generation") != generation):
            raise LeaseConflict(
                f"资源 {resource_key} 无同身份待核验行——处置拒绝，原账未改")
        # Mac 8201542924①：原行 resource_key 与查找键绑定核——缺失/畸形/
        # 不符不得晋升或删行（不能用查找键替代原行值）
        row_key = rec.get("resource_key")
        if not isinstance(row_key, str) or not row_key \
                or row_key != resource_key:
            return {"resolved": "unknown", "observed_at": now,
                    "reason": "row_resource_key_mismatch"}
        evidence = _resolve_evidence(holder, rec)
        if evidence is None:
            return {"resolved": "unknown", "observed_at": now,
                    "reason": "no_valid_evidence"}  # 零写，仍阻断
        # Mac 8200193721+整体层复核②：holder 证据绑定待回收行——行内
        # holder 缺失/畸形=无账面身份绑定，显式证据不得单独替代（unknown
        # 零写）；有效行内 holder 与显式的 PID/start_time 任一冲突=零写
        # 零信号（不得借无关已退出对象删行内旧 holder 的行）
        row_holder = rec.get("holder")
        if not isinstance(row_holder, dict) \
                or not host_leases._valid_holder(row_holder):
            return {"resolved": "unknown", "observed_at": now,
                    "reason": "holder_not_bound_to_row",
                    "reasons": ["row_holder_missing_or_malformed"]}
        if evidence.get("pid") != row_holder.get("pid") \
                or evidence.get("start_time") \
                != row_holder.get("start_time"):
            return {"resolved": "unknown", "observed_at": now,
                    "reason": "holder_not_bound_to_row",
                    "reasons": ["holder_conflicts_with_row_holder"]}
        verdict = (liveness or _default_liveness)(evidence)
        if verdict not in ("alive", "exited", "unknown"):
            verdict = "unknown"
        if verdict == "alive":
            # R4c-a 修复④：alive 晋升同走双核——PID 复用（start_time 不
            # 符）/缺 reader 不晋升（保留 pending；PID-only 不构成晋升证据）
            if exists is not None and stat_reader is not None:
                hv_alive = _safe_holder_verdict(
                    evidence["pid"], evidence.get("start_time"),
                    exists=exists, stat_reader=stat_reader)
            else:
                hv_alive = "unknown"
            if hv_alive != "alive":
                return {"resolved": "unknown", "observed_at": now,
                        "reason": "holder_doublecore_not_alive",
                        "reasons": [f"holder={hv_alive!r}"]}  # 零写
            # 整体层复核①+Mac 第三头①：alive 晋升核现场归属/外部占用
            #（不是回收，不要求 resource.free）——holder 实际占用**声明
            # 卡**（resource_key 的 gpu:<uuid> 目标，_same_uuid 同口径）
            # 且无他卡/外部 compute 行；观测缺/空=现场证据不齐 unknown
            if occupancy_prober is not None:
                live_rows = _safe_occupancy_rows(occupancy_prober)
                if not live_rows:
                    return {"resolved": "unknown", "observed_at": now,
                            "reason": "live_occupancy_unknown",
                            "reasons": ["live_occupancy_unobservable"]}
                target_uuid = resource_key[len("gpu:"):] \
                    if resource_key.startswith("gpu:") else ""
                if not target_uuid:
                    return {"resolved": "unknown", "observed_at": now,
                            "reason": "live_occupancy_unknown",
                            "reasons": ["target_uuid_unresolvable"]}
                mine_rows = [r for r in live_rows
                             if r["pid"] == evidence["pid"]]
                if not mine_rows:
                    return {"resolved": "unknown", "observed_at": now,
                            "reason": "live_occupancy_unknown",
                            "reasons": ["holder_not_on_compute_face"]}
                if any(not device_contract._same_uuid(r["uuid"], target_uuid)
                       for r in mine_rows):
                    return {"resolved": "unknown", "observed_at": now,
                            "reason": "live_occupancy_unknown",
                            "reasons": ["holder_on_wrong_device"]}
                if any(r["pid"] != evidence["pid"] for r in live_rows):
                    return {"resolved": "unknown", "observed_at": now,
                            "reason": "live_occupancy_unknown",
                            "reasons": ["external_compute_pid_present"]}
            else:
                return {"resolved": "unknown", "observed_at": now,
                        "reason": "live_occupancy_unknown",
                        "reasons": ["no_occupancy_reader"]}
            expected_alive = {"instance_id": rec.get("instance_id"),
                              "generation": rec.get("generation"),
                              "device_key": rec.get("resource_key"),
                              "port": rec.get("port"),
                              "config_fingerprint": expected_fingerprint}
            iv_alive = device_contract.reclaim_identity_verdict(
                expected_alive, observed_identity) \
                if observed_identity is not None else "unknown"
            if iv_alive != "match":
                return {"resolved": "unknown", "observed_at": now,
                        "reason": "live_identity_not_matched",
                        "reasons": [f"identity={iv_alive!r}"]}
            row = {**rec, "state": "lease",
                   "holder": {k: evidence[k] for k in _HOLDER_FIELDS},
                   "resolved_at": now}
            row.pop("expires_at", None)
            row.pop("pending_reason", None)
            leases[resource_key] = row
            host_leases._save_leases(state_dir, leases)
            return dict(row)
        if verdict == "exited":
            # R4c-a：完整回收 verifier（§2）——单证据不删行
            if exists is not None and stat_reader is not None:
                hv = _safe_holder_verdict(
                    evidence["pid"], evidence.get("start_time"),
                    exists=exists, stat_reader=stat_reader)
            else:
                hv = "unknown"          # 缺 reader=不构成回收证据
            if occupancy_prober is not None:
                occ_rows = _safe_occupancy_rows(occupancy_prober)
                pids = [r["pid"] for r in occ_rows] \
                    if occ_rows is not None else None
                occ = device_contract.external_occupancy_verdict(
                    {"compute_pids": pids, "managed_pids": []})
            else:
                occ = "unknown"
            avail = _safe_resource_available(resource_probes) \
                if resource_probes is not None else "unknown"
            # R4c-a 修复②：identity 须独立现核（observed_identity 注入；
            # 缺省 None=unknown——账面自证不构成回收证据）；账面参数一致
            # 性检查保留但不代替现核
            expected_id = {"instance_id": rec.get("instance_id"),
                           "generation": rec.get("generation"),
                           "device_key": rec.get("resource_key"),
                           "port": rec.get("port"),
                           "config_fingerprint": expected_fingerprint}
            iv = device_contract.reclaim_identity_verdict(
                expected_id, observed_identity) \
                if observed_identity is not None else "unknown"
            v = device_contract.reclaim_verdict(
                holder={"verdict": hv},
                resource={"occupancy": occ, "available": avail},
                identity={"verdict": iv})
            if v["verdict"] == "reclaimable":
                del leases[resource_key]
                host_leases._save_leases(state_dir, leases)
                return {"resolved": "reclaimed", "observed_at": now}
            return {"resolved": "unknown", "observed_at": now,
                    "reason": "reclaim_verifier_not_satisfied",
                    "reasons": v["reasons"]}  # 零写，仍阻断
        return {"resolved": "unknown", "observed_at": now}  # 零写，仍阻断
    finally:
        host_leases.release_decision_lock(fd)


def reconcile_pending(state_dir: str, resource_key: str, *, holder=None,
                      liveness=None, clock=time.time, stat_reader=None,
                      exists=None, occupancy_prober=None,
                      resource_probes=None, expected_fingerprint=None,
                      observed_identity=None) -> dict:
    """他根核验面（K04：持锁进程死亡后另一根进入核验）：过期预留/待核验行
    按现场证据三态——alive → busy（零写）；确已退出 → 回收（行移除、资源
    可用）；未知 → unknown（零写）。证据纪律同 resolve_pending：显式入参
    优先、无入参回退行内 holder、形状门先于 liveness——无有效证据=unknown
    零写（liveness 零调用，注入判定也不得无证据回收）。活跃预留（未过期）
    与租约恒 busy 零写（租约处置归旧 adopt/stop/reconcile 接线段）；无记录
    → no_record；非法行 → unknown 零写（不修复不覆盖）。"""
    fd = host_leases.acquire_decision_lock(state_dir)
    try:
        now = clock()
        leases = host_leases._load_leases(state_dir)
        if resource_key not in leases:
            return {"decision": "no_record", "observed_at": now}
        rec = leases.get(resource_key)
        if not host_leases._valid_row(rec):
            return {"decision": "unknown", "observed_at": now}
        # Mac 8201542924①：原行 resource_key 绑定核（缺失/畸形/不符→unknown）
        row_key = rec.get("resource_key")
        if not isinstance(row_key, str) or not row_key \
                or row_key != resource_key:
            return {"decision": "unknown", "observed_at": now,
                    "reason": "row_resource_key_mismatch"}
        if rec.get("state") == "lease":
            return {"decision": "busy", "observed_at": now}
        if (rec.get("state") == "reserved"
                and now < rec.get("expires_at", 0)):
            return {"decision": "busy", "observed_at": now}
        # 过期预留与待核验：证据形状门 → 现场三态
        evidence = _resolve_evidence(holder, rec)
        if evidence is None:
            return {"decision": "unknown", "observed_at": now,
                    "reason": "no_valid_evidence"}  # 零写，拒绝回收
        verdict = (liveness or _default_liveness)(evidence)
        if verdict not in ("alive", "exited", "unknown"):
            verdict = "unknown"
        if verdict == "alive":
            # R4c-a 修复④：alive/busy 面同源——双核一致才 busy；PID 复用/
            # 缺 reader → unknown（零写，不构成在跑证据）
            if exists is not None and stat_reader is not None:
                hv_alive = _safe_holder_verdict(
                    evidence["pid"], evidence.get("start_time"),
                    exists=exists, stat_reader=stat_reader)
            else:
                hv_alive = "unknown"
            if hv_alive != "alive":
                return {"decision": "unknown", "observed_at": now,
                        "reason": "holder_doublecore_not_alive"}
            # 整体层复核①+Mac 第三头①：reconcile alive/busy 面同源——
            # 声明卡归属+外部 compute 行/缺现场证据 → unknown（非 busy）
            if occupancy_prober is not None:
                live_rows = _safe_occupancy_rows(occupancy_prober)
                target_uuid = resource_key[len("gpu:"):] \
                    if resource_key.startswith("gpu:") else ""
                if (not live_rows or not target_uuid
                        or not any(r["pid"] == evidence["pid"]
                                   and device_contract._same_uuid(
                                       r["uuid"], target_uuid)
                                   for r in live_rows)
                        or any(r["pid"] != evidence["pid"]
                               for r in live_rows)):
                    return {"decision": "unknown", "observed_at": now,
                            "reason": "live_occupancy_unknown"}
            else:
                return {"decision": "unknown", "observed_at": now,
                        "reason": "live_occupancy_unknown"}
            # F4 8201321800①两入口：reconcile alive 现场 identity 同核
            #（与 resolve alive 同面——缺失/不符→unknown 非 busy）
            expected_alive = {"instance_id": rec.get("instance_id"),
                              "generation": rec.get("generation"),
                              "device_key": resource_key,
                              "port": rec.get("port"),
                              "config_fingerprint": expected_fingerprint}
            iv_alive = device_contract.reclaim_identity_verdict(
                expected_alive, observed_identity) \
                if observed_identity is not None else "unknown"
            if iv_alive != "match":
                return {"decision": "unknown", "observed_at": now,
                        "reason": "live_identity_not_matched"}
            return {"decision": "busy", "observed_at": now}
        if verdict == "exited":
            # Mac 8200193721+整体层复核②：holder 绑定检查（回收写路径）
            # ——行内 holder 缺失/畸形=无账面身份绑定，显式证据不得单独
            # 替代；有效行内与显式 PID/start_time 任一冲突=零写零信号
            row_holder = rec.get("holder")
            if not isinstance(row_holder, dict) \
                    or not host_leases._valid_holder(row_holder):
                return {"decision": "unknown", "observed_at": now,
                        "reason": "holder_not_bound_to_row"}
            if evidence.get("pid") != row_holder.get("pid") \
                    or evidence.get("start_time") \
                    != row_holder.get("start_time"):
                return {"decision": "unknown", "observed_at": now,
                        "reason": "holder_not_bound_to_row"}
            # R4c-a（§2/§5.1）：单证据不删行——完整回收 verifier；缺
            # reader/探针=unknown 保留（失败关闭）
            if exists is not None and stat_reader is not None:
                hv = _safe_holder_verdict(
                    evidence["pid"], evidence.get("start_time"),
                    exists=exists, stat_reader=stat_reader)
            else:
                hv = "unknown"
            if occupancy_prober is not None:
                occ_rows = _safe_occupancy_rows(occupancy_prober)
                pids = [r["pid"] for r in occ_rows] \
                    if occ_rows is not None else None
                occ = device_contract.external_occupancy_verdict(
                    {"compute_pids": pids, "managed_pids": []})
            else:
                occ = "unknown"
            avail = _safe_resource_available(resource_probes) \
                if resource_probes is not None else "unknown"
            # R4c-a 修复②：identity 须独立现核（observed_identity 注入）
            expected_id = {"instance_id": rec.get("instance_id"),
                           "generation": rec.get("generation"),
                           "device_key": rec.get("resource_key"),
                           "port": rec.get("port"),
                           "config_fingerprint": expected_fingerprint}
            iv = device_contract.reclaim_identity_verdict(
                expected_id, observed_identity) \
                if observed_identity is not None else "unknown"
            v = device_contract.reclaim_verdict(
                holder={"verdict": hv},
                resource={"occupancy": occ, "available": avail},
                identity={"verdict": iv})
            if v["verdict"] == "reclaimable":
                del leases[resource_key]
                host_leases._save_leases(state_dir, leases)
                return {"decision": "reclaimed", "observed_at": now}
            return {"decision": "unknown", "observed_at": now,
                    "reason": "reclaim_verifier_not_satisfied",
                    "reasons": v["reasons"]}  # 零写，仍阻断
        return {"decision": "unknown", "observed_at": now}
    finally:
        host_leases.release_decision_lock(fd)


def canonical_fingerprint(spec: dict) -> str:
    """配置指纹：canonical json（sort_keys+紧凑分隔符）sha256 前 16 位
    ——与 engines._spec_fp 同源（Q04 D2 形制；engines 侧接线时收敛为共享
    helper，改一处须同步两处）。"""
    canonical = json.dumps(spec, sort_keys=True, ensure_ascii=False,
                           separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def new_instance_record(config_fingerprint: str, clock=time.time) -> dict:
    """实例身份记录（plan.md:51）：稳定 instance_id + 运行代 1 起步。"""
    now = clock()
    return {"instance_id": uuid.uuid4().hex, "generation": 1,
            "config_fingerprint": config_fingerprint,
            "created_at": now, "updated_at": now}


def save_instance_record(path: str, rec: dict) -> None:
    """原子写（唯一临时名+fsync+replace；失败清理 tmp 不留泄；0600）。
    裸文件名（无目录段）直接落当前目录、不做目录创建/改权（Mac nit
    8178517219：makedirs("") 会炸，chmod cwd 是越权副作用）。"""
    directory = os.path.dirname(path)
    if directory:
        _ensure_dir(directory)
    tmp = f"{path}.tmp-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_instance_record(path: str):
    """三态：确实不存在→None；损坏/不可读/顶层非法→InstanceRecordUnusable
    （原件字节不变）。"""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise InstanceRecordUnusable(
            f"实例记录不可读或损坏——拒绝使用，原件未改（{e}）") from e
    if not isinstance(data, dict):
        raise InstanceRecordUnusable(
            "实例记录顶层结构非法——拒绝使用，原件未改")
    # 追加票⑤（8195600399④）：必填字段校验——缺/空/类型非法按损坏拒
    # （不产出半身记录；原件字节不变）
    iid = data.get("instance_id")
    if not isinstance(iid, str) or not iid:
        raise InstanceRecordUnusable(
            "实例记录 instance_id 缺失/非法——拒绝使用，原件未改")
    gen = data.get("generation")
    if not isinstance(gen, int) or isinstance(gen, bool) or gen <= 0:
        raise InstanceRecordUnusable(
            "实例记录 generation 缺失/非法——拒绝使用，原件未改")
    fp = data.get("config_fingerprint")
    if not isinstance(fp, str) or not fp:
        raise InstanceRecordUnusable(
            "实例记录 config_fingerprint 缺失/非法——拒绝使用，原件未改")
    for ts_field in ("created_at", "updated_at"):
        ts = data.get(ts_field)
        if not isinstance(ts, (int, float)) or isinstance(ts, bool) \
                or ts < 0:
            raise InstanceRecordUnusable(
                f"实例记录 {ts_field} 缺失/非法——拒绝使用，原件未改")
    return data


def bump_generation(rec: dict, *, fingerprint: str, clock=time.time) -> dict:
    """换代：运行代 +1、指纹更新；返回新 dict（原件不可变）。"""
    return {**rec, "generation": rec["generation"] + 1,
            "config_fingerprint": fingerprint, "updated_at": clock()}
